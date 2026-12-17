"""监控原型主程序。

用法（在工作区根目录）：
    .venv-mp\\Scripts\\python.exe -m study_monitor.app              # 带预览窗口
    .venv-mp\\Scripts\\python.exe -m study_monitor.app --no-preview --duration 60
    .venv-mp\\Scripts\\python.exe -m study_monitor.app --save-keyframes
"""
from __future__ import annotations

import argparse
import os
import threading
import time
from datetime import datetime

import cv2

from .alerts import AlertManager
from .camera import open_camera
from .config import Config
from .metrics import FaceMetrics
from .notify import notify
from .states import STATE_LABELS, State, StateMachine
from .storage import Storage
from .ui import render


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="学习/工作状态监控原型")
    p.add_argument("--camera", type=int, default=0, help="摄像头索引")
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--height", type=int, default=720)
    p.add_argument("--fps", type=float, default=10.0, help="每秒处理的帧数，越低越省 CPU")
    p.add_argument("--db", default="data/study_monitor.db")
    p.add_argument("--model", default="models/face_landmarker.task")
    p.add_argument("--duration", type=float, default=0.0, help="运行多少秒后自动结束，0 表示一直运行")
    p.add_argument("--calibrate", type=float, default=5.0, help="校准时长（秒）")
    p.add_argument("--no-preview", action="store_true", help="不显示预览窗口")
    p.add_argument("--no-sound", action="store_true", help="关闭提示音")
    p.add_argument("--save-keyframes", action="store_true", help="状态切换时保存一张画面（默认关闭）")
    return p


def config_from_args(args: argparse.Namespace) -> Config:
    return Config(
        camera_index=args.camera, width=args.width, height=args.height,
        process_fps=args.fps, db_path=args.db, model_path=args.model,
        calibrate_s=args.calibrate, duration_s=args.duration,
        preview=not args.no_preview, sound=not args.no_sound,
        save_keyframes=args.save_keyframes,
    )


def save_keyframe(frame, state: State, ts: datetime, cfg: Config) -> None:
    """用 imencode + Python 写文件：cv2.imwrite 在 Windows 上处理中文路径会乱码或静默失败。"""
    day_dir = os.path.join(cfg.keyframe_dir, ts.strftime("%Y%m%d"))
    os.makedirs(day_dir, exist_ok=True)
    path = os.path.join(day_dir, f"{ts:%H%M%S}_{state.value}.jpg")
    ok, buf = cv2.imencode(".jpg", frame)
    if ok:
        with open(path, "wb") as f:
            f.write(buf.tobytes())


