"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { ArrowLeft } from "lucide-react";

type UUID = string;

type WorkspaceDefaults = {
  workspaceId: UUID;
  humanAgentId: UUID;
  assistantAgentId: UUID;
  defaultGroupId: UUID;
};

type GraphNode = { id: UUID; role: string; parentId: UUID | null };
type GraphEdge = { from: UUID; to: UUID; count: number; lastSendTime: string };

const SESSION_KEY = "agent-wechat.session.v1";

function loadSession(): WorkspaceDefaults | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as WorkspaceDefaults;
  } catch {
    return null;
  }
}

const ROLE_COLORS: Record<string, string> = {
  human: "#6366f1",
  assistant: "#3b82f6",
  coder: "#22c55e",
  productmanager: "#f59e0b",
};

function nodeColor(role: string): string {
  return ROLE_COLORS[role] ?? "#71717a";
}

function roleInitials(role: string): string {
  if (!role) return "?";
  if (role === "human") return "H";
  return role.slice(0, 2).toUpperCase();
}

export default function GraphPage() {
  const [session] = useState<WorkspaceDefaults | null>(() => loadSession());
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);

  useEffect(() => {
    if (!session) return;
    void (async () => {
      try {
        const q = new URLSearchParams({ workspaceId: session.workspaceId, limitMessages: "2000" });
        const res = await fetch(`/api/agent-graph?${q.toString()}`);
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        const data = await res.json();
        setNodes(data.nodes);
        setEdges(data.edges);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    })();
  }, [session]);

  const roleById = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of nodes) map.set(n.id, n.role);
    return map;
  }, [nodes]);

  // Compute hierarchical layout
  const layout = useMemo(() => {
    const W = 900, H = 500, padX = 80, padY = 60;
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const children = new Map<string, GraphNode[]>();
    const roots: GraphNode[] = [];

    for (const n of nodes) {
      if (n.parentId && byId.has(n.parentId)) {
        const list = children.get(n.parentId) ?? [];
        list.push(n);
        children.set(n.parentId, list);
      } else {
        roots.push(n);
      }
    }

    if (session) {
      const i = roots.findIndex((n) => n.id === session.humanAgentId);
      if (i > -1) { const [h] = roots.splice(i, 1); roots.unshift(h); }
    }

    const meta = new Map<string, { xi: number; depth: number }>();
    let leaf = 0, maxDepth = 0;
    const visiting = new Set<string>(), visited = new Set<string>();

    const walk = (n: GraphNode, depth: number) => {
      if (visited.has(n.id)) return;
      if (visiting.has(n.id)) { meta.set(n.id, { xi: leaf++, depth }); return; }
      visiting.add(n.id);
      maxDepth = Math.max(maxDepth, depth);
      const kids = (children.get(n.id) ?? []).filter((c) => c.id !== n.id);
      if (kids.length === 0) { meta.set(n.id, { xi: leaf++, depth }); }
      else {
        kids.forEach((c) => walk(c, depth + 1));
        const xs = kids.map((c) => meta.get(c.id)?.xi ?? 0);
        const min = Math.min(...xs), max = Math.max(...xs);
        meta.set(n.id, { xi: (min + max) / 2, depth });
      }
      visiting.delete(n.id);
      visited.add(n.id);
    };
    roots.forEach((r) => walk(r, 0));
    nodes.forEach((n) => { if (!meta.has(n.id)) walk(n, 0); });

    const lc = Math.max(1, leaf), dc = Math.max(1, maxDepth + 1);
    const xStep = lc === 1 ? 0 : (W - padX * 2) / (lc - 1);
    const yStep = dc === 1 ? 0 : (H - padY * 2) / (dc - 1);

    const positions = new Map<string, { x: number; y: number }>();
    for (const n of nodes) {
      const m = meta.get(n.id);
      if (!m) continue;
      positions.set(n.id, { x: padX + m.xi * xStep, y: padY + m.depth * yStep });
    }

    // Tree edges (parent-child)
    const treeEdges: Array<{ fromId: string; toId: string }> = [];
    for (const n of nodes) {
      if (n.parentId && positions.has(n.parentId) && positions.has(n.id)) {
        treeEdges.push({ fromId: n.parentId, toId: n.id });
      }
    }

    // Message edges (with count-based thickness)
    const msgEdges = edges
      .filter((e) => positions.has(e.from) && positions.has(e.to))
      .map((e) => ({ ...e, from: e.from, to: e.to }));

    return { positions, treeEdges, msgEdges, W, H };
  }, [nodes, edges, session]);

  const stats = useMemo(() => {
    const totalMsgs = edges.reduce((s, e) => s + e.count, 0);
    const maxCount = edges.reduce((m, e) => Math.max(m, e.count), 0);
    return { totalMsgs, maxCount, agentCount: nodes.length, edgeCount: edges.length };
  }, [edges, nodes]);

  if (!session) {
    return (
      <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 16 }}>
        <div style={{ fontSize: 16, fontWeight: 600 }}>Agent Graph</div>
        <div className="muted">No session found. Open IM first.</div>
        <Link className="btn btn-primary" href="/im">Open IM</Link>
      </div>
    );
  }

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column", background: "var(--bg)" }}>
      {/* Header */}
      <div style={{ height: 48, borderBottom: "1px solid var(--border)", display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 16px", background: "var(--panel)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <Link href="/im" style={{ display: "flex", alignItems: "center", color: "var(--muted)" }}>
            <ArrowLeft size={16} />
          </Link>
          <span style={{ fontWeight: 600, fontSize: 14 }}>Agent Graph</span>
          <span className="muted mono" style={{ fontSize: 11 }}>
            {stats.agentCount} agents · {stats.edgeCount} channels · {stats.totalMsgs} messages
          </span>
        </div>
      </div>

      {error ? <div className="toast">{error}</div> : null}

      {/* Graph canvas */}
      <div style={{ flex: 1, position: "relative", overflow: "auto", display: "flex", alignItems: "center", justifyContent: "center", padding: 20 }}>
        {nodes.length === 0 ? (
          <div className="muted">No agents yet. Send some messages in IM.</div>
        ) : (
          <svg width={layout.W} height={layout.H} style={{ maxWidth: "100%" }}>
            {/* Tree edges */}
            {layout.treeEdges.map((e) => {
              const from = layout.positions.get(e.fromId)!;
              const to = layout.positions.get(e.toId)!;
              const dy = to.y - from.y;
              const path = `M ${from.x} ${from.y} C ${from.x} ${from.y + dy * 0.5}, ${to.x} ${to.y - dy * 0.5}, ${to.x} ${to.y}`;
              return <path key={`tree-${e.fromId}-${e.toId}`} d={path} stroke="var(--border-dark)" strokeWidth={1} fill="none" />;
            })}

            {/* Message flow edges (curved arcs, thickness = count) */}
            {layout.msgEdges.map((e) => {
              const from = layout.positions.get(e.from)!;
              const to = layout.positions.get(e.to)!;
              const isHovered = hoveredNode === e.from || hoveredNode === e.to;
              const thickness = Math.max(1, Math.min(4, 1 + (e.count / Math.max(1, stats.maxCount)) * 3));
              const midX = (from.x + to.x) / 2;
              const midY = Math.min(from.y, to.y) - 30;
              const path = `M ${from.x} ${from.y} Q ${midX} ${midY}, ${to.x} ${to.y}`;
              return (
                <path
                  key={`msg-${e.from}-${e.to}`}
                  d={path}
                  stroke={isHovered ? "var(--accent)" : "rgba(59,130,246,0.15)"}
                  strokeWidth={thickness}
                  fill="none"
                  opacity={isHovered ? 0.8 : 0.4}
                />
              );
            })}

            {/* Nodes */}
            {nodes.map((n) => {
              const pos = layout.positions.get(n.id);
              if (!pos) return null;
              const color = nodeColor(n.role);
              const isHovered = hoveredNode === n.id;
              const incomingMsgs = edges.filter((e) => e.to === n.id).reduce((s, e) => s + e.count, 0);
              return (
                <motion.g
                  key={n.id}
                  initial={{ opacity: 0, scale: 0.8 }}
                  animate={{ opacity: 1, scale: 1 }}
                  transition={{ type: "spring", stiffness: 200, damping: 20 }}
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => setHoveredNode(n.id)}
                  onMouseLeave={() => setHoveredNode(null)}
                >
                  <circle
                    cx={pos.x} cy={pos.y} r={20}
                    fill="var(--panel)"
                    stroke={isHovered ? "var(--accent)" : color}
                    strokeWidth={isHovered ? 2 : 1.5}
                  />
                  <text x={pos.x} y={pos.y + 4} textAnchor="middle" fontSize={11} fontWeight={600} fill={isHovered ? "var(--accent)" : "var(--ink-2)"}>
                    {roleInitials(n.role)}
                  </text>
                  <text x={pos.x} y={pos.y + 34} textAnchor="middle" fontSize={10} fill="var(--muted)">
                    {n.role}
                  </text>
                  {incomingMsgs > 0 ? (
                    <text x={pos.x} y={pos.y + 46} textAnchor="middle" fontSize={9} fill="var(--muted)" fontFamily="monospace">
                      {incomingMsgs} in
                    </text>
                  ) : null}
                </motion.g>
              );
            })}
          </svg>
        )}
      </div>

      {/* Edge detail panel */}
      {hoveredNode && edges.length > 0 ? (
        <div style={{ borderTop: "1px solid var(--border)", background: "var(--panel)", padding: "10px 16px", maxHeight: 200, overflow: "auto" }}>
          <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 8 }}>
            Flows for {roleById.get(hoveredNode) ?? hoveredNode.slice(0, 8)}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {edges
              .filter((e) => e.from === hoveredNode || e.to === hoveredNode)
              .sort((a, b) => b.count - a.count)
              .slice(0, 12)
              .map((e) => {
                const isFrom = e.from === hoveredNode;
                const otherId = isFrom ? e.to : e.from;
                const otherRole = roleById.get(otherId) ?? otherId.slice(0, 8);
                return (
                  <div key={`${e.from}=>${e.to}`} style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--ink-2)" }}>
                    <span>{isFrom ? "→" : "←"} {otherRole}</span>
                    <span className="mono muted" style={{ fontSize: 10 }}>×{e.count}</span>
                  </div>
                );
              })}
          </div>
        </div>
      ) : null}
    </div>
  );
}