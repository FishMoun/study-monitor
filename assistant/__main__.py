"""桌面助手入口。

    python -m assistant
"""
from __future__ import annotations

import argparse
import logging
import sys
import weakref
from pathlib import Path

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtGui import QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .bridge import Bridge
from .config import AssistantConfig
from .engine import Engine
from .settings import Settings
from .store import AssistantStore
from .ui.assets import SpriteSet
from .ui.bubble import Bubble
from .ui.panel import Panel
from .ui.pet_ball import SIZE, PetBall

ROOT = Path(__file__).resolve().parent.parent
SERVER_NAME = "study-monitor-assistant"

log = logging.getLogger("assistant")

# main() 运行期间必须有一个普通引用指着 Assistant。只靠信号连接不够：连接让对象互相引用成环，
# 垃圾回收一跑，悬浮球和小窗就被收走，而引擎线程是守护线程，会带着摄像头继续跑。
_assistant: "Assistant | None" = None


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m assistant",
        description="桌面助手：悬浮球宠物 + 状态监测 + 提醒 + 大模型看图")
    p.add_argument("--camera-index", type=int, default=0, help="摄像头序号（默认 0）")
    p.add_argument("--width", type=int, default=1280, help="取流宽度（默认 1280）")
    p.add_argument("--height", type=int, default=720, help="取流高度（默认 720）")
    p.add_argument("--verbose", action="store_true", help="把日志同时打印到控制台")
    return p.parse_args(argv)


def make_config(args: argparse.Namespace) -> AssistantConfig:
    """相对路径一律按项目根目录解析，这样从哪个目录启动都一样。"""
    cfg = AssistantConfig(camera_index=args.camera_index, width=args.width, height=args.height)
    for name in ("model_path", "db_path", "secret_path", "log_path", "sprites_dir"):
        setattr(cfg, name, str(ROOT / getattr(cfg, name)))
    return cfg


def setup_logging(cfg: AssistantConfig, verbose: bool) -> None:
    Path(cfg.log_path).parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(cfg.log_path, encoding="utf-8")]
    if verbose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)


def claim_single_instance() -> tuple[QLocalServer | None, bool]:
    """已经有一个助手在跑时返回 (None, False)，这次直接退出，免得两个进程抢摄像头。"""
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(300):
        probe.disconnectFromServer()
        return None, False
    server = QLocalServer()
    if not server.listen(SERVER_NAME):
        QLocalServer.removeServer(SERVER_NAME)      # 上次异常退出留下的残留
        if not server.listen(SERVER_NAME):
            return None, True                       # 保护建不起来也照常运行
    return server, True


