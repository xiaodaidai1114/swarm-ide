"""StatePatch：系统 ↔ 世界状态的统一变更契约。

每个 System.tick() 返回 list[StatePatch]，由 engine 统一 apply，避免多系统同时写状态产生竞态。
纯数据、无副作用——这是系统层可单元测试的基础。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class StatePatch:
    target: str            # agent_id | "cell_x_y" | "global"
    field: str             # health|hunger|thirst|sleep_debt|sanity|body_temp
                           # inventory.<kind> | injuries | diseases | alive | death_tick
                           # weather | resource.<kind> | event
    op: str                # "add" | "set" | "remove" | "trigger_event"
    value: Any = None
    source: str = ""       # 产出该 patch 的 system 名（调试 / 直播溯源）

    def cell_xy(self) -> tuple[int, int] | None:
        """target 形如 'cell_3_5' → (3,5)。非 cell target 返回 None。"""
        if self.target.startswith("cell_"):
            parts = self.target[5:].split("_")
            if len(parts) == 2:
                try:
                    return int(parts[0]), int(parts[1])
                except ValueError:
                    return None
        return None
