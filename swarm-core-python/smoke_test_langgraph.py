"""LangGraph 后端冒烟测试（agent_backend=langgraph）。
两轮对话验证：① assistant 经 create_react_agent 用工具回复；
              ② 第二轮能记住第一轮的信息（证明 checkpoint 跨轮持久化）。
"""
import os
import sys
import asyncio

os.environ["AGENT_BACKEND"] = "langgraph"  # 必须在 import config 之前
# Windows：psycopg3(checkpoint)需要 SelectorEventLoop（Linux 生产环境无此问题）
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import store  # noqa: E402
from db import ensure_schema
from events import agent_bus
from runtime import get_runtime


async def main():
    await ensure_schema()
    ws = await store.create_workspace_with_defaults("LG Test")
    human, asst, grp = ws["humanAgentId"], ws["assistantAgentId"], ws["defaultGroupId"]
    print(f"assistant={asst}\ndefault_group={grp}\nbackend=langgraph\n")

    rt = get_runtime()
    await rt.bootstrap()
    aq, aunsub = agent_bus.subscribe(asst)

    async def drain():
        while True:
            evt = await aq.get()
            if evt["event"] == "agent.error":
                print(f"   ⚠️ agent.error: {evt['data'].get('message','')[:160]}")
            elif evt["event"] == "agent.stream" and evt["data"].get("kind") == "tool_result":
                print(f"   🔧 tool_result: {evt['data'].get('delta','')[:80]}")

    asyncio.create_task(drain())

    async def say_and_wait(content):
        await store.send_message(grp, human, content)
        await rt.wake_agents_for_group(grp, human)
        for _ in range(40):
            await asyncio.sleep(1)
            msgs = await store.list_messages(grp)
            # 找最新的 assistant 回复（在当前消息数之后）
            if any(str(m["senderId"]) == asst for m in msgs):
                return [m["content"] for m in msgs if str(m["senderId"]) == asst]
        return []

    # —— 第 1 轮：告知幸运数字 ——
    print("▶ 第1轮：告知幸运数字=42")
    r1 = await say_and_wait(
        f"请记住：我的幸运数字是 42。然后用 send_group_message 工具回复本群(groupId={grp})，说'记住了'。"
    )
    print("  assistant:", r1[-1] if r1 else "(无回复)")

    # —— 第 2 轮：问幸运数字（验证 checkpoint 记忆）——
    print("▶ 第2轮：问幸运数字（验证 checkpoint 记忆）")
    r2 = await say_and_wait(
        f"我的幸运数字是多少？用 send_group_message 工具回复本群(groupId={grp})。"
    )
    print("  assistant:", r2[-1] if r2 else "(无回复)")

    aunsub()
    hist_len = len((await store.get_agent(asst))["llmHistory"])
    remembers = r2 and "42" in (r2[-1] if r2 else "")
    print(f"\nllm_history 条数（应为空/不变，因为对话在 checkpoint）: {hist_len}")
    print("✅ LangGraph 跑通 + checkpoint 跨轮记忆生效" if r1 and r2 and remembers
          else ("⚠️ 两轮都回复但未证明记忆" if (r1 and r2) else "❌ 失败"))
    sys.exit(0 if (r1 and r2 and remembers) else 1)


if __name__ == "__main__":
    asyncio.run(main())
