"""pytest for world_store.py — verify DB schema + CRUD operations.

Run:  cd swarm-core-python && python -m pytest test_world_store.py -v

Requires a running PostgreSQL at the DATABASE_URL in .env (or env var).
"""
from __future__ import annotations

import asyncio
import sys
import pytest
from sqlalchemy import text

from world_types import (
    GameTime, WorldConfig, SceneConfig, LocationConfig, MemoryEntry, WorldEvent,
)
from world_memory import MemoryManager
import world_store
from db import AsyncSessionLocal, ensure_schema

# Use WindowsSelectorEventLoopPolicy for Windows compatibility
if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

TEST_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
TEST_WORLD_ID = "00000000-0000-0000-0000-000000000010"
TEST_AGENT_ID = "00000000-0000-0000-0000-000000000100"
TEST_AGENT_ID2 = "00000000-0000-0000-0000-000000000200"

_setup_done = False
_setup_lock = asyncio.Lock()


async def _ensure_setup():
    global _setup_done
    async with _setup_lock:
        if _setup_done:
            return
        await ensure_schema()
        async with AsyncSessionLocal() as s:
            async with s.begin():
                await s.execute(text(
                    "INSERT INTO workspaces (id, name) VALUES (:id, 'test_ws') ON CONFLICT (id) DO NOTHING"
                ), {"id": TEST_WORKSPACE_ID})
                await s.execute(text(
                    "INSERT INTO agents (id, workspace_id, role, llm_history) "
                    "VALUES (:id, :ws, 'test_role', '[]'::jsonb) ON CONFLICT (id) DO NOTHING"
                ), {"id": TEST_AGENT_ID, "ws": TEST_WORKSPACE_ID})
                await s.execute(text(
                    "INSERT INTO agents (id, workspace_id, role, llm_history) "
                    "VALUES (:id, :ws, 'test_role2', '[]'::jsonb) ON CONFLICT (id) DO NOTHING"
                ), {"id": TEST_AGENT_ID2, "ws": TEST_WORKSPACE_ID})
        _setup_done = True


class TestWorldStore:
    """Group all world_store tests together."""

    async def _setup(self):
        await _ensure_setup()

    @pytest.mark.asyncio
    async def test_01_schema_ok(self):
        await self._setup()
        from db import engine
        async with engine.connect() as conn:
            r = await conn.execute(text("SELECT 1"))
            assert r.scalar() == 1

    @pytest.mark.asyncio
    async def test_02_create_world(self):
        await self._setup()
        wc = WorldConfig(
            locations=[LocationConfig(id="main", name="Main Square", description="Square")],
        )
        r = await world_store.create_world(TEST_WORKSPACE_ID, wc, SceneConfig(), world_id=TEST_WORLD_ID)
        assert "id" in r
        assert r["game_day"] == 1

    @pytest.mark.asyncio
    async def test_03_get_world(self):
        await self._setup()
        w = await world_store.get_world(TEST_WORLD_ID)
        assert w is not None
        assert w["status"] == "idle"

    @pytest.mark.asyncio
    async def test_04_update_status(self):
        await self._setup()
        await world_store.update_world_status(TEST_WORLD_ID, "running")
        w = await world_store.get_world(TEST_WORLD_ID)
        assert w["status"] == "running"

    @pytest.mark.asyncio
    async def test_05_advance_tick(self):
        await self._setup()
        r = await world_store.advance_world_tick(TEST_WORLD_ID, ticks_per_scene=72)
        assert r["current_time"]["tick"] == 1

    @pytest.mark.asyncio
    async def test_06_init_agent_state(self):
        await self._setup()
        await world_store.init_agent_world_state(TEST_AGENT_ID, TEST_WORLD_ID, location="main_area")
        state = await world_store.get_agent_world_state(TEST_AGENT_ID)
        assert state is not None
        assert state.curiosity == 80.0

    @pytest.mark.asyncio
    async def test_07_update_agent_state(self):
        await self._setup()
        await world_store.update_agent_world_state(TEST_AGENT_ID, {
            "location": "market", "emotion_valence": 3.5,
        })
        state = await world_store.get_agent_world_state(TEST_AGENT_ID)
        assert state.location == "market"

    @pytest.mark.asyncio
    async def test_08_memory_crud(self):
        await self._setup()
        mem = MemoryEntry(
            id="00000000-0000-0000-0000-000000000300",
            character_id=TEST_AGENT_ID, type="observation",
            content="The market was busy.", game_day=1, game_tick=0, importance=6,
        )
        await world_store.insert_memory(mem)
        memories = await world_store.get_memories_by_character(TEST_AGENT_ID)
        assert len(memories) >= 1
        assert await world_store.has_memory(TEST_AGENT_ID, "observation", mem.content, 1, 0)

    @pytest.mark.asyncio
    async def test_09_events(self):
        await self._setup()
        ev = WorldEvent(
            id="00000000-0000-0000-0000-000000000400",
            world_id=TEST_WORLD_ID, game_day=1, game_tick=1,
            type="movement", actor_id=TEST_AGENT_ID, location="market",
        )
        await world_store.append_event(ev)
        events = await world_store.query_events(TEST_WORLD_ID, actor_id=TEST_AGENT_ID)
        assert len(events) >= 1
        assert events[0].type == "movement"

    @pytest.mark.asyncio
    async def test_10_globals(self):
        await self._setup()
        await world_store.set_global(TEST_WORLD_ID, "weather", "rainy")
        v = await world_store.get_global(TEST_WORLD_ID, "weather")
        assert v == "rainy"

    @pytest.mark.asyncio
    async def test_11_memory_manager_integration(self):
        await self._setup()
        mm = MemoryManager()
        mm.clear_cache()
        gt = GameTime(day=1, tick=0)
        m1 = await mm.add_memory(TEST_AGENT_ID2, "observation", "Saw a cat", gt, importance=7)
        m2 = await mm.add_memory(TEST_AGENT_ID2, "experience", "Bought bread", gt, importance=4)
        assert m1.id != m2.id
        results = await mm.retrieve_memories(
            TEST_AGENT_ID2, GameTime(day=1, tick=0),
            context_keywords=["cat", "alley"], top_k=5,
        )
        assert len(results) >= 1
        assert "cat" in results[0].content.lower()
        await mm.process_memory_consolidation(TEST_AGENT_ID2)
        lt = await world_store.get_memories_by_character(TEST_AGENT_ID2, is_long_term=True)
        assert any(r.id == m1.id for r in lt)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
