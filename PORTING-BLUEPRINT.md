# Swarm-IDE 核心复刻蓝图（→ Python / FastAPI / LangGraph / Vue3）

> 本文档从 swarm-ide（Next.js + Bun）中提取了**可复刻的核心**，并逐层映射到你的技术栈：
> 后端 Python（FastAPI + LangGraph + langchain-openai + PostgreSQL + Redis），前端 Vue3 + Naive UI。
> 目标：把「自组织液态蜂群」能力移植进 agentclaw-ai。

---

## 0. 一句话核心

> **swarm-ide 没有用任何 DAG/工作流抽象做多 Agent 编排。它把整个蜂群建模成一个即时通讯系统（IM）：Agent = 聊天参与者，「群」= 通信频道，所有协作由两个原语 `create`（生孩子）+ `send`（说话）组合而来，拓扑在运行时自演化。**

这与你现有的 LangGraph（静态图）思路**根本不同**——这是本文档最重要的认知，见 **第 6 节**。

---

## 1. 三大设计支柱 + 两个原语

### 支柱
1. **极简原语**：系统只依赖少量通信原语。核心是 `create` + `send`，复杂协作由此组合。
2. **液态拓扑**：拓扑不预设、在运行中自演化；遇到复杂任务时由 Agent 主动「雇佣」下属。
3. **扁平协作**：人类像聊天一样介入任意层级，使复杂拓扑可观察、可调试、可介入。

### 两个原语（蜂群的全部复杂行为由此组合）
| 原语 | 语义 | 副作用 |
|---|---|---|
| `create(role, guidance?)` | 生一个子 Agent | 插入 `agents` 行（`parent_id = 调用者`）；**自动建一个「人↔子Agent」的 P2P 频道**（群名 = role）；启动该 Agent 的运行器 |
| `send` / `send_group_message` / `send_direct_message` | 向任意 Agent/群发消息 | 写 `messages` 行；**唤醒**目标 Agent 的运行循环；扇出实时事件 |

> 关键纠正（与 README 的口语化描述略有出入）：`create` 自动建的是 **人↔新子Agent** 的频道（让人能在侧边栏直接跟子 Agent 对话），而**父子关系**记录在 `agents.parent_id` 上。Agent 之间的任意私聊则由 `send_direct_message` 按需创建（带 P2P 去重）。

---

## 2. 数据模型（5 张表 → SQLAlchemy）

### 2.1 原 schema（精确）

| 表 | 列（DB 名） | 类型 / 约束 |
|---|---|---|
| **workspaces** | `id` | uuid PK |
| | `name` | text NOT NULL |
| | `created_at` | timestamptz NOT NULL |
| **agents** | `id` | uuid PK |
| | `workspace_id` | uuid NOT NULL → workspaces |
| | `role` | text NOT NULL（`"human"` 为特殊值；其余为 assistant/自定义角色） |
| | `parent_id` | uuid **可空**（自引用，**无 DB 外键**，应用层维护 → 可重定向） |
| | `llm_history` | text NOT NULL（JSON 字符串；**移植时改 JSONB**） |
| | `created_at` | timestamptz NOT NULL |
| **groups**（一个群=一个聊天频道，1:1 和多人共用此表） | `id` | uuid PK |
| | `workspace_id` | uuid NOT NULL → workspaces |
| | `name` | text **可空**（默认频道/未命名=NULL；P2P 建子Agent 时=role） |
| | `context_tokens` | int 可空 DEFAULT 0（运行时更新的上下文用量） |
| | `created_at` | timestamptz NOT NULL |
| **group_members**（成员 + 每人已读游标） | `group_id` | uuid NOT NULL → groups |
| | `user_id` | uuid NOT NULL（agent id，含 human） |
| | `last_read_message_id` | uuid 可空（**已读游标**，指向 messages.id） |
| | `joined_at` | timestamptz NOT NULL |
| | PK | **(group_id, user_id)** 复合主键 |
| **messages** | `id` | uuid PK |
| | `workspace_id` | uuid NOT NULL（反范式，便于工作区级查询） |
| | `group_id` | uuid NOT NULL → groups |
| | `sender_id` | uuid NOT NULL（agent id） |
| | `content_type` | text NOT NULL（通常 `"text"`） |
| | `content` | text NOT NULL |
| | `send_time` | timestamptz NOT NULL（**全局排序键**，所有查询按它排） |

