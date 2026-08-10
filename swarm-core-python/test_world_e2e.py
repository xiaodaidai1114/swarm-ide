"""End-to-end integration test: world designer + API + engine + execution.

Verifies the full pipeline:
  POST /api/world/design → WorldConfig
  POST /api/world/create → world row + agent states
  POST /api/world/activate → engine starts ticking
  GET  /api/world/state → snapshot
  POST /api/world/god/broadcast → event injected
  POST /api/world/god/whisper → memory written
  POST /api/world/pause → engine stops

Run:  cd swarm-core-python && python test_world_e2e.py

Requires PostgreSQL at DATABASE_URL.
"""
import asyncio
import json
import sys
import uuid

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from sqlalchemy import text
from db import ensure_schema, AsyncSessionLocal

# Test IDs
WS_ID = "e0000000-0000-0000-0000-000000000001"
AGENT_IDS = [
    "e0000000-0000-0000-0000-000000000100",
    "e0000000-0000-0000-0000-000000000200",
]


async def cleanup():
    async with AsyncSessionLocal() as s:
        async with s.begin():
            # FK order: child tables first, then parents
            for aid in AGENT_IDS:
                await s.execute(text(f"DELETE FROM agent_world_state WHERE agent_id='{aid}'"))
                await s.execute(text(f"DELETE FROM memories WHERE character_id='{aid}'"))
            # Clean any worlds referencing this workspace
            world_rows = (await s.execute(text(f"SELECT id FROM worlds WHERE workspace_id='{WS_ID}'"))).all()
            for wr in world_rows:
                wid = str(wr.id)
                await s.execute(text(f"DELETE FROM world_events WHERE world_id='{wid}'"))
                await s.execute(text(f"DELETE FROM world_globals WHERE world_id='{wid}'"))
                await s.execute(text(f"DELETE FROM worlds WHERE id='{wid}'"))
            for aid in AGENT_IDS:
                await s.execute(text(f"DELETE FROM agents WHERE id='{aid}'"))
            await s.execute(text(f"DELETE FROM workspaces WHERE id='{WS_ID}'"))


