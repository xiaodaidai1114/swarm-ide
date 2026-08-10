<script setup>
const props = defineProps({ sw: Object });
function label(g) {
  if (g.name) return g.name;
  const other = (g.memberIds || []).find((m) => m !== props.sw.workspace?.humanAgentId);
  const a = props.sw.agents.find((x) => x.id === other);
  return a ? a.role : "会话";
}
</script>

<template>
  <aside class="sidebar scroll">
    <div class="head">会话</div>
    <div v-for="g in sw.groups" :key="g.id" class="grow" :class="{ active: g.id === sw.activeGroupId }"
         @click="sw.selectGroup(g.id)">
      <span class="name">{{ label(g) }}</span>
      <span class="badge" v-if="g.unreadCount > 0">{{ g.unreadCount }}</span>
    </div>
    <div v-if="!sw.groups.length" class="muted" style="padding: 16px">（无会话，先在中间发送一条消息）</div>
  </aside>
</template>

<style scoped>
.sidebar { border-right: 1px solid var(--border); background: var(--panel); }
.head { padding: 10px 12px; font-weight: 700; color: var(--muted); border-bottom: 1px solid var(--border); }
.grow { padding: 10px 12px; cursor: pointer; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #16161a; }
.grow:hover { background: #0e0e11; }
.grow.active { background: #0b1220; box-shadow: inset 3px 0 0 var(--accent); }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
