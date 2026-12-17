"""助手设置：存在 SQLite 的 kv 表里；API 密钥单独放一个不进仓库的文件。"""
from __future__ import annotations

import json
import os
from typing import Any

DEFAULTS: dict[str, Any] = {
    "sound": True,
    "watch_enabled": True,            # 关窗后是否继续低频看护
    "watch_interval_min": 10,         # 5 / 10 / 30 / 60
    "water_enabled": True,
    "water_interval_min": 60,
    "pomodoro_enabled": False,
    "pomodoro_interval_min": 25,
    "vision_realtime": True,          # 实时模式下是否让模型例行看图
    "scene_check_min": 5,             # 实时模式下每隔几分钟例行看一眼
    "mask_face": False,               # 上传前给人脸打码
    "llm_base_url": "https://api.deepseek.com",
    "llm_model": "deepseek-flash",
    "ball_pos": None,                 # [x, y]
}

WATCH_INTERVALS = (5, 10, 30, 60)
WATER_INTERVALS = (30, 45, 60, 90)
POMODORO_INTERVALS = (15, 25, 45, 60)
ENV_KEYS = ("DEEPSEEK_API_KEY", "LLM_API_KEY")


class Settings:
    """读改设置。snapshot() 给界面用，里面只有"密钥配没配"，没有密钥本身。"""

    def __init__(self, store, secret_path: str):
        self._store = store
        self._secret_path = secret_path
        self._values = dict(DEFAULTS)
        for key in DEFAULTS:
            saved = store.kv_get(key)
            if saved is not None:
                self._values[key] = saved
        self._normalize()

    def _normalize(self) -> None:
        for key, choices in (("watch_interval_min", WATCH_INTERVALS),
                             ("water_interval_min", WATER_INTERVALS),
                             ("pomodoro_interval_min", POMODORO_INTERVALS)):
            if self._values[key] not in choices:
                self._values[key] = DEFAULTS[key]

    def get(self, key: str) -> Any:
        return self._values[key]

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise KeyError(f"未知设置项：{key}")
        self._values[key] = value
        self._store.kv_set(key, value)
        self._normalize()

    def snapshot(self) -> dict:
        data = dict(self._values)
        key, source = self.api_key()
        data["api_key_set"] = bool(key)
        data["api_key_source"] = source
        return data

    def api_key(self) -> tuple[str, str]:
        """返回 (密钥, 来源)。先看环境变量，再看本地文件。"""
        for name in ENV_KEYS:
            value = os.environ.get(name, "").strip()
            if value:
                return value, f"env:{name}"
        value = self._read_secret()
        return value, ("file" if value else "")

    def set_api_key(self, key: str | None) -> None:
        """保存或清除密钥。传空串或 None 表示清除。"""
        if not key:
            if os.path.exists(self._secret_path):
                os.remove(self._secret_path)
            return
        os.makedirs(os.path.dirname(os.path.abspath(self._secret_path)), exist_ok=True)
        with open(self._secret_path, "w", encoding="utf-8") as f:
            json.dump({"api_key": key}, f)

    def _read_secret(self) -> str:
        try:
            with open(self._secret_path, encoding="utf-8") as f:
                return str(json.load(f).get("api_key", "")).strip()
        except (OSError, ValueError, AttributeError):
            return ""
