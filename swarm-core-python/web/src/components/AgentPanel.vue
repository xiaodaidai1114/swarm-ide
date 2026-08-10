<script setup>
import { computed } from "vue";
const props = defineProps({ sw: Object });
const agent = computed(() => props.sw.agents.find((a) => a.id === props.sw.selectedAgentId));
</script>

<template>
  <div class="panel scroll">
    <div class="head">🤖 {{ agent?.role || "agent" }} · 实时流</div>
    <div class="sec">
      <div class="cap muted">输出</div>
      <pre class="box">{{ sw.stream.content || "（等待 agent 回复…）" }}</pre>
    </div>
    <div class="sec">
      <div class="cap muted">思考</div>
      <pre class="box reasoning">{{ sw.stream.reasoning || "—" }}</pre>
    </div>
    <div class="sec">
      <div class="cap muted">工具</div>
      <pre class="box tools">{{ sw.stream.tools || "—" }}</pre>
    </div>
  </div>
</template>

<style scoped>
.panel { flex: 1; min-height: 0; }
.head { padding: 10px 12px; font-weight: 700; border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--panel); }
.sec { padding: 8px 12px; border-bottom: 1px solid #16161a; }
.cap { font-size: 11px; margin-bottom: 4px; }
.box { margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 12px; max-height: 170px; overflow: auto; }
.reasoning { color: #a78bfa; }
.tools { color: var(--green); }
</style>