**核心规则**
- **P2P 判定**：`group_members` 里恰好 2 个成员且正好是 {A,B}。检测 SQL 片段：
  `having count(*) = 2 and sum(case when user_id in (A,B) then 1 else 0 end) = 2`
- **未读**：`messages.send_time > cutoff(last_read_message_id) AND sender_id <> reader`；`last_read_message_id` 为空时 `cutoff = epoch`（全部未读）。自己的消息永远不算自己的未读。
- **P2P 去重事务** `mergeDuplicateExactP2PGroups`：找到 {A,B} 的所有 2 人群，挑一个「最佳」（名字匹配 > 非空名 > 最新消息 > 最新创建），把其余的消息 `group_id` 重指向幸存者 → 删其成员 → 删其群行。返回唯一规范群 id。
- 建议索引：`(group_id, send_time)`、`(workspace_id, send_time)`、`group_members(group_id, user_id)`。

### 2.2 SQLAlchemy 模型（建议）

```python
# models.py —— 用 JSONB 存 llm_history
from datetime import datetime
from sqlalchemy import Column, String, Text, Integer, DateTime, ForeignKey, PrimaryKeyConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid

class Workspace(Base):
    __tablename__ = "workspaces"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)

class Agent(Base):
    __tablename__ = "agents"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=False, index=True)
    role = Column(Text, nullable=False)              # "human" 或自定义
    parent_id = Column(UUID(as_uuid=True), nullable=True, index=True)  # 无 FK，应用层维护
    llm_history = Column(JSONB, nullable=False, default=list)          # ← 改 JSONB
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)

class Group(Base):
    __tablename__ = "groups"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=False, index=True)
    name = Column(Text, nullable=True)
    context_tokens = Column(Integer, nullable=True, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)

class GroupMember(Base):
    __tablename__ = "group_members"
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    last_read_message_id = Column(UUID(as_uuid=True), nullable=True)   # 已读游标
    joined_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    __table_args__ = (PrimaryKeyConstraint("group_id", "user_id"),)

class Message(Base):
    __tablename__ = "messages"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    group_id = Column(UUID(as_uuid=True), ForeignKey("groups.id"), nullable=False, index=True)
    sender_id = Column(UUID(as_uuid=True), nullable=False)
    content_type = Column(Text, nullable=False, default="text")
    content = Column(Text, nullable=False)
    send_time = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow, index=True)
```

---

## 3. 运行时：消息驱动的「唤醒循环」（AgentRunner）

每个 Agent 是一个**异步循环**：睡觉 → 被消息唤醒 → 处理未读 → 调 LLM（带工具）→ 执行工具 → 处理完再睡。**这是 LangGraph 没有的「睡眠/唤醒」原语**，需要自己实现。

### 3.1 循环骨架（asyncio 版）

