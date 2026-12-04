"""Session-local calibration and validation for a single eye crop."""

from dataclasses import dataclass
from time import perf_counter_ns

import cv2
import numpy as np

from .eye_roi import Box


MIN_ROI_SIDE = 16
MIN_CONTRAST = 8.0
MIN_CALIBRATION_ALIGNMENT = 0.45
RECOVERY_FRAMES = 2


@dataclass(frozen=True)
class PresenceSettings:
    open_threshold: float = 0.65
    closed_threshold: float = 0.65
    peak_margin: float = 0.05

    def __post_init__(self) -> None:
        if not all(0 < value <= 1 for value in (
            self.open_threshold, self.closed_threshold, self.peak_margin
        )):
            raise ValueError("Eye matching thresholds and peak margin must be in (0, 1].")


@dataclass(frozen=True)
class PresenceResult:
    box: Box | None = None
    matched_box: Box | None = None
    open_score: float | None = None
    closed_score: float | None = None
    reason: str | None = None
    matching_ms: float | None = None


class EyePresence:
    """Return a classifier-ready crop only after current-frame validation."""

    def __init__(self, roi: Box, settings: PresenceSettings = PresenceSettings()) -> None:
        self.roi = roi
        self.settings = settings
        self.reset()

    def reset(self) -> None:
        self._open: np.ndarray | None = None
        self._closed: np.ndarray | None = None
        self._valid_streak = 0
        self.paused = False
        self.calibration_error: str | None = None

    def set_roi(self, roi: Box) -> None:
        if roi != self.roi:
            self.roi = roi
            self.reset()

    @property
    def calibrated(self) -> bool:
        return self._closed is not None

    @property
    def calibration_status(self) -> str:
        if self.calibrated:
            return "PAUSED" if self.paused else "READY"
        return "CAPTURE CLOSED" if self._open is not None else "CAPTURE OPEN"

    def toggle_pause(self) -> None:
        if self.calibrated:
            self.paused = not self.paused
            self._valid_streak = 0

    def capture(self, frame: np.ndarray) -> bool:
        """Capture the requested pose from the unannotated frame."""
        if self.calibrated:
            return False
        left, top, right, bottom = self.roi
        height, width = frame.shape[:2]
        if not (0 <= left <= right - MIN_ROI_SIDE and right <= width
                and 0 <= top <= bottom - MIN_ROI_SIDE and bottom <= height):
            self.calibration_error = "Invalid calibration ROI"
            return False
        gray = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
        if gray.std() < MIN_CONTRAST:
            self.calibration_error = "Low reference contrast"
            return False
        quarter = gray.shape[1] // 4
        flanks = (slice(0, quarter), slice(-quarter, None))
        if any(gray[:, columns].std() < MIN_CONTRAST for columns in flanks):
            self.calibration_error = "Reference corners lack detail"
            return False
        if self._open is None:
            self._open = gray
        else:
            # Compare the outer quarters so the moving central lid can change.
            for columns in flanks:
                reference, candidate = self._open[:, columns], gray[:, columns]
                alignment = cv2.matchTemplate(candidate, reference, cv2.TM_CCOEFF_NORMED)[0, 0]
                if alignment < MIN_CALIBRATION_ALIGNMENT:
                    self.calibration_error = "Reference corners moved; align and retry"
                    return False
            self._closed = gray
        self.calibration_error = None
        return True

    def search_window(self, width: int, height: int) -> Box:
        left, top, right, bottom = self.roi
        dx, dy = (right - left) // 5, (bottom - top) // 5
        return max(0, left - dx), max(0, top - dy), min(width, right + dx), min(height, bottom + dy)

    def observe(self, frame: np.ndarray) -> PresenceResult:
        if self._open is None or self._closed is None:
            return PresenceResult(reason=self.calibration_error or "Calibration required")
        if self.paused:
            return PresenceResult(reason="Paused")

        started = perf_counter_ns()
        left, top, right, bottom = self.search_window(frame.shape[1], frame.shape[0])
        height, width = self._open.shape
        if right - left < width or bottom - top < height:
            self._valid_streak = 0
            return PresenceResult(reason="Search window too small")
        gray = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
        maps = [cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
                for template in (self._open, self._closed)]
        peaks = [cv2.minMaxLoc(scores) for scores in maps]
        open_score, closed_score = (peak[1] for peak in peaks)
        thresholds = (self.settings.open_threshold, self.settings.closed_threshold)
        eligible = [index for index, peak in enumerate(peaks) if peak[1] >= thresholds[index]]
        matched_box = None
        reason = "Below matching thresholds"
        if eligible:
            best = max(eligible, key=lambda index: peaks[index][1])
            _, score, _, (x, y) = peaks[best]
            matched_box = (left + x, top + y, left + x + width, top + y + height)
            if gray[y:y + height, x:x + width].std() < MIN_CONTRAST:
                reason = "Low matched crop contrast"
            else:
                mask = np.ones_like(maps[0], dtype=np.uint8)
                dx, dy = max(1, width // 10), max(1, height // 10)
                mask[max(0, y - dy):y + dy + 1, max(0, x - dx):x + dx + 1] = 0
                ambiguous = mask.any() and any(
                    cv2.minMaxLoc(scores, mask=mask)[1] >= score - self.settings.peak_margin
                    for scores in maps
                )
                reason = "Ambiguous match location" if ambiguous else None

        elapsed_ms = (perf_counter_ns() - started) / 1_000_000
        self._valid_streak = min(self._valid_streak + 1, RECOVERY_FRAMES) if reason is None else 0
        if reason is None and self._valid_streak < RECOVERY_FRAMES:
            reason = f"Recovering ({self._valid_streak}/{RECOVERY_FRAMES})"
        return PresenceResult(
            box=matched_box if reason is None else None,
            matched_box=matched_box,
            open_score=open_score,
            closed_score=closed_score,
            reason=reason,
            matching_ms=elapsed_ms,
        )
