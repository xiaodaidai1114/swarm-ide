"""World data store — SQLAlchemy CRUD for all world simulation tables.

Tables: worlds, agent_world_state, memories, world_events, world_globals
Equivalent to WorldX's store/db.ts + memory-store.ts + character-state-store.ts + event-store.ts
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from db import AsyncSessionLocal
from world_types import (
    GameTime, WorldConfig, SceneConfig, AgentWorldState, MemoryEntry,
    WorldEvent, MemoryType, SimEventType,
)


# ─────────────────────── helpers ───────────────────────

def _uid() -> str:
    return str(uuid.uuid4())


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if isinstance(dt, datetime) else dt


def _s(v: Any) -> str | None:
    """Convert uuid.UUID to str (asyncpg returns UUID objects)."""
    return str(v) if v is not None else None


def _parse_jsonb(v: Any, default: list | dict | None = None) -> list | dict:
    """JSONB may come back as str or native. Normalize."""
    if v is None:
        return default if default is not None else []
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return default if default is not None else []
    return v if isinstance(v, (list, dict)) else (default if default is not None else [])


# ─────────────────────── worlds table ───────────────────────

async def create_world(
    workspace_id: str,
    world_config: WorldConfig | None = None,
    scene_config: SceneConfig | None = None,
    world_id: str | None = None,
) -> dict:
    """Insert a new world row. Returns {id, workspace_id, game_day, game_tick}."""
    w_id = world_id or _uid()
    wc = world_config or WorldConfig()
    sc = scene_config or SceneConfig()
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                """INSERT INTO worlds (id, workspace_id, world_config, scene_config, status, game_day, game_tick)
                   VALUES (:id, :ws, CAST(:wc AS jsonb), CAST(:sc AS jsonb), 'idle', 1, 0)
                   ON CONFLICT (id) DO UPDATE SET workspace_id=:ws, world_config=CAST(:wc AS jsonb), scene_config=CAST(:sc AS jsonb)"""
            ),
            {
                "id": w_id, "ws": workspace_id,
                "wc": json.dumps(_dataclass_to_dict(wc)),
                "sc": json.dumps(_dataclass_to_dict(sc)),
            },
        )
        await s.commit()
    return {"id": w_id, "workspace_id": workspace_id, "game_day": 1, "game_tick": 0}


async def get_world(world_id: str) -> dict | None:
    """Load world row as dict."""
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text("SELECT * FROM worlds WHERE id=:id"), {"id": world_id},
        )).first()
    if not r:
        return None
    return {
        "id": _s(r.id), "workspace_id": _s(r.workspace_id),
        "scene_config": _parse_jsonb(r.scene_config, {}),
        "world_config": _parse_jsonb(r.world_config, {}),
        "status": r.status, "game_day": r.game_day, "game_tick": r.game_tick,
        "created_at": _iso(r.created_at),
    }


async def get_active_world(workspace_id: str) -> dict | None:
    """Get the active world for a workspace (status != 'idle')."""
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text(
                "SELECT * FROM worlds WHERE workspace_id=:ws AND status != 'idle' "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"ws": workspace_id},
        )).first()
    if not r:
        return None
    return {
        "id": _s(r.id), "workspace_id": _s(r.workspace_id),
        "scene_config": _parse_jsonb(r.scene_config, {}),
        "world_config": _parse_jsonb(r.world_config, {}),
        "status": r.status, "game_day": r.game_day, "game_tick": r.game_tick,
        "created_at": _iso(r.created_at),
    }


async def update_world_status(world_id: str, status: str) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(text("UPDATE worlds SET status=:st WHERE id=:id"), {"st": status, "id": world_id})
        await s.commit()


async def advance_world_tick(world_id: str, ticks_per_scene: int = 72) -> dict:
    """Advance day/tick for a world. Returns {previous_time, current_time, did_advance_day}.
    Side effect: if tick exceeds max, start a new day.
    """
    async with AsyncSessionLocal() as s:
        async with s.begin():
            r = (await s.execute(
                text("SELECT game_day, game_tick, scene_config FROM worlds WHERE id=:id FOR UPDATE"),
                {"id": world_id},
            )).first()
            if not r:
                raise KeyError(f"World {world_id} not found")

            prev = GameTime(day=r.game_day, tick=r.game_tick)
            sc = _parse_jsonb(r.scene_config, {}) or {}
            max_ticks = sc.get("maxTicks", ticks_per_scene)
            multi_day = bool(sc.get("multiDay", False))
            new_tick = prev.tick + 1
            new_day = prev.day
            did_advance_day = False

            if new_tick > max_ticks:
                if multi_day:
                    new_tick = 0
                    new_day += 1
                    did_advance_day = True
                else:
                    new_tick = max_ticks  # cap at end of scene

            await s.execute(
                text("UPDATE worlds SET game_day=:day, game_tick=:tick WHERE id=:id"),
                {"day": new_day, "tick": new_tick, "id": world_id},
            )

    return {
        "previous_time": {"day": prev.day, "tick": prev.tick},
        "current_time": {"day": new_day, "tick": new_tick},
        "did_advance_day": did_advance_day,
    }


async def get_world_game_time(world_id: str) -> GameTime:
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text("SELECT game_day, game_tick FROM worlds WHERE id=:id"), {"id": world_id},
        )).first()
    return GameTime(day=r.game_day if r else 1, tick=r.game_tick if r else 0)


# ─────────────────────── agent_world_state table ───────────────────────

async def init_agent_world_state(
    agent_id: str, world_id: str, location: str = "main_area",
    main_area_point_id: str | None = None,
) -> None:
    """INSERT OR IGNORE for an agent's world state."""
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                """INSERT INTO agent_world_state (agent_id, world_id, location, main_area_point_id)
                   VALUES (:aid, :wid, :loc, :pt) ON CONFLICT (agent_id) DO NOTHING"""
            ),
            {"aid": agent_id, "wid": world_id, "loc": location, "pt": main_area_point_id},
        )
        await s.commit()


