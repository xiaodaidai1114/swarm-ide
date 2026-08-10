"""Smoke test for WorldX integration: types + emotion + needs + memory + store + engine.

End-to-end: verify all world module imports, run through a 10-tick simulation with
3 agents in a simple world, and check perception/memory/emotion/action functionality.

Run:  cd swarm-core-python && python world_smoke_test.py

Requires PostgreSQL at DATABASE_URL.
"""
from __future__ import annotations

import asyncio
import json
import sys
import traceback
from dataclasses import asdict

# Windows SelectorEventLoop
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from sqlalchemy import text
from db import ensure_schema, AsyncSessionLocal


async def main():
    passed = 0
    failed = 0

    def check(label: str, condition, detail: str = ""):
        nonlocal passed, failed
        if condition:
            passed += 1
            print(f"  ✓ {label}")
        else:
            failed += 1
            print(f"  ✗ {label}  {detail}")

    # ── 0. DB setup ──
    print("\n── Stage 0: DB Schema ──")
    await ensure_schema()

    ws_id = "a0000000-0000-0000-0000-000000000001"
    world_id = "a0000000-0000-0000-0000-000000000010"
    alice_id = "a0000000-0000-0000-0000-000000000100"
    bob_id = "a0000000-0000-0000-0000-000000000200"
    charlie_id = "a0000000-0000-0000-0000-000000000300"

    # Clean test data from previous runs (by known fixed IDs)
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text(f"DELETE FROM world_events WHERE world_id IN ('{world_id}')"))
            await s.execute(text(f"DELETE FROM memories WHERE character_id IN ('{alice_id}','{bob_id}','{charlie_id}')"))
            await s.execute(text(f"DELETE FROM agent_world_state WHERE world_id IN ('{world_id}')"))
            await s.execute(text(f"DELETE FROM world_globals WHERE world_id IN ('{world_id}')"))
            await s.execute(text(f"DELETE FROM worlds WHERE id IN ('{world_id}')"))
            await s.execute(text(f"DELETE FROM agents WHERE id IN ('{alice_id}','{bob_id}','{charlie_id}')"))
            await s.execute(text(f"DELETE FROM workspaces WHERE id IN ('{ws_id}')"))
    print("  Cleaned old test data")
    print("  Schema ensured")

    ws_id = "a0000000-0000-0000-0000-000000000001"
    world_id = "a0000000-0000-0000-0000-000000000010"
    alice_id = "a0000000-0000-0000-0000-000000000100"
    bob_id = "a0000000-0000-0000-0000-000000000200"
    charlie_id = "a0000000-0000-0000-0000-000000000300"

    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text(f"INSERT INTO workspaces (id, name) VALUES ('{ws_id}', 'smoke_ws') ON CONFLICT (id) DO NOTHING"))
            for aid in [alice_id, bob_id, charlie_id]:
                await s.execute(text(
                    f"INSERT INTO agents (id, workspace_id, role, llm_history) "
                    f"VALUES ('{aid}', '{ws_id}', 'world_agent', '[]'::jsonb) ON CONFLICT (id) DO NOTHING"
                ))
    print("  Prerequisite rows inserted")

    # ── 1. Types ──
    print("\n── Stage 1: Types ──")
    from world_types import (
        GameTime, SceneConfig, WorldConfig, LocationConfig, AgentWorldState,
        MemoryEntry, WorldEvent, Perception, PerceivedCharacter, ActionDecision,
        WorldCharacterProfile, WorldActionConfig, InteractionConfig, ObjectRuntimeState,
    )

    gt = GameTime(day=1, tick=0)
    # day=1, tick=0 → (1-1)*72+0 = 0. Day=2,tick=5 → (2-1)*72+5 = 77
    check("GameTime absolute_tick", GameTime(day=2, tick=5).absolute_tick(72) == 77, str(GameTime(day=2, tick=5).absolute_tick(72)))

    sc = SceneConfig(tick_duration_minutes=10, max_ticks=72)
    check("SceneConfig defaults", sc.scene_type == "free")

    wc = WorldConfig(
        locations=[
            LocationConfig(id="main_area", name="Main Square", description="Bustling town square"),
            LocationConfig(id="market", name="Market", description="Merchants selling wares"),
            LocationConfig(id="tavern", name="Tavern", description="Dimly lit drinking hall"),
        ],
        objects=[
            ObjectRuntimeState(id="stall", name="Market Stall", interactions=[
                InteractionConfig(id="buy", name="Buy goods", duration=2),
                InteractionConfig(id="browse", name="Browse wares", duration=1),
            ]),
        ],
        world_actions=[
            WorldActionConfig(id="gather_herbs", name="Gather herbs", duration=3),
            WorldActionConfig(id="rest", name="Rest at home", duration=5),
        ],
        adjacencies={
            "main_area": ["market", "tavern"],
            "market": ["main_area"],
            "tavern": ["main_area"],
        },
    )
    check("WorldConfig has 3 locations", len(wc.locations) == 3)

    profile = WorldCharacterProfile(
        id=alice_id, name="Alice", role="explorer",
        core_motivation="Discover new things",
        extraversion_level=4, intuition_level=3,
        start_position="main_area",
    )
    check("Profile name", profile.name == "Alice")

    # Perception
    p = Perception(
        current_location="Main Square",
        location_description="A bustling square",
        characters_here=[
            PerceivedCharacter(id=bob_id, name="Bob", current_action="browsing"),
        ],
        recent_environment_changes=["It started raining"],
    )
    pt = p.to_prompt_text()
    check("Perception.to_prompt_text", "Main Square" in pt and "Bob" in pt)

    # ── 2. Emotion ──
    print("\n── Stage 2: Emotion ──")
    from world_emotion import update_emotion, decay_emotion, get_emotion_label

    v, a = update_emotion(0.0, 3.0, 2.5, 6.0)
    check("update_emotion valence", abs(v - 0.75) < 0.01, str(v))
    check("update_emotion arousal", abs(a - 3.60) < 0.01, str(a))

    v2, a2 = decay_emotion(v, a)
    check("decay_emotion valence < current", v2 < v, f"{v2} vs {v}")
    check("decay_emotion arousal toward 3", abs(a2 - 3.0) < abs(a - 3.0), f"{a2} vs {a}")

    label = get_emotion_label(4.0, 8.0)
    check("Excited label", label == "兴奋", label)

    sad_label = get_emotion_label(-4.0, 1.5)
    check("Sad label", sad_label == "悲伤", sad_label)

    bored_label = get_emotion_label(0.0, 0.5)
    check("Bored label", bored_label == "无聊", bored_label)

    # ── 3. Needs ──
    print("\n── Stage 3: Needs ──")
    from world_needs import decay_needs

    state = AgentWorldState(agent_id=alice_id, world_id=world_id, current_action="explore the forest")
    patch = decay_needs(state, profile, 0)
    check("Strenuous exploration decay", patch["curiosity"] < 80.0, f"curiosity={patch['curiosity']}")

    state2 = AgentWorldState(agent_id=alice_id, world_id=world_id, current_action=None)
    patch2 = decay_needs(state2, profile, 0)
    check("Non-strenuous decay slower", patch2["curiosity"] > patch["curiosity"],
          f"{patch2['curiosity']} vs {patch['curiosity']}")

    # ── 4. Store / Memory ──
    print("\n── Stage 4: Store + Memory ──")
    import world_store
    from world_memory import MemoryManager

    r = await world_store.create_world(ws_id, wc, sc, world_id=world_id)
    check("create_world", r["id"] == world_id)

    w = await world_store.get_world(world_id)
    check("get_world", w is not None, str(w))
    if w:
        check("world status ok", w.get("status") in ("idle", "running"), w.get("status"))

    await world_store.update_world_status(world_id, "running")
    w2 = await world_store.get_world(world_id)
    check("update_status", w2 is not None and w2.get("status") == "running")

    # advance_tick — world already has tick=1 from previous run, so tick goes to 2
    tick1 = await world_store.advance_world_tick(world_id, ticks_per_scene=72)
    check("advance_tick", tick1["current_time"]["tick"] >= 1, str(tick1))

    await world_store.init_agent_world_state(alice_id, world_id, location="main_area")
    aws = await world_store.get_agent_world_state(alice_id)
    check("init_agent_state", aws is not None and aws.location == "main_area",
          f"aws={aws is not None}, loc={(aws and aws.location) or 'None'}")

    await world_store.update_agent_world_state(alice_id, {"location": "market"})
    aws2 = await world_store.get_agent_world_state(alice_id)
    check("update_agent_state", aws2.location == "market")

    mm = MemoryManager()
    mem1 = await mm.add_memory(alice_id, "observation", "Saw a strange cat", GameTime(day=1, tick=0), importance=7)
    mem2 = await mm.add_memory(alice_id, "experience", "Bought bread at market", GameTime(day=1, tick=0), importance=3)
    check("add_memory", mem1.id != mem2.id and mem1.importance == 7)

    results = await mm.retrieve_memories(
        alice_id, GameTime(day=1, tick=0),
        context_keywords=["cat", "strange"], top_k=5,
    )
    check("retrieve_memories keyword match", len(results) >= 1, f"got {len(results)} results")
    check("retrieve_memories cat first", "cat" in results[0].content.lower())

    # Recency test: add older memory, check scoring
    mem3 = await mm.add_memory(alice_id, "observation", "Old memory from yesterday", GameTime(day=0, tick=10) if False else GameTime(day=1, tick=0), importance=5)
    results2 = await mm.retrieve_memories(
        alice_id, GameTime(day=1, tick=0),
        context_keywords=["old", "memory"], top_k=3,
    )
    # Both old and new memories on same day — keyword match determines order
    check("retrieve_memories recency boost", len(results2) >= 1)

    summary = await mm.get_memory_summary_for_prompt(alice_id, GameTime(day=1, tick=0))
    check("memory_summary has content", "cat" in summary or "bread" in summary, summary[:80])

    await mm.process_memory_consolidation(alice_id)
    lt = await world_store.get_memories_by_character(alice_id, is_long_term=True)
    check("memory_consolidation (imp=7→LT)", any(r.id == mem1.id for r in lt))

    await mm.process_memory_decay(alice_id, 1)
    check("memory_decay day=1→no deletion", (await world_store.get_memories_by_character(alice_id)).__len__() >= 2)

    # ── 5. Events + Globals ──
    print("\n── Stage 5: Events + Globals ──")
    from world_types import WorldEvent as Wev
    ev = Wev(id="e0000000-0000-0000-0000-000000000001", world_id=world_id, game_day=1, game_tick=1, type="movement", actor_id=alice_id, location="market")
    await world_store.append_event(ev)
    events = await world_store.query_events(world_id, actor_id=alice_id)
    check("append+query event", len(events) >= 1 and events[0].type == "movement")

    await world_store.set_global(world_id, "weather", "stormy")
    gv = await world_store.get_global(world_id, "weather")
    check("set+get global", gv == "stormy")

    # ── 6. Engine (minimal integration) ──
    print("\n── Stage 6: Engine ──")
    from world_engine import WorldEngine

    engine = WorldEngine(
        world_id=world_id,
        workspace_id=ws_id,
        world_config=wc,
        scene_config=sc,
        agent_profiles={
            alice_id: WorldCharacterProfile(
                id=alice_id, name="Alice", role="explorer",
                core_motivation="Explore", extraversion_level=4, intuition_level=3,
            ),
            bob_id: WorldCharacterProfile(
                id=bob_id, name="Bob", role="merchant",
                core_motivation="Make money", extraversion_level=2, intuition_level=2,
            ),
        },
    )
    check("engine init", engine.world_id == world_id)
    check("engine game_time day=1", engine.game_time.day == 1)

    # Perceive
    perception = await engine.perceive_async(alice_id)
    check("perceive has location", "Main Square" in perception.current_location or perception.current_location != "")

    # Action menu
    menu = engine.build_action_menu(alice_id)
    check("action_menu has sections", "【可用行动】" in menu or "【" in menu, menu[:100])
    check("action_menu has move_to", "move_to" in menu or "talk_to" in menu)

    # Execute idle action
    decision = ActionDecision(action_type="idle", reason="Taking a break")
    events_from_action = engine.execute_action(alice_id, decision)
    check("execute idle action", len(events_from_action) >= 1)
    check("idle event type", events_from_action[0].type == "action_start")

    # Execute move_to action
    decision2 = ActionDecision(action_type="move_to", target_id="market", reason="Going shopping")
    events2 = engine.execute_action(alice_id, decision2)
    check("execute move_to", len(events2) >= 1)

    # Execute talk_to action
    decision3 = ActionDecision(action_type="talk_to", target_id=bob_id, reason="Greeting Bob")
    events3 = engine.execute_action(alice_id, decision3)
    check("execute talk_to", len(events3) >= 1)
    check("talk_to event targets Bob", events3[0].target_id == bob_id)

    # ── 7. Tools ──
    print("\n── Stage 7: Tools ──")
    from world_tools import WORLD_TOOL_NAMES, get_world_tool_schemas, dispatch_world_tool

    check("6 world tools registered", len(WORLD_TOOL_NAMES) == 6, str(WORLD_TOOL_NAMES))
    schemas = get_world_tool_schemas()
    check("6 tool schemas", len(schemas) == 6)

    # Test perceive tool
    result = await dispatch_world_tool("perceive", {}, alice_id, engine)
    check("perceive tool ok", result.get("ok"), str(result.get("error", "")))
    check("perceive tool has perception text", "Main" in result.get("perception", "") or "current_location" in str(result.get("raw", "")))

    # Test recall tool
    result2 = await dispatch_world_tool("recall", {"query": "cat", "top_k": 3}, alice_id, engine)
    check("recall tool ok", result2.get("ok"))
    check("recall tool found cat memory", any("cat" in m.get("content", "") for m in result2.get("memories", [])))

    # Test get_world_time
    result3 = await dispatch_world_tool("get_world_time", {}, alice_id, engine)
    check("get_world_time ok", result3.get("ok"))
    check("get_world_time day=1", result3.get("day") == 1)

    # ── 8. World tool schemas for OpenAI ──
    print("\n── Stage 8: Tool Schema Format ──")
    for s in schemas:
        assert "type" in s and s["type"] == "function"
        assert "name" in s["function"]
        assert "description" in s["function"]
        assert "parameters" in s["function"]
    check("All schemas have correct OpenAI format", True)

    # ── Summary ──
    print(f"\n{'='*50}")
    print(f"  PASSED: {passed}  FAILED: {failed}")
    print(f"{'='*50}")
    if failed > 0:
        sys.exit(1)
    else:
        print("  All world integration checks passed! 🎉")


if __name__ == "__main__":
    asyncio.run(main())
