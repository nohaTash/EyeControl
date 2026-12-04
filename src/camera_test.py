"""Manually classify one eye using a live camera preview."""

import sys
from time import perf_counter

import cv2
import numpy as np

from .eye_classifier import EyeClassifier


WINDOW = "EyeControl - Manual eye test"
MOVE = {ord("a"): (-1, 0), ord("d"): (1, 0),
        ord("w"): (0, -1), ord("s"): (0, 1)}
RESIZE = {ord("-"): -1, ord("+"): 1, ord("="): 1}


def run_camera(classifier: EyeClassifier, camera_index: int = 0) -> None:
    camera = cv2.VideoCapture()
    window_created = False
    try:
        if not camera.open(camera_index):
            raise RuntimeError(
                f"Cannot open camera {camera_index}. Check Windows camera access "
                "and close any app using the webcam."
            )
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        window_created = True
        center = None
        side = 0
        previous_frame = None
        fps = 0.0

        while True:
            ok, frame = camera.read()
            if (not ok or frame is None or frame.size == 0
                    or frame.ndim != 3 or frame.shape[2] != 3
                    or frame.dtype != np.uint8):
                raise RuntimeError(f"Camera {camera_index} returned an invalid frame.")

            height, width = frame.shape[:2]
            limit = min(height, width)
            step = max(1, limit // 40)
            if center is None:
                center = (width // 2, height // 2)
                side = limit // 4
            side = min(limit, max(32, side))
            x = min(max(center[0] - side // 2, 0), width - side)
            y = min(max(center[1] - side // 2, 0), height - side)
            center = (x + side // 2, y + side // 2)

            prediction = classifier.classify(frame[y:y + side, x:x + side])
            now = perf_counter()
            if previous_frame is not None and now > previous_frame:
                current_fps = 1.0 / (now - previous_frame)
                fps = current_fps if fps == 0.0 else 0.8 * fps + 0.2 * current_fps
            previous_frame = now

            color = (0, 255, 0) if prediction.label == "open" else (0, 0, 255)
            cv2.rectangle(frame, (x, y), (x + side - 1, y + side - 1), color, 2)
            lines = (
                (prediction.label.upper(), color),
                (f"OPEN {prediction.scores['open']:.3f}  "
                 f"CLOSED {prediction.scores['closed']:.3f}", (255, 255, 255)),
                (f"Inference {prediction.inference_ms:.2f} ms  FPS {fps:.1f}",
                 (255, 255, 255)),
                ("WASD move | +/- resize | ESC/Q quit", (255, 255, 255)),
            )
            for row, (line, text_color) in enumerate(lines, start=1):
                origin = (10, 22 * row)
                cv2.putText(frame, line, origin, cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, (0, 0, 0), 4, cv2.LINE_AA)
                cv2.putText(frame, line, origin, cv2.FONT_HERSHEY_SIMPLEX,
                            0.55, text_color, 1, cv2.LINE_AA)
            cv2.imshow(WINDOW, frame)

            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q"), ord("Q")):
                break
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
            dx, dy = MOVE.get(key, (0, 0))
            center = (center[0] + dx * step, center[1] + dy * step)
            side += RESIZE.get(key, 0) * step
    finally:
        camera.release()
        if window_created:
            cv2.destroyAllWindows()


def main() -> int:
    try:
        run_camera(EyeClassifier())
    except (OSError, RuntimeError, ValueError, cv2.error) as error:
        print(f"EyeControl: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
