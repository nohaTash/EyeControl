"""Validate moving laptop eye crops using the existing calibrated matcher."""
import cv2
import numpy as np
from .eye_presence import EyePresence, PresenceResult, PresenceSettings, MIN_ROI_SIDE

SIZE = 64

class LaptopEyePresence:
    def __init__(self, settings=PresenceSettings()):
        self.matcher = EyePresence((0, 0, SIZE, SIZE), settings)

    def normalize(self, frame, box):
        if box is None or frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
            return None
        l, t, r, b = box
        h, w = frame.shape[:2]
        if not (0 <= l <= r-MIN_ROI_SIDE and r <= w and
                0 <= t <= b-MIN_ROI_SIDE and b <= h):
            return None
        return cv2.resize(frame[t:b, l:r], (SIZE, SIZE))

    def capture(self, frame, box):
        crop = self.normalize(frame, box)
        return False if crop is None else self.matcher.capture(crop)

    def reset(self):
        self.matcher.reset()

    def observe(self, frame, box):
        crop = self.normalize(frame, box)
        if crop is None:
            # A rejected observation must also reset recovery.
            self.matcher.observe(np.zeros((SIZE, SIZE, 3), dtype=np.uint8))
            return PresenceResult(reason="Invalid eye ROI")
        result = self.matcher.observe(crop)
        return PresenceResult(box=box if result.box is not None else None,
                              open_score=result.open_score,
                              closed_score=result.closed_score,
                              reason=result.reason, matching_ms=result.matching_ms)
