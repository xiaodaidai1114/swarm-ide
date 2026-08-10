"""World types — Python equivalent of WorldX server/src/types/ (world.ts, simulation.ts, character.ts).

These dataclasses define all world-level data structures. They serialize to/from dicts for JSONB
storage and Pydantic-style API response shaping.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Literal

# ─────────────────────── GameTime ───────────────────────

@dataclass
class GameTime:
    """Absolute game clock. day starts at 1. tick resets each scene/day."""
    day: int = 1
    tick: int = 0

    def absolute_tick(self, ticks_per_scene: int = 72) -> int:
        """Convert to absolute tick for ordering. (day-1) * ticksPerScene + tick."""
        return (self.day - 1) * ticks_per_scene + self.tick


# ─────────────────────── World Configuration ───────────────────────

@dataclass
class SceneConfig:
    scene_type: str = "free"            # "morning" | "free" | "multi_day"
    start_time: str = "08:00"           # "HH:MM"
    tick_duration_minutes: int = 10     # real-world minutes per tick
    max_ticks: int = 72                 # max ticks per scene/day
    display_format: str = "scene"       # "scene" | "day"
    multi_day: bool = False


@dataclass
class LocationConfig:
    id: str
    name: str
    description: str = ""
    type: str = "room"                  # "room" | "region" | "main_area"
    zones: dict[str, str] = field(default_factory=dict)  # main_area zone→name map
    capacity: int = 99


@dataclass
class InteractionEffect:
    type: str                           # "character_need" | "world_state" | "character_emotion" | "character_memory"
    target: str                         # stat name e.g. "curiosity" or world_state key
    value: Any                          # number for stat changes, dict for emotion {valence, intensity}


@dataclass
class InteractionConfig:
    id: str
    name: str
    duration: int = 1                   # in ticks
    repeatable: bool = True
    requires_anchor: bool = False
    effects: list[InteractionEffect] = field(default_factory=list)


@dataclass
class ObjectRuntimeState:
    id: str
    name: str
    state: str = "idle"
    state_description: str = ""
    capacity: int = 1
    current_users: list[str] = field(default_factory=list)
    interactions: list[InteractionConfig] = field(default_factory=list)


@dataclass
class WorldActionConfig:
    id: str
    name: str
    duration: int = 1                   # in ticks
    repeatable: bool = True
    effects: list[InteractionEffect] = field(default_factory=list)


@dataclass
class MainAreaPointConfig:
    id: str
    x: float = 0.0
    y: float = 0.0
    zone: str = ""                      # "东"|"南"|"西"|"北"|"中"


@dataclass
class WorldConfig:
    """The complete world design. Serialized as JSONB in worlds.world_config."""
    locations: list[LocationConfig] = field(default_factory=list)
    objects: list[ObjectRuntimeState] = field(default_factory=list)
    world_actions: list[WorldActionConfig] = field(default_factory=list)
    main_area_points: list[MainAreaPointConfig] = field(default_factory=list)
    adjacencies: dict[str, list[str]] = field(default_factory=dict)  # location_id → [adjacent_location_ids]
    world_size: dict[str, int] = field(default_factory=lambda: {"width": 1024, "height": 768})


# ─────────────────────── Character Profile (world facet) ───────────────────────

@dataclass
class CharacterAnchor:
    type: str                           # "region" | "element"
    target_id: str


@dataclass
class WorldCharacterProfile:
    """World-specific character profile. Extends swarm agent role with world-semantic fields.
    Stored in memory during world simulation (not persisted as separate DB rows)."""
    id: str                             # maps to swarm agent_id
    name: str
    role: str
    nickname: str = ""
    start_position: str = "main_area"   # location_id
    backstory: str | None = None
    appearance_hint: str | None = None
    core_motivation: str = ""
    core_values: list[str] = field(default_factory=list)
    speaking_style: str = ""
    fears: list[str] = field(default_factory=list)
    preferred_locations: list[str] = field(default_factory=list)
    preferred_activities: list[str] = field(default_factory=list)
    social_style: Literal["extrovert", "introvert_selective", "introvert"] = "introvert_selective"
    extraversion_level: int = 3         # 1-5
    intuition_level: int = 3            # 1-5
    skills: list[str] = field(default_factory=list)
    write_diary: bool = False
    tags: list[str] = field(default_factory=list)
    anchor: CharacterAnchor | None = None


# ─────────────────────── Agent World State ───────────────────────

@dataclass
class AgentWorldState:
    """Per-agent runtime world state. One row per agent in agent_world_state table."""
    agent_id: str                       # FK → agents.id
    world_id: str                       # FK → worlds.id
    location: str = "main_area"
    main_area_point_id: str | None = None
    current_action: str | None = None
    current_action_target: str | None = None
    action_start_tick: int = 0
    action_end_tick: int = 0
    emotion_valence: float = 1.0        # range -5..5
    emotion_arousal: float = 3.0        # range 0..10
    curiosity: float = 80.0             # range 0..100
    energy: float = 100.0               # reserved
    hunger: float = 100.0               # reserved
    social: float = 100.0               # reserved


# ─────────────────────── Memory ───────────────────────

MemoryType = Literal["observation", "experience", "reflection", "dream", "hearsay", "emotion"]


@dataclass
class MemoryEntry:
    """A character's memory. Maps to memories table."""
    id: str
    character_id: str                   # FK → agents.id
    type: MemoryType
    content: str
    game_day: int
    game_tick: int
    importance: int = 5                 # 1-10
    emotional_valence: float = 0.0      # -5..5
    emotional_intensity: float = 0.0    # 0..10
    related_characters: list[str] = field(default_factory=list)
    related_location: str = ""
    related_objects: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    decay_factor: float = 1.0
    access_count: int = 0
    is_long_term: bool = False


