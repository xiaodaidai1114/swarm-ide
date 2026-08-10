"""FastAPI 入口（等价 swarm-ide 的 backend/app/api/**）。

REST：workspaces / groups / messages / agents / agent-graph / admin
SSE：/api/ui-stream（工作区级）、/api/agents/{id}/context-stream（单 Agent，连接即唤醒）

运行：  uvicorn main:app --reload --port 3017
先建库： POST /api/admin/init-db
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid

from config import settings

# Windows + langgraph 后端：psycopg3(checkpoint) 需要 SelectorEventLoop（Linux 生产环境无此问题）
if sys.platform == "win32" and settings.agent_backend == "langgraph":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

import store
from config import settings
from db import ensure_schema
from events import agent_bus, ui_bus, world_bus
from runtime import get_runtime

app = FastAPI(title="swarm-core-python")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.cors_origins == "*" else settings.cors_origins.split(","),
    allow_methods=["*"], allow_headers=["*"],
)


@app.on_event("startup")
async def _startup():
    await ensure_schema()
    await get_runtime().bootstrap()


# ───────────────────────── admin / health ─────────────────────────

@app.post("/api/admin/init-db")
async def init_db():
    await ensure_schema()
    await get_runtime().bootstrap()
    return {"ok": True}


# ───────────────────────── helpers ─────────────────────────

def _snake_to_camel(obj: dict) -> dict:
    """Convert snake_case keys to camelCase for frontend compatibility."""
    import re
    result = {}
    for k, v in obj.items():
        # Convert agent_id → agentId, main_area_point_id → mainAreaPointId
        parts = k.split("_")
        camel = parts[0] + "".join(p.capitalize() for p in parts[1:])
        result[camel] = v
    return result


async def _generate_and_store_map(world_id: str, map_description: str) -> None:
    """Background task: generate the world map image and record its public URL."""
    try:
        from world_image_gen import generate_world_map
        import world_store as ws
        url = await generate_world_map(world_id, map_description)
        if url:
            await ws.set_global(world_id, "map_image_url", url)
            world_bus.emit(world_id, "world.map_ready", {"worldId": world_id, "imageUrl": url})
    except Exception as e:
        print(f"[world] map generation failed: {e}")


@app.get("/api/health")
async def health():
    return {"ok": True}


# ───────────────────────── workspaces ─────────────────────────

@app.get("/api/workspaces")
async def get_workspaces():
    return {"workspaces": await store.list_workspaces()}


@app.post("/api/workspaces")
async def create_workspace(body: dict):
    return await store.create_workspace_with_defaults(body.get("name", "Default Workspace"))


# ───────────────────────── groups ─────────────────────────

@app.get("/api/groups")
async def get_groups(workspaceId: str | None = None, agentId: str | None = None):
    return {"groups": await store.list_groups(workspaceId, agentId)}


class CreateGroupIn(BaseModel):
    workspaceId: str
    memberIds: list[str]
    name: str | None = None


@app.post("/api/groups")
async def create_group(body: CreateGroupIn):
    members = body.memberIds
    if len(members) == 2:
        gid = await store.merge_duplicate_exact_p2p_groups(body.workspaceId, members[0], members[1], body.name)
        return {"id": gid, "name": body.name}
    return await store.create_group(body.workspaceId, members, body.name)


# ───────────────────────── messages ─────────────────────────

@app.get("/api/groups/{group_id}/messages")
async def get_messages(group_id: str, markRead: bool = False, readerId: str | None = None):
    if markRead and readerId:
        await store.mark_read(group_id, readerId)
    return {"messages": await store.list_messages(group_id)}


class SendMessageIn(BaseModel):
    senderId: str
    content: str
    contentType: str = "text"


@app.post("/api/groups/{group_id}/messages")
async def post_message(group_id: str, body: SendMessageIn):
    sent = await store.send_message(group_id, body.senderId, body.content, body.contentType)
    workspace_id = await store.get_group_workspace_id(group_id)
    members = await store.list_group_member_ids(group_id)
    ui_bus.emit(workspace_id, "ui.message.created",
                {"workspaceId": workspace_id, "groupId": group_id, "memberIds": members,
                 "message": {"id": sent["id"], "senderId": body.senderId, "sendTime": sent["sendTime"]}})
    await get_runtime().wake_agents_for_group(group_id, body.senderId)  # 唤醒群内 Agent
    return sent


# ───────────────────────── agents ─────────────────────────

@app.get("/api/agents")
async def get_agents(workspaceId: str, meta: bool = False):
    if meta:
        return {"agents": await store.list_agents_meta(workspaceId)}
    return {"agents": await store.list_agents(workspaceId)}


class CreateAgentIn(BaseModel):
    workspaceId: str
    creatorId: str
    role: str
    groupId: str | None = None


@app.post("/api/agents")
async def create_agent(body: CreateAgentIn):
    rt = get_runtime()
    await store.ensure_workspace_defaults(body.workspaceId)
    res = await store.create_sub_agent_with_p2p(body.workspaceId, body.creatorId, body.role)
    if body.groupId:
        await store.add_group_members(body.groupId, [res["agentId"]])
    rt.ensure_runner(res["agentId"])
    return res


@app.get("/api/agents/{agent_id}")
async def get_agent(agent_id: str):
    a = await store.get_agent(agent_id)
    return {"agentId": a["id"], "role": a["role"], "llmHistory": a["llmHistory"]}


@app.post("/api/agents/interrupt-all")
async def interrupt_all(body: dict):
    return await get_runtime().interrupt_all(body.get("workspaceId"))


@app.get("/api/agent-graph")
async def agent_graph(workspaceId: str, limitMessages: int = 2000):
    return await store.agent_graph(workspaceId, limitMessages)


# ───────────────────────── SSE：ui-stream（工作区级）─────────────────────────

@app.get("/api/ui-stream")
async def ui_stream(workspaceId: str, request: Request):
    if not workspaceId:
        return JSONResponse({"error": "workspaceId required"}, status_code=400)

    async def gen():
        q, unsub = ui_bus.subscribe(workspaceId)
        last_ping = time.time()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=1.0)
                    yield f"id: {evt['id']}\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    if time.time() - last_ping > 15:
                        yield ": ping\n\n"
                        last_ping = time.time()
        finally:
            unsub()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})


# ───────────────────────── SSE：context-stream（单 Agent，连接即唤醒）─────────────────────────

@app.get("/api/agents/{agent_id}/context-stream")
async def context_stream(agent_id: str, request: Request, groupId: str | None = None):
    rt = get_runtime()
    await rt.bootstrap()
    role = await store.get_role(agent_id)
    if role and role != "human":
        rt.wake_agent(agent_id, "context_stream")  # ★ 连接即唤醒

    async def gen():
        q, unsub = agent_bus.subscribe(agent_id)
        last_ping = time.time()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=1.0)
                    yield f"id: {evt['id']}\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    if time.time() - last_ping > 15:
                        yield ": ping\n\n"
                        last_ping = time.time()
        finally:
            unsub()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})


# ───────────────────────── World API ─────────────────────────

_engines: dict[str, object] = {}  # world_id → WorldEngine


@app.post("/api/world/design")
async def world_design(body: dict):
    """Design a world from a one-sentence prompt. Returns WorldConfig + character list.
    body: { prompt: str }
    """
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return JSONResponse({"ok": False, "error": "prompt is required"}, status_code=400)

    from world_designer import design_world
    result = await design_world(prompt)
    if result.get("error"):
        return JSONResponse({"ok": False, "error": result["error"],
                             "suggestions": result.get("suggestions")}, status_code=400)

    # Serialize world_config and scene_config for the client
    from dataclasses import asdict
    return {
        "ok": True,
        "design": {
            "worldName": result["design"]["world_name"],
            "worldDescription": result["design"]["world_description"],
            "worldSocialContext": result["design"]["world_social_context"],
            "mapDescription": result["design"]["map_description"],
            "sceneType": result["design"]["scene_type"],
            "characters": result["raw_characters"],
        },
        "worldConfig": asdict(result["world_config"]),
        "sceneConfig": asdict(result["scene_config"]),
    }


@app.post("/api/world/create")
async def world_create(body: dict):
    """Create a new world from a pre-designed config (or from a prompt).
    body: { workspaceId: str, prompt?: str, worldConfig?: dict, sceneConfig?: dict, characters?: list }
    """
    from world_types import WorldConfig, SceneConfig, WorldCharacterProfile, CharacterAnchor
    import world_store as ws
    import uuid

    workspace_id = (body.get("workspaceId") or "").strip()
    if not workspace_id:
        return JSONResponse({"ok": False, "error": "workspaceId is required"}, status_code=400)

    # If prompt is provided, design first
    if body.get("prompt") and not body.get("worldConfig"):
        from world_designer import design_world
        result = await design_world(body["prompt"])
        if result.get("error"):
            return JSONResponse({"ok": False, "error": result["error"]}, status_code=400)
        world_config = result["world_config"]
        scene_config = result["scene_config"]
        raw_characters = result["raw_characters"]
    elif body.get("worldConfig"):
        # Deserialize from dict
        wc_dict = body["worldConfig"]
        world_config = WorldConfig(
            locations=[LocationConfig(**l) for l in wc_dict.get("locations", [])],
            objects=[ObjectRuntimeState(
                id=o["id"], name=o["name"],
                interactions=[InteractionConfig(**ir) for ir in o.get("interactions", [])],
            ) for o in wc_dict.get("objects", [])],
            world_actions=[WorldActionConfig(**wa) for wa in wc_dict.get("world_actions", [])],
            main_area_points=[MainAreaPointConfig(**pt) for pt in wc_dict.get("main_area_points", [])],
            adjacencies=wc_dict.get("adjacencies", {}),
        )
        sc_dict = body.get("sceneConfig", {})
        scene_config = SceneConfig(**sc_dict) if sc_dict else SceneConfig()
        raw_characters = body.get("characters", [])
    else:
        return JSONResponse({"ok": False, "error": "Either prompt or worldConfig is required"}, status_code=400)

    # Create world in DB
    try:
        w = await ws.create_world(workspace_id, world_config, scene_config)
        world_id = w["id"]
    except Exception as e:
        # Workspace may not exist in Python DB (Next.js creates workspaces in its own DB)
        # Fallback: auto-create workspace + human agent so world creation can proceed
        try:
            from db import AsyncSessionLocal
            from sqlalchemy import text
            async with AsyncSessionLocal() as s:
                async with s.begin():
                    await s.execute(text(
                        "INSERT INTO workspaces (id, name) VALUES (:id, 'Auto-created') ON CONFLICT (id) DO NOTHING"
                    ), {"id": workspace_id})
                    # Also create a human agent (required for create_sub_agent_with_p2p)
                    human_id = str(uuid.uuid4())
                    await s.execute(text(
                        "INSERT INTO agents (id, workspace_id, role, llm_history) "
                        "VALUES (:id, :ws, 'human', '[]'::jsonb) ON CONFLICT (id) DO NOTHING"
                    ), {"id": human_id, "ws": workspace_id})
            w = await ws.create_world(workspace_id, world_config, scene_config)
            world_id = w["id"]
        except Exception as e2:
            return JSONResponse({"ok": False, "error": f"Failed to create world: {e2}"}, status_code=500)

    # Create agent entries for each character
    agent_map = {}  # char_0 → agent_id
    for i, c in enumerate(raw_characters or []):
        if not isinstance(c, dict):
            continue
        from store import create_sub_agent_with_p2p
        try:
            agent_res = await store.create_sub_agent_with_p2p(
                workspace_id, workspace_id,  # creator is human
                str(c.get("role", f"character_{i}")),
                guidance=str(c.get("personality", c.get("motivation", ""))),
            )
            agent_id = agent_res["agentId"]
        except Exception as char_err:
            print(f"[world/create] Failed to create agent for char {i}: {char_err}")
            continue
        char_key = f"char_{i}"
        agent_map[char_key] = agent_id

        # Initialize world state
        anchor = c.get("anchor")
        start_pos = "main_area"
        await ws.init_agent_world_state(agent_id, world_id, location=start_pos)
        get_runtime().ensure_runner(agent_id)

    # Kick off map image generation in the background (Doubao Seedream, ~80s).
    # Result URL is written to world_globals so world_state can surface it; the
    # frontend picks it up on its next poll / SSE refresh. Does not block the response.
    map_description = ""
    if body.get("prompt"):
        map_description = (result.get("design") or {}).get("map_description", "") if "result" in dir() else ""
    elif body.get("mapDescription"):
        map_description = body["mapDescription"]
    if map_description:
        asyncio.create_task(_generate_and_store_map(world_id, map_description))

    return {
        "ok": True,
        "worldId": world_id,
        "agentMap": agent_map,
        "characterCount": len(raw_characters or []),
        "mapGenerating": bool(map_description),
    }


@app.post("/api/world/activate")
async def world_activate(body: dict):
    """Activate (start) a world's tick loop.
    body: { worldId: str }
    """
    from world_engine import WorldEngine
    from world_types import WorldCharacterProfile, CharacterAnchor, WorldConfig, SceneConfig, LocationConfig, ObjectRuntimeState, InteractionConfig, WorldActionConfig, MainAreaPointConfig
    import world_store as ws

    world_id = (body.get("worldId") or "").strip()
    if not world_id:
        return JSONResponse({"ok": False, "error": "worldId is required"}, status_code=400)

    try:
        w = await ws.get_world(world_id)
        if not w:
            return JSONResponse({"ok": False, "error": "World not found"}, status_code=404)
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"get_world failed: {e}"}, status_code=500)

    # Build agent profiles from agent_world_state rows
    world_config_dict = w["world_config"]
    world_config = WorldConfig(
        locations=[LocationConfig(**l) for l in world_config_dict.get("locations", [])],
        objects=[ObjectRuntimeState(
            id=o["id"], name=o["name"],
            interactions=[InteractionConfig(**ir) for ir in o.get("interactions", [])],
        ) for o in world_config_dict.get("objects", [])],
        world_actions=[WorldActionConfig(**wa) for wa in world_config_dict.get("world_actions", [])],
        main_area_points=[MainAreaPointConfig(**pt) for pt in world_config_dict.get("main_area_points", [])],
        adjacencies=world_config_dict.get("adjacencies", {}),
    )
    sc_dict = w["scene_config"]
    scene_config = SceneConfig(**sc_dict) if sc_dict else SceneConfig()

    # Get all agents in this world
    agent_states = await ws.get_all_agent_world_states(world_id)
    agent_profiles = {}
    for st in agent_states:
        agent_profiles[st.agent_id] = WorldCharacterProfile(
            id=st.agent_id, name=f"Agent_{st.agent_id[:8]}", role="character",
        )

    from store import send_message as store_send_message
    from events import emit_agent

    # --- Wire world group: ticks flow as IM messages, waking agents ---
    defaults = await store.ensure_workspace_defaults(w["workspace_id"])
    human_id = defaults["humanAgentId"]
    all_members = list(agent_profiles.keys())
    if human_id not in all_members:
        all_members.append(human_id)
    world_group_id = await store.find_latest_exact_group_id(w["workspace_id"], all_members)
    if not world_group_id:
        world_group_id = (await store.create_group(w["workspace_id"], all_members, "World"))["id"]

    async def _world_send(group_id, sender_id, content):
        sent = await store.send_message(group_id, sender_id, content, "text")
        ws_id = await store.get_group_workspace_id(group_id)
        members = await store.list_group_member_ids(group_id)
        ui_bus.emit(ws_id, "ui.message.created", {
            "workspaceId": ws_id, "groupId": group_id, "memberIds": members,
            "message": {"id": sent["id"], "senderId": sender_id, "sendTime": sent["sendTime"]},
        })

    engine = WorldEngine(
        world_id=world_id,
        workspace_id=w["workspace_id"],
        world_config=world_config,
        scene_config=scene_config,
        agent_profiles=agent_profiles,
        wake_agent_cb=lambda aid, reason: get_runtime().wake_agent(aid, reason),
        ensure_runner_cb=lambda aid: get_runtime().ensure_runner(aid),
        send_message_cb=_world_send,
    )
    engine._world_group_id = world_group_id

    # Set game time from DB
    engine.game_time.day = w["game_day"]
    engine.game_time.tick = w["game_tick"]

    _engines[world_id] = engine
    await engine.start(interval_seconds=5.0)

    return {"ok": True, "worldId": world_id, "status": "running",
            "gameDay": w["game_day"], "gameTick": w["game_tick"]}


@app.post("/api/world/pause")
async def world_pause(body: dict):
    world_id = (body.get("worldId") or "").strip()
    engine = _engines.get(world_id)
    if not engine:
        return JSONResponse({"ok": False, "error": "Engine not running"}, status_code=404)
    await engine.pause()
    return {"ok": True, "status": "paused"}


@app.post("/api/world/resume")
async def world_resume(body: dict):
    world_id = (body.get("worldId") or "").strip()
    engine = _engines.get(world_id)
    if not engine:
        return JSONResponse({"ok": False, "error": "Engine not found"}, status_code=404)
    await engine.resume()
    return {"ok": True, "status": "running"}


@app.get("/api/world/state")
async def world_state(worldId: str, workspaceId: str | None = None):
    """Get full world state snapshot (locations, objects, agent positions, recent events).

    If workspaceId is provided instead of worldId, auto-detect the active world for that workspace.
    """
    import world_store as ws

    # Auto-detect: if worldId is "detect", find active world by workspace
    if worldId == "detect" and workspaceId:
        w = await ws.get_active_world(workspaceId)
        if not w:
            return JSONResponse({"ok": False, "error": "No active world found for this workspace"}, status_code=404)
        worldId = w["id"]
    elif not worldId or worldId == "detect":
        return JSONResponse({"ok": False, "error": "Either worldId or workspaceId is required"}, status_code=400)

    w = await ws.get_world(worldId)
    if not w:
        return JSONResponse({"ok": False, "error": "World not found"}, status_code=404)

    agent_states = await ws.get_all_agent_world_states(worldId)
    recent_events = await ws.query_events(worldId, limit=50)
    map_image_url = await ws.get_global(worldId, "map_image_url")

    # Enrich each agent state with its role/name from the agents table
    from db import AsyncSessionLocal as _ALS
    from sqlalchemy import text as _tx
    agent_roles = {}
    if agent_states:
        async with _ALS() as _s:
            agent_ids = [st.agent_id for st in agent_states]
            _rows = (await _s.execute(
                _tx("SELECT id, role FROM agents WHERE id = ANY(:ids)"),
                {"ids": agent_ids},
            )).all()
            agent_roles = {str(r.id): r.role for r in _rows}

    from dataclasses import asdict  # noqa: F811
    _agents_out = []
    for st in agent_states:
        _d = _snake_to_camel(asdict(st))
        role = agent_roles.get(st.agent_id, "character")
        _d["role"] = role
        _d["name"] = role
        _agents_out.append(_d)

    return {
        "ok": True,
        "worldId": worldId,
        "gameDay": w["game_day"],
        "gameTick": w["game_tick"],
        "status": w["status"],
        "worldConfig": w["world_config"],
        "imageUrl": map_image_url,
        "agents": _agents_out,
        "recentEvents": [_snake_to_camel(asdict(ev)) for ev in recent_events],
    }


@app.get("/api/world/stream")
async def world_stream(worldId: str, request: Request):
    """SSE stream of world tick events."""
    if not worldId:
        return JSONResponse({"error": "worldId required"}, status_code=400)

    async def gen():
        q, unsub = world_bus.subscribe(worldId)
        last_ping = time.time()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=1.0)
                    yield f"id: {evt['id']}\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    if time.time() - last_ping > 15:
                        yield ": ping\n\n"
                        last_ping = time.time()
        finally:
            unsub()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})


@app.post("/api/world/god/broadcast")
async def world_god_broadcast(body: dict):
    """God mode: broadcast an event to all agents in the world.
    body: { worldId: str, content: str, scope?: str, writeMemory?: bool }
    """
    import world_store as ws
    from world_types import WorldEvent
    import uuid as _uuid

    world_id = (body.get("worldId") or "").strip()
    content = (body.get("content") or "").strip()
    if not world_id or not content:
        return JSONResponse({"ok": False, "error": "worldId and content required"}, status_code=400)

    w = await ws.get_world(world_id)
    if not w:
        return JSONResponse({"ok": False, "error": "World not found"}, status_code=404)

    gt = GameTime(day=w["game_day"], tick=w["game_tick"])
    scope = body.get("scope", "global")
    location = scope[9:] if scope.startswith("location:") else "global"

    ev = WorldEvent(
        id=str(_uuid.uuid4()),
        world_id=world_id,
        game_day=gt.day,
        game_tick=gt.tick,
        type="event_triggered",
        location=location,
        data={"description": content, "source": "god"},
        tags=["god", "broadcast"],
    )
    await ws.append_event(ev)
    world_bus.emit(world_id, "god.broadcast", {
        "worldId": world_id, "content": content, "scope": scope,
    })

    # Optionally write memory to agents in scope
    memory_count = 0
    if body.get("writeMemory", True):
        engine = _engines.get(world_id)
        if engine:
            for agent_id in engine.agent_profiles:
                await engine.memory_manager.add_memory(
                    character_id=agent_id,
                    type="observation",
                    content=f"[广播] {content}",
                    game_time=gt,
                    importance=5,
                    emotional_intensity=2,
                    tags=["god", "broadcast"],
                )
                memory_count += 1

    return {"ok": True, "memoryWrittenTo": memory_count}


@app.post("/api/world/god/whisper")
async def world_god_whisper(body: dict):
    """God mode: whisper a memory to a specific agent.
    body: { worldId: str, characterId: str, content: str, importance?: int }
    """
    import world_store as ws

    world_id = (body.get("worldId") or "").strip()
    character_id = (body.get("characterId") or "").strip()
    content = (body.get("content") or "").strip()
    if not all([world_id, character_id, content]):
        return JSONResponse({"ok": False, "error": "worldId, characterId, content required"}, status_code=400)

    engine = _engines.get(world_id)
    if not engine:
        return JSONResponse({"ok": False, "error": "Engine not running"}, status_code=404)

    w = await ws.get_world(world_id)
    gt = GameTime(day=w["game_day"], tick=w["game_tick"])
    importance = int(body.get("importance", 8))
    importance = max(1, min(10, importance))

    mem = await engine.memory_manager.add_memory(
        character_id=character_id,
        type=body.get("type") or "observation",
        content=content,
        game_time=gt,
        importance=importance,
        emotional_intensity=4,
        tags=["god", "whisper"],
    )

    return {"ok": True, "memoryId": mem.id}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=3018, reload=True)
