import os
import time
import cv2

W, H, FPS = 1920, 1080, 30

os.makedirs("probe/frames", exist_ok=True)

def open_camera(index=0, width=W, height=H, fps=FPS):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    # 关键顺序：先分辨率，后 FOURCC。反过来 1080P 会静默回落成 YUY2（约 5 FPS）
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    return cap

cap = open_camera()
print("isOpened:", cap.isOpened())
print("实际分辨率:", int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "x", int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
f = int(cap.get(cv2.CAP_PROP_FOURCC))
print("实际编码:", "".join(chr((f >> (8 * i)) & 0xFF) for i in range(4)))
print("标称帧率:", cap.get(cv2.CAP_PROP_FPS))

ok, first = cap.read()
print("首帧:", None if first is None else first.shape)
cv2.imwrite("probe/frames/verify_1080p.jpg", first)

DUR = 20
t0 = time.time()
c0 = time.process_time()
n = fail = 0
intervals = []
last = time.time()
while time.time() - t0 < DUR:
    ok, frame = cap.read()
    now = time.time()
    if ok and frame is not None:
        n += 1
        intervals.append(now - last)
    else:
        fail += 1
    last = now
dt = time.time() - t0
dcpu = time.process_time() - c0
intervals.sort()
print(f"连续 {dt:.1f}s：成功 {n} 帧，失败 {fail} 次")
print(f"平均帧率 {n/dt:.1f} FPS")
print(f"帧间隔 中位 {intervals[len(intervals)//2]*1000:.1f}ms / P95 {intervals[int(len(intervals)*0.95)]*1000:.1f}ms / 最大 {intervals[-1]*1000:.1f}ms")
print(f"进程 CPU 占用约 {dcpu/dt*100:.0f}%（含解码与格式转换）")
cap.release()

# 释放后重新打开，确认可重复
cap2 = open_camera()
ok, frame = cap2.read()
print("重开测试:", "OK" if ok and frame is not None else "失败", None if frame is None else frame.shape)
cap2.release()
