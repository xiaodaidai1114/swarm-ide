"""World Designer — Python port of WorldX orchestrator (world-designer + world-design-utils + config-generator).

Accepts a one-sentence user prompt, calls the LLM with the design-world prompt template,
normalizes the output, and produces a ready-to-use WorldConfig + agent profiles dict.
"""
from __future__ import annotations

import json
import re
import os
from typing import Any

from openai import AsyncOpenAI

from world_types import (
    WorldConfig, SceneConfig, LocationConfig, WorldActionConfig,
    ObjectRuntimeState, InteractionConfig, InteractionEffect,
    WorldCharacterProfile, CharacterAnchor, MainAreaPointConfig,
)
from config import settings


# ─────────────────────── Load prompt template ───────────────────────

_PROMPT_DIR = os.path.join(os.path.dirname(__file__), "world_prompts")

def _load_template(name: str = "design_world.md") -> str:
    path = os.path.join(_PROMPT_DIR, name)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    # Fallback: return built-in minimal template
    return _BUILTIN_TEMPLATE


# Minimal built-in fallback template in case the file is missing
_BUILTIN_TEMPLATE = """你是一个 AI 社交模拟的世界设计师。根据用户描述，设计一个微型世界。
用户描述：{{userPrompt}}
输出 JSON（不要用 markdown 代码块），包含: worldName, worldDescription, worldSocialContext,
mapDescription, sceneType, timeConfig, worldActions, regions, interactiveElements, characters。
每个字段按要求填写。仅输出合法 JSON。"""


