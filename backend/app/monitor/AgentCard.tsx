"use client";

import { motion } from "framer-motion";
import type { MonitorAgent } from "./types";
import { healthColor, staminaColor } from "./types";

// 复用 /im 的像素立绘(按 role 映射 PNG, 无匹配用 default)
function RoleSprite({ role, size = 40, busy = false }: { role: string; size?: number; busy?: boolean }) {
  const known = ["human", "assistant", "coder", "productmanager"];
  const name = known.includes(role) ? role : "default";
  return (
    <motion.img
      src={`/agent-sprites/${name}.png`}
      width={size}
      height={size}
      animate={busy ? { rotate: [-2, 2, -2] } : { y: [0, -1.5, 0] }}
      transition={{ duration: busy ? 0.3 : 2.4, repeat: Infinity, ease: "easeInOut" }}
      style={{ imageRendering: "auto", objectFit: "cover", pointerEvents: "none", userSelect: "none" }}
      draggable={false}
    />
  );
}

export function AgentCard({
  agent,
  selected,
  index,
  onSelect,
  viewMode,
}: {
  agent: MonitorAgent;
  selected: boolean;
  index?: number;
  onSelect: () => void;
  viewMode: "grid" | "list";
}) {
  const status = agent.status;
  const hc = healthColor(status);
  const curiosity = agent.world?.curiosity ?? 100;
  const sc = staminaColor(curiosity);
  const action = agent.world?.currentAction;
  const busy = status === "BUSY";

  if (viewMode === "list") {
    return (
      <motion.div
        layout
        role="button"
        tabIndex={0}
        onClick={onSelect}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(); } }}
        style={{
          display: "flex", alignItems: "center", gap: 10,
          padding: "8px 10px", cursor: "pointer",
          background: selected ? "var(--accent-soft)" : "var(--panel)",
          border: `1px solid ${selected ? "var(--accent)" : "var(--border)"}`,
          borderLeft: `3px solid ${hc}`,
          borderRadius: 8,
        }}
      >
        <div style={{ width: 36, height: 36, borderRadius: "50%", overflow: "hidden", background: "var(--panel-2)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
          <RoleSprite role={agent.role} size={32} busy={busy} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 600, fontSize: 13, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {agent.role}
          </div>
          <div style={{ fontSize: 11, color: "var(--muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {action || status}
          </div>
        </div>
        {/* 迷你体力条 */}
        <div style={{ width: 36, height: 4, background: "var(--border)", borderRadius: 2, overflow: "hidden", flexShrink: 0 }}>
          <div style={{ width: `${curiosity}%`, height: "100%", background: sc }} />
        </div>
      </motion.div>
    );
  }

  // grid 卡片
  return (
    <motion.div
      layout
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(); } }}
      whileHover={{ y: -2 }}
      style={{
        position: "relative",
        padding: 12,
        cursor: "pointer",
        background: selected ? "var(--accent-soft)" : "var(--panel)",
        border: `1px solid ${selected ? "var(--accent)" : "var(--border)"}`,
        borderRadius: 10,
        overflow: "hidden",
      }}
    >
      {/* 健康度色带(左竖条) */}
      <div style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: 3, background: hc }} />
      {/* 序号(键盘 1-9 聚焦提示) */}
      {typeof index === "number" && index < 9 && (
        <span style={{ position: "absolute", top: 6, right: 8, fontSize: 10, color: "var(--muted)", fontFamily: "monospace" }}>
          {index + 1}
        </span>
      )}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
        <div style={{
          width: 44, height: 44, borderRadius: "50%", overflow: "hidden",
          background: "radial-gradient(circle at 30% 25%, var(--panel-2), var(--bg))",
          border: `1px solid ${hc}`,
          display: "flex", alignItems: "center", justifyContent: "center",
          
          flexShrink: 0,
        }}>
          <RoleSprite role={agent.role} size={34} busy={busy} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 13, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {agent.role}
          </div>
          <div style={{ fontSize: 10, color: hc, fontWeight: 600 }}>{status}</div>
        </div>
      </div>
      {/* 动作标签 */}
      <div style={{
        fontSize: 11, color: "var(--ink-2)",
        padding: "3px 8px", background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 6,
        overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", marginBottom: 8,
      }}>
        {action || "—"}
      </div>
      {/* 体力(curiosity)条 */}
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "var(--muted)", marginBottom: 3 }}>
          <span>体力</span>
          <span style={{ fontFamily: "monospace" }}>{Math.round(curiosity)}</span>
        </div>
        <div style={{ height: 5, background: "var(--border)", borderRadius: 3, overflow: "hidden" }}>
          <motion.div
            animate={{ width: `${curiosity}%` }}
            transition={{ duration: 0.4 }}
            style={{ height: "100%", background: sc, borderRadius: 3 }}
          />
        </div>
      </div>
    </motion.div>
  );
}
