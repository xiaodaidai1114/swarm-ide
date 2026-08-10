"""World memory system — Python port of WorldX memory-manager.ts.

Implements the full memory lifecycle:
  - add: create a new memory and persist
  - retrieve: score/rank/return top-K memories for prompt injection
  - decay: delete very old / tag "faded" on weak memories (day-transition hook)
  - consolidate: promote important/accessed memories to long-term (day-transition hook)
  - summary: generate a bulleted memory string for LLM context

Scoring formula (same as WorldX):
  score = Wr * relevance + Wn * recency + Wi * importance_normalized + We * emotional_intensity_normalized
  Default weights: {relevance: 3, recency: 2, importance: 2, emotional_intensity: 1}
  Max theoretical score: 3*1 + 2*1 + 2*1 + 1*1 = 8

Keyword relevance: bidirectional substring match (keyword in token or token in keyword).
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from world_types import MemoryEntry, MemoryType, GameTime

import world_store

if TYPE_CHECKING:
    pass


# ─────────────────────── tokenizer ───────────────────────

_TOKENIZE_RE = re.compile(r"[\s,.:;!?，。！？、，；：]+")

def tokenize(text: str) -> list[str]:
    """Split text into lowercase tokens, same as WorldX tokenize()."""
    return [t for t in _TOKENIZE_RE.split(text.lower()) if t]


# ─────────────────────── MemoryManager ───────────────────────

DEFAULT_WEIGHTS = {
    "relevance": 3.0,
    "recency": 2.0,
    "importance": 2.0,
    "emotional_intensity": 1.0,
}


class MemoryManager:
    """Per-world memory manager. One instance per world (since memories span all agents)."""

    def __init__(self, weights: dict | None = None):
        self.weights = {**DEFAULT_WEIGHTS, **(weights or {})}
        self._cache: dict[str, list[MemoryEntry]] = {}  # character_id → all memories

    # ── cache management ──

    def clear_cache(self, character_id: str | None = None):
        if character_id:
            self._cache.pop(character_id, None)
        else:
            self._cache.clear()

    async def _get_cached(self, character_id: str) -> list[MemoryEntry]:
        if character_id not in self._cache:
            self._cache[character_id] = await world_store.get_memories_by_character(character_id)
        return self._cache[character_id]

    # ── add memory ──

    async def add_memory(
        self,
        character_id: str,
        type: MemoryType,
        content: str,
        game_time: GameTime,
        importance: int = 5,
        emotional_valence: float = 0.0,
        emotional_intensity: float = 0.0,
        related_characters: list[str] | None = None,
        related_location: str = "",
        related_objects: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        """Create and persist a new memory. Invalidates character cache."""
        import uuid
        mem = MemoryEntry(
            id=str(uuid.uuid4()),
            character_id=character_id,
            type=type,
            content=content,
            game_day=game_time.day,
            game_tick=game_time.tick,
            importance=importance,
            emotional_valence=emotional_valence,
            emotional_intensity=emotional_intensity,
            related_characters=related_characters or [],
            related_location=related_location,
            related_objects=related_objects or [],
            tags=tags or [],
            decay_factor=1.0,
            access_count=0,
            is_long_term=False,
        )
        await world_store.insert_memory(mem)
        self._cache.pop(character_id, None)
        return mem

    # ── retrieve (scoring + ranking) ──

    async def retrieve_memories(
        self,
        character_id: str,
        current_time: GameTime,
        context_keywords: list[str],
        related_character_ids: list[str] | None = None,
        related_location: str | None = None,
        top_k: int = 10,
        ticks_per_scene: int = 72,
    ) -> list[MemoryEntry]:
        """Retrieve and rank top-K relevant memories for prompt injection.
        Side effect: increments access_count on returned memories.
        """
        memories = await self._get_cached(character_id)
        if not memories:
            return []

        current_total_ticks = _absolute_tick(current_time, ticks_per_scene)
        context_lower = [k.lower() for k in context_keywords]

        scored = []
        for mem in memories:
            score = self._compute_score(
                mem, current_total_ticks, context_lower,
                related_character_ids, related_location, ticks_per_scene,
            )
            scored.append((score, mem))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = [mem for _, mem in scored[:top_k]]

        # Increment access counts
        for mem in results:
            await world_store.update_memory(mem.id, {"access_count": mem.access_count + 1})
            mem.access_count += 1

        return results

    # ── retrieval helper: summary for prompt ──

    async def get_memory_summary_for_prompt(
        self,
        character_id: str,
        current_time: GameTime,
        top_k: int = 5,
        ticks_per_scene: int = 72,
    ) -> str:
        """Generate a bulleted memory summary string for LLM context.
        Format: - 【深刻】{content} for long-term, - {content} otherwise.
        If no memories: "（暂无相关记忆）"
        """
        memories = await self.retrieve_memories(
            character_id=character_id,
            current_time=current_time,
            context_keywords=[],
            top_k=top_k,
            ticks_per_scene=ticks_per_scene,
        )
        if not memories:
            return "（暂无相关记忆）"

        lines = []
        for m in memories:
            prefix = "【深刻】" if m.is_long_term else ""
            lines.append(f"- {prefix}{m.content}")
        return "\n".join(lines)

    # ── recent / hearsay / by-day convenience ──

    async def get_recent_memories(self, character_id: str, limit: int = 10) -> list[MemoryEntry]:
        return await world_store.get_memories_by_character(character_id, limit=limit)

    async def get_recent_hearsay(
        self, character_id: str, current_day: int, day_window: int = 3,
    ) -> list[MemoryEntry]:
        min_day = max(1, current_day - day_window + 1)
        memories = await world_store.get_memories_by_character(character_id, types=["hearsay"])
        return [m for m in memories if m.game_day >= min_day]

    async def get_memories_by_day(self, character_id: str, game_day: int) -> list[MemoryEntry]:
        memories = await world_store.get_memories_by_character(character_id)
        return [m for m in memories if m.game_day == game_day]

    # ── decay (day transition hook) ──

    async def process_memory_decay(self, character_id: str, current_day: int) -> None:
        """Delete very old / tag "faded" on weak memories. Called at day transitions."""
        memories = await world_store.get_memories_by_character(character_id, is_long_term=False)

        for m in memories:
            age_in_days = current_day - m.game_day
            effective_strength = m.importance * m.decay_factor + m.access_count * 0.5

            if m.decay_factor < 0.1 and age_in_days > 7:
                await world_store.delete_memory(m.id)
            elif m.decay_factor < 0.3 and age_in_days > 3:
                existing_tags = m.tags if m.tags else []
                new_tags = [t for t in existing_tags if t != "faded"] + ["faded"]
                await world_store.update_memory(m.id, {"tags": new_tags})
            elif effective_strength < 3 and age_in_days > 5:
                existing_tags = m.tags if m.tags else []
                new_tags = [t for t in existing_tags if t != "faded"] + ["faded"]
                await world_store.update_memory(m.id, {"tags": new_tags})

        self._cache.pop(character_id, None)

    # ── consolidation (day transition hook) ──

    async def process_memory_consolidation(self, character_id: str) -> None:
        """Promote important/accessed memories to long-term. Called at day transitions."""
        memories = await world_store.get_memories_by_character(character_id, is_long_term=False)

        for m in memories:
            if "faded" in (m.tags or []):
                continue
            if m.importance >= 6 or m.access_count >= 3:
                await world_store.update_memory(m.id, {"is_long_term": True})

    # ── scoring internals ──

    def _compute_score(
        self,
        memory: MemoryEntry,
        current_total_ticks: int,
        context_lower: list[str],
        related_character_ids: list[str] | None,
        related_location: str | None,
        ticks_per_scene: int,
    ) -> float:
        relevance = self._compute_relevance(
            memory, context_lower, related_character_ids, related_location,
        )

        memory_total_ticks = _absolute_tick(
            GameTime(day=memory.game_day, tick=memory.game_tick), ticks_per_scene,
        )
        delta_ticks = max(0, current_total_ticks - memory_total_ticks)
        recency = 1.0 / (1.0 + 0.05 * delta_ticks)

        importance = memory.importance / 10.0
        emotional_intensity = memory.emotional_intensity / 10.0

        return (
            self.weights["relevance"] * relevance +
            self.weights["recency"] * recency +
            self.weights["importance"] * importance +
            self.weights["emotional_intensity"] * emotional_intensity
        )

    def _compute_relevance(
        self,
        memory: MemoryEntry,
        context_lower: list[str],
        related_character_ids: list[str] | None,
        related_location: str | None,
    ) -> float:
        semantic_score = (
            self._keyword_relevance(memory, context_lower)
            if context_lower else 0.0
        )

        bonus = 0.0
        if related_character_ids:
            if any(c in related_character_ids for c in (memory.related_characters or [])):
                bonus += 0.3
        if related_location and memory.related_location == related_location:
            bonus += 0.2

        return min(1.0, semantic_score + bonus)

    @staticmethod
    def _keyword_relevance(memory: MemoryEntry, context_lower: list[str]) -> float:
        """Bidirectional substring match score. 0-1 range by match count / context length."""
        if not context_lower:
            return 0.0

        memory_text = " ".join(
            [memory.content]
            + (memory.tags or [])
            + (memory.related_characters or [])
            + [memory.related_location or ""]
        )
        memory_tokens = tokenize(memory_text)

        match_count = 0
        for keyword in context_lower:
            if any(kw in tok or tok in kw for tok in memory_tokens for kw in [keyword]):
                match_count += 1

        return match_count / len(context_lower)


# ─────────────────────── helpers ───────────────────────

def _absolute_tick(gt: GameTime, ticks_per_scene: int) -> int:
    return (gt.day - 1) * ticks_per_scene + gt.tick
