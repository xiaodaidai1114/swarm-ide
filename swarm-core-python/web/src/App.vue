<script setup>
import { onMounted } from "vue";
import { useSwarm } from "./useSwarm";
import Sidebar from "./components/Sidebar.vue";
import Chat from "./components/Chat.vue";
import AgentPanel from "./components/AgentPanel.vue";
import SwarmGraph from "./components/SwarmGraph.vue";

const sw = useSwarm();
onMounted(() => sw.bootstrap());
</script>

<template>
  <div class="app">
    <header class="topbar">
      <b>🐝 Swarm</b>
      <span class="muted">workspace {{ sw.workspace?.id?.slice(0, 8) || "—" }}</span>
      <span class="sep">·</span>
      <span class="muted">{{ sw.agents.length }} agents</span>
      <span style="flex: 1" />
      <span class="muted" v-if="sw.status !== 'idle'">{{ sw.status }}…</span>
      <button @click="sw.interruptAll()">停止所有</button>
      <button class="primary" @click="sw.newWorkspace()">新工作区</button>
    </header>
    <div class="main">
      <Sidebar :sw="sw" />
      <Chat :sw="sw" />
      <aside class="right">
        <SwarmGraph :agents="sw.agents" :status="sw.agentStatus" :selected="sw.selectedAgentId" :workspace="sw.workspace" />
        <AgentPanel :sw="sw" />
      </aside>
    </div>
  </div>
</template>

<style scoped>
.app { display: flex; flex-direction: column; height: 100%; }
.topbar { height: 44px; display: flex; align-items: center; gap: 12px; padding: 0 12px; border-bottom: 1px solid var(--border); background: var(--panel); }
.sep { color: #3f3f46; }
.main { flex: 1; display: grid; grid-template-columns: 280px 1fr 380px; min-height: 0; }
.right { display: flex; flex-direction: column; border-left: 1px solid var(--border); min-height: 0; }
</style>
