import csv
import numpy as np

rows = list(csv.DictReader(open("probe/mp_frames/guided.csv", encoding="utf-8")))
states = []
for r in rows:
    if r["state"] not in states:
        states.append(r["state"])

def f(r, k):
    return float(r[k]) if r.get(k) not in ("", None) else np.nan

print("=== 各状态：人脸检出随时间变化（每 2 秒一格，1=检出）===")
for s in states:
    rs = [r for r in rows if r["state"] == s]
    t0 = float(rs[0]["t"])
    cells = []
    for b in range(4):
        seg = [r for r in rs if b * 2 <= float(r["t"]) - t0 < (b + 1) * 2]
        if seg:
            cells.append(f"{sum(int(r['face']) for r in seg) / len(seg) * 100:3.0f}%")
        else:
            cells.append("  - ")
    print(f"{s:<8} " + "  ".join(cells))

print()
print("=== 各状态指标稳定性（均值 ± 标准差）===")
for s in states:
    rs = [r for r in rows if r["state"] == s and r["face"] == "1"]
    if not rs:
        print(f"{s:<8} 无数据")
        continue
    out = []
    for k in ("pitch", "yaw", "roll", "ear", "gaze_x", "gaze_y", "face_w"):
        v = np.array([f(r, k) for r in rs])
        v = v[~np.isnan(v)]
        out.append(f"{k}={v.mean():.2f}±{v.std():.2f}")
    print(f"{s:<8} " + "  ".join(out))

print()
print("=== 简单阈值规则在这批数据上的表现 ===")
# 规则：pitch>20 判低头/看手机；|yaw|>30 判转头；连续 2 秒无人脸判离座
rules = {"正常坐姿": lambda p, y, e, g: "正常",
         "低头写字": lambda p, y, e, g: "低头" if p > 20 else "正常",
         "转头看别处": lambda p, y, e, g: "转头" if abs(y) > 30 else ("低头" if p > 20 else "正常"),
         "看手机": lambda p, y, e, g: "低头" if p > 20 else "正常"}
for s in states:
    rs = [r for r in rows if r["state"] == s]
    cnt = {}
    for r in rs:
        if r["face"] != "1":
            lbl = "无人脸"
        else:
            lbl = rules.get(s, lambda *a: "其它")(f(r, "pitch"), f(r, "yaw"), f(r, "ear"), f(r, "gaze_y"))
        cnt[lbl] = cnt.get(lbl, 0) + 1
    tot = len(rs)
    print(f"{s:<8} " + "  ".join(f"{k} {v/tot*100:.0f}%" for k, v in sorted(cnt.items(), key=lambda x: -x[1])))

print()
print("=== 低头写字 vs 看手机：可区分性 ===")
for s in ("低头写字", "看手机"):
    rs = [r for r in rows if r["state"] == s and r["face"] == "1"]
    for k in ("pitch", "ear", "gaze_y", "face_w"):
        v = np.array([f(r, k) for r in rs]); v = v[~np.isnan(v)]
        print(f"{s:<6} {k:<7} 中位 {np.median(v):7.2f}  P10 {np.percentile(v,10):7.2f}  P90 {np.percentile(v,90):7.2f}")
    print()
