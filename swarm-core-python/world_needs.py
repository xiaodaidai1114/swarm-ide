"""World needs system — pure functions extracted from WorldX needs-manager.ts.

Currently only models 'curiosity' drain. Higher intuition_level → faster curiosity decay
(counter-intuitive but deliberate: intuitive characters get bored more quickly).
"""
from __future__ import annotations

from world_types import AgentWorldState, WorldCharacterProfile

# Actions that drain curiosity at ~2x rate (substring match on current_action)
STRENUOUS_ACTIONS = {"explore", "work", "exercise", "build", "repair"}


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def decay_needs(
    agent_state: AgentWorldState,
    profile: WorldCharacterProfile,
    _tick: int = 0,
) -> dict:
    """Apply per-tick need decay. Returns a partial state dict to merge into AgentWorldState.

    Curiosity drain:
      - strenuous actions: -(1 + 1.0 * intuitionLevel)
      - other:             -(0.5 + 1.0 * intuitionLevel)
    Clamped to [0, 100].

    Args:
        agent_state: current agent state
        profile: character profile (for intuitionLevel)
        _tick: kept for signature compatibility with WorldX original (unused)
    """
    is_strenuous = (
        agent_state.current_action is not None
        and any(a in (agent_state.current_action or "") for a in STRENUOUS_ACTIONS)
    )
    curiosity_delta = (
        -(1.0 + 1.0 * profile.intuition_level) if is_strenuous
        else -(0.5 + 1.0 * profile.intuition_level)
    )
    new_curiosity = clamp(agent_state.curiosity + curiosity_delta, 0.0, 100.0)
    return {"curiosity": new_curiosity}
