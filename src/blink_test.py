"""Preview blink detection with either the laptop or glasses ROI source."""

from .blink_detector import BlinkDetector, BlinkEvent, BlinkTiming
from .eye_classifier import EyePrediction
from .eye_roi import EyeStatus
from .tracking_test import camera_parser, run_from_args


class BlinkPreview:
    def __init__(self, detector: BlinkDetector) -> None:
        self.detector = detector
        self._previous_ms: int | None = None
        self._fps: float | None = None
        self._last_event: BlinkEvent | None = None

    def __call__(
        self, status: EyeStatus, prediction: EyePrediction | None, timestamp_ms: int
    ) -> tuple[str, ...]:
        event = self.detector.update(status.value, timestamp_ms)
        if event is not None:
            self._last_event = event
        if self._previous_ms is not None and timestamp_ms > self._previous_ms:
            gap = timestamp_ms - self._previous_ms
            rate = 1000 / gap
            if gap > self.detector.timing.max_gap_ms or self._fps is None:
                self._fps = rate
            else:
                self._fps = 0.8 * self._fps + 0.2 * rate
        self._previous_ms = timestamp_ms

        tracking = "UNAVAILABLE" if status is EyeStatus.UNKNOWN else "ROI READY"
        fps = "--" if self._fps is None else f"{self._fps:.1f}"
        inference = "--" if prediction is None else f"{prediction.inference_ms:.2f} ms"
        last = self.detector.last_blink_duration_ms
        last_blink = "--" if last is None else f"{last} ms"
        last_event = self._last_event
        completed = "--" if last_event is None else f"{last_event.kind} {last_event.duration_ms} ms"
        return (
            f"Tracking: {tracking}  FPS: {fps}  Inference: {inference}",
            f"Blinks: {self.detector.blink_count}  Closure: {self.detector.current_closure_ms} ms",
            f"Last blink: {last_blink}  Last event: {completed}",
        )


def main() -> int:
    parser = camera_parser(__doc__)
    defaults = BlinkTiming()
    for field in ("open_debounce_ms", "closed_debounce_ms", "min_closure_ms",
                  "max_blink_ms", "max_gap_ms"):
        parser.add_argument(f"--{field.replace('_', '-')}", type=int,
                            default=getattr(defaults, field), help="milliseconds (default: %(default)s)")
    args = parser.parse_args()
    try:
        timing = BlinkTiming(
            open_debounce_ms=args.open_debounce_ms,
            closed_debounce_ms=args.closed_debounce_ms,
            min_closure_ms=args.min_closure_ms,
            max_blink_ms=args.max_blink_ms,
            max_gap_ms=args.max_gap_ms,
        )
    except ValueError as error:
        parser.error(str(error))
    return run_from_args(parser, args, BlinkPreview(BlinkDetector(timing)))


if __name__ == "__main__":
    raise SystemExit(main())
