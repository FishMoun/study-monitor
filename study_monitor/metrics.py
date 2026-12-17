"""MediaPipe Face Landmarker 封装：逐帧输出头姿、EAR、视线、人脸框。"""
from __future__ import annotations

import math

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

R_EYE = [33, 160, 158, 133, 153, 144]
L_EYE = [362, 385, 387, 263, 373, 380]
R_IRIS, L_IRIS = 468, 473
R_CORNERS, R_LIDS = (33, 133), (159, 145)
L_CORNERS, L_LIDS = (263, 362), (386, 374)


def _ear(p: np.ndarray) -> float:
    v1 = np.linalg.norm(p[1] - p[5])
    v2 = np.linalg.norm(p[2] - p[4])
    h = np.linalg.norm(p[0] - p[3])
    return float((v1 + v2) / (2.0 * h + 1e-6))


def _gaze(pts: np.ndarray, iris: int, corners: tuple, lids: tuple) -> tuple:
    c0, c1 = pts[corners[0]], pts[corners[1]]
    top, bot = pts[lids[0]], pts[lids[1]]
    cx, w = (c0[0] + c1[0]) / 2.0, abs(c1[0] - c0[0])
    cy, h = (top[1] + bot[1]) / 2.0, abs(bot[1] - top[1])
    i = pts[iris]
    return float((i[0] - cx) / (w + 1e-6)), float((i[1] - cy) / (h + 1e-6))


class FaceMetrics:
    def __init__(self, model_path: str, num_faces: int = 1):
        base = mp_python.BaseOptions(model_asset_path=model_path)
        opts = vision.FaceLandmarkerOptions(
            base_options=base,
            running_mode=vision.RunningMode.VIDEO,
            num_faces=num_faces,
            output_face_blendshapes=False,
            output_facial_transformation_matrixes=True,
        )
        self._lm = vision.FaceLandmarker.create_from_options(opts)

    def process(self, frame_bgr: np.ndarray, ts_ms: int) -> tuple[dict, np.ndarray | None]:
        h, w = frame_bgr.shape[:2]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        res = self._lm.detect_for_video(image, int(ts_ms))
        out: dict = {"face": False}
        if not res.face_landmarks:
            return out, None
        lms = res.face_landmarks[0]
        pts = np.array([[p.x * w, p.y * h] for p in lms], dtype=np.float32)
        xs, ys = pts[:, 0], pts[:, 1]
        out["face"] = True
        out["bbox"] = (float(xs.min() / w), float(ys.min() / h),
                       float((xs.max() - xs.min()) / w), float((ys.max() - ys.min()) / h))
        out["ear"] = float((_ear(pts[R_EYE]) + _ear(pts[L_EYE])) / 2.0)
        gx_r, gy_r = _gaze(pts, R_IRIS, R_CORNERS, R_LIDS)
        gx_l, gy_l = _gaze(pts, L_IRIS, L_CORNERS, L_LIDS)
        out["gaze_x"] = (gx_r + gx_l) / 2.0
        out["gaze_y"] = (gy_r + gy_l) / 2.0
        if res.facial_transformation_matrixes:
            m = np.array(res.facial_transformation_matrixes[0], dtype=np.float64)
            r = m[:3, :3]
            sy = math.sqrt(r[0, 0] ** 2 + r[1, 0] ** 2)
            out["pitch"] = math.degrees(math.atan2(r[2, 1], r[2, 2]))
            out["yaw"] = math.degrees(math.atan2(-r[2, 0], sy))
            out["roll"] = math.degrees(math.atan2(r[1, 0], r[0, 0]))
        return out, pts

    def close(self) -> None:
        self._lm.close()
