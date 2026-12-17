"""桌面助手的离线测试：不需要摄像头，也不需要联网。

    python tests/test_assistant.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np

from assistant.llm import LLMError, OpenAICompatClient, parse_reminder_json, parse_vision_json
from assistant.reminders import Reminder, next_due, parse
from assistant.settings import DEFAULTS, Settings
from assistant.stats import build_stats, rule_insights
from assistant.store import AssistantStore
from study_monitor.config import Config
from study_monitor.states import Baseline, State, classify_instant, median_metrics

results: list[bool] = []


def check(name: str, ok: bool) -> None:
    results.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name)


def test_parse() -> None:
    now = datetime(2026, 12, 17, 10, 0, 0)
    cases = [
        ("25分钟后提醒我接水", now + timedelta(minutes=25), "接水", None, None),
        ("一个半小时后提醒我开会", now + timedelta(minutes=90), "开会", None, None),
        ("半小时后提醒我吃药", now + timedelta(minutes=30), "吃药", None, None),
        ("两小时后提醒我倒垃圾", now + timedelta(hours=2), "倒垃圾", None, None),
        ("1小时30分钟后提醒我出门", now + timedelta(minutes=90), "出门", None, None),
        ("十分钟后提醒我", now + timedelta(minutes=10), "时间到了", None, None),
        ("明天8点提醒我背单词", datetime(2026, 12, 18, 8, 0), "背单词", None, None),
        ("15:30 提醒我开会", datetime(2026, 12, 17, 15, 30), "开会", None, None),
        ("8点提醒我吃早饭", datetime(2026, 12, 18, 8, 0), "吃早饭", None, None),
        ("下午3点半提醒我喝水", datetime(2026, 12, 17, 15, 30), "喝水", None, None),
        ("每天8:30提醒我背单词", datetime(2026, 12, 18, 8, 30), "背单词", "daily", None),
        ("每45分钟提醒我活动一下", now + timedelta(minutes=45), "活动", "interval", 2700),
        ("每隔1小时提醒我喝水", now + timedelta(hours=1), "喝水", "interval", 3600),
    ]
    ok = True
    for text, due, content, repeat, interval in cases:
        r = parse(text, now)
        good = (r is not None and r.due_at == due and r.text == content
                and r.repeat == repeat and r.interval_s == interval)
        if not good:
            ok = False
            print("   解析不符：", text, "->", r)
    check(f"提醒解析：{len(cases)} 种写法都得到预期的时间和内容", ok)
    none_cases = ["提醒我喝水", "提醒我买3个苹果", "25点提醒我", ""]
    check("提醒解析：没有时间或时间不合法时不硬猜",
          all(parse(t, now) is None for t in none_cases))
    r = parse_reminder_json('{"due_at":"2026-12-18T09:00","text":"背单词","repeat":"daily","interval_s":null}')
    check("模型解析提醒：合法 JSON 转成提醒", r is not None and r.text == "背单词" and r.repeat == "daily"
          and r.due_at == datetime(2026, 12, 18, 9, 0))
    check("模型解析提醒：认不出时间时返回空",
          parse_reminder_json('{"error":"no_time"}') is None and parse_reminder_json("不知道") is None)


def test_next_due() -> None:
    now = datetime(2026, 12, 17, 10, 0)
    once = parse("25分钟后提醒我接水", now)
    daily = parse("每天8:30提醒我背单词", now)
    every = parse("每45分钟提醒我活动一下", now)
    check("重排：一次性提醒触发后不再有下一次",
          next_due(once, now + timedelta(minutes=30)) is None)
    check("重排：每天的提醒顺延一天",
          next_due(daily, datetime(2026, 12, 18, 8, 30)) == datetime(2026, 12, 19, 8, 30))
    check("重排：间隔提醒按间隔顺延",
          next_due(every, now + timedelta(minutes=45)) == now + timedelta(minutes=90))
    water = Reminder(text="喝水", due_at=now, repeat="interval", interval_s=3600, source="water")
    check("重排：喝水从触发时刻重新计时",
          next_due(water, now + timedelta(minutes=5)) == now + timedelta(minutes=65))


def test_classify() -> None:
    cfg = Config()
    b = Baseline(pitch=9.1, yaw=-0.6, ear=0.29, face_w=0.17, pitch_spread=0.5, samples=50)

    def m(pitch, yaw, ear):
        return {"face": True, "pitch": pitch, "yaw": yaw, "ear": ear, "bbox": (0.4, 0.2, 0.17, 0.3)}

    check("瞬时判定（有基线）：坐正、低头、转头、困倦、离座各判对",
          classify_instant(m(9.5, 0.0, 0.29), b, cfg) is State.FOCUSED
          and classify_instant(m(30.0, 0.0, 0.16), b, cfg) is State.HEAD_DOWN
          and classify_instant(m(15.0, 55.0, 0.46), b, cfg) is State.TURNED
          and classify_instant(m(9.0, 0.0, 0.15), b, cfg) is State.DROWSY
          and classify_instant({"face": False}, b, cfg) is State.AWAY)
    check("瞬时判定（无基线）：退回绝对阈值",
          classify_instant(m(28.0, 0.0, 0.12), None, cfg) is State.HEAD_DOWN
          and classify_instant(m(9.0, 50.0, 0.40), None, cfg) is State.TURNED
          and classify_instant(m(9.0, 0.0, 0.15), None, cfg) is State.DROWSY
          and classify_instant(m(9.0, 0.0, 0.29), None, cfg) is State.FOCUSED)
    med = median_metrics([m(9.0, 0.0, 0.29), {"face": False}, m(10.0, 1.0, 0.28), m(11.0, -1.0, 0.30)])
    check("多帧合成：有人脸的帧过半取中位数",
          med["face"] and med["pitch"] == 10.0 and med["ear"] == 0.29)
    check("多帧合成：丢脸过半算离座",
          median_metrics([{"face": False}, {"face": False}, m(9, 0, 0.29)]) == {"face": False})


def test_vision_json() -> None:
    r = parse_vision_json('{"activity":"看手机","confidence":0.9,"say":"看手机呢？先放一放","notable":true}')
    check("看图结果解析：正常 JSON",
          r.activity == "看手机" and r.confidence == 0.9 and r.notable and r.say == "看手机呢？先放一放")
    r = parse_vision_json('```json\n{"activity":"写字","confidence":0.8,"say":"在写笔记呀","notable":false}\n```')
    check("看图结果解析：带代码块的 JSON", r.activity == "写字" and not r.notable)
    r = parse_vision_json('{"activity":"专注","confidence":0.95,"say":"很专注","notable":true}')
    check("看图结果解析：专注不会被当成需要提醒", not r.notable)
    r = parse_vision_json('{"activity":"看手机","confidence":0.4,"say":"好像在看手机","notable":true}')
    check("看图结果解析：置信度低不触发提醒", not r.notable)
    r = parse_vision_json("我看不清")
    check("看图结果解析：不是 JSON 时不抛异常",
          r.activity == "其它" and r.confidence == 0.0 and not r.notable)


def test_store_and_settings() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "t.db")
        store = AssistantStore(db)
        store.kv_set("sound", False)
        check("存储：键值写入后能读回", store.kv_get("sound") is False and store.kv_get("missing") is None)
        rid = store.add_reminder("接水", "2026-12-17T15:30:00")
        rows = store.list_reminders()
        store.update_reminder(rid, enabled=0)
        after_update = store.list_reminders()[0]["enabled"]
        store.delete_reminder(rid)
        check("存储：提醒增查改删",
              len(rows) == 1 and rows[0]["text"] == "接水" and rows[0]["enabled"] == 1
              and after_update == 0 and store.list_reminders() == [])

        secret = os.path.join(tmp, "secret.json")
        s = Settings(store, secret)
        check("设置：默认值与已保存的值",
              s.get("watch_interval_min") == 10 and s.get("llm_model") == "deepseek-flash"
              and s.get("sound") is False)
        s.set("watch_interval_min", 30)
        check("设置：修改后落库", Settings(store, secret).get("watch_interval_min") == 30)
        s.set("watch_interval_min", 7)
        check("设置：不在可选范围内的间隔被纠正", s.get("watch_interval_min") == 10)
        s.set_api_key("sk-test-123")
        snap = s.snapshot()
        check("设置：密钥存到独立文件，快照里不带密钥",
              s.api_key()[0] == "sk-test-123" and snap["api_key_set"]
              and "sk-test-123" not in json.dumps(snap, ensure_ascii=False))
        os.environ["DEEPSEEK_API_KEY"] = "sk-env-456"
        try:
            check("设置：环境变量优先于文件", s.api_key() == ("sk-env-456", "env:DEEPSEEK_API_KEY"))
        finally:
            del os.environ["DEEPSEEK_API_KEY"]
        s.set_api_key(None)
        check("设置：清除密钥后文件被删", s.api_key()[0] == "" and not os.path.exists(secret))
        store.close()


def test_stats() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = AssistantStore(os.path.join(tmp, "t.db"))
        now = datetime.now()
        sid = store.start_session()

        def seg(state, start, minutes):
            seg_id = store.open_segment(sid, state, start.isoformat(timespec="seconds"))
            end = start + timedelta(minutes=minutes)
            store.close_segment(seg_id, end.isoformat(timespec="seconds"), minutes * 60)

        nine = now.replace(hour=9, minute=0, second=0, microsecond=0)
        seg("focused", nine, 40)
        seg("head_down", nine + timedelta(minutes=40), 10)
        seg("away", nine + timedelta(minutes=50), 5)
        seg("focused", nine.replace(hour=15), 30)
        store.add_alert(sid, "drowsy")
        stats = build_stats(store, days=7, now=now)
        check("统计：专注、低头、离座时长与在座占比",
              stats["focused_min"] == 70 and stats["head_down_min"] == 10 and stats["away_min"] == 5
              and stats["seated_min"] == 80 and abs(stats["focus_ratio"] - 0.875) < 0.01)
        check("统计：最长连续专注", stats["longest_focus_min"] == 40)
        lines = rule_insights(stats)
        check("规律洞察：给出几句话", len(lines) >= 2 and all(isinstance(x, str) and x for x in lines))
        store.close()

        empty_store = AssistantStore(os.path.join(tmp, "empty.db"))
        empty = build_stats(empty_store, days=7, now=now)
        check("规律洞察：数据太少时如实说明",
              rule_insights(empty) == ["数据还太少，多用几天我就能看出规律。"])
        empty_store.close()


class _MockHandler(BaseHTTPRequestHandler):
    mode = "ok"            # ok | reject_thinking | unauthorized
    seen: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).seen.append({"auth": self.headers.get("Authorization"), "body": body})
        if type(self).mode == "unauthorized":
            self._reply(401, {"error": {"message": "Authentication Fails", "type": "authentication_error"}})
            return
        if type(self).mode == "reject_thinking" and "thinking" in body:
            self._reply(400, {"error": {"message": "unknown field thinking", "type": "invalid_request_error"}})
            return
        content = '{"activity":"看手机","confidence":0.88,"say":"看手机呢？","notable":true}'
        self._reply(200, {"choices": [{"message": {"role": "assistant", "content": content}}]})

    def _reply(self, code: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


def test_client() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        client = OpenAICompatClient(base, "sk-test-secret", "deepseek-flash", use_proxy=False)
        result = client.vision(b"\xff\xd8\xff\xe0fake-jpeg", "头姿相对基线 pitch +18°")
        sent = _MockHandler.seen[-1]
        image = sent["body"]["messages"][1]["content"][1]["image_url"]
        check("模型客户端：请求带模型名、Bearer 密钥、内联图片、关闭思考",
              sent["auth"] == "Bearer sk-test-secret" and sent["body"]["model"] == "deepseek-flash"
              and image["url"].startswith("data:image/jpeg;base64,") and image["detail"] == "low"
              and sent["body"].get("thinking") == {"type": "disabled"})
        check("模型客户端：解析返回的活动", result.activity == "看手机" and result.notable)

        _MockHandler.mode = "unauthorized"
        try:
            client.text("系统", "你好")
            ok = False
        except LLMError as exc:
            ok = "401" in str(exc) and "sk-test-secret" not in str(exc)
        check("模型客户端：鉴权失败时抛错且不泄露密钥", ok)

        _MockHandler.mode = "reject_thinking"
        out = client.text("系统", "你好")
        check("模型客户端：服务端不认 thinking 字段时自动去掉重试",
              out.startswith('{"activity"') and _MockHandler.seen[-1]["body"].get("thinking") is None)
    finally:
        server.shutdown()
        server.server_close()


def test_engine() -> None:
    """用假的摄像头和人脸模型把引擎跑一遍：开窗、关窗、看护、退出。"""
    import assistant.engine as engine_mod
    from PyQt6.QtCore import QCoreApplication, Qt

    from assistant.bridge import Bridge
    from assistant.config import AssistantConfig
    from assistant.engine import Engine

    QCoreApplication.instance() or QCoreApplication([])
    opened: list = []

    class FakeCap:
        def __init__(self):
            self.released = False

        def read(self):
            return True, np.zeros((720, 1280, 3), np.uint8)

        def release(self):
            self.released = True

    class FakeMetrics:
        def __init__(self, path):
            pass

        def process(self, frame, ts):
            return {"face": False}, None

        def close(self):
            pass

    def fake_open(*args, **kwargs):
        opened.append(FakeCap())
        return opened[-1]

    real_open, real_fm = engine_mod.open_camera, engine_mod.FaceMetrics
    engine_mod.open_camera, engine_mod.FaceMetrics = fake_open, FakeMetrics
    try:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AssistantConfig(db_path=os.path.join(tmp, "t.db"), log_path=os.path.join(tmp, "log"))
            store = AssistantStore(cfg.db_path)
            settings = Settings(store, os.path.join(tmp, "secret.json"))
            settings.set("sound", False)
            bridge = Bridge()
            frames, statuses, modes, ticks = [], [], [], []
            direct = Qt.ConnectionType.DirectConnection
            bridge.frame.connect(lambda img: frames.append(img), direct)
            bridge.status.connect(lambda d: statuses.append(d), direct)
            bridge.mode.connect(lambda m: modes.append(m), direct)
            bridge.watch_tick.connect(lambda d: ticks.append(d), direct)

            engine = Engine(cfg, store, settings, bridge)
            try:
                engine.start()
                engine.submit("open_panel")
                deadline = time.time() + 8
                while "realtime" not in modes and time.time() < deadline:
                    time.sleep(0.05)
                time.sleep(1.2)
                check("引擎：开窗后进入实时模式并送出预览帧",
                      modes and modes[-1] == "realtime" and len(frames) >= 3
                      and statuses[-1]["camera_on"] and statuses[-1]["calibrating"])
                check("引擎：预览帧尺寸正确",
                      bool(frames) and frames[-1].width() == cfg.preview_w
                      and frames[-1].height() == cfg.preview_h)

                engine.submit("close_panel")
                deadline = time.time() + 5
                while modes[-1] == "realtime" and time.time() < deadline:
                    time.sleep(0.05)
                check("引擎：关窗后摄像头释放，转入低频看护",
                      modes[-1] == "watch" and opened[0].released and not statuses[-1]["camera_on"])

                engine.submit("ask_now")
                deadline = time.time() + 8
                while not ticks and time.time() < deadline:
                    time.sleep(0.05)
                check("引擎：低频看护看一眼后释放摄像头并报告结果",
                      len(ticks) == 1 and ticks[0]["state"] == "away"
                      and len(opened) > 1 and opened[1].released)

                engine.submit("quit")
                engine.join(5)
                check("引擎：收到退出命令后线程结束", not engine.is_alive())
            finally:
                engine.stop()
                engine.join(5)
                store.close()

            conn = sqlite3.connect(cfg.db_path)
            sessions = conn.execute("SELECT COUNT(*) FROM sessions WHERE ended_at IS NOT NULL").fetchone()[0]
            segments = conn.execute("SELECT COUNT(*) FROM segments WHERE ended_at IS NOT NULL").fetchone()[0]
            watch_rows = conn.execute("SELECT COUNT(*) FROM watch_ticks").fetchone()[0]
            conn.close()
            check("引擎：会话、区间和看护记录都写进了数据库",
                  sessions == 1 and segments >= 1 and watch_rows == 1)
    finally:
        engine_mod.open_camera, engine_mod.FaceMetrics = real_open, real_fm


def test_ui() -> None:
    """界面层冒烟：离屏建出小窗和悬浮球，喂一遍引擎会发的信号，再点几个控件。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication

    from assistant.bridge import Bridge
    from assistant.ui.assets import SpriteSet
    from assistant.ui.panel import Panel
    from assistant.ui.pet_ball import PetBall

    app = QApplication.instance() or QApplication([])
    sprites = SpriteSet(os.path.join(ROOT, "assistant", "assets", "sprites"))
    bridge = Bridge()
    sent: list[tuple] = []
    panel = Panel(bridge, sprites, lambda cmd, **kw: sent.append((cmd, kw)))
    events: list[str] = []
    panel.opened.connect(lambda: events.append("opened"))
    panel.closed.connect(lambda: events.append("closed"))

    snap = dict(DEFAULTS)
    snap.update(api_key_set=True, api_key_source="file")
    bridge.settings.emit(snap)
    now = datetime.now()
    bridge.reminders.emit([
        {"id": 3, "text": "接水",
         "due_at": (now + timedelta(minutes=25)).isoformat(timespec="seconds"),
         "repeat": None, "interval_s": None, "enabled": True, "source": "user"},
        {"id": None, "text": "该喝水啦",
         "due_at": (now + timedelta(minutes=58)).isoformat(timespec="seconds"),
         "repeat": "interval", "interval_s": 3600, "enabled": True, "source": "water"},
    ])
    frame = QImage(504, 283, QImage.Format.Format_RGB888)     # 1.5 倍屏上的预览帧
    frame.fill(QColor("#3366AA"))
    frame.setDevicePixelRatio(1.5)
    bridge.frame.emit(frame)
    bridge.status.emit({
        "mode": "realtime", "camera_on": True, "state": "head_down", "state_label": "低头",
        "state_dur": 12.0, "calibrating": False, "face": True,
        "metrics": {"pitch": 31.7, "yaw": 1.9, "ear": 0.16, "d_pitch": 22.6, "d_yaw": 2.5},
        "baseline": "pitch 9.1° yaw -0.6° EAR 0.29",
        "totals": {"focused": 754.0, "head_down": 62.0},
        "fps": 9.8, "watch_enabled": True, "watch_interval_min": 10, "next_watch_in_s": None,
        "llm": "idle", "llm_error": "",
    })
    check("界面：状态快照显示成状态标签、头姿和模型状态",
          panel._preview._chip.startswith("低头")
          and "pitch 31.7°（+22.6°）" in panel._values["head"].text()
          and "坐正专注 12分" in panel._values["totals"].text()
          and panel._values["llm"].text() == "已就绪 · deepseek-flash")
    check("界面：高像素比的预览帧原样收下", panel._preview._image is not None
          and panel._preview._image.width() == 504)

    bridge.say.emit("llm", "主人低头写字好认真呀", "happy")
    bridge.toast.emit("已添加：接水（12月17日 10:25）")
    bridge.watch_tick.emit({"state": "head_down", "state_label": "低头", "activity": "写字",
                            "say": "", "notable": False})
    check("界面：模型点评、提示和看护结果都显示出来",
          panel._say.text() == "主人低头写字好认真呀"
          and panel._footer.text().startswith("已添加：接水")
          and panel._values["last"].text().endswith("低头 · 写字"))

    panel.open_at(QPoint(300, 300))
    app.processEvents()
    panel.close_panel()
    deadline = time.time() + 3
    while panel.isVisible() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    check("界面：弹出和收起各发一次信号", events == ["opened", "closed"] and not panel.isVisible())

    panel._reminder_input.setText("25分钟后提醒我接水")
    panel._add_reminder()
    row = panel._reminder_list.itemWidget(panel._reminder_list.item(0))
    row._check.setChecked(False)
    row._delete_btn.click()
    water = panel._reminder_list.itemWidget(panel._reminder_list.item(1))
    water._check.setChecked(False)
    panel._key_input.setText("sk-test")
    panel._save_key()
    panel._watch_interval.setCurrentIndex(2)
    check("界面：控件操作翻译成引擎命令",
          sent == [("add_reminder", {"text": "25分钟后提醒我接水"}),
                   ("toggle_reminder", {"id": 3, "enabled": False}),
                   ("delete_reminder", {"id": 3}),
                   ("set_setting", {"key": "water_enabled", "value": False}),
                   ("set_api_key", {"key": "sk-test"}),
                   ("set_setting", {"key": "watch_interval_min", "value": 30})])
    check("界面：密钥输入框保存后清空，不留在界面上", panel._key_input.text() == "")

    ball = PetBall(sprites)
    ball.set_base_mood("sleep")
    ball.flash("bounce")
    ball.set_unread(3)
    ball.clear_flash()
    check("界面：悬浮球能切换心情、显示未读数并复位",
          ball.unread == 3 and ball._mood == "sleep")


