"""日报与导出。

    python -m study_monitor.report                # 今天
    python -m study_monitor.report --days 7       # 近 7 天
    python -m study_monitor.report --export out.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sqlite3
from datetime import datetime, timedelta

from .states import STATE_LABELS, State

ORDER = ["focused", "head_down", "turned", "drowsy", "away", "calibrating"]


def _label(state: str) -> str:
    return STATE_LABELS[State(state)] if state in State._value2member_map_ else state


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _split_by_day(start: datetime, end: datetime):
    cur = start
    while cur < end:
        nxt = cur.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        seg_end = min(end, nxt)
        yield cur.date(), (seg_end - cur).total_seconds()
        cur = seg_end


def aggregate(db_path: str, days: int = 1) -> dict:
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"找不到数据库 {db_path}")
    first_day = (datetime.now() - timedelta(days=days - 1)).date()
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT state, started_at, ended_at FROM segments WHERE ended_at IS NOT NULL").fetchall()
    alerts = conn.execute(
        "SELECT kind, created_at FROM alerts").fetchall()
    conn.close()
    totals: dict = {}
    for state, s, e in rows:
        for day, sec in _split_by_day(datetime.fromisoformat(s), datetime.fromisoformat(e)):
            if day >= first_day:
                totals.setdefault(day, {}).setdefault(state, 0.0)
                totals[day][state] += sec
    alert_counts: dict = {}
    for kind, created in alerts:
        day = datetime.fromisoformat(created).date()
        if day >= first_day:
            alert_counts.setdefault(day, {}).setdefault(kind, 0)
            alert_counts[day][kind] += 1
    return {"totals": totals, "alerts": alert_counts}


def print_report(db_path: str, days: int = 1) -> None:
    data = aggregate(db_path, days)
    totals, alerts = data["totals"], data["alerts"]
    if not totals:
        print("没有记录")
        return
    cols = [s for s in ORDER if any(s in v for v in totals.values())]
    header = f"{'日期':<12}" + "".join(f"{_label(c):>12}" for c in cols) + f"{'在座合计':>12}"
    print(header)
    print("-" * len(header))
    for day in sorted(totals):
        v = totals[day]
        seated = sum(sec for st, sec in v.items() if st != "away")
        line = f"{str(day):<12}" + "".join(f"{_fmt(v.get(c, 0.0)):>12}" for c in cols)
        print(line + f"{_fmt(seated):>12}")
        if day in alerts:
            print(f"{'':12}提醒：" + "，".join(f"{k} {n} 次" for k, n in sorted(alerts[day].items())))
    print("\n注：低头单独统计，不计入也不扣除专注时长；判断是否在专心需要结合你自己的习惯。")


def export_csv(db_path: str, out_path: str) -> None:
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT session_id, state, started_at, ended_at, duration_s FROM segments "
        "WHERE ended_at IS NOT NULL ORDER BY started_at").fetchall()
    conn.close()
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["session_id", "state", "started_at", "ended_at", "duration_s"])
        w.writerows(rows)
    print(f"已导出 {len(rows)} 条区间到 {out_path}")


def main() -> int:
    p = argparse.ArgumentParser(description="学习状态日报")
    p.add_argument("--db", default="data/study_monitor.db")
    p.add_argument("--days", type=int, default=1)
    p.add_argument("--export", help="导出区间明细到 CSV")
    args = p.parse_args()
    if args.export:
        export_csv(args.db, args.export)
    else:
        print_report(args.db, args.days)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
