"""悬浮球旁边的小气泡：提醒、模型点评都从这里冒出来。点一下就收起。"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from .theme import BORDER, TEXT

MAX_W = 250
PAD = 12
TAIL = 9


class Bubble(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._label = QLabel(self)
        self._label.setWordWrap(True)
        self._label.setFixedWidth(MAX_W - 2 * PAD)
        self._label.setFont(QFont("Microsoft YaHei UI", 10))
        self._label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        self._tail_down = True
        self._tail_x = MAX_W / 2
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_text(self, text: str, anchor: QPoint, seconds: int = 6) -> None:
        """anchor 是悬浮球顶部的中点。气泡默认飘在球的上方，放不下就放到下方。"""
        self._label.setText(text)
        self._label.adjustSize()
        h = self._label.height() + 2 * PAD + TAIL
        self.resize(MAX_W, h)
        screen = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = max(geo.left() + 6, min(anchor.x() - MAX_W // 2, geo.right() - MAX_W - 6))
        if anchor.y() - h - 6 >= geo.top() + 6:
            self._tail_down = True
            y = anchor.y() - h - 6
        else:
            self._tail_down = False
            y = anchor.y() + 130
        self._tail_x = anchor.x() - x
        self._label.move(PAD, (TAIL if self._tail_down else 0) + PAD - 2)
        self.move(x, y)
        self.show()
        self.raise_()
        self._timer.start(max(3, seconds) * 1000)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(1, TAIL if self._tail_down else 1, self.width() - 2, self.height() - TAIL - 2)
        tx = max(18.0, min(float(self._tail_x), self.width() - 18.0))
        if self._tail_down:
            base_y, tip_y = body.bottom() - 1, body.bottom() + TAIL
        else:
            base_y, tip_y = body.top() + 1, body.top() - TAIL
        tail = QPolygonF([QPointF(tx - TAIL, base_y), QPointF(tx + TAIL, base_y), QPointF(tx, tip_y)])

        p.setPen(QPen(QColor(BORDER), 1.5))
        p.setBrush(QColor("#FFFFFF"))
        p.drawPolygon(tail)
        p.drawRoundedRect(body, 12, 12)
        # 盖掉尾巴根部那段边框，让气泡和尾巴连成一体
        p.setPen(QPen(QColor("#FFFFFF"), 2.5))
        p.drawLine(QPointF(tx - TAIL + 1.5, base_y), QPointF(tx + TAIL - 1.5, base_y))

    def mousePressEvent(self, event) -> None:
        self.hide()
