"""后台引擎：一个线程里跑摄像头、状态机、提醒和低频看护，通过 Bridge 把结果送给界面。

三种模式：
    realtime  小窗开着，摄像头连续取流，实时判定状态
    watch     小窗关着但看护没关，每隔几分钟开一次摄像头看一眼（不存画面）
    idle      看护已结束，摄像头不动，只跑提醒
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import queue
import threading
import time
from datetime import datetime, timedelta

import cv2
from PyQt6.QtGui import QImage

from study_monitor.alerts import AlertManager
from study_monitor.camera import open_camera
from study_monitor.metrics import FaceMetrics
from study_monitor.states import (STATE_LABELS, Baseline, State, StateMachine,
                                  classify_instant, median_metrics)

from .config import AssistantConfig
from .llm import (INSIGHT_SYSTEM, PARSE_SYSTEM, LLMError, OpenAICompatClient,
                  insight_user, parse_reminder_json, parse_user)
from .reminders import Reminder, is_due, next_due, parse
from .stats import build_stats, rule_insights

log = logging.getLogger("assistant.engine")

ALERT_TEXT = {
    "turned": "转头太久啦，回到屏幕前吧",
    "drowsy": "眼睛快睁不开啦，起来洗把脸",
    "sedentary": "坐了好久，站起来走两步",
}
WATER_TEXT = "该喝水啦"
POMODORO_TEXT = "番茄钟到点，休息一下"
NO_TIME_HINT = "没看懂时间，试试“25分钟后提醒我接水”或“每天8:30提醒我背单词”"


class Engine(threading.Thread):
    def __init__(self, cfg: AssistantConfig, store, settings, bridge, preview_dpr: float = 1.0):
        super().__init__(name="assistant-engine", daemon=True)
        self.cfg = cfg
        self.store = store
        self.settings = settings
        self.bridge = bridge
        self.preview_dpr = max(1.0, float(preview_dpr))
        self._monitor_cfg = cfg.monitor()
        self._cmd_q: queue.Queue = queue.Queue()
        self._async_q: queue.Queue = queue.Queue()
        self._wake = threading.Event()
        self._stop_ev = threading.Event()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="assistant-llm")

        self._want_realtime = False
        self._mode = "idle"
        self._cam_retry_at = 0.0
        self._last_cam_error_say_t = 0.0

        # 实时会话
        self._cap = None
        self._fm: FaceMetrics | None = None
        self._sm: StateMachine | None = None
        self._alerts: AlertManager | None = None
        self._session_id: int | None = None
        self._seg_id: int | None = None
        self._seg_state: State | None = None
        self._seg_start: datetime | None = None
        self._totals: dict[str, float] = {}
        self._ts_ms = 0
        self._failures = 0
        self._next_process = 0.0
        self._fps_ema = 0.0
        self._last_process_t: float | None = None
        self._last_metrics: dict | None = None
        self._last_state: State | None = None
        self._last_state_t = 0.0

        # 看图
        self._vision_busy = False
        self._ask_now = False
        self._last_vision_t = 0.0
        self._last_scene_t = 0.0
        self._last_head_down_vision_t = 0.0
        self._last_phone_alert_t = 0.0
        self._last_llm_error_say_t = 0.0
        self._llm_blocked = ""          # 最近一次模型调用失败的原因；配置变了才清掉

        # 低频看护与提醒
        self._watch_next = 0.0
        self._reminders: list[Reminder] = []
        self._water_due = 0.0
        self._pomodoro_due = 0.0
        self._status_t = 0.0

    # ------------------------------------------------------------------ 对外接口
    def submit(self, cmd: str, **kw) -> None:
        """从界面线程发一条命令。线程安全，立即返回。"""
        self._cmd_q.put((cmd, kw))
        self._wake.set()

    def stop(self) -> None:
        self._stop_ev.set()
        self._wake.set()

    # ------------------------------------------------------------------ 主循环
    def run(self) -> None:
        try:
            now = time.time()
            self._load_reminders()
            self._schedule_builtins(now)
            self._watch_next = now + self._watch_interval_s()   # 启动后先等一个间隔再看
            self.bridge.settings.emit(self.settings.snapshot())
            self._emit_reminders()
            self._emit_status(now)
            while not self._stop_ev.is_set():
                self._handle_commands()
                if self._stop_ev.is_set():
                    break
                now = time.time()
                self._sync_mode(now)
                if self._mode == "realtime":
                    self._realtime_frame()
                else:
                    self._background_step(now)
                self._drain_async()
                self._tick_reminders(time.time())
                now = time.time()
                if now - self._status_t >= 0.25:
                    self._emit_status(now)
        except Exception as exc:
            log.exception("引擎异常退出")
            self.bridge.say.emit("error", f"后台引擎出错：{exc}", "idle")
        finally:
            self._shutdown()

    def _sync_mode(self, now: float) -> None:
        before = self._mode
        if self._want_realtime:
            if self._mode != "realtime" and now >= self._cam_retry_at and self._enter_realtime(now):
                self._mode = "realtime"
        elif self._mode == "realtime":
            self._exit_realtime()
            self._mode = "watch" if self.settings.get("watch_enabled") else "idle"
            self._watch_next = time.time() + self._watch_interval_s()
            self.bridge.mode.emit(self._mode)
        else:
            want = "watch" if self.settings.get("watch_enabled") else "idle"
            if want != self._mode:
                self._mode = want
                if want == "watch":
                    self._watch_next = time.time() + self._watch_interval_s()
                self.bridge.mode.emit(self._mode)
        if self._mode != before:
            self._emit_status(time.time())      # 模式一变立刻刷新状态快照，不等下一个周期

    # ------------------------------------------------------------------ 实时模式
    def _enter_realtime(self, now: float) -> bool:
        try:
            if self._fm is None:
                self._fm = FaceMetrics(self.cfg.model_path)
            self._cap = open_camera(self.cfg.camera_index, self.cfg.width, self.cfg.height,
                                    self.cfg.camera_fps)
        except Exception as exc:
            log.warning("打开摄像头失败：%s", exc)
            self._cam_retry_at = now + 5.0
            if now - self._last_cam_error_say_t > 10.0:
                self._last_cam_error_say_t = now
                self.bridge.say.emit("error", f"摄像头打不开：{exc}", "idle")
            return False

        sm = StateMachine(self._monitor_cfg)
        saved = self.store.kv_get("baseline")
        if isinstance(saved, dict):
            try:
                sm.set_baseline(Baseline(**saved), now)
            except TypeError:
                log.warning("保存的基线格式不对，重新校准")
        self._sm = sm
        self._alerts = AlertManager(self._monitor_cfg)
        self._session_id = self.store.start_session()
        if sm.baseline is not None:
            self.store.set_baseline(self._session_id, self._baseline_dict(sm.baseline))
        self._seg_id = self._seg_state = self._seg_start = None
        self._totals = {}
        self._failures = 0
        self._next_process = 0.0
        self._last_process_t = None
        self._last_metrics = None
        self._last_scene_t = now
        self._last_vision_t = now - self.cfg.vision_min_gap_s
        self._last_head_down_vision_t = 0.0
        self.bridge.mode.emit("realtime")
        return True

    def _exit_realtime(self) -> None:
        self._close_segment()
        if self._session_id is not None:
            self.store.end_session(self._session_id)
            self._session_id = None
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                log.warning("释放摄像头时出错", exc_info=True)
            self._cap = None
        self._sm = None
        self._alerts = None

    def _realtime_frame(self) -> None:
        # 每帧都 read()，只对部分帧做关键点计算：DSHOW 的 grab() 是忙等，跳帧反而更费 CPU。
        ok, frame = self._cap.read()
        now = time.time()
        if not ok or frame is None:
            self._failures += 1
            if self._failures > 30:
                self.bridge.say.emit("error", "摄像头连续读取失败，已停止实时监测", "idle")
                self._want_realtime = False
                self._cam_retry_at = now + 10.0
            return
        self._failures = 0
        self._handle_commands()
        if not self._want_realtime or now < self._next_process:
            return
        self._next_process = now + 1.0 / self.cfg.process_fps
        self._process_frame(frame, now)

    def _process_frame(self, frame, now: float) -> None:
        self._ts_ms += 100
        try:
            m, _pts = self._fm.process(frame, self._ts_ms)
        except Exception:
            log.warning("关键点计算失败", exc_info=True)
            return
        self._last_metrics = m
        sm = self._sm
        prev = sm.state
        state = sm.update(m, now)
        self._last_state = state
        self._last_state_t = now

        if state is State.FOCUSED and prev is State.CALIBRATING:
            self._save_baseline()

        if state is not self._seg_state:
            self._close_segment()
            self._seg_state = state
            self._seg_start = datetime.now()
            self._seg_id = self.store.open_segment(self._session_id, state.value,
                                                   self._seg_start.isoformat(timespec="seconds"))

        for kind in self._alerts.update(state, sm.state_duration(now), now):
            self.store.add_alert(self._session_id, kind)
            self._beep()
            self.bridge.say.emit("alert", ALERT_TEXT.get(kind, kind), "bounce")

        self.bridge.frame.emit(self._to_qimage(frame, m))
        self._maybe_vision(frame, m, state, now)

        if self._last_process_t is not None:
            inst = 1.0 / max(1e-3, now - self._last_process_t)
            self._fps_ema = inst if self._fps_ema == 0 else self._fps_ema * 0.9 + inst * 0.1
        self._last_process_t = now

    def _close_segment(self) -> None:
        if self._seg_id is None or self._seg_start is None:
            return
        end = datetime.now()
        dur = (end - self._seg_start).total_seconds()
        self.store.close_segment(self._seg_id, end.isoformat(timespec="seconds"), dur)
        self._totals[self._seg_state.value] = self._totals.get(self._seg_state.value, 0.0) + dur
        self._seg_id = None

    def _save_baseline(self) -> None:
        data = self._baseline_dict(self._sm.baseline)
        self.store.kv_set("baseline", data)
        if self._session_id is not None:
            self.store.set_baseline(self._session_id, data)
        self.bridge.say.emit("info", "校准完成，我记住你的坐姿了", "happy")

    @staticmethod
    def _baseline_dict(b: Baseline) -> dict:
        return {"pitch": b.pitch, "yaw": b.yaw, "ear": b.ear, "face_w": b.face_w,
                "pitch_spread": b.pitch_spread, "samples": b.samples}

    def _baseline(self) -> Baseline | None:
        saved = self.store.kv_get("baseline")
        if not isinstance(saved, dict):
            return None
        try:
            return Baseline(**saved)
        except TypeError:
            return None

    def _to_qimage(self, frame, m: dict) -> QImage:
        w = int(round(self.cfg.preview_w * self.preview_dpr))
        h = int(round(self.cfg.preview_h * self.preview_dpr))
        small = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        if m.get("face"):
            x, y, bw, bh = m["bbox"]
            cv2.rectangle(small, (int(x * w), int(y * h)),
                          (int((x + bw) * w), int((y + bh) * h)), (255, 200, 0), 1)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        img = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        img.setDevicePixelRatio(self.preview_dpr)
        return img

    # ------------------------------------------------------------------ 让模型看图
    def _llm_ready(self) -> bool:
        return bool(self.settings.api_key()[0]) and not self._llm_blocked

    def _make_client(self) -> OpenAICompatClient:
        key, _ = self.settings.api_key()
        if not key:
            raise LLMError("还没有配置 API 密钥")
        return OpenAICompatClient(self.settings.get("llm_base_url"), key,
                                  self.settings.get("llm_model"))

    def _maybe_vision(self, frame, m: dict, state: State, now: float) -> None:
        if self._ask_now:
            self._ask_now = False
            if self._llm_ready():
                self._start_vision(frame, m, state, "manual", now, "realtime")
            else:
                self.bridge.toast.emit("还没有配置模型密钥，先在“设置”里填上")
            return
        if not self._llm_ready() or self._vision_busy:
            return
        if now - self._last_vision_t < self.cfg.vision_min_gap_s:
            return
        if (state is State.HEAD_DOWN and self._sm.state_duration(now) >= self.cfg.head_down_vision_s
                and now - self._last_head_down_vision_t >= self.cfg.head_down_repeat_s):
            # 低头可能是写字也可能是看手机，MediaPipe 分不开，让模型看一眼
            self._start_vision(frame, m, state, "head_down", now, "realtime")
        elif (self.settings.get("vision_realtime")
              and state not in (State.AWAY, State.CALIBRATING)
              and now - self._last_scene_t >= self.settings.get("scene_check_min") * 60):
            self._start_vision(frame, m, state, "scene", now, "realtime")

    def _start_vision(self, frame, m: dict, state: State, reason: str, now: float, mode: str) -> None:
        self._vision_busy = True
        self._last_vision_t = now
        if reason == "scene":
            self._last_scene_t = now
        elif reason == "head_down":
            self._last_head_down_vision_t = now
        jpeg = self._encode_vision(frame, m)
        summary = self._metrics_summary(m, state)
        self.bridge.llm_state.emit("busy")
        self._executor.submit(self._vision_job, jpeg, summary, state.value, mode, reason)

    def _encode_vision(self, frame, m: dict) -> bytes:
        w, h = self.cfg.vision_w, self.cfg.vision_h
        small = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        if self.settings.get("mask_face") and m.get("face"):
            x, y, bw, bh = m["bbox"]
            x0, y0 = max(0, int((x - bw * 0.35) * w)), max(0, int((y - bh * 0.35) * h))
            x1, y1 = min(w, int((x + bw * 1.35) * w)), min(h, int((y + bh * 1.35) * h))
            if x1 - x0 > 4 and y1 - y0 > 4:
                roi = small[y0:y1, x0:x1]
                small[y0:y1, x0:x1] = cv2.GaussianBlur(roi, (0, 0), sigmaX=max(8.0, (x1 - x0) / 6.0))
        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, self.cfg.vision_jpeg_quality])
        return buf.tobytes() if ok else b""

    def _metrics_summary(self, m: dict, state: State) -> str:
        label = STATE_LABELS[state]
        if not m.get("face"):
            return f"没有检测到人脸，状态判定为{label}。"
        b = self._sm.baseline if self._sm is not None else self._baseline()
        if b is not None:
            return (f"头姿相对基线 pitch {m['pitch'] - b.pitch:+.0f}°、yaw {m['yaw'] - b.yaw:+.0f}°，"
                    f"眼睛开合 EAR {m['ear']:.2f}（基线 {b.ear:.2f}），状态判定为{label}。")
        return (f"头姿 pitch {m.get('pitch', 0):.0f}°、yaw {m.get('yaw', 0):.0f}°，"
                f"眼睛开合 EAR {m.get('ear', 0):.2f}，状态判定为{label}。")

    def _vision_job(self, jpeg: bytes, summary: str, state_value: str, mode: str, reason: str) -> None:
        started = time.time()
        result, error, status, model = None, None, None, ""
        try:
            client = self._make_client()
            model = client.model
            result = client.vision(jpeg, summary)
        except LLMError as exc:
            error, status = str(exc), exc.status
        except Exception as exc:
            error = str(exc)
        self._async_q.put(("vision", {"summary": summary, "state": state_value, "mode": mode,
                                      "reason": reason, "result": result, "model": model,
                                      "status": status},
                           error, int((time.time() - started) * 1000)))

    def _drain_async(self) -> None:
        while True:
            try:
                kind, payload, error, latency = self._async_q.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "vision":
                    self._on_vision(payload, error, latency)
                elif kind == "parse":
                    self._on_parse(payload, error, latency)
                elif kind == "insight":
                    self._on_insight(payload, error, latency)
                elif kind == "test":
                    self._on_test(payload, error, latency)
            except Exception:
                log.exception("处理异步结果 %s 失败", kind)

    def _on_vision(self, payload: dict, error: str | None, latency: int) -> None:
        self._vision_busy = False
        result = payload["result"]
        self.bridge.llm_state.emit("error" if error else "idle")
        self.store.add_llm_log("vision", payload["model"], payload["summary"],
                               result.raw if result is not None else (error or ""),
                               latency, error is None)
        if error:
            if payload.get("status") in (401, 402, 403):
                self._llm_blocked = error      # 密钥或额度有问题，不再反复请求
            now = time.time()
            if now - self._last_llm_error_say_t > 300:
                self._last_llm_error_say_t = now
                self.bridge.say.emit("error", f"模型没看成：{error}", "idle")
            return
        self._llm_blocked = ""
        state = payload["state"]
        if payload["mode"] == "watch":
            self.store.add_watch_tick(state, result.activity, result.say, result.notable)
            self.bridge.watch_tick.emit({
                "state": state, "state_label": STATE_LABELS.get(State(state), state),
                "activity": result.activity, "say": result.say, "notable": result.notable})
        if result.say:
            self.bridge.say.emit("llm", result.say, "bounce" if result.notable else "happy")
        if result.notable and result.activity == "看手机":
            now = time.time()
            if now - self._last_phone_alert_t >= self.cfg.phone_alert_cooldown_s:
                self._last_phone_alert_t = now
                if self._session_id is not None:
                    self.store.add_alert(self._session_id, "phone")
                self._beep()

    # ------------------------------------------------------------------ 低频看护
    def _background_step(self, now: float) -> None:
        if self._mode == "watch" and now >= self._watch_next:
            self._watch_next = now + self._watch_interval_s()
            self._watch_tick(now)
        self._wake.wait(0.25)
        self._wake.clear()

    def _watch_tick(self, now: float) -> None:
        """开摄像头读十几帧（约半秒），判定一次状态，然后立刻释放。画面不落盘。"""
        try:
            if self._fm is None:
                self._fm = FaceMetrics(self.cfg.model_path)
            cap = open_camera(self.cfg.camera_index, self.cfg.width, self.cfg.height,
                              self.cfg.camera_fps)
        except Exception as exc:
            log.warning("看护时打开摄像头失败：%s", exc)
            self.bridge.say.emit("error", f"看护时摄像头打不开：{exc}", "idle")
            return
        try:
            frames = []
            total = self.cfg.watch_warmup_frames + self.cfg.watch_sample_frames
            for i in range(total):
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                if i >= self.cfg.watch_warmup_frames:
                    frames.append(frame)
        finally:
            cap.release()
        if not frames:
            self.bridge.say.emit("error", "看护时没读到画面", "idle")
            return

        samples = []
        try:
            for frame in frames:
                self._ts_ms += 100
                m, _ = self._fm.process(frame, self._ts_ms)
                samples.append(m)
        except Exception:
            log.warning("看护时关键点计算失败", exc_info=True)
            self.bridge.say.emit("error", "看护时人脸检测出错", "idle")
            return
        m = median_metrics(samples)
        state = classify_instant(m, self._baseline(), self._monitor_cfg)
        self._last_state = state
        self._last_state_t = now
        if self._llm_ready():
            self._start_vision(frames[-1], m, state, "watch", now, "watch")
        else:
            self.store.add_watch_tick(state.value, "", "", False)
            self.bridge.watch_tick.emit({"state": state.value, "state_label": STATE_LABELS[state],
                                         "activity": "", "say": "", "notable": False})

    # ------------------------------------------------------------------ 提醒
    def _watch_interval_s(self) -> float:
        return float(self.settings.get("watch_interval_min") * 60)

    def _schedule_builtins(self, now: float) -> None:
        self._water_due = now + self.settings.get("water_interval_min") * 60
        self._pomodoro_due = now + self.settings.get("pomodoro_interval_min") * 60

    def _load_reminders(self) -> None:
        self._reminders = []
        now = datetime.now()
        for row in self.store.list_reminders():
            rem = Reminder(
                text=row["text"], due_at=datetime.fromisoformat(row["due_at"]),
                repeat=row["repeat"], interval_s=row["interval_s"], enabled=bool(row["enabled"]),
                id=row["id"],
                last_fired_at=datetime.fromisoformat(row["last_fired_at"]) if row["last_fired_at"] else None)
            if rem.repeat == "interval" and rem.due_at < now:
                # 程序没开的时候错过的间隔提醒：重新计时，不补提醒
                rem.due_at = now + timedelta(seconds=rem.interval_s or 60)
                self.store.update_reminder(rem.id, due_at=rem.due_at.isoformat(timespec="seconds"))
            self._reminders.append(rem)

    def _emit_reminders(self) -> None:
        items = [r.to_dict() for r in sorted(self._reminders, key=lambda r: r.due_at)]
        items.append(Reminder(WATER_TEXT, datetime.fromtimestamp(self._water_due), "interval",
                              self.settings.get("water_interval_min") * 60,
                              bool(self.settings.get("water_enabled")), source="water").to_dict())
        items.append(Reminder(POMODORO_TEXT, datetime.fromtimestamp(self._pomodoro_due), "interval",
                              self.settings.get("pomodoro_interval_min") * 60,
                              bool(self.settings.get("pomodoro_enabled")), source="pomodoro").to_dict())
        self.bridge.reminders.emit(items)

    def _tick_reminders(self, now: float) -> None:
        now_dt = datetime.fromtimestamp(now)
        for rem in list(self._reminders):
            if is_due(rem, now_dt):
                self._fire_reminder(rem, now_dt)
        if self.settings.get("water_enabled") and now >= self._water_due:
            self._water_due = now + self.settings.get("water_interval_min") * 60
            self._fire_builtin(WATER_TEXT)
        if self.settings.get("pomodoro_enabled") and now >= self._pomodoro_due:
            self._pomodoro_due = now + self.settings.get("pomodoro_interval_min") * 60
            self._fire_builtin(POMODORO_TEXT)

    def _fire_reminder(self, rem: Reminder, now: datetime) -> None:
        self._beep()
        self.bridge.say.emit("reminder", rem.text, "bounce")
        nxt = next_due(rem, now)
        if nxt is None:
            self.store.delete_reminder(rem.id)
            self._reminders = [r for r in self._reminders if r.id != rem.id]
        else:
            rem.due_at, rem.last_fired_at = nxt, now
            self.store.update_reminder(rem.id, due_at=nxt.isoformat(timespec="seconds"),
                                       last_fired_at=now.isoformat(timespec="seconds"))
        self._emit_reminders()

    def _fire_builtin(self, text: str) -> None:
        self._beep()
        self.bridge.say.emit("reminder", text, "bounce")
        self._emit_reminders()

    def _add_reminder(self, rem: Reminder) -> None:
        rem.id = self.store.add_reminder(rem.text, rem.due_at.isoformat(timespec="seconds"),
                                         rem.repeat, rem.interval_s)
        self._reminders.append(rem)
        self._emit_reminders()
        self.bridge.toast.emit(f"已添加：{rem.text}（{rem.due_at:%m月%d日 %H:%M}）")

    def _beep(self) -> None:
        if not self.settings.get("sound"):
            return
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass

    # ------------------------------------------------------------------ 命令
    def _handle_commands(self) -> None:
        while True:
            try:
                cmd, kw = self._cmd_q.get_nowait()
            except queue.Empty:
                return
            try:
                self._dispatch(cmd, kw)
            except Exception as exc:
                log.exception("命令 %s 执行失败", cmd)
                self.bridge.toast.emit(f"操作失败：{exc}")

    def _dispatch(self, cmd: str, kw: dict) -> None:
        if cmd == "open_panel":
            self._want_realtime = True
        elif cmd == "close_panel":
            self._want_realtime = False
        elif cmd == "set_setting":
            key, value = kw["key"], kw["value"]
            self.settings.set(key, value)
            if key in ("watch_enabled", "watch_interval_min"):
                self._watch_next = time.time() + self._watch_interval_s()
            elif key in ("water_enabled", "water_interval_min",
                         "pomodoro_enabled", "pomodoro_interval_min"):
                self._schedule_builtins(time.time())
            elif key in ("llm_base_url", "llm_model"):
                self._llm_blocked = ""
            self.bridge.settings.emit(self.settings.snapshot())
            self._emit_reminders()
        elif cmd == "set_api_key":
            self.settings.set_api_key(kw.get("key"))
            self._llm_blocked = ""
            self.bridge.settings.emit(self.settings.snapshot())
            self.bridge.toast.emit("密钥已保存" if kw.get("key") else "密钥已清除")
        elif cmd == "add_reminder":
            text = str(kw.get("text", "")).strip()
            now = datetime.now()
            rem = parse(text, now)
            if rem is not None:
                self._add_reminder(rem)
            elif self._llm_ready():
                self._executor.submit(self._parse_job, text, now)   # 规则没看懂，让模型解析
            else:
                self.bridge.toast.emit(NO_TIME_HINT)
        elif cmd == "delete_reminder":
            rid = int(kw["id"])
            self.store.delete_reminder(rid)
            self._reminders = [r for r in self._reminders if r.id != rid]
            self._emit_reminders()
        elif cmd == "toggle_reminder":
            rid, enabled = int(kw["id"]), bool(kw["enabled"])
            self.store.update_reminder(rid, enabled=1 if enabled else 0)
            for rem in self._reminders:
                if rem.id == rid:
                    rem.enabled = enabled
            self._emit_reminders()
        elif cmd == "recalibrate":
            self.store.kv_set("baseline", None)
            if self._sm is not None:
                self._sm.start_calibration(time.time())
                self.bridge.toast.emit("重新校准：请正对屏幕坐好，保持 5 秒")
            else:
                self.bridge.toast.emit("下次打开小窗时会重新校准")
        elif cmd == "ask_now":
            if self._mode == "realtime":
                self._ask_now = True
            else:
                self._watch_tick(time.time())
        elif cmd == "insight":
            self._start_insight()
        elif cmd == "test_llm":
            self._start_test()
        elif cmd == "quit":
            self.stop()
        else:
            log.warning("未知命令：%s", cmd)

    def _parse_job(self, text: str, now: datetime) -> None:
        started = time.time()
        rem, error, model = None, None, ""
        try:
            client = self._make_client()
            model = client.model
            rem = parse_reminder_json(client.text(PARSE_SYSTEM, parse_user(text, now), max_tokens=160))
        except Exception as exc:
            error = str(exc)
        self._async_q.put(("parse", {"text": text, "reminder": rem, "model": model},
                           error, int((time.time() - started) * 1000)))

    def _on_parse(self, payload: dict, error: str | None, latency: int) -> None:
        rem = payload["reminder"]
        self.store.add_llm_log("parse", payload["model"], payload["text"],
                               rem.text if rem else "", latency, error is None and rem is not None)
        if rem is None:
            self.bridge.toast.emit(NO_TIME_HINT)
            return
        self._add_reminder(rem)

    def _start_insight(self) -> None:
        stats = build_stats(self.store, days=7)
        self.bridge.llm_state.emit("busy")
        self._executor.submit(self._insight_job, stats)

    def _insight_job(self, stats: dict) -> None:
        started = time.time()
        text, error, model = None, None, ""
        try:
            client = self._make_client()
            model = client.model
            text = client.text(INSIGHT_SYSTEM, insight_user(stats), max_tokens=300)
            if len(text) < 8:
                text = None
        except Exception as exc:
            error = str(exc)
        self._async_q.put(("insight", {"stats": stats, "text": text, "model": model},
                           error, int((time.time() - started) * 1000)))

    def _on_insight(self, payload: dict, error: str | None, latency: int) -> None:
        self.bridge.llm_state.emit("error" if error else "idle")
        text = payload["text"]
        if text:
            self.store.add_llm_log("insight", payload["model"],
                                   json.dumps(payload["stats"], ensure_ascii=False), text, latency, True)
        else:
            text = "\n".join(rule_insights(payload["stats"]))   # 没有模型或模型没答好时用规则版
        self.store.add_insight(datetime.now().strftime("%Y-%m-%d"), text)
        self.bridge.say.emit("insight", text, "happy")

    def _start_test(self) -> None:
        if not self.settings.api_key()[0]:
            self.bridge.toast.emit("还没有配置 API 密钥")
            return
        self.bridge.llm_state.emit("busy")
        self._executor.submit(self._test_job)

    def _test_job(self) -> None:
        started = time.time()
        out, error, model = "", None, ""
        try:
            client = self._make_client()
            model = client.model
            out = client.text("你是一只小猫助手。", "请只回复两个字：收到", max_tokens=40)
        except Exception as exc:
            error = str(exc)
        self._async_q.put(("test", {"out": out, "model": model},
                           error, int((time.time() - started) * 1000)))

    def _on_test(self, payload: dict, error: str | None, latency: int) -> None:
        self.bridge.llm_state.emit("error" if error else "idle")
        if error:
            self.bridge.toast.emit(f"连接失败：{error}")
        else:
            self.bridge.toast.emit(f"连接成功：{payload['model']} 回复“{payload['out'][:20]}”，"
                                   f"耗时 {latency} 毫秒")

    # ------------------------------------------------------------------ 状态快照与收尾
    def _emit_status(self, now: float) -> None:
        self._status_t = now
        sm = self._sm
        state = self._last_state
        m = self._last_metrics
        b = sm.baseline if sm is not None else self._baseline()
        metrics = None
        if m is not None and m.get("face"):
            metrics = {"pitch": m.get("pitch", 0.0), "yaw": m.get("yaw", 0.0), "ear": m.get("ear", 0.0),
                       "d_pitch": (m["pitch"] - b.pitch) if b is not None else None,
                       "d_yaw": (m["yaw"] - b.yaw) if b is not None else None}
        if sm is not None:
            baseline_text = sm.describe_baseline()
        elif b is not None:
            baseline_text = f"pitch {b.pitch:.1f}° yaw {b.yaw:.1f}° EAR {b.ear:.2f}（上次校准）"
        else:
            baseline_text = "未校准"
        if not self.settings.api_key()[0]:
            llm = "disabled"
        elif self._vision_busy:
            llm = "busy"
        elif self._llm_blocked:
            llm = "error"
        else:
            llm = "idle"
        self.bridge.status.emit({
            "mode": self._mode,
            "camera_on": self._mode == "realtime",
            "state": state.value if state is not None else None,
            "state_label": STATE_LABELS[state] if state is not None else "—",
            "state_dur": (max(0.0, now - self._last_state_t)
                          if state is not None and self._mode == "realtime" else 0.0),
            "calibrating": sm is not None and sm.state is State.CALIBRATING,
            "face": bool(m and m.get("face")),
            "metrics": metrics,
            "baseline": baseline_text,
            "totals": dict(self._totals),
            "fps": self._fps_ema,
            "watch_enabled": bool(self.settings.get("watch_enabled")),
            "watch_interval_min": self.settings.get("watch_interval_min"),
            "next_watch_in_s": max(0.0, self._watch_next - now) if self._mode == "watch" else None,
            "llm": llm,
            "llm_error": self._llm_blocked,
        })

    def _shutdown(self) -> None:
        self._exit_realtime()
        if self._fm is not None:
            fm, self._fm = self._fm, None
            # MediaPipe 的 close() 在 Windows 上会阻塞约 40 秒，放守护线程里做，不拖慢退出
            threading.Thread(target=fm.close, daemon=True).start()
        self._executor.shutdown(wait=False, cancel_futures=True)
        try:
            self.store.close()
        except Exception:
            pass