def test_entry() -> None:
    """入口：main() 必须留住助手对象的引用，否则垃圾回收会把悬浮球和小窗收走（真实发生过）。"""
    import gc

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from assistant import __main__ as entry
    from assistant.config import AssistantConfig

    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        cfg = AssistantConfig(db_path=os.path.join(tmp, "t.db"),
                              secret_path=os.path.join(tmp, "secret.json"),
                              log_path=os.path.join(tmp, "log"))
        cfg.sprites_dir = os.path.join(ROOT, "assistant", "assets", "sprites")
        cfg.model_path = os.path.join(ROOT, "models", "face_landmarker.task")
        saved = (entry.QApplication, entry.claim_single_instance, entry.make_config,
                 entry.setup_logging, QApplication.exec)
        entry.QApplication = lambda argv: app
        entry.claim_single_instance = lambda: (None, True)
        entry.make_config = lambda args: cfg
        entry.setup_logging = lambda cfg_, verbose: None
        QApplication.exec = lambda self: 0
        try:
            code = entry.main([])
            gc.collect()
            a = entry._assistant
            check("入口：main() 之后助手对象还在，悬浮球和小窗没有被回收",
                  code == 0 and a is not None and a.ball in app.topLevelWidgets()
                  and a.panel in app.topLevelWidgets() and a.engine.is_alive())
            engine = a.engine
            entry._assistant = None
            del a
            gc.collect()
            engine.join(5)
            check("入口：助手对象一旦被回收，引擎线程跟着退出，不会留着摄像头空转",
                  not engine.is_alive())
        finally:
            (entry.QApplication, entry.claim_single_instance, entry.make_config,
             entry.setup_logging, QApplication.exec) = saved
            if entry._assistant is not None:
                entry._assistant.stop_engine()
                entry._assistant = None


def main() -> int:
    test_parse()
    test_next_due()
    test_classify()
    test_vision_json()
    test_store_and_settings()
    test_stats()
    test_client()
    test_engine()
    test_ui()
    test_entry()
    passed = sum(results)
    print(f"\n{passed}/{len(results)} 项通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
