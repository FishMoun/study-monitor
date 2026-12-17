"""引擎线程和界面之间的信号桥。引擎只管 emit，界面在主线程里接收。"""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal


class Bridge(QObject):
    frame = pyqtSignal(object)            # QImage，小窗预览
    status = pyqtSignal(dict)             # 周期状态快照
    mode = pyqtSignal(str)                # realtime | watch | idle
    say = pyqtSignal(str, str, str)       # kind, text, mood
    reminders = pyqtSignal(list)          # 提醒列表快照
    settings = pyqtSignal(dict)           # 设置快照（不含密钥）
    llm_state = pyqtSignal(str)           # idle | busy | error | disabled
    watch_tick = pyqtSignal(dict)         # 一次低频看护的结果
    toast = pyqtSignal(str)               # 给小窗的一行提示
