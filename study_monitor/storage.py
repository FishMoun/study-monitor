"""SQLite 存储：会话、状态区间、提醒记录。只存文本，不存画面。"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    baseline TEXT
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_s REAL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_segments_session ON segments(session_id);
CREATE INDEX IF NOT EXISTS idx_segments_started ON segments(started_at);
"""


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Storage:
    # 默认只允许创建它的线程使用。桌面助手把存储交给后台引擎线程，子类会关掉这个检查。
    check_same_thread = True

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=self.check_same_thread)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def start_session(self) -> int:
        cur = self.conn.execute("INSERT INTO sessions (started_at) VALUES (?)", (iso_now(),))
        self.conn.commit()
        return int(cur.lastrowid)

    def set_baseline(self, session_id: int, baseline: dict) -> None:
        self.conn.execute("UPDATE sessions SET baseline = ? WHERE id = ?",
                          (json.dumps(baseline, ensure_ascii=False), session_id))
        self.conn.commit()

    def open_segment(self, session_id: int, state: str, started_at: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO segments (session_id, state, started_at) VALUES (?, ?, ?)",
            (session_id, state, started_at))
        self.conn.commit()
        return int(cur.lastrowid)

    def close_segment(self, seg_id: int, ended_at: str, duration_s: float) -> None:
        self.conn.execute("UPDATE segments SET ended_at = ?, duration_s = ? WHERE id = ?",
                          (ended_at, round(duration_s, 3), seg_id))
        self.conn.commit()

    def add_alert(self, session_id: int, kind: str) -> None:
        self.conn.execute("INSERT INTO alerts (session_id, kind, created_at) VALUES (?, ?, ?)",
                          (session_id, kind, iso_now()))
        self.conn.commit()

    def end_session(self, session_id: int) -> None:
        self.conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (iso_now(), session_id))
        self.conn.commit()

    def session_totals(self, session_id: int) -> dict:
        rows = self.conn.execute(
            "SELECT state, COALESCE(SUM(duration_s), 0) FROM segments "
            "WHERE session_id = ? GROUP BY state", (session_id,)).fetchall()
        return {state: float(sec) for state, sec in rows}

    def close(self) -> None:
        self.conn.close()
