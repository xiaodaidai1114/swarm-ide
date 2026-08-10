"""资源系统：采集在 materialize_action（动作直接后果），这里只管被动演化。

衰减（decay_per_tick）+ 再生（renewable + regen_per_tick）。耗尽栈保留（amount=0）。
"""
from __future__ import annotations

from ..patch import StatePatch
from .base import BaseSystem


class ResourceSystem(BaseSystem):
    name = "resource"
    order = 20

    def tick(self, state, actions):
        patches: list[StatePatch] = []
        for (x, y), stacks in state.resources.items():
            for s in stacks:
                if s.decay_per_tick > 0 and s.amount > 0:
                    patches.append(StatePatch(f"cell_{x}_{y}", f"resource.{s.kind}",
                                              "add", -s.decay_per_tick, self.name))
                if s.renewable and s.regen_per_tick > 0 and s.amount < s.per_cell_max:
                    patches.append(StatePatch(f"cell_{x}_{y}", f"resource.{s.kind}",
                                              "add", s.regen_per_tick, self.name))
        return patches
