"""MediaPipe adapter for locating a single eye in laptop mode."""

from pathlib import Path
from time import monotonic_ns
from typing import Literal

import cv2
import mediapipe as mp
import numpy as np

from .eye_roi import Point


MODEL = (Path(__file__).resolve().parents[1] / "models" / "face_landmarker"
         / "face_landmarker.task")
# Anatomical sides, using the two corners of each eye on the face mesh.
EYE_POINTS = {"right": (33, 133), "left": (362, 263)}


class FaceEyeLocator:
    def __init__(self, eye: Literal["left", "right"], model_path: Path = MODEL) -> None:
        self._indices = EYE_POINTS[eye]
        self._last_timestamp = -1
        if not model_path.is_file():
            raise FileNotFoundError(model_path)
        options = mp.tasks.vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(
                model_asset_path=str(model_path), delegate=mp.tasks.BaseOptions.Delegate.CPU,
            ),
            running_mode=mp.tasks.vision.RunningMode.VIDEO,
            num_faces=1,
        )
        self._landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(options)

    def corners(self, frame: np.ndarray) -> tuple[Point, Point] | None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        timestamp = max(monotonic_ns() // 1_000_000, self._last_timestamp + 1)
        self._last_timestamp = timestamp
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        faces = self._landmarker.detect_for_video(image, timestamp).face_landmarks
        if not faces or len(faces[0]) <= max(self._indices):
            return None
        first, second = (faces[0][index] for index in self._indices)
        if first.x is None or first.y is None or second.x is None or second.y is None:
            return None
        for point in (first, second):
            for score in (point.visibility, point.presence):
                if score is not None and not 0.5 <= score <= 1.0:
                    return None
        return (first.x, first.y), (second.x, second.y)

    def close(self) -> None:
        self._landmarker.close()