async def get_agent_world_state(agent_id: str) -> AgentWorldState | None:
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text("SELECT * FROM agent_world_state WHERE agent_id=:aid"), {"aid": agent_id},
        )).first()
    if not r:
        return None
    return AgentWorldState(
        agent_id=_s(r.agent_id) or "",
        world_id=_s(r.world_id) or "",
        location=r.location or "main_area",
        main_area_point_id=r.main_area_point_id,
        current_action=r.current_action,
        current_action_target=r.current_action_target,
        action_start_tick=r.action_start_tick or 0,
        action_end_tick=r.action_end_tick or 0,
        emotion_valence=float(r.emotion_valence) if r.emotion_valence is not None else 1.0,
        emotion_arousal=float(r.emotion_arousal) if r.emotion_arousal is not None else 3.0,
        curiosity=float(r.curiosity) if r.curiosity is not None else 80.0,
        energy=float(r.energy) if r.energy is not None else 100.0,
        hunger=float(r.hunger) if r.hunger is not None else 100.0,
        social=float(r.social) if r.social is not None else 100.0,
    )


async def update_agent_world_state(agent_id: str, patch: dict[str, Any]) -> None:
    """Dynamic partial UPDATE for agent_world_state. Only non-None fields are updated."""
    if not patch:
        return
    allowed = {
        "location", "main_area_point_id", "current_action", "current_action_target",
        "action_start_tick", "action_end_tick", "emotion_valence", "emotion_arousal",
        "curiosity", "energy", "hunger", "social",
    }
    set_clauses = []
    params = {"aid": agent_id}
    for k, v in patch.items():
        if k not in allowed or v is None:
            continue
        set_clauses.append(f"{k}=:{k}")
        params[k] = v
    if not set_clauses:
        return
    sql = f"UPDATE agent_world_state SET {', '.join(set_clauses)} WHERE agent_id=:aid"
    async with AsyncSessionLocal() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def get_all_agent_world_states(world_id: str) -> list[AgentWorldState]:
    """Get all agent states for a world."""
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            text("SELECT * FROM agent_world_state WHERE world_id=:wid"), {"wid": world_id},
        )).all()
    return [_row_to_agent_state(r) for r in rows]


async def get_characters_at_location(world_id: str, location: str) -> list[AgentWorldState]:
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            text(
                "SELECT * FROM agent_world_state WHERE world_id=:wid AND location=:loc"
            ),
            {"wid": world_id, "loc": location},
        )).all()
    return [_row_to_agent_state(r) for r in rows]


def _row_to_agent_state(r) -> AgentWorldState:
    return AgentWorldState(
        agent_id=_s(r.agent_id) or "",
        world_id=_s(r.world_id) or "",
        location=r.location or "main_area",
        main_area_point_id=r.main_area_point_id,
        current_action=r.current_action,
        current_action_target=r.current_action_target,
        action_start_tick=r.action_start_tick or 0,
        action_end_tick=r.action_end_tick or 0,
        emotion_valence=float(r.emotion_valence) if r.emotion_valence is not None else 1.0,
        emotion_arousal=float(r.emotion_arousal) if r.emotion_arousal is not None else 3.0,
        curiosity=float(r.curiosity) if r.curiosity is not None else 80.0,
        energy=float(r.energy) if r.energy is not None else 100.0,
        hunger=float(r.hunger) if r.hunger is not None else 100.0,
        social=float(r.social) if r.social is not None else 100.0,
    )


