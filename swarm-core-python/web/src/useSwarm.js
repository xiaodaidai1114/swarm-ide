// 蜂群状态 composable：workspace / 会话 / 消息 / agent 实时流 + 两条 SSE。
import { ref, computed } from "vue";
import { api } from "./api";

const LS_KEY = "swarm.workspace";

function debounce(fn, ms = 200) {
  let t;
  return (...a) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
}

const workspace = ref(null);
const groups = ref([]);
const activeGroupId = ref(null);
const messagesByGroup = ref({});
const agents = ref([]);
const agentStatus = ref({}); // agentId -> IDLE|BUSY|WAKING
const selectedAgentId = ref(null);
const stream = ref({ content: "", reasoning: "", tools: "" });
const status = ref("idle");
const log = ref([]); // 事件流日志

let uiES = null;
let ctxES = null;

async function refreshGroups() {
  if (!workspace.value) return;
  groups.value = await api.getGroups(workspace.value.id, workspace.value.humanAgentId);
}

async function refreshAgents() {
  if (!workspace.value) return;
  agents.value = await api.getAgents(workspace.value.id);
}

async function refreshMessages(groupId) {
  if (!groupId || !workspace.value) return;
  const msgs = await api.getMessages(groupId, workspace.value.humanAgentId);
  messagesByGroup.value = { ...messagesByGroup.value, [groupId]: msgs };
}

// 多事件合并成一次刷新（200ms），防止 SSE 风暴打爆 REST
const scheduleRefresh = debounce(async () => {
  await Promise.all([refreshGroups(), refreshAgents()]);
  if (activeGroupId.value) await refreshMessages(activeGroupId.value);
});

function resetStream() {
  stream.value = { content: "", reasoning: "", tools: "" };
}

function connectContext(agentId) {
  if (ctxES) ctxES.close();
  if (!agentId) return;
  resetStream();
  selectedAgentId.value = agentId;
  ctxES = api.contextStream(agentId);
  ctxES.onmessage = (e) => {
    const evt = JSON.parse(e.data);
    const d = evt.data || {};
    if (evt.event === "agent.stream") {
      if (d.kind === "content") stream.value.content += d.delta || "";
      else if (d.kind === "reasoning") stream.value.reasoning += d.delta || "";
      else if (d.kind === "tool_result") stream.value.tools += `\n[tool:${d.tool_call_name}] ${d.delta}\n`;
      else if (d.kind === "tool_calls") stream.value.tools += d.delta || "";
    } else if (evt.event === "agent.wakeup" || evt.event === "agent.unread") {
      resetStream();
    } else if (evt.event === "agent.error") {
      stream.value.tools += `\n⚠️ ${d.message}\n`;
    }
  };
}

async function selectGroup(groupId) {
  activeGroupId.value = groupId;
  await refreshMessages(groupId);
  // 选中的 agent = 该群非人类成员
  const g = groups.value.find((x) => x.id === groupId);
  const members = g?.memberIds || [];
  const target = members.find((m) => m !== workspace.value?.humanAgentId) || workspace.value?.assistantAgentId;
  if (target) connectContext(target);
}

async function send(text) {
  if (!activeGroupId.value || !workspace.value || !text.trim()) return;
  const gid = activeGroupId.value;
  const human = workspace.value.humanAgentId;
  // 乐观追加
  const optimistic = { senderId: human, content: text, sendTime: new Date().toISOString(), _pending: true };
  messagesByGroup.value = { ...messagesByGroup.value, [gid]: [...(messagesByGroup.value[gid] || []), optimistic] };
  status.value = "sending";
  try {
    await api.sendMessage(gid, human, text);
  } finally {
    status.value = "idle";
  }
  scheduleRefresh();
}

function openUiStream() {
  if (uiES) uiES.close();
  uiES = api.uiStream(workspace.value.id);
  uiES.onmessage = (e) => {
    const evt = JSON.parse(e.data);
    const d = evt.data || {};
    const t = evt.event;
    if (log.value.length > 30) log.value.shift();
    log.value.push(`${t} ${d.toolName || d.table || d.agentId?.slice(0, 6) || ""}`);

    if (t === "ui.agent.llm.start") agentStatus.value[d.agentId] = "BUSY";
    else if (t === "ui.agent.llm.done" || t === "ui.agent.tool_call.done") agentStatus.value[d.agentId] = "IDLE";
    else if (t === "ui.agent.tool_call.start") agentStatus.value[d.agentId] = "BUSY";

    scheduleRefresh(); // 合并刷新
  };
}

async function bootstrap() {
  await api.initDb();
  // 复用 localStorage 里的 workspace（刷新页面不丢）
  const saved = localStorage.getItem(LS_KEY);
  if (saved) {
    try {
      workspace.value = JSON.parse(saved);
    } catch {
      workspace.value = null;
    }
  }
  if (!workspace.value) {
    workspace.value = await api.createWorkspace("Swarm Demo");
    localStorage.setItem(LS_KEY, JSON.stringify(workspace.value));
  }
  await Promise.all([refreshGroups(), refreshAgents()]);
  openUiStream();
  // 默认选中默认群（人↔assistant）
  const first = groups.value[0];
  if (first) await selectGroup(first.id);
}

function newWorkspace() {
  localStorage.removeItem(LS_KEY);
  if (uiES) uiES.close();
  if (ctxES) ctxES.close();
  groups.value = [];
  messagesByGroup.value = {};
  agents.value = [];
  bootstrap();
}

const activeMessages = computed(() => messagesByGroup.value[activeGroupId.value] || []);

export function useSwarm() {
  return {
    workspace, groups, activeGroupId, activeMessages, agents, agentStatus,
    selectedAgentId, stream, status, log,
    bootstrap, selectGroup, send, newWorkspace, interruptAll: () => api.interruptAll(workspace.value?.id),
  };
}
