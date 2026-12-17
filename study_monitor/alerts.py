"""提醒：只在状态持续超过阈值时触发，并带冷却时间，避免打扰。"""
from __future__ import annotations

from .config import Config
from .states import State


class AlertManager:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._last: dict[str, float] = {}
        self._seated_since: float | None = None

    def update(self, state: State, state_duration_s: float, now: float) -> list[str]:
        if state is State.AWAY or state is State.CALIBRATING:
            self._seated_since = None
        elif self._seated_since is None:
            self._seated_since = now
        seated_s = 0.0 if self._seated_since is None else now - self._seated_since

        wanted: list[tuple[str, float]] = []
        if state is State.TURNED and state_duration_s >= self.cfg.turn_alert_s:
            wanted.append(("turned", self.cfg.alert_cooldown_s))
        if state is State.DROWSY and state_duration_s >= self.cfg.drowsy_alert_s:
            wanted.append(("drowsy", self.cfg.alert_cooldown_s))
        if seated_s >= self.cfg.sedentary_min * 60:
            wanted.append(("sedentary", self.cfg.sedentary_cooldown_s))

        fired: list[str] = []
        for kind, cooldown in wanted:
            last = self._last.get(kind)
            if last is None or now - last >= cooldown:
                self._last[kind] = now
                fired.append(kind)
                if kind == "sedentary":
                    self._seated_since = now
        return fired
