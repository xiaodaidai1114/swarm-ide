"use client";

import { useMemo, useState, useEffect, useRef } from "react";
import { motion, AnimatePresence } from "framer-motion";
import type { WorldEvent } from "./types";
import { eventKind, isKeyEvent } from "./types";

type FilterKey = "all" | "对话" | "推理" | "移动" | "行动" | "系统" | "错误";

const FILTERS: FilterKey[] = ["all", "对话", "推理", "移动", "行动", "系统", "错误"];

function matchFilter(ev: WorldEvent, f: FilterKey): boolean {
  if (f === "all") return true;
  return eventKind(ev.type).label === f;
}

function EventRow({ ev }: { ev: WorldEvent }) {
  const key = isKeyEvent(ev.type);
  const { label, color } = eventKind(ev.type);
  const [flash, setFlash] = useState(key);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    if (key) {
      setFlash(true);
      timer.current = window.setTimeout(() => setFlash(false), 3000);
    }
    return () => { if (timer.current) clearTimeout(timer.current); };
  }, [ev.id, key]);

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 8 }}
      animate={{
        opacity: 1, x: 0,
        background: flash ? `${color}1a` : "var(--panel)",
      }}
      style={{
        padding: "6px 8px",
        border: "1px solid var(--border)",
        borderLeft: `1px solid ${color}`,
        borderRadius: 6,
        fontSize: 11,
        marginBottom: 4,
        fontFamily: "monospace",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 2 }}>
        <span style={{ color, fontWeight: 700, fontSize: 10 }}>{label}</span>
        {typeof ev.gameTick === "number" && (
          <span style={{ color: "var(--muted)", fontSize: 10 }}>t{ev.gameTick}</span>
        )}
        {ev.actorId && (
          <span style={{ color: "var(--ink-2)", fontSize: 10, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {String(ev.actorId).slice(0, 8)}
          </span>
        )}
      </div>
      <div style={{ color: "var(--ink)", lineHeight: 1.4, wordBreak: "break-word" }}>
        {ev.data?.description || ev.data?.reason || ev.data?.to || ev.type}
      </div>
    </motion.div>
  );
}

export function EventFeed({
  events,
  tick,
  agentCount,
  totalTokens,
  avgLatency,
}: {
  events: WorldEvent[];
  tick: number;
  agentCount: number;
  totalTokens: number;
  avgLatency?: number;
}) {
  const [filter, setFilter] = useState<FilterKey>("all");

  // 关键事件置顶
  const sorted = useMemo(() => {
    const filtered = events.filter((e) => e && matchFilter(e, filter));
    return [...filtered].sort((a, b) => {
      const ka = isKeyEvent(a.type) ? 1 : 0;
      const kb = isKeyEvent(b.type) ? 1 : 0;
      if (ka !== kb) return kb - ka;
      // 同级按 tick 降序(新在前)
      return (b.gameTick ?? 0) - (a.gameTick ?? 0);
    }).slice(0, 60);
  }, [events, filter]);

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {/* 控制条(留给 page 放全局控制, 这里只放过滤) */}
      <div style={{ padding: "8px 10px", borderBottom: "1px solid var(--border)" }}>
        <div style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: 0.5 }}>
          事件流
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
          {FILTERS.map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              style={{
                padding: "2px 8px", fontSize: 10, cursor: "pointer",
                border: `1px solid ${filter === f ? "var(--accent)" : "var(--border)"}`,
                background: filter === f ? "var(--accent-soft)" : "transparent",
                color: filter === f ? "var(--accent)" : "var(--muted)",
                borderRadius: 999,
              }}
            >
              {f === "all" ? "全部" : f}
            </button>
          ))}
        </div>
      </div>

      {/* 事件列表 */}
      <div style={{ flex: 1, minHeight: 0, overflow: "auto", padding: "8px 10px" }}>
        {sorted.length === 0 ? (
          <div style={{ color: "var(--muted)", fontSize: 12, padding: 12, textAlign: "center" }}>
            暂无事件
          </div>
        ) : (
          <AnimatePresence initial={false}>
            {sorted.map((ev) => (
              <EventRow key={ev.id} ev={ev} />
            ))}
          </AnimatePresence>
        )}
      </div>

      {/* 迷你统计 */}
      <div style={{
        borderTop: "1px solid var(--border)", padding: "8px 10px",
        background: "var(--panel-2)", display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6,
      }}>
        <Stat label="TICK" value={String(tick)} />
        <Stat label="存活" value={String(agentCount)} />
        <Stat label="TOKEN" value={totalTokens > 0 ? totalTokens.toLocaleString() : "—"} />
        <Stat label="延迟" value={avgLatency ? `${avgLatency}ms` : "—"} />
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div style={{ fontSize: 9, color: "var(--muted)", letterSpacing: 0.5 }}>{label}</div>
      <div style={{ fontSize: 13, fontWeight: 700, color: "var(--ink)", fontFamily: "monospace" }}>{value}</div>
    </div>
  );
}
