"""World emotion system — pure functions extracted from WorldX emotion-manager.ts.

Formulas are identical to the original:
  - update_emotion: leaky integrator (EMA) with smoothing factor 0.3 for valence, 0.2 for arousal
  - decay_emotion: exponential decay toward neutral baseline (valence→0, arousal→3)
  - get_emotion_label: 2D categorical mapping (valence × arousal → Chinese label)
"""
from __future__ import annotations


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# ─────────────────────── Emotion update / decay ───────────────────────

def update_emotion(
    current_valence: float,
    current_arousal: float,
    event_valence: float,
    event_intensity: float,
) -> tuple[float, float]:
    """Apply an emotional event to the current state using EMA blending.
    current_valence: -5..5, current_arousal: 0..10
    event_valence: -3..3, event_intensity: 1..8
    Returns (new_valence, new_arousal): both clamped to valid ranges.
    """
    valence = clamp(current_valence * 0.7 + event_valence * 0.3, -5.0, 5.0)
    arousal = clamp(current_arousal * 0.8 + event_intensity * 0.2, 0.0, 10.0)
    return valence, arousal


def decay_emotion(valence: float, arousal: float) -> tuple[float, float]:
    """Passive decay toward neutral baseline (valence→0, arousal→3) per tick.
    Half-life ≈ 13.5 ticks.
    """
    new_valence = valence * 0.95
    new_arousal = arousal * 0.95 + 3.0 * 0.05
    return new_valence, new_arousal


# ─────────────────────── Emotion labeling ───────────────────────

# 2D categorical mapping (valence × arousal) → Chinese emotion label
# Arousal threshold: high >= 6, mid [3..6), low < 3
# Valence threshold: positive >= +2, neutral (-2 .. +2), negative <= -2
_EMOTION_GRID = {
    #   (valence, arousal) → label
    (1, 1): "兴奋",    (0, 1): "紧张",    (-1, 1): "愤怒",
    (1, 0): "满足",    (0, 0): "平静",    (-1, 0): "沮丧",
    (1, -1): "安宁",   (-1, -1): "悲伤",
}
# arousal = -1 means low, 0 = mid, 1 = high
# valence = 1 positive, 0 neutral, -1 negative


def get_emotion_label(valence: float, arousal: float) -> str:
    """Map (valence, arousal) to a Chinese emotion label.

    2D mapping:
    | Arousal \ Valence | >= +2 (pos)  | (-2,+2) (neutral) | <= -2 (neg) |
    | >= 6  (high)      | 兴奋          | 紧张              | 愤怒         |
    | [3,6) (mid)       | 满足          | 平静              | 沮丧         |
    | < 3   (low)       | 安宁          | 平静/无聊(*)      | 悲伤         |

    (*) arousal <= 1 → 无聊, otherwise 平静
    """
    if arousal >= 6.0:
        if valence >= 2.0:
            return "兴奋"
        if valence <= -2.0:
            return "愤怒"
        return "紧张"

    if arousal >= 3.0:
        if valence >= 2.0:
            return "满足"
        if valence <= -2.0:
            return "沮丧"
        return "平静"

    # arousal < 3.0
    if valence >= 2.0:
        return "安宁"
    if valence <= -2.0:
        return "悲伤"
    # neutral valence + low arousal: special case for "bored"
    if arousal <= 1.0:
        return "无聊"
    return "平静"
