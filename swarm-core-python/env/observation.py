"""Observation → 自然语言渲染（喂给 LLM 的「眼睛」）。

渲染必须诚实：只呈现 agent 视野（曼哈顿≤3）内能感知到的信息。
LLM 据此决策，世界再给真实物理反馈 —— 这是「不自嗨」的感知端。
"""
from __future__ import annotations

TIME_ZH = {"day": "白天", "dusk": "黄昏", "night": "夜晚", "dawn": "黎明"}
WEATHER_ZH = {"clear": "晴", "rain": "雨", "storm": "暴风雨", "fog": "雾"}


def render_observation(obs) -> str:
    s = obs.self_status
    lines: list[str] = [
        f"[第 {obs.tick} 回合 · {TIME_ZH.get(obs.time_of_day, obs.time_of_day)}"
        f" · {WEATHER_ZH.get(obs.weather, obs.weather)}]",
        f"你的状态：生命 {s['health']:.0f}/100，"
        f"饥饿 {s['hunger']:.0f}{'（快饿死了！）' if s['hunger'] > 70 else ''}，"
        f"口渴 {s['thirst']:.0f}{'（快渴死了！）' if s['thirst'] > 70 else ''}，"
        f"疲劳 {s['sleep_debt']:.0f}，理智 {s['sanity']:.0f}，体温 {s['body_temp']:.1f}℃",
        f"背包：{fmt_inventory(s['inventory'])}",
        f"身体状况：{fmt_conditions(s['injuries'], s['diseases'])}",
        f"你位于 {tuple(obs.self_pos)}，面向 {obs.facing}。",
    ]
    interesting = [c for c in obs.visible_cells if c.get("resources") or c.get("agents")]
    if interesting:
        lines.append("视野内（你能感知到的）：")
        for c in interesting[:10]:
            r = f"  - ({c['x']},{c['y']}) {c['terrain']}"
            if c.get("resources"):
                r += "，资源：" + "、".join(f"{k}×{v}" for k, v in c["resources"].items())
            if c.get("agents"):
                r += "，有同伴：" + "、".join(c["agents"])
            lines.append(r)
    if obs.other_agents_nearby:
        lines.append("附近的人：" + "，".join(
            f"{a['agent_id']}（{a['background']}）@{tuple(a['pos'])}" for a in obs.other_agents_nearby))
    if obs.last_action_result:
        r = obs.last_action_result
        lines.append(f"上一回合：{'成功' if r.get('ok') else '失败'} — {r.get('message', '')}")
    lines.append(f"本回合可做的动作：{' / '.join(obs.legal_actions)}")
    return "\n".join(lines)


def fmt_inventory(inv: dict) -> str:
    if not inv:
        return "空"
    return "、".join(f"{k}×{v}" for k, v in inv.items() if v)


def fmt_conditions(injuries, diseases) -> str:
    parts = []
    if injuries:
        parts.append("伤：" + "、".join(injuries))
    if diseases:
        parts.append("病：" + "、".join(diseases))
    return "；".join(parts) if parts else "健康"
