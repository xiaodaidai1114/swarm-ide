"""进程内实时事件总线（等价 swarm-ide 的 AgentEventBus + WorkspaceUIBus）。

设计：
  - 两个单例总线：agent_bus（按 agentId）、ui_bus（按 workspaceId）。
  - 每个频道维护：单调自增 id、环形缓冲（late-subscriber 回放）、订阅者集合（asyncio.Queue）。
  - emit 同步、非阻塞（put_nowait；队列满则丢弃，避免慢消费者阻塞 agent 循环）。
  - SSE 路由 subscribe → 先回放缓冲 → 再收实时。

跨进程/多 worker 时，把 emit 额外 XADD 到 Redis Stream、SSE 用 XREADGROUP 即可
（接口不变，见 PORTING-BLUEPRINT.md 第 4.3 节）。
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

BUFFER_CAP = 2000
QUEUE_CAP = 1000


@dataclass
class _Channel:
    next_id: int = 0
    buffer: deque = field(default_factory=lambda: deque(maxlen=BUFFER_CAP))
    subs: set = field(default_factory=set)  # set[asyncio.Queue]


class EventBus:
    def __init__(self) -> None:
        self._channels: dict[str, _Channel] = defaultdict(_Channel)

    def emit(self, key: str, event: str, data: dict) -> dict:
        """发布事件。返回完整事件（含 id/at）。同步、非阻塞。"""
        ch = self._channels[key]
        ch.next_id += 1
        evt = {"id": ch.next_id, "at": time.time(), "event": event, "data": data}
        ch.buffer.append(evt)
        for q in list(ch.subs):
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                pass  # 慢消费者：丢弃，不阻塞 agent
        return evt

    def subscribe(self, key: str) -> tuple[asyncio.Queue, callable]:
        """订阅一个频道。返回 (queue, unsubscribe)。连接时先回放缓冲。"""
        ch = self._channels[key]
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_CAP)
        for e in ch.buffer:  # 回放历史（late-subscriber catch-up）
            try:
                q.put_nowait(e)
            except asyncio.QueueFull:
                break
        ch.subs.add(q)

        def unsub() -> None:
            ch.subs.discard(q)

        return q, unsub


# 单例
agent_bus = EventBus()  # key = agent_id；事件：agent.wakeup/unread/stream/done/error
ui_bus = EventBus()     # key = workspace_id；事件：ui.agent.created / ui.message.created / ...


# —— 便捷封装 ——
def emit_agent(agent_id: str, event: str, data: dict) -> dict:
    return agent_bus.emit(agent_id, event, {**data, "agentId": agent_id})


def emit_ui(workspace_id: str, event: str, data: dict) -> dict:
    return ui_bus.emit(workspace_id, event, {"workspaceId": workspace_id, **data})


# HiveEnv 世界直播总线（key = world_id）。复用同一 EventBus 实现。
world_bus = EventBus()
