"""集中配置。移植到 agentclaw 时可替换为你自己的 settings / models.json 加载逻辑。"""
from __future__ import annotations

import os
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # —— 数据库 / 缓存 ——
    # 形如 postgresql://user:pass@host:5432/db ；内部会自动转成 +asyncpg
    database_url: str = "postgresql://postgres:postgres@localhost:5432/swarm"
    redis_url: str | None = None  # 可选：跨进程实时（核心不依赖，留接口）

    # —— LLM（OpenAI 兼容；GLM/DeepSeek/Claude-兼容网关都走这里）——
    openai_api_key: str = "replace_me"
    openai_base_url: str = "https://api.deepseek.com/v1"
    openai_model: str = "deepseek-chat"

    # —— 运行时 ——
    agent_backend: str = "manual"   # "manual"（已验证的手写 ReAct）| "langgraph"（create_react_agent + checkpoint）
    agent_workdir: str = os.getcwd()  # bash 工具的工作区根（沙盒边界）
    token_limit: int = 256000         # 上下文用量条上限
    max_tool_rounds: int = 8          # 单次唤醒内 react 循环上限（create_react_agent 内部已限）
    cors_origins: str = "*"

    # —— 文生图（豆包 Seedream / 火山引擎 Ark，OpenAI images 兼容）——
    image_gen_api_key: str = ""                          # 留空则不生成地图美术
    image_gen_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    image_gen_model: str = "doubao-seedream-5-0-pro-260628"
    # 生成的地图图片存放目录（默认指向前端 public 目录，浏览器可直接访问 /world-maps/<id>.png）
    world_maps_dir: str = os.path.join(os.path.dirname(__file__), "..", "backend", "public", "world-maps")

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()


def async_database_url(url: str | None = None) -> str:
    """postgresql://  ->  postgresql+asyncpg://"""
    u = url or settings.database_url
    if u.startswith("postgresql+asyncpg://"):
        return u
    if u.startswith("postgresql://"):
        return u.replace("postgresql://", "postgresql+asyncpg://", 1)
    if u.startswith("postgres://"):
        return u.replace("postgres://", "postgresql+asyncpg://", 1)
    return u
