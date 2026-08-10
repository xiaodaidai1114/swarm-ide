"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";

// ── types ──

type LocationData = { id: string; name: string; description?: string; type?: string };

type AgentState = {
  agentId: string; role: string; name: string; worldId: string;
  location: string; mainAreaPointId: string | null;
  currentAction: string | null; currentActionTarget: string | null;
  actionStartTick: number; actionEndTick: number;
  emotionValence: number; emotionArousal: number;
  curiosity: number; energy: number; hunger: number; social: number;
};

type WorldEvent = {
  id: string; type: string; actorId?: string; targetId?: string;
  location: string; data: Record<string, any>;
  gameDay: number; gameTick: number; tags: string[];
};

type WorldState = {
  ok: boolean; worldId: string; gameDay: number; gameTick: number; status: string;
  worldConfig: {
    locations: LocationData[]; adjacencies: Record<string, string[]>;
    main_area_points?: { id: string; x: number; y: number; zone: string }[];
    objects?: any[]; world_actions?: any[];
  };
  imageUrl?: string; agents: AgentState[]; recentEvents?: WorldEvent[];
};

// ── emotion ──
function emotionLabel(v: number, a: number): string {
  if (a >= 6) return v >= 2 ? "兴奋" : v <= -2 ? "愤怒" : "紧张";
  if (a >= 3) return v >= 2 ? "满足" : v <= -2 ? "沮丧" : "平静";
  return v >= 2 ? "安宁" : v <= -2 ? "悲伤" : a <= 1 ? "无聊" : "平静";
}
function emotionColor(v: number): string {
  if (v >= 2) return "#22c55e"; if (v <= -2) return "#ef4444"; return "#a1a1aa";
}
function actionLabel(a: AgentState): string {
  if (!a.currentAction) return "空闲";
  const d = a.currentAction;
  if (d === "talk_to") return a.currentActionTarget ? `对话@${a.currentActionTarget.slice(0,8)}` : "对话中";
  if (d === "move_to") return "移动中";
  if (d === "interact_object") return "互动中";
  if (d === "world_action") return "行动中";
  if (d === "idle") return "休息";
  if (d === "traveling") return "旅行中";
  return d;
}

// ── layout ──
function computePositions(locations: LocationData[]): Map<string, { x: number; y: number; w: number; h: number }> {
  const m = new Map<string, { x: number; y: number; w: number; h: number }>();
  if (!locations?.length) return m;
  const mainIdx = locations.findIndex((l) => l.type === "main_area" || l.id === "main_area");
  const main = mainIdx >= 0 ? locations[mainIdx] : locations[0];
  const others = locations.filter((l) => l.id !== main.id);
  m.set(main.id, { x: 25, y: 25, w: 50, h: 50 });
  others.forEach((loc, i) => {
    const a = (i / Math.max(1, others.length)) * Math.PI * 2 - Math.PI / 2;
    const sz = Math.max(16, Math.min(24, 32 - others.length * 2));
    m.set(loc.id, { x: Math.max(2, Math.min(98 - sz, 50 + Math.cos(a) * 36 - sz / 2)), y: Math.max(2, Math.min(98 - sz, 50 + Math.sin(a) * 36 - sz / 2)), w: sz, h: sz });
  });
  return m;
}
const LOC_COLORS: Record<string, string> = { main_area: "#3b82f6", room: "#8b5cf6", building: "#8b5cf6", outdoor: "#22c55e", default: "#475569" };

// ── NeedBar ──
function NeedBar({ label, value, color }: { label: string; value: number; color: string }) {
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 3 }}>
      <span style={{ width: 26, fontSize: 10, color: "var(--muted)", flexShrink: 0, textAlign: "right" }}>{label}</span>
      <div style={{ flex: 1, height: 4, background: "var(--border)", borderRadius: 2, overflow: "hidden" }}>
        <motion.div initial={{ width: 0 }} animate={{ width: `${pct}%` }} transition={{ duration: 0.3 }} style={{ height: "100%", background: color, borderRadius: 2 }} />
      </div>
      <span className="mono" style={{ fontSize: 9, color: "var(--muted)", width: 22 }}>{Math.round(pct)}</span>
    </div>
  );
}

