"""Camera-independent system mode orchestration."""
from dataclasses import dataclass
from enum import StrEnum

from .command_recognizer import CommandKind, CommandRecognizer, RecognitionResult


class SystemMode(StrEnum):
    SLEEP = "SLEEP"
    ACTIVE = "ACTIVE"
    TRACKING_PAUSED = "TRACKING_PAUSED"


@dataclass(frozen=True)
class ModeTiming:
    idle_ms: int = 20000
    recovery_ms: int = 2000
    stable_open_ms: int = 30
    extension_ms: int = 15000

    def __post_init__(self):
        if not (self.idle_ms > 0 and 0 < self.stable_open_ms < self.recovery_ms
                and self.extension_ms > 0):
            raise ValueError("Invalid mode timing")


class ModeManager:
    def __init__(self, recognizer=None, timing=ModeTiming()):
        self.recognizer = recognizer if recognizer is not None else CommandRecognizer()
        self.timing = timing
        self.mode = SystemMode.SLEEP
        self.reason = "STARTUP"
        self.previous_ms = None
        self.last_activity = None
        self.lost_at = None
        self.open_since = None
        self.extending = False

    def _transition(self, mode, reason, now):
        self.mode, self.reason = mode, reason
        self.recognizer.update("UNKNOWN", now, mode)
        self.open_since = None
        if mode == SystemMode.SLEEP:
            self.last_activity = self.lost_at = None
            self.extending = False

    def camera_disconnected(self, now):
        if self.previous_ms is not None and now < self.previous_ms:
            raise ValueError("Timestamps must be monotonic")
        self.previous_ms = now
        self._transition(SystemMode.SLEEP, "CAMERA_DISCONNECTED", now)

    def update(self, status, now):
        if status not in ("OPEN", "CLOSED", "UNKNOWN"):
            raise ValueError("Unknown eye status")
        gap = 0 if self.previous_ms is None else now - self.previous_ms
        if gap < 0:
            raise ValueError("Timestamps must be monotonic")
        self.previous_ms = now
        lost = status == "UNKNOWN" or gap > self.recognizer.timing.max_sample_gap_ms
        if self.mode == SystemMode.TRACKING_PAUSED:
            if now - self.last_activity >= self.timing.idle_ms:
                self._transition(SystemMode.SLEEP, "IDLE_TIMEOUT", now)
            elif now - self.lost_at >= self.timing.recovery_ms:
                self._transition(SystemMode.SLEEP, "TRACKING_TIMEOUT", now)
            elif lost or status != "OPEN":
                self.open_since = None
            elif self.open_since is None:
                self.open_since = now
            elif now - self.open_since >= self.timing.stable_open_ms:
                self._transition(SystemMode.ACTIVE, "TRACKING_RECOVERED", now)
            return RecognitionResult()
        if self.mode == SystemMode.ACTIVE:
            if lost:
                self.lost_at = now - gap if gap > self.recognizer.timing.max_sample_gap_ms else now
                self._transition(SystemMode.TRACKING_PAUSED, "TRACKING_LOST", now)
                self.extending = False
                if now - self.last_activity >= self.timing.idle_ms:
                    self._transition(SystemMode.SLEEP, "IDLE_TIMEOUT", now)
                elif now - self.lost_at >= self.timing.recovery_ms:
                    self._transition(SystemMode.SLEEP, "TRACKING_TIMEOUT", now)
                return RecognitionResult(cancelled=True, reason="TRACKING_LOST")
            elapsed = now - self.last_activity
            pending = self.recognizer.count > 0
            if elapsed >= self.timing.idle_ms:
                if not pending or elapsed >= self.timing.idle_ms + self.timing.extension_ms:
                    self._transition(SystemMode.SLEEP, "IDLE_TIMEOUT", now)
                    return RecognitionResult(cancelled=pending, reason="IDLE_TIMEOUT")
                self.extending = True
        result = self.recognizer.update("UNKNOWN" if lost else status, now, self.mode)
        if self.mode == SystemMode.SLEEP and result.command == CommandKind.ACTIVATE:
            self.last_activity = now
            self._transition(SystemMode.ACTIVE, "ACTIVATED", now)
        elif self.mode == SystemMode.ACTIVE:
            if result.command in (CommandKind.LIGHT_TOGGLE, CommandKind.FAN_TOGGLE):
                self.last_activity = now
                self.extending = False
            elif self.extending and (result.cancelled or not self.recognizer.count):
                self._transition(SystemMode.SLEEP, "IDLE_TIMEOUT", now)
        return result