# ─────────────────────── Simulation Events ───────────────────────

SimEventType = Literal[
    "action_start", "action_end", "movement", "dialogue",
    "relationship_change", "memory_formed", "emotion_shift",
    "world_state_change", "event_triggered", "diary_entry",
    "daily_plan", "reflection",
]


@dataclass
class WorldEvent:
    """A simulation event. Maps to world_events table."""
    id: str
    world_id: str
    game_day: int
    game_tick: int
    type: SimEventType
    actor_id: str | None = None
    target_id: str | None = None
    location: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)


# ─────────────────────── Perception ───────────────────────

@dataclass
class PerceivedCharacter:
    """Info about another character as perceived by the perceiving character."""
    id: str
    name: str
    current_action: str | None = None
    appearance_hint: str | None = None
    location_id: str = ""
    location_name: str = ""
    emotion_label: str | None = None
    zone: str | None = None


@dataclass
class PerceivedObject:
    """Info about an object as perceived by the perceiving character."""
    id: str
    name: str
    state: str = "idle"
    state_description: str = ""
    available_interactions: list[str] = field(default_factory=list)


@dataclass
class Perception:
    """The full perception snapshot sent to an agent each tick.
    Equivalent to WorldX's Perception type."""
    current_location: str = ""
    location_description: str = ""
    my_zone: str | None = None
    objects_here: list[PerceivedObject] = field(default_factory=list)
    characters_here: list[PerceivedCharacter] = field(default_factory=list)
    recent_environment_changes: list[str] = field(default_factory=list)
    recent_actions: list[str] = field(default_factory=list)

    def to_prompt_text(self) -> str:
        """Serialize perception as readable text for the LLM."""
        lines = [f"【当前位置】{self.current_location}"]
        if self.location_description:
            lines.append(f"  描述：{self.location_description}")
        if self.my_zone:
            lines.append(f"  区域：{self.my_zone}")

        if self.objects_here:
            lines.append("【周围物件】")
            for o in self.objects_here:
                ints = "、".join(o.available_interactions) if o.available_interactions else "无可用交互"
                lines.append(f"  - {o.name}（{o.state}）可做：{ints}")

        if self.characters_here:
            lines.append("【在场人物】")
            for c in self.characters_here:
                act = c.current_action or "空闲"
                emo = f" [{c.emotion_label}]" if c.emotion_label else ""
                zone = f" ({c.zone}侧)" if c.zone and c.zone != "中" else ""
                lines.append(f"  - {c.name}（{c.id}）— {act}{emo}{zone}")

        if self.recent_environment_changes:
            lines.append("【近期环境变化】")
            for ch in self.recent_environment_changes[:5]:
                lines.append(f"  - {ch}")

        if self.recent_actions:
            lines.append("【你最近做的事】")
            for a in self.recent_actions[:5]:
                lines.append(f"  - {a}")

        return "\n".join(lines)


# ─────────────────────── Action Decision ───────────────────────

ActionType = Literal["talk_to", "move_to", "move_within_main_area", "interact_object", "world_action", "idle"]


@dataclass
class ActionDecision:
    """What an agent decides to do. Returned by the LLM as structured output.
    Equivalent to WorldX's ActionDecision."""
    action_type: ActionType
    target_id: str = ""                 # character_id / object_id / location_id / action_id
    interaction_id: str | None = None   # for interact_object / world_action
    reason: str = ""
    inner_monologue: str | None = None


# ─────────────────────── Dialogue (delegated to swarm chat — minimal) ───────────────────────

@dataclass
class DialogueTurn:
    speaker: str                        # agent_id
    content: str
    inner_monologue: str | None = None


DEFAULT_SCENE_CONFIG = SceneConfig()
