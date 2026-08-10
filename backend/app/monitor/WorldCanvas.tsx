"use client";

import { useMemo, useRef, useState, useEffect } from "react";
import { motion } from "framer-motion";
import type { WorldState, LocationData, MonitorAgent } from "./types";
import { healthColor } from "./types";

// 地点布局: main_area 居中, 其余环形分布. 返回百分比坐标(0-100).
function computeLocations(locations: LocationData[]): Map<string, { x: number; y: number; w: number; h: number }> {
  const m = new Map<string, { x: number; y: number; w: number; h: number }>();
  if (!locations?.length) return m;
  const mainIdx = locations.findIndex((l) => l.type === "main_area" || l.id === "main_area");
  const main = mainIdx >= 0 ? locations[mainIdx] : locations[0];
  const others = locations.filter((l) => l.id !== main.id);
  m.set(main.id, { x: 28, y: 28, w: 44, h: 44 });
  const radius = 36, cx = 50, cy = 50;
  others.forEach((loc, i) => {
    const a = (i / Math.max(1, others.length)) * Math.PI * 2 - Math.PI / 2;
    const size = Math.max(16, Math.min(24, 32 - others.length * 2));
    m.set(loc.id, {
      x: Math.max(2, Math.min(98 - size, cx + Math.cos(a) * radius - size / 2)),
      y: Math.max(2, Math.min(98 - size, cy + Math.sin(a) * radius - size / 2)),
      w: size, h: size,
    });
  });
  return m;
}

const LOC_COLOR: Record<string, string> = {
  main_area: "#3b82f6", room: "#8b5cf6", building: "#8b5cf6", outdoor: "#22c55e", default: "#64748b",
};

function Sprite({
  agent, cx, cy, selected, busy, onSelect,
}: {
  agent: MonitorAgent; cx: number; cy: number; selected: boolean; busy: boolean; onSelect: () => void;
}) {
  const hc = healthColor(agent.status);
  return (
    <motion.div
      animate={{ left: `${cx}%`, top: `${cy}%` }}
      transition={{ duration: 0.4, ease: "easeInOut" }}
      onClick={(e) => { e.stopPropagation(); onSelect(); }}
      style={{ position: "absolute", transform: "translate(-50%, -50%)", cursor: "pointer", zIndex: selected ? 5 : 3 }}
    >
      <motion.div
        animate={busy ? { rotate: [-2, 2, -2] } : { y: [0, -1.5, 0] }}
        transition={{ duration: busy ? 0.3 : 2.4, repeat: Infinity, ease: "easeInOut" }}
        style={{
          width: 26, height: 26, borderRadius: "50%",
          background: "radial-gradient(circle at 30% 25%, var(--panel-2), var(--bg))",
          border: `1px solid ${selected ? "var(--accent)" : hc}`,
          display: "flex", alignItems: "center", justifyContent: "center",
        }}
      >
        <span style={{ width: 10, height: 10, borderRadius: "50%", background: hc, display: "inline-block" }} />
      </motion.div>
    </motion.div>
  );
}

