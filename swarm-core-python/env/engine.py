"""TickRunner —— 唯一写状态入口 + 主循环。

职责：
  - 加载蓝图 → 生成世界 / 系统 / 仲裁器 / 控制器 / 直播
  - 每 tick：决策 → 冲突仲裁 → 动作物理化 → 系统演化 → ★统一 apply（唯一写入口）
  - apply 后：死亡判定（health≤0 → 标记死亡）+ 回填 last_action_result
    （「不自嗨」第三道闸的跨 tick 部分：把真实结果喂给下回合观察）
  - 广播 + 终局判定
"""
from __future__ import annotations

from .agent import RandomController
from .blueprint import load_blueprint
from .broadcast import BroadcastSink
from .conflict import ConflictResolver
from .llm_agent import LLMAgentController
from .patch import StatePatch
from .state import Action, WorldState
from .systems.events import EventSystem
from .systems.physiology import PhysiologySystem
from .systems.resource import ResourceSystem


def build_systems(bp):
    sys_list = [
        PhysiologySystem(bp.systems.physiology),
        ResourceSystem(),
        EventSystem(bp.systems.events),
    ]
    sys_list.sort(key=lambda s: s.order)
    return sys_list


def build_controllers(state: WorldState):
    ctrls = {}
    for aid, a in state.agents.items():
        if a.controller == "llm":
            ctrls[aid] = LLMAgentController(aid, background=a.background)
        else:
            ctrls[aid] = RandomController(aid)
    return ctrls


async def run_world(blueprint_path, seed=None, max_ticks=None, sink=None,
                    controller_override=None):
    bp = load_blueprint(blueprint_path)
    state = WorldState(bp, seed=seed)
    state.spawn_agents()
    systems = build_systems(bp)
    resolver = ConflictResolver(seed)
    controllers = controller_override or build_controllers(state)
    sink = sink or BroadcastSink()

    sink.world_started(state)
    cap = max_ticks or bp.win_conditions.max_ticks

    while state.tick < cap:
        state.advance_tick()
        sink.tick_start(state)

        # 1. 决策（串行；MVP 2 个 LLM，串行可读易调试）
        live = [aid for aid, a in state.agents.items() if a.active]
        actions: dict[str, Action] = {}
        for aid in live:
            try:
                actions[aid] = await controllers[aid].decide(state)
            except Exception as e:
                actions[aid] = Action(aid, "wait", {}, valid=False, failure_reason=str(e))

        # 2. 冲突仲裁
        actions = resolver.resolve(state, actions)

        # 3. 动作物理化（materialize 会尊重 valid=False）
        patches: list[StatePatch] = []
        for a in actions.values():
            patches.extend(state.materialize_action(a))

        # 4. 系统演化（被动）
        for sys in systems:
            patches.extend(sys.tick(state, actions))

        # 5. ★统一 apply（唯一写入口，避免竞态）
        state.apply_patches(patches)

        # 6. 死亡判定（基于 apply 后的最新 health）
        death = []
        for aid, a in state.agents.items():
            if a.active and a.health <= 0:
                cause = _death_cause(a)
                death.append(StatePatch(aid, "alive", "set", False, "death"))
                death.append(StatePatch(aid, "death_cause", "set", cause, "death"))
                death.append(StatePatch("global", "event", "trigger_event",
                                        {"name": "agent_died", "who": aid, "cause": cause}, "death"))
        if death:
            state.apply_patches(death)
            patches.extend(death)

        # 7. 回填 last_action_result（第三道闸的跨 tick 反馈）
        for aid, a in actions.items():
            agent = state.agents[aid]
            agent.last_action = a
            agent.last_action_result = _summarize_action(a, agent)

        sink.tick_end(state, actions, patches)

        done, summary = state.is_done()
        if done:
            sink.world_ended(state, summary)
            return summary

    summary = {
        "win_condition": "timeout", "tick": state.tick,
        "winners": list(state.winners),
        "alive": [a.agent_id for a in state.agents.values() if a.active],
        "dead": [{"id": a.agent_id, "cause": a.death_cause}
                 for a in state.agents.values() if not a.alive],
    }
    sink.world_ended(state, summary)
    return summary


def _death_cause(agent) -> str:
    if agent.thirst >= 100:
        return "脱水"
    if agent.hunger >= 100:
        return "饥饿"
    if agent.body_temp < 35:
        return "失温"
    if agent.body_temp > 39:
        return "中暑"
    if "bleeding" in agent.injuries:
        return "出血"
    if "infection" in agent.diseases:
        return "感染"
    return "伤重不治"


def _summarize_action(a: Action, agent) -> dict:
    if not a.valid:
        return {"ok": False, "message": a.failure_reason or "失败"}
    name = a.name
    if name == "move":
        return {"ok": True, "message": f"移动到 {tuple(agent.pos)}"}
    if name == "eat":
        item = a.args.get("item") or next(
            (k for k in agent.inventory if k != "water"), "食物")
        return {"ok": True, "message": f"吃了 {item}，饥饿缓解"}
    if name == "drink":
        return {"ok": True, "message": "喝了水，口渴缓解"}
    if name == "gather":
        return {"ok": True, "message": "采集了资源进背包"}
    if name == "sleep":
        return {"ok": True, "message": f"睡了 {a.args.get('hours', 4)} 小时，疲劳缓解"}
    if name == "build_signal":
        return {"ok": True, "message": "加固了求救信号"}
    if name == "call_rescue":
        return {"ok": True, "message": "尝试求救（等待救援判定）"}
    if name == "attack":
        return {"ok": True, "message": f"攻击了 {a.args.get('target')}"}
    return {"ok": True, "message": "原地等待"}
