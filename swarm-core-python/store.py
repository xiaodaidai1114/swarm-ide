"""数据仓库层（等价 swarm-ide 的 backend/src/lib/storage.ts 的 `store` 对象）。

5 张表：workspaces / agents / groups / group_members / messages。
关键语义（务必与原项目一致）：
  - 未读 = messages.send_time > 已读游标(send_time) AND sender_id <> 自己；游标为空=epoch（全未读）
  - P2P 频道 = group_members 恰好 2 成员且正好是 {A,B}；带去重事务
  - create_sub_agent_with_p2p：生子 Agent（parent_id=创建者）+ 自动建「人↔子」群（name=role）
  - messages 按 send_time 全局排序；llm_history 用 JSONB（存 OpenAI/LangChain 消息 dict 列表）

全部用原生 SQL（text），因为这些蜂群查询（P2P 检测/未读 cutoff/合并事务）用 SQL 表达最忠实。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import bindparam, text

from db import AsyncSessionLocal
from events import emit_ui


def _uid() -> str:
    return str(uuid.uuid4())


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if isinstance(dt, datetime) else dt


def _s(v: Any) -> str | None:
    """asyncpg 读出的 uuid 列是 uuid.UUID 对象；统一转成字符串（前端契约要求 str）。"""
    if v is None:
        return None
    return str(v)


def _parse_history(v: Any) -> list[dict]:
    """JSONB 可能以 str 或 list 返回；统一成 list[dict]。"""
    if v is None:
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except Exception:
            return []
    return v if isinstance(v, list) else []


def _emit_db(workspace_id: str, table: str, action: str, record_id: str | None = None) -> None:
    try:
        emit_ui(workspace_id, "ui.db.write", {"table": table, "action": action, "recordId": record_id})
    except Exception:
        pass


# ───────────────────────── workspace ─────────────────────────

async def create_workspace_with_defaults(name: str = "Default Workspace") -> dict:
    """原子创建：workspace + human Agent + assistant Agent + 默认群[human, assistant]。
    对应 swarm-ide createWorkspaceWithDefaults。"""
    ws_id, human_id, asst_id, group_id = _uid(), _uid(), _uid(), _uid()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                text("INSERT INTO workspaces (id, name) VALUES (:id, :name)"),
                {"id": ws_id, "name": name},
            )
            await s.execute(
                text(
                    "INSERT INTO agents (id, workspace_id, role, parent_id, llm_history) "
                    "VALUES (:id, :ws, :role, NULL, '[]'::jsonb)"
                ),
                [{"id": human_id, "ws": ws_id, "role": "human"},
                 {"id": asst_id, "ws": ws_id, "role": "assistant"}],
            )
            await s.execute(
                text("INSERT INTO groups (id, workspace_id, name) VALUES (:id, :ws, NULL)"),
                {"id": group_id, "ws": ws_id},
            )
            await s.execute(
                text(
                    "INSERT INTO group_members (group_id, user_id) VALUES (:g, :u)"
                    " ON CONFLICT DO NOTHING"
                ),
                [{"g": group_id, "u": human_id}, {"g": group_id, "u": asst_id}],
            )
    _emit_db(ws_id, "workspaces", "insert", ws_id)
    return {
        "workspaceId": ws_id,
        "humanAgentId": human_id,
        "assistantAgentId": asst_id,
        "defaultGroupId": group_id,
    }


async def ensure_workspace_defaults(workspace_id: str) -> dict:
    """幂等：确保工作区有 human + assistant + 默认群；返回三者 id。"""
    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(
                text(
                    "SELECT id, role FROM agents "
                    "WHERE workspace_id = :ws ORDER BY created_at LIMIT 2"
                ),
                {"ws": workspace_id},
            )
        ).all()
        human_id = next((_s(r.id) for r in row if r.role == "human"), None)
        asst_id = next((_s(r.id) for r in row if r.role == "assistant"), None)
        default_group_id = None
        if human_id and asst_id:
            g = (
                await s.execute(
                    text(
                        "SELECT g.id FROM groups g "
                        "WHERE g.workspace_id = :ws AND "
                        "(SELECT count(*) FROM group_members gm WHERE gm.group_id=g.id)=2 AND "
                        "(SELECT count(*) FROM group_members gm WHERE gm.group_id=g.id "
                        "  AND gm.user_id IN (:a,:b))=2 "
                        "ORDER BY g.created_at LIMIT 1"
                    ),
                    {"ws": workspace_id, "a": human_id, "b": asst_id},
                )
            ).first()
            default_group_id = _s(g.id) if g else None

    if not human_id or not asst_id:
        # 缺东西：兜底重建（不影响已存在数据）
        async with AsyncSessionLocal() as s:
            async with s.begin():
                if not human_id:
                    human_id = _uid()
                    await s.execute(
                        text("INSERT INTO agents (id, workspace_id, role, llm_history) "
                             "VALUES (:id,:ws,'human','[]'::jsonb)"),
                        {"id": human_id, "ws": workspace_id},
                    )
                if not asst_id:
                    asst_id = _uid()
                    await s.execute(
                        text("INSERT INTO agents (id, workspace_id, role, llm_history) "
                             "VALUES (:id,:ws,'assistant','[]'::jsonb)"),
                        {"id": asst_id, "ws": workspace_id},
                    )
                if not default_group_id:
                    default_group_id = _uid()
                    await s.execute(
                        text("INSERT INTO groups (id, workspace_id, name) VALUES (:id,:ws,NULL)"),
                        {"id": default_group_id, "ws": workspace_id},
                    )
                    await s.execute(
                        text("INSERT INTO group_members (group_id,user_id) VALUES (:g,:u) ON CONFLICT DO NOTHING"),
                        [{"g": default_group_id, "u": human_id},
                         {"g": default_group_id, "u": asst_id}],
                    )
    return {
        "workspaceId": workspace_id,
        "humanAgentId": human_id,
        "assistantAgentId": asst_id,
        "defaultGroupId": default_group_id,
    }


async def get_default_human_agent_id(workspace_id: str) -> str | None:
    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(
                text("SELECT id FROM agents WHERE workspace_id=:ws AND role='human' ORDER BY created_at LIMIT 1"),
                {"ws": workspace_id},
            )
        ).first()
    return _s(row.id) if row else None


async def list_workspaces() -> list[dict]:
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text("SELECT id, name, created_at FROM workspaces ORDER BY created_at"))).all()
    return [{"id": _s(r.id), "name": r.name, "createdAt": _iso(r.created_at)} for r in rows]


# ───────────────────────── agents ─────────────────────────

async def create_sub_agent_with_p2p(
    workspace_id: str, creator_id: str, role: str, guidance: str | None = None
) -> dict:
    """生子 Agent + 自动建「人↔子」群（name=role）。parent_id=creator。
    注意（与 README 口语不同）：建的是 人↔子 频道，不是 父↔子。"""
    defaults = await ensure_workspace_defaults(workspace_id)
    human_id = defaults["humanAgentId"]
    agent_id, group_id = _uid(), _uid()

    history: list[dict] = [
        {
            "role": "system",
            "content": (
                "You are an agent in an IM system.\n"
                f"Your agent_id is: {agent_id}.\n"
                f"Your workspace_id is: {workspace_id}.\n"
                f"Your role is: {role}.\n"
                "Act strictly as this role when replying. Be concise and helpful.\n"
                "Your replies are NOT automatically delivered to humans.\n"
                "To send messages, you MUST call tools like send_group_message or send_direct_message.\n"
                "You may use: self, list_agents, create, send, send_direct_message, send_group_message, "
                "create_group, list_groups, list_group_members, get_group_messages, bash.\n"
                + (f"\nAdditional instructions:\n{guidance}\n" if guidance else "")
            ),
        }
    ]

    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(
                text(
                    "INSERT INTO agents (id, workspace_id, role, parent_id, llm_history) "
                    "VALUES (:id,:ws,:role,:pid,CAST(:h AS jsonb))"
                ),
                {"id": agent_id, "ws": workspace_id, "role": role, "pid": creator_id, "h": json.dumps(history)},
            )
            await s.execute(
                text("INSERT INTO groups (id, workspace_id, name) VALUES (:id,:ws,:name)"),
                {"id": group_id, "ws": workspace_id, "name": role},
            )
            await s.execute(
                text("INSERT INTO group_members (group_id,user_id) VALUES (:g,:u) ON CONFLICT DO NOTHING"),
                [{"g": group_id, "u": human_id}, {"g": group_id, "u": agent_id}],
            )
    _emit_db(workspace_id, "agents", "insert", agent_id)
    emit_ui(workspace_id, "ui.agent.created", {"agent": {"id": agent_id, "role": role, "parentId": creator_id}})
    emit_ui(workspace_id, "ui.group.created",
            {"group": {"id": group_id, "name": role, "memberIds": [human_id, agent_id]}})
    return {"agentId": agent_id, "groupId": group_id, "createdAt": _iso(datetime.now(timezone.utc))}


async def list_agents(workspace_id: str | None = None) -> list[dict]:
    sql = "SELECT id, workspace_id, role, parent_id, llm_history, created_at FROM agents"
    params: dict = {}
    if workspace_id:
        sql += " WHERE workspace_id=:ws"
        params["ws"] = workspace_id
    sql += " ORDER BY created_at DESC"
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text(sql), params)).all()
    return [
        {
            "id": _s(r.id), "workspaceId": _s(r.workspace_id), "role": r.role,
            "parentId": _s(r.parent_id), "llmHistory": _parse_history(r.llm_history),
            "createdAt": _iso(r.created_at),
        }
        for r in rows
    ]


async def list_agents_meta(workspace_id: str) -> list[dict]:
    """轻量：不含 llm_history，含 parent_id（树渲染用）。"""
    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                text("SELECT id, role, parent_id, created_at FROM agents WHERE workspace_id=:ws ORDER BY created_at"),
                {"ws": workspace_id},
            )
        ).all()
    return [{"id": _s(r.id), "role": r.role, "parentId": _s(r.parent_id), "createdAt": _iso(r.created_at)} for r in rows]


async def get_agent(agent_id: str) -> dict:
    async with AsyncSessionLocal() as s:
        r = (
            await s.execute(
                text("SELECT id, role, parent_id, workspace_id, llm_history FROM agents WHERE id=:id"),
                {"id": agent_id},
            )
        ).first()
    if not r:
        raise KeyError("agent not found")
    return {"id": _s(r.id), "role": r.role, "parentId": _s(r.parent_id), "workspaceId": _s(r.workspace_id),
            "llmHistory": _parse_history(r.llm_history)}


async def get_role(agent_id: str) -> str | None:
    try:
        return (await get_agent(agent_id))["role"]
    except KeyError:
        return None


async def set_history(agent_id: str, history: list[dict], workspace_id: str | None = None) -> None:
    if not workspace_id:
        workspace_id = (await get_agent(agent_id))["workspaceId"]
    async with AsyncSessionLocal() as s:
        await s.execute(
            text("UPDATE agents SET llm_history=CAST(:h AS jsonb) WHERE id=:id"),
            {"h": json.dumps(history), "id": agent_id},
        )
        await s.commit()
    _emit_db(workspace_id, "agents", "update", agent_id)


# ───────────────────────── groups / members ─────────────────────────

async def find_latest_exact_p2p_group_id(
    workspace_id: str, member_a: str, member_b: str, preferred_name: str | None = None
) -> str | None:
    sql = """
        SELECT g.id FROM groups g
        WHERE g.workspace_id = :ws
          AND (SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id) = 2
          AND (SELECT count(*) FROM group_members gm WHERE gm.group_id = g.id
               AND gm.user_id IN (:a,:b)) = 2
        ORDER BY
          CASE WHEN :pref IS NOT NULL AND g.name = :pref THEN 0 ELSE 1 END,
          CASE WHEN g.name IS NOT NULL THEN 0 ELSE 1 END,
          (SELECT max(send_time) FROM messages m WHERE m.group_id = g.id) DESC NULLS LAST,
          g.created_at DESC
        LIMIT 1
    """
    async with AsyncSessionLocal() as s:
        r = (await s.execute(text(sql), {"ws": workspace_id, "a": member_a, "b": member_b, "pref": preferred_name})).first()
    return _s(r.id) if r else None


async def merge_duplicate_exact_p2p_groups(
    workspace_id: str, member_a: str, member_b: str, preferred_name: str | None = None
) -> str:
    """P2P 去重事务：找 {A,B} 的所有 2 人群，挑最佳为幸存者，其余的消息重指向→删成员→删群。无则新建。"""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            rows = (
                await s.execute(
                    text(
                        """SELECT g.id FROM groups g
                           WHERE g.workspace_id=:ws
                             AND (SELECT count(*) FROM group_members gm WHERE gm.group_id=g.id)=2
                             AND (SELECT count(*) FROM group_members gm WHERE gm.group_id=g.id
                                  AND gm.user_id IN (:a,:b))=2
                           ORDER BY
                             CASE WHEN :pref IS NOT NULL AND g.name=:pref THEN 0 ELSE 1 END,
                             CASE WHEN g.name IS NOT NULL THEN 0 ELSE 1 END,
                             (SELECT max(send_time) FROM messages m WHERE m.group_id=g.id) DESC NULLS LAST,
                             g.created_at DESC"""
                    ),
                    {"ws": workspace_id, "a": member_a, "b": member_b, "pref": preferred_name},
                )
            ).all()

            if not rows:
                gid = _uid()
                await s.execute(text("INSERT INTO groups (id, workspace_id, name) VALUES (:id,:ws,:name)"),
                                {"id": gid, "ws": workspace_id, "name": preferred_name})
                await s.execute(text("INSERT INTO group_members (group_id,user_id) VALUES (:g,:u) ON CONFLICT DO NOTHING"),
                                [{"g": gid, "u": member_a}, {"g": gid, "u": member_b}])
                return gid

            survivor = _s(rows[0].id)
            for dup in rows[1:]:
                await s.execute(
                    text("UPDATE messages SET group_id=:sur WHERE group_id=:dup AND workspace_id=:ws"),
                    {"sur": survivor, "dup": dup.id, "ws": workspace_id},
                )
                await s.execute(text("DELETE FROM group_members WHERE group_id=:dup"), {"dup": dup.id})
                await s.execute(text("DELETE FROM groups WHERE id=:dup"), {"dup": dup.id})
            if preferred_name:
                cur = (await s.execute(text("SELECT name FROM groups WHERE id=:id"), {"id": survivor})).first()
                if cur and cur.name != preferred_name:
                    await s.execute(text("UPDATE groups SET name=:n WHERE id=:id"), {"n": preferred_name, "id": survivor})
    return survivor


async def find_latest_exact_group_id(workspace_id: str, member_ids: list[str]) -> str | None:
    n = len(member_ids)
    stmt = (
        text(
            """SELECT g.id FROM groups g
               WHERE g.workspace_id=:ws
                 AND (SELECT count(DISTINCT user_id) FROM group_members gm WHERE gm.group_id=g.id)=:n
                 AND (SELECT count(*) FROM group_members gm WHERE gm.group_id=g.id
                      AND gm.user_id IN :members)=:n
               ORDER BY coalesce((SELECT max(send_time) FROM messages m WHERE m.group_id=g.id), g.created_at) DESC
               LIMIT 1"""
        )
        .bindparams(bindparam("members", expanding=True))
    )
    async with AsyncSessionLocal() as s:
        r = (await s.execute(stmt, {"ws": workspace_id, "n": n, "members": member_ids})).first()
    return _s(r.id) if r else None


async def create_group(workspace_id: str, member_ids: list[str], name: str | None = None) -> dict:
    gid = _uid()
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text("INSERT INTO groups (id, workspace_id, name) VALUES (:id,:ws,:name)"),
                            {"id": gid, "ws": workspace_id, "name": name})
            await s.execute(
                text("INSERT INTO group_members (group_id,user_id) VALUES (:g,:u) ON CONFLICT DO NOTHING"),
                [{"g": gid, "u": m} for m in member_ids],
            )
            created = (await s.execute(text("SELECT created_at FROM groups WHERE id=:id"), {"id": gid})).first()
    _emit_db(workspace_id, "groups", "insert", gid)
    return {"id": gid, "name": name, "createdAt": _iso(created.created_at) if created else None}


async def add_group_members(group_id: str, member_ids: list[str]) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text("INSERT INTO group_members (group_id,user_id) VALUES (:g,:u) ON CONFLICT DO NOTHING"),
            [{"g": group_id, "u": m} for m in member_ids],
        )
        await s.commit()


async def list_group_member_ids(group_id: str) -> list[str]:
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text("SELECT user_id FROM group_members WHERE group_id=:g"), {"g": group_id})).all()
    return [_s(r.user_id) for r in rows]


async def get_group_workspace_id(group_id: str) -> str:
    async with AsyncSessionLocal() as s:
        r = (await s.execute(text("SELECT workspace_id FROM groups WHERE id=:id"), {"id": group_id})).first()
    if not r:
        raise KeyError("group not found")
    return _s(r.workspace_id)


async def set_group_context_tokens(group_id: str, tokens: int) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(text("UPDATE groups SET context_tokens=:t WHERE id=:id"), {"t": tokens, "id": group_id})
        await s.commit()


# ───────────────────────── messages ─────────────────────────

async def send_message(group_id: str, sender_id: str, content: str, content_type: str = "text") -> dict:
    async with AsyncSessionLocal() as s:
        ws = (await s.execute(text("SELECT workspace_id FROM groups WHERE id=:id"), {"id": group_id})).first()
        if not ws:
            raise KeyError("group not found")
        mid = _uid()
        row = (
            await s.execute(
                text(
                    "INSERT INTO messages (id, workspace_id, group_id, sender_id, content_type, content) "
                    "VALUES (:id,:ws,:g,:s,:ct,:c) RETURNING send_time"
                ),
                {"id": mid, "ws": ws.workspace_id, "g": group_id, "s": sender_id, "ct": content_type, "c": content},
            )
        ).first()
        await s.commit()
    _emit_db(ws.workspace_id, "messages", "insert", mid)
    return {"id": mid, "sendTime": _iso(row.send_time) if row else None}


async def send_direct_message(
    workspace_id: str, from_id: str, to_id: str, content: str,
    content_type: str = "text", group_name: str | None = None, new_thread: bool = False,
    observer_human_id: str | None = None,
) -> dict:
    """P2P/多人路由：2 人→去重复用；≥3 人→精确集合去重；new_thread→强制新建。"""
    members = [from_id, to_id]
    if observer_human_id and observer_human_id not in members:
        members.append(observer_human_id)

    if new_thread:
        created = await create_group(workspace_id, members, group_name)
        group_id, channel = created["id"], "new_thread"
    elif len(members) == 2:
        existing = await find_latest_exact_p2p_group_id(workspace_id, members[0], members[1], group_name)
        group_id = await merge_duplicate_exact_p2p_groups(workspace_id, members[0], members[1], group_name)
        channel = "reuse_existing_group" if existing else "new_group"
    else:
        existing = await find_latest_exact_group_id(workspace_id, members)
        if existing:
            group_id, channel = existing, "reuse_existing_group"
        else:
            created = await create_group(workspace_id, members, group_name)
            group_id, channel = created["id"], "new_group"

    sent = await send_message(group_id, from_id, content, content_type)
    return {"groupId": group_id, "messageId": sent["id"], "sendTime": sent["sendTime"], "channel": channel}


async def list_messages(group_id: str) -> list[dict]:
    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                text("SELECT id, workspace_id, group_id, sender_id, content_type, content, send_time "
                     "FROM messages WHERE group_id=:g ORDER BY send_time"),
                {"g": group_id},
            )
        ).all()
    return [
        {
            "id": _s(r.id), "workspaceId": _s(r.workspace_id), "groupId": _s(r.group_id), "senderId": _s(r.sender_id),
            "contentType": r.content_type, "content": r.content, "sendTime": _iso(r.send_time),
        }
        for r in rows
    ]


# ───────────────────────── unread / read ─────────────────────────

async def list_unread_by_group(agent_id: str) -> list[dict]:
    """单查询：该 agent 每个群的未读（send_time>游标 且 sender≠自己），按群分组。"""
    sql = """
        SELECT m.group_id, m.id, m.sender_id, m.content_type, m.content, m.send_time
        FROM messages m
        JOIN group_members gm ON gm.group_id = m.group_id AND gm.user_id = :agent
        LEFT JOIN messages lm ON lm.id = gm.last_read_message_id
        WHERE m.sender_id <> :agent
          AND m.send_time > COALESCE(lm.send_time, 'epoch'::timestamptz)
        ORDER BY m.group_id, m.send_time
    """
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text(sql), {"agent": agent_id})).all()
    buckets: dict[str, list[dict]] = {}
    for r in rows:
        buckets.setdefault(_s(r.group_id), []).append(
            {"id": _s(r.id), "senderId": _s(r.sender_id), "contentType": r.content_type,
             "content": r.content, "sendTime": _iso(r.send_time)}
        )
    return [{"groupId": gid, "messages": msgs} for gid, msgs in buckets.items()]


async def mark_read_to(group_id: str, reader_id: str, message_id: str) -> None:
    async with AsyncSessionLocal() as s:
        await s.execute(
            text("UPDATE group_members SET last_read_message_id=:mid WHERE group_id=:g AND user_id=:u"),
            {"mid": message_id, "g": group_id, "u": reader_id},
        )
        await s.commit()
    _emit_db(await get_group_workspace_id(group_id), "group_members", "update", None)


async def mark_read(group_id: str, reader_id: str) -> None:
    async with AsyncSessionLocal() as s:
        r = (
            await s.execute(
                text("SELECT id FROM messages WHERE group_id=:g ORDER BY send_time DESC LIMIT 1"), {"g": group_id}
            )
        ).first()
        if r:
            await s.execute(
                text("UPDATE group_members SET last_read_message_id=:mid WHERE group_id=:g AND user_id=:u"),
                {"mid": r.id, "g": group_id, "u": reader_id},
            )
            await s.commit()


async def _unread_count(group_id: str, agent_id: str, s) -> int:
    r = (
        await s.execute(
            text(
                """SELECT count(*) FROM messages m
                   JOIN group_members gm ON gm.group_id=m.group_id AND gm.user_id=:agent
                   LEFT JOIN messages lm ON lm.id=gm.last_read_message_id
                   WHERE m.group_id=:g AND m.sender_id<>:agent
                     AND m.send_time > COALESCE(lm.send_time,'epoch'::timestamptz)"""
            ),
            {"g": group_id, "agent": agent_id},
        )
    ).first()
    return int(r[0]) if r else 0


async def list_groups(workspace_id: str | None = None, agent_id: str | None = None) -> list[dict]:
    """侧边栏查询。给 agent_id 则只列该 agent 可见的群。每群带 member_ids/last_message/unread_count。"""
    sql = "SELECT id, workspace_id, name, context_tokens, created_at FROM groups"
    params: dict = {}
    if agent_id:
        sql += " JOIN group_members gm ON gm.group_id = groups.id AND gm.user_id = :agent"
        params["agent"] = agent_id
    if workspace_id:
        sql += (" WHERE " if "WHERE" not in sql else " AND ") + "groups.workspace_id = :ws"
        params["ws"] = workspace_id
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text(sql), params)).all()
        out = []
        for r in rows:
            members = (await s.execute(text("SELECT user_id FROM group_members WHERE group_id=:g"), {"g": r.id})).all()
            last = (
                await s.execute(
                    text("SELECT id, sender_id, content, send_time FROM messages WHERE group_id=:g "
                         "ORDER BY send_time DESC LIMIT 1"),
                    {"g": r.id},
                )
            ).first()
            unread = await _unread_count(r.id, agent_id, s) if agent_id else 0
            out.append(
                {
                    "id": _s(r.id), "workspaceId": _s(r.workspace_id), "name": r.name,
                    "memberIds": [_s(m.user_id) for m in members], "unreadCount": unread,
                    "contextTokens": r.context_tokens or 0,
                    "lastMessage": (
                        {"id": _s(last.id), "senderId": _s(last.sender_id), "content": last.content,
                         "sendTime": _iso(last.send_time)}
                        if last else None
                    ),
                    "updatedAt": _iso(last.send_time) if last else _iso(r.created_at),
                    "createdAt": _iso(r.created_at),
                }
            )
    out.sort(key=lambda g: g["updatedAt"] or "", reverse=True)
    return out


# ───────────────────────── graph ─────────────────────────

async def agent_graph(workspace_id: str, limit_messages: int = 2000) -> dict:
    """拓扑图数据源：节点=agents(parent_id 树)，边=群内成员间消息计数。"""
    async with AsyncSessionLocal() as s:
        agents = (
            await s.execute(
                text("SELECT id, role, parent_id, created_at FROM agents WHERE workspace_id=:ws"), {"ws": workspace_id}
            )
        ).all()
        # 边：按群聚合，统计每对成员间的消息数（近似：群内消息按 sender 分布）
        edges_rows = (
            await s.execute(
                text(
                    """SELECT m.sender_id AS from_id, gm.user_id AS to_id,
                              count(*) AS cnt, max(m.send_time) AS last_send
                       FROM messages m
                       JOIN group_members gm ON gm.group_id = m.group_id
                       WHERE m.workspace_id=:ws AND gm.user_id<>m.sender_id
                       GROUP BY m.sender_id, gm.user_id LIMIT :lim"""
                ),
                {"ws": workspace_id, "lim": limit_messages},
            )
        ).all()
    nodes = [{"id": _s(a.id), "role": a.role, "parentId": _s(a.parent_id)} for a in agents]
    edges = [{"from": _s(e.from_id), "to": _s(e.to_id), "count": int(e.cnt), "lastSendTime": _iso(e.last_send)} for e in edges_rows]
    return {"nodes": nodes, "edges": edges, "meta": {"workspaceId": workspace_id}}
