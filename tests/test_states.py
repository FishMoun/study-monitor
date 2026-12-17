"""状态机离线测试：不需要摄像头。

    python tests/test_states.py

用实测采集的 1200 帧真实数据回放，检查五个状态是否分对；再用合成序列检查去抖逻辑。
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from study_monitor.config import Config
from study_monitor.states import Baseline, Hysteresis, State, StateMachine

CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "guided.csv")

results = []


def check(name: str, ok: bool) -> None:
    results.append(ok)
    print(("PASS  " if ok else "FAIL  ") + name)


def test_hysteresis() -> None:
    h = Hysteresis(enter_s=2.0, exit_s=1.5)
    for _ in range(19):
        h.update(True, 0.1)
    ok1 = not h.active
    h.update(True, 0.2)
    ok2 = h.active
    for _ in range(14):
        h.update(False, 0.1)
    ok3 = h.active
    h.update(False, 0.2)
    ok4 = not h.active
    check("去抖：满足 1.9 秒不触发，2.1 秒触发；不满足 1.4 秒不退出，1.6 秒退出",
          ok1 and ok2 and ok3 and ok4)


def load_segments():
    rows = list(csv.DictReader(open(CSV_PATH, encoding="utf-8")))
    segs = {}
    for r in rows:
        segs.setdefault(r["state"], []).append(r)
    return segs


def to_metrics(r):
    if r["face"] != "1":
        return {"face": False}
    return {"face": True, "pitch": float(r["pitch"]), "yaw": float(r["yaw"]),
            "roll": float(r["roll"]), "ear": float(r["ear"]),
            "gaze_x": float(r["gaze_x"]), "gaze_y": float(r["gaze_y"]),
            "bbox": (0.0, 0.0, float(r["face_w"]), 0.0)}


def replay(rows, baseline):
    cfg = Config()
    sm = StateMachine(cfg)
    sm.set_baseline(baseline, float(rows[0]["t"]))
    out = []
    for r in rows:
        out.append(sm.update(to_metrics(r), float(r["t"])))
    return out


def test_replay() -> None:
    segs = load_segments()
    normal = [r for r in segs["正常坐姿"] if r["face"] == "1"]

    def med(key):
        v = sorted(float(r[key]) for r in normal)
        return v[len(v) // 2]

    baseline = Baseline(pitch=med("pitch"), yaw=med("yaw"), ear=med("ear"),
                        face_w=med("face_w"), pitch_spread=0.0, samples=len(normal))
    print(f"基线取自正常坐姿段：pitch {baseline.pitch:.1f} yaw {baseline.yaw:.1f} "
          f"EAR {baseline.ear:.2f} face_w {baseline.face_w:.2f}")

    expect = {"正常坐姿": State.FOCUSED, "低头写字": State.HEAD_DOWN,
              "转头看别处": State.TURNED, "看手机": State.HEAD_DOWN}
    for name, want in expect.items():
        rows = segs[name]
        states = replay(rows, baseline)
        t0 = float(rows[0]["t"])
        tail = [s for r, s in zip(rows, states) if float(r["t"]) - t0 >= 4.0]
        ratio = sum(1 for s in tail if s is want) / len(tail)
        check(f"回放 {name}：后 4 秒 {ratio*100:.0f}% 判为 {want.value}", ratio >= 0.8)

    rows = segs["转头看别处"]
    states = replay(rows, baseline)
    check("回放 转头看别处：全程没有误判为离座", State.AWAY not in states)

    # 离座段：前约 2 秒还能检出人脸，之后连续丢失。离座去抖是 5 秒，
    # 所以只能在段尾进入离座，这里检查最终状态和去抖是否生效。
    rows = segs["离座"]
    states = replay(rows, baseline)
    last_face_t = max(float(r["t"]) for r in rows if r["face"] == "1")
    first_away_t = next(float(r["t"]) for r, s in zip(rows, states) if s is State.AWAY)
    check(f"回放 离座：最后状态为离座，且在最后一次检出人脸后 "
          f"{first_away_t - last_face_t:.1f} 秒才触发（去抖 5 秒）",
          states[-1] is State.AWAY and 4.9 <= first_away_t - last_face_t <= 5.3)


def synth(sm, seq):
    """seq: [(时长秒, 指标或 None)]，指标为 None 表示无人脸。"""
    t = 0.0
    out = []
    for dur, m in seq:
        steps = max(1, int(dur / 0.1))
        for _ in range(steps):
            t += 0.1
            out.append(sm.update(m if m is not None else {"face": False}, t))
    return out


def upright(ear=0.29):
    return {"face": True, "pitch": 9.0, "yaw": 0.0, "roll": 0.0, "ear": ear,
            "gaze_x": 0.0, "gaze_y": 0.0, "bbox": (0.0, 0.0, 0.17, 0.0)}


def turned():
    m = upright()
    m["yaw"] = 50.0
    return m


def down(ear=0.15):
    m = upright(ear)
    m["pitch"] = 31.0
    return m


def test_synthetic() -> None:
    cfg = Config()
    base = Baseline(pitch=9.0, yaw=0.0, ear=0.29, face_w=0.17, pitch_spread=0.0, samples=50)

    sm = StateMachine(cfg)
    sm.set_baseline(base, 0.0)
    out = synth(sm, [(3, upright()), (1.0, turned()), (3, upright())])
    check("1 秒转头尖峰不触发转头状态", State.TURNED not in out)

    sm = StateMachine(cfg)
    sm.set_baseline(base, 0.0)
    out = synth(sm, [(3, upright()), (3.0, None), (3, upright())])
    check("丢脸 3 秒不判离座", State.AWAY not in out)

    sm = StateMachine(cfg)
    sm.set_baseline(base, 0.0)
    out = synth(sm, [(3, upright()), (6.0, None), (3, upright())])
    check("丢脸 6 秒判离座，且回来后恢复", State.AWAY in out and out[-1] is State.FOCUSED)

    sm = StateMachine(cfg)
    sm.set_baseline(base, 0.0)
    out = synth(sm, [(3, upright(ear=0.10)), (8, upright(ear=0.10))])
    check("头姿端正且闭眼 8 秒判困倦", State.DROWSY in out)

    sm = StateMachine(cfg)
    sm.set_baseline(base, 0.0)
    out = synth(sm, [(3, down()), (8, down())])
    check("低头且眼睛眯着判低头，不误判困倦",
          State.HEAD_DOWN in out and State.DROWSY not in out)


def test_alerts():
    from study_monitor.alerts import AlertManager

    cfg = Config()

    am = AlertManager(cfg)
    fired = []
    for i in range(30):
        fired += am.update(State.TURNED, float(i), float(i))
    check("转头持续 20 秒提醒一次，冷却期内不重复", fired == ["turned"])

    am = AlertManager(cfg)
    fired = []
    for i in range(15):
        fired += am.update(State.DROWSY, float(i), float(i))
    check("困倦持续 10 秒提醒一次", fired == ["drowsy"])

    am = AlertManager(cfg)
    fired = []
    for i in range(1, 60 * 50 + 1):
        fired += am.update(State.FOCUSED, 5.0, float(i))
    check("久坐 45 分钟提醒一次", fired == ["sedentary"])

    am = AlertManager(cfg)
    fired = []
    for i in range(1, 60 * 30 + 1):
        fired += am.update(State.FOCUSED, 5.0, float(i))
    for i in range(60 * 30 + 1, 60 * 31 + 1):
        fired += am.update(State.AWAY, 1.0, float(i))
    for i in range(60 * 31 + 1, 60 * 60 + 1):
        fired += am.update(State.FOCUSED, 5.0, float(i))
    check("中途离座会重置久坐计时（30 分钟 + 离座 1 分钟 + 29 分钟不提醒）", fired == [])


def test_notify():
    from study_monitor.notify import notify

    notify("turned", sound=False)
    import winsound
    check("提示音接口可用（winsound.MessageBeep 存在，未实际播放）",
          hasattr(winsound, "MessageBeep"))


if __name__ == "__main__":
    test_hysteresis()
    test_replay()
    test_synthetic()
    test_alerts()
    test_notify()
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} 通过")
    raise SystemExit(1 if failed else 0)
