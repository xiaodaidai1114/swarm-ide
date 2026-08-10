"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronLeft, ChevronRight } from "lucide-react";

export type GAgent = { id: string; role: string; parentId: string | null; createdAt: string };
export type GStatus = "IDLE" | "BUSY" | "WAKING";
export type GBeam = { id: string; fromId: string; toId: string; kind: "create" | "message"; label?: string; createdAt: number };
export type GEvent = { id: string; kind: "agent" | "message" | "llm" | "tool" | "db"; label: string; at: number };

const STATUS_DOT: Record<string, string> = { BUSY: "#ef4444", WAKING: "#facc15", IDLE: "#22c55e" };
const EVENT_DOT: Record<string, string> = { agent: "#60a5fa", message: "#fbbf24", llm: "#38bdf8", tool: "#f97316", db: "#a855f7" };

function roleInitials(role: string): string {
  if (!role) return "?";
  if (role === "human") return "H";
  return role.slice(0, 2).toUpperCase();
}

function computeLayout(
  agents: GAgent[],
  size: { w: number; h: number },
  nodeOffsets: Record<string, { x: number; y: number }>,
  humanId?: string | null,
) {
  const w = Math.max(1, size.w);
  const h = Math.max(1, size.h);
  const padX = 80;
  const padY = 60;
  const byId = new Map(agents.map((a) => [a.id, a]));
  const parentById = new Map<string, string | null>();
  const childrenById = new Map<string, GAgent[]>();
  const roots: GAgent[] = [];

  for (const a of agents) {
    const pid = a.parentId;
    if (pid && pid !== a.id && byId.has(pid)) {
      const list = childrenById.get(pid) ?? [];
      list.push(a);
      childrenById.set(pid, list);
      parentById.set(a.id, pid);
    } else {
      roots.push(a);
      parentById.set(a.id, null);
    }
  }

  const byCreated = (a: GAgent, b: GAgent) => new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime();
  for (const l of childrenById.values()) l.sort(byCreated);
  roots.sort(byCreated);

  if (humanId) {
    const i = roots.findIndex((a) => a.id === humanId);
    if (i > -1) { const [hn] = roots.splice(i, 1); roots.unshift(hn); }
  }

  const meta = new Map<string, { xIndex: number; depth: number }>();
  let leaf = 0;
  let maxDepth = 0;
  const visiting = new Set<string>();
  const visited = new Set<string>();

  const walk = (a: GAgent, depth: number) => {
    if (visited.has(a.id)) return;
    if (visiting.has(a.id)) { const xi = leaf++; meta.set(a.id, { xIndex: xi, depth }); return; }
    visiting.add(a.id);
    maxDepth = Math.max(maxDepth, depth);
    const kids = (childrenById.get(a.id) ?? []).filter((c) => c.id !== a.id);
    if (kids.length === 0) {
      const xi = leaf++; meta.set(a.id, { xIndex: xi, depth });
    } else {
      for (const c of kids) walk(c, depth + 1);
      const xs = kids.map((c) => meta.get(c.id)!.xIndex);
      const xi = (Math.min(...xs) + Math.max(...xs)) / 2;
      meta.set(a.id, { xIndex: xi, depth });
    }
    visiting.delete(a.id);
    visited.add(a.id);
  };

  roots.forEach((r) => walk(r, 0));
  for (const a of agents) { if (!meta.has(a.id)) walk(a, 0); }

  const leafCount = Math.max(1, leaf);
  const depthCount = Math.max(1, maxDepth + 1);
  const xStep = leafCount === 1 ? 0 : (w - padX * 2) / (leafCount - 1);
  const yStep = depthCount === 1 ? 0 : (h - padY * 2) / (depthCount - 1);

  const base = new Map<string, { x: number; y: number }>();
  for (const a of agents) {
    const m = meta.get(a.id);
    if (!m) continue;
    base.set(a.id, { x: padX + m.xIndex * xStep, y: padY + m.depth * yStep });
  }

  const cache = new Map<string, { x: number; y: number }>();
  const acc = (id: string) => {
    if (cache.has(id)) return cache.get(id)!;
    let x = 0, y = 0;
    const seen = new Set<string>();
    let cur: string | null | undefined = id;
    while (cur) {
      if (seen.has(cur)) break; seen.add(cur);
      const o = nodeOffsets[cur];
      if (o) { x += o.x; y += o.y; }
      cur = parentById.get(cur) ?? null;
    }
    const pos = { x, y }; cache.set(id, pos);
    return pos;
  };

  const positions = new Map<string, { x: number; y: number }>();
  for (const a of agents) {
    const bp = base.get(a.id); if (!bp) continue;
    const off = acc(a.id);
    positions.set(a.id, { x: bp.x + off.x, y: bp.y + off.y });
  }

  return {
    positions,
    ordered: [...agents].sort((a, b) => {
      const da = meta.get(a.id)?.depth ?? 0; const db = meta.get(b.id)?.depth ?? 0;
      if (da !== db) return da - db;
      return (meta.get(a.id)?.xIndex ?? 0) - (meta.get(b.id)?.xIndex ?? 0);
    }),
    leafCount, depthCount,
  };
}

