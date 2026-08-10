"""端到端冒烟测试（不走 HTTP，直接驱动运行时 + 订阅事件总线看诊断）。"""
import asyncio
import sys

import store
from db import ensure_schema
from events import agent_bus
from runtime import get_runtime


async def main():
    await ensure_schema()
    ws = await store.create_workspace_with_defaults("Smoke Test")
    ws_id, human, asst, grp = ws["workspaceId"], ws["humanAgentId"], ws["assistantAgentId"], ws["defaultGroupId"]
    print(f"workspace={ws_id}\nhuman={human}\nassistant={asst}\ndefault_group={grp}\n")

    rt = get_runtime()
    await rt.bootstrap()

    # 订阅 assistant 事件流，后台打印关键事件（用于诊断）
    aq, aunsub = agent_bus.subscribe(asst)

    async def drain():
        while True:
            evt = await aq.get()
            d = evt["data"]
            if evt["event"] == "agent.error":
                print(f"   ⚠️ agent.error: {d}")
            elif evt["event"] == "agent.stream" and d.get("kind") == "content":
                print(f"   💬 stream: {d.get('delta','')}", end="", flush=True)
            elif evt["event"] == "agent.done":
                print(f"\n   ✅ agent.done finish={d.get('finishReason')}")

    dtask = asyncio.create_task(drain())

    await store.send_message(
        grp, human,
        f"你好！请调用 send_group_message 工具回复本群，groupId 填 '{grp}'，content 写一句中文问候。",
    )
    await rt.wake_agents_for_group(grp, human)

    replied = False
    for _ in range(45):
        await asyncio.sleep(1)
        msgs = await store.list_messages(grp)
        if any(str(m["senderId"]) == asst for m in msgs):
            replied = True
            break

    await asyncio.sleep(2)  # 等 set_history 落盘
    dtask.cancel()
    aunsub()

    print("\n=== 群消息 ===")
    for m in await store.list_messages(grp):
        who = "👤HUMAN" if str(m["senderId"]) == human else "🤖ASSISTANT"
        print(f"{who}  {m['content'][:300]}")

    hist = (await store.get_agent(asst))["llmHistory"]
    print(f"\n=== assistant 历史条数: {len(hist)} ===")

    print("\n✅ 全链路跑通：assistant 已用工具回复 + 历史已持久化"
          if replied and hist else "\n❌ 未完全跑通")
    sys.exit(0 if (replied and hist) else 1)


if __name__ == "__main__":
    asyncio.run(main())
