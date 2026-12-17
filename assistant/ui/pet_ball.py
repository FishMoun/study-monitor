"""悬浮球：一只住在玻璃球里的小猫。点一下弹出小窗，拖动可以挪位置。"""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget

from .assets import SpriteSet
from .theme import STATE_COLORS

SIZE = 118            # 悬浮球边长（逻辑像素）
MARGIN = 8           # 给阴影留的边
TICK_MS = 66         # 约 15 帧/秒

# 心情 -> 动作
MOOD_ANIM = {"idle": "idle", "busy": "run", "bounce": "jump", "happy": "jump", "sleep": "lie"}


class PetBall(QWidget):
    clicked = pyqtSignal()
    moved = pyqtSignal()
    drag_finished = pyqtSignal()
    menu_requested = pyqtSignal(QPoint)

    def __init__(self, sprites: SpriteSet, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(SIZE, SIZE)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("点我打开小窗 · 右键看菜单")

        self._sprites = sprites
        self._mood = "idle"
        self._base_mood = "idle"
        self._mood_until = 0.0
        self._state: str | None = None
        self._unread = 0
        self._t = 0.0
        self._press: QPoint | None = None
        self._dragged = False

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._advance)
        self._timer.start()

    # ---- 对外 ----
    def set_base_mood(self, mood: str) -> None:
        """平时的心情（由引擎状态决定）。"""
        if mood in MOOD_ANIM and mood != self._base_mood:
            self._base_mood = mood
            if not self._mood_until:
                self._mood = mood

    def flash(self, mood: str, seconds: float = 5.0) -> None:
        """临时换个心情，几秒后回到平时的心情。"""
        if mood in MOOD_ANIM:
            self._mood = mood
            self._mood_until = time.monotonic() + seconds

    def clear_flash(self) -> None:
        self._mood_until = 0.0
        self._mood = self._base_mood

    def set_state(self, state: str | None) -> None:
        """状态环的颜色。摄像头关着时传 None。"""
        if state != self._state:
            self._state = state
            self.update()

    def set_unread(self, count: int) -> None:
        if count != self._unread:
            self._unread = count
            self.update()

    @property
    def unread(self) -> int:
        return self._unread

    def center_global(self) -> QPoint:
        return self.mapToGlobal(self.rect().center())

    def top_center_global(self) -> QPoint:
        return self.mapToGlobal(QPoint(self.width() // 2, 0))

    # ---- 动画 ----
    def _advance(self) -> None:
        self._t += TICK_MS / 1000.0
        if self._mood_until and time.monotonic() >= self._mood_until:
            self._mood_until = 0.0
            self._mood = self._base_mood
        self.update()

    def _current_frame(self):
        name = MOOD_ANIM.get(self._mood, "idle")
        if name == "jump":
            frames = self._sprites.anim("jump_up").frames + self._sprites.anim("jump_fall").frames
            return frames[int(self._t * 10) % len(frames)]
        return self._sprites.anim(name).frame(self._t)

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(MARGIN, MARGIN, SIZE - 2 * MARGIN, SIZE - 2 * MARGIN)

        # 阴影
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 46))
        p.drawEllipse(rect.translated(0, 4))

        # 球体
        grad = QRadialGradient(QPointF(rect.center().x(), rect.top() + rect.height() * 0.3),
                               rect.width() * 0.8)
        grad.setColorAt(0.0, QColor("#FFFFFF"))
        grad.setColorAt(1.0, QColor("#F3ECDC"))
        p.setBrush(grad)
        p.drawEllipse(rect)

        # 状态环：摄像头开着时显示当前状态的颜色
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(STATE_COLORS.get(self._state, STATE_COLORS[None])), 4))
        p.drawEllipse(rect.adjusted(2, 2, -2, -2))

        # 小猫
        frame = self._current_frame()
        scale = min(rect.width() * 0.84 / frame.width(), rect.height() * 0.74 / frame.height())
        w, h = frame.width() * scale, frame.height() * scale
        lift = abs(math.sin(self._t * 6.0)) * rect.height() * 0.05 if self._mood in ("bounce", "happy") else 0.0
        x = rect.center().x() - w / 2
        y = rect.bottom() - h - rect.height() * 0.05 - lift
        p.drawPixmap(QRectF(x, y, w, h), frame, QRectF(frame.rect()))

        # 玻璃高光
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 120))
        p.drawEllipse(QRectF(rect.left() + rect.width() * 0.16, rect.top() + rect.height() * 0.10,
                             rect.width() * 0.30, rect.height() * 0.15))

        if self._mood == "sleep":
            self._draw_zzz(p, rect)
        elif self._mood == "busy":
            self._draw_dots(p, rect)

        # 未读红点
        if self._unread > 0:
            badge = QRectF(rect.right() - 22, rect.top() + 2, 20, 20)
            p.setBrush(QColor("#E5533D"))
            p.setPen(QPen(QColor("#FFFFFF"), 2))
            p.drawEllipse(badge)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
            p.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), str(min(self._unread, 99)))

    def _draw_zzz(self, p: QPainter, rect: QRectF) -> None:
        p.setPen(QColor(120, 130, 160, 210))
        for i in range(3):
            phase = (self._t * 0.6 + i * 0.33) % 1.0
            p.setFont(QFont("Segoe UI", 8 + i * 3, QFont.Weight.Bold))
            x = rect.center().x() + rect.width() * 0.14 + phase * 10
            y = rect.top() + rect.height() * 0.42 - phase * rect.height() * 0.26
            p.drawText(QRectF(x, y, 22, 22),
                       int(Qt.AlignmentFlag.AlignLeft) | int(Qt.AlignmentFlag.AlignVCenter), "Z")

    def _draw_dots(self, p: QPainter, rect: QRectF) -> None:
        n = int(self._t * 3) % 4
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            r = 3.2 if i < n else 2.2
            cx = rect.center().x() - 12 + i * 12
            cy = rect.top() + rect.height() * 0.22
            p.setBrush(QColor(90, 90, 90, 210))
            p.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))

    # ---- 鼠标 ----
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._dragged = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._press is None:
            return
        delta = event.globalPosition().toPoint() - self._press
        if not self._dragged and delta.manhattanLength() >= QApplication.startDragDistance():
            self._dragged = True
        if self._dragged:
            self.move(self.pos() + delta)
            self._press = event.globalPosition().toPoint()
            self.moved.emit()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        was_drag = self._dragged
        self._press = None
        self._dragged = False
        if was_drag:
            self.drag_finished.emit()
        else:
            self.clicked.emit()

    def contextMenuEvent(self, event) -> None:
        self.menu_requested.emit(event.globalPos())
        event.accept()
