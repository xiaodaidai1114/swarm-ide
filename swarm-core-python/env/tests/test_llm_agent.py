"""LLM 接入单测（mock AsyncOpenAI）—— 验证「不自嗨」三道闸。

① test_tool_choice_required_is_passed：tool_choice="required" 被传入（强制动作）
② test_parses_legal_tool_call：tool_call → Action 解析
③ test_illegal_action_triggers_retry_with_world_feedback：非法动作 → 世界拒绝原因回填 → 重试
"""
import asyncio
from types import SimpleNamespace

from env.blueprint import MetaCfg, WorldBlueprint
from env.llm_agent import LLMAgentController
from env.state import AgentState, WorldState


def _state_with_agent(inv=None):
    bp = WorldBlueprint(meta=MetaCfg(name="t", grid_size=(6, 6), max_ticks=20, seed=1))
    st = WorldState(bp, seed=1)
    st.agents["a1"] = AgentState(agent_id="a1", pos=(1, 1), inventory=inv or {})
    return st


def _tc(name, args="{}", tcid="1"):
    return SimpleNamespace(id=tcid, function=SimpleNamespace(name=name, arguments=args))


def _fake_client(seq):
    seq = list(seq)

    async def create(**kw):
        tc = seq.pop(0) if seq else None
        return SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(tool_calls=[tc] if tc else None))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_parses_legal_tool_call(monkeypatch):
    st = _state_with_agent(inv={"berry": 2})        # eat 合法
    ctrl = LLMAgentController("a1", "test")
    monkeypatch.setattr("env.llm_agent._get_client",
                        lambda: _fake_client([_tc("eat", '{"item":"berry"}')]))
    action = asyncio.run(ctrl.decide(st))
    assert action.name == "eat" and action.args.get("item") == "berry"


def test_illegal_action_triggers_retry_with_world_feedback(monkeypatch):
    st = _state_with_agent(inv={})                  # 无资源 → gather 非法
    ctrl = LLMAgentController("a1", "test")
    monkeypatch.setattr("env.llm_agent._get_client",
                        lambda: _fake_client([_tc("gather", '{}'), _tc("wait", '{}')]))
    action = asyncio.run(ctrl.decide(st))
    assert action.name == "wait"                    # 重试后改选 wait
    hist = st.agents["a1"].llm_history
    assert any(m.get("role") == "tool" for m in hist)              # 世界反馈已回填
    assert any("非法" in (m.get("content") or "") for m in hist)


def test_tool_choice_required_is_passed(monkeypatch):
    st = _state_with_agent()
    ctrl = LLMAgentController("a1", "test")
    seen = {}

    async def create(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(tool_calls=[_tc("wait", '{}')]))])

    monkeypatch.setattr("env.llm_agent._get_client",
                        lambda: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    asyncio.run(ctrl.decide(st))
    assert seen.get("tool_choice") == "required"    # ★第一道闸
