"""界面配色与样式表。"""
from __future__ import annotations

TEXT = "#2B2A28"
SUBTLE = "#8A857C"
ACCENT = "#F2A33A"
ACCENT_DARK = "#D98A1F"
BG = "#FFFDF8"
CARD = "#F7F3EA"
BORDER = "#E9E2D3"

STATE_COLORS = {
    "focused": "#3DBE7B",
    "head_down": "#F2C230",
    "turned": "#F28C28",
    "drowsy": "#E5533D",
    "away": "#A7A39B",
    "calibrating": "#5AA9E6",
    None: "#CFC9BD",
}


def stylesheet() -> str:
    return f"""
    QWidget {{ color: {TEXT}; font-family: "Microsoft YaHei UI", "Microsoft YaHei"; font-size: 13px; }}
    QFrame#PanelRoot {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 18px; }}
    QLabel#Title {{ font-size: 16px; font-weight: 600; }}
    QLabel#Subtitle {{ color: {SUBTLE}; font-size: 12px; }}
    QLabel#PreviewText {{ color: white; background: rgba(0, 0, 0, 140); border-radius: 8px; padding: 2px 8px; font-size: 12px; font-weight: 600; }}
    QLabel#Say {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; padding: 8px 10px; }}
    QLabel#Hint, QLabel#Metrics {{ color: {SUBTLE}; font-size: 12px; }}
    QPushButton {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 9px; padding: 6px 12px; }}
    QPushButton:hover {{ background: #EFE8D8; }}
    QPushButton:pressed {{ background: #E6DDC9; }}
    QPushButton#Primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
    QPushButton#Primary:hover {{ background: {ACCENT_DARK}; }}
    QToolButton#Close {{ border: none; border-radius: 10px; font-size: 13px; color: {SUBTLE}; }}
    QToolButton#Close:hover {{ background: #EFE8D8; color: {TEXT}; }}
    QLineEdit, QComboBox {{ background: white; border: 1px solid {BORDER}; border-radius: 8px; padding: 5px 8px; }}
    QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: transparent; color: {SUBTLE}; padding: 6px 14px; border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; font-weight: 600; }}
    QLabel#Insight {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; padding: 6px 8px; }}
    QAbstractScrollArea {{ background: transparent; border: none; }}
    QAbstractScrollArea > QWidget > QWidget {{ background: transparent; }}
    QListWidget {{ background: white; border: 1px solid {BORDER}; border-radius: 10px; padding: 4px; }}
    QListWidget::item {{ padding: 2px; }}
    QCheckBox {{ spacing: 6px; }}
    QGroupBox {{ border: 1px solid {BORDER}; border-radius: 10px; margin-top: 8px; padding-top: 8px; font-weight: 600; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; }}
    QScrollBar::handle:vertical {{ background: #D8D0BF; border-radius: 4px; min-height: 24px; }}
    """
