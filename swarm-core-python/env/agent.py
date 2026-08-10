"""AgentController 抽象 + RandomController（基线 / 占位）。

controller.decide(state) -> Action：每个 active agent 每 tick 调一次。
LLMAgentController 在 llm_agent.py。RandomController 随机选合法动作，作为对比基线与非 LLM 占位。
"""
from __future__ import annotations

import random

from .state import Action


class AgentController:
    def __init__(self, agent_id: str):
        self.agent_id = agent_id

    async def decide(self, state) -> Action:
        raise NotImplementedError


class RandomController(AgentController):
    def __init__(self, agent_id: str, seed: int | None = None):
        super().__init__(agent_id)
        self.rng = random.Random(seed)

    async def decide(self, state) -> Action:
        legal = state.legal_actions(self.agent_id)
        if not legal:
            return Action(self.agent_id, "wait")
        name = self.rng.choice(legal)
        args: dict = {}
        if name == "move":
            args = {"direction": self.rng.choice(["N", "S", "E", "W"])}
        elif name == "sleep":
            args = {"hours": self.rng.choice([3, 4, 5, 6])}
        return Action(self.agent_id, name, args)