def fmt_hms(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def run(cfg: Config) -> int:
    storage = Storage(cfg.db_path)
    session_id = storage.start_session()
    print(f"会话 #{session_id} 开始，数据库 {cfg.db_path}", flush=True)

    fm = FaceMetrics(cfg.model_path)
    sm = StateMachine(cfg)
    alerts = AlertManager(cfg)
    cap = open_camera(cfg.camera_index, cfg.width, cfg.height, cfg.camera_fps)

    if cfg.preview:
        cv2.namedWindow("学习状态监控", cv2.WINDOW_NORMAL)
        cv2.resizeWindow("学习状态监控", cfg.width, cfg.height)

    seg_state: State | None = None
    seg_id: int | None = None
    seg_start: datetime | None = None
    totals: dict[str, float] = {}
    baseline_logged = False
    last_attempts = 0

    def close_segment() -> None:
        nonlocal seg_id
        if seg_id is not None and seg_start is not None:
            end = datetime.now()
            dur = (end - seg_start).total_seconds()
            storage.close_segment(seg_id, end.isoformat(timespec="seconds"), dur)
            totals[seg_state.value] = totals.get(seg_state.value, 0.0) + dur
            seg_id = None

    period = 1.0 / cfg.process_fps if cfg.process_fps > 0 else 0.0
    next_process = time.time()
    t_start = time.time()
    ts_ms = 0
    failures = 0
    frames = 0
    fps_ema = 0.0
    last_process_t: float | None = None
    cpu_start = time.process_time()
    running = True

    try:
        while running:
            # 每帧都 read()，只对部分帧做关键点计算。
            # 实测（1280x720 MJPG）：每帧 read() 约 22% CPU；改用 grab()+retrieve()
            # 跳帧反而空转吃满一个核（110%），因为 DSHOW 的 grab() 是忙等。
            ok, frame = cap.read()
            now = time.time()
            if not ok or frame is None:
                failures += 1
                if failures > 30:
                    raise RuntimeError("摄像头连续读取失败")
                continue
            failures = 0
            if period > 0 and now < next_process:
                continue                      # 这帧只读不处理
            next_process = now + period
            frames += 1

            ts_ms += 100
            m, pts = fm.process(frame, ts_ms)
            prev_state = sm.state
            state = sm.update(m, now)

            if sm.calibration_attempts > last_attempts:
                last_attempts = sm.calibration_attempts
                print(f"[{datetime.now():%H:%M:%S}] 未检测到人脸，请坐到摄像头前"
                      f"（已等待 {last_attempts} 轮）", flush=True)

            if state is State.FOCUSED and prev_state is State.CALIBRATING and not baseline_logged:
                print(f"[{datetime.now():%H:%M:%S}] 校准完成：{sm.describe_baseline()}", flush=True)
                b = sm.baseline
                problems = []
                if b.ear < 0.2:
                    problems.append("眼睛几乎闭着或低着头（EAR 偏低）")
                if b.pitch_spread > 4.0:
                    problems.append("校准期间头部在动（pitch 离散大）")
                if problems:
                    print("[警告] 校准质量可能有问题：" + "、".join(problems)
                          + "。请正对屏幕坐好后重新校准（预览窗口按 c，或重启程序）。", flush=True)
                storage.set_baseline(session_id, {
                    "pitch": sm.baseline.pitch, "yaw": sm.baseline.yaw,
                    "ear": sm.baseline.ear, "face_w": sm.baseline.face_w,
                    "samples": sm.baseline.samples})
                baseline_logged = True

            if state is not seg_state:
                close_segment()
                seg_state = state
                seg_start = datetime.now()
                seg_id = storage.open_segment(session_id, state.value,
                                              seg_start.isoformat(timespec="seconds"))
                print(f"[{seg_start:%H:%M:%S}] 状态 → {STATE_LABELS[state]}", flush=True)
                if cfg.save_keyframes:
                    save_keyframe(frame, state, seg_start, cfg)

            for kind in alerts.update(state, sm.state_duration(now), now):
                storage.add_alert(session_id, kind)
                notify(kind, cfg.sound)

            if cfg.preview:
                disp = render(frame, m, pts, state, sm.state_duration(now),
                              sm.describe_baseline(), totals, fps_ema)
                cv2.imshow("学习状态监控", disp)
                key = cv2.waitKey(1) & 0xFF
                if key in (27, ord("q")):
                    running = False
                elif key == ord("c"):
                    sm.start_calibration(now)
                    baseline_logged = False
                    print(f"[{datetime.now():%H:%M:%S}] 重新校准，请正对屏幕坐好", flush=True)

            if last_process_t is not None:
                inst = 1.0 / max(1e-3, now - last_process_t)
                fps_ema = inst if fps_ema == 0 else fps_ema * 0.9 + inst * 0.1
            last_process_t = now

            if cfg.duration_s > 0 and now - t_start >= cfg.duration_s:
                running = False
    except KeyboardInterrupt:
        print("已中断", flush=True)
    finally:
        close_segment()
        storage.end_session(session_id)
        if cfg.preview:
            cv2.destroyAllWindows()
        cap.release()
        # MediaPipe 的 close() 在 Windows 上会阻塞约 40 秒，放到守护线程里做，不拖慢退出
        threading.Thread(target=fm.close, daemon=True).start()

        elapsed = time.time() - t_start
        cpu_pct = (time.process_time() - cpu_start) / max(1e-6, elapsed) * 100
        print(f"\n=== 会话 #{session_id} 结束，时长 {fmt_hms(elapsed)} ===")
        print(f"处理 {frames} 帧（{frames / max(1e-6, elapsed):.1f} FPS），"
              f"CPU 时间占比 {cpu_pct:.0f}%（单核满载=100%）")
        for st, sec in sorted(totals.items(), key=lambda kv: -kv[1]):
            label = STATE_LABELS[State(st)] if st in State._value2member_map_ else st
            pct = sec / elapsed * 100 if elapsed else 0
            print(f"{label:<6} {fmt_hms(sec)}  {pct:5.1f}%")
        storage.close()
    return 0


def main() -> int:
    args = build_parser().parse_args()
    return run(config_from_args(args))


if __name__ == "__main__":
    raise SystemExit(main())
