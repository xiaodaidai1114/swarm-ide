"""LLMAgentController —— 「不自嗨」的核心。

三道闸：
  ① tool_choice="required"：LLM 必须返回一个作用于世界的动作 tool_call，禁闲聊
  ② materialize_action 真物理执行（engine 调，动作效果由世界算，LLM 嘴上说了不算）
  ③ 下 tick 把真实结果作为 last_action_result 回填进观察；本 tick 若 LLM 选了非法动作，
     立刻把「世界拒绝原因」作为 tool_result 回填并重试 —— 世界当面打脸

LLM 客户端自建（只依赖 openai + config），不耦合 runtime/store/db，保持 HiveEnv 独立。
"""
from __future__ import annotations

import json

from openai import AsyncOpenAI

from config import settings

from .observation import render_observation
from .state import Action

# 世界动作 → OpenAI function tools（9 个）
WORLD_TOOLS = [
    {"type": "function", "function": {
        "name": "move", "description": "向相邻格移动一格。撞边界或不可通行地形会失败。",
        "parameters": {"type": "object",
                       "properties": {"direction": {"type": "string", "enum": ["N", "S", "E", "W"],
                                                    "description": "北/南/东/西"}},
                       "required": ["direction"]}}},
    {"type": "function", "function": {
        "name": "eat", "description": "吃 1 单位背包里的食物，降低饥饿。",
        "parameters": {"type": "object",
                       "properties": {"item": {"type": "string", "description": "背包里的食物名，如 berry"}}}}},
    {"type": "function", "function": {
        "name": "drink", "description": "喝 1 单位水降低口渴。需背包有水，或站在水源格。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "gather", "description": "采集当前格的资源进背包。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "sleep", "description": "睡觉降低睡眠负债（但会错过本回合采集/防御）。",
        "parameters": {"type": "object",
                       "properties": {"hours": {"type": "number", "minimum": 1, "maximum": 8}},
                       "required": ["hours"]}}},
    {"type": "function", "function": {
        "name": "build_signal", "description": "在当前格建造/升级求救信号火堆（等级可累积）。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "call_rescue", "description": "当前格信号等级≥1 时尝试求救（非暴风雨才可能成功）。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "attack", "description": "攻击同格的另一 agent。",
        "parameters": {"type": "object",
                       "properties": {"target": {"type": "string", "description": "目标 agent_id"}},
                       "required": ["target"]}}},
    {"type": "function", "function": {
        "name": "wait", "description": "本回合什么都不做。",
        "parameters": {"type": "object", "properties": {}}}},
]

DEFAULT_SYS = (
    "你是一名{background}，因空难困在一座资源有限的荒岛上。目标：活下去并设法获救。\n"
    "每回合你会收到一段环境观察（自身状态 / 视野内资源与同伴 / 上回合结果），"
    "你必须调用且仅调用一个工具来行动。不要输出任何闲聊文字，只调用工具。\n"
    "规则：\n"
    "- 饥饿/口渴/疲劳到 100 会持续掉血；体温过低或过高也会掉血；出血/感染会掉血\n"
    "- 夜晚（黄昏/夜晚）有概率遭野兽袭击受伤\n"
    "- 在当前格反复 build_signal 可累积信号等级；信号等级≥2 且非暴风雨时 call_rescue 有概率获救\n"
    "- 你只能感知视野（曼哈顿距离≤3）内的信息，视野外是未知的\n"
    "- 资源全图有限且多数不可再生，采完即无\n"
    "请基于观察做出最有利生存的决策。"
)

_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key, base_url=settings.openai_base_url)
    return _client


class LLMAgentController:
    def __init__(self, agent_id: str, background: str = "survivor", max_history: int = 12):
        self.agent_id = agent_id
        self.sys_prompt = DEFAULT_SYS.format(background=background)
        self.max_history = max_history

    async def decide(self, state) -> Action:
        aid = self.agent_id
        agent = state.agents[aid]
        obs_text = render_observation(state.get_obs(aid))

        hist = agent.llm_history
        if not hist:
            hist.append({"role": "system", "content": self.sys_prompt})
        hist.append({"role": "user", "content": obs_text})
        self._prune(hist)

        client = _get_client()
        for _attempt in range(2):                       # 1 次重试，封顶成本
            try:
                resp = await client.chat.completions.create(
                    model=settings.openai_model,
                    messages=hist,
                    tools=WORLD_TOOLS,
                    tool_choice="required",             # ★第一道闸：强制动作，禁闲聊
                    temperature=0.7,
                )
            except Exception as e:
                return Action(aid, "wait", {}, valid=False, failure_reason=f"LLM错误: {e}")

            msg = resp.choices[0].message
            tc = msg.tool_calls[0] if msg.tool_calls else None
            action = self._tool_call_to_action(tc)

            legal = state.legal_actions(aid)
            if action.name in legal:
                if tc is not None:
                    hist.append({"role": "assistant", "content": None,
                                 "tool_calls": [{"id": tc.id, "type": "function",
                                                 "function": {"name": tc.function.name,
                                                              "arguments": tc.function.arguments}}]})
                    # 合法动作也要回填 tool result（OpenAI 要求 tool_calls 后必须跟 tool 消息）。
                    # 具体物理结果通过下回合观察的 last_action_result 呈现（第三道闸的完整反馈）。
                    hist.append({"role": "tool", "tool_call_id": tc.id, "name": tc.function.name,
                                 "content": f"已接受动作 {action.name}。执行结果见下回合环境观察（上一回合反馈）。"})
                return action

            # ★第三道闸：非法动作 → 世界拒绝原因回填，重试
            if tc is not None:
                hist.append({"role": "assistant", "content": None,
                             "tool_calls": [{"id": tc.id, "type": "function",
                                             "function": {"name": tc.function.name,
                                                          "arguments": tc.function.arguments}}]})
                reason = action.failure_reason or f"{action.name} 当前不可用"
                hist.append({"role": "tool", "tool_call_id": tc.id, "name": tc.function.name,
                             "content": f"非法/无效动作：{reason}。请从 [{', '.join(legal)}] 中改选一个。"})

        return Action(aid, "wait", {})                  # 重试仍失败 → 兜底 wait

    def _tool_call_to_action(self, tc) -> Action:
        aid = self.agent_id
        if tc is None:
            return Action(aid, "wait", {}, valid=False, failure_reason="未返回工具调用")
        try:
            args = json.loads(tc.function.arguments or "{}")
        except Exception:
            args = {}
        return Action(aid, tc.function.name, args)

    def _prune(self, hist):
        if len(hist) > self.max_history + 1:
            del hist[1: -self.max_history]
