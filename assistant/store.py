"""在 study_monitor 的 SQLite 上加助手需要的表：键值设置、提醒、模型调用记录、低频看护记录、规律洞察。

只存文字，不存画面。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from study_monitor.storage import Storage, iso_now

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,
    repeat TEXT,
    interval_s INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_fired_at TEXT
);
CREATE TABLE IF NOT EXISTS llm_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    model TEXT,
    input_summary TEXT,
    output TEXT,
    latency_ms INTEGER,
    ok INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS watch_ticks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    state TEXT NOT NULL,
    activity TEXT,
    note TEXT,
    notable INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    day TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(due_at);
CREATE INDEX IF NOT EXISTS idx_watch_ticks_created ON watch_ticks(created_at);
"""

_REMINDER_COLS = ("id", "text", "due_at", "repeat", "interval_s", "enabled", "created_at", "last_fired_at")


class AssistantStore(Storage):
    # 连接在主线程创建，之后只在后台引擎线程里使用（Python 的 sqlite3 本身是线程安全的）
    check_same_thread = False

    def __init__(self, path: str):
        super().__init__(path)
        self.conn.executescript(EXTRA_SCHEMA)
        self.conn.commit()

    # ---- 键值设置 ----
    def kv_get(self, key: str):
        row = self.conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    def kv_set(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)))
        self.conn.commit()

    # ---- 提醒 ----
    def list_reminders(self) -> list[dict]:
        cur = self.conn.execute(f"SELECT {', '.join(_REMINDER_COLS)} FROM reminders ORDER BY due_at")
        return [dict(zip(_REMINDER_COLS, row)) for row in cur.fetchall()]

    def add_reminder(self, text: str, due_at: str, repeat: str | None = None,
                     interval_s: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO reminders (text, due_at, repeat, interval_s, created_at) VALUES (?, ?, ?, ?, ?)",
            (text, due_at, repeat, interval_s, iso_now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_reminder(self, reminder_id: int, **fields) -> None:
        allowed = {"text", "due_at", "repeat", "interval_s", "enabled", "last_fired_at"}
        bad = set(fields) - allowed
        if not fields or bad:
            raise ValueError(f"不能更新这些字段：{sorted(bad)}")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        self.conn.execute(f"UPDATE reminders SET {assignments} WHERE id = ?",
                          (*fields.values(), reminder_id))
        self.conn.commit()

    def delete_reminder(self, reminder_id: int) -> None:
        self.conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        self.conn.commit()

    # ---- 记录 ----
    def add_llm_log(self, kind: str, model: str, input_summary: str, output: str,
                     latency_ms: int, ok: bool) -> None:
        self.conn.execute(
            "INSERT INTO llm_logs (created_at, kind, model, input_summary, output, latency_ms, ok) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (iso_now(), kind, model, input_summary, output, latency_ms, 1 if ok else 0))
        self.conn.commit()

    def add_watch_tick(self, state: str, activity: str, note: str, notable: bool) -> None:
        self.conn.execute(
            "INSERT INTO watch_ticks (created_at, state, activity, note, notable) VALUES (?, ?, ?, ?, ?)",
            (iso_now(), state, activity, note, 1 if notable else 0))
        self.conn.commit()

    def recent_watch_ticks(self, limit: int = 20) -> list[dict]:
        cur = self.conn.execute(
            "SELECT created_at, state, activity, note, notable FROM watch_ticks "
            "ORDER BY id DESC LIMIT ?", (limit,))
        cols = ("created_at", "state", "activity", "note", "notable")
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def add_insight(self, day: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO insights (created_at, day, text) VALUES (?, ?, ?)", (iso_now(), day, text))
        self.conn.commit()

    def insight_for_day(self, day: str) -> str | None:
        row = self.conn.execute("SELECT text FROM insights WHERE day = ? ORDER BY id DESC LIMIT 1",
                                (day,)).fetchone()
        return None if row is None else row[0]

    # ---- 统计（给规律洞察用）----
    def _since(self, since: datetime) -> str:
        return since.isoformat(timespec="seconds")

    def state_totals_since(self, since: datetime) -> dict[str, float]:
        rows = self.conn.execute(
            "SELECT state, COALESCE(SUM(duration_s), 0) FROM segments "
            "WHERE ended_at IS NOT NULL AND started_at >= ? GROUP BY state",
            (self._since(since),)).fetchall()
        return {state: float(sec) for state, sec in rows}

    def hourly_state_seconds_since(self, since: datetime) -> dict[int, dict[str, float]]:
        """按钟点汇总各状态的秒数。区间跨钟点时按实际时长拆开。"""
        rows = self.conn.execute(
            "SELECT state, started_at, ended_at FROM segments "
            "WHERE ended_at IS NOT NULL AND started_at >= ?",
            (self._since(since),)).fetchall()
        out: dict[int, dict[str, float]] = {}
        for state, s, e in rows:
            cur = datetime.fromisoformat(s)
            end = datetime.fromisoformat(e)
            while cur < end:
                nxt = min(end, (cur + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0))
                bucket = out.setdefault(cur.hour, {})
                bucket[state] = bucket.get(state, 0.0) + (nxt - cur).total_seconds()
                cur = nxt
        return out

    def alerts_since(self, since: datetime) -> list[tuple[str, str]]:
        return self.conn.execute("SELECT kind, created_at FROM alerts WHERE created_at >= ?",
                                 (self._since(since),)).fetchall()

    def focused_stretches_since(self, since: datetime) -> list[float]:
        """时长不少于 1 分钟的专注区间，按时长从长到短。"""
        rows = self.conn.execute(
            "SELECT duration_s FROM segments WHERE state = 'focused' AND ended_at IS NOT NULL "
            "AND started_at >= ? AND duration_s >= 60 ORDER BY duration_s DESC LIMIT 200",
            (self._since(since),)).fetchall()
        return [float(r[0]) for r in rows]

    def active_days_since(self, since: datetime) -> int:
        row = self.conn.execute(
            "SELECT COUNT(DISTINCT substr(started_at, 1, 10)) FROM segments WHERE started_at >= ?",
            (self._since(since),)).fetchone()
        return int(row[0]) if row else 0
