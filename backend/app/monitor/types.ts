// 共享类型 + 辅助：监控面板用到的数据形状与状态→颜色映射

export type UUID = string;

export type AgentStatus = "IDLE" | "BUSY" | "WAKING";

export type AgentMeta = {
  id: UUID;
  role: string;
  parentId: UUID | null;
  createdAt: string;
};

// world_state.agents[] 里单个 agent 的世界态(已 camelCase)
export type AgentWorldState = {
  agentId: UUID;
  worldId: UUID;
  location: string;
  mainAreaPointId?: string | null;
  currentAction?: string | null;
  currentActionTarget?: string | null;
  emotionValence?: number;
  emotionArousal?: number;
  curiosity?: number;
  energy?: number;
  hunger?: number;
  social?: number;
};

export type WorldEvent = {
  id: UUID;
  worldId?: UUID;
  gameDay?: number;
  gameTick?: number;
  type: string;
  actorId?: UUID | null;
  targetId?: string | null;
  location?: string;
  data?: Record<string, any>;
  tags?: string[];
};

export type LocationData = {
  id: string;
  name: string;
  description?: string;
  type?: string;
};

export type WorldState = {
  ok: boolean;
  worldId: UUID;
  gameDay: number;
  gameTick: number;
  status: string;
  imageUrl?: string;
  worldConfig?: {
    locations?: LocationData[];
    objects?: any[];
    adjacencies?: Record<string, string[]>;
    main_area_points?: { id: string; x: number; y: number; zone: string }[];
  };
  agents?: AgentWorldState[];
  recentEvents?: WorldEvent[];
};

// 合并 meta + 世界态，供卡片/详情统一消费
export type MonitorAgent = AgentMeta & {
  status: AgentStatus;
  world?: AgentWorldState;
};

// ── 颜色映射 ──

// 健康度色带: 由 agent 运行状态推导(近似"健康度")
export function healthColor(status: AgentStatus, hasError?: boolean): string {
  if (hasError) return "#ef4444"; // 红
  if (status === "BUSY") return "#f59e0b"; // 黄
  if (status === "WAKING") return "#3b82f6"; // 蓝
  return "#22c55e"; // 绿(IDLE = 正常)
}

// 体力条颜色: curiosity 越低越偏红
export function staminaColor(curiosity: number): string {
  if (curiosity >= 60) return "#22c55e";
  if (curiosity >= 30) return "#f59e0b";
  return "#ef4444";
}

// 事件类型 → 标签色
export function eventKind(type: string): { label: string; color: string } {
  const t = (type || "").toLowerCase();
  if (t.includes("dialogue") || t.includes("message") || t.includes("talk"))
    return { label: "对话", color: "#22c55e" };
  if (t.includes("tool") || t.includes("llm") || t.includes("stream"))
    return { label: "推理", color: "#f59e0b" };
  if (t.includes("movement") || t.includes("move"))
    return { label: "移动", color: "#38bdf8" };
  if (t.includes("action"))
    return { label: "行动", color: "#a855f7" };
  if (t.includes("god") || t.includes("broadcast"))
    return { label: "系统", color: "#3b82f6" };
  if (t.includes("error"))
    return { label: "错误", color: "#ef4444" };
  return { label: "事件", color: "#64748b" };
}

// 关键事件(置顶+闪烁)
export function isKeyEvent(type: string): boolean {
  const t = (type || "").toLowerCase();
  return t.includes("god") || t.includes("error") || t.includes("world_state_change");
}