class Assistant:
    """把悬浮球、气泡、小窗和后台引擎接到一起。"""

    def __init__(self, app: QApplication, args: argparse.Namespace,
                 server: QLocalServer | None = None):
        self.app = app
        self.cfg = make_config(args)
        setup_logging(self.cfg, args.verbose)
        app.setApplicationName("小猫助手")

        self.sprites = SpriteSet(self.cfg.sprites_dir)
        self.store = AssistantStore(self.cfg.db_path)
        self.settings = Settings(self.store, self.cfg.secret_path)
        self.bridge = Bridge()
        screen = app.primaryScreen()
        self.engine = Engine(self.cfg, self.store, self.settings, self.bridge,
                             preview_dpr=screen.devicePixelRatio() if screen else 1.0)
        self.ball = PetBall(self.sprites)
        self.panel = Panel(self.bridge, self.sprites, self.engine.submit)
        self.bubble = Bubble()

        self._menu: QMenu | None = None
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._server = server
        self._unread = 0
        self._stopped = False
        # 兜底：悬浮球和小窗都挂在这个对象上，万一它被回收，引擎也要跟着停，不能让摄像头一直开着
        self._finalizer = weakref.finalize(self, self.engine.stop)

        self._wire()
        self._place_ball()
        self._setup_tray()
        self.ball.show()
        self.engine.start()

    def _wire(self) -> None:
        self.bridge.status.connect(self._on_status)
        self.bridge.say.connect(self._on_say)
        self.bridge.toast.connect(self._on_toast)
        self.ball.clicked.connect(self.toggle_panel)
        self.ball.moved.connect(self._on_ball_moved)
        self.ball.drag_finished.connect(self._save_ball_pos)
        self.ball.menu_requested.connect(self._show_menu)
        self.panel.opened.connect(self._on_panel_opened)
        self.panel.closed.connect(self._on_panel_closed)
        self.panel.quit_requested.connect(self.quit)
        self.app.aboutToQuit.connect(self.stop_engine)
        if self._server is not None:
            self._server.newConnection.connect(self._on_second_instance)

    # ------------------------------------------------------------------ 悬浮球位置
    def _place_ball(self) -> None:
        geo = self.app.primaryScreen().availableGeometry()
        saved = self.settings.get("ball_pos")
        if (isinstance(saved, list) and len(saved) == 2
                and all(isinstance(v, int) for v in saved)):
            pos = QPoint(saved[0], saved[1])
            rect = QRect(pos, self.ball.size())
            if any(s.availableGeometry().intersects(rect) for s in self.app.screens()):
                self.ball.move(pos)
                return
        self.ball.move(geo.right() + 1 - SIZE - 20, geo.top() + geo.height() // 3)

    def _save_ball_pos(self) -> None:
        self.engine.submit("set_setting", key="ball_pos",
                           value=[self.ball.x(), self.ball.y()])

    # ------------------------------------------------------------------ 引擎信号
    def _on_status(self, s: dict) -> None:
        self.ball.set_state(s.get("state") if s.get("camera_on") else None)
        if s.get("llm") == "busy":
            mood = "busy"
        elif s.get("mode") == "idle" or (s.get("camera_on") and s.get("state") == "away"):
            mood = "sleep"
        else:
            mood = "idle"
        self.ball.set_base_mood(mood)

    def _on_say(self, kind: str, text: str, mood: str) -> None:
        self.ball.flash(mood, 6.0 if kind in ("alert", "reminder") else 4.0)
        if self.panel.isVisible():      # 小窗开着，内容已经在小窗里了
            return
        self._unread += 1
        self.ball.set_unread(self._unread)
        seconds = 8 if kind in ("alert", "reminder", "insight") else 6
        self.bubble.show_text(text, self.ball.top_center_global(), seconds)

    def _on_toast(self, text: str) -> None:
        if not self.panel.isVisible():     # 小窗开着时由小窗自己显示
            self.bubble.show_text(text, self.ball.top_center_global(), 4)

    # ------------------------------------------------------------------ 小窗
    def open_panel(self) -> None:
        self.panel.open_at(self.ball.center_global())

    def toggle_panel(self) -> None:
        if self.panel.isVisible():
            self.panel.close_panel()
        else:
            self.open_panel()

    def _on_panel_opened(self) -> None:
        self._unread = 0
        self.ball.set_unread(0)
        self.bubble.hide()
        self.engine.submit("open_panel")

    def _on_panel_closed(self) -> None:
        self.engine.submit("close_panel")

    def _on_ball_moved(self) -> None:
        self.bubble.hide()
        self.panel.follow(self.ball.center_global())

    # ------------------------------------------------------------------ 菜单与托盘
    def _show_menu(self, pos: QPoint) -> None:
        menu = QMenu()
        menu.addAction("打开小窗", self.open_panel)
        menu.addAction("看看我在做什么", lambda: self.engine.submit("ask_now"))
        menu.addAction("找规律", lambda: self.engine.submit("insight"))
        watching = bool(self.settings.get("watch_enabled"))
        menu.addAction("结束看护" if watching else "恢复看护", self._toggle_watch)
        menu.addSeparator()
        menu.addAction("退出助手", self.quit)
        self._menu = menu
        menu.exec(pos)
        self._menu = None

    def _toggle_watch(self) -> None:
        self.engine.submit("set_setting", key="watch_enabled",
                           value=not bool(self.settings.get("watch_enabled")))

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(QIcon(self.sprites.icon))
        tray.setToolTip("小猫助手")
        menu = QMenu()
        menu.addAction("打开小窗", self.open_panel)
        menu.addAction("退出助手", self.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.open_panel()
            if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        tray.show()
        self._tray, self._tray_menu = tray, menu

    def _on_second_instance(self) -> None:
        conn = self._server.nextPendingConnection() if self._server else None
        self.open_panel()
        if conn is not None:
            conn.disconnectFromServer()

    # ------------------------------------------------------------------ 退出
    def stop_engine(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self.engine.stop()
        self.engine.join(timeout=3.0)

    def quit(self) -> None:
        self.ball.hide()
        self.bubble.hide()
        self.panel.hide()
        self.stop_engine()
        self.app.quit()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    server, primary = claim_single_instance()
    if not primary:
        return 0
    global _assistant
    try:
        _assistant = Assistant(app, args, server)
    except (OSError, ValueError, KeyError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 2
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