# ─────────────────────── memories table ───────────────────────

async def insert_memory(mem: MemoryEntry) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                """INSERT INTO memories (id, character_id, type, content, game_day, game_tick,
                   importance, emotional_valence, emotional_intensity, related_characters,
                   related_location, related_objects, tags, decay_factor, access_count, is_long_term)
                   VALUES (:id, :cid, :type, :content, :day, :tick, :imp, :ev, :ei,
                   CAST(:rc AS jsonb), :rl, CAST(:ro AS jsonb), CAST(:tags AS jsonb),
                   :df, :ac, :lt)"""
            ),
            {
                "id": mem.id, "cid": mem.character_id, "type": mem.type, "content": mem.content,
                "day": mem.game_day, "tick": mem.game_tick, "imp": mem.importance,
                "ev": mem.emotional_valence, "ei": mem.emotional_intensity,
                "rc": json.dumps(mem.related_characters), "rl": mem.related_location,
                "ro": json.dumps(mem.related_objects), "tags": json.dumps(mem.tags),
                "df": mem.decay_factor, "ac": mem.access_count,
                "lt": 1 if mem.is_long_term else 0,
            },
        )
        await s.commit()


async def has_memory(
    character_id: str, type: str, content: str, game_day: int, game_tick: int,
) -> bool:
    """Dedup check (exact match on 5 fields). Used by character-manager init."""
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text(
                "SELECT 1 FROM memories WHERE character_id=:cid AND type=:type "
                "AND content=:c AND game_day=:d AND game_tick=:t LIMIT 1"
            ),
            {"cid": character_id, "type": type, "c": content, "d": game_day, "t": game_tick},
        )).first()
    return r is not None


async def get_memories_by_character(
    character_id: str,
    is_long_term: bool | None = None,
    min_importance: int | None = None,
    types: list[MemoryType] | None = None,
    limit: int | None = None,
) -> list[MemoryEntry]:
    """Fetch memories for a character with optional filters.
    Equivalent to WorldX memory-store getMemoriesByCharacter.
    """
    clauses = ["character_id=:cid"]
    params: dict = {"cid": character_id}
    if is_long_term is not None:
        clauses.append("is_long_term=:lt")
        params["lt"] = 1 if is_long_term else 0
    if min_importance is not None:
        clauses.append("importance >= :min_imp")
        params["min_imp"] = min_importance
    if types:
        clauses.append("type IN :types")
        params["types"] = tuple(types)
    where = " AND ".join(clauses)
    sql = f"SELECT * FROM memories WHERE {where} ORDER BY game_day DESC, game_tick DESC"
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text(sql), params)).all()
    return [_row_to_memory(r) for r in rows]


async def update_memory(memory_id: str, patch: dict[str, Any]) -> None:
    """Dynamic partial UPDATE for a memory row."""
    if not patch:
        return
    # Map field names to column names
    col_map = {
        "importance": "importance", "access_count": "access_count",
        "is_long_term": "is_long_term", "decay_factor": "decay_factor",
        "tags": "tags", "content": "content",
        "emotional_valence": "emotional_valence",
        "emotional_intensity": "emotional_intensity",
    }
    set_clauses = []
    params: dict = {"id": memory_id}
    for k, v in patch.items():
        col = col_map.get(k)
        if not col:
            continue
        set_clauses.append(f"{col}=:{k}")
        # JSON-serialize arrays
        if k == "tags" and isinstance(v, list):
            params[k] = json.dumps(v)
        elif k == "is_long_term" and isinstance(v, bool):
            params[k] = 1 if v else 0
        else:
            params[k] = v
    if not set_clauses:
        return
    sql = f"UPDATE memories SET {', '.join(set_clauses)} WHERE id=:id"
    async with AsyncSessionLocal() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def delete_memory(memory_id: str) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(text("DELETE FROM memories WHERE id=:id"), {"id": memory_id})
        await s.commit()


