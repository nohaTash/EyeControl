"""Camera-independent classification of completed eye closures."""

from dataclasses import dataclass
from enum import StrEnum

from .blink_detector import BlinkDetector, BlinkEvent, BlinkTiming


class GestureKind(StrEnum):
    NATURAL = "NATURAL"
    INTENTIONAL = "INTENTIONAL"
    INVALID = "INVALID"


@dataclass(frozen=True)
class GestureTiming:
    natural_min_ms: int = 60
    natural_max_ms: int = 400
    intentional_min_ms: int = 700
    intentional_max_ms: int = 1800
    activation_min_ms: int = 1000
    activation_max_ms: int = 1800

    def __post_init__(self) -> None:
        if not (
            0 < self.natural_min_ms <= self.natural_max_ms
            < self.intentional_min_ms <= self.intentional_max_ms
            
            and self.intentional_min_ms <= self.activation_min_ms
            <= self.activation_max_ms <= self.intentional_max_ms
        ):
            raise ValueError(
                "Activation must be a subset of the intentional range; natural and intentional must not overlap."
            )


def classify_duration(
    duration_ms: int, timing: GestureTiming = GestureTiming()
) -> GestureKind:
    if timing.natural_min_ms <= duration_ms <= timing.natural_max_ms:
        return GestureKind.NATURAL
    if timing.intentional_min_ms <= duration_ms <= timing.intentional_max_ms:
        return GestureKind.INTENTIONAL
    return GestureKind.INVALID


def classify_gesture(
    event: BlinkEvent, timing: GestureTiming = GestureTiming()
) -> GestureKind:
    return classify_duration(event.duration_ms, timing)


@dataclass(frozen=True)
class SequenceTiming:
    min_gap_ms: int = 700
    max_gap_ms: int = 3000
    completion_timeout_ms: int = 3000
    max_sample_gap_ms: int = 150

    def __post_init__(self):
        if not (0 < self.min_gap_ms <= self.max_gap_ms
                == self.completion_timeout_ms and self.max_sample_gap_ms > 0):
            raise ValueError("Invalid sequence timing")


class CommandKind(StrEnum):
    ACTIVATE = "ACTIVATE"
    LIGHT_TOGGLE = "LIGHT_TOGGLE"
    FAN_TOGGLE = "FAN_TOGGLE"


class SequenceState(StrEnum):
    IDLE = "IDLE"
    COLLECTING = "COLLECTING"
    WAITING_CLOSURE = "WAITING_CLOSURE"
    DISCARDING = "DISCARDING"


@dataclass(frozen=True)
class RecognitionResult:
    command: CommandKind | None = None
    cancelled: bool = False
    reason: str | None = None


class CommandRecognizer:
    """Owns a detector; feed every observation, with externally supplied mode."""

    def __init__(self, timing: SequenceTiming = SequenceTiming(),
                 gesture_timing: GestureTiming = GestureTiming()):
        self.timing = timing
        self.gesture_timing = gesture_timing
        self.detector = BlinkDetector(BlinkTiming(
            max_gap_ms=timing.max_sample_gap_ms))
        self._previous_ms = None
        self._mode = None
        self._clear()

    def _clear(self):
        self.count = 0
        self._last_reopen = None
        self._discard = False
        self._quiet_since = None

    @property
    def state(self) -> SequenceState:
        if self._discard:
            return SequenceState.DISCARDING
        if self.count:
            return (SequenceState.WAITING_CLOSURE if self.detector.closure_in_progress
                    else SequenceState.COLLECTING)
        return SequenceState.IDLE

    def _cancel(self, reason, discard=False):
        self._clear()
        self._discard = discard
        return RecognitionResult(cancelled=True, reason=reason)

    def _finish(self):
        count = self.count
        self._clear()
        if count == 2:
            return RecognitionResult(CommandKind.LIGHT_TOGGLE)
        if count == 3:
            return RecognitionResult(CommandKind.FAN_TOGGLE)
        return RecognitionResult(reason="INCOMPLETE_SEQUENCE")

    def update(self, status, timestamp_ms: int, mode: str) -> RecognitionResult:
        if mode not in ("SLEEP", "ACTIVE", "TRACKING_PAUSED"):
            raise ValueError("Unknown mode")
        if status not in ("OPEN", "CLOSED", "UNKNOWN"):
            raise ValueError("Unknown eye status")
        gap = 0 if self._previous_ms is None else timestamp_ms - self._previous_ms
        if gap < 0:
            raise ValueError("Timestamps must be monotonic")
        changed = self._mode is not None and mode != self._mode
        self._previous_ms, self._mode = timestamp_ms, mode
        if status == "UNKNOWN" or gap > self.timing.max_sample_gap_ms or changed:
            self.detector.update("UNKNOWN", timestamp_ms)
            return self._cancel("TRACKING_LOST" if status == "UNKNOWN" else
                                "SAMPLE_GAP" if gap > self.timing.max_sample_gap_ms
                                else "MODE_CHANGED")
        if mode == "TRACKING_PAUSED":
            self.detector.update("UNKNOWN", timestamp_ms)
            self._clear()
            return RecognitionResult()

        previous_start = self.detector.closure_started_at_ms
        event = self.detector.update(status, timestamp_ms)
        start = self.detector.closure_started_at_ms
        gesture = classify_gesture(event, self.gesture_timing) if event else None
        if mode == "SLEEP":
            if (gesture == GestureKind.INTENTIONAL and event is not None
                    and self.gesture_timing.activation_min_ms <= event.duration_ms
                    <= self.gesture_timing.activation_max_ms):
                return RecognitionResult(CommandKind.ACTIVATE)
            return RecognitionResult()

        if self._discard:
            if status != "OPEN" or self.detector.closure_in_progress:
                self._quiet_since = None
            elif self._quiet_since is None:
                self._quiet_since = timestamp_ms
            elif timestamp_ms - self._quiet_since >= self.timing.completion_timeout_ms:
                self._clear()
            return RecognitionResult()

        result = RecognitionResult()
        if self.count:
            deadline = self._last_reopen + self.timing.completion_timeout_ms
            # A new closure after the deadline belongs to the next sequence.
            # A closure already pending at the deadline must be classified first.
            if timestamp_ms >= deadline and (
                (start is None and previous_start is None and event is None)
                or (start is not None and start > deadline)
            ):
                result = self._finish()
            elif status == "CLOSED" and start is not None and (
                timestamp_ms - start > self.gesture_timing.intentional_max_ms
            ):
                return self._cancel("INVALID_CLOSURE", discard=True)

        if event is not None:
            if gesture == GestureKind.INTENTIONAL:
                if self.count:
                    onset = event.reopened_at_ms - event.duration_ms
                    gap = onset - self._last_reopen
                    if gap < self.timing.min_gap_ms:
                        return self._cancel("GAP_TOO_SHORT", discard=True)
                    if gap > self.timing.max_gap_ms:
                        result = self._finish()
                self.count += 1
                self._last_reopen = event.reopened_at_ms
                if self.count >= 4:
                    return self._cancel("TOO_MANY_BLINKS", discard=True)
            elif self.count and gesture != GestureKind.NATURAL:
                return self._cancel("INVALID_CLOSURE", discard=True)

        if (self.count and not self.detector.closure_in_progress
                and status == "OPEN"
                and timestamp_ms >= self._last_reopen + self.timing.completion_timeout_ms):
            return self._finish()
        return result
