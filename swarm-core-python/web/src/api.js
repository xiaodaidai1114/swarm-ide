// REST + EventSource 封装。后端 = swarm-core-python (FastAPI)
const BASE = "http://127.0.0.1:3018";

async function jfetch(url, opts) {
  const r = await fetch(BASE + url, opts);
  if (!r.ok) throw new Error(`${url} -> ${r.status} ${await r.text().catch(() => "")}`);
  return r.json();
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export const api = {
  initDb: () => jfetch("/api/admin/init-db", { method: "POST" }),
  createWorkspace: (name = "Default Workspace") =>
    jfetch("/api/workspaces", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }) }),
  getGroups: (workspaceId, agentId) =>
    jfetch(`/api/groups?workspaceId=${workspaceId}&agentId=${agentId}`).then((r) => r.groups),
  getMessages: (groupId, readerId) =>
    jfetch(`/api/groups/${groupId}/messages?markRead=true&readerId=${readerId}`).then((r) => r.messages),
  sendMessage: (groupId, senderId, content) =>
    jfetch(`/api/groups/${groupId}/messages`, {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ senderId, content }),
    }),
  getAgents: (workspaceId) =>
    jfetch(`/api/agents?workspaceId=${workspaceId}&meta=true`).then((r) => r.agents),
  interruptAll: (workspaceId) =>
    jfetch("/api/agents/interrupt-all", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ workspaceId }) }),
  uiStream: (workspaceId) => new EventSource(`${BASE}/api/ui-stream?workspaceId=${workspaceId}`),
  contextStream: (agentId) => new EventSource(`${BASE}/api/agents/${agentId}/context-stream`),
};
