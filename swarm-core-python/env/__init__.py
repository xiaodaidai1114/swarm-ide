"""HiveEnv — 给 LLM agent 一个有规则的生存世界，根除自嗨。

三层架构（deep-module 原则）：
  Layer 1 systems/   纯函数状态转换（只读 state → list[StatePatch]），可单测
  Layer 2 engine.py  唯一 apply 入口 + TickRunner + ConflictResolver，避免竞态
  Layer 3 broadcast  可插拔渲染（控制台 IM 直播 / SSE / 未来 Vue 面板）

「不自嗨」三道闸：
  ① tool_choice="required" 强制 LLM 输出作用于世界的动作（禁闲聊）
  ② materialize_action 真物理执行（动作效果由世界算，不是 LLM 说了算）
  ③ 下 tick 把真实结果作为 last_action_result 回填进观察（世界打脸）
"""
from .blueprint import WorldBlueprint, load_blueprint
from .engine import build_controllers, build_systems, run_world
from .state import Action, AgentState, Observation, WorldState

__all__ = [
    "WorldBlueprint", "load_blueprint",
    "WorldState", "AgentState", "Action", "Observation",
    "run_world", "build_systems", "build_controllers",
]
