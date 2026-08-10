"""WorldState 深模块单测：apply_patch 语义 / clamp / inventory / 死亡 / 终局。"""
import os

from env.blueprint import MetaCfg, WorldBlueprint
from env.patch import StatePatch
from env.state import AgentState, WorldState


def _state():
    bp = WorldBlueprint(meta=MetaCfg(name="t", grid_size=(6, 6), max_ticks=10, seed=1))
    st = WorldState(bp, seed=1)
    st.agents["a1"] = AgentState(agent_id="a1", pos=(0, 0))
    return st


def test_clamp_health_hunger():
    st = _state()
    st.apply_patch(StatePatch("a1", "health", "add", -150, "t"))
    assert st.agents["a1"].health == 0
    st.apply_patch(StatePatch("a1", "hunger", "add", 200))
    assert st.agents["a1"].hunger == 100


def test_inventory_dot_field():
    st = _state()
    st.apply_patch(StatePatch("a1", "inventory.berry", "add", 3))
    assert st.agents["a1"].inventory["berry"] == 3
    st.apply_patch(StatePatch("a1", "inventory.berry", "add", -1))
    assert st.agents["a1"].inventory["berry"] == 2
    st.apply_patch(StatePatch("a1", "inventory.berry", "add", -10))   # 不会变负
    assert st.agents["a1"].inventory["berry"] == 0


def test_death_sets_death_tick():
    st = _state()
    st._tick = 5
    st.apply_patch(StatePatch("a1", "alive", "set", False))
    assert st.agents["a1"].alive is False
    assert st.agents["a1"].death_tick == 5


def test_is_done_extinction():
    st = _state()
    st.agents["a1"].alive = False
    done, summary = st.is_done()
    assert done and summary["win_condition"] == "extinction"


def test_trigger_event_does_not_mutate_state():
    st = _state()
    ok = st.apply_patch(StatePatch("global", "event", "trigger_event",
                                   {"name": "x"}, "t"))
    assert ok is False
    assert st.agents["a1"].health == 100   # 状态未变


def test_legal_actions_basics():
    st = _state()
    legal = st.legal_actions("a1")
    assert "wait" in legal and "move" in legal
    assert "gather" not in legal           # 当前格无资源
    assert "attack" not in legal           # 无他人
