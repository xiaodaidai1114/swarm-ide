"""World simulation engine — Python port of WorldX simulation-engine.ts + perceiver.ts + action-menu-builder.ts + action-executor.ts.

Core responsibilities:
  - Tick loop: advance time, update all agents, deliver perception messages
  - Perceive: build a Perception snapshot from world state for one agent
  - Action menu: build the list of available actions for the LLM
  - Action execution: apply an ActionDecision to world state

The engine bridges tick→message: each tick writes a perception message to each agent's
default group, then wakes the agent. Agents process these inline with normal chat messages.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, TYPE_CHECKING

from world_types import (
    GameTime, WorldConfig, SceneConfig, AgentWorldState, Perception,
    PerceivedCharacter, PerceivedObject, ActionDecision, WorldEvent,
    WorldCharacterProfile, CharacterAnchor,
)
from world_emotion import update_emotion, decay_emotion, get_emotion_label
from world_needs import decay_needs
from world_memory import MemoryManager
import world_store

if TYPE_CHECKING:
    pass


# ─────────────────────── helpers ───────────────────────

def _uid() -> str:
    import uuid
    return str(uuid.uuid4())


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


INTERACTION_COOLDOWN_TICKS = 4
WORLD_ACTION_TARGET_PREFIX = "world_action:"


# ─────────────────────── WorldEngine ───────────────────────

class WorldEngine:
    """Per-world simulation engine. One instance per active world."""

    def __init__(
        self,
        world_id: str,
        workspace_id: str,
        world_config: WorldConfig | None = None,
        scene_config: SceneConfig | None = None,
        agent_profiles: dict[str, WorldCharacterProfile] | None = None,
        wake_agent_cb: Callable | None = None,       # fn(agent_id, reason) → None
        ensure_runner_cb: Callable | None = None,     # fn(agent_id) → None
        send_message_cb: Callable | None = None,      # fn(group_id, sender_id, content) → awaitable
    ):
        self.world_id = world_id
        self.workspace_id = workspace_id
        self.world_config = world_config or WorldConfig()
        self.scene_config = scene_config or SceneConfig()
        self.agent_profiles = agent_profiles or {}     # agent_id → WorldCharacterProfile
        self._wake_agent = wake_agent_cb or (lambda *a: None)
        self._ensure_runner = ensure_runner_cb or (lambda *a: None)
        self._send_message = send_message_cb

        self.memory_manager = MemoryManager()
        self._task: asyncio.Task | None = None
        self._running = False

        # Mutable runtime state
        self.game_time = GameTime(day=1, tick=0)
        # Materialize world objects from config
        self._location_objects: dict[str, list] = self._build_object_index()

    @property
    def is_running(self) -> bool:
        return self._running

    # ── object index ──

    def _build_object_index(self) -> dict[str, list]:
        """Build location_id → [ObjectRuntimeState] index from world config."""
        from world_types import ObjectRuntimeState
        idx: dict[str, list] = {}
        for loc in self.world_config.locations:
            # Objects "at" a location via adjacency map (objects are location IDs too)
            # We infer object placement from adjacency: if a location has adjacencies to
            # an object's ID, the object is at that location.
            pass
        # Simplified: all objects placed at locations by explicit tagging.
        # For the MVP, objects are all at their owning locations.
        for obj in self.world_config.objects:
            # Find which location(s) this object belongs to
            # Heuristic: objects listed in world_config.objects are global;
            # their location is inferred from which locations have them in adjacencies
            # or from a direct mapping. For now, float them as adjacent to main_area.
            pass
        return idx

    def get_location_objects(self, location_id: str) -> list:
        """Get objects at a location from world config. Simple implementation:
        return all objects whose id appears as a key in adjacencies of this location
        or which are explicitly placed here.
        """
        # For MVP: return all objects (since we haven't built a placement system yet)
        return self.world_config.objects

    def get_available_interactions(self, object_id: str) -> list:
        """Get available interactions for an object."""
        for obj in self.world_config.objects:
            if obj.id == object_id:
                return obj.interactions
        return []

    def get_world_actions(self) -> list:
        """Get global world actions."""
        return self.world_config.world_actions

    def get_world_action(self, action_id: str):
        """Get a specific world action by ID."""
        for a in self.world_config.world_actions:
            if a.id == action_id:
                return a
        return None

    def get_location(self, location_id: str):
        """Get a LocationConfig by ID."""
        for loc in self.world_config.locations:
            if loc.id == location_id:
                return loc
        return None

    def get_adjacent_locations(self, location_id: str) -> list[str]:
        """Get adjacent location IDs."""
        return self.world_config.adjacencies.get(location_id, [])

    def has_multiple_main_area_points(self) -> bool:
        return len(self.world_config.main_area_points) > 1

    def get_main_area_point(self, point_id: str):
        """Get a MainAreaPointConfig by ID."""
        for pt in self.world_config.main_area_points:
            if pt.id == point_id:
                return pt
        return None

    def get_available_main_area_zones(self) -> list[str]:
        """Return unique zone labels across all main area points."""
        zones = set()
        for pt in self.world_config.main_area_points:
            if pt.zone:
                zones.add(pt.zone)
        return sorted(zones)

    def get_main_area_point_zone(self, point_id: str | None) -> str | None:
        if not point_id:
            return None
        pt = self.get_main_area_point(point_id)
        return pt.zone if pt else None

    def pick_distant_main_area_point_id(
        self, current_point_id: str | None, seed: str = "",
    ) -> str | None:
        """Pick a main area point that is different from current."""
        points = self.world_config.main_area_points
        if not points:
            return None
        candidates = [p for p in points if p.id != current_point_id] if current_point_id else points
        if not candidates:
            return points[0].id if points else None
        # Deterministic pick based on seed hash
        import hashlib
        h = int(hashlib.md5(seed.encode()).hexdigest()[:8], 16) if seed else 0
        return candidates[h % len(candidates)].id

    def character_start_using_object(self, object_id: str, char_id: str) -> bool:
        """Try to reserve an object slot. Returns True if successful."""
        # Simplified: always allow
        return True

    def character_stop_using_object(self, object_id: str, char_id: str) -> None:
        """Release an object slot."""
        pass

    # ── world globals ──

    async def set_global(self, key: str, value: str) -> None:
        await world_store.set_global(self.world_id, key, value)

    async def get_global(self, key: str) -> str | None:
        return await world_store.get_global(self.world_id, key)

    def set_global_sync(self, key: str, value: str) -> None:
        """Non-async wrapper for use in execute_action (fires in background)."""
        asyncio.create_task(self.set_global(key, value))

    # ── tick control ──

    async def start(self, interval_seconds: float = 5.0):
        """Start the tick loop. Engages running state and launches background task."""
        if self._running:
            return
        self._running = True
        await world_store.update_world_status(self.world_id, "running")
        self._task = asyncio.create_task(self._tick_loop(interval_seconds))

    async def pause(self):
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        await world_store.update_world_status(self.world_id, "paused")

    async def resume(self):
        await self.start()

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        await world_store.update_world_status(self.world_id, "idle")

    async def _tick_loop(self, interval_seconds: float = 5.0):
        """Background loop: advance tick, update all agents, sleep, repeat."""
        while self._running:
            try:
                await self._do_tick()
            except Exception as e:
                print(f"[WorldEngine] Tick error: {e}")
            await asyncio.sleep(interval_seconds)

    async def _do_tick(self):
        """Execute one simulation tick."""
        # 1. Advance time
        tick_info = await world_store.advance_world_tick(self.world_id)
        self.game_time = GameTime(
            day=tick_info["current_time"]["day"],
            tick=tick_info["current_time"]["tick"],
        )

        # 2. Day transition hooks
        if tick_info["did_advance_day"]:
            await self._on_day_transition(tick_info["previous_time"])

        # 3. Passive updates + perception → message for each non-human agent
        for agent_id in list(self.agent_profiles.keys()):
            try:
                await self._tick_for_agent(agent_id)
            except Exception as e:
                print(f"[WorldEngine] Error ticking agent {agent_id}: {e}")

    async def _tick_for_agent(self, agent_id: str):
        """Process one agent for one tick: decay → perceive → deliver message → wake."""
        state = await world_store.get_agent_world_state(agent_id)
        if not state:
            return

        profile = self.agent_profiles.get(agent_id)
        if not profile:
            return

        # a. Complete expired actions
        abs_now = self.game_time.absolute_tick()
        if state.current_action and abs_now >= state.action_end_tick > 0:
            await self._complete_expired_action(agent_id, state)

        # b. Passive decay: needs + emotion
        needs_patch = decay_needs(state, profile, self.game_time.tick)
        new_valence, new_arousal = decay_emotion(state.emotion_valence, state.emotion_arousal)
        patch = {
            **needs_patch,
            "emotion_valence": new_valence,
            "emotion_arousal": new_arousal,
        }
        await world_store.update_agent_world_state(agent_id, patch)

        # c. Build perception + action menu
        p = await self.perceive_async(agent_id)
        menu = self.build_action_menu(agent_id)
        message_text = self._format_tick_message(p, menu)

        # d. Deliver as a group message + wake
        if self._send_message and hasattr(self, '_world_group_id'):
            await self._send_message(
                getattr(self, '_world_group_id'), "system", message_text,
            )
            self._wake_agent(agent_id, "world_tick")
            self._ensure_runner(agent_id)

    async def _on_day_transition(self, prev_time: dict):
        """Run day-transition hooks: memory decay + consolidation for each agent."""
        for agent_id in self.agent_profiles:
            try:
                await self.memory_manager.process_memory_decay(agent_id, self.game_time.day)
                await self.memory_manager.process_memory_consolidation(agent_id)
            except Exception as e:
                print(f"[WorldEngine] Day transition error for {agent_id}: {e}")

    async def _complete_expired_action(self, agent_id: str, state: AgentWorldState):
        """Handle action completion: apply effects, form memory, emit events."""
        target = state.current_action_target
        action_name = state.current_action

        # Apply world_action effects
        if target and target.startswith(WORLD_ACTION_TARGET_PREFIX):
            waction_id = target[len(WORLD_ACTION_TARGET_PREFIX):]
            wa = self.get_world_action(waction_id)
            if wa:
                for effect in wa.effects:
                    self._apply_effect(effect, agent_id)

                await self.memory_manager.add_memory(
                    character_id=agent_id, type="experience",
                    content=f"我完成了{wa.name}",
                    game_time=self.game_time, importance=3,
                )

        # Clear action
        await world_store.update_agent_world_state(agent_id, {
            "current_action": None, "current_action_target": None,
            "action_start_tick": 0, "action_end_tick": 0,
        })

    def _apply_effect(self, effect, agent_id: str):
        """Apply a single interaction effect to world/agent state."""
        t = effect.type
        if t == "world_state":
            self.set_global_sync(effect.target, str(effect.value))
        elif t == "character_emotion":
            ev_data = effect.value if isinstance(effect.value, dict) else {"valence": 0, "intensity": 1}
            valence = float(ev_data.get("valence", 0))
            intensity = float(ev_data.get("intensity", 0))
            # Schedule async update
            asyncio.create_task(self._apply_emotion_async(agent_id, valence, intensity))

    async def _apply_emotion_async(self, agent_id: str, valence: float, intensity: float):
        state = await world_store.get_agent_world_state(agent_id)
        if not state:
            return
        nv, na = update_emotion(state.emotion_valence, state.emotion_arousal, valence, intensity)
        await world_store.update_agent_world_state(agent_id, {
            "emotion_valence": nv, "emotion_arousal": na,
        })

    # ── perception ──

    def perceive(self, agent_id: str) -> Perception:
        """Build a Perception snapshot for one agent. Ported from WorldX perceiver.ts."""
        import store as swarm_store
        import asyncio as _a

        state = _a.get_event_loop().run_until_complete(
            world_store.get_agent_world_state(agent_id)
        ) if not hasattr(self, '_in_async_context') else _run_async_sync(
            world_store.get_agent_world_state(agent_id)
        )

        # ... This needs async context. Redesign: perceive is always called from async.
        # Fix inline below.

        # Simplified sync version for docs — the real implementation uses
        # world_store.get_agent_world_state via async caller
        return self._perceive_sync(agent_id)

    async def perceive_async(self, agent_id: str) -> Perception:
        """Async version of perceive. Called from tick loop which has event loop."""
        return await self._perceive_impl(agent_id)

    async def _perceive_impl(self, agent_id: str) -> Perception:
        """Full async perception implementation."""
        state = await world_store.get_agent_world_state(agent_id)
        if not state:
            return Perception(current_location="unknown")

        location = self.get_location(state.location)

        # Objects at this location
        objects_here: list[PerceivedObject] = []
        objs = self.get_location_objects(state.location)
        for obj in objs:
            interactions = self.get_available_interactions(obj.id)
            interaction_names = [i.name for i in interactions]
            objects_here.append(PerceivedObject(
                id=obj.id, name=obj.name, state=obj.state,
                state_description=getattr(obj, 'state_description', '') or '',
                available_interactions=interaction_names,
            ))

        # Characters at this location
        characters_here: list[PerceivedCharacter] = []
        chars_at_loc = await world_store.get_characters_at_location(self.world_id, state.location)
        has_zones = len(self.get_available_main_area_zones()) > 1

        for cs in chars_at_loc:
            if cs.agent_id == agent_id:
                continue
            profile = self.agent_profiles.get(cs.agent_id)
            if not profile:
                continue
            visibly_emotional = abs(cs.emotion_valence) >= 2 or cs.emotion_arousal >= 7
            emotion_label = (
                get_emotion_label(cs.emotion_valence, cs.emotion_arousal)
                if visibly_emotional else None
            )
            zone = (
                self.get_main_area_point_zone(cs.main_area_point_id)
                if has_zones and cs.location == "main_area" else None
            )
            characters_here.append(PerceivedCharacter(
                id=cs.agent_id, name=profile.name,
                current_action=cs.current_action,
                appearance_hint=profile.appearance_hint,
                location_id=cs.location,
                location_name=(location.name if location else cs.location),
                emotion_label=emotion_label, zone=zone,
            ))

        # Recent environment changes (events from last few ticks)
        recent_changes: list[str] = []
        recent_events = await world_store.query_events(
            self.world_id, type="event_triggered", location=state.location,
            from_day=self.game_time.day, from_tick=max(0, self.game_time.tick - 2),
            to_day=self.game_time.day, to_tick=self.game_time.tick, limit=10,
        )
        global_events = await world_store.query_events(
            self.world_id, type="event_triggered", location="global",
            from_day=self.game_time.day, from_tick=max(0, self.game_time.tick - 2),
            to_day=self.game_time.day, to_tick=self.game_time.tick, limit=5,
        )
        for ev in global_events:
            desc = ev.data.get("description", "") if ev.data else ""
            if desc:
                recent_changes.append(f"[广播] {desc}")
        for ev in recent_events:
            desc = ev.data.get("description", "") if ev.data else ""
            if desc:
                recent_changes.append(desc)

        # Recent actions by this agent
        recent_actions: list[str] = []
        lookback_ticks = 6
        action_events = await world_store.query_events(
            self.world_id, actor_id=agent_id,
            from_day=self.game_time.day, from_tick=max(0, self.game_time.tick - lookback_ticks),
            to_day=self.game_time.day, to_tick=self.game_time.tick, limit=20,
        )
        for ev in action_events:
            d = ev.data
            if ev.type == "action_start":
                if d.get("actionType") == "interact_object" and d.get("objectName"):
                    recent_actions.append(f"{d.get('objectName')}{d.get('interactionName', '')}")
                elif d.get("actionType") == "world_action" and d.get("interactionName"):
                    recent_actions.append(d["interactionName"])
                elif d.get("actionType") == "idle":
                    recent_actions.append("发呆/思考")
            elif ev.type == "movement":
                recent_actions.append(f"前往{d.get('to', ev.location)}")

        my_zone = (
            self.get_main_area_point_zone(state.main_area_point_id)
            if has_zones and state.location == "main_area" else None
        )

        return Perception(
            current_location=location.name if location else state.location,
            location_description=location.description if location else "",
            my_zone=my_zone,
            objects_here=objects_here,
            characters_here=characters_here,
            recent_environment_changes=recent_changes,
            recent_actions=recent_actions,
        )

    def _perceive_sync(self, agent_id: str) -> Perception:
        """Fake sync stub — real callers use perceive_async."""
        return Perception(current_location="loading...")

    # ── action menu ──

    def build_action_menu(self, agent_id: str) -> str:
        """Build the action menu string for the LLM.
        Ported from WorldX action-menu-builder.ts.
        Called synchronously from tick loop (uses in-memory state).
        """
        import asyncio
        # We need sync access to state. For tick loop we have it via cached state.
        # This method is called from _tick_for_agent which has the state already.
        # We'll re-fetch minimally.
        try:
            loop = asyncio.get_running_loop()
            state = loop.create_task(world_store.get_agent_world_state(agent_id))
            # Can't await. Use cached profile info and simplified menu.
        except RuntimeError:
            pass

        profile = self.agent_profiles.get(agent_id)
        if not profile:
            return ""

        is_anchored = bool(profile.anchor)

        lines: list[str] = []
        idx = 1

        # World actions
        world_actions = self.get_world_actions()
        world_action_lines: list[str] = []
        for wa in world_actions:
            duration_min = wa.duration * self.scene_config.tick_duration_minutes
            duration_str = (
                f"约{duration_min / 60:.1f}小时".replace(".0","") if duration_min >= 60
                else f"约{duration_min}分钟"
            )
            world_action_lines.append(
                f'{idx}. [world_action] "{wa.name}"({wa.id})（{duration_str}）'
            )
            idx += 1

        if world_action_lines:
            lines.append("【全局功能】")
            lines.extend(world_action_lines)

        # Objects (all objects, since we don't have location-level placement yet)
        object_lines: list[str] = []
        for obj in self.world_config.objects:
            interactions = self.get_available_interactions(obj.id)
            for inter in interactions:
                if is_anchored:
                    continue
                duration_min = inter.duration * self.scene_config.tick_duration_minutes
                duration_str = (
                    f"约{duration_min / 60:.1f}小时".replace(".0","") if duration_min >= 60
                    else f"约{duration_min}分钟"
                )
                object_lines.append(
                    f'{idx}. [interact_object] {obj.name}({obj.id}) → "{inter.name}"({inter.id})（{duration_str}）'
                )
                idx += 1

        if object_lines:
            lines.append("【可交互物件】")
            lines.extend(object_lines)

        # Other people (any agent in the world)
        char_lines: list[str] = []
        for aid, other_profile in self.agent_profiles.items():
            if aid == agent_id:
                continue
            char_lines.append(
                f"{idx}. [talk_to] {other_profile.name}({other_profile.role}, {aid})"
            )
            idx += 1

        if char_lines:
            lines.append("【在场的人】")
            lines.extend(char_lines)

        # Movement
        move_lines: list[str] = []
        if not is_anchored:
            # Within main_area
            if self.has_multiple_main_area_points():
                zones = self.get_available_main_area_zones()
                for z in zones:
                    label = "中央" if z == "中" else f"{z}侧"
                    move_lines.append(f"{idx}. [move_within_main_area] 走到主区域{label}(main_area:{z})")
                    idx += 1

            # Adjacent locations
            for adj_id in ["market", "square", "inn", "temple", "docks", "garden", "alley"]:
                # Only list if the adj_id is a valid location in the config
                loc = self.get_location(adj_id)
                if loc:
                    move_lines.append(f"{idx}. [move_to] {loc.name}({adj_id})")
                    idx += 1

        if move_lines:
            lines.append("【移动】")
            lines.extend(move_lines)

        lines.append("【其他】")
        lines.append(f"{idx}. [idle] 原地发呆/思考")

        return "\n".join(lines)

    # ── action execution ──

    def execute_action(self, agent_id: str, decision: ActionDecision) -> list[WorldEvent]:
        """Execute an ActionDecision and return generated events.
        Ported from WorldX action-executor.ts.

        NOTE: This is synchronous. All DB writes are scheduled as background tasks.
        In production, this should be async.
        """
        events: list[WorldEvent] = []
        abs_now = self.game_time.absolute_tick()

        if decision.action_type == "idle":
            idle_duration = 1 + (abs_now % 2)
            asyncio.create_task(world_store.update_agent_world_state(agent_id, {
                "current_action": "idle", "current_action_target": None,
                "action_start_tick": abs_now, "action_end_tick": abs_now + idle_duration,
            }))
            ev = WorldEvent(
                id=_uid(), world_id=self.world_id,
                game_day=self.game_time.day, game_tick=self.game_time.tick,
                type="action_start", actor_id=agent_id, location="",
                data={"actionType": "idle", "duration": idle_duration,
                      "reason": decision.reason},
                tags=["idle"],
            )
            events.append(ev)

        elif decision.action_type == "move_to":
            asyncio.create_task(world_store.update_agent_world_state(agent_id, {
                "location": decision.target_id,
                "current_action": "traveling", "current_action_target": None,
                "action_start_tick": abs_now, "action_end_tick": abs_now + 1,
            }))
            ev = WorldEvent(
                id=_uid(), world_id=self.world_id,
                game_day=self.game_time.day, game_tick=self.game_time.tick,
                type="movement", actor_id=agent_id, location=decision.target_id,
                data={"actionType": "move_to", "to": decision.target_id,
                      "reason": decision.reason},
                tags=["movement"],
            )
            events.append(ev)

        elif decision.action_type == "move_within_main_area":
            new_point = self.pick_distant_main_area_point_id(
                None, f"{agent_id}:{self.game_time.day}:{self.game_time.tick}",
            )
            asyncio.create_task(world_store.update_agent_world_state(agent_id, {
                "main_area_point_id": new_point,
                "current_action": "traveling", "action_start_tick": abs_now,
                "action_end_tick": abs_now + 1,
            }))
            ev = WorldEvent(
                id=_uid(), world_id=self.world_id,
                game_day=self.game_time.day, game_tick=self.game_time.tick,
                type="movement", actor_id=agent_id, location="main_area",
                data={"actionType": "move_within_main_area", "to_point_id": new_point,
                      "reason": decision.reason},
                tags=["movement", "main_area"],
            )
            events.append(ev)

        elif decision.action_type == "talk_to":
            # In swarm, talk_to is handled by send_direct_message.
            # This action just records the intent + moves to the target's location.
            ev = WorldEvent(
                id=_uid(), world_id=self.world_id,
                game_day=self.game_time.day, game_tick=self.game_time.tick,
                type="action_start", actor_id=agent_id,
                target_id=decision.target_id, location="",
                data={"actionType": "talk_to", "reason": decision.reason},
                tags=["talk_to"],
            )
            events.append(ev)

        elif decision.action_type == "interact_object":
            obj_name = decision.target_id
            asyncio.create_task(world_store.update_agent_world_state(agent_id, {
                "current_action": decision.interaction_id,
                "current_action_target": decision.target_id,
                "action_start_tick": abs_now, "action_end_tick": abs_now + 3,  # default 3-tick interaction
            }))
            ev = WorldEvent(
                id=_uid(), world_id=self.world_id,
                game_day=self.game_time.day, game_tick=self.game_time.tick,
                type="action_start", actor_id=agent_id,
                target_id=decision.target_id, location="",
                data={"actionType": "interact_object", "objectName": obj_name,
                      "interactionName": decision.interaction_id or "",
                      "reason": decision.reason},
                tags=["interact_object"],
            )
            events.append(ev)

        elif decision.action_type == "world_action":
            wa = self.get_world_action(decision.target_id)
            if wa:
                asyncio.create_task(world_store.update_agent_world_state(agent_id, {
                    "current_action": wa.id,
                    "current_action_target": f"{WORLD_ACTION_TARGET_PREFIX}{wa.id}",
                    "action_start_tick": abs_now, "action_end_tick": abs_now + wa.duration,
                }))
                ev = WorldEvent(
                    id=_uid(), world_id=self.world_id,
                    game_day=self.game_time.day, game_tick=self.game_time.tick,
                    type="action_start", actor_id=agent_id,
                    target_id=wa.id, location="",
                    data={"actionType": "world_action", "interactionName": wa.name,
                          "duration": wa.duration, "reason": decision.reason},
                    tags=["world_action"],
                )
                events.append(ev)

        # Persist events
        for ev in events:
            asyncio.create_task(world_store.append_event(ev))

        return events

    # ── tick message formatting ──

    def _format_tick_message(self, perception: Perception, action_menu: str) -> str:
        """Format a perception + action menu into a message for the agent."""
        parts = [
            "【世界 Tick】",
            f"当前时间: Day {self.game_time.day}, Tick {self.game_time.tick}",
            "",
            perception.to_prompt_text(),
            "",
            "【可选行动】",
            action_menu,
            "",
            "请选择你的行动（使用 act 工具，参数 actionType + targetId + reason）。",
            "你也可以和其他 Agent 交流（使用 send_group_message / send_direct_message）。",
        ]
        return "\n".join(parts)
