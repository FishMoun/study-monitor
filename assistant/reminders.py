"""提醒：自然语言解析、到期判断、触发后的重排。纯逻辑，不碰数据库。

支持的写法（now 为当前时间）：
    25分钟后提醒我接水        -> 一次性
    一个半小时后提醒我开会     -> 一次性
    明天8点提醒我背单词        -> 一次性
    15:30 提醒我开会          -> 一次性（今天已过则顺延到明天）
    每天8:30提醒我背单词       -> 每天同一时间
    每45分钟提醒我活动一下     -> 每隔一段
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_NUM = r"(?:\d+|[零一二两三四五六七八九十]+|半)"


def _num(token: str) -> float | None:
    """把 "25"、"两"、"半"、"十五" 这样的写法转成数字。"""
    token = token.strip()
    if token.isdigit():
        return float(token)
    if token == "半":
        return 0.5
    if token == "十":
        return 10.0
    if len(token) == 1 and token in _CN_DIGITS:
        return float(_CN_DIGITS[token])
    if len(token) == 2 and token[0] == "十" and token[1] in _CN_DIGITS:      # 十一 ~ 十九
        return 10.0 + _CN_DIGITS[token[1]]
    if len(token) == 2 and token[1] == "十" and token[0] in _CN_DIGITS:      # 二十 ~ 九十
        return _CN_DIGITS[token[0]] * 10.0
    return None


_RE_INTERVAL = re.compile(
    r"每隔?\s*(?P<n>" + _NUM + r")\s*(?:个)?\s*(?P<unit>小时|钟头|分钟|分)\s*(?:后)?\s*"
    r"(?:提醒我一下|提醒一下|提醒我|提醒|叫我|告诉我)?\s*(?P<text>.+)")
_RE_RELATIVE = re.compile(
    r"(?P<h>" + _NUM + r")\s*(?:个)?\s*(?:(?P<half>半)\s*)?(?:小时|钟头)\s*"
    r"(?:(?P<half2>半)|(?P<m>" + _NUM + r")\s*(?:分钟|分))?\s*(?:后|之后|以后|过后)"
    r"|(?P<mins>" + _NUM + r")\s*(?:分钟|分)\s*(?:后|之后|以后|过后)")
_TIME = (r"(?P<period>上午|早上|中午|下午|晚上|凌晨)?\s*(?P<hour>\d{1,2})\s*"
         r"(?:[:：]\s*(?P<minute>\d{1,2})|点\s*(?:(?P<half>半)|(?P<minute2>\d{1,2})\s*分?)?)")
_RE_DAILY = re.compile(r"每天\s*" + _TIME)
_RE_ABSOLUTE = re.compile(r"(?P<day>今天|明天|后天)?\s*" + _TIME)
_FILLER = re.compile(r"(提醒我一下|提醒一下|提醒我|提醒|叫我|告诉我|记得|帮我|帮忙|麻烦|请|到时间|的时候|一下|吧|哦|呀|哈|呗)")
_EDGE = re.compile(r"^[\s，。！？,.!?；;、:：]+|[\s，。！？,.!?；;、:：]+$")


@dataclass
class Reminder:
    text: str
    due_at: datetime
    repeat: str | None = None       # None 一次性 | "daily" 每天同一时间 | "interval" 每隔 interval_s 秒
    interval_s: int | None = None
    enabled: bool = True
    id: int | None = None
    source: str = "user"            # user | water | pomodoro
    last_fired_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "text": self.text,
            "due_at": self.due_at.isoformat(timespec="seconds"),
            "repeat": self.repeat, "interval_s": self.interval_s,
            "enabled": self.enabled, "source": self.source,
        }


def _clean(text: str) -> str:
    text = _FILLER.sub("", text)
    text = _EDGE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _clock(hour: int, minute: int, period: str | None) -> tuple[int, int] | None:
    if period in ("下午", "晚上", "中午") and hour < 12:
        hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def parse(text: str, now: datetime) -> Reminder | None:
    """把一句自然语言提醒解析成 Reminder；认不出时间就返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None

    m = _RE_INTERVAL.search(raw)
    if m:
        n = _num(m.group("n"))
        if n is not None and n > 0:
            seconds = int(n * (3600 if m.group("unit") in ("小时", "钟头") else 60))
            return Reminder(text=_clean(m.group("text")) or "时间到了",
                            due_at=now + timedelta(seconds=seconds),
                            repeat="interval", interval_s=seconds)

    m = _RE_RELATIVE.search(raw)
    if m:
        if m.group("h") is not None:
            hours = _num(m.group("h")) or 0.0
            if m.group("half") or m.group("half2"):
                minutes = 30.0          # "一个半小时后""一小时半后"的"半"是半小时
            else:
                minutes = (_num(m.group("m")) if m.group("m") else 0.0) or 0.0
            seconds = hours * 3600 + minutes * 60
        else:
            seconds = (_num(m.group("mins")) or 0.0) * 60
        if seconds > 0:
            rest = raw[:m.start()] + raw[m.end():]
            return Reminder(text=_clean(rest) or "时间到了",
                            due_at=now + timedelta(seconds=seconds))

    for regex, daily in ((_RE_DAILY, True), (_RE_ABSOLUTE, False)):
        m = regex.search(raw)
        if not m:
            continue
        minute = 30 if m.group("half") else int(m.group("minute") or m.group("minute2") or 0)
        hm = _clock(int(m.group("hour")), minute, m.group("period"))
        if hm is None:
            continue
        base = now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
        if daily:
            if base <= now:
                base += timedelta(days=1)
            rest = raw[:m.start()] + raw[m.end():]
            return Reminder(text=_clean(rest) or "时间到了", due_at=base, repeat="daily")
        offset = {"今天": 0, "明天": 1, "后天": 2}.get(m.group("day") or "", 0)
        due = base + timedelta(days=offset)
        if not m.group("day") and due <= now:
            due += timedelta(days=1)
        rest = raw[:m.start()] + raw[m.end():]
        return Reminder(text=_clean(rest) or "时间到了", due_at=due)
    return None


def next_due(rem: Reminder, fired_at: datetime) -> datetime | None:
    """触发一次之后下一次的时间；一次性提醒返回 None。"""
    if rem.repeat == "daily":
        nxt = rem.due_at + timedelta(days=1)
        while nxt <= fired_at:
            nxt += timedelta(days=1)
        return nxt
    if rem.repeat == "interval" and rem.interval_s:
        if rem.source != "user":
            return fired_at + timedelta(seconds=rem.interval_s)   # 喝水、番茄钟从现在重新计时
        nxt = rem.due_at + timedelta(seconds=rem.interval_s)
        while nxt <= fired_at:
            nxt += timedelta(seconds=rem.interval_s)
        return nxt
    return None


def is_due(rem: Reminder, now: datetime) -> bool:
    return rem.enabled and rem.due_at <= now
