"""系统层：纯函数状态转换模块（可单元测试）。

每个 system 只读 state + 本 tick 已仲裁的 actions，返回 list[StatePatch]。
engine 统一 apply，避免多系统竞态。系统绝不直接改 state —— 这是可测性的根本。
"""
