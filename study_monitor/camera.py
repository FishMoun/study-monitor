"""海康 MF5681 (UVC) 取流。

关键：先设分辨率，再设 MJPG FOURCC。顺序反了 1080P/720P 会静默降级成 YUY2
（实测 1080P 只剩 5 FPS），而且不报错。
"""
import cv2


def open_camera(index: int = 0, width: int = 1280, height: int = 720, fps: int = 30) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开摄像头 index={index}，请确认没有被其它程序占用")
    return cap
