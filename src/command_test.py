"""Live command recognition preview; no hardware actions."""

from .blink_detector import BlinkDetector
from .command_recognizer import (
    CommandKind, CommandRecognizer, GestureKind, GestureTiming,
    SequenceTiming, classify_gesture,
)
from .mode_manager import ModeManager
from .eye_classifier import EyePrediction
from .eye_roi import EyeStatus
from .tracking_test import camera_parser, run_from_args


class CommandPreview:
    def __init__(self, recognizer: CommandRecognizer) -> None:
        self.recognizer = recognizer
        self.diagnostic = BlinkDetector(recognizer.detector.timing)
        self.manager = ModeManager(recognizer)
        self.mode = self.manager.mode
        self.previous_mode = None
        self.previous_ms = None
        self.previous_status = None
        self.fps = None
        self.last_event = None
        self.last_gesture = None
        self.last_gap = None
        self.last_intentional_reopen = None
        self.last_command = None
        self.last_reason = None
        self.previous_reason = None
        self.command_count = 0
        print("[MODE] SLEEP | Test only; no hardware actions", flush=True)

    def __call__(
        self, status: EyeStatus, prediction: EyePrediction | None, timestamp_ms: int
    ) -> tuple[str, ...]:
        gap = None if self.previous_ms is None else timestamp_ms - self.previous_ms
        sample_lost = gap is not None and gap > self.recognizer.timing.max_sample_gap_ms
        mode_changed = self.previous_mode is not None and self.previous_mode != self.mode
        if gap is not None and gap > 0:
            rate = 1000 / gap
            self.fps = rate if self.fps is None or sample_lost else 0.8 * self.fps + 0.2 * rate
        self.previous_ms = timestamp_ms
        self.previous_mode = self.mode
        if status != self.previous_status:
            if status is EyeStatus.UNKNOWN:
                print("[TRACKING] LOST", flush=True)
            elif self.previous_status is EyeStatus.UNKNOWN:
                print("[TRACKING] ROI available; awaiting stable eye state", flush=True)
        self.previous_status = status

        reset = status is EyeStatus.UNKNOWN or sample_lost or mode_changed
        event = self.diagnostic.update(
            "UNKNOWN" if reset else status.value, timestamp_ms
        )
        if reset:
            self.last_intentional_reopen = None
            self.last_gap = None
        old_count = self.recognizer.count
        result = self.manager.update(status.value, timestamp_ms)
        if event is not None:
            self.last_event = event
            self.last_gesture = classify_gesture(event, self.recognizer.gesture_timing)
            if self.last_gesture is GestureKind.INTENTIONAL and self.mode == "ACTIVE":
                onset = event.reopened_at_ms - event.duration_ms
                self.last_gap = (None if self.last_intentional_reopen is None
                                 else onset - self.last_intentional_reopen)
                self.last_intentional_reopen = event.reopened_at_ms
            gap_text = "--" if self.last_gap is None else f"{self.last_gap} ms"
            print(f"[GESTURE] {self.last_gesture} | {event.duration_ms} ms | "
                  f"Last intentional gap: {gap_text}", flush=True)
        if self.recognizer.count != old_count:
            print(f"[SEQUENCE] Count: {self.recognizer.count}", flush=True)
        if result.reason:
            self.last_reason = result.reason
            if result.reason != self.previous_reason:
                label = "CANCELLED" if result.cancelled else "IGNORED"
                print(f"[{label}] {result.reason}", flush=True)
        self.previous_reason = result.reason
        if result.cancelled or result.reason == "INCOMPLETE_SEQUENCE":
            self.last_intentional_reopen = None
        if result.command is not None:
            self.last_command = result.command
            self.command_count += 1
            self.last_reason = None
            print(f"[COMMAND] {result.command} | Test only", flush=True)
            if self.recognizer.count == 0:
                self.last_intentional_reopen = None
        if self.mode != self.manager.mode:
            self.mode = self.manager.mode
            print(f"[MODE] {self.mode} | {self.manager.reason}", flush=True)

        fps = "--" if self.fps is None else f"{self.fps:.1f}"
        duration = "--" if self.last_event is None else f"{self.last_event.duration_ms} ms"
        gap_text = "--" if self.last_gap is None else f"{self.last_gap} ms"
        tracking = "UNAVAILABLE" if status is EyeStatus.UNKNOWN else "ROI READY"
        return (
            f"TEST ONLY | Mode: {self.mode} | Tracking: {tracking} | FPS: {fps}",
            f"Closure: {self.recognizer.detector.current_closure_ms} ms | Last: {duration}",
            f"Diagnostic gesture: {self.last_gesture or '--'} | Gap: {gap_text}",
            f"Sequence: {self.recognizer.state} | Count: {self.recognizer.count}",
            f"Last command: {self.last_command or '--'} | Total: {self.command_count}",
            f"Last reason: {self.last_reason or '--'}",
        )


def main() -> int:
    parser = camera_parser(__doc__)
    gesture_defaults = GestureTiming()
    sequence_defaults = SequenceTiming()
    gesture_fields = (
        "natural_min_ms", "natural_max_ms", "intentional_min_ms",
        "intentional_max_ms", "activation_min_ms", "activation_max_ms",
    )
    for field in gesture_fields:
        parser.add_argument("--" + field.replace("_", "-"), type=int,
                            default=getattr(gesture_defaults, field),
                            help=("Sleep-only acceptance bound (default: %(default)s)"
                                  if field.startswith("activation") else
                                  "milliseconds (default: %(default)s)"))
    parser.add_argument("--min-gap-ms", type=int, default=sequence_defaults.min_gap_ms)
    parser.add_argument("--max-gap-ms", type=int, default=sequence_defaults.max_gap_ms,
                        help="Also sets sequence completion timeout")
    parser.add_argument("--max-sample-gap-ms", type=int,
                        default=sequence_defaults.max_sample_gap_ms)
    args = parser.parse_args()
    try:
        gestures = GestureTiming(**{field: getattr(args, field) for field in gesture_fields})
        timing = SequenceTiming(min_gap_ms=args.min_gap_ms,
                                max_gap_ms=args.max_gap_ms,
                                completion_timeout_ms=args.max_gap_ms,
                                max_sample_gap_ms=args.max_sample_gap_ms)
        if gestures.natural_min_ms < 60:
            raise ValueError("Natural minimum cannot be below detector minimum of 60 ms")
    except ValueError as error:
        parser.error(str(error))
    print(f"[TIMING] {gestures} | {timing}", flush=True)
    return run_from_args(parser, args, CommandPreview(CommandRecognizer(timing, gestures)))


if __name__ == "__main__":
    raise SystemExit(main())