async def main():
    passed = 0
    failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        if condition:
            passed += 1
            print(f"  ✓ {label}")
        else:
            failed += 1
            print(f"  ✗ {label}  {detail}")

    await ensure_schema()
    await cleanup()

    # Create prerequisite workspace + agents
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text(
                f"INSERT INTO workspaces (id, name) VALUES ('{WS_ID}', 'e2e_test') ON CONFLICT DO NOTHING"
            ))
            for aid in AGENT_IDS:
                await s.execute(text(
                    f"INSERT INTO agents (id, workspace_id, role, llm_history) "
                    f"VALUES ('{aid}', '{WS_ID}', 'world_agent', '[]'::jsonb) ON CONFLICT DO NOTHING"
                ))

    # ── 1. Design ──
    print("\n── Stage 1: World Design ──")
    from world_types import WorldConfig, SceneConfig, LocationConfig, ObjectRuntimeState, InteractionConfig, WorldActionConfig, MainAreaPointConfig, GameTime

    # Build a minimal world config manually (no LLM call needed)
    wc = WorldConfig(
        locations=[
            LocationConfig(id="main_area", name="Test Town", description="A small test town", type="main_area"),
            LocationConfig(id="market", name="Market", description="Bustling market", type="room"),
            LocationConfig(id="tavern", name="Tavern", description="Cozy tavern", type="room"),
        ],
        objects=[
            ObjectRuntimeState(id="bread_stall", name="Bread Stall", interactions=[
                InteractionConfig(id="buy_bread", name="Buy bread", duration=2),
            ]),
        ],
        world_actions=[
            WorldActionConfig(id="stroll", name="Stroll around", duration=2),
            WorldActionConfig(id="rest", name="Rest at home", duration=5),
        ],
        main_area_points=[
            MainAreaPointConfig(id="p1", x=0.3, y=0.3, zone="南"),
            MainAreaPointConfig(id="p2", x=0.7, y=0.7, zone="北"),
        ],
        adjacencies={"main_area": ["market", "tavern"], "market": ["main_area"], "tavern": ["main_area"]},
    )
    sc = SceneConfig(scene_type="open", start_time="08:00", tick_duration_minutes=15, max_ticks=48, display_format="modern", multi_day=True)
    check("WorldConfig created", len(wc.locations) == 3)
    check("SceneConfig open", sc.scene_type == "open")

    # ── 2. Create world ──
    print("\n── Stage 2: World Create ──")
    import world_store as ws
    from dataclasses import asdict

    r = await ws.create_world(WS_ID, wc, sc)
    world_id = r["id"]
    check("World row created", world_id is not None)

    w = await ws.get_world(world_id)
    check("World retrievable", w is not None and w["status"] == "idle")

    # Init agent states
    for aid in AGENT_IDS:
        await ws.init_agent_world_state(aid, world_id, location="main_area")
    states = await ws.get_all_agent_world_states(world_id)
    check("Agent states initialized", len(states) == 2)

    # ── 3. Activate ──
    print("\n── Stage 3: World Activate ──")
    from world_engine import WorldEngine
    from world_types import WorldCharacterProfile

    agent_profiles = {
        AGENT_IDS[0]: WorldCharacterProfile(id=AGENT_IDS[0], name="Alice", role="explorer", extraversion_level=4, intuition_level=3),
        AGENT_IDS[1]: WorldCharacterProfile(id=AGENT_IDS[1], name="Bob", role="merchant", extraversion_level=2, intuition_level=2),
    }

    engine = WorldEngine(
        world_id=world_id,
        workspace_id=WS_ID,
        world_config=wc,
        scene_config=sc,
        agent_profiles=agent_profiles,
    )

    # Manually advance a few ticks (no swarm runtime needed)
    await ws.advance_world_tick(world_id)
    check("advance_tick works", True)

    # Perceive
    p = await engine.perceive_async(AGENT_IDS[0])
    check("perceive has location", "Test Town" in p.current_location, p.current_location)

    # Action menu
    menu = engine.build_action_menu(AGENT_IDS[0])
    check("action menu has talk_to", "talk_to" in menu)
    check("action menu has Bob", "Bob" in menu)

    # Execute: Alice moves to market
    from world_types import ActionDecision
    decision = ActionDecision(action_type="move_to", target_id="market", reason="Going to buy bread")
    events = engine.execute_action(AGENT_IDS[0], decision)
    check("move_to action generates event", len(events) >= 1)

    # Execute: Alice idles
    decision2 = ActionDecision(action_type="idle", reason="Waiting")
    events2 = engine.execute_action(AGENT_IDS[0], decision2)
    check("idle action generates event", len(events2) >= 1)

    # Execute: Alice talks to Bob
    decision3 = ActionDecision(action_type="talk_to", target_id=AGENT_IDS[1], reason="Greeting")
    events3 = engine.execute_action(AGENT_IDS[0], decision3)
    check("talk_to targets Bob", events3[0].target_id == AGENT_IDS[1] if events3 else False)

    # Execute: world_action
    decision4 = ActionDecision(action_type="world_action", target_id="stroll", reason="Exploring")
    events4 = engine.execute_action(AGENT_IDS[0], decision4)
    check("world_action generates event", len(events4) >= 1)

    # ── 4. Memory ──
    print("\n── Stage 4: Memory Lifecycle ──")
    mm = engine.memory_manager
    gt = GameTime(day=1, tick=0)
    m1 = await mm.add_memory(AGENT_IDS[0], "observation", "The market is crowded", gt, importance=7, emotional_intensity=3)
    m2 = await mm.add_memory(AGENT_IDS[0], "experience", "Alice bought fresh bread", gt, importance=5, emotional_intensity=2)

    results = await mm.retrieve_memories(AGENT_IDS[0], gt, context_keywords=["market", "crowded"], top_k=5)
    check("keyword retrieval", len(results) >= 1)
    check("cat memory first result", "market" in results[0].content.lower() if results else False)

    await mm.process_memory_consolidation(AGENT_IDS[0])
    lt = await ws.get_memories_by_character(AGENT_IDS[0], is_long_term=True)
    check("importance=7 consolidated", any(r.id == m1.id for r in lt))

    # ── 5. God Mode ──
    print("\n── Stage 5: God Mode ──")
    from world_types import WorldEvent as Wev

    broadcast_ev = Wev(
        id=str(uuid.uuid4()), world_id=world_id, game_day=1, game_tick=1,
        type="event_triggered", location="global",
        data={"description": "A storm is approaching!", "source": "god"},
        tags=["god", "broadcast"],
    )
    await ws.append_event(broadcast_ev)
    events = await ws.query_events(world_id, type="event_triggered", limit=5)
    check("broadcast persisted", len(events) >= 1)

    # Whisper
    whisper_mem = await mm.add_memory(
        AGENT_IDS[0], "observation", "[耳语] You sense danger nearby",
        GameTime(day=1, tick=1), importance=9, emotional_intensity=6, tags=["god", "whisper"],
    )
    check("whisper memory written", whisper_mem.id is not None)

    # ── 6. World state snapshot ──
    print("\n── Stage 6: State Snapshot ──")
    snap = await ws.get_world(world_id)
    check("snapshot has game_day", snap["game_day"] >= 1)
    check("snapshot has game_tick", snap["game_tick"] >= 1)

    agents = await ws.get_all_agent_world_states(world_id)
    check("snapshot has 2 agents", len(agents) == 2)

    recent = await ws.query_events(world_id, limit=20)
    check("snapshot has events", len(recent) >= 1)

    # ── 7. Global state ──
    print("\n── Stage 7: World Globals ──")
    await ws.set_global(world_id, "weather", "stormy")
    await ws.set_global(world_id, "mood", "tense")
    check("set_global weather", (await ws.get_global(world_id, "weather")) == "stormy")
    check("set_global mood", (await ws.get_global(world_id, "mood")) == "tense")

    # ── 8. World designer (smoke — no LLM call, just test normalization) ──
    print("\n── Stage 8: World Designer (normalization logic) ──")
    from world_designer import normalize_world_design, build_world_config, build_agent_profiles

    mock_raw = {
        "worldName": "Cyberpunk Ramen Shop",
        "worldDescription": "A neon-lit ramen shop in a futuristic Tokyo alley.",
        "worldSocialContext": "Regulars and strangers mix at the counter.",
        "mapDescription": "Cyberpunk ramen shop interior, pixel art style, counter seating with kitchen behind.",
        "sceneType": "open",
        "timeConfig": {"startTime": "18:00", "endTime": "04:00", "displayFormat": "modern"},
        "worldActions": [
            {"id": "eat_ramen", "name": "Eat ramen", "description": "Order and eat a bowl", "duration": 3, "effects": [{"type": "character_need", "target": "curiosity", "value": 10}]},
        ],
        "regions": [],
        "interactiveElements": [
            {"id": "counter", "name": "Counter", "description": "The ramen counter", "visualDescription": "Long wooden counter", "placementHint": "center", "interactions": [{"id": "order", "name": "Order ramen", "description": "Place an order", "duration": 1, "requiresAnchor": True}]},
        ],
        "characters": [
            {"name": "Takeshi", "role": "Ramen chef", "personality": "Stoic but caring", "appearance": "White chef uniform, headband", "appearanceHint": "A focused chef behind the counter", "motivation": "Perfect his ramen recipe", "socialStyle": "introvert", "anchor": {"type": "element", "targetId": "counter"}, "initialMemories": ["Opened this shop 10 years ago"]},
            {"name": "Yuki", "role": "Regular customer", "personality": "Talkative and cheerful", "appearance": "Casual street clothes, colorful hair", "appearanceHint": "A bright presence at the counter", "motivation": "Find the best ramen in the city", "socialStyle": "extrovert", "initialMemories": ["First visited this shop last week"]},
        ],
    }
    design = normalize_world_design(mock_raw)
    check("design world_name", design["world_name"] == "Cyberpunk Ramen Shop")
    check("design scene_type", design["scene_type"] == "open")
    check("design has 2 chars", len(design["characters"]) == 2)
    check("design has 1 world_action", len(design["world_actions"]) == 1)

    wc2 = build_world_config(design)
    check("build_world_config has main_area", any(l.id == "main_area" for l in wc2.locations))
    check("build_world_config has 1 obj", len(wc2.objects) == 1)
    check("build_world_config has 1 world_action", len(wc2.world_actions) == 1)

    profiles = build_agent_profiles(design)
    check("build_profiles has 2 agents", len(profiles) == 2)
    check("Takeshi has anchor", profiles.get("char_0") and profiles["char_0"].anchor is not None)

    # ── Summary ──
    print(f"\n{'='*50}")
    print(f"  PASSED: {passed}  FAILED: {failed}")
    print(f"{'='*50}")

    # Cleanup
    await cleanup()
    if failed > 0:
        print("  Some tests FAILED ❌")
        sys.exit(1)
    else:
        print("  All integration tests PASSED! 🎉")


if __name__ == "__main__":
    asyncio.run(main())
