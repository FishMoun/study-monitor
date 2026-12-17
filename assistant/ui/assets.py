"""宠物精灵表加载。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtGui import QPixmap


@dataclass
class Animation:
    frames: list[QPixmap]
    fps: int

    def frame(self, t: float) -> QPixmap:
        return self.frames[int(t * self.fps) % len(self.frames)]


class SpriteSet:
    def __init__(self, sprites_dir: str | Path):
        self.dir = Path(sprites_dir)
        meta = json.loads((self.dir / "sprites.json").read_text(encoding="utf-8"))
        self.anims: dict[str, Animation] = {}
        for name, m in meta.items():
            sheet = QPixmap(str(self.dir / m["file"]))
            if sheet.isNull():
                raise FileNotFoundError(f"读不到精灵表 {self.dir / m['file']}")
            w, h = m["w"], m["h"]
            frames = [sheet.copy(i * w, 0, w, h) for i in range(m["frames"])]
            self.anims[name] = Animation(frames, int(m["fps"]))

    def anim(self, name: str) -> Animation:
        return self.anims[name]

    @property
    def icon(self) -> QPixmap:
        return QPixmap(str(self.dir / "icon.png"))
