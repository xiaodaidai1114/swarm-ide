"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import type { MonitorAgent, WorldEvent } from "./types";
import { healthColor, eventKind } from "./types";

export type ThoughtData = {
  reasoning?: string;
  content?: string;
  toolCalls?: string[];
};

function Timeline({ events }: { events: WorldEvent[] }) {
  if (events.length === 0) {
    return <div style={{ color: "var(--muted)", fontSize: 11, padding: "4px 0" }}>暂无行为记录</div>;
  }
  return (
    <div style={{ display: "flex", gap: 6, overflowX: "auto", paddingBottom: 4 }}>
      {events.map((ev) => {
        const { label, color } = eventKind(ev.type);
        return (
          <div key={ev.id} style={{
            flexShrink: 0, padding: "4px 8px", background: "var(--panel-2)",
            border: `1px solid var(--border)`, borderLeft: `1px solid ${color}`,
            borderRadius: 6, minWidth: 90, maxWidth: 140,
          }}>
            <div style={{ fontSize: 9, color, fontWeight: 700 }}>{label}</div>
            <div style={{ fontSize: 10, color: "var(--ink-2)", marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {ev.data?.description || ev.data?.to || ev.type}
            </div>
            {typeof ev.gameTick === "number" && (
              <div style={{ fontSize: 9, color: "var(--muted)", marginTop: 2 }}>t{ev.gameTick}</div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function AgentDetail({
  agent, thoughts, agentEvents,
}: {
  agent: MonitorAgent | null;
  thoughts?: ThoughtData;
  agentEvents: WorldEvent[];
}) {
  const [open, setOpen] = useState(true);
  if (!agent) {
    return (
      <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%", color: "var(--muted)", fontSize: 13 }}>
        选择一个 Agent 查看详情
      </div>
    );
  }

  const hc = healthColor(agent.status);
  const thinking = agent.status === "BUSY";
  const loc = agent.world?.location || "—";

  return (
    <div style={{ height: "100%", overflow: "auto", padding: 12 }}>
      {/* 头部 */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <div style={{
          width: 40, height: 40, borderRadius: "50%",
          background: "radial-gradient(circle at 30% 25%, var(--panel-2), var(--bg))",
          border: `1px solid ${hc}`,
          
          position: "relative", flexShrink: 0,
        }}>
          {thinking && (
            <motion.div
              animate={{ scale: [1, 1.3, 1], opacity: [0.6, 0, 0.6] }}
              transition={{ duration: 1.5, repeat: Infinity }}
              style={{ position: "absolute", inset: -4, borderRadius: "50%", border: `1px solid ${hc}` }}
            />
          )}
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: 700, fontSize: 14, color: "var(--ink)" }}>{agent.role}</div>
          <div style={{ fontSize: 11, color: hc }}>{agent.status} · @{loc}</div>
        </div>
        {/* token/延迟(占位, 待 P1 后端补真实值) */}
        <div style={{ textAlign: "right" }}>
          <div style={{ fontSize: 9, color: "var(--muted)" }}>本轮 TOKEN</div>
          <div style={{ fontSize: 13, fontWeight: 700, color: "var(--ink)", fontFamily: "monospace" }}>—</div>
        </div>
      </div>

      {/* ReAct 折叠 */}
      <div style={{ border: "1px solid var(--border)", borderRadius: 8, overflow: "hidden", marginBottom: 12 }}>
        <button
          onClick={() => setOpen((o) => !o)}
          style={{
            width: "100%", padding: "8px 12px", cursor: "pointer",
            background: "var(--panel-2)", border: "none", borderBottom: open ? "1px solid var(--border)" : "none",
            display: "flex", alignItems: "center", justifyContent: "space-between",
            color: "var(--ink)", fontSize: 12, fontWeight: 600, textAlign: "left",
          }}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {thinking && (
              <motion.span
                animate={{ opacity: [0.3, 1, 0.3] }}
                transition={{ duration: 1.2, repeat: Infinity }}
                style={{ width: 8, height: 8, borderRadius: "50%", background: hc, display: "inline-block" }}
              />
            )}
            思维链 · ReAct
          </span>
          <span style={{ color: "var(--muted)" }}>{open ? "▾" : "▸"}</span>
        </button>
        <AnimatePresence initial={false}>
          {open && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              style={{ overflow: "hidden" }}
            >
              <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                <ReActStep label="Observation" color="#38bdf8"
                  text={`位于 ${loc}${agent.world?.currentAction ? `，正在${agent.world.currentAction}` : "，待命"}`} />
                <ReActStep label="Thought" color="#f59e0b"
                  text={thoughts?.reasoning || "（暂无推理输出）"} />
                <ReActStep label="Action" color="#22c55e"
                  text={thoughts?.content || agent.world?.currentAction || "（暂无动作）"} />
                {thoughts?.toolCalls && thoughts.toolCalls.length > 0 && (
                  <ReActStep label="Tool" color="#a855f7"
                    text={thoughts.toolCalls.join(", ")} />
                )}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      {/* 持有物品(占位) */}
      <div style={{ marginBottom: 12 }}>
        <div style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: 0.5 }}>
          持有物品
        </div>
        <div style={{ fontSize: 12, color: "var(--muted)", padding: "8px 10px", background: "var(--panel)", border: "1px solid var(--border)", borderRadius: 6 }}>
          —（物品系统待后端接入）
        </div>
      </div>

      {/* 行为时间轴 */}
      <div>
        <div style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: 0.5 }}>
          近期行为
        </div>
        <Timeline events={agentEvents} />
      </div>
    </div>
  );
}

function ReActStep({ label, color, text }: { label: string; color: string; text: string }) {
  return (
    <div style={{ display: "flex", gap: 8 }}>
      <span style={{
        flexShrink: 0, fontSize: 10, fontWeight: 700, color, paddingTop: 2, minWidth: 64,
      }}>{label}</span>
      <span style={{ fontSize: 12, color: "var(--ink-2)", lineHeight: 1.5, wordBreak: "break-word" }}>{text}</span>
    </div>
  );
}
