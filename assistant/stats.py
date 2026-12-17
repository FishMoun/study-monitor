"""规律洞察：把最近几天的状态区间、提醒和看护记录汇总成几行文字。"""
from __future__ import annotations

from datetime import datetime, timedelta


def _hours_text(hours: list[int]) -> str:
    hours = sorted(hours)
    if not hours:
        return ""
    if len(hours) == 1:
        return f"{hours[0]} 点"
    if hours[-1] - hours[0] + 1 == len(hours):
        return f"{hours[0]}–{hours[-1]} 点"
    return "、".join(f"{h} 点" for h in hours)


def build_stats(store, days: int = 7, now: datetime | None = None) -> dict:
    """汇总最近 days 天（含今天）的数据。只有数字，没有画面。"""
    now = now or datetime.now()
    since = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    totals = store.state_totals_since(since)
    hourly = store.hourly_state_seconds_since(since)
    alerts = store.alerts_since(since)
    stretches = store.focused_stretches_since(since)

    seated = sum(sec for state, sec in totals.items() if state not in ("away", "calibrating"))
    focused = totals.get("focused", 0.0)

    counts: dict[str, int] = {}
    drowsy_hours: dict[int, int] = {}
    for kind, created in alerts:
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "drowsy":
            hour = datetime.fromisoformat(created).hour
            drowsy_hours[hour] = drowsy_hours.get(hour, 0) + 1

    # 专注占比最高的钟点：这个钟点至少累计 20 分钟在座才算
    ranked = []
    for hour, states in hourly.items():
        in_seat = sum(sec for state, sec in states.items() if state not in ("away", "calibrating"))
        if in_seat >= 20 * 60:
            ranked.append((states.get("focused", 0.0) / in_seat, hour))
    ranked.sort(reverse=True)
    best_hours = sorted(hour for ratio, hour in ranked[:2] if ratio >= 0.6)
    drowsy_peak = sorted(hour for hour, _ in sorted(drowsy_hours.items(), key=lambda kv: (-kv[1], kv[0]))[:2])

    return {
        "days": days,
        "active_days": store.active_days_since(since),
        "focused_min": round(focused / 60),
        "head_down_min": round(totals.get("head_down", 0.0) / 60),
        "away_min": round(totals.get("away", 0.0) / 60),
        "seated_min": round(seated / 60),
        "focus_ratio": round(focused / seated, 2) if seated else 0.0,
        "longest_focus_min": round(max(stretches) / 60) if stretches else 0,
        "avg_focus_min": round(sum(stretches) / len(stretches) / 60) if stretches else 0,
        "alert_counts": counts,
        "best_focus_hours": best_hours,
        "drowsy_peak_hours": drowsy_peak,
    }


def rule_insights(stats: dict) -> list[str]:
    """不靠模型也能给出的几条规律。"""
    if stats["seated_min"] < 30:
        return ["数据还太少，多用几天我就能看出规律。"]
    lines = [f"近 {stats['days']} 天专注 {stats['focused_min']} 分钟，占在座时间的 {stats['focus_ratio']:.0%}。"]
    if stats["best_focus_hours"]:
        lines.append(f"专注最稳的时段是 {_hours_text(stats['best_focus_hours'])}。")
    if stats["drowsy_peak_hours"]:
        lines.append(f"困倦提醒集中在 {_hours_text(stats['drowsy_peak_hours'])}。")
    if stats["longest_focus_min"]:
        lines.append(f"最长一次连续专注 {stats['longest_focus_min']} 分钟。")
    if stats["avg_focus_min"] and stats["avg_focus_min"] < 20:
        lines.append("建议：每次专注不到 20 分钟就断了，试试 25 分钟番茄钟。")
    elif stats["drowsy_peak_hours"]:
        lines.append("建议：困倦时段之前先喝杯水、站起来走两步。")
    else:
        lines.append("建议：保持这个节奏。")
    return lines[:4]