```python
# runtime/agent_runner.py
class AgentRunner:
    def __init__(self, agent_id, bus, ensure_runner, wake_agent):
        self.agent_id = agent_id
        self.bus = bus                       # AgentEventBus（per-agent）
        self.wake_event = asyncio.Event()
        self.running = False
        self.interrupt = False

    def wakeup(self, reason="manual"):
        self.bus.emit(self.agent_id, {"event": "agent.wakeup", "data": {"agentId": self.agent_id, "reason": reason}})
        self.wake_event.set()

    async def loop(self):
        while True:
            await self.wake_event.wait()
            self.wake_event.clear()
            if self.running:
                continue
            self.running = True
            try:
                await self.process_until_idle()
            except Exception as e:
                self.bus.emit(self.agent_id, {"event": "agent.error", "data": {"message": str(e)}})
            finally:
                self.running = False

    async def process_until_idle(self):
        if (await store.get_role(self.agent_id)) in (None, "human"):
            return
        while True:
            batches = await store.list_unread_by_group(self.agent_id)   # 未读批次
            if not batches:
                return
            self.bus.emit(self.agent_id, {"event": "agent.unread", "data": {...}})
            for batch in batches:
                await self.process_group_unread(batch.group_id, batch.messages)

    async def process_group_unread(self, group_id, unread):
        # 1. 取历史 llm_history（首条塞 system prompt：你的 id/workspace/role/可用工具）
        # 2. 把未读拼成 user 消息追加进历史
        # 3. 标记已读到最后一条
        history = await store.get_history(self.agent_id)
        history.append({"role": "user", "content": format_unread(group_id, unread)})
        await store.mark_read_to(group_id, self.agent_id, unread[-1].id)
        # 4. 带工具跑（见 3.3 / 第 6 节 LangGraph 映射）
        result = await self.run_with_tools(group_id, history)
        history.append({"role": "assistant", "content": result.text})
        # 5. 持久化
        await store.set_history(self.agent_id, history)
```

### 3.2 蜂群原语 = LLM 工具（移植时原样保留语义）

这些就是「蜂群能力」。在 LangGraph 里把它们注册为 `create_react_agent` 的工具即可：

| 工具 | 作用 | 数据库副作用 + 事件 |
|---|---|---|
| `create(role, guidance?)` | 生子 Agent | 插 agents(parent_id=调用者) + 群[human,child](name=role)；启动子 runner；发 `ui.agent.created` |
| `list_agents` | 列工作区所有 agent | 读 |
| `self` | 返回自身 id/role/workspace | 读 |
| `send(to, content)` / `send_direct_message(toAgentId, content)` | 点对点私聊（自动建/复用 P2P 频道） | 写 message；唤醒 to；发 `ui.message.created` |
| `send_group_message(groupId, content)` | 群聊 | 写 message；唤醒所有非人类成员；发 `ui.message.created` |
| `create_group(memberIds, name?)` | 建群（≥2 人；2 人走 P2P 去重） | 写 group+members；发 `ui.group.created` |
| `list_groups` / `list_group_members` / `get_group_messages` | 查询 | 读 |
| `bash(command, cwd?, timeoutMs?)` | 执行 shell（沙盒） | exec |
| `get_skill(skill_name)` | 加载技能全文 | 读 |

> 关键：`send_*` 唤醒目标 = `ensure_runner(target_id).wakeup("direct_message")`。这就是「液态拓扑」的引擎——任何 Agent 都能随时叫醒任何 Agent。

### 3.3 LLM 调用（OpenAI 兼容，流式）

swarm-ide 直接用 OpenAI Chat Completions 协议（`messages`/`tools`/`tool_choice`/`stream`），解析 `choices[0].delta`。你的 `langchain-openai` 天然兼容，无需自己写 SSE 解析器。把 token/工具调用增量通过 `AgentEventBus` 发 `agent.stream`（kind=content/reasoning/tool_calls/tool_result）给前端即可。

---

## 4. API + 实时事件契约（→ FastAPI）

### 4.1 REST（FastAPI 路由）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/api/workspaces` | POST 原子创建：workspace + human Agent + assistant Agent + 默认群 |
| GET | `/api/workspaces/{id}/defaults` | 幂等确保上述默认集 |
| GET/POST | `/api/groups` | 列群（query: workspaceId, agentId）；POST 建群（2 人走去重） |
| GET/POST | `/api/groups/{groupId}/messages` | 列消息（query: markRead, readerId）；POST 发消息→唤醒群内 Agent |
| GET/POST | `/api/agents` | GET 列 agent（query: workspaceId, meta）；POST 建子 Agent |
| GET | `/api/agents/{agentId}` | 返回 `{agent, llmHistory}` |
| POST | `/api/agents/interrupt-all` | 中断工作区所有 Agent 循环 |
| POST | `/api/glm/stream` | LLM 代理流（SSE，聚合 OpenAI 响应） |
| GET | `/api/agent-graph?workspaceId=` | `{nodes:[{id,role,parentId}], edges:[{from,to,count,lastSendTime}]}`（图可视化数据源） |
| POST | `/api/admin/init-db` / `reset` / `clear-db` | 建表/重置 |

