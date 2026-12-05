"""Camera preview with automatic laptop and calibrated glasses modes."""

import argparse
import sys
from time import monotonic_ns
from typing import TYPE_CHECKING, Callable

import cv2
import numpy as np

from .eye_classifier import EyeClassifier, EyePrediction
from .eye_presence import MIN_ROI_SIDE, EyePresence, PresenceResult, PresenceSettings
from .laptop_eye_presence import LaptopEyePresence
from .eye_roi import Box, EyeStatus, classify_roi, eye_box

if TYPE_CHECKING:
    from .face_landmarks import FaceEyeLocator


WINDOW = "EyeControl - Eye tracking"
COLORS = {EyeStatus.OPEN: (0, 255, 0), EyeStatus.CLOSED: (0, 0, 255),
          EyeStatus.UNKNOWN: (0, 215, 255)}
Overlay = Callable[[EyeStatus, EyePrediction | None, int], tuple[str, ...]]
ROI_STEP = 4
# HighGUI returns backend-specific full codes for arrows.
ROI_MOVES = {
    ord("a"): (-1, 0), 0x250000: (-1, 0), 65361: (-1, 0), 0x01000012: (-1, 0),
    ord("w"): (0, -1), 0x260000: (0, -1), 65362: (0, -1), 0x01000013: (0, -1),
    ord("d"): (1, 0), 0x270000: (1, 0), 65363: (1, 0), 0x01000014: (1, 0),
    ord("s"): (0, 1), 0x280000: (0, 1), 65364: (0, 1), 0x01000015: (0, 1),
}


