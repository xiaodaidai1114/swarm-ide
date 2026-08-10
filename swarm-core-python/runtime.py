"""运行时核心（等价 swarm-ide 的 backend/src/runtime/agent-runtime.ts）。

= 蜂群的「心脏」。两层：
  - AgentRunner：每个 Agent 一个「唤醒循环」(睡→被消息唤醒→处理未读→带工具跑 LLM→执行工具→再睡)。
                 这是 LangGraph 没有的「睡眠/唤醒」原语，必须自己实现。
  - AgentRuntime：runner 注册表；ensure_runner / wake_agent / wake_agents_for_group / interrupt_all / bootstrap。

LLM：直接用 openai SDK（OpenAI 兼容协议，DeepSeek/GLM/Claude-兼容网关都走这里），流式累加
     content / reasoning_content / tool_calls / usage（等价 GLMStreamAssembler）。

★ LangGraph 集成点（Phase 3）：把 call_llm_streaming + run_with_tools 的内层换成
   langgraph.prebuilt.create_react_agent，thread_id=agent_id，checkpoint-postgres 持久化历史，
   即可删掉 store 里的 llm_history 列。外层唤醒循环不变。
"""
from __future__ import annotations

import asyncio
import json
import shlex
from dataclasses import dataclass, field
from typing import Any

from openai import AsyncOpenAI

import store
from config import settings
from events import agent_bus, emit_agent, emit_ui

# ───────────────────────── LLM 客户端 ─────────────────────────

_llm: AsyncOpenAI | None = None


def get_llm() -> AsyncOpenAI:
    global _llm
    if _llm is None:
        _llm = AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
        )
    return _llm


@dataclass
class LLMResult:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{id,name,arguments}]
    finish_reason: str | None = None
    usage_total: int = 0


# ───────────────────────── 工具 schema（蜂群原语）─────────────────────────
# OpenAI function 格式；与 swarm-ide AGENT_TOOLS 对齐。Phase 3 可直接喂给 create_react_agent。
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "self", "description": "Return your own identity (agent_id, workspace_id, role).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "list_agents", "description": "List all agents in the workspace (ids + roles).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "create", "description": "Create a sub-agent with the given role for delegation. Returns {agentId, groupId}.",
        "parameters": {"type": "object", "properties": {
            "role": {"type": "string", "description": "e.g. coder/researcher/reviewer"},
            "guidance": {"type": "string", "description": "Extra system guidance to seed the new agent."}},
            "required": ["role"]}}},
    {"type": "function", "function": {
        "name": "send", "description": "Send a direct message to another agent_id. The P2P channel is created/reused automatically.",
        "parameters": {"type": "object", "properties": {
            "to": {"type": "string"}, "content": {"type": "string"}}, "required": ["to", "content"]}}},
    {"type": "function", "function": {
        "name": "send_direct_message", "description": "Send a direct message to another agent. Creates/reuses a P2P group; returns channel type.",
        "parameters": {"type": "object", "properties": {
            "toAgentId": {"type": "string"}, "content": {"type": "string"}, "contentType": {"type": "string"}},
            "required": ["toAgentId", "content"]}}},
    {"type": "function", "function": {
        "name": "send_group_message", "description": "Send a message to a group.",
        "parameters": {"type": "object", "properties": {
            "groupId": {"type": "string"}, "content": {"type": "string"}, "contentType": {"type": "string"}},
            "required": ["groupId", "content"]}}},
    {"type": "function", "function": {
        "name": "create_group", "description": "Create a group with the given member ids (>=2).",
        "parameters": {"type": "object", "properties": {
            "memberIds": {"type": "array", "items": {"type": "string"}}, "name": {"type": "string"}},
            "required": ["memberIds"]}}},
    {"type": "function", "function": {
        "name": "list_groups", "description": "List visible groups for this agent.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "list_group_members", "description": "List member ids for a group.",
        "parameters": {"type": "object", "properties": {"groupId": {"type": "string"}}, "required": ["groupId"]}}},
    {"type": "function", "function": {
        "name": "get_group_messages", "description": "Fetch full message history for a group.",
        "parameters": {"type": "object", "properties": {"groupId": {"type": "string"}}, "required": ["groupId"]}}},
    {"type": "function", "function": {
        "name": "bash", "description": "Run a shell command on the server. Returns stdout/stderr/exitCode.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}, "cwd": {"type": "string"},
            "timeoutMs": {"type": "number"}}, "required": ["command"]}}},
]

