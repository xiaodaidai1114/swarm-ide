"""IM 风格文字直播。复用 events.world_bus（EventBus），控制台彩色 + HiveMessage[]。

每 tick 产出形似聊天的事件流。HiveMessage 数据结构对齐 IM 消息，
后续可零成本接 SSE（main.py 照搬 ui_stream gen 范式）/ Vue 前端面板。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

from events import world_bus

# ANSI 颜色
C_CYAN = "\033[36m"
C_GREEN = "\033[32m"
C_RED = "\033[31m"
C_RED_B = "\033[1;31m"
C_YELLOW = "\033[33m"
C_RESET = "\033[0m"

TIME_ZH = {"day": "白天", "dusk": "黄昏", "night": "夜晚", "dawn": "黎明"}
WEATHER_ZH = {"clear": "晴", "rain": "雨", "storm": "暴风雨", "fog": "雾"}


@dataclass
class HiveMessage:
    role: str            # system | agent | world | narrator
    sender: str
    content: str
    tick: int
    kind: str            # boot | tick_header | action | world_event | death | rescue | final


def _args_str(a) -> str:
    if not a.args:
        return ""
    return " ".join(f"{k}={v}" for k, v in a.args.items())


class BroadcastSink:
    def __init__(self, world_id: str = "world", verbose: bool = True, stream=None):
        self.world_id = world_id
        self.verbose = verbose
        self.stream = stream or sys.stdout
        self.messages: list[HiveMessage] = []

    def _emit(self, m: HiveMessage) -> None:
        self.messages.append(m)
        world_bus.emit(self.world_id, "hive.message", {
            "role": m.role, "sender": m.sender, "content": m.content,
            "tick": m.tick, "kind": m.kind,
        })

    def _print(self, s: str) -> None:
        if self.verbose:
            print(s, file=self.stream)

    def world_started(self, state) -> None:
        n_llm = sum(1 for a in state.agents.values() if a.controller == "llm")
        m = HiveMessage("system", "system",
                        f"世界启动：{state.bp.meta.name}｜地图 {state.width}×{state.height}"
                        f"｜{len(state.agents)} 人（{n_llm} LLM）", 0, "boot")
        self._emit(m)
        self._print(f"{C_CYAN}{m.content}{C_RESET}\n")

    def tick_start(self, state) -> None:
        head = (f"┌─ 第 {state.tick} 回合 · {TIME_ZH.get(state.time_of_day, '')}"
                f" · {WEATHER_ZH.get(state.weather, '')}")
        self._print(f"{C_CYAN}{head}{C_RESET}")

    def tick_end(self, state, actions, patches) -> None:
        for aid, a in actions.items():
            ag = state.agents[aid]
            tag = "🤖" if ag.controller == "llm" else "·"
            if a.valid:
                msg = ag.last_action_result["message"] if ag.last_action_result else ""
                self._print(f"{C_GREEN}│ {tag} {aid} {a.name} {_args_str(a)} → {msg}{C_RESET}")
            else:
                self._print(f"{C_RED}│ {tag} {aid} {a.name} {_args_str(a)} ✗ {a.failure_reason}{C_RESET}")
            self._emit(HiveMessage("agent", aid,
                                   f"{a.name}({a.args}): {a.failure_reason or 'ok'}", state.tick, "action"))

        for p in patches:
            if p.op != "trigger_event":
                continue
            data = p.value or {}
            name = data.get("name", "event")
            if name == "agent_died":
                line = f"│ 💀 {data.get('who')} 死亡（{data.get('cause')}）"
                self._print(f"{C_RED_B}{line}{C_RESET}")
                self._emit(HiveMessage("narrator", "world",
                                       f"{data.get('who')} 死亡：{data.get('cause')}", state.tick, "death"))
            elif name == "rescue":
                self._print(f"{C_YELLOW}│ 🚢 {data.get('who')} 被救援船接走！{C_RESET}")
                self._emit(HiveMessage("world", "world", f"{data.get('who')} 获救", state.tick, "rescue"))
            elif name == "agent_attacked":
                line = f"│ ⚔️ {data.get('attacker')} 攻击 {data.get('target')} -{data.get('damage')}"
                self._print(f"{C_RED}{line}{C_RESET}")
                self._emit(HiveMessage("world", "world", line.strip("│ "), state.tick, "world_event"))
            elif name not in ("move_blocked", "rescue_attempt"):
                line = f"│ ⚡ [{name}] 目标 {data.get('target', '')}"
                self._print(f"{C_YELLOW}{line}{C_RESET}")
                self._emit(HiveMessage("world", "world", f"[{name}] {data}", state.tick, "world_event"))

        alive = [f"{a.agent_id}({a.health:.0f})" for a in state.agents.values() if a.active]
        self._print(f"{C_CYAN}└─ 存活：{', '.join(alive) if alive else '无'}{C_RESET}\n")

    def world_ended(self, state, summary) -> None:
        m = HiveMessage(
            "system", "system",
            f"结局：{summary.get('win_condition')} @tick{summary.get('tick')}"
            f"｜获救 {summary.get('winners', [])}｜存活 {summary.get('alive', [])}",
            state.tick, "final")
        self._emit(m)
        self._print(f"{C_YELLOW}{m.content}{C_RESET}")
