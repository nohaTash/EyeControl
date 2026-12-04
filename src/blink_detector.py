"""Camera-independent temporal filtering for open/closed eye observations."""

from dataclasses import dataclass
from enum import Enum, StrEnum, auto
from typing import Literal


@dataclass(frozen=True)
class BlinkTiming:
    open_debounce_ms: int = 30
    closed_debounce_ms: int = 30
    min_closure_ms: int = 60
    max_blink_ms: int = 400
    max_gap_ms: int = 150

    def __post_init__(self) -> None:
        if not (
            self.open_debounce_ms >= 0
            and 0 <= self.closed_debounce_ms <= self.min_closure_ms
            and 0 < self.min_closure_ms <= self.max_blink_ms
            and self.max_gap_ms > 0
        ):
            raise ValueError(
                "Require nonnegative debounce, closed debounce <= minimum "
                "closure <= maximum blink, and positive closure and gap limits."
            )


class BlinkEventKind(StrEnum):
    BLINK = "BLINK"
    PROLONGED_CLOSURE = "PROLONGED_CLOSURE"


@dataclass(frozen=True)
class BlinkEvent:
    kind: BlinkEventKind
    duration_ms: int
    reopened_at_ms: int


class _Phase(Enum):
    WAIT_OPEN = auto()
    OPEN = auto()
    CLOSING = auto()
    CLOSED = auto()
    REOPENING = auto()


class BlinkDetector:
    """Consume ordered eye observations with monotonic integer milliseconds."""

    def __init__(self, timing: BlinkTiming = BlinkTiming()) -> None:
        self.timing = timing
        self.blink_count = 0
        self.current_closure_ms = 0
        self.last_blink_duration_ms: int | None = None
        self.last_blink_timestamp_ms: int | None = None
        self.inter_blink_interval_ms: int | None = None
        self._previous_ms: int | None = None
        self._reset_pending()

    def _reset_pending(self) -> None:
        self._phase = _Phase.WAIT_OPEN
        self._open_since_ms: int | None = None
        self._closed_since_ms: int | None = None
        self.current_closure_ms = 0

    def update(
        self, status: Literal["OPEN", "CLOSED", "UNKNOWN"], timestamp_ms: int
    ) -> BlinkEvent | None:
        """Return an event once, after a debounced reopening."""
        if status not in ("OPEN", "CLOSED", "UNKNOWN"):
            raise ValueError(f"Unexpected eye status: {status}")
        if self._previous_ms is not None:
            gap = timestamp_ms - self._previous_ms
            if gap < 0:
                raise ValueError("Timestamps must be monotonic.")
            if gap > self.timing.max_gap_ms:
                self._reset_pending()
        self._previous_ms = timestamp_ms
        if status == "UNKNOWN":
            self._reset_pending()
            return None
        if self._phase is _Phase.WAIT_OPEN:
            if status == "CLOSED":
                self._open_since_ms = None
            else:
                if self._open_since_ms is None:
                    self._open_since_ms = timestamp_ms
                if timestamp_ms - self._open_since_ms >= self.timing.open_debounce_ms:
                    self._phase = _Phase.OPEN
            return None
        if status == "CLOSED":
            if self._phase is _Phase.OPEN:
                self._closed_since_ms = timestamp_ms
                self._phase = _Phase.CLOSING
            elif self._phase is _Phase.REOPENING:
                self._phase = _Phase.CLOSED
                self._open_since_ms = None
            self.current_closure_ms = timestamp_ms - self._closed_since_ms
            if self.current_closure_ms >= self.timing.closed_debounce_ms:
                self._phase = _Phase.CLOSED
            return None
        if self._phase in (_Phase.OPEN, _Phase.CLOSING):
            self._phase = _Phase.OPEN
            self.current_closure_ms = 0
            return None
        if self._phase is _Phase.CLOSED:
            self._phase = _Phase.REOPENING
            self._open_since_ms = timestamp_ms
            self.current_closure_ms = timestamp_ms - self._closed_since_ms
        reopened_at = self._open_since_ms
        if timestamp_ms - reopened_at < self.timing.open_debounce_ms:
            return None
        duration = self.current_closure_ms
        self.current_closure_ms = 0
        self._phase = _Phase.OPEN
        if duration < self.timing.min_closure_ms:
            return None
        if duration > self.timing.max_blink_ms:
            return BlinkEvent(BlinkEventKind.PROLONGED_CLOSURE, duration, reopened_at)
        self.blink_count += 1
        if self.last_blink_timestamp_ms is not None:
            self.inter_blink_interval_ms = reopened_at - self.last_blink_timestamp_ms
        self.last_blink_timestamp_ms = reopened_at
        self.last_blink_duration_ms = duration
        return BlinkEvent(BlinkEventKind.BLINK, duration, reopened_at)

    @property
    def closure_in_progress(self) -> bool:
        return self._phase in (_Phase.CLOSING, _Phase.CLOSED, _Phase.REOPENING)

    @property
    def closure_started_at_ms(self) -> int | None:
        return self._closed_since_ms if self.closure_in_progress else None
