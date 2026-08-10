"""冲突仲裁单测：同格移动 + 采集争抢。"""
from env.blueprint import MetaCfg, WorldBlueprint
from env.conflict import ConflictResolver
from env.state import Action, AgentState, WorldState


def _state():
    bp = WorldBlueprint(meta=MetaCfg(name="t", grid_size=(6, 6), max_ticks=10, seed=1))
    st = WorldState(bp, seed=1)
    return st


def test_two_agents_same_target_one_wins():
    st = _state()
    st.agents["a1"] = AgentState("a1", (0, 0))
    st.agents["a2"] = AgentState("a2", (0, 0))      # 同格，都向东 → (1,0) 冲突
    actions = {
        "a1": Action("a1", "move", {"direction": "E"}),
        "a2": Action("a2", "move", {"direction": "E"}),
    }
    resolved = ConflictResolver(seed=1).resolve(st, actions)
    valid = [aid for aid, a in resolved.items() if a.name == "move" and a.valid]
    assert len(valid) == 1                            # 只有一个赢家
    losers = [a for a in resolved.values() if not a.valid]
    assert losers and "占据" in losers[0].failure_reason


def test_gather_race_depletes():
    st = _state()
    st.agents["a1"] = AgentState("a1", (1, 1))
    st.agents["a2"] = AgentState("a2", (1, 1))
    # 手工放 1 单位资源在该格
    from env.state import ResourceStack
    st.resources[(1, 1)] = [ResourceStack("berry", 1, 5, False, 0, 0)]
    actions = {
        "a1": Action("a1", "gather", {}),
        "a2": Action("a2", "gather", {}),
    }
    resolved = ConflictResolver(seed=1).resolve(st, actions)
    failed = [a for a in resolved.values() if not a.valid]
    assert failed and "采完" in failed[0].failure_reason