### 4.2 两条 SSE 流（FastAPI 用 `sse-starlette` 或 `StreamingResponse`）

**线格式**（两条流相同）：
```
id: <自增或redisEntryId>\n
data: {"event":"<名称>","data":{...payload...}}\n\n
: ping\n\n          ← 每 15s 心跳
```

#### A. `/api/ui-stream?workspaceId=` —— 工作区级 UI 扇出（WorkspaceUIBus）
订阅 `ui:<workspaceId>`。事件（前端依赖，名称必须一致）：

| event | data |
|---|---|
| `ui.agent.created` | `{workspaceId, agent:{id, role, parentId}}` |
| `ui.group.created` | `{workspaceId, group:{id, name, memberIds}}` |
| `ui.message.created` | `{workspaceId, groupId, memberIds?, message:{id, senderId, sendTime}}` |
| `ui.agent.llm.start` | `{workspaceId, agentId, groupId, round}` |
| `ui.agent.llm.done` | `{workspaceId, agentId, groupId, round, finishReason?}` |
| `ui.agent.history.persisted` | `{workspaceId, agentId, groupId, historyLength}` |
| `ui.agent.tool_call.start` | `{workspaceId, agentId, groupId, toolCallId?, toolName?}` |
| `ui.agent.tool_call.done` | `{workspaceId, agentId, groupId, toolCallId?, toolName?, ok}` |
| `ui.db.write` | `{workspaceId, table, action, recordId?}` |
| `ui.agent.interrupt_all` | `{workspaceId, interrupted, agentIds}`（仅进程内） |

#### B. `/api/agents/{agentId}/context-stream?groupId=` —— 单 Agent 实时（AgentEventBus）
**连接即唤醒**该 Agent（`wake_agent(agentId, "context_stream")`）。订阅 `agent:<agentId>`。事件：

| event | data |
|---|---|
| `agent.wakeup` | `{agentId, reason}`（manual/group_message/direct_message/context_stream） |
| `agent.unread` | `{agentId, batches:[{groupId, messageIds}]}` |
| `agent.stream` | `{kind:"content"\|"reasoning"\|"tool_calls"\|"tool_result", delta, tool_call_id?, tool_call_name?}` |
| `agent.done` | `{finishReason?}` |
| `agent.error` | `{message}` |

### 4.3 事件总线机制（移植要点）

- **两个单例总线**：`WorkspaceUIBus`（按 workspaceId）、`AgentEventBus`（按 agentId）。每个频道：`{nextId, buffer[2000], listeners:Set}`。
- `emit(id, evt)`：打单调 id + 时间戳 → 入环形缓冲 → 持久化 Redis Stream（跨进程）→ 同步扇出本地 listeners。
- **跨进程**：用 Redis Stream（`XADD streamKey * event <name> data <json>` + `PUBLISH`），每个 SSE 连接建独立 consumer group（`XREADGROUP`），故多订阅者各自收全量 + 历史回放。
- **FastAPI 移植**：进程内用 `asyncio.Queue` per 订阅者即可；多 worker/多进程才需 Redis Stream。SSE 路由订阅总线，断开时清理。

---

## 5. 前端架构（→ Vue3 + Naive UI + Vue Flow）

### 5.1 布局：固定三栏（无库，grid）
- `.app { display:grid; grid-template-columns:320px 1fr 420px; height:100vh }`
- 左：工作区头 + **会话树**；中：聊天 + **垂直可拖拽分隔**（上聊天/下拓扑图 + 事件流）+ 输入框；右：Agent 详情（4 个可折叠/可调子面板）。
- **拖拽分隔**：原项目手写 grid 行高 + pointer 拖拽 → Vue 用 **`n-split`**（Naive UI）。

