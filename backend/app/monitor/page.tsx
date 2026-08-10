"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion } from "framer-motion";
import { AgentCard } from "./AgentCard";
import { WorldCanvas } from "./WorldCanvas";
import { AgentDetail, type ThoughtData } from "./AgentDetail";
import { EventFeed } from "./EventFeed";
import type { AgentMeta, AgentStatus, AgentWorldState, MonitorAgent, WorldEvent, WorldState } from "./types";

const SESSION_KEY = "agent-wechat.session.v1";

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { ...(init?.headers ?? {}), "Content-Type": "application/json" } });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`${res.status} ${text}`);
  }
  return (await res.json()) as T;
}

function MonitorInner() {
  const search = useSearchParams();
  const [workspaceId, setWorkspaceId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    const url = search.get("workspaceId");
    if (url) return url;
    try {
      const raw = localStorage.getItem(SESSION_KEY);
      return raw ? (JSON.parse(raw).workspaceId ?? null) : null;
    } catch { return null; }
  });

  const [worldId, setWorldId] = useState<string | null>(null);
  const [world, setWorld] = useState<WorldState | null>(null);
  const [agentMetas, setAgentMetas] = useState<AgentMeta[]>([]);
  const [events, setEvents] = useState<WorldEvent[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [thoughts, setThoughts] = useState<Record<string, ThoughtData>>({});
  const [error, setError] = useState<string | null>(null);

  const worldEsRef = useRef<EventSource | null>(null);
  const agentEsRef = useRef<EventSource | null>(null);
  const selectedRef = useRef<string | null>(null);
  selectedRef.current = selectedId;

  // ── 刷新世界状态 ──
  const refreshWorld = useCallback(async (wsId: string) => {
    try {
      const s = await api<WorldState>(`/api/world/state?worldId=detect&workspaceId=${encodeURIComponent(wsId)}`);
      if (s.ok) {
        setWorld(s);
        setWorldId(s.worldId);
        setEvents((prev) => {
          // 合并 recentEvents, 去重
          const seen = new Set(prev.map((e) => e.id));
          const fresh = (s.recentEvents || []).filter((e) => !seen.has(e.id));
          return [...fresh, ...prev].slice(0, 200);
        });
        setError(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  // ── 刷新 agent meta ──
  const refreshAgents = useCallback(async (wsId: string) => {
    try {
      const { agents } = await api<{ agents: AgentMeta[] }>(`/api/agents?workspaceId=${encodeURIComponent(wsId)}&meta=true`);
      setAgentMetas(agents);
    } catch { /* ignore */ }
  }, []);

  // ── workspace 变化时装载 ──
  useEffect(() => {
    if (!workspaceId) return;
    refreshAgents(workspaceId);
    refreshWorld(workspaceId);
  }, [workspaceId, refreshAgents, refreshWorld]);

  // ── 世界 SSE ──
  useEffect(() => {
    if (!worldId) return;
    worldEsRef.current?.close();
    const es = new EventSource(`/api/world/stream?worldId=${encodeURIComponent(worldId)}`);
    worldEsRef.current = es;
    es.onmessage = () => { if (workspaceId) refreshWorld(workspaceId); };
    es.onerror = () => {};
    return () => es.close();
  }, [worldId, workspaceId, refreshWorld]);

  // ── 合并 meta + 世界态 → MonitorAgent[] ──
  const agents: MonitorAgent[] = useMemo(() => {
    const wsMap = new Map<string, AgentWorldState>();
    for (const a of world?.agents ?? []) wsMap.set(a.agentId, a);
    return agentMetas
      .filter((m) => m.role !== "human")
      .map((m) => {
        const w = wsMap.get(m.id);
        // status 推导: 有进行中的 action → BUSY, 否则 IDLE
        const status: AgentStatus = w?.currentAction ? "BUSY" : "IDLE";
        return { ...m, status, world: w };
      });
  }, [agentMetas, world]);

  // ── 选中 agent 的思维链 SSE ──
  useEffect(() => {
    agentEsRef.current?.close();
    setThoughts((t) => (selectedId ? t : t));
    if (!selectedId) return;
    const es = new EventSource(`/api/agents/${selectedId}/context-stream`);
    agentEsRef.current = es;
    es.onmessage = (e) => {
      try {
        const evt = JSON.parse(e.data);
        if (evt.event === "agent.stream") {
          const { kind, delta } = evt.data || {};
          setThoughts((prev) => {
            const cur = prev[selectedId] || {};
            if (kind === "reasoning") return { ...prev, [selectedId]: { ...cur, reasoning: (cur.reasoning || "") + delta } };
            if (kind === "content") return { ...prev, [selectedId]: { ...cur, content: (cur.content || "") + delta } };
            if (kind === "tool_calls") return { ...prev, [selectedId]: { ...cur, toolCalls: [...(cur.toolCalls || []), delta] } };
            return prev;
          });
        } else if (evt.event === "agent.done" || evt.event === "agent.wakeup") {
          // 一轮结束清空, 下轮重填
          if (evt.event === "agent.wakeup") setThoughts((prev) => ({ ...prev, [selectedId]: {} }));
        }
      } catch { /* ignore */ }
    };
    es.onerror = () => {};
    return () => es.close();
  }, [selectedId]);

  const selectedAgent = agents.find((a) => a.id === selectedId) ?? null;
  const selectedEvents = useMemo(
    () => events.filter((e) => e.actorId === selectedId).slice(0, 12),
    [events, selectedId]
  );

  // ── 全局控制 ──
  const togglePause = useCallback(async () => {
    if (!worldId) return;
    setPaused((p) => {
      const next = !p;
      api(`/api/world/${next ? "pause" : "resume"}`, { method: "POST", body: JSON.stringify({ worldId }) }).catch(() => {});
      return next;
    });
  }, [worldId]);

  // ── 键盘快捷键 ──
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (e.code === "Space") { e.preventDefault(); void togglePause(); }
      else if (e.key === "ArrowRight") { e.preventDefault(); /* P1: single step */ }
      else if (/^[1-9]$/.test(e.key)) {
        const idx = parseInt(e.key, 10) - 1;
        if (agents[idx]) setSelectedId(agents[idx].id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [togglePause, agents]);

  // ── 无 workspace 时选择器 ──
  if (!workspaceId) {
    return <WorkspacePicker onPick={setWorkspaceId} />;
  }

  return (
    <div style={{
      display: "grid",
      gridTemplateRows: "48px 1fr",
      height: "100vh", width: "100vw",
      background: "var(--bg)", color: "var(--ink)",
    }}>
      {/* Header */}
      <header style={{
        display: "flex", alignItems: "center", justifyContent: "space-between",
        padding: "0 16px", borderBottom: "1px solid var(--border)", background: "var(--panel-2)",
      }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontWeight: 700, fontSize: 14 }}>Swarm Monitor</span>
          <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>{workspaceId.slice(0, 8)}…</span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <button className="btn" onClick={() => void togglePause()} style={{ padding: "4px 12px", fontSize: 12 }}>
            {paused ? "▶ 继续" : "⏸ 暂停"}
          </button>
          <button className="btn" disabled title="倍速播放待后端支持(P1)" style={{ padding: "4px 10px", fontSize: 12, opacity: 0.5 }}>1x</button>
          <button className="btn" disabled title="单步执行待后端支持(P1)" style={{ padding: "4px 10px", fontSize: 12, opacity: 0.5 }}>⏭ 单步</button>
          <span style={{ fontSize: 11, color: paused ? "var(--muted)" : "var(--green)", fontWeight: 700, marginLeft: 4 }}>
            {paused ? "○ PAUSED" : "● LIVE"}
          </span>
        </div>
      </header>

      {/* 三栏 */}
      <div style={{ display: "grid", gridTemplateColumns: "22% 53% 25%", minHeight: 0, gap: 0 }} className={paused ? "paused" : ""}>
        {/* 左: Agent 资产 */}
        <aside style={{ borderRight: "1px solid var(--border)", display: "flex", flexDirection: "column", minHeight: 0, background: "var(--bg-2)" }}>
          <div style={{ padding: "8px 12px", borderBottom: "1px solid var(--border)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <span style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", textTransform: "uppercase", letterSpacing: 0.5 }}>
              Agents · {agents.length}
            </span>
            <div style={{ display: "flex", gap: 2 }}>
              <button onClick={() => setViewMode("grid")} style={viewBtn(viewMode === "grid")}>⊞</button>
              <button onClick={() => setViewMode("list")} style={viewBtn(viewMode === "list")}>☰</button>
            </div>
          </div>
          <div style={{
            flex: 1, minHeight: 0, overflow: "auto", padding: 8,
            display: viewMode === "grid" ? "grid" : "flex",
            gridTemplateColumns: viewMode === "grid" ? "1fr 1fr" : undefined,
            flexDirection: viewMode === "list" ? "column" : undefined,
            gap: 8, alignContent: "start",
          }}>
            {agents.length === 0 ? (
              <div style={{ color: "var(--muted)", fontSize: 12, padding: 16, gridColumn: "1/-1" }}>
                {error ? `加载失败: ${error}` : "暂无 Agent。先在 /im 创建 Agent，或激活一个世界。"}
              </div>
            ) : agents.map((a, i) => (
              <AgentCard key={a.id} agent={a} index={i} selected={a.id === selectedId} onSelect={() => setSelectedId(a.id)} viewMode={viewMode} />
            ))}
          </div>
        </aside>

        {/* 中: 地图 + 详情 */}
        <main style={{ display: "grid", gridTemplateRows: "1fr 1fr", minHeight: 0 }}>
          <div style={{ minHeight: 0, borderBottom: "1px solid var(--border)", position: "relative" }}>
            <WorldCanvas world={world} agents={agents} selectedAgentId={selectedId} onSelectAgent={setSelectedId} />
          </div>
          <div style={{ minHeight: 0, overflow: "hidden", background: "var(--bg-2)" }}>
            <AgentDetail agent={selectedAgent} thoughts={selectedId ? thoughts[selectedId] : undefined} agentEvents={selectedEvents} />
          </div>
        </main>

        {/* 右: 事件流 */}
        <aside style={{ borderLeft: "1px solid var(--border)", minHeight: 0, display: "flex", flexDirection: "column", background: "var(--bg-2)" }}>
          <EventFeed
            events={events}
            tick={world?.gameTick ?? 0}
            agentCount={agents.length}
            totalTokens={0}
          />
        </aside>
      </div>

      {/* 暂停时冻结所有动画 */}
      <style>{`.paused * { animation-play-state: paused !important; }`}</style>
    </div>
  );
}

function viewBtn(active: boolean): React.CSSProperties {
  return {
    padding: "2px 8px", fontSize: 12, cursor: "pointer",
    border: "1px solid var(--border)", borderRadius: 5,
    background: active ? "var(--accent-soft)" : "transparent",
    color: active ? "var(--accent)" : "var(--muted)",
  };
}

function WorkspacePicker({ onPick }: { onPick: (id: string) => void }) {
  const [list, setList] = useState<Array<{ id: string; name: string }>>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<{ workspaces: Array<{ id: string; name: string }> }>("/api/workspaces")
      .then((r) => setList(r.workspaces))
      .catch((e) => setErr(String(e)));
  }, []);
  return (
    <div style={{ height: "100vh", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", background: "var(--bg)", color: "var(--ink)", gap: 16 }}>
      <div style={{ fontWeight: 700, fontSize: 18 }}>Swarm Monitor</div>
      <div style={{ color: "var(--muted)", fontSize: 13 }}>选择一个 Workspace 开始监控</div>
      {err && <div style={{ color: "var(--red)", fontSize: 12 }}>后端不可达: {err}</div>}
      <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 320 }}>
        {list.length === 0 && !err && <div style={{ color: "var(--muted)", fontSize: 12 }}>加载中…</div>}
        {list.map((w) => (
          <button key={w.id} className="btn" onClick={() => onPick(w.id)} style={{ textAlign: "left" }}>
            <div style={{ fontWeight: 600 }}>{w.name}</div>
            <div className="mono" style={{ fontSize: 10, color: "var(--muted)" }}>{w.id}</div>
          </button>
        ))}
      </div>
      <a href="/im" style={{ color: "var(--accent)", fontSize: 12 }}>← 去 /im 创建 Workspace</a>
    </div>
  );
}

export default function MonitorPage() {
  return (
    <Suspense fallback={<div style={{ padding: 24 }}>Loading…</div>}>
      <MonitorInner />
    </Suspense>
  );
}