export function AgentGraphViz({
  agents, statusById = {}, activeAgentId, beams = [], events = [], humanId, onAgentClick,
}: {
  agents: GAgent[]; statusById?: Record<string, GStatus>; activeAgentId?: string | null;
  beams?: GBeam[]; events?: GEvent[]; humanId?: string | null; onAgentClick?: (id: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [containerSize, setContainerSize] = useState({ w: 800, h: 300 });
  const [nodeOffsets, setNodeOffsets] = useState<Record<string, { x: number; y: number }>>({});
  const [eventsCollapsed, setEventsCollapsed] = useState(true);

  // Per-node drag state using ref (no setPointerCapture)
  const nodeDragRef = useRef<{ id: string; ox: number; oy: number; mx: number; my: number } | null>(null);
  const dragThreshold = 2;

  // ── resize observer ──
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const obs = new ResizeObserver((entries) => {
      for (const e of entries) {
        setContainerSize({ w: e.contentRect.width, h: e.contentRect.height });
      }
    });
    obs.observe(el);
    setContainerSize({ w: el.clientWidth, h: el.clientHeight });
    return () => obs.disconnect();
  }, []);

  const layout = useMemo(
    () => computeLayout(agents, containerSize, nodeOffsets, humanId),
    [agents, containerSize, nodeOffsets, humanId]
  );

  // ── drag: use document-level listeners when dragging ──
  const startNodeDrag = useCallback((id: string, e: React.PointerEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const pos = layout.positions.get(id);
    const ox = nodeOffsets[id]?.x ?? 0;
    const oy = nodeOffsets[id]?.y ?? 0;
    nodeDragRef.current = { id, ox, oy, mx: e.clientX, my: e.clientY };
  }, [layout.positions, nodeOffsets]);

  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      if (!nodeDragRef.current) return;
      const dx = e.clientX - nodeDragRef.current.mx;
      const dy = e.clientY - nodeDragRef.current.my;
      if (Math.abs(dx) < dragThreshold && Math.abs(dy) < dragThreshold) return;
      setNodeOffsets((prev) => ({
        ...prev,
        [nodeDragRef.current!.id]: {
          x: nodeDragRef.current!.ox + dx,
          y: nodeDragRef.current!.oy + dy,
        },
      }));
    };
    const onUp = () => { nodeDragRef.current = null; };

    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    return () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
    };
  }, []);

  // Beam fade: only show recent beams
  const recentBeams = useMemo(
    () => beams.filter((b) => Date.now() - b.createdAt < 2000),
    [beams]
  );

  return (
    <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: "flex" }}>
      {/* Graph area */}
      <div
        ref={containerRef}
        className="viz-canvas"
        style={{
          position: "relative", flex: 1, minWidth: 0, minHeight: 0,
          overflow: "hidden", background: "var(--bg-2)", borderRadius: 8, height: "100%",
        }}
      >
        <svg style={{
          position: "absolute", inset: 0,
          width: containerSize.w, height: containerSize.h,
          pointerEvents: "none",
        }}>
          {agents.map((agent) => {
            if (!agent.parentId || agent.parentId === agent.id) return null;
            const from = layout.positions.get(agent.parentId);
            const to = layout.positions.get(agent.id);
            if (!from || !to) return null;
            return (
              <line key={`edge-${agent.parentId}-${agent.id}`}
                x1={from.x} y1={from.y} x2={to.x} y2={to.y}
                stroke="rgba(100,116,139,0.25)" strokeWidth={1} />
            );
          })}
          <AnimatePresence>
            {recentBeams.map((beam) => {
              const from = layout.positions.get(beam.fromId);
              const to = layout.positions.get(beam.toId);
              if (!from || !to) return null;
              const color = beam.kind === "create" ? "#3b82f6" : "#64748b";
              return (
                <motion.line key={beam.id}
                  x1={from.x} y1={from.y} x2={to.x} y2={to.y}
                  stroke={color} strokeWidth={1.5}
                  initial={{ opacity: 0 }} animate={{ opacity: 0.5 }} exit={{ opacity: 0 }}
                  transition={{ duration: 0.6 }} />
              );
            })}
          </AnimatePresence>
        </svg>

        {agents.length === 0 && (
          <div style={{
            position: "absolute", inset: 0,
            display: "flex", flexDirection: "column",
            alignItems: "center", justifyContent: "center",
            gap: 6, color: "var(--ink-2)", fontSize: 13,
          }}>
            <div style={{ width: 32, height: 32, borderRadius: "50%", border: "1.5px dashed var(--border-dark)" }} />
            <span>Waiting for agents...</span>
          </div>
        )}

        {layout.ordered.map((agent) => {
          const pos = layout.positions.get(agent.id);
          if (!pos) return null;
          const status = statusById[agent.id] ?? "IDLE";
          const dotColor = STATUS_DOT[status];
          const isActive = activeAgentId === agent.id;
          return (
            <motion.div key={agent.id}
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1, x: pos.x, y: pos.y }}
              transition={{ type: "spring", stiffness: 200, damping: 20 }}
              className="viz-node"
              style={{
                position: "absolute", left: 0, top: 0,
                marginLeft: -22, marginTop: -22,
                cursor: "grab",
                display: "flex", flexDirection: "column", alignItems: "center",
                zIndex: nodeDragRef.current?.id === agent.id ? 10 : 1,
              }}
              onPointerDown={(e) => { if (e.button === 0) startNodeDrag(agent.id, e); }}
              onClick={() => onAgentClick?.(agent.id)}
            >
              <div style={{
                width: 44, height: 44, borderRadius: "50%",
                background: "var(--panel)",
                border: `1.5px solid ${isActive ? "var(--accent)" : "var(--border-dark)"}`,
                display: "flex", alignItems: "center", justifyContent: "center",
                fontSize: 13, fontWeight: 600, color: isActive ? "var(--accent)" : "var(--ink-2)",
              }}>
                {roleInitials(agent.role)}
              </div>
              <span style={{
                position: "absolute", bottom: 18, right: 18,
                width: 7, height: 7, borderRadius: "50%",
                background: dotColor, border: "1.5px solid var(--bg)",
              }} />
              <span style={{
                marginTop: 6, fontSize: 11, color: "var(--ink-2)",
                whiteSpace: "nowrap", maxWidth: 90, overflow: "hidden", textOverflow: "ellipsis",
              }}>
                {agent.role}
              </span>
            </motion.div>
          );
        })}
      </div>

      {/* Events panel */}
      <div className={eventsCollapsed ? "viz-events collapsed" : "viz-events"} style={{ flexShrink: 0 }}>
        {!eventsCollapsed ? (
          <>
            <div style={{ fontWeight: 500, marginBottom: 8, display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 12 }}>
              <span>Events</span>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <span className="muted mono" style={{ fontSize: 10 }}>{events.length}</span>
                <button className="viz-events-toggle" onClick={() => setEventsCollapsed(true)}><ChevronRight size={14} /></button>
              </div>
            </div>
            {events.length === 0 ? (
              <div className="muted" style={{ fontSize: 11 }}>No events</div>
            ) : (
              events.slice(-8).reverse().map((evt) => (
                <div key={evt.id} style={{ marginBottom: 6, paddingBottom: 6, borderBottom: "1px solid var(--border)" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11 }}>
                    <span style={{ width: 6, height: 6, borderRadius: "50%", background: EVENT_DOT[evt.kind] ?? "#71717a" }} />
                    <span style={{ color: "var(--ink-2)" }}>{evt.label}</span>
                  </div>
                  <div className="muted mono" style={{ fontSize: 9, marginTop: 2 }}>
                    {new Date(evt.at).toLocaleTimeString()}
                  </div>
                </div>
              ))
            )}
          </>
        ) : null}
      </div>
      {eventsCollapsed ? (
        <button className="viz-events-toggle floating" onClick={() => setEventsCollapsed(false)} style={{
          position: "absolute", right: 8, top: 8, zIndex: 2,
        }}><ChevronLeft size={14} /></button>
      ) : null}
    </div>
  );
}
