"""Geometry and classification gating shared by the two tracking modes."""

from enum import StrEnum
from math import ceil, floor, hypot, isfinite

import numpy as np

from .eye_classifier import EyeClassifier, EyePrediction


Box = tuple[int, int, int, int]
Point = tuple[float, float]


class EyeStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"


def eye_box(width: int, height: int, corners: tuple[Point, Point] | None) -> Box | None:
    """Build a square from the two eye corners in normalized coordinates."""
    if corners is None or not all(
        isfinite(value) and 0 <= value <= 1 for point in corners for value in point
    ):
        return None
    (x1, y1), (x2, y2) = [(x * width, y * height) for x, y in corners]
    distance = hypot(x2 - x1, y2 - y1)
    if distance < 8:
        return None
    side = max(16, ceil(distance * 1.5))
    left = floor((x1 + x2 - side) / 2)
    top = floor((y1 + y2 - side) / 2)
    return left, top, left + side, top + side


def classify_roi(
    frame: np.ndarray, box: Box | None, classifier: EyeClassifier
) -> tuple[EyeStatus, EyePrediction | None]:
    """Classify a valid current crop or return UNKNOWN without a prediction."""
    if box is None or frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
        return EyeStatus.UNKNOWN, None
    left, top, right, bottom = box
    height, width = frame.shape[:2]
    if not (0 <= left < right <= width and 0 <= top < bottom <= height
            and right - left >= 16 and bottom - top >= 16):
        return EyeStatus.UNKNOWN, None
    prediction = classifier.classify(frame[top:bottom, left:right])
    return EyeStatus(prediction.label.upper()), prediction