// ── ResizableBody ──
function ResizableBody({ left, right }: { left: React.ReactNode; right: React.ReactNode }) {
  const [panelW, setPanelW] = useState(270);
  const dragRef = useRef<{ startX: number; startW: number } | null>(null);
  const isDragging = useRef(false);
  const [dragging, setDragging] = useState(false);

  const onDown = (e: React.PointerEvent) => {
    e.preventDefault();
    dragRef.current = { startX: e.clientX, startW: panelW };
    isDragging.current = false;
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    setDragging(true);
  };
  const onMove = (e: React.PointerEvent) => {
    if (!dragRef.current) return;
    const dx = e.clientX - dragRef.current.startX;
    if (Math.abs(dx) > 2) isDragging.current = true;
    setPanelW(Math.max(180, Math.min(500, dragRef.current.startW - dx)));
  };
  const onUp = () => { dragRef.current = null; setDragging(false); };

  return (
    <div style={{ display: "flex", minHeight: 0, overflow: "hidden", flex: 1 }}>
      <div style={{ flex: 1, minWidth: 0, overflow: "hidden", position: "relative" }}>{left}</div>
      <div
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={onUp}
        style={{
          width: 5, cursor: "col-resize", flexShrink: 0, zIndex: 10,
          background: dragging ? "var(--accent)" : "rgba(255,255,255,0.06)",
          transition: dragging ? "none" : "background 150ms",
        }}
      />
      <div style={{ width: panelW, flexShrink: 0, minWidth: 180, maxWidth: 500, overflow: "hidden", background: "var(--bg-2)", display: "flex", flexDirection: "column" }}>
        {right}
      </div>
    </div>
  );
}

