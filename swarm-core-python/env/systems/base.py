"""BaseSystem —— 所有系统的统一纯函数接口。

tick(state, actions) → list[StatePatch]：
  - 只读 state 和「本 tick 已仲裁的动作」
  - 返回补丁列表，由 engine 统一 apply
  - 绝不直接改 state（保证可测 + 避免竞态）

order 决定同一 tick 内执行顺序（值小先跑）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..patch import StatePatch
    from ..state import Action, WorldState


class BaseSystem:
    name: str = "base"
    order: int = 100

    def tick(self, state: "WorldState", actions: dict) -> "list[StatePatch]":
        raise NotImplementedError