### 5.2 会话树（微信式多级，纯 CSS+DOM，可直接 1:1 移植）
- **建树算法** `agentTreeRows`：从 `agents.parentId` 建 parent→children，跳过 human；递归 `walk(agent, depth, guides, isLast)`：
  - `guides: boolean[]`（每层一个；true=该祖先非末子→画竖线，false=空白）
  - 叶子直接放；分支居中于子节点；`collapsed` 时停止下钻
- **行渲染**：`guides.map → tree-line/tree-blank` + `tree-elbow(.last)` + `tree-caret`（有子=展开按钮，无子=占位）+ 群名 + 未读 badge + 上下文 token 进度条。
- 折叠状态：`collapsedAgents: Ref<Record<string,boolean>>`（纯前端，不持久化）。
- CSS（`.tree-line/.tree-blank/.tree-elbow`）框架无关，直接搬。**别用 `n-tree`**，拿不到引导线效果。

### 5.3 拓扑图（**原项目手写 SVG，无图库**）→ **强烈建议换 Vue Flow**
- 原实现：Buchheim 风格树布局（叶子递增索引、父节点居中于子），**边 = parent→child 关系**（不是群成员），top-down。节点是绝对定位 HTML，叠加 SVG 边。事件发生时画「光束」（消息沿边飞行的动画圆点 + 标签），2400ms 后移除。手写 pan/zoom。
- **移植建议**：用 **`@vue-flow/core`**（自带可拖拽节点/pan-zoom/边），`nodes`/`edges` 由 `agents.parentId` 派生（`computed`）。光束动画用 CSS `stroke-dashoffset` keyframe + `<Transition>`。这能砍掉原项目 ~700 行手写布局/拖拽/缩放代码。

### 5.4 SSE 消费（两条 `EventSource`，API 与浏览器一致）
- 都只发 `data:` 行 → `es.onmessage` + `JSON.parse`。
- **ui-stream**：每个事件 → 追加事件日志 + 可能画光束 + 更新 agent 状态 + **200ms 防抖全量刷新**（groups/agents/messages/history）——这个防抖合并是关键，防止 SSE 风暴打爆 REST。
- **context-stream**：`agent.stream` 增量拼到 content/reasoning/tools 面板；`wakeup`/`unread` 重置流；`done` 触发刷新。
- **陷阱**：React 用了 state 的 ref 镜像防止 SSE 闭包捕获旧值；Vue 里直接读 `ref.value` 基本可免，但仍需注意。

### 5.5 React → Vue 映射速查
| React | Vue3 / Naive UI |
|---|---|
| useState/useRef/useMemo/useCallback/useEffect | ref / shallowRef / computed /（无需）/ watch·watchEffect·onMounted |
| EventSource | 同 API |
| framer-motion | CSS keyframes / `<Transition>` / Vue Flow |
| lucide-react | lucide-vue-next |
| streamdown（markdown） | markdown-it + highlight.js + mermaid（`v-html` 需 DOMPurify） |
| 自定义垂直分隔 | `n-split` |
| clsx | clsx 可直接用 |

---

## 6. ★ 如何融入你的 LangGraph（最关键的架构决策）

### 冲突
LangGraph = **静态**图（编译期定死节点/边/checkpoint）；swarm-ide = **动态**拓扑（运行时任意生子、任意通信）。**不要试图用 LangGraph 的 graph/Swarm/Supervisor 模式描述蜂群拓扑**——那会假设 agent 集合/交接边已知，与「运行时任意深度生成」冲突。

### 推荐架构：双层互补
```
┌─────────────────────────────────────────────────────────┐
│ 外层：swarm-ide 的 IM 编排层（你自己写，asyncio）        │
│  - agents/groups/messages 数据模型                       │
│  - 每个 Agent 一个「唤醒循环」AgentRunner（睡→醒→跑）    │
│  - create/send 等工具 = 动态拓扑引擎                     │
│  - AgentEventBus / WorkspaceUIBus 实时                   │
└───────────────────────┬─────────────────────────────────┘
                        │ 每个 Agent「思考一轮」时调用
┌───────────────────────▼─────────────────────────────────┐
│ 内层：LangGraph（你已有）= 「单个 Agent 如何思考」        │
│  - create_react_agent(llm, tools=蜂群工具)               │
│  - thread_id = agent_id，checkpoint-postgres 持久化对话  │
│    （→ 直接替代 agents.llm_history 那一列）              │
│  - 一轮 = 处理未读 → ReAct 工具循环 → 返回               │
└─────────────────────────────────────────────────────────┘
```

