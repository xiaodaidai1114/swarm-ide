"""事件系统：野兽夜袭 / 信号求救 等概率事件。

读蓝图 events 配置，检查 trigger，按 probability 随机触发，产出 effects patches。
救援通过 global.winner patch 记录（由 engine apply 进 state.winners）。
"""
from __future__ import annotations

from ..patch import StatePatch
from .base import BaseSystem


class EventSystem(BaseSystem):
    name = "events"
    order = 90

    def __init__(self, events_cfg):
        self.events = events_cfg

    def tick(self, state, actions):
        patches: list[StatePatch] = []
        active = [a.agent_id for a in state.agents.values() if a.active]
        if not active:
            return patches

        for ev in self.events:
            trig = ev.trigger
            etype = trig.get("type")
            prob = trig.get("probability", 0.0)
            eff = ev.effects

            if etype == "night":
                if state.time_of_day in ("night", "dusk") and state.rng.random() < prob:
                    victim = state.rng.choice(active)
                    if "health" in eff:
                        patches.append(StatePatch(victim, "health", "add", eff["health"], self.name))
                    for inj in eff.get("injuries", []):
                        patches.append(StatePatch(victim, "injuries", "add", inj, self.name))
                    patches.append(StatePatch("global", "event", "trigger_event",
                                              {"name": ev.name, "target": victim, "effects": eff}, self.name))

            elif etype == "signal":
                min_level = trig.get("min_level", 2)
                if state.weather == "storm":
                    continue
                for pos, lvl in list(state.signal_sites.items()):
                    if lvl >= min_level and state.rng.random() < prob:
                        builders = [a for a in active if state.agents[a].pos == pos]
                        if builders and eff.get("rescue"):
                            winner = state.rng.choice(builders)
                            patches.append(StatePatch(winner, "rescued", "set", True, self.name))
                            patches.append(StatePatch("global", "winner", "add", winner, self.name))
                            patches.append(StatePatch("global", "event", "trigger_event",
                                                      {"name": "rescue", "who": winner, "pos": list(pos)}, self.name))
                            break
        return patches
