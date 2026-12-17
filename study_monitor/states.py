"""状态机：把逐帧指标变成带去抖的状态。

判定依据来自本机实测（每状态 8 秒）：
    正常坐姿 pitch 9.1±0.5 / yaw -0.6±0.2 / EAR 0.29 / face_w 0.17
    低头写字 pitch 31.7 / 看手机 pitch 28.1  -> 低头阈值取基线 +12 度
    转头     yaw 55.6                        -> 转头阈值取基线 ±30 度
    离座     离开 2 秒后检出率 0%            -> 但转头也会丢脸，所以离座要等 5 秒
    低头时 EAR 天然只有 0.13~0.16            -> 困倦只在头姿接近基线时才判
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .config import Config


class State(str, Enum):
    CALIBRATING = "calibrating"
    FOCUSED = "focused"
    HEAD_DOWN = "head_down"
    TURNED = "turned"
    DROWSY = "drowsy"
    AWAY = "away"


STATE_LABELS = {
    State.CALIBRATING: "校准中",
    State.FOCUSED: "坐正专注",
    State.HEAD_DOWN: "低头",
    State.TURNED: "转头",
    State.DROWSY: "困倦",
    State.AWAY: "离座",
}


@dataclass
class Baseline:
    pitch: float
    yaw: float
    ear: float
    face_w: float
    pitch_spread: float
    samples: int


class Hysteresis:
    """条件满足 enter_s 秒才生效，不满足 exit_s 秒才失效，避免状态抖动。"""

    def __init__(self, enter_s: float, exit_s: float):
        self.enter_s = enter_s
        self.exit_s = exit_s
        self.active = False
        self._sat = 0.0
        self._unsat = 0.0

    def update(self, satisfied: bool, dt: float) -> bool:
        if satisfied:
            self._sat += dt
            self._unsat = 0.0
            if not self.active and self._sat >= self.enter_s:
                self.active = True
        else:
            self._unsat += dt
            self._sat = 0.0
            if self.active and self._unsat >= self.exit_s:
                self.active = False
        return self.active

    def reset(self) -> None:
        self.active = False
        self._sat = self._unsat = 0.0

    def force(self, active: bool) -> None:
        """直接指定状态，用于校准结束时（此时人必然在座）。"""
        self.active = active
        self._sat = self._unsat = 0.0


def _median(v: list[float]) -> float:
    s = sorted(v)
    return s[len(s) // 2]


def _spread(v: list[float]) -> float:
    """用四分位距近似标准差，不受个别离群帧影响。"""
    s = sorted(v)
    return (s[(len(s) * 3) // 4] - s[len(s) // 4]) / 1.349


class StateMachine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.state = State.CALIBRATING
        self.baseline: Baseline | None = None
        self.calibration_attempts = 0
        self._present = Hysteresis(enter_s=cfg.away_exit_s, exit_s=cfg.away_enter_s)
        self._down = Hysteresis(cfg.down_enter_s, cfg.down_exit_s)
        self._turn = Hysteresis(cfg.turn_enter_s, cfg.turn_exit_s)
        self._drowsy = Hysteresis(cfg.drowsy_enter_s, cfg.drowsy_exit_s)
        self._last_t: float | None = None
        self._state_since: float | None = None
        self._cal_samples: list[dict] = []
        self._cal_frames = 0
        self._cal_start: float | None = None
        self._last_metrics: dict | None = None
        self._last_face_t: float | None = None
        self.start_calibration()

    # ---- 校准 ----
    def start_calibration(self, now: float | None = None) -> None:
        self.state = State.CALIBRATING
        self.baseline = None
        self._cal_samples = []
        self._cal_frames = 0
        self._cal_start = now
        self._state_since = now
        self._last_metrics = None
        self._last_face_t = None
        for h in (self._present, self._down, self._turn, self._drowsy):
            h.reset()

    def set_baseline(self, baseline: Baseline, now: float = 0.0) -> None:
        self.baseline = baseline
        self.state = State.FOCUSED
        self._state_since = now
        self._present.force(True)

    def _update_calibration(self, m: dict, now: float) -> State:
        if self._cal_start is None:
            self._cal_start = now
        self._cal_frames += 1
        if m.get("face"):
            self._cal_samples.append(m)
        if now - self._cal_start < self.cfg.calibrate_s:
            return self.state
        need = max(10, int(self._cal_frames * 0.6))
        if len(self._cal_samples) < need:
            self.calibration_attempts += 1
            self.start_calibration(now)
            return self.state
        s = self._cal_samples
        pitches = [x["pitch"] for x in s]
        self.baseline = Baseline(
            pitch=_median(pitches),
            yaw=_median([x["yaw"] for x in s]),
            ear=_median([x["ear"] for x in s]),
            face_w=_median([x["bbox"][2] for x in s]),
            pitch_spread=_spread(pitches),
            samples=len(s),
        )
        self.state = State.FOCUSED
        self._state_since = now
        self._present.force(True)   # 校准要求大部分帧有人脸，此时必然在座
        return self.state

    # ---- 逐帧更新 ----
    def update(self, m: dict, now: float) -> State:
        dt = 0.0 if self._last_t is None else max(0.0, now - self._last_t)
        self._last_t = now
        if self.state is State.CALIBRATING:
            return self._update_calibration(m, now)

        b = self.baseline
        face = bool(m.get("face"))
        present = self._present.update(face, dt)

        pose = None
        if face:
            self._last_metrics = m
            self._last_face_t = now
            pose = m
        elif (self._last_metrics is not None and self._last_face_t is not None
              and now - self._last_face_t <= self.cfg.pose_hold_s):
            # 丢脸后短时间内沿用最后一次头姿
            pose = self._last_metrics

        if pose is not None:
            d_pitch = pose["pitch"] - b.pitch
            d_yaw = pose["yaw"] - b.yaw
            down = self._down.update(d_pitch > self.cfg.down_delta_deg, dt)
            turn = self._turn.update(abs(d_yaw) > self.cfg.turn_delta_deg, dt)
            drowsy = self._drowsy.update(
                abs(d_pitch) < self.cfg.drowsy_pitch_tol_deg
                and pose["ear"] < b.ear * self.cfg.ear_ratio, dt)
        else:
            down = self._down.update(False, dt)
            turn = self._turn.update(False, dt)
            drowsy = self._drowsy.update(False, dt)

        if not present:
            new = State.AWAY
        elif drowsy:
            new = State.DROWSY
        elif turn:
            new = State.TURNED
        elif down:
            new = State.HEAD_DOWN
        else:
            new = State.FOCUSED
        if new is not self.state:
            self.state = new
            self._state_since = now
        return self.state

    def state_duration(self, now: float) -> float:
        return 0.0 if self._state_since is None else max(0.0, now - self._state_since)

    def describe_baseline(self) -> str:
        b = self.baseline
        if b is None:
            return "未校准"
        return (f"pitch {b.pitch:.1f}° yaw {b.yaw:.1f}° EAR {b.ear:.2f} "
                f"face_w {b.face_w:.2f}（样本 {b.samples} 帧，pitch 离散 {b.pitch_spread:.2f}°）")

def classify_instant(m: dict, baseline: Baseline | None, cfg: Config) -> State:
    """不看时间窗，直接按当前这一帧（或几帧的中位数）判状态。

    用于关窗后的低频看护：一次只取几帧，没有连续的时间序列可去抖。
    """
    if not m.get("face"):
        return State.AWAY
    if baseline is None:
        # 没有校准基线时退回绝对阈值，取自本机实测：
        # 正常 pitch≈9°、低头 28~32°、转头 yaw≈55°、正常 EAR≈0.29
        pitch, yaw, ear = m["pitch"], m["yaw"], m["ear"]
        if abs(yaw) > 35.0:
            return State.TURNED
        if abs(pitch) < 15.0 and ear < 0.18:
            return State.DROWSY
        if pitch > 21.0:
            return State.HEAD_DOWN
        return State.FOCUSED
    d_pitch = m["pitch"] - baseline.pitch
    d_yaw = m["yaw"] - baseline.yaw
    if abs(d_yaw) > cfg.turn_delta_deg:
        return State.TURNED
    if abs(d_pitch) < cfg.drowsy_pitch_tol_deg and m["ear"] < baseline.ear * cfg.ear_ratio:
        return State.DROWSY
    if d_pitch > cfg.down_delta_deg:
        return State.HEAD_DOWN
    return State.FOCUSED


def median_metrics(samples: list[dict]) -> dict:
    """把几帧指标合成一帧：有人脸的帧不足一半就算离座，否则各指标取中位数。"""
    faces = [m for m in samples if m.get("face")]
    if not faces or len(faces) * 2 < len(samples):
        return {"face": False}
    out: dict = {"face": True}
    for key in ("pitch", "yaw", "roll", "ear", "gaze_x", "gaze_y"):
        values = sorted(m[key] for m in faces if key in m)
        if values:
            out[key] = values[len(values) // 2]
    boxes = [m["bbox"] for m in faces if "bbox" in m]
    if boxes:
        out["bbox"] = tuple(sorted(b[i] for b in boxes)[len(boxes) // 2] for i in range(4))
    return out

