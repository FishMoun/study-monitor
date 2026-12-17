import csv, os, time
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
from camera import open_camera
from face_metrics import FaceMetrics, draw_overlay

STATES = [
    ("正常坐姿", "请正对屏幕，保持正常坐姿"),
    ("低头写字", "请低头写字或看书"),
    ("转头看别处", "请把头转向一侧，不看屏幕"),
    ("看手机", "请拿起手机，低头看手机"),
    ("离座", "请离开座位"),
]
PREP, HOLD = 3.0, 8.0
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
os.makedirs("probe/mp_frames", exist_ok=True)


def put_cn(frame, text, xy, size=44, color=(255, 255, 255)):
    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT_PATH, size)
    d.text(xy, text, font=f, fill=color, stroke_width=3, stroke_fill=(0, 0, 0))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


cap = open_camera()
fm = FaceMetrics()
show = True
try:
    cv2.namedWindow("MediaPipe 五状态测试", cv2.WINDOW_NORMAL)
    cv2.resizeWindow("MediaPipe 五状态测试", 1280, 720)
except Exception as e:
    print("无法创建预览窗口，改为无窗口模式:", e)
    show = False

rows = []
saved = set()
ts = 0
t_all = time.time()

print("测试开始，全程约 %d 秒。按 q 或 ESC 可提前结束。" % (len(STATES) * (PREP + HOLD)), flush=True)

for name, tip in STATES:
    for phase, dur in (("prep", PREP), ("hold", HOLD)):
        t0 = time.time()
        while time.time() - t0 < dur:
            ok, frame = cap.read()
            if not ok:
                continue
            ts += 33
            m, pts = fm.process(frame, ts)
            now = time.time() - t0
            left = dur - now
            if phase == "hold":
                rec = {"state": name, "t": round(time.time() - t_all, 3), "face": int(m["face"])}
                if m["face"]:
                    for k in ("pitch", "yaw", "roll", "ear", "gaze_x", "gaze_y", "tz"):
                        rec[k] = round(m.get(k, float("nan")), 4)
                    rec["face_w"] = round(m["bbox"][2], 4)
                rows.append(rec)
                if name not in saved and now > dur * 0.6:
                    cv2.imwrite(f"probe/mp_frames/state_{name}.jpg", draw_overlay(frame.copy(), m, pts))
                    saved.add(name)
            disp = draw_overlay(frame.copy(), m, pts)
            disp = cv2.resize(disp, (1280, 720))
            if phase == "prep":
                disp = put_cn(disp, f"准备：{tip}", (40, 520), 46, (255, 220, 0))
                disp = put_cn(disp, f"{int(np.ceil(left))} 秒后开始记录", (40, 590), 40, (255, 220, 0))
            else:
                disp = put_cn(disp, f"记录中：{tip}", (40, 520), 46, (0, 255, 120))
                disp = put_cn(disp, f"还剩 {left:.1f} 秒", (40, 590), 40, (0, 255, 120))
            if show:
                cv2.imshow("MediaPipe 五状态测试", disp)
                k = cv2.waitKey(1) & 0xFF
                if k in (27, ord("q")):
                    raise KeyboardInterrupt
    print(f"完成状态：{name}", flush=True)

cap.release()
fm.close()
if show:
    cv2.destroyAllWindows()

keys = ["state", "t", "face", "pitch", "yaw", "roll", "ear", "gaze_x", "gaze_y", "face_w", "tz"]
with open("probe/mp_frames/guided.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=keys)
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in keys})

print("\n=== 各状态汇总 ===")
print(f"{'状态':<10}{'检出率':>8}{'pitch':>12}{'yaw':>12}{'roll':>10}{'EAR':>9}{'gaze_x':>9}{'gaze_y':>9}{'face_w':>9}")
for name, _ in STATES:
    rs = [r for r in rows if r["state"] == name]
    if not rs:
        continue
    fr = [r for r in rs if r["face"]]
    rate = len(fr) / len(rs) * 100
    def mm(k):
        v = np.array([r[k] for r in fr if k in r])
        return f"{v.mean():.1f}" if v.size else "-"
    def mg(k):
        v = np.array([r[k] for r in fr if k in r])
        return f"{v.mean():.2f}" if v.size else "-"
    print(f"{name:<10}{rate:>7.0f}%{mm('pitch'):>12}{mm('yaw'):>12}{mm('roll'):>10}{mg('ear'):>9}{mg('gaze_x'):>9}{mg('gaze_y'):>9}{mg('face_w'):>9}")
print("\n明细已写入 probe/mp_frames/guided.csv，各状态截图在 probe/mp_frames/state_*.jpg")
