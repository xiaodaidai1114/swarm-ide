"""系统层单测：纯函数 tick 的确定性输出。"""
from env.blueprint import MetaCfg, PhysiologyCfg, WorldBlueprint
from env.state import AgentState, WorldState
from env.systems.physiology import PhysiologySystem


def _state(hunger=0, thirst=0, injuries=None):
    bp = WorldBlueprint(meta=MetaCfg(name="t", grid_size=(6, 6), max_ticks=10, seed=1))
    st = WorldState(bp, seed=1)
    a = AgentState(agent_id="a1", pos=(1, 1), hunger=hunger, thirst=thirst,
                   injuries=injuries or [])
    st.agents["a1"] = a
    return st


def test_starvation_drops_health():
    st = _state(hunger=100)
    cfg = PhysiologyCfg()
    patches = PhysiologySystem(cfg).tick(st, {})
    dmg = [p for p in patches if p.target == "a1" and p.field == "health"
           and abs(p.value + cfg.starvation_damage) < 1e-9]
    assert dmg, "饥饿到 100 应产出 starve 伤害 patch"


def test_metabolism_advances_hunger_thirst():
    st = _state()
    cfg = PhysiologyCfg()
    patches = PhysiologySystem(cfg).tick(st, {})
    fields = {(p.field, round(p.value, 3)) for p in patches if p.target == "a1"}
    assert ("hunger", cfg.hunger_rate) in fields
    assert ("thirst", cfg.thirst_rate) in fields


def test_bleeding_costs_health():
    st = _state(injuries=["bleeding"])
    cfg = PhysiologyCfg()
    patches = PhysiologySystem(cfg).tick(st, {})
    assert any(p.field == "health" and abs(p.value + cfg.bleed_rate) < 1e-9 for p in patches)


def test_dead_agent_skipped():
    st = _state()
    st.agents["a1"].alive = False
    patches = PhysiologySystem(PhysiologyCfg()).tick(st, {})
    assert not any(p.target == "a1" for p in patches)
