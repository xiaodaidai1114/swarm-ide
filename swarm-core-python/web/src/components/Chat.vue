<script setup>
import { ref, watch, nextTick } from "vue";
const props = defineProps({ sw: Object });
const draft = ref("");
const el = ref(null);

async function onSend() {
  const t = draft.value.trim();
  draft.value = "";
  if (t) await props.sw.send(t);
}

watch(() => props.sw.activeMessages.length, async () => {
  await nextTick();
  if (el.value) el.value.scrollTop = el.value.scrollHeight;
});

function who(m) {
  return m.senderId === props.sw.workspace?.humanAgentId ? "me" : "agent";
}
</script>

<template>
  <main class="chat-col">
    <div class="msgs scroll" ref="el">
      <div v-for="(m, i) in sw.activeMessages" :key="i" class="msg" :class="who(m)">
        <div class="bubble">{{ m.content }}</div>
      </div>
      <div v-if="!sw.activeMessages.length" class="muted hint">
        建库已完成，默认群是「你 ↔ assistant」。试着说：<code>创建一个 coder 儿子并给它发消息</code>
      </div>
    </div>
    <div class="composer">
      <input v-model="draft" @keydown.enter="onSend" placeholder="对 agent 说点什么…" />
      <button class="primary" @click="onSend" :disabled="sw.status === 'sending'">发送</button>
    </div>
  </main>
</template>

<style scoped>
.chat-col { display: flex; flex-direction: column; min-height: 0; }
.msgs { flex: 1; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.msg.me { align-self: flex-end; }
.msg.agent { align-self: flex-start; }
.bubble { max-width: 72%; padding: 8px 12px; border-radius: 12px; background: #1a1a1f; border: 1px solid var(--border); white-space: pre-wrap; word-break: break-word; }
.msg.me .bubble { background: #0b3a4a; border-color: var(--accent); }
.hint { padding: 8px; }
.hint code { background: #1a1a1f; padding: 2px 6px; border-radius: 4px; }
.composer { display: flex; gap: 8px; padding: 12px; border-top: 1px solid var(--border); }
.composer input { flex: 1; }
</style>
