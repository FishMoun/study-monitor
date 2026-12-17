"""小窗：摄像头预览、状态详情、提醒、设置。

点悬浮球时弹出来。一显示就通知引擎开摄像头（实时模式），一隐藏就通知引擎关掉，
之后按设置的间隔低频看护。
"""
from __future__ import annotations

import time
from datetime import datetime

from PyQt6.QtCore import (QEasingCurve, QPoint, QPropertyAnimation, QRectF, QSize, Qt,
                          QTimer, pyqtSignal)
from PyQt6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame,
                             QGraphicsDropShadowEffect, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QPushButton, QScrollArea, QTabWidget,
                             QToolButton, QVBoxLayout, QWidget)

from study_monitor.states import STATE_LABELS, State

from .assets import SpriteSet
from .pet_ball import MOOD_ANIM
from .theme import STATE_COLORS, SUBTLE, stylesheet

PANEL_W, PANEL_H = 400, 660
SHADOW = 16                 # 给阴影留的边
PREVIEW_W, PREVIEW_H = 336, 189
FOOTER_HINT = "画面只在本机处理，默认不保存"
FLASH_SECONDS = 5.0
TOTAL_STATES = (State.FOCUSED, State.HEAD_DOWN, State.TURNED, State.DROWSY, State.AWAY)


def fmt_duration(seconds: float) -> str:
    """12 秒 / 3 分 05 秒 / 1 小时 5 分"""
    s = int(max(0.0, float(seconds)))
    if s < 60:
        return f"{s} 秒"
    if s < 3600:
        return f"{s // 60} 分 {s % 60:02d} 秒"
    return f"{s // 3600} 小时 {s % 3600 // 60} 分"


def fmt_short(seconds: float) -> str:
    """累计时长用的短写法：45秒 / 12分"""
    s = int(max(0.0, float(seconds)))
    return f"{s // 60}分" if s >= 60 else f"{s}秒"


def fmt_totals(totals: dict) -> str:
    parts = []
    for state in TOTAL_STATES:
        sec = float(totals.get(state.value, 0.0))
        if sec >= 1:
            parts.append(f"{STATE_LABELS[state]} {fmt_short(sec)}")
    return " · ".join(parts)


def fmt_delta(value) -> str:
    return "" if value is None else f"（{float(value):+.1f}°）"


def fmt_when(item: dict, now: datetime) -> str:
    """提醒行下面那行小字：重复方式、到点时间、还有多久。"""
    try:
        due = datetime.fromisoformat(str(item.get("due_at")))
    except (TypeError, ValueError):
        return ""
    parts = []
    repeat = item.get("repeat")
    if repeat == "daily":
        parts.append("每天")
    elif repeat == "interval":
        secs = int(item.get("interval_s") or 0)
        parts.append(f"每 {secs // 60} 分钟" if secs >= 60 and secs % 60 == 0 else f"每 {secs} 秒")
    parts.append(f"{due:%m月%d日 %H:%M}")
    delta = (due - now).total_seconds()
    if delta < 0:
        parts.append("已到点")
    elif delta < 60:
        parts.append("马上")
    elif delta < 3600:
        parts.append(f"{int(delta // 60)} 分钟后")
    elif delta < 86400:
        parts.append(f"{int(delta // 3600)} 小时后")
    else:
        parts.append(f"{int(delta // 86400)} 天后")
    return " · ".join(parts)


