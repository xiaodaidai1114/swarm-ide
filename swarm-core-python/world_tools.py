"""World tools — registry of world simulation tools exposed to agent LLMs through swarm ReAct loop.

These tools get registered alongside the existing swarm tools (create/send/etc.).
When a workspace enters "world mode", these tools become available to all agents in that workspace.

Each tool is a Python async function with JSON-string-in, JSON-string-out convention,
matching the langgraph_brain @tool pattern.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from world_types import ActionDecision


# ─────────────────────── Tool registry ───────────────────────

# Tools are callable(agent_id: str, args_dict: dict) -> dict  (returns {ok: bool, ...})
_world_tool_registry: dict[str, Callable] = {}


def register(name: str):
    """Decorator to register a world tool function."""
    def decorator(fn):
        _world_tool_registry[name] = fn
        return fn
    return decorator


async def dispatch_world_tool(name: str, args: dict, agent_id: str, engine) -> dict:
    """Dispatch a world tool call. Used in runtime.py and langgraph_brain.py.
    Returns {ok: bool, ...}.
    """
    fn = _world_tool_registry.get(name)
    if not fn:
        return {"ok": False, "error": f"Unknown world tool: {name}"}
    try:
        return await fn(args, agent_id=agent_id, engine=engine)
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ─────────────────────── Tool definitions ───────────────────────

# Each function signature: async def tool_name(args: dict, *, agent_id: str, engine) -> dict

@register("perceive")
async def _perceive(args: dict, *, agent_id: str, engine) -> dict:
    """Get current perception of the world — who is here, what objects, recent changes."""
    p = await engine.perceive_async(agent_id)
    return {"ok": True, "perception": p.to_prompt_text(), "raw": p.__dict__}


@register("act")
async def _act(args: dict, *, agent_id: str, engine) -> dict:
    """Execute a world action. args: {actionType, targetId?, interactionId?, reason?, innerMonologue?}"""
    action_type = (args.get("actionType") or args.get("action_type") or "").strip()
    if not action_type:
        return {"ok": False, "error": "actionType is required"}

    decision = ActionDecision(
        action_type=action_type,
        target_id=args.get("targetId") or args.get("target_id") or "",
        interaction_id=args.get("interactionId") or args.get("interaction_id"),
        reason=args.get("reason") or "",
        inner_monologue=args.get("innerMonologue") or args.get("inner_monologue"),
    )
    events = engine.execute_action(agent_id, decision)
    return {"ok": True, "events": [e.__dict__ for e in events]}


@register("remember")
async def _remember(args: dict, *, agent_id: str, engine) -> dict:
    """Form a new memory. args: {content, importance?, type?, emotionalValence?, emotionalIntensity?}"""
    content = (args.get("content") or "").strip()
    if not content:
        return {"ok": False, "error": "content is required"}
    mem_type = args.get("type") or "observation"
    importance = int(args.get("importance") or 5)
    importance = max(1, min(10, importance))
    ev = float(args.get("emotionalValence") or args.get("emotional_valence") or 0)
    ei = float(args.get("emotionalIntensity") or args.get("emotional_intensity") or 0)
    tags = args.get("tags") or []
    related_chars = args.get("relatedCharacters") or args.get("related_characters") or []
    related_loc = args.get("relatedLocation") or args.get("related_location") or ""

    mem = await engine.memory_manager.add_memory(
        character_id=agent_id,
        type=mem_type,
        content=content,
        game_time=engine.game_time,
        importance=importance,
        emotional_valence=ev,
        emotional_intensity=ei,
        related_characters=related_chars,
        related_location=related_loc,
        tags=tags,
    )
    return {"ok": True, "memory_id": mem.id}


@register("recall")
async def _recall(args: dict, *, agent_id: str, engine) -> dict:
    """Retrieve relevant memories. args: {query?, topK?}"""
    query = (args.get("query") or "").strip()
    top_k = int(args.get("topK") or args.get("top_k") or 5)
    keywords = query.split() if query else []
    memories = await engine.memory_manager.retrieve_memories(
        character_id=agent_id,
        current_time=engine.game_time,
        context_keywords=keywords,
        top_k=top_k,
    )
    return {
        "ok": True,
        "memories": [
            {"id": m.id, "content": m.content, "importance": m.importance,
             "is_long_term": m.is_long_term, "tags": m.tags}
            for m in memories
        ],
    }


@register("get_world_time")
async def _get_world_time(args: dict, *, agent_id: str, engine) -> dict:
    """Get current world time (day, tick)."""
    gt = engine.game_time
    return {"ok": True, "day": gt.day, "tick": gt.tick}


@register("get_location_info")
async def _get_location_info(args: dict, *, agent_id: str, engine) -> dict:
    """Get info about a specific location. args: {locationId}"""
    loc_id = (args.get("locationId") or args.get("location_id") or "").strip()
    if not loc_id:
        return {"ok": False, "error": "locationId is required"}

    world_config = engine.world_config
    locs = [l for l in world_config.locations if l.id == loc_id]
    if not locs:
        return {"ok": False, "error": f"Location {loc_id} not found"}
    loc = locs[0]

    adj = world_config.adjacencies.get(loc_id, [])
    objs = [o for o in world_config.objects if o.id in adj]  # heuristic: objects at this location via adjacency or explicit ids
    return {
        "ok": True,
        "id": loc.id, "name": loc.name, "description": loc.description,
        "type": loc.type, "adjacent_locations": adj,
    }


# ─────────────────────── Tool schemas (OpenAI function format) ───────────────────────

def get_world_tool_schemas() -> list[dict]:
    """Return world-tool function definitions in OpenAI tool schema format.
    These get appended to TOOL_SCHEMAS in runtime.py when world mode is active.
    """
    return [
        {
            "type": "function", "function": {
                "name": "perceive",
                "description": "Look around: get your current location, who is here, what objects are available, and recent environmental changes.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function", "function": {
                "name": "act",
                "description": "Perform a world action: move to a location, interact with an object, talk to someone, or idle. The actionMenu in your perception lists available actions with their IDs and types.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "actionType": {"type": "string", "description": "One of: talk_to, move_to, move_within_main_area, interact_object, world_action, idle"},
                        "targetId": {"type": "string", "description": "Target: character_id / object_id / location_id / action_id"},
                        "interactionId": {"type": "string", "description": "Interaction id (for interact_object / world_action)"},
                        "reason": {"type": "string", "description": "Why you chose this action"},
                        "innerMonologue": {"type": "string", "description": "Internal thought (RP flavor)"},
                    },
                    "required": ["actionType", "reason"],
                },
            },
        },
        {
            "type": "function", "function": {
                "name": "remember",
                "description": "Form a new memory about something that just happened or something you observed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "The memory content (what happened)"},
                        "importance": {"type": "integer", "description": "Importance 1-10 (default 5)"},
                        "type": {"type": "string", "description": "Memory type: observation, experience, reflection, dream, hearsay"},
                        "emotionalValence": {"type": "number", "description": "How positive (-5) or negative (5) the event felt"},
                        "emotionalIntensity": {"type": "number", "description": "How strongly you felt (0-10)"},
                    },
                    "required": ["content"],
                },
            },
        },
        {
            "type": "function", "function": {
                "name": "recall",
                "description": "Search your memories for relevant past experiences.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Keywords to search for in memories"},
                        "topK": {"type": "integer", "description": "Max number of memories to return (default 5)"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function", "function": {
                "name": "get_world_time",
                "description": "Get the current world time (day, tick).",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function", "function": {
                "name": "get_location_info",
                "description": "Get detailed info about a specific location in the world.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "locationId": {"type": "string", "description": "The location id to query"},
                    },
                    "required": ["locationId"],
                },
            },
        },
    ]


# ─────────────────────── Tool names set for tracking ───────────────────────

WORLD_TOOL_NAMES = set(_world_tool_registry.keys())
WORLD_ACTION_TOOL_NAMES = {"act"}  # Tools that cause a world side effect and should be tracked as "did_send"
