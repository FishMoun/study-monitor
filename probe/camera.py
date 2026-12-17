import cv2

def open_camera(index=0, width=1920, height=1080, fps=30):
    """海康 MF5681 (UVC)。关键：先设分辨率，再设 MJPG，反了会静默降级成 YUY2 低帧率。"""
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    return cap
