"""预览窗口绘制。中文用 PIL 渲染（OpenCV 自带字体不支持中文）。"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .metrics import L_EYE, L_IRIS, R_EYE, R_IRIS
from .states import STATE_LABELS, State

FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
_FONT_CACHE: dict[int, ImageFont.FreeTypeFont] = {}


def _font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _FONT_CACHE:
        _FONT_CACHE[size] = ImageFont.truetype(FONT_PATH, size)
    return _FONT_CACHE[size]


def _text(draw: ImageDraw.ImageDraw, xy, text, size, fill):
    draw.text(xy, text, font=_font(size), fill=fill, stroke_width=3, stroke_fill=(0, 0, 0))


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def render(frame: np.ndarray, m: dict, pts: np.ndarray | None, state: State,
           state_dur: float, baseline_text: str, totals: dict, fps: float) -> np.ndarray:
    out = frame.copy()
    if m.get("face") and pts is not None:
        for idx in R_EYE + L_EYE:
            cv2.circle(out, (int(pts[idx][0]), int(pts[idx][1])), 2, (0, 255, 0), -1)
        for idx in (R_IRIS, L_IRIS):
            cv2.circle(out, (int(pts[idx][0]), int(pts[idx][1])), 3, (0, 0, 255), -1)
        x, y, w, h = m["bbox"]
        H, W = out.shape[:2]
        cv2.rectangle(out, (int(x * W), int(y * H)), (int((x + w) * W), int((y + h) * H)),
                      (255, 200, 0), 2)

    img = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(img)
    colors = {
        State.FOCUSED: (0, 255, 120), State.HEAD_DOWN: (255, 220, 0),
        State.TURNED: (255, 140, 0), State.DROWSY: (255, 80, 80),
        State.AWAY: (160, 160, 160), State.CALIBRATING: (120, 200, 255),
    }
    _text(d, (24, 20), f"{STATE_LABELS[state]}  {_fmt(state_dur)}", 46, colors[state])
    if m.get("face"):
        _text(d, (24, 84), f"pitch {m.get('pitch', 0):6.1f}  yaw {m.get('yaw', 0):6.1f}  "
                           f"EAR {m.get('ear', 0):.2f}  face_w {m['bbox'][2]:.2f}", 26, (255, 255, 255))
    else:
        _text(d, (24, 84), "画面中没有人脸", 26, (200, 200, 200))
    _text(d, (24, 120), f"基线 {baseline_text}", 22, (200, 220, 255))
    _text(d, (24, 150), f"处理 {fps:.1f} FPS", 22, (200, 220, 255))

    y = frame.shape[0] - 40 - 30 * len(totals)
    _text(d, (24, y - 34), "本次会话", 24, (255, 255, 255))
    for st, sec in sorted(totals.items(), key=lambda kv: -kv[1]):
        label = STATE_LABELS.get(State(st), st) if st in State._value2member_map_ else st
        _text(d, (24, y), f"{label:<6} {_fmt(sec)}", 24, (230, 230, 230))
        y += 30
    _text(d, (frame.shape[1] - 330, frame.shape[0] - 40), "q 退出   c 重新校准", 22, (200, 200, 200))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
