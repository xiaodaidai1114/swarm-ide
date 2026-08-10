"""生理系统：饥渴/睡眠/体温/理智的被动演化 + 派生伤害。

纯函数：读 state + actions（sleep 影响代谢速率），返回 patches。
死亡判定不在这里——engine apply 所有 patches 后统一判活（避免读到未应用的累计伤害）。
"""
from __future__ import annotations

from ..patch import StatePatch
from .base import BaseSystem


class PhysiologySystem(BaseSystem):
    name = "physiology"
    order = 10

    def __init__(self, cfg):
        self.cfg = cfg

    def tick(self, state, actions):
        cfg = self.cfg
        patches: list[StatePatch] = []
        for aid, a in state.agents.items():
            if not a.active:
                continue
            sleeping = bool(actions.get(aid)) and actions[aid].name == "sleep"

            # 基础代谢（睡觉时饥饿减半）
            patches.append(StatePatch(aid, "hunger", "add",
                                      cfg.hunger_rate * (0.5 if sleeping else 1.0), self.name))
            # 口渴（雨/暴雨可接雨水，折半）
            thirst_mult = 0.6 if state.weather in ("rain", "storm") else 1.0
            patches.append(StatePatch(aid, "thirst", "add", cfg.thirst_rate * thirst_mult, self.name))
            # 睡眠负债（睡觉时不增）
            if not sleeping:
                patches.append(StatePatch(aid, "sleep_debt", "add", cfg.sleep_rate, self.name))
            # 体温向环境漂移
            ambient = state.ambient_temp(*a.pos)
            patches.append(StatePatch(aid, "body_temp", "add",
                                      (ambient - a.body_temp) * cfg.body_temp_drift, self.name))

            # 派生伤害
            if a.hunger >= 100:
                patches.append(StatePatch(aid, "health", "add", -cfg.starvation_damage, self.name))
            if a.thirst >= 100:
                patches.append(StatePatch(aid, "health", "add", -cfg.dehydration_damage, self.name))
            if a.body_temp < cfg.body_temp_min:
                patches.append(StatePatch(aid, "health", "add", -cfg.cold_damage, self.name))
            elif a.body_temp > cfg.body_temp_max:
                patches.append(StatePatch(aid, "health", "add", -cfg.overheat_damage, self.name))
            if "bleeding" in a.injuries:
                patches.append(StatePatch(aid, "health", "add", -cfg.bleed_rate, self.name))
            if "infection" in a.diseases:
                patches.append(StatePatch(aid, "health", "add", -cfg.infection_damage, self.name))
                patches.append(StatePatch(aid, "sanity", "add", -cfg.infection_sanity, self.name))
            if a.sleep_debt >= 100:
                patches.append(StatePatch(aid, "health", "add", -cfg.sleep_debt_damage, self.name))

        return patches
