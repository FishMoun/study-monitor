"""桌面助手的路径与默认参数。判定阈值沿用 study_monitor.config.Config。"""
from __future__ import annotations

from dataclasses import dataclass

from study_monitor.config import Config


@dataclass
class AssistantConfig:
    # 采集
    camera_index: int = 0
    width: int = 1280
    height: int = 720
    camera_fps: int = 30
    process_fps: float = 10.0
    model_path: str = "models/face_landmarker.task"

    # 存储与资源
    db_path: str = "data/study_monitor.db"
    secret_path: str = "data/llm_secret.json"
    log_path: str = "data/assistant.log"
    sprites_dir: str = "assistant/assets/sprites"

    # 小窗预览
    preview_w: int = 336
    preview_h: int = 189

    # 上传给模型的画面
    vision_w: int = 640
    vision_h: int = 360
    vision_jpeg_quality: int = 80

    # 看图节奏（秒）
    head_down_vision_s: float = 8.0      # 低头持续多久后让模型看一眼（分清写字还是看手机）
    head_down_repeat_s: float = 180.0    # 同一次低头多久后才再看
    vision_min_gap_s: float = 30.0       # 任意两次看图的最短间隔
    phone_alert_cooldown_s: float = 300.0

    # 低频看护：先丢弃 warmup 帧等自动曝光稳定，再取 sample 帧
    watch_warmup_frames: int = 14
    watch_sample_frames: int = 4

    def monitor(self) -> Config:
        """给状态机和提醒管理器用的配置（不保存画面、不弹 OpenCV 预览）。"""
        return Config(
            camera_index=self.camera_index, width=self.width, height=self.height,
            camera_fps=self.camera_fps, process_fps=self.process_fps,
            model_path=self.model_path, db_path=self.db_path,
            preview=False, save_keyframes=False,
        )
