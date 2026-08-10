"""端到端冒烟：全 random controller 跑 island.yaml。

免 LLM、确定性 seed，验证三层架构 + 冲突 + 系统 + 死亡判定 + 直播 全链路闭环。
"""
import asyncio
import os

from env.agent import RandomController
from env.engine import run_world

ISLAND = os.path.join(os.path.dirname(__file__), "..", "blueprints", "island.yaml")


def test_engine_runs_random_to_completion():
    ctrls = {f"agent_{i}": RandomController(f"agent_{i}", seed=99) for i in range(4)}
    summary = asyncio.run(run_world(ISLAND, seed=42, max_ticks=40, controller_override=ctrls))
    assert summary["win_condition"] in (
        "extinction", "timeout", "individual_rescue", "collective_rescue")
    assert 0 < summary["tick"] <= 40
    assert isinstance(summary.get("alive", []), list)


def test_engine_produces_broadcast_messages():
    from env.broadcast import BroadcastSink
    sink = BroadcastSink(verbose=False)
    ctrls = {f"agent_{i}": RandomController(f"agent_{i}", seed=99) for i in range(4)}
    asyncio.run(run_world(ISLAND, seed=42, max_ticks=10, sink=sink, controller_override=ctrls))
    assert len(sink.messages) > 0
    assert any(m.kind == "boot" for m in sink.messages)
    assert any(m.kind == "final" for m in sink.messages)
