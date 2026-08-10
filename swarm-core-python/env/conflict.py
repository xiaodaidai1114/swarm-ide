"""冲突仲裁器（MVP 最小化）。

只处理两类并发冲突：
  1. 同格移动：多人 move 到同一目标格 → 随机选一为胜，其余失败原地
  2. 采集争抢：多人同 tick 在同格 gather → 先到先得，后到者在资源不足时失败
其余（同格并存）允许，便于 attack。不直接改 state，只标注 Action.valid/failure_reason。
"""
from __future__ import annotations

import random

from .state import DIRECTIONS, WorldState


class ConflictResolver:
    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)

    def resolve(self, state: WorldState, actions: dict) -> dict:
        actions = dict(actions)
        self._resolve_move(state, actions)
        self._resolve_gather(state, actions)
        return actions

    def _resolve_move(self, state, actions):
        targets: dict[tuple[int, int], list[str]] = {}
        for aid, a in actions.items():
            if a.name != "move" or not a.valid:
                continue
            d = a.args.get("direction", "S")
            dx, dy = DIRECTIONS.get(d, (0, 1))
            ax, ay = state.agents[aid].pos
            targets.setdefault((ax + dx, ay + dy), []).append(aid)
        for _pos, aids in targets.items():
            if len(aids) <= 1:
                continue
            winner = self.rng.choice(aids)
            for aid in aids:
                if aid != winner:
                    actions[aid].valid = False
                    actions[aid].failure_reason = "该格被别人抢先占据"

    def _resolve_gather(self, state, actions):
        by_cell: dict[tuple[int, int], list[str]] = {}
        for aid, a in actions.items():
            if a.name != "gather" or not a.valid:
                continue
            by_cell.setdefault(state.agents[aid].pos, []).append(aid)
        for pos, aids in by_cell.items():
            if len(aids) <= 1:
                continue
            total = sum(s.amount for s in state.resource_at(*pos))
            for _aid in aids:                 # 先到先得，每人默认采 1
                if total <= 0:
                    actions[_aid].valid = False
                    actions[_aid].failure_reason = "资源已被采完"
                else:
                    total -= 1