class Preview(QWidget):
    """摄像头预览：画面、左上角的状态标签、没画面时的提示文字。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(PREVIEW_W, PREVIEW_H)
        self._image: QImage | None = None
        self._chip = ""
        self._color = STATE_COLORS[None]
        self._center = "摄像头启动中…"

    def set_image(self, image) -> None:
        self._image = image
        self.update()

    def clear_image(self, center: str) -> None:
        self._image = None
        self._center = center
        self.update()

    def set_chip(self, text: str, color: str) -> None:
        if text != self._chip or color != self._color:
            self._chip, self._color = text, color
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor("#1F1E1C"))
        if self._image is not None and not self._image.isNull():
            p.drawImage(QRectF(self.rect()), self._image)
        else:
            p.setPen(QColor("#B9B3A7"))
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self._center)
        if self._chip:
            p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
            tw = p.fontMetrics().horizontalAdvance(self._chip)
            pill = QRectF(10, 10, tw + 36, 26)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(pill, 13, 13)
            p.setBrush(QColor(self._color))
            p.drawEllipse(QRectF(pill.left() + 10, pill.top() + 8, 10, 10))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QRectF(pill.left() + 27, pill.top(), tw + 6, 26),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self._chip)


class ReminderRow(QWidget):
    """提醒列表里的一行：勾选启用、提醒内容、到点时间、删除。"""

    def __init__(self, item: dict, on_toggle, on_delete, parent=None):
        super().__init__(parent)
        self._item = item
        self._on_delete = on_delete
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(6)
        self._check = QCheckBox()
        self._check.setChecked(bool(item.get("enabled", True)))
        self._check.setToolTip("启用 / 停用")
        self._check.toggled.connect(lambda on: on_toggle(item, on))
        col = QVBoxLayout()
        col.setSpacing(0)
        self._text = str(item.get("text", ""))
        self._title = QLabel(self._text)
        self._title.setToolTip(self._text)
        self._when = QLabel("")
        self._when.setObjectName("Hint")
        col.addWidget(self._title)
        col.addWidget(self._when)
        lay.addWidget(self._check, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(col, 1)
        self._delete_btn: QToolButton | None = None
        if item.get("id") is not None:          # 喝水、番茄钟是内置提醒，不能删
            btn = QToolButton()
            btn.setObjectName("Close")
            btn.setText("✕")
            btn.setFixedSize(22, 22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip("删除")
            btn.clicked.connect(lambda: on_delete(item))
            lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self._delete_btn = btn
        self.refresh(datetime.now())

    def refresh(self, now: datetime) -> None:
        self._when.setText(fmt_when(self._item, now))
        enabled = bool(self._item.get("enabled", True))
        self._title.setStyleSheet("" if enabled else f"color: {SUBTLE};")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # 文字太长就截断，保证右边的删除按钮始终看得见
        avail = self.width() - (74 if self._delete_btn is not None else 46)
        if avail > 40:
            self._title.setText(self._title.fontMetrics().elidedText(
                self._text, Qt.TextElideMode.ElideRight, avail))


class Panel(QWidget):
    opened = pyqtSignal()
    closed = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, bridge, sprites: SpriteSet, submit, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("小猫助手")
        self.setWindowIcon(QIcon(sprites.icon))
        self.setFixedSize(PANEL_W + 2 * SHADOW, PANEL_H + 2 * SHADOW)
        self.setStyleSheet(stylesheet())

        self._submit = submit
        self._reminders: list[dict] = []
        self._reminder_sig: tuple = ()
        self._model = ""
        self._cam_failed = False
        self._closing = False
        self._mood = "idle"
        self._mood_until = 0.0
        self._avatar_i = 0

        self._build(sprites)

        bridge.frame.connect(self.on_frame)
        bridge.status.connect(self.on_status)
        bridge.say.connect(self.on_say)
        bridge.reminders.connect(self.on_reminders)
        bridge.settings.connect(self.on_settings)
        bridge.toast.connect(self.on_toast)
        bridge.watch_tick.connect(self.on_watch_tick)

    # ------------------------------------------------------------------ 搭建
    def _build(self, sprites: SpriteSet) -> None:
        root = QFrame(self)
        root.setObjectName("PanelRoot")
        root.setGeometry(SHADOW, SHADOW, PANEL_W, PANEL_H)
        shadow = QGraphicsDropShadowEffect(root)
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor(0, 0, 0, 80))
        root.setGraphicsEffect(shadow)
        self._root = root

        lay = QVBoxLayout(root)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(8)
        lay.addLayout(self._build_header(sprites))
        self._preview = Preview()
        lay.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addLayout(self._build_say(sprites))
        lay.addLayout(self._build_actions())
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.addTab(self._build_status_tab(), "状态")
        self._tabs.addTab(self._build_reminder_tab(), "提醒")
        self._tabs.addTab(self._build_settings_tab(), "设置")
        lay.addWidget(self._tabs, 1)
        self._footer = QLabel(FOOTER_HINT)
        self._footer.setObjectName("Hint")
        lay.addWidget(self._footer)
        self._footer_timer = QTimer(self)
        self._footer_timer.setSingleShot(True)
        self._footer_timer.setInterval(4500)
        self._footer_timer.timeout.connect(lambda: self._footer.setText(FOOTER_HINT))

        # 弹出 / 收起
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(180)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_out = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_out.setDuration(120)
        self._fade_out.finished.connect(self._after_fade_out)

    def _build_header(self, sprites: SpriteSet) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        icon = QLabel()
        icon.setFixedSize(38, 38)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(sprites.icon.scaled(38, 38, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("小猫助手")
        title.setObjectName("Title")
        self._subtitle = QLabel("正在启动…")
        self._subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(self._subtitle)
        close = QToolButton()
        close.setObjectName("Close")
        close.setText("✕")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip("收起小窗，摄像头随之关闭")
        close.clicked.connect(self.close_panel)
        row.addWidget(icon)
        row.addLayout(titles, 1)
        row.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def _build_say(self, sprites: SpriteSet) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self._avatar = QLabel()
        self._avatar.setFixedSize(46, 36)
        self._avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._avatar_frames: dict[str, list] = {}
        for name in ("idle", "run", "jump", "lie"):
            frames = (sprites.anim("jump_up").frames + sprites.anim("jump_fall").frames
                      if name == "jump" else sprites.anim(name).frames)
            self._avatar_frames[name] = [
                f.scaled(46, 34, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation) for f in frames]
        self._avatar.setPixmap(self._avatar_frames["idle"][0])
        self._avatar_timer = QTimer(self)
        self._avatar_timer.setInterval(110)
        self._avatar_timer.timeout.connect(self._tick_avatar)

        self._say = QLabel("点一下悬浮球，我就能帮你看状态。")
        self._say.setObjectName("Say")
        self._say.setWordWrap(True)
        self._say.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._say.setMinimumHeight(54)
        row.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._say, 1)
        return row

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self._btn_ask = QPushButton("看看我在做什么")
        self._btn_ask.setObjectName("Primary")
        self._btn_ask.setToolTip("让大模型看一眼此刻的画面（需要先在“设置”里配置密钥）")
        self._btn_ask.clicked.connect(lambda: self._submit("ask_now"))
        self._btn_cal = QPushButton("重新校准")
        self._btn_cal.setToolTip("正对屏幕坐好 5 秒，重新记住你的坐姿")
        self._btn_cal.clicked.connect(lambda: self._submit("recalibrate"))
        self._btn_insight = QPushButton("找规律")
        self._btn_insight.setToolTip("把最近 7 天的状态记录交给大模型，总结几条规律")
        self._btn_insight.clicked.connect(lambda: self._submit("insight"))
        for btn in (self._btn_ask, self._btn_cal, self._btn_insight):
            row.addWidget(btn, 1)
        return row

    def _build_status_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(2, 4, 6, 4)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        self._values: dict[str, QLabel] = {}
        rows = (("head", "头姿"), ("eye", "眼睛"), ("baseline", "基线"), ("totals", "本次累计"),
                ("watch", "看护"), ("llm", "模型"), ("last", "上次看护"))
        for r, (key, name) in enumerate(rows):
            k = QLabel(name)
            k.setObjectName("Hint")
            v = QLabel("—")
            v.setWordWrap(True)
            grid.addWidget(k, r, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v, r, 1)
            self._values[key] = v
        grid.setColumnStretch(1, 1)
        self._insight = QLabel("")
        self._insight.setObjectName("Insight")
        self._insight.setWordWrap(True)
        self._insight.setVisible(False)
        grid.addWidget(self._insight, len(rows), 0, 1, 2)
        grid.setRowStretch(len(rows) + 1, 1)
        return self._scroll(page)

    @staticmethod
    def _scroll(page: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _build_reminder_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 4, 6, 4)
        lay.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._reminder_input = QLineEdit()
        self._reminder_input.setPlaceholderText("25分钟后提醒我接水 · 每天8:30提醒我背单词")
        self._reminder_input.returnPressed.connect(self._add_reminder)
        add = QPushButton("添加")
        add.setObjectName("Primary")
        add.clicked.connect(self._add_reminder)
        row.addWidget(self._reminder_input, 1)
        row.addWidget(add)
        lay.addLayout(row)
        self._reminder_list = QListWidget()
        self._reminder_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        lay.addWidget(self._reminder_list, 1)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(30000)
        self._refresh_timer.timeout.connect(self._refresh_reminders)
        return page

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 4, 6, 4)
        lay.setSpacing(10)

        llm = QGroupBox("大模型")
        g = QVBoxLayout(llm)
        g.setSpacing(6)
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        key_row.addWidget(QLabel("密钥"))
        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("sk-…")
        self._key_input.returnPressed.connect(self._save_key)
        save = QPushButton("保存")
        save.clicked.connect(self._save_key)
        clear = QPushButton("清除")
        clear.clicked.connect(self._clear_key)
        key_row.addWidget(self._key_input, 1)
        key_row.addWidget(save)
        key_row.addWidget(clear)
        self._key_state = QLabel("未配置")
        self._key_state.setObjectName("Hint")
        self._key_state.setWordWrap(True)
        url_row = QHBoxLayout()
        url_row.setSpacing(6)
        url_row.addWidget(QLabel("接口"))
        self._base_url = QLineEdit()
        self._base_url.editingFinished.connect(
            lambda: self._submit_setting("llm_base_url", self._base_url.text().strip()))
        url_row.addWidget(self._base_url, 1)
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        model_row.addWidget(QLabel("模型"))
        self._model_input = QLineEdit()
        self._model_input.editingFinished.connect(
            lambda: self._submit_setting("llm_model", self._model_input.text().strip()))
        test = QPushButton("测试连接")
        test.clicked.connect(lambda: self._submit("test_llm"))
        model_row.addWidget(self._model_input, 1)
        model_row.addWidget(test)
        vision_row = QHBoxLayout()
        vision_row.setSpacing(6)
        self._vision_realtime = QCheckBox("实时模式下例行看图，每隔")
        self._vision_realtime.toggled.connect(
            lambda on: self._submit_setting("vision_realtime", on))
        self._scene_check = self._combo(
            [(1, "1 分钟"), (3, "3 分钟"), (5, "5 分钟"), (10, "10 分钟"), (15, "15 分钟")],
            "scene_check_min")
        vision_row.addWidget(self._vision_realtime)
        vision_row.addWidget(self._scene_check)
        vision_row.addStretch(1)
        self._mask_face = QCheckBox("上传前给人脸打码")
        self._mask_face.toggled.connect(lambda on: self._submit_setting("mask_face", on))
        g.addLayout(key_row)
        g.addWidget(self._key_state)
        g.addLayout(url_row)
        g.addLayout(model_row)
        g.addLayout(vision_row)
        g.addWidget(self._mask_face)
        lay.addWidget(llm)

        watch = QGroupBox("关窗后的看护")
        w = QVBoxLayout(watch)
        w.setSpacing(6)
        self._watch_enabled = QCheckBox("继续低频看护")
        self._watch_enabled.toggled.connect(
            lambda on: self._submit_setting("watch_enabled", on))
        watch_row = QHBoxLayout()
        watch_row.setSpacing(6)
        watch_row.addWidget(QLabel("每隔"))
        self._watch_interval = self._combo(
            [(5, "5 分钟"), (10, "10 分钟"), (30, "30 分钟"), (60, "60 分钟")],
            "watch_interval_min")
        watch_row.addWidget(self._watch_interval)
        watch_row.addStretch(1)
        hint = QLabel("每次开摄像头约半秒，只判定状态，不保存画面。")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        w.addWidget(self._watch_enabled)
        w.addLayout(watch_row)
        w.addWidget(hint)
        lay.addWidget(watch)

        rem = QGroupBox("提醒")
        r = QVBoxLayout(rem)
        r.setSpacing(6)
        self._sound = QCheckBox("声音提示")
        self._sound.toggled.connect(lambda on: self._submit_setting("sound", on))
        r.addWidget(self._sound)
        water_row = QHBoxLayout()
        water_row.setSpacing(6)
        self._water_enabled = QCheckBox("喝水提醒，每隔")
        self._water_enabled.toggled.connect(
            lambda on: self._submit_setting("water_enabled", on))
        self._water_interval = self._combo(
            [(30, "30 分钟"), (45, "45 分钟"), (60, "60 分钟"), (90, "90 分钟")],
            "water_interval_min")
        water_row.addWidget(self._water_enabled)
        water_row.addWidget(self._water_interval)
        water_row.addStretch(1)
        r.addLayout(water_row)
        pomo_row = QHBoxLayout()
        pomo_row.setSpacing(6)
        self._pomodoro_enabled = QCheckBox("番茄钟，每隔")
        self._pomodoro_enabled.toggled.connect(
            lambda on: self._submit_setting("pomodoro_enabled", on))
        self._pomodoro_interval = self._combo(
            [(15, "15 分钟"), (25, "25 分钟"), (45, "45 分钟"), (60, "60 分钟")],
            "pomodoro_interval_min")
        pomo_row.addWidget(self._pomodoro_enabled)
        pomo_row.addWidget(self._pomodoro_interval)
        pomo_row.addStretch(1)
        r.addLayout(pomo_row)
        lay.addWidget(rem)

        quit_btn = QPushButton("退出助手")
        quit_btn.clicked.connect(self.quit_requested.emit)
        lay.addWidget(quit_btn, 0, Qt.AlignmentFlag.AlignRight)
        lay.addStretch(1)
        return self._scroll(page)

    def _combo(self, items: list[tuple[int, str]], key: str) -> QComboBox:
        box = QComboBox()
        for value, text in items:
            box.addItem(text, value)
        box.currentIndexChanged.connect(
            lambda _i: self._submit_setting(key, box.currentData()))
        return box

    def _submit_setting(self, key: str, value) -> None:
        self._submit("set_setting", key=key, value=value)

    # ------------------------------------------------------------------ 显示与隐藏
    def _place(self, anchor: QPoint) -> QPoint:
        """贴着悬浮球放：球在左边就放右边，放不下就放左边，再放不下就居中。"""
        screen = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        w, h = self.width(), self.height()
        gap = 16
        if anchor.x() + gap + w <= geo.right() + 1:
            x = anchor.x() + gap
        elif anchor.x() - gap - w >= geo.left():
            x = anchor.x() - gap - w
        else:
            x = min(max(anchor.x() - w // 2, geo.left()), geo.right() + 1 - w)
        y = min(max(anchor.y() - h // 2, geo.top()), geo.bottom() + 1 - h)
        return QPoint(x, y)

    def open_at(self, anchor: QPoint) -> None:
        target = self._place(anchor)
        self._closing = False
        self._fade_out.stop()
        if self.isVisible():
            self._fade.stop()
            self._slide.stop()
            self.move(target)
            self.setWindowOpacity(1.0)
            self.raise_()
            self.activateWindow()
            return
        self._slide.stop()
        self._fade.stop()
        self.move(target + QPoint(-16 if target.x() >= anchor.x() else 16, 0))
        self.setWindowOpacity(0.0)
        self._slide.setStartValue(self.pos())
        self._slide.setEndValue(target)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self._slide.start()
        self._fade.start()

    def follow(self, anchor: QPoint) -> None:
        """悬浮球被拖动时跟着走。"""
        if self.isVisible() and not self._closing:
            self._slide.stop()
            self.move(self._place(anchor))

    def close_panel(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._fade.stop()
        self._slide.stop()
        self._fade_out.setStartValue(self.windowOpacity())
        self._fade_out.setEndValue(0.0)
        self._fade_out.start()

    def _after_fade_out(self) -> None:
        if self._closing:
            self.hide()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._avatar_timer.start()
        self._refresh_timer.start()
        self._refresh_reminders()
        self.opened.emit()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._avatar_timer.stop()
        self._refresh_timer.stop()
        self._closing = False
        self.closed.emit()

    # ------------------------------------------------------------------ 引擎信号
    def on_frame(self, image) -> None:
        self._cam_failed = False
        self._preview.set_image(image)

    def on_status(self, s: dict) -> None:
        mode = s.get("mode")
        camera_on = bool(s.get("camera_on"))
        calibrating = bool(s.get("calibrating"))
        interval = s.get("watch_interval_min") or 10
        nxt = s.get("next_watch_in_s")
        next_text = f" · {fmt_duration(nxt)}后" if isinstance(nxt, (int, float)) else ""

        if self.isVisible() and not camera_on:
            self._subtitle.setText("摄像头打不开" if self._cam_failed else "正在打开摄像头…")
        elif mode == "realtime":
            self._subtitle.setText("正在校准，请正对屏幕坐好" if calibrating else "实时监测中 · 画面不保存")
        elif mode == "watch":
            self._subtitle.setText(f"低频看护 · 每 {interval} 分钟看一眼{next_text}")
        else:
            self._subtitle.setText("看护已结束 · 只管提醒")

        if camera_on:
            if calibrating:
                self._preview.set_chip("校准中", STATE_COLORS["calibrating"])
            else:
                self._preview.set_chip(
                    f"{s.get('state_label') or '—'} · {fmt_duration(s.get('state_dur') or 0)}",
                    STATE_COLORS.get(s.get("state"), STATE_COLORS[None]))
        else:
            self._preview.set_chip("", STATE_COLORS[None])
            self._preview.clear_image("摄像头打不开" if self._cam_failed else "摄像头启动中…")

        v = self._values
        fps = float(s.get("fps") or 0.0)
        m = s.get("metrics")
        if m:
            v["head"].setText(f"pitch {m['pitch']:.1f}°{fmt_delta(m.get('d_pitch'))} · "
                              f"yaw {m['yaw']:.1f}°{fmt_delta(m.get('d_yaw'))}")
            v["eye"].setText(f"EAR {m['ear']:.2f} · {fps:.1f} FPS")
        elif camera_on:
            v["head"].setText("没有检测到人脸")
            v["eye"].setText(f"{fps:.1f} FPS")
        else:
            v["head"].setText("摄像头没开")
            v["eye"].setText("—")
        v["baseline"].setText(s.get("baseline") or "—")
        v["totals"].setText(fmt_totals(s.get("totals") or {}) or "还没有记录")

        if mode == "realtime":
            v["watch"].setText(f"关窗后每 {interval} 分钟看一眼" if s.get("watch_enabled")
                               else "关窗后不看护")
        elif mode == "watch":
            v["watch"].setText(f"每 {interval} 分钟看一眼{next_text}")
        else:
            v["watch"].setText("已结束，可在“设置”里重新打开")

        llm = s.get("llm")
        if llm == "disabled":
            v["llm"].setText("未配置密钥，可在“设置”里填")
        elif llm == "busy":
            v["llm"].setText("正在思考…")
        elif llm == "error":
            v["llm"].setText(f"调用失败：{str(s.get('llm_error') or '')[:40]}")
        else:
            v["llm"].setText(f"已就绪 · {self._model}")
        self._btn_ask.setText("看看我在做什么" if camera_on else "现在看一眼")

    def on_say(self, kind: str, text: str, mood: str) -> None:
        if kind == "error" and text.startswith("摄像头"):
            self._cam_failed = True
            if self._preview._image is None:
                self._preview.clear_image("摄像头打不开")
        if kind == "insight":
            self._insight.setText("今日规律\n" + text)
            self._insight.setVisible(True)
            self._say.setText("我翻了翻最近几天的记录，规律写在“状态”页里啦。")
        else:
            self._say.setText(text)
        if mood in MOOD_ANIM:
            self._mood = mood
            self._mood_until = time.monotonic() + FLASH_SECONDS

    def on_reminders(self, items: list) -> None:
        self._reminders = [dict(i) for i in (items or [])]
        sig = tuple((i.get("id"), i.get("due_at"), i.get("enabled"), i.get("text"),
                     i.get("repeat"), i.get("source")) for i in self._reminders)
        if sig != self._reminder_sig:
            self._reminder_sig = sig
            scroll = self._reminder_list.verticalScrollBar().value()
            self._reminder_list.clear()
            for item in self._reminders:
                row = ReminderRow(item, self._on_toggle, self._on_delete)
                li = QListWidgetItem()
                li.setSizeHint(QSize(0, row.sizeHint().height()))
                self._reminder_list.addItem(li)
                self._reminder_list.setItemWidget(li, row)
            self._reminder_list.verticalScrollBar().setValue(scroll)
        self._refresh_reminders()

    def _refresh_reminders(self) -> None:
        """只刷新“还有多久”这类会随时间变化的文字；列表内容没变就不重建。"""
        if not self.isVisible() or self._tabs.currentIndex() != 1:
            return
        now = datetime.now()
        for i in range(self._reminder_list.count()):
            row = self._reminder_list.itemWidget(self._reminder_list.item(i))
            if row is not None:
                row.refresh(now)

    def on_settings(self, snap: dict) -> None:
        self._model = str(snap.get("llm_model") or "")
        for box, key in ((self._sound, "sound"), (self._watch_enabled, "watch_enabled"),
                         (self._water_enabled, "water_enabled"),
                         (self._pomodoro_enabled, "pomodoro_enabled"),
                         (self._vision_realtime, "vision_realtime"),
                         (self._mask_face, "mask_face")):
            box.blockSignals(True)
            box.setChecked(bool(snap.get(key, True)))
            box.blockSignals(False)
        for box, key in ((self._watch_interval, "watch_interval_min"),
                         (self._water_interval, "water_interval_min"),
                         (self._pomodoro_interval, "pomodoro_interval_min"),
                         (self._scene_check, "scene_check_min")):
            index = box.findData(snap.get(key))
            if index >= 0:
                box.blockSignals(True)
                box.setCurrentIndex(index)
                box.blockSignals(False)
        for edit, key in ((self._base_url, "llm_base_url"), (self._model_input, "llm_model")):
            text = str(snap.get(key) or "")
            if edit.text() != text and not edit.hasFocus():
                edit.setText(text)
        self._watch_interval.setEnabled(self._watch_enabled.isChecked())
        self._water_interval.setEnabled(self._water_enabled.isChecked())
        self._pomodoro_interval.setEnabled(self._pomodoro_enabled.isChecked())
        self._scene_check.setEnabled(self._vision_realtime.isChecked())

        source = str(snap.get("api_key_source") or "")
        if not snap.get("api_key_set"):
            self._key_state.setText("未配置。填好后点“保存”，密钥只存在本机 data/llm_secret.json。")
        elif source.startswith("env:"):
            self._key_state.setText(f"已配置，来自环境变量 {source[4:]}")
        else:
            self._key_state.setText("已配置，保存在本机 data/llm_secret.json")

    def on_toast(self, text: str) -> None:
        width = self._footer.width() or (PANEL_W - 28)
        self._footer.setToolTip(text)
        self._footer.setText(self._footer.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, width))
        self._footer_timer.start()

    def on_watch_tick(self, tick: dict) -> None:
        parts = [datetime.now().strftime("%H:%M"), str(tick.get("state_label") or "")]
        if tick.get("activity"):
            parts.append(str(tick["activity"]))
        self._values["last"].setText(" · ".join(p for p in parts if p))

    # ------------------------------------------------------------------ 交互
    def _add_reminder(self) -> None:
        text = self._reminder_input.text().strip()
        if not text:
            return
        self._submit("add_reminder", text=text)
        self._reminder_input.clear()

    def _on_toggle(self, item: dict, enabled: bool) -> None:
        if item.get("id") is None:      # 内置提醒：改设置项
            key = "water_enabled" if item.get("source") == "water" else "pomodoro_enabled"
            self._submit_setting(key, enabled)
        else:
            self._submit("toggle_reminder", id=item["id"], enabled=enabled)

    def _on_delete(self, item: dict) -> None:
        if item.get("id") is not None:
            self._submit("delete_reminder", id=item["id"])

    def _save_key(self) -> None:
        key = self._key_input.text().strip()
        if not key:
            self._key_state.setText("先在输入框里填上密钥，再点“保存”。")
            return
        self._submit("set_api_key", key=key)
        self._key_input.clear()

    def _clear_key(self) -> None:
        self._key_input.clear()
        self._submit("set_api_key", key="")

    def _tick_avatar(self) -> None:
        if self._mood_until and time.monotonic() >= self._mood_until:
            self._mood, self._mood_until = "idle", 0.0
        frames = self._avatar_frames.get(MOOD_ANIM.get(self._mood, "idle")) or self._avatar_frames["idle"]
        self._avatar_i = (self._avatar_i + 1) % len(frames)
        self._avatar.setPixmap(frames[self._avatar_i])
