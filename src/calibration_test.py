"""Collect labelled blink observations; never execute device commands."""
import csv
from datetime import datetime
from pathlib import Path

from .blink_detector import BlinkDetector
from .eye_roi import EyeStatus
from .tracking_test import camera_parser, run_from_args


class Collector:
    def __init__(self, writer, stream, label, trial):
        self.writer = writer
        self.stream = stream
        self.label = label
        self.trial = trial
        self.detector = BlinkDetector()
        self.origin = None
        self.previous = None
        self.reopened = None
        self.lost = False
        self.count = 0

    def __call__(self, status, prediction, timestamp_ms):
        if self.origin is None:
            self.origin = timestamp_ms
        elapsed = timestamp_ms - self.origin
        gap = self.previous is not None and timestamp_ms - self.previous > self.detector.timing.max_gap_ms
        self.previous = timestamp_ms
        if status == EyeStatus.UNKNOWN or gap:
            if not self.lost or gap:
                reason = "SAMPLE_GAP" if gap else "TRACKING_LOST"
                self.writer.writerow([self.label, self.trial, reason, elapsed, "", "", ""])
                self.stream.flush()
                print(f"[QUALITY] {reason} at {elapsed} ms", flush=True)
            self.lost = True
            self.reopened = None
            self.detector.update("UNKNOWN", timestamp_ms)
        else:
            if self.lost:
                self.writer.writerow([self.label, self.trial, "RECOVERY", elapsed, "", "", ""])
                self.stream.flush()
                self.lost = False
            event = self.detector.update(status.value, timestamp_ms)
            if event is not None:
                onset = event.reopened_at_ms - event.duration_ms
                interval = "" if self.reopened is None else onset - self.reopened
                self.reopened = event.reopened_at_ms
                self.count += 1
                self.writer.writerow([self.label, self.trial, "CLOSURE", elapsed,
                                      onset - self.origin, event.duration_ms, interval])
                self.stream.flush()
                print(f"[SAMPLE {self.count}] {event.duration_ms} ms | gap: {interval} ms", flush=True)
        return (f"COLLECTION ONLY | {self.label} | Trial {self.trial}",
                f"Samples: {self.count} | Time: {elapsed / 1000:.1f} s",
                "Look at camera. Blink comfortably. Q/Esc to finish.")


def main():
    parser = camera_parser(__doc__)
    parser.add_argument("--label", required=True,
                        choices=("natural", "intentional", "activation", "light", "fan"))
    parser.add_argument("--trial", type=int, default=1)
    args = parser.parse_args()
    if args.trial < 1:
        parser.error("--trial must be positive")
    folder = Path(__file__).resolve().parents[1] / ".tmp" / "calibration"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = folder / f"{args.label}_{args.trial}_{stamp}.csv"
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["label", "trial", "event", "elapsed_ms", "onset_ms",
                         "duration_ms", "gap_from_previous_reopen_ms"])
        collector = Collector(writer, stream, args.label, args.trial)
        print(f"[COLLECTION] {args.label} | trial {args.trial} | no commands", flush=True)
        result = run_from_args(parser, args, collector)
    print(f"[SAVED] {path} | {collector.count} closures | exit={result}", flush=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
