"""LangGraph 大脑（Phase 3）。

把单个 Agent 的「思考」交给 langgraph.prebuilt.create_react_agent：
  - 蜂群工具注册为 @tool（闭包持有 agent 上下文）
  - 对话历史由 AsyncPostgresSaver（checkpoint）持久化，thread_id = agent_id
    → 因此【不再读写 agents.llm_history 列做对话存储】（仅用其首条 system msg 作为身份提示来源）
  - astream_events → 映射成 agent.stream / ui.* 事件，与手动版前端契约一致

外层 AgentRunner 唤醒循环不变。通过 settings.agent_backend=="langgraph" 启用。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

import store
from config import settings
from events import emit_agent, emit_ui

SEND_TOOL_NAMES = {"send", "send_direct_message", "send_group_message"}

# ───────────────────────── 单例：checkpointer / model ─────────────────────────

_pool: AsyncConnectionPool | None = None
_saver: AsyncPostgresSaver | None = None
_model: ChatOpenAI | None = None


async def get_saver() -> AsyncPostgresSaver:
    global _pool, _saver
    if _saver is None:
        _pool = AsyncConnectionPool(
            conninfo=settings.database_url, open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0},
        )
        await _pool.open()
        _saver = AsyncPostgresSaver(conn=_pool)
        await _saver.setup()  # 建 checkpoint 表（独立于 swarm 的 5 张表）
    return _saver


def get_model() -> ChatOpenAI:
    global _model
    if _model is None:
        _model = ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            streaming=True,
        )
    return _model


# ───────────────────────── 蜂群工具（@tool，闭包持有上下文）─────────────────────────

def make_tools(agent_id: str, workspace_id: str, ensure_runner, wake_agent) -> list:
    """每个 Agent 一组工具，闭包绑定自身身份 + runner 回调。返回 JSON 字符串（LangGraph 约定）。"""

    async def _notify(group_id: str, sender_id: str, message_id: str, send_time: str):
        members = await store.list_group_member_ids(group_id)
        emit_ui(workspace_id, "ui.message.created",
                {"groupId": group_id, "memberIds": members,
                 "message": {"id": message_id, "senderId": sender_id, "sendTime": send_time}})
        for m in members:
            if m == sender_id:
                continue
            role = await store.get_role(m)
            if role in (None, "human"):
                continue
            ensure_runner(m)
            wake_agent(m, "direct_message")

    @tool
    async def self_tool() -> str:
        """Return your own identity (agent_id, workspace_id, role)."""
        role = await store.get_role(agent_id)
        return json.dumps({"ok": True, "agentId": agent_id, "workspaceId": workspace_id, "role": role})

    @tool
    async def list_agents() -> str:
        """List all agents in the workspace (ids + roles)."""
        return json.dumps({"ok": True, "agents": await store.list_agents_meta(workspace_id)})

    @tool
    async def create(role: str, guidance: str = "") -> str:
        """Create a sub-agent with the given role for delegation. Returns {agentId, groupId}."""
        res = await store.create_sub_agent_with_p2p(workspace_id, agent_id, role, guidance or None)
        ensure_runner(res["agentId"])
        return json.dumps({"ok": True, **res})

    @tool
    async def send(to: str, content: str) -> str:
        """Send a direct message to another agent_id. P2P channel is created/reused automatically."""
        delivered = await store.send_direct_message(workspace_id, agent_id, to, content)
        await _notify(delivered["groupId"], agent_id, delivered["messageId"], delivered["sendTime"])
        return json.dumps({"ok": True, **delivered})

    @tool
    async def send_direct_message(toAgentId: str, content: str, contentType: str = "text") -> str:
        """Send a direct message to another agent. Creates/reuses a P2P group."""
        delivered = await store.send_direct_message(workspace_id, agent_id, toAgentId, content, contentType)
        await _notify(delivered["groupId"], agent_id, delivered["messageId"], delivered["sendTime"])
        return json.dumps({"ok": True, **delivered})

    @tool
    async def send_group_message(groupId: str, content: str, contentType: str = "text") -> str:
        """Send a message to a group."""
        members = await store.list_group_member_ids(groupId)
        if agent_id not in members:
            return json.dumps({"ok": False, "error": "Access denied"})
        sent = await store.send_message(groupId, agent_id, content, contentType)
        await _notify(groupId, agent_id, sent["id"], sent["sendTime"])
        return json.dumps({"ok": True, **sent})

    @tool
    async def create_group(memberIds: list[str], name: str = "") -> str:
        """Create a group with the given member ids (>=2)."""
        members = [m for m in memberIds if m]
        if len(members) < 2:
            return json.dumps({"ok": False, "error": "memberIds must have >= 2 members"})
        if agent_id not in members:
            members.append(agent_id)
        if len(members) == 2:
            gid = await store.merge_duplicate_exact_p2p_groups(workspace_id, members[0], members[1], name or None)
        else:
            existing = await store.find_latest_exact_group_id(workspace_id, members)
            gid = existing or (await store.create_group(workspace_id, members, name or None))["id"]
        emit_ui(workspace_id, "ui.group.created", {"group": {"id": gid, "name": name or None, "memberIds": members}})
        return json.dumps({"ok": True, "groupId": gid, "name": name or None})

    @tool
    async def list_groups() -> str:
        """List visible groups for this agent."""
        return json.dumps({"ok": True, "groups": await store.list_groups(workspace_id, agent_id)})

    @tool
    async def list_group_members(groupId: str) -> str:
        """List member ids for a group."""
        members = await store.list_group_member_ids(groupId)
        if agent_id not in members:
            return json.dumps({"ok": False, "error": "Access denied"})
        return json.dumps({"ok": True, "members": members})

    @tool
    async def get_group_messages(groupId: str) -> str:
        """Fetch full message history for a group."""
        members = await store.list_group_member_ids(groupId)
        if agent_id not in members:
            return json.dumps({"ok": False, "error": "Access denied"})
        return json.dumps({"ok": True, "messages": await store.list_messages(groupId)})

    @tool
    async def bash(command: str, cwd: str = "", timeoutMs: int = 120000) -> str:
        """Run a shell command. Returns stdout/stderr/exitCode."""
        try:
            proc = await asyncio.create_subprocess_shell(
                command, cwd=settings.agent_workdir,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeoutMs / 1000)
            return json.dumps({"ok": proc.returncode == 0, "stdout": out.decode(errors="replace"),
                               "stderr": err.decode(errors="replace"), "exitCode": proc.returncode})
        except asyncio.TimeoutError:
            return json.dumps({"ok": False, "error": "timeout"})

    return [self_tool, list_agents, create, send, send_direct_message, send_group_message,
            create_group, list_groups, list_group_members, get_group_messages, bash]


# ───────────────────────── 构建 Agent（按 agent_id 缓存）─────────────────────────

_agents: dict[str, Any] = {}


def _extract_prompt(seed_history: list[dict], agent_id: str, workspace_id: str, role: str) -> str:
    """身份提示来自 create_sub_agent_with_p2p 写入 llm_history[0] 的 system 消息；否则用默认。"""
    if seed_history and seed_history[0].get("role") == "system":
        return seed_history[0].get("content", "")
    return (
        "You are an agent in an IM system.\n"
        f"Your agent_id is: {agent_id}.\nYour workspace_id is: {workspace_id}.\nYour role is: {role}.\n"
        "Act strictly as this role. Be concise. Your replies are NOT auto-delivered to humans — "
        "you MUST call send_group_message / send_direct_message to send messages.\n"
    )


async def build_agent(agent_id: str, role: str, workspace_id: str, seed_history: list[dict],
                      ensure_runner, wake_agent) -> Any:
    if agent_id in _agents:
        return _agents[agent_id]
    saver = await get_saver()
    tools = make_tools(agent_id, workspace_id, ensure_runner, wake_agent)
    prompt = _extract_prompt(seed_history, agent_id, workspace_id, role)
    ag = create_react_agent(get_model(), tools, prompt=prompt, checkpointer=saver)
    _agents[agent_id] = ag
    return ag


# ───────────────────────── 执行一轮：astream_events → 事件 ─────────────────────────

async def stream_run(agent, agent_id: str, workspace_id: str, group_id: str, user_content: str) -> bool:
    """跑一轮 ReAct，把模型/工具事件映射成 agent.stream + ui.* 事件。返回 did_send。"""
    config = {"configurable": {"thread_id": agent_id},
              "recursion_limit": settings.max_tool_rounds * 3 + 10}
    inputs = {"messages": [{"role": "user", "content": user_content}]}
    round_n = 0
    did_send = False

    async for ev in agent.astream_events(inputs, config, version="v2"):
        kind = ev.get("event")
        data = ev.get("data", {})

        if kind == "on_chat_model_start":
            emit_ui(workspace_id, "ui.agent.llm.start",
                    {"agentId": agent_id, "groupId": group_id, "round": round_n})
        elif kind == "on_chat_model_stream":
            chunk = data.get("chunk")
            if chunk is not None:
                content = getattr(chunk, "content", None)
                if content:
                    emit_agent(agent_id, "agent.stream", {"kind": "content", "delta": content})
                rc = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content")
                if rc:
                    emit_agent(agent_id, "agent.stream", {"kind": "reasoning", "delta": rc})
        elif kind == "on_chat_model_end":
            emit_ui(workspace_id, "ui.agent.llm.done",
                    {"agentId": agent_id, "groupId": group_id, "round": round_n, "finishReason": "stop"})
            round_n += 1
        elif kind == "on_tool_start":
            name = ev.get("name", "")
            tid = ev.get("run_id", "")
            if name in SEND_TOOL_NAMES:
                did_send = True
            emit_ui(workspace_id, "ui.agent.tool_call.start",
                    {"agentId": agent_id, "groupId": group_id, "toolCallId": tid, "toolName": name})
        elif kind == "on_tool_end":
            name = ev.get("name", "")
            tid = ev.get("run_id", "")
            out = data.get("output")
            ok = True
            if isinstance(out, str):
                try:
                    p = json.loads(out)
                    if isinstance(p, dict) and "ok" in p:
                        ok = bool(p["ok"])
                except Exception:
                    pass
            emit_ui(workspace_id, "ui.agent.tool_call.done",
                    {"agentId": agent_id, "groupId": group_id, "toolCallId": tid, "toolName": name, "ok": ok})
            emit_agent(agent_id, "agent.stream",
                       {"kind": "tool_result", "delta": str(out), "tool_call_id": tid, "tool_call_name": name})

    emit_agent(agent_id, "agent.done", {"finishReason": "stop"})
    return did_send