### 精确映射
| swarm-ide 概念 | 你的栈对应物 |
|---|---|
| `callLlmStreaming` + `runWithTools`（带工具的 ReAct 循环） | **LangGraph `create_react_agent`**（或自定义 tool-calling subgraph） |
| `agents.llm_history`（JSON 历史列） | **LangGraph checkpoint**（`thread_id=agent_id`，langgraph-checkpoint-postgres 持久化）→ 可删除该列 |
| 蜂群工具 `create/send/...` | 注册为 ReAct agent 的 `tools`（见 3.2） |
| `AgentRunner` 唤醒循环（睡/醒/处理未读） | **自己写的 asyncio supervisor**（LangGraph 无此原语） |
| SSE 流式 token | `astream_events` / `astream` 回调 → 转 `agent.stream` 事件 |
| 多 Agent 通信 | swarm 的 groups/messages（**不用** LangGraph 的 handoff/multi-agent） |

> 一句话：**LangGraph 解决「一个 Agent 怎么想」，swarm-ide 解决「一群 Agent 怎么组织」。两者互补，不是替代。** 把 LangGraph 嵌进每个 Agent 的「思考」里，外面套 swarm 的 IM 层。

### MCP / 技能（你已有，直接复用）
swarm-ide 自动扫描技能目录注入新 Agent system prompt（`auto-load: true`），并支持 MCP 工具合并进 ReAct 工具集。你已有官方 `mcp` 库，直接把 MCP 工具与蜂群工具一起喂给 `create_react_agent`。

---

## 7. 分阶段落地路线图

**阶段 0 · 数据层**（~1 天）
- 建 5 张表（JSONB 化 llm_history）；实现 storage 仓库（create_sub_agent_with_p2p、send_direct_message、list_unread_by_group、mark_read_to、merge_duplicate_p2p、list_groups）。

**阶段 1 · 运行时内核**（~2-3 天）
- `AgentRunner` 唤醒循环；蜂群工具（先实现 `create` + `send_direct_message` + `send_group_message`，最小可用）。
- 内层先用 `langchain_openai` 的工具循环（暂不接 LangGraph checkpoint），跑通「人生子→子收消息→子回复」闭环。

**阶段 2 · 实时**（~1-2 天）
- 双事件总线（先 asyncio.Queue 进程内）；两条 SSE 流；线格式与事件名严格对齐第 4 节。

**阶段 3 · 接 LangGraph**（~1 天）
- 把内层换成 `create_react_agent`，`thread_id=agent_id`，checkpoint-postgres 持久化，删 llm_history 列。`astream_events` 接 SSE。

**阶段 4 · 前端**（~3-5 天）
- Vue3：固定三栏 + `n-split`；会话树（搬 CSS + 建树算法）；**Vue Flow** 拓扑图（nodes/edges 由 parent_id 派生）；两条 EventSource + 200ms 防抖刷新；右栏 LLM 历史面板。

**阶段 5 · 打磨**
- 上下文 token 用量条；事件流面板；中断（interrupt-all）；技能/MCP 注入；沙盒化 `bash`。

---

## 附：原项目关键文件索引（提取来源）
- 运行时：`backend/src/runtime/agent-runtime.ts`（循环+工具+LLM）、`event-bus.ts`、`ui-bus.ts`
- LLM 流：`backend/src/lib/glm-stream.ts`、`openai-stream.ts`
- 数据：`backend/src/db/schema.ts`、`init.ts`、`backend/src/lib/storage.ts`
- API：`backend/app/api/**`（workspaces/groups/messages/agents/ui-stream/context-stream/glm-stream）
- 前端：`backend/app/im/page.tsx`（~2200 行，含树算法+SVG 图）、`IMShell.tsx`、`globals.css`