def adjust_roi(box: Box, key: int, width: int, height: int) -> Box:
    left, top, right, bottom = box
    old_width, old_height = right - left, bottom - top
    dx, dy = ROI_MOVES.get(key, (0, 0))
    size_delta = {ord("+"): ROI_STEP, ord("="): ROI_STEP, ord("-"): -ROI_STEP}.get(key, 0)
    new_width = min(width, max(min(width, MIN_ROI_SIDE), old_width + size_delta))
    new_height = min(height, max(min(height, MIN_ROI_SIDE), old_height + size_delta))
    left = min(width - new_width, max(0, left + dx * ROI_STEP + (old_width - new_width) // 2))
    top = min(height - new_height, max(0, top + dy * ROI_STEP + (old_height - new_height) // 2))
    return left, top, left + new_width, top + new_height


def draw_box(frame: np.ndarray, box: Box, color: tuple[int, int, int]) -> None:
    left, top, right, bottom = box
    cv2.rectangle(frame, (left, top), (right - 1, bottom - 1), color, 2)


def presence_overlay(presence: EyePresence, result: PresenceResult) -> tuple[str, ...]:
    opened = "--" if result.open_score is None else f"{result.open_score:.3f}"
    closed = "--" if result.closed_score is None else f"{result.closed_score:.3f}"
    elapsed = "--" if result.matching_ms is None else f"{result.matching_ms:.2f} ms"
    validation = "VALID" if result.box is not None else "INVALID"
    return (
        f"Calibration: {presence.calibration_status}  Eye presence: {validation}",
        f"Open match: {opened}  Closed match: {closed}  Matching: {elapsed}",
        f"UNKNOWN reason: {result.reason or '--'}",
        "Space: capture/pause/resume | R: recalibrate",
        "WASD/arrows: move | +/-: resize | Esc/Q: quit",
    )


def run(
    camera_index: int,
    classifier: EyeClassifier,
    *,
    locator: "FaceEyeLocator | None" = None,
    calibrated_roi: tuple[float, float, float, float] | None = None,
    extra_overlay: Overlay | None = None,
    presence_settings: PresenceSettings = PresenceSettings(),
) -> None:
    if locator is None and calibrated_roi is None:
        raise ValueError("A calibrated ROI is required without a face locator.")
    camera = cv2.VideoCapture()
    window_created = False
    presence = None
    frame_size = None
    laptop_presence = LaptopEyePresence(presence_settings) if locator is not None else None
    try:
        if not camera.open(camera_index):
            raise RuntimeError(f"Cannot open camera {camera_index}.")
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        window_created = True
        while True:
            ok, frame = camera.read()
            timestamp_ms = monotonic_ns() // 1_000_000
            if (not ok or frame is None or not frame.size or frame.ndim != 3
                    or frame.shape[2] != 3 or frame.dtype != np.uint8):
                if extra_overlay is not None:
                    extra_overlay(EyeStatus.UNKNOWN, None, timestamp_ms)
                raise RuntimeError(f"Camera {camera_index} returned an invalid frame.")

            height, width = frame.shape[:2]
            if locator is None:
                if presence is None or frame_size != (width, height):
                    left, top, right, bottom = calibrated_roi
                    initial_box = (round(left * width), round(top * height),
                                   round(right * width), round(bottom * height))
                    presence = EyePresence(adjust_roi(initial_box, 0, width, height), presence_settings)
                    frame_size = width, height
                result = presence.observe(frame)
                box = result.box
                display = frame.copy()
                draw_box(display, presence.search_window(width, height), (255, 180, 0))
                draw_box(display, presence.roi, (255, 255, 255))
                if result.matched_box is not None:
                    draw_box(display, result.matched_box, (200, 0, 255))
                details = presence_overlay(presence, result)
            else:
                candidate = eye_box(width, height, locator.corners(frame))
                result = laptop_presence.observe(frame, candidate)
                box = result.box
                display = frame.copy()
                if candidate is not None:
                    draw_box(display, candidate, (255, 255, 255))
                details = presence_overlay(laptop_presence.matcher, result)[:3] + (
                    "Space: capture open/closed | R: recalibrate | Esc/Q: quit",)

            status, prediction = classify_roi(frame, box, classifier)
            color = COLORS[status]
            if box is not None and presence is None:
                draw_box(display, box, color)
            line = status.value
            if prediction is not None:
                line += (f"  open {prediction.scores['open']:.3f}"
                         f"  closed {prediction.scores['closed']:.3f}"
                         f"  {prediction.inference_ms:.2f} ms")
            lines = [(line, color)]
            lines.extend((detail, (255, 255, 255)) for detail in details)
            if extra_overlay is not None:
                lines.extend((text, (255, 255, 255))
                             for text in extra_overlay(status, prediction, timestamp_ms))
            for row, (text, text_color) in enumerate(lines, start=1):
                y = 24 * row
                cv2.putText(display, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, (0, 0, 0), 4, cv2.LINE_AA)
                cv2.putText(display, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, text_color, 1, cv2.LINE_AA)
            cv2.imshow(WINDOW, display)
            key = cv2.waitKey(1) & 0xFF if presence is None else cv2.waitKeyEx(1)
            if ord("A") <= key <= ord("Z"):
                key += ord("a") - ord("A")
            if key in (27, ord("q")):
                return
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return
            if laptop_presence is not None:
                if key == ord(" ") and not laptop_presence.matcher.calibrated:
                    laptop_presence.capture(frame, candidate)
                elif key == ord("r"):
                    laptop_presence.reset()
            if presence is not None:
                if key == ord(" "):
                    if presence.calibrated:
                        presence.toggle_pause()
                    else:
                        presence.capture(frame)
                elif key == ord("r"):
                    presence.reset()
                elif key in ROI_MOVES or key in (ord("+"), ord("="), ord("-")):
                    presence.set_roi(adjust_roi(presence.roi, key, width, height))
    finally:
        camera.release()
        if window_created:
            cv2.destroyAllWindows()


def camera_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("mode", choices=("laptop", "glasses"))
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--eye", choices=("left", "right"), default="right")
    parser.add_argument("--roi", nargs=4, type=float, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="Initial normalized glasses calibration ROI edges from 0 to 1.")
    defaults = PresenceSettings()
    for field in ("open_threshold", "closed_threshold", "peak_margin"):
        parser.add_argument(f"--{field.replace('_', '-')}", type=float, default=getattr(defaults, field),
                            help=f"Provisional eye matching setting (default: %(default)s).")
    return parser


def run_from_args(
    parser: argparse.ArgumentParser, args: argparse.Namespace, extra_overlay: Overlay | None = None
) -> int:
    if args.mode == "glasses":
        if args.roi is None:
            parser.error("glasses mode requires --roi LEFT TOP RIGHT BOTTOM")
        left, top, right, bottom = args.roi
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            parser.error("ROI edges must be ordered and within [0, 1]")
        try:
            settings = PresenceSettings(args.open_threshold, args.closed_threshold, args.peak_margin)
        except ValueError as error:
            parser.error(str(error))

    try:
        classifier = EyeClassifier()
        if args.mode == "glasses":
            if extra_overlay is None:
                from .blink_detector import BlinkDetector
                from .blink_test import BlinkPreview

                extra_overlay = BlinkPreview(BlinkDetector())
            run(args.camera, classifier, calibrated_roi=(left, top, right, bottom),
                extra_overlay=extra_overlay, presence_settings=settings)
        else:
            from .face_landmarks import FaceEyeLocator

            locator = FaceEyeLocator(args.eye)
            try:
                settings = PresenceSettings(args.open_threshold, args.closed_threshold, args.peak_margin)
                run(args.camera, classifier, locator=locator, extra_overlay=extra_overlay,
                    presence_settings=settings)
            finally:
                locator.close()
    except (ImportError, OSError, RuntimeError, ValueError, cv2.error) as error:
        print(f"EyeControl: {error}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = camera_parser(__doc__)
    return run_from_args(parser, parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