def _row_to_memory(r) -> MemoryEntry:
    return MemoryEntry(
        id=_s(r.id) or "",
        character_id=_s(r.character_id) or "",
        type=r.type,
        content=r.content or "",
        game_day=int(r.game_day) if r.game_day else 1,
        game_tick=int(r.game_tick) if r.game_tick else 0,
        importance=int(r.importance) if r.importance is not None else 5,
        emotional_valence=float(r.emotional_valence) if r.emotional_valence is not None else 0.0,
        emotional_intensity=float(r.emotional_intensity) if r.emotional_intensity is not None else 0.0,
        related_characters=_parse_jsonb(r.related_characters, []) or [],
        related_location=r.related_location or "",
        related_objects=_parse_jsonb(r.related_objects, []) or [],
        tags=_parse_jsonb(r.tags, []) or [],
        decay_factor=float(r.decay_factor) if r.decay_factor is not None else 1.0,
        access_count=int(r.access_count) if r.access_count is not None else 0,
        is_long_term=bool(r.is_long_term) if r.is_long_term is not None else False,
    )


# ─────────────────────── world_events table ───────────────────────

async def append_event(ev: WorldEvent) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                """INSERT INTO world_events (id, world_id, game_day, game_tick, type, actor_id,
                   target_id, location, data, tags)
                   VALUES (:id, :wid, :day, :tick, :type, :aid, :tid, :loc,
                   CAST(:data AS jsonb), CAST(:tags AS jsonb))"""
            ),
            {
                "id": ev.id, "wid": ev.world_id, "day": ev.game_day, "tick": ev.game_tick,
                "type": ev.type, "aid": ev.actor_id, "tid": ev.target_id,
                "loc": ev.location, "data": json.dumps(ev.data), "tags": json.dumps(ev.tags),
            },
        )
        await s.commit()


async def query_events(
    world_id: str,
    actor_id: str | None = None,
    type: str | None = None,
    location: str | None = None,
    from_day: int | None = None,
    from_tick: int | None = None,
    to_day: int | None = None,
    to_tick: int | None = None,
    limit: int = 200,
) -> list[WorldEvent]:
    """Flexible event query. All filters are optional."""
    clauses = ["world_id=:wid"]
    params: dict = {"wid": world_id}
    if actor_id:
        clauses.append("actor_id=:aid")
        params["aid"] = actor_id
    if type:
        clauses.append("type=:type")
        params["type"] = type
    if location:
        clauses.append("location=:loc")
        params["loc"] = location
    if from_day is not None and from_tick is not None and to_day is not None and to_tick is not None:
        clauses.append("""(
            (game_day > :from_day AND game_day < :to_day) OR
            (game_day = :from_day AND game_day = :to_day AND game_tick BETWEEN :from_tick AND :to_tick) OR
            (game_day = :from_day AND game_day < :to_day AND game_tick >= :from_tick) OR
            (game_day > :from_day AND game_day = :to_day AND game_tick <= :to_tick)
        )""")
        params.update({"from_day": from_day, "from_tick": from_tick, "to_day": to_day, "to_tick": to_tick})
    where = " AND ".join(clauses)
    sql = f"SELECT * FROM world_events WHERE {where} ORDER BY game_day DESC, game_tick DESC LIMIT {int(limit)}"
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text(sql), params)).all()
    return [_row_to_event(r) for r in rows]


def _row_to_event(r) -> WorldEvent:
    return WorldEvent(
        id=_s(r.id) or "",
        world_id=_s(r.world_id) or "",
        game_day=int(r.game_day) if r.game_day else 1,
        game_tick=int(r.game_tick) if r.game_tick else 0,
        type=r.type,
        actor_id=_s(r.actor_id),
        target_id=_s(r.target_id) if r.target_id else None,
        location=r.location or "",
        data=_parse_jsonb(r.data, {}) or {},
        tags=_parse_jsonb(r.tags, []) or [],
    )


# ─────────────────────── world_globals table ───────────────────────

async def set_global(world_id: str, key: str, value: str) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                "INSERT INTO world_globals (world_id, key, value) VALUES (:wid, :key, :val) "
                "ON CONFLICT (world_id, key) DO UPDATE SET value=:val"
            ),
            {"wid": world_id, "key": key, "val": value},
        )
        await s.commit()


async def get_global(world_id: str, key: str) -> str | None:
    async with AsyncSessionLocal() as s:
        r = (await s.execute(
            text("SELECT value FROM world_globals WHERE world_id=:wid AND key=:key"),
            {"wid": world_id, "key": key},
        )).first()
    return r.value if r else None


async def delete_global(world_id: str, key: str) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text("DELETE FROM world_globals WHERE world_id=:wid AND key=:key"),
            {"wid": world_id, "key": key},
        )
        await s.commit()


# ─────────────────────── helpers ───────────────────────

def _dataclass_to_dict(obj: Any) -> dict:
    """Simple recursive dataclass→dict using asdict, but handle nested dataclasses."""
    from dataclasses import asdict, is_dataclass
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, list):
        return [_dataclass_to_dict(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _dataclass_to_dict(v) for k, v in obj.items()}
    return obj