export function WorldCanvas({
  world, agents, selectedAgentId, onSelectAgent,
}: {
  world: WorldState | null;
  agents: MonitorAgent[];
  selectedAgentId: string | null;
  onSelectAgent: (id: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [drag, setDrag] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const dragStart = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const [scale, setScale] = useState(1);

  const locations = world?.worldConfig?.locations ?? [];
  const adj = world?.worldConfig?.adjacencies ?? {};
  const pos = useMemo(() => computeLocations(locations), [locations]);

  // 按 location 聚合 agent, 计算每个 agent 在 location 内的偏移(避免重叠)
  const agentPositions = useMemo(() => {
    const byLoc = new Map<string, MonitorAgent[]>();
    for (const a of agents) {
      const loc = a.world?.location || "main_area";
      if (!byLoc.has(loc)) byLoc.set(loc, []);
      byLoc.get(loc)!.push(a);
    }
    const result = new Map<string, { cx: number; cy: number }>();
    for (const [loc, list] of byLoc) {
      const p = pos.get(loc) ?? { x: 40, y: 40, w: 20, h: 20 };
      const ccx = p.x + p.w / 2, ccy = p.y + p.h / 2;
      list.forEach((a, i) => {
        // 圆形排列偏移
        const n = list.length;
        if (n === 1) {
          result.set(a.id, { cx: ccx, cy: ccy });
        } else {
          const ang = (i / n) * Math.PI * 2;
          result.set(a.id, { cx: ccx + Math.cos(ang) * 5, cy: ccy + Math.sin(ang) * 5 });
        }
      });
    }
    return result;
  }, [agents, pos]);

  // 滚轮缩放
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      setScale((s) => Math.min(2, Math.max(0.6, s + (e.deltaY > 0 ? -0.1 : 0.1))));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  return (
    <div
      ref={containerRef}
      style={{
        position: "relative", width: "100%", height: "100%",
        background: world?.imageUrl
          ? undefined
          : "radial-gradient(circle at 20% 20%, rgba(59,130,246,0.10), transparent 50%), radial-gradient(circle at 80% 70%, rgba(139,92,246,0.08), transparent 50%), var(--bg)",
        overflow: "hidden",
        cursor: dragStart.current ? "grabbing" : "grab",
      }}
      onMouseDown={(e) => {
        if (e.button !== 0) return;
        dragStart.current = { x: e.clientX, y: e.clientY, ox: drag.x, oy: drag.y };
        setDrag(drag);
      }}
      onMouseMove={(e) => {
        if (!dragStart.current) return;
        setDrag({
          x: dragStart.current.ox + (e.clientX - dragStart.current.x),
          y: dragStart.current.oy + (e.clientY - dragStart.current.y),
        });
      }}
      onMouseUp={() => { dragStart.current = null; }}
      onMouseLeave={() => { dragStart.current = null; }}
    >
      {/* 背景图(生成的地图) */}
      {world?.imageUrl && (
        <img
          src={world.imageUrl}
          alt="map"
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", opacity: 0.85 }}
        />
      )}

      {/* 可拖拽/缩放层 */}
      <div style={{
        position: "absolute", inset: 0,
        transform: `translate(${drag.x}px, ${drag.y}px) scale(${scale})`,
        transformOrigin: "center center",
        transition: dragStart.current ? "none" : "transform 120ms ease-out",
      }}>
        {/* SVG: 地点 + 连线 */}
        <svg viewBox="0 0 100 100" preserveAspectRatio="xMidYMid meet" style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}>
          {Object.entries(adj).map(([fromId, toIds]) => {
            const f = pos.get(fromId); if (!f) return null;
            return (toIds || []).map((toId) => {
              const t = pos.get(toId); if (!t) return null;
              return (
                <line key={`${fromId}-${toId}`} x1={f.x + f.w / 2} y1={f.y + f.h / 2} x2={t.x + t.w / 2} y2={t.y + t.h / 2}
                  stroke="rgba(99,102,241,0.25)" strokeWidth={0.4} strokeDasharray="1 1.5" />
              );
            });
          })}
          {locations.map((loc) => {
            const p = pos.get(loc.id); if (!p) return null;
            const c = LOC_COLOR[loc.type || "default"] || LOC_COLOR.default;
            return (
              <g key={loc.id}>
                <rect x={p.x} y={p.y} width={p.w} height={p.h} rx={2}
                  fill={`${c}22`} stroke={c} strokeWidth={0.5} />
                <text x={p.x + p.w / 2} y={p.y - 1.5} textAnchor="middle" fontSize={3} fill="#cbd5e1" fontWeight="700">
                  {loc.name}
                </text>
              </g>
            );
          })}
        </svg>

        {/* 精灵层(绝对定位 div, 位置插值) */}
        {agents.map((a) => {
          const ap = agentPositions.get(a.id);
          if (!ap) return null;
          return (
            <Sprite
              key={a.id}
              agent={a}
              cx={ap.cx}
              cy={ap.cy}
              selected={a.id === selectedAgentId}
              busy={a.status === "BUSY"}
              onSelect={() => onSelectAgent(a.id)}
            />
          );
        })}
      </div>

      {/* HUD */}
      <div style={{ position: "absolute", top: 8, left: 8, display: "flex", gap: 6, alignItems: "center" }}>
        <div style={{
          background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 6,
          padding: "3px 8px", fontSize: 11, color: "var(--ink)", fontFamily: "monospace",
        }}>
          Day {world?.gameDay ?? "-"} · Tick {world?.gameTick ?? "-"}
        </div>
        {world?.status === "running" && (
          <div style={{ fontSize: 10, color: "var(--green)", fontWeight: 700 }}>● LIVE</div>
        )}
      </div>
      <div style={{
        position: "absolute", top: 8, right: 8,
        background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 6,
        padding: "3px 8px", fontSize: 10, color: "var(--muted)",
      }}>
        拖拽平移 · Ctrl/⌘滚轮缩放
      </div>
      {!world?.imageUrl && (
        <div style={{
          position: "absolute", bottom: 8, left: "50%", transform: "translateX(-50%)",
          background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 6,
          padding: "3px 10px", fontSize: 10, color: "var(--muted)",
        }}>
          正在生成地图美术…
        </div>
      )}
    </div>
  );
}