SEND_TOOL_NAMES = {"send", "send_direct_message", "send_group_message"}


@dataclass
class ToolCtx:
    agent_id: str
    workspace_id: str
    # 注入：建子 agent / 唤醒目标（避免循环依赖）
    ensure_runner: Any = None
    wake_agent: Any = None


# ───────────────────────── AgentRunner ─────────────────────────

class AgentRunner:
    def __init__(self, agent_id: str, ensure_runner, wake_agent):
        self.agent_id = agent_id
        self._ensure_runner = ensure_runner
        self._wake_agent = wake_agent
        self._wake = asyncio.Event()
        self._started = False
        self._running = False
        self._interrupt = False

    # —— 启动 / 唤醒 / 中断 ——
    def start(self):
        if self._started:
            return
        self._started = True
        asyncio.create_task(self._loop())

    def wakeup(self, reason="manual"):
        emit_agent(self.agent_id, "agent.wakeup", {"reason": reason})
        self._wake.set()

    def request_interrupt(self):
        self._interrupt = True
        self._wake.set()

    def _consume_interrupt(self) -> bool:
        if not self._interrupt:
            return False
        self._interrupt = False
        return True

    # —— 主循环 ——
    async def _loop(self):
        while True:
            await self._wake.wait()
            self._wake.clear()
            if self._running:
                continue
            self._running = True
            try:
                await self._process_until_idle()
            except Exception as e:
                emit_agent(self.agent_id, "agent.error", {"message": str(e)})
            finally:
                self._running = False

    async def _process_until_idle(self):
        role = await store.get_role(self.agent_id)
        if role in (None, "human"):
            return
        if self._consume_interrupt():
            return
        while True:
            if self._consume_interrupt():
                return
            batches = await store.list_unread_by_group(self.agent_id)
            if not batches:
                return
            emit_agent(self.agent_id, "agent.unread",
                       {"batches": [{"groupId": b["groupId"], "messageIds": [m["id"] for m in b["messages"]]}
                                    for b in batches]})
            for b in batches:
                if self._consume_interrupt():
                    return
                await self._process_group_unread(b["groupId"], b["messages"])
                if self._consume_interrupt():
                    return

    async def _process_group_unread(self, group_id: str, unread: list[dict]):
        workspace_id = await store.get_group_workspace_id(group_id)
        if settings.agent_backend == "langgraph":
            await self._process_langgraph(group_id, workspace_id, unread)
            return
        agent = await store.get_agent(self.agent_id)
        history: list[dict] = list(agent["llmHistory"])

        if not history:
            history.append({"role": "system", "content": _initial_system(self.agent_id, workspace_id, agent["role"])})

        user_content = "\n".join(f"[group:{group_id}] {m['senderId']}: {m['content']}" for m in unread)
        history.append({"role": "user", "content": user_content})

        last_id = unread[-1]["id"] if unread else None
        if last_id:
            await store.mark_read_to(group_id, self.agent_id, last_id)

        text, thinking, did_send = await self._run_with_tools(group_id, workspace_id, history)
        history.append({"role": "assistant", "content": text, "reasoning_content": thinking or None})

        # 本轮没对外发消息 → 追加提醒再跑一轮（与原项目一致）
        if not did_send and not self._interrupt:
            history.append({"role": "user", "content":
                "Reminder: 本轮未调用 send_*。需要对外可见时用 send_group_message 或 send_direct_message，无需可不发。"})
            text2, thinking2, _ = await self._run_with_tools(group_id, workspace_id, history)
            history.append({"role": "assistant", "content": text2, "reasoning_content": thinking2 or None})

        await store.set_history(self.agent_id, history, workspace_id)
        emit_ui(workspace_id, "ui.agent.history.persisted",
                {"agentId": self.agent_id, "groupId": group_id, "historyLength": len(history)})

    async def _process_langgraph(self, group_id: str, workspace_id: str, unread: list[dict]):
        """LangGraph 后端路径：历史由 checkpoint 持久化（thread_id=agent_id），不读写 llm_history 列。"""
        import langgraph_brain as _lg
        agent = await store.get_agent(self.agent_id)
        ag = await _lg.build_agent(self.agent_id, agent["role"], workspace_id, agent["llmHistory"],
                                   self._ensure_runner, self._wake_agent)
        user_content = "\n".join(f"[group:{group_id}] {m['senderId']}: {m['content']}" for m in unread)
        last_id = unread[-1]["id"] if unread else None
        if last_id:
            await store.mark_read_to(group_id, self.agent_id, last_id)
        did_send = await _lg.stream_run(ag, self.agent_id, workspace_id, group_id, user_content)
        if not did_send and not self._interrupt:
            await _lg.stream_run(ag, self.agent_id, workspace_id, group_id,
                                 "Reminder: 本轮未调用 send_*。需要对外可见时用 send_group_message 或 send_direct_message，无需可不发。")
        emit_ui(workspace_id, "ui.agent.history.persisted",
                {"agentId": self.agent_id, "groupId": group_id, "historyLength": 0})

    async def _run_with_tools(self, group_id: str, workspace_id: str, history: list[dict]):
        did_send = False
        text, thinking = "", ""
        for _round in range(settings.max_tool_rounds):
            res = await self._call_llm(history, group_id, workspace_id, _round)
            text, thinking = res.content, res.reasoning
            if not res.tool_calls:
                break

            history.append({
                "role": "assistant", "content": res.content,
                "reasoning_content": res.reasoning or None,
                "tool_calls": [{"id": c["id"], "type": "function",
                                "function": {"name": c["name"], "arguments": c["arguments"]}} for c in res.tool_calls],
            })
            for call in res.tool_calls:
                if call["name"] in SEND_TOOL_NAMES:
                    did_send = True
                emit_ui(workspace_id, "ui.agent.tool_call.start",
                        {"agentId": self.agent_id, "groupId": group_id,
                         "toolCallId": call["id"], "toolName": call["name"]})
                result = await self._execute_tool(group_id, workspace_id, call)
                ok = bool(isinstance(result, dict) and result.get("ok", True))
                emit_ui(workspace_id, "ui.agent.tool_call.done",
                        {"agentId": self.agent_id, "groupId": group_id,
                         "toolCallId": call["id"], "toolName": call["name"], "ok": ok})
                emit_agent(self.agent_id, "agent.stream",
                           {"kind": "tool_result", "delta": json.dumps(result),
                            "tool_call_id": call["id"], "tool_call_name": call["name"]})
                history.append({"role": "tool", "content": json.dumps(result),
                                "tool_call_id": call["id"], "name": call["name"]})
        return text, thinking, did_send

    async def _call_llm(self, history, group_id, workspace_id, _round):
        emit_ui(workspace_id, "ui.agent.llm.start",
                {"agentId": self.agent_id, "groupId": group_id, "round": _round})
        emit_agent(self.agent_id, "agent.stream", {"kind": "start"})

        client = get_llm()
        acc = {"content": "", "reasoning": "", "tools": {}}
        result = LLMResult()

        try:
            stream = await client.chat.completions.create(
                model=settings.openai_model,
                messages=history,
                tools=TOOL_SCHEMAS,
                tool_choice="auto",
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                if not chunk.choices:
                    if getattr(chunk, "usage", None):
                        result.usage_total = getattr(chunk.usage, "total_tokens", 0) or 0
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    result.content += delta.content
                    emit_agent(self.agent_id, "agent.stream", {"kind": "content", "delta": delta.content})
                rc = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                if rc:
                    result.reasoning += rc
                    emit_agent(self.agent_id, "agent.stream", {"kind": "reasoning", "delta": rc})
                for tc in (delta.tool_calls or []):
                    idx = tc.index if tc.index is not None else 0
                    cur = acc["tools"].setdefault(idx, {"id": None, "name": None, "arguments": ""})
                    if tc.id:
                        cur["id"] = tc.id
                    fn = getattr(tc, "function", None)
                    if fn and fn.name:
                        cur["name"] = fn.name
                    if fn and fn.arguments:
                        cur["arguments"] += fn.arguments
                        emit_agent(self.agent_id, "agent.stream",
                                   {"kind": "tool_calls", "delta": fn.arguments,
                                    "tool_call_id": cur["id"], "tool_call_name": cur["name"]})
                if chunk.choices[0].finish_reason:
                    result.finish_reason = chunk.choices[0].finish_reason
                if getattr(chunk, "usage", None):
                    result.usage_total = getattr(chunk.usage, "total_tokens", 0) or 0
        except Exception as e:
            emit_agent(self.agent_id, "agent.error", {"message": f"LLM error: {e}"})
            raise

        result.tool_calls = list(acc["tools"].values())

        if result.usage_total and group_id:
            try:
                await store.set_group_context_tokens(group_id, result.usage_total)
            except Exception:
                pass

        emit_ui(workspace_id, "ui.agent.llm.done",
                {"agentId": self.agent_id, "groupId": group_id, "round": _round,
                 "finishReason": result.finish_reason})
        emit_agent(self.agent_id, "agent.done", {"finishReason": result.finish_reason})
        return result

    async def _execute_tool(self, group_id: str, workspace_id: str, call: dict) -> dict:
        name = call.get("name") or ""
        try:
            args = json.loads(call.get("arguments") or "{}")
        except Exception:
            args = {}
        ctx = ToolCtx(self.agent_id, workspace_id, self._ensure_runner, self._wake_agent)
        return await dispatch_tool(name, args, ctx)


# ───────────────────────── 工具实现 ─────────────────────────

async def dispatch_tool(name: str, args: dict, ctx: ToolCtx) -> dict:
    fn = _TOOLS.get(name)
    if not fn:
        return {"ok": False, "error": f"Unknown tool: {name}"}
    try:
        return await fn(args, ctx)
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def _t_self(_a, ctx):
    role = await store.get_role(ctx.agent_id)
    return {"ok": True, "agentId": ctx.agent_id, "workspaceId": ctx.workspace_id, "role": role}


async def _t_list_agents(_a, ctx):
    return {"ok": True, "agents": await store.list_agents_meta(ctx.workspace_id)}


async def _t_create(a, ctx):
    role = (a.get("role") or "").strip()
    if not role:
        return {"ok": False, "error": "Missing role"}
    res = await store.create_sub_agent_with_p2p(ctx.workspace_id, ctx.agent_id, role, a.get("guidance"))
    ctx.ensure_runner(res["agentId"])  # 启动子 runner（不自动唤醒；收到消息才醒）
    return {"ok": True, **res}


async def _t_send(a, ctx):
    to, content = (a.get("to") or "").strip(), (a.get("content") or "").strip()
    if not to or not content:
        return {"ok": False, "error": "Missing to/content"}
    delivered = await store.send_direct_message(ctx.workspace_id, ctx.agent_id, to, content)
    await _notify_message(ctx.workspace_id, delivered["groupId"], ctx.agent_id, delivered["messageId"],
                          delivered["sendTime"], ctx)
    return {"ok": True, **delivered}


async def _t_send_direct_message(a, ctx):
    to, content = (a.get("toAgentId") or "").strip(), (a.get("content") or "").strip()
    if not to or not content:
        return {"ok": False, "error": "Missing toAgentId/content"}
    delivered = await store.send_direct_message(ctx.workspace_id, ctx.agent_id, to, content, a.get("contentType", "text"))
    await _notify_message(ctx.workspace_id, delivered["groupId"], ctx.agent_id, delivered["messageId"],
                          delivered["sendTime"], ctx)
    return {"ok": True, **delivered}


async def _t_send_group_message(a, ctx):
    gid, content = (a.get("groupId") or "").strip(), (a.get("content") or "").strip()
    if not gid or not content:
        return {"ok": False, "error": "Missing groupId/content"}
    members = await store.list_group_member_ids(gid)
    if ctx.agent_id not in members:
        return {"ok": False, "error": "Access denied"}
    sent = await store.send_message(gid, ctx.agent_id, content, a.get("contentType", "text"))
    await _notify_message(ctx.workspace_id, gid, ctx.agent_id, sent["id"], sent["sendTime"], ctx)
    return {"ok": True, **sent}


async def _t_create_group(a, ctx):
    members = [m.strip() for m in (a.get("memberIds") or []) if m and m.strip()]
    if len(members) < 2:
        return {"ok": False, "error": "memberIds must have >= 2 members"}
    if ctx.agent_id not in members:
        members.append(ctx.agent_id)
    # 2 人走 P2P 去重；多人精确集合去重
    if len(members) == 2:
        gid = await store.merge_duplicate_exact_p2p_groups(ctx.workspace_id, members[0], members[1], a.get("name"))
    else:
        existing = await store.find_latest_exact_group_id(ctx.workspace_id, members)
        if existing:
            gid = existing
        else:
            gid = (await store.create_group(ctx.workspace_id, members, a.get("name")))["id"]
    emit_ui(ctx.workspace_id, "ui.group.created",
            {"group": {"id": gid, "name": a.get("name"), "memberIds": members}})
    return {"ok": True, "groupId": gid, "name": a.get("name")}


async def _t_list_groups(_a, ctx):
    return {"ok": True, "groups": await store.list_groups(ctx.workspace_id, ctx.agent_id)}


async def _t_list_group_members(a, ctx):
    gid = (a.get("groupId") or "").strip()
    if not gid:
        return {"ok": False, "error": "Missing groupId"}
    members = await store.list_group_member_ids(gid)
    if ctx.agent_id not in members:
        return {"ok": False, "error": "Access denied"}
    return {"ok": True, "members": members}


async def _t_get_group_messages(a, ctx):
    gid = (a.get("groupId") or "").strip()
    if not gid:
        return {"ok": False, "error": "Missing groupId"}
    members = await store.list_group_member_ids(gid)
    if ctx.agent_id not in members:
        return {"ok": False, "error": "Access denied"}
    return {"ok": True, "messages": await store.list_messages(gid)}


async def _t_bash(a, ctx):
    command = (a.get("command") or "").strip()
    if not command:
        return {"ok": False, "error": "Missing command"}
    timeout = a.get("timeoutMs") or 120000
    proc = await asyncio.create_subprocess_shell(
        command, cwd=settings.agent_workdir,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout / 1000)
        return {"ok": proc.returncode == 0, "stdout": out.decode(errors="replace"),
                "stderr": err.decode(errors="replace"), "exitCode": proc.returncode}
    except asyncio.TimeoutError:
        proc.kill()
        return {"ok": False, "error": "timeout", "exitCode": None}


async def _notify_message(workspace_id, group_id, sender_id, message_id, send_time, ctx: ToolCtx):
    """发 ui.message.created + 唤醒群内非人类成员（除发送者）。"""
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
        ctx.ensure_runner(m)
        ctx.wake_agent(m, "direct_message")


_TOOLS = {
    "self": _t_self, "list_agents": _t_list_agents, "create": _t_create,
    "send": _t_send, "send_direct_message": _t_send_direct_message,
    "send_group_message": _t_send_group_message, "create_group": _t_create_group,
    "list_groups": _t_list_groups, "list_group_members": _t_list_group_members,
    "get_group_messages": _t_get_group_messages, "bash": _t_bash,
}


def _initial_system(agent_id: str, workspace_id: str, role: str) -> str:
    return (
        "You are an agent in an IM system.\n"
        f"Your agent_id is: {agent_id}.\n"
        f"Your workspace_id is: {workspace_id}.\n"
        f"Your role is: {role}.\n"
        "Act strictly as this role when replying. Be concise and helpful.\n"
        "Your replies are NOT automatically delivered to humans.\n"
        "To send messages, you MUST call tools like send_group_message or send_direct_message.\n"
        "You may use: self, list_agents, create, send, send_direct_message, send_group_message, "
        "create_group, list_groups, list_group_members, get_group_messages, bash.\n"
    )


# ───────────────────────── AgentRuntime（runner 注册表）─────────────────────────

class AgentRuntime:
    def __init__(self):
        self.runners: dict[str, AgentRunner] = {}
        self._bootstrapped = False

    def ensure_runner(self, agent_id: str) -> AgentRunner:
        ex = self.runners.get(agent_id)
        if ex:
            return ex
        runner = AgentRunner(agent_id, self.ensure_runner, self.wake_agent)
        self.runners[agent_id] = runner
        runner.start()
        return runner

    def wake_agent(self, agent_id: str, reason="direct_message"):
        self.ensure_runner(agent_id).wakeup(reason)

    async def wake_agents_for_group(self, group_id: str, sender_id: str):
        await self.bootstrap()
        for m in await store.list_group_member_ids(group_id):
            if m == sender_id:
                continue
            role = await store.get_role(m)
            if role in (None, "human"):
                continue
            self.ensure_runner(m).wakeup("group_message")

    async def interrupt_all(self, workspace_id: str | None = None) -> dict:
        await self.bootstrap()
        agents = await store.list_agents(workspace_id)
        ids = [a["id"] for a in agents if a["role"] != "human"]
        for aid in ids:
            self.ensure_runner(aid).request_interrupt()
        emit_ui(workspace_id or "", "ui.agent.interrupt_all", {"interrupted": len(ids), "agentIds": ids})
        return {"interrupted": len(ids), "agentIds": ids}

    async def bootstrap(self):
        if self._bootstrapped:
            return
        self._bootstrapped = True
        for a in await store.list_agents():
            if a["role"] == "human":
                continue
            self.ensure_runner(a["id"])


_runtime: AgentRuntime | None = None


def get_runtime() -> AgentRuntime:
    global _runtime
    if _runtime is None:
        _runtime = AgentRuntime()
    return _runtime