// ── WorldMap ──
function WorldMap({
  state, agents, locations, adj, pos, agentPositions, selectedAgentId, onSelectAgent,
}: {
  state: WorldState; agents: AgentState[]; locations: LocationData[];
  adj: Record<string, string[]>; pos: Map<string, { x: number; y: number; w: number; h: number }>;
  agentPositions: Map<string, { cx: number; cy: number }>;
  selectedAgentId: string | null; onSelectAgent: (id: string | null) => void;
}) {
  const [drag, setDrag] = useState({ x: 0, y: 0 });
  const [scale, setScale] = useState(1);
  const dragStart = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const isDragging = useRef(false);

  return (
    <div style={{ position: "relative", width: "100%", height: "100%", overflow: "hidden", background: "var(--bg)", cursor: dragStart.current ? "grabbing" : "grab" }}
      onMouseDown={(e) => { if (e.button !== 0) return; dragStart.current = { x: e.clientX, y: e.clientY, ox: drag.x, oy: drag.y }; isDragging.current = false; }}
      onMouseMove={(e) => { if (!dragStart.current) return; const dx = e.clientX - dragStart.current.x, dy = e.clientY - dragStart.current.y; if (Math.abs(dx) > 3 || Math.abs(dy) > 3) isDragging.current = true; setDrag({ x: dragStart.current.ox + dx, y: dragStart.current.oy + dy }); }}
      onMouseUp={() => { dragStart.current = null; }}
      onMouseLeave={() => { dragStart.current = null; }}
      onWheel={(e) => { e.preventDefault(); setScale((s) => Math.min(2.5, Math.max(0.4, s + (e.deltaY > 0 ? -0.1 : 0.1)))); }}>
      {state.imageUrl && <img src={state.imageUrl} alt="map" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", opacity: 0.45, pointerEvents: "none" }} />}
      <div style={{ position: "absolute", inset: 0, transform: `translate(${drag.x}px, ${drag.y}px) scale(${scale})`, transformOrigin: "center center", transition: dragStart.current ? "none" : "transform 100ms ease-out" }}>
        <svg viewBox="0 0 100 100" preserveAspectRatio="xMidYMid meet" style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}>
          {Object.entries(adj).map(([fromId, toIds]) => { const f = pos.get(fromId); if (!f) return null; return (Array.isArray(toIds) ? toIds : []).map((toId: string) => { const t = pos.get(toId); if (!t) return null; return <line key={`${fromId}-${toId}`} x1={f.x + f.w / 2} y1={f.y + f.h / 2} x2={t.x + t.w / 2} y2={t.y + t.h / 2} stroke="rgba(100,116,139,0.2)" strokeWidth={0.5} strokeDasharray="1.5 2" />; }); })}
          {locations.map((loc) => { const p = pos.get(loc.id); if (!p) return null; const c = LOC_COLORS[loc.type || "default"] || LOC_COLORS.default; return <g key={loc.id}><rect x={p.x} y={p.y} width={p.w} height={p.h} rx={2.5} fill={`${c}14`} stroke={c} strokeWidth={0.7} /><text x={p.x + p.w / 2} y={p.y - 2} textAnchor="middle" fontSize={3.2} fill="#cbd5e1" fontWeight="700" style={{ textShadow: "0 0 4px rgba(0,0,0,0.8)" }}>{loc.name}</text></g>; })}
        </svg>
        {agents.map((a) => { const ap = agentPositions.get(a.agentId); if (!ap) return null; const isBusy = !!a.currentAction; const ec = emotionColor(a.emotionValence); const isSel = a.agentId === selectedAgentId; return (
          <motion.div key={a.agentId} animate={{ left: `${ap.cx}%`, top: `${ap.cy}%` }} transition={{ duration: 0.4, ease: "easeInOut" }} onClick={(e) => { if (isDragging.current) return; e.stopPropagation(); onSelectAgent(a.agentId === selectedAgentId ? null : a.agentId); }} style={{ position: "absolute", transform: "translate(-50%, -50%)", cursor: "pointer", zIndex: isSel ? 5 : 3, display: "flex", flexDirection: "column", alignItems: "center" }}>
            <motion.div animate={isBusy ? { rotate: [-2, 2, -2] } : { y: [0, -1, 0] }} transition={{ duration: isBusy ? 0.3 : 2.4, repeat: Infinity, ease: "easeInOut" }} style={{ width: 24, height: 24, borderRadius: "50%", background: isSel ? "rgba(255,255,255,0.15)" : "rgba(0,0,0,0.5)", border: `2px solid ${isSel ? "var(--accent)" : ec}`, display: "flex", alignItems: "center", justifyContent: "center", boxShadow: isSel ? "0 0 8px rgba(59,130,246,0.3)" : "0 0 4px rgba(0,0,0,0.4)" }}><span style={{ width: 10, height: 10, borderRadius: "50%", background: ec, boxShadow: `0 0 4px ${ec}88` }} /></motion.div>
            <span style={{ marginTop: 3, fontSize: 9, fontWeight: 600, color: isSel ? "var(--accent)" : "#e2e8f0", whiteSpace: "nowrap", maxWidth: 70, overflow: "hidden", textOverflow: "ellipsis", textAlign: "center", textShadow: "0 1px 3px rgba(0,0,0,0.9)", lineHeight: 1.2 }}>{a.role || a.name || a.agentId.slice(0, 6)}</span>
        </motion.div>); })}
      </div>
      <div style={{ position: "absolute", top: 8, left: 8, display: "flex", gap: 6, alignItems: "center", pointerEvents: "none" }}>
        <div style={{ background: "rgba(0,0,0,0.6)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 6, padding: "3px 8px", fontSize: 11, color: "var(--ink)", fontFamily: "monospace" }}>D{state.gameDay} · T{state.gameTick}</div>
        {state.status === "running" && <span style={{ fontSize: 10, color: "#22c55e", fontWeight: 700 }}>● LIVE</span>}
      </div>
      <div style={{ position: "absolute", top: 8, right: 8, background: "rgba(0,0,0,0.6)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 6, padding: "3px 8px", fontSize: 9, color: "var(--muted)", pointerEvents: "none" }}>拖拽平移 · 滚轮缩放 ({Math.round(scale * 100)}%)</div>
      {!state.imageUrl && locations.length === 0 && <div style={{ position: "absolute", bottom: 8, left: "50%", transform: "translateX(-50%)", padding: "3px 10px", background: "rgba(0,0,0,0.6)", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 6, fontSize: 10, color: "var(--muted)" }}>Map image generating...</div>}
    </div>
  );
}

// ── main ──
export function WorldViewPanel({ worldId, workspaceId }: { worldId: string; workspaceId?: string }) {
  const [state, setState] = useState<WorldState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const esRef = useRef<EventSource | null>(null);

  const fetchState = useCallback(async () => {
    try {
      const res = await fetch(`/api/world/state?worldId=${encodeURIComponent(worldId)}&workspaceId=${encodeURIComponent(workspaceId || "")}`);
      if (!res.ok) throw new Error(`${res.status}`);
      const data: WorldState = await res.json();
      if (data.ok) { setState(data); setError(null); } else setError((data as any).error || "Unknown error");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setLoading(false); }
  }, [worldId, workspaceId]);

  useEffect(() => { fetchState(); }, [fetchState]);
  useEffect(() => { esRef.current?.close(); const es = new EventSource(`/api/world/stream?worldId=${encodeURIComponent(worldId)}`); esRef.current = es; es.onmessage = () => { fetchState(); }; es.onerror = () => {}; return () => { es.close(); }; }, [worldId, fetchState]);

  const locations = useMemo(() => state?.worldConfig?.locations ?? [], [state]);
  const adj = useMemo(() => state?.worldConfig?.adjacencies ?? {}, [state]);
  const pos = useMemo(() => computePositions(locations), [locations]);
  const agents = useMemo(() => state?.agents ?? [], [state]);
  const recentEvents = useMemo(() => state?.recentEvents ?? [], [state]);
  const selected = useMemo(() => agents.find((a) => a.agentId === selectedAgentId) ?? null, [agents, selectedAgentId]);

  const agentPositions = useMemo(() => {
    const byLoc = new Map<string, AgentState[]>();
    for (const a of agents) { const loc = a.location || "main_area"; if (!byLoc.has(loc)) byLoc.set(loc, []); byLoc.get(loc)!.push(a); }
    const result = new Map<string, { cx: number; cy: number }>();
    for (const [loc, list] of byLoc) { const p = pos.get(loc) ?? { x: 40, y: 40, w: 20, h: 20 }; const ccx = p.x + p.w / 2, ccy = p.y + p.h / 2; list.forEach((a, i) => { const n = list.length; const ang = n === 1 ? 0 : (i / n) * Math.PI * 2; result.set(a.agentId, { cx: ccx + Math.cos(ang) * 6, cy: ccy + Math.sin(ang) * 6 }); }); }
    return result;
  }, [agents, pos]);

  function eventText(ev: WorldEvent): string {
    const actorName = agents.find((a) => a.agentId === ev.actorId)?.role || (ev.actorId || "").slice(0, 8);
    const targetName = agents.find((a) => a.agentId === ev.targetId)?.role || (ev.targetId || "").slice(0, 8);
    const t = ev.type; const d = ev.data || {};
    if (t === "movement") return `${actorName} → ${d.to || ev.location || "?"}`;
    if (t === "dialogue") return `${actorName} → ${targetName}: ${(d.content || "").slice(0, 30)}`;
    if (t === "action_start") {
      if (d.actionType === "talk_to") return `${actorName} 找 ${targetName} 聊天`;
      if (d.actionType === "interact_object") return `${actorName} 使用 ${d.objectName || "?"}`;
      if (d.actionType === "world_action") return `${actorName}: ${d.interactionName || "?"}`;
      if (d.actionType === "idle") return `${actorName} 休息`;
      if (d.actionType === "move_to") return `${actorName} → ${d.to || "?"}`;
      return `${actorName} 开始行动`;
    }
    if (t === "emotion_shift") return `${actorName} 情绪: ${d.label || "变化"}`;
    if (t === "memory_formed") return `${actorName} 形成记忆`;
    if (t === "relationship_change") return `${actorName} ↔ ${targetName} 关系变化`;
    return `${actorName}: ${t}`;
  }

  if (loading) return <div style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--muted)", fontSize: 13 }}>Loading world...</div>;
  if (error || !state) return <div style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--red)", fontSize: 13 }}>{error || "No world data"}</div>;

  const panelContent = (
    <>
      <div style={{ padding: "6px 10px", borderBottom: "1px solid var(--border)", fontSize: 10, color: "var(--muted)", fontWeight: 700, textTransform: "uppercase", letterSpacing: 0.5, flexShrink: 0 }}>Agents ({agents.length})</div>
      <div style={{ flex: selected ? "0 0 auto" : "1 1 auto", maxHeight: selected ? 140 : undefined, overflow: "auto", padding: "4px 6px" }}>
        {agents.length === 0 ? <div style={{ fontSize: 11, color: "var(--muted)", padding: 12, textAlign: "center" }}>No agents</div> :
          agents.map((a) => { const ec = emotionColor(a.emotionValence); const emo = emotionLabel(a.emotionValence, a.emotionArousal); const loc = locations.find((l) => l.id === a.location); const isSel = a.agentId === selectedAgentId; return (
            <button key={a.agentId} onClick={() => setSelectedAgentId(isSel ? null : a.agentId)} style={{ width: "100%", textAlign: "left", padding: "5px 8px", marginBottom: 1, background: isSel ? "var(--accent-soft)" : "transparent", border: isSel ? "1px solid var(--accent)" : "1px solid transparent", borderRadius: 4, cursor: "pointer", display: "flex", alignItems: "center", gap: 7, fontFamily: "inherit" }}>
              <span style={{ width: 7, height: 7, borderRadius: "50%", flexShrink: 0, background: ec }} />
              <span style={{ flex: 1, minWidth: 0 }}><span style={{ display: "block", fontSize: 11, color: "var(--ink)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{a.role || a.name || a.agentId.slice(0, 8)}</span>
              <span style={{ fontSize: 9, color: "var(--muted)" }}>{emo} · {loc?.name || a.location}{a.currentAction ? ` · ${actionLabel(a)}` : ""}</span></span>
            </button>);
          })}
      </div>
      <AnimatePresence mode="wait">
        {selected && (
          <motion.div key={selected.agentId} initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} style={{ borderTop: "1px solid var(--border)", overflow: "auto", flexShrink: 0 }}>
            <div style={{ padding: "8px 10px" }}>
              <span style={{ fontSize: 12, fontWeight: 700, color: "var(--ink)" }}>{selected.role || selected.agentId.slice(0, 10)}</span>
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 4, marginBottom: 8 }}>
                <span style={{ fontSize: 11, fontWeight: 700, color: emotionColor(selected.emotionValence) }}>{emotionLabel(selected.emotionValence, selected.emotionArousal)}</span>
                <span style={{ fontSize: 10, color: "var(--muted)" }}>V{selected.emotionValence.toFixed(1)} A{selected.emotionArousal.toFixed(1)}</span>
              </div>
              <div style={{ fontSize: 11, color: "var(--ink-2)", marginBottom: 2 }}>{actionLabel(selected)}</div>
              {selected.currentActionTarget && <div className="mono" style={{ fontSize: 9, color: "var(--muted)", marginBottom: 8 }}>Target: {selected.currentActionTarget.slice(0, 16)}</div>}
              <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 8 }}>{String.fromCodePoint(0x1f4cd)} {locations.find((l) => l.id === selected.location)?.name || selected.location}</div>
              <div style={{ marginBottom: 4 }}><div style={{ fontSize: 9, color: "var(--muted)", marginBottom: 4, textTransform: "uppercase", letterSpacing: 0.5 }}>Needs</div>
                <NeedBar label="好奇" value={selected.curiosity} color="#38bdf8" />
                <NeedBar label="能量" value={selected.energy} color="#22c55e" />
                <NeedBar label="饱腹" value={selected.hunger} color="#f59e0b" />
                <NeedBar label="社交" value={selected.social} color="#8b5cf6" />
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );

  return (
    <div style={{ height: "100%", display: "flex", flexDirection: "column", overflow: "hidden", background: "var(--bg)" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "6px 10px", borderBottom: "1px solid var(--border)", background: "var(--bg-2)", flexShrink: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>{worldId.slice(0, 8)}</span>
          <span style={{ fontSize: 11, color: "var(--ink)", fontWeight: 600 }}>Day {state.gameDay} · Tick {state.gameTick}</span>
          {state.status === "running" && <span style={{ fontSize: 10, color: "#22c55e", fontWeight: 700 }}>● LIVE</span>}
        </div>
        <span style={{ fontSize: 10, color: "var(--muted)" }}>{locations.length} locations · {agents.length} agents</span>
      </div>
      <ResizableBody
        left={<WorldMap state={state} agents={agents} locations={locations} adj={adj} pos={pos} agentPositions={agentPositions} selectedAgentId={selectedAgentId} onSelectAgent={setSelectedAgentId} />}
        right={panelContent}
      />
      <div style={{ borderTop: "1px solid var(--border)", maxHeight: 100, overflow: "auto", padding: "4px 10px", background: "var(--bg-2)", flexShrink: 0 }}>
        <div style={{ fontSize: 9, color: "var(--muted)", fontWeight: 700, textTransform: "uppercase", letterSpacing: 0.5, marginBottom: 4, position: "sticky", top: 0, background: "var(--bg-2)", padding: "2px 0", zIndex: 1 }}>Events ({recentEvents.length})</div>
        {recentEvents.length === 0 ? <div style={{ fontSize: 10, color: "var(--muted)", padding: "2px 0" }}>No events yet</div> :
          recentEvents.slice(-15).reverse().map((ev) => <div key={ev.id} style={{ fontSize: 10, color: "var(--ink-2)", marginBottom: 2, lineHeight: 1.4 }}><span style={{ color: "var(--muted)" }}>D{ev.gameDay}T{ev.gameTick}</span> {eventText(ev)}</div>)}
      </div>
    </div>
  );
}
