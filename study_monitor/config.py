"""可调参数。命令行参数会覆盖这里的默认值。"""
from dataclasses import dataclass


@dataclass
class Config:
    # 采集
    camera_index: int = 0
    width: int = 1280
    height: int = 720
    camera_fps: int = 30
    process_fps: float = 10.0          # 每秒处理的帧数，越低越省 CPU
    model_path: str = "models/face_landmarker.task"

    # 存储
    db_path: str = "data/study_monitor.db"
    keyframe_dir: str = "data/keyframes"
    save_keyframes: bool = False        # 默认不保存任何画面

    # 校准
    calibrate_s: float = 5.0

    # 判定阈值（相对校准基线）
    down_delta_deg: float = 12.0        # pitch 高出基线多少度算低头（实测差约 22 度）
    turn_delta_deg: float = 30.0        # yaw 偏离基线多少度算转头（实测约 55 度）
    drowsy_pitch_tol_deg: float = 10.0  # 只有头姿接近基线时才判困倦，避免低头误报
    ear_ratio: float = 0.6              # EAR 低于基线的这个比例算闭眼

    # 丢脸后沿用最后一次头姿的时长。转头时人脸会时有时无，
    # 如果一丢脸就判"不满足"，转头状态永远进不去（实测验证过）。
    pose_hold_s: float = 3.0

    # 去抖时间窗（秒）
    down_enter_s: float = 2.0
    down_exit_s: float = 1.5
    turn_enter_s: float = 2.0
    turn_exit_s: float = 1.5
    away_enter_s: float = 5.0           # 转头会短暂丢脸，所以离座要等久一点
    away_exit_s: float = 1.0
    drowsy_enter_s: float = 5.0
    drowsy_exit_s: float = 3.0

    # 提醒
    turn_alert_s: float = 20.0
    drowsy_alert_s: float = 10.0
    sedentary_min: float = 45.0
    alert_cooldown_s: float = 60.0
    sedentary_cooldown_s: float = 1200.0
    sound: bool = True
    preview: bool = True
    duration_s: float = 0.0             # 0 表示一直运行
