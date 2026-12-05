"""Frame processing independent of camera capture and GUI event loops."""
from dataclasses import dataclass
import cv2
import numpy as np

from .eye_presence import EyePresence, PresenceSettings
from .laptop_eye_presence import LaptopEyePresence
from .eye_roi import EyeStatus, classify_roi, eye_box
from .tracking_test import adjust_roi, draw_box, COLORS


@dataclass(frozen=True)
class CameraSample:
    frame: np.ndarray | None
    status: EyeStatus
    prediction: object
    presence: object
    calibration: str
    timestamp_ms: int
    fps: float | None


class CameraPipeline:
    """Caller owns capture, locator lifetime and scheduling; no GUI calls."""
    def __init__(self, classifier, *, locator=None, roi=None,
                 settings=PresenceSettings()):
        if locator is None and (roi is None or len(roi) != 4 or
                not (0 <= roi[0] < roi[2] <= 1 and 0 <= roi[1] < roi[3] <= 1)):
            raise ValueError("Glasses mode requires normalized ROI")
        self.classifier = classifier
        self.locator = locator
        self.roi = roi
        self.settings = settings
        self.reset()

    def reset(self):
        self.laptop = LaptopEyePresence(self.settings) if self.locator is not None else None
        self.presence = None
        self.size = None
        self.previous_ms = None
        self.fps = None
        self._frame = self._candidate = None

    def capture(self):
        if self._frame is None:
            return False
        if self.laptop is not None:
            return self.laptop.capture(self._frame, self._candidate) if not self.laptop.matcher.calibrated else False
        return self.presence.capture(self._frame) if self.presence is not None and not self.presence.calibrated else False

    def process(self, frame, timestamp_ms):
        if self.previous_ms is not None and timestamp_ms < self.previous_ms:
            raise ValueError("Timestamps must be monotonic")
        valid = (isinstance(frame, np.ndarray) and frame.ndim == 3
                 and frame.shape[2] == 3 and frame.dtype == np.uint8 and frame.size)
        if not valid:
            self.reset()
            self.previous_ms = timestamp_ms
            return CameraSample(None, EyeStatus.UNKNOWN, None, None,
                                "CAPTURE OPEN", timestamp_ms, None)
        if self.previous_ms is not None and timestamp_ms > self.previous_ms:
            rate = 1000 / (timestamp_ms - self.previous_ms)
            self.fps = rate if self.fps is None else .9 * self.fps + .1 * rate
        self.previous_ms = timestamp_ms
        h, w = frame.shape[:2]
        display = frame.copy()
        if self.laptop is not None:
            candidate = eye_box(w, h, self.locator.corners(frame))
            result = self.laptop.observe(frame, candidate)
            matcher = self.laptop.matcher
            if candidate is not None:
                draw_box(display, candidate, (255, 255, 255))
        else:
            if self.presence is None or self.size != (w, h):
                l, t, r, b = self.roi
                candidate = adjust_roi((round(l*w), round(t*h), round(r*w), round(b*h)), 0, w, h)
                self.presence = EyePresence(candidate, self.settings)
                self.size = (w, h)
            matcher = self.presence
            candidate = matcher.roi
            result = matcher.observe(frame)
            draw_box(display, matcher.search_window(w, h), (255, 180, 0))
            draw_box(display, candidate, (255, 255, 255))
        self._frame = frame.copy()
        self._candidate = candidate
        status, prediction = classify_roi(frame, result.box, self.classifier)
        if result.box is not None:
            draw_box(display, result.box, COLORS[status])
        return CameraSample(display, status, prediction, result,
                            matcher.calibration_status, timestamp_ms, self.fps)
