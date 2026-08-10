<script setup>
import { computed } from "vue";
import { VueFlow } from "@vue-flow/core";
import "@vue-flow/core/dist/style.css";
import "@vue-flow/core/dist/theme-default.css";

const props = defineProps({ agents: Array, status: Object, selected: String, workspace: Object });

// 极简树布局：parent_id 决定层级，同层横向排开
const nodes = computed(() => {
  const depthOf = (id, seen = new Set()) => {
    if (seen.has(id)) return 0; // 防环
    seen.add(id);
    const a = props.agents.find((x) => x.id === id);
    if (!a || !a.parentId) return 0;
    return 1 + depthOf(a.parentId, seen);
  };
  const byDepth = {};
  props.agents.forEach((a) => {
    const d = depthOf(a.id);
    (byDepth[d] = byDepth[d] || []).push(a);
  });
  const ns = [];
  Object.entries(byDepth).forEach(([d, list]) => {
    list.forEach((a, i) => {
      const st = (props.status[a.id] || "IDLE").toLowerCase();
      ns.push({
        id: a.id,
        position: { x: 60 + i * 140, y: 30 + Number(d) * 100 },
        data: { label: `${a.role}${a.id === props.workspace?.humanAgentId ? " 👤" : ""}` },
        class: `sw-node ${st} ${a.id === props.selected ? "sel" : ""}`,
      });
    });
  });
  return ns;
});

const edges = computed(() =>
  props.agents
    .filter((a) => a.parentId && props.agents.some((p) => p.id === a.parentId))
    .map((a) => ({ id: `${a.parentId}-${a.id}`, source: a.parentId, target: a.id, animated: true }))
);
</script>

<template>
  <div class="graph">
    <div class="ghead">蜂群拓扑（{{ agents.length }}）</div>
    <VueFlow :nodes="nodes" :edges="edges" :fit-view-on-init="true" />
  </div>
</template>

<style scoped>
.graph { height: 42%; min-height: 160px; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; background: #0c0c0f; }
.ghead { padding: 8px 12px; font-weight: 700; border-bottom: 1px solid var(--border); }
.graph :deep(.vue-flow) { flex: 1; }
.graph :deep(.vue-flow__node) {
  background: #1a1a1f; color: #e4e4e7; border: 1px solid var(--border);
  padding: 6px 10px; border-radius: 8px; font-size: 11px;
}
.graph :deep(.sw-node.busy) { border-color: var(--red); box-shadow: 0 0 8px rgba(239, 68, 68, 0.5); }
.graph :deep(.sw-node.idle) { border-color: var(--green); }
.graph :deep(.sw-node.sel) { outline: 2px solid var(--accent); outline-offset: 1px; }
.graph :deep(.vue-flow__edge-path) { stroke: #3f3f46; }
</style>