# ─────────────────────── JSON extraction ───────────────────────

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?```", re.DOTALL)
_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> str:
    """Extract JSON from LLM output (may be wrapped in ```json ... ``` or have trailing text)."""
    # Try code blocks first
    m = _JSON_BLOCK_RE.search(text)
    if m:
        return m.group(1).strip()
    # Try bare JSON object
    m = _JSON_OBJ_RE.search(text)
    if m:
        return m.group(0).strip()
    return text.strip()


# ─────────────────────── Normalization (port of world-design-utils) ───────────────────────

def _clamp_duration(value: Any, fallback: int = 2) -> int:
    try:
        v = int(value)
        return max(1, v) if v > 0 else fallback
    except (ValueError, TypeError):
        return fallback


def _normalize_effects(effects: list | None, fallback_need: str = "curiosity", fallback_delta: int = 5) -> list[dict]:
    if not effects:
        return [{"type": "character_need", "target": fallback_need, "value": fallback_delta}]
    result = []
    for e in effects:
        if isinstance(e, str):
            # LLM returned a string effect — treat as interaction name
            result.append({"type": "character_need", "target": fallback_need, "value": fallback_delta})
        elif isinstance(e, dict):
            result.append({
                "type": e.get("type", "character_need"),
                "target": e.get("target") or e.get("need") or e.get("key") or fallback_need,
                "value": e.get("value") if e.get("value") is not None
                          else e.get("delta", fallback_delta),
            })
    return result or [{"type": "character_need", "target": fallback_need, "value": fallback_delta}]


def _normalize_interaction(inter: dict, fallback_id: str, fallback_name: str) -> dict:
    if not isinstance(inter, dict):
        # LLM sometimes returns interactions as strings — treat as name
        return {
            "id": str(inter).replace(" ", "_"),
            "name": str(inter),
            "description": str(inter),
            "duration": 2,
            "effects": [{"type": "character_need", "target": "curiosity", "value": 3}],
            "repeatable": True,
        }
    rid = inter.get("id") or fallback_id
    result = {
        "id": rid,
        "name": inter.get("name") or fallback_name or rid,
        "description": inter.get("description", ""),
        "duration": _clamp_duration(inter.get("duration"), 2),
        "effects": _normalize_effects(inter.get("effects")),
        "repeatable": inter.get("repeatable", True),
    }
    if inter.get("requiresAnchor") is True:
        result["requiresAnchor"] = True
    return result


def _infer_region_type(region: dict) -> str:
    t = region.get("type", "")
    if t in ("building", "outdoor"):
        return t
    haystack = f"{region.get('id','')} {region.get('name','')} {region.get('description','')}".lower()
    outdoor_kw = ["garden","farm","field","plaza","street","market","bridge","pier","dock","yard","river","path","road","square","广场","街","桥","码头","农田","花园","庭院","摊"]
    return "outdoor" if any(k in haystack for k in outdoor_kw) else "building"


def _normalize_region(region: dict, index: int) -> dict:
    if not isinstance(region, dict):
        return {"id": f"region_{index+1}", "name": str(region), "description": "", "type": "building", "enterable": True,
                "shapeConstraint": "rectangular", "placementHint": "", "visualDescription": "",
                "expectedObjects": [], "interactions": []}
    t = _infer_region_type(region)
    rid = region.get("id") or f"region_{index+1}"
    name = region.get("name") or rid
    enterable = region.get("enterable", t == "building")
    interactions = [
        _normalize_interaction(ir, f"{rid}_action_{ji+1}", (ir if isinstance(ir, str) else ir.get("name")) or f"{name}行动")
        for ji, ir in enumerate(region.get("interactions") or [])
    ]
    return {
        "id": rid, "name": name,
        "description": region.get("description", ""),
        "type": t, "enterable": enterable,
        "shapeConstraint": region.get("shapeConstraint") or ("rectangular" if enterable else "flexible"),
        "placementHint": region.get("placementHint", ""),
        "visualDescription": region.get("visualDescription", ""),
        "expectedObjects": region.get("expectedObjects") or [],
        "interactions": interactions,
    }


def _normalize_world_action(action: dict, index: int) -> dict:
    fid = action.get("id") or f"world_action_{index+1}"
    inter = _normalize_interaction(action, fid, action.get("name") or fid)
    inter["description"] = action.get("description", inter.get("description", ""))
    return inter


def _normalize_interactive_element(el: dict, index: int) -> dict:
    if not isinstance(el, dict):
        return {"id": f"element_{index+1}", "name": str(el), "description": "", "visualDescription": "", "placementHint": "", "interactions": []}
    rid = el.get("id") or f"element_{index+1}"
    name = el.get("name") or rid
    interactions = [
        _normalize_interaction(ir, f"{rid}_action_{ji+1}", (ir if isinstance(ir, str) else ir.get("name")) or f"{name}互动")
        for ji, ir in enumerate(el.get("interactions") or [])
    ]
    return {
        "id": rid, "name": name,
        "description": el.get("description", ""),
        "visualDescription": el.get("visualDescription", ""),
        "placementHint": el.get("placementHint", ""),
        "interactions": interactions,
    }


def _normalize_anchor(anchor: dict | None | bool | str) -> dict | None:
    """Normalize anchor from LLM output. The LLM often returns True/False instead of null/object."""
    if not anchor or anchor is True or anchor is False:
        return None
    if isinstance(anchor, str):
        # LLM returned a string like 'counter' — treat as element anchor
        return {"type": "element", "target_id": anchor}
    if not isinstance(anchor, dict):
        return None
    t = anchor.get("type")
    tid = anchor.get("targetId")
    if t in ("region", "element") and isinstance(tid, str) and tid:
        return {"type": t, "target_id": tid}
    return None


def _parse_time_to_minutes(time_str: str) -> int:
    try:
        parts = time_str.split(":")
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
        return h * 60 + m
    except (ValueError, IndexError):
        return 0


def normalize_world_design(raw: dict) -> dict:
    """Normalize an LLM world design into a stable internal format."""
    regions = [
        _normalize_region(r, i)
        for i, r in enumerate(raw.get("regions") or raw.get("locations") or [])
    ]
    world_actions = [
        _normalize_world_action(a, i)
        for i, a in enumerate(raw.get("worldActions") or [])
    ]
    interactive_elements = [
        _normalize_interactive_element(e, i)
        for i, e in enumerate(raw.get("interactiveElements") or [])
    ]
    characters = [
        {**c, "anchor": _normalize_anchor(c.get("anchor"))}
        for c in (raw.get("characters") or [])
    ]

    scene_type = raw.get("sceneType", "closed")
    if scene_type not in ("open", "closed"):
        scene_type = "closed"

    tc = raw.get("timeConfig") or {}
    start_time = tc.get("startTime", "08:00")
    display_format = tc.get("displayFormat", "modern")
    tick_duration = 15  # minutes per tick

    max_ticks = None
    if scene_type == "open":
        end_time = tc.get("endTime", "")
        if end_time:
            start_min = _parse_time_to_minutes(start_time)
            end_min = _parse_time_to_minutes(end_time)
            diff = (end_min - start_min + 24 * 60) % (24 * 60)
            window_min = diff or 24 * 60
            max_ticks = max(1, round(window_min / tick_duration))
        else:
            max_ticks = round((12 * 60) / tick_duration)
    else:
        max_ticks = 72  # closed: full day

    stt = raw.get("sceneTransitionText") or {}
    multi_day = {
        "enabled": scene_type == "open",
        "end_of_day_text": stt.get("endOfDayText", ""),
        "new_day_text": stt.get("newDayText", stt.get("dayTransitionText", "")),
        "next_day_start_time": start_time,
    }

    return {
        "world_name": raw.get("worldName", ""),
        "world_description": raw.get("worldDescription", ""),
        "world_social_context": (raw.get("worldSocialContext") or raw.get("worldDescription") or "").strip(),
        "map_description": raw.get("mapDescription", ""),
        "content_language": raw.get("contentLanguage", "zh"),
        "scene_type": scene_type,
        "time_config": {
            "start_time": start_time,
            "end_time": tc.get("endTime") if scene_type == "open" else None,
            "tick_duration_minutes": tick_duration,
            "max_ticks": max_ticks,
            "display_format": display_format,
        },
        "multi_day": multi_day,
        "map_plan": raw.get("mapPlan") or {},
        "world_actions": world_actions,
        "regions": regions,
        "interactive_elements": interactive_elements,
        "characters": characters,
    }


# ─────────────────────── Build Python configs from normalized design ───────────────────────

def build_world_config(design: dict) -> WorldConfig:
    """Convert normalized design into a WorldConfig ready for WorldEngine."""
    regions = design.get("regions") or []
    elements = design.get("interactive_elements") or []
    world_actions = design.get("world_actions") or []

    # Locations: main_area + each region as a location + each interactive element
    locations = [
        LocationConfig(
            id="main_area",
            name=design.get("world_name", "Main Area"),
            description=design.get("world_description", ""),
            type="main_area",
        )
    ]

    # Regions become enterable locations
    for r in regions:
        locations.append(LocationConfig(
            id=r["id"],
            name=r["name"],
            description=r.get("description", ""),
            type=r.get("type", "room"),
        ))

    # Objects: interactive elements + region objects
    objects = []
    for e in elements:
        interactions = [
            InteractionConfig(
                id=ir["id"],
                name=ir["name"],
                duration=ir.get("duration", 2),
                repeatable=ir.get("repeatable", True),
                requires_anchor=ir.get("requiresAnchor", False),
                effects=[
                    InteractionEffect(
                        type=eff.get("type", "character_need"),
                        target=eff.get("target", "curiosity"),
                        value=eff.get("value", 5),
                    )
                    for eff in ir.get("effects", [])
                ],
            )
            for ir in e.get("interactions", [])
        ]
        objects.append(ObjectRuntimeState(
            id=e["id"],
            name=e["name"],
            interactions=interactions,
        ))

    # World actions
    wactions = [
        WorldActionConfig(
            id=wa["id"],
            name=wa.get("name", wa["id"]),
            duration=wa.get("duration", 2),
            repeatable=wa.get("repeatable", True),
            effects=[
                InteractionEffect(
                    type=eff.get("type", "character_need"),
                    target=eff.get("target", "curiosity"),
                    value=eff.get("value", 5),
                )
                for eff in wa.get("effects", [])
            ],
        )
        for wa in world_actions
    ]

    # Adjacencies: main_area adjacent to all regions; all regions adjacent to main_area
    adjacencies = {"main_area": []}
    for r in regions:
        adjacencies["main_area"].append(r["id"])
        adjacencies[r["id"]] = ["main_area"]

    # Main area points (simple 3×3 grid for interactive elements placement)
    main_area_points = []
    grid_positions = [
        (0.15, 0.15, "南"), (0.50, 0.15, "中"), (0.85, 0.15, "南"),
        (0.15, 0.50, "西"), (0.50, 0.50, "中"), (0.85, 0.50, "东"),
        (0.15, 0.85, "北"), (0.50, 0.85, "北"), (0.85, 0.85, "北"),
    ]
    for i, (x, y, zone) in enumerate(grid_positions):
        main_area_points.append(MainAreaPointConfig(
            id=f"point_{i+1}", x=x, y=y, zone=zone,
        ))

    return WorldConfig(
        locations=locations,
        objects=objects,
        world_actions=wactions,
        main_area_points=main_area_points,
        adjacencies=adjacencies,
    )


def build_agent_profiles(design: dict) -> dict[str, WorldCharacterProfile]:
    """Convert normalized design characters into agent profile dict."""
    characters = design.get("characters") or []
    profiles: dict[str, WorldCharacterProfile] = {}

    for i, c in enumerate(characters):
        # Note: agent_id is assigned by the caller when agents are created
        # For now, store with a placeholder key derived from index
        anchor = c.get("anchor")
        profile = WorldCharacterProfile(
            id=f"char_{i}",  # placeholder — replaced when agent is created
            name=c.get("name", f"Character {i+1}"),
            role=c.get("role", "citizen"),
            nickname=c.get("name", ""),
            backstory=c.get("personality", ""),
            appearance_hint=c.get("appearanceHint", c.get("appearance", "")),
            core_motivation=c.get("motivation", ""),
            core_values=[],
            speaking_style="",
            fears=[],
            preferred_locations=[],
            preferred_activities=[],
            social_style="introvert_selective",
            extraversion_level=3,
            intuition_level=3,
            tags=c.get("tags") or [],
            anchor=CharacterAnchor(type=anchor["type"], target_id=anchor["target_id"])
                     if anchor else None,
        )
        profiles[f"char_{i}"] = profile

    return profiles


# ─────────────────────── Main designer function ───────────────────────

async def design_world(user_prompt: str, llm_client: AsyncOpenAI | None = None) -> dict:
    """Design a world from a one-sentence user prompt.

    Returns a dict with:
      - design: normalized design dict
      - world_config: WorldConfig object
      - agent_profiles: dict of placeholder_id → WorldCharacterProfile
      - scene_config: SceneConfig object
      - error: str if failed
    """
    if llm_client is None:
        from config import settings
        llm_client = AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
        )

    template = _load_template("design_world.md")
    prompt = template.replace("{{userPrompt}}", user_prompt)

    try:
        response = await llm_client.chat.completions.create(
            model=settings.openai_model,
            messages=[
                {
                    "role": "system",
                    "content": "You are an expert world designer for AI social simulations. Always respond with valid JSON. Do NOT wrap the JSON in markdown code blocks."
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.7,
            max_tokens=32768,
            response_format={"type": "json_object"},
        )

        raw_text = response.choices[0].message.content or ""
        json_str = _extract_json(raw_text)

        try:
            raw = json.loads(json_str)
        except json.JSONDecodeError:
            return {"error": f"Failed to parse LLM output as JSON", "raw": raw_text[:500]}

        if raw.get("feasible") is False:
            reason = raw.get("infeasibleReason", "Unknown reason")
            suggestions = raw.get("adjustmentSuggestions") or []
            return {
                "error": f"Design not feasible: {reason}",
                "suggestions": suggestions,
            }

        # Validate minimum requirements
        if not raw.get("worldName"):
            return {"error": "LLM returned design without worldName"}

        try:
            design = normalize_world_design(raw)
            world_config = build_world_config(design)
            agent_profiles = build_agent_profiles(design)

            scene_config = SceneConfig(
                scene_type=design["scene_type"],
                start_time=design["time_config"]["start_time"],
                tick_duration_minutes=design["time_config"]["tick_duration_minutes"],
                max_ticks=design["time_config"]["max_ticks"] or 72,
                display_format=design["time_config"]["display_format"],
                multi_day=design["multi_day"]["enabled"],
            )

            return {
                "design": design,
                "world_config": world_config,
                "agent_profiles": agent_profiles,
                "scene_config": scene_config,
                "raw_characters": design["characters"],
            }
        except Exception as inner:
            import traceback
            return {"error": f"Normalization failed: {inner}", "trace": traceback.format_exc()[:500]}

    except Exception as e:
        return {"error": str(e)}
