"""数据库引擎 + 会话 + 建表（CREATE TABLE IF NOT EXISTS，等价 swarm-ide 的 ensureSchema）。

5 张表与 swarm-ide 完全对齐：
  workspaces / agents / groups / group_members / messages
要点：
  - agents.parent_id 无 DB 外键（应用层维护，便于重定向）
  - group_members 复合主键 (group_id, user_id)，last_read_message_id 是已读游标
  - messages 按 send_time 全局排序
  - llm_history 用 JSONB（swarm-ide 用 text，这里升级为 JSONB）
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import async_database_url

engine = create_async_engine(async_database_url(), pool_size=10, max_overflow=5, future=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncSession:
    """FastAPI 依赖：提供一个事务会话。"""
    async with AsyncSessionLocal() as session:
        yield session


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workspaces (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agents (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces(id),
    role text NOT NULL,
    parent_id uuid,                                  -- 无外键，应用层维护
    llm_history jsonb NOT NULL DEFAULT '[]'::jsonb,  -- 对话历史（LangChain dict 格式）
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS groups (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces(id),
    name text,
    context_tokens integer DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id uuid NOT NULL REFERENCES groups(id),
    user_id uuid NOT NULL,
    last_read_message_id uuid,                       -- 已读游标
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL REFERENCES groups(id),
    sender_id uuid NOT NULL,
    content_type text NOT NULL DEFAULT 'text',
    content text NOT NULL,
    send_time timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_messages_group_time ON messages (group_id, send_time);
CREATE INDEX IF NOT EXISTS idx_messages_ws_time   ON messages (workspace_id, send_time);
CREATE INDEX IF NOT EXISTS idx_agents_workspace   ON agents (workspace_id);
CREATE INDEX IF NOT EXISTS idx_agents_parent      ON agents (parent_id);

-- ── WorldX integration: world simulation tables ──

CREATE TABLE IF NOT EXISTS worlds (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces(id),
    scene_config jsonb NOT NULL DEFAULT '{}'::jsonb,
    world_config jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'idle',
    game_day integer NOT NULL DEFAULT 1,
    game_tick integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_world_state (
    agent_id uuid PRIMARY KEY REFERENCES agents(id),
    world_id uuid NOT NULL REFERENCES worlds(id),
    location text NOT NULL DEFAULT 'main_area',
    main_area_point_id text,
    current_action text,
    current_action_target text,
    action_start_tick integer NOT NULL DEFAULT 0,
    action_end_tick integer NOT NULL DEFAULT 0,
    emotion_valence real NOT NULL DEFAULT 1.0,
    emotion_arousal real NOT NULL DEFAULT 3.0,
    curiosity real NOT NULL DEFAULT 80.0,
    energy real NOT NULL DEFAULT 100.0,
    hunger real NOT NULL DEFAULT 100.0,
    social real NOT NULL DEFAULT 100.0
);

CREATE TABLE IF NOT EXISTS memories (
    id uuid PRIMARY KEY,
    character_id uuid NOT NULL,
    type text NOT NULL,
    content text NOT NULL,
    game_day integer NOT NULL,
    game_tick integer NOT NULL,
    importance integer DEFAULT 5,
    emotional_valence real DEFAULT 0,
    emotional_intensity real DEFAULT 0,
    related_characters jsonb NOT NULL DEFAULT '[]'::jsonb,
    related_location text NOT NULL DEFAULT '',
    related_objects jsonb NOT NULL DEFAULT '[]'::jsonb,
    tags jsonb NOT NULL DEFAULT '[]'::jsonb,
    decay_factor real DEFAULT 1.0,
    access_count integer DEFAULT 0,
    is_long_term integer DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_memories_char      ON memories (character_id);
CREATE INDEX IF NOT EXISTS idx_memories_char_day  ON memories (character_id, game_day DESC, game_tick DESC);
CREATE INDEX IF NOT EXISTS idx_memories_char_imp  ON memories (character_id, importance DESC);

CREATE TABLE IF NOT EXISTS world_events (
    id uuid PRIMARY KEY,
    world_id uuid NOT NULL REFERENCES worlds(id),
    game_day integer NOT NULL,
    game_tick integer NOT NULL,
    type text NOT NULL,
    actor_id uuid,
    target_id text,
    location text NOT NULL DEFAULT '',
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    tags jsonb NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_world_events_time   ON world_events (world_id, game_day DESC, game_tick DESC);
CREATE INDEX IF NOT EXISTS idx_world_events_actor  ON world_events (actor_id);

CREATE TABLE IF NOT EXISTS world_globals (
    world_id uuid NOT NULL REFERENCES worlds(id),
    key text NOT NULL,
    value text NOT NULL DEFAULT '',
    PRIMARY KEY (world_id, key)
);
"""


async def ensure_schema() -> None:
    """幂等建表。等价 POST /api/admin/init-db。"""
    from sqlalchemy import text
    async with engine.begin() as conn:
        for stmt in [s.strip() for s in SCHEMA_SQL.split(";") if s.strip()]:
            await conn.execute(text(stmt))
