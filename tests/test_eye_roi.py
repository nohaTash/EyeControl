import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import numpy as np

from src import tracking_test
from src.blink_detector import BlinkDetector
from src.blink_test import BlinkPreview
from src.eye_classifier import EyePrediction
from src.eye_roi import EyeStatus, classify_roi, eye_box
from test_eye_presence import eye_frames


class EyeROITests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((100, 200, 3), dtype=np.uint8)
        self.classifier = Mock()
        self.classifier.classify.return_value = EyePrediction(
            "closed", {"open": 0.1, "closed": 0.9}, 0.5
        )

    def test_invalid_roi_never_classifies(self):
        for box in (None, (-1, 20, 50, 60), (0, 0, 201, 100),
                    (0, 0, 16, 101), (20, 20, 20, 90), (0, 0, 15, 15)):
            with self.subTest(box=box):
                self.assertEqual(classify_roi(self.frame, box, self.classifier),
                                 (EyeStatus.UNKNOWN, None))
        self.classifier.classify.assert_not_called()

    def test_missing_and_invalid_landmarks(self):
        for corners in (None, ((0.2, 0.3), (0.2, 0.3)),
                        ((float("nan"), 0.3), (0.4, 0.3)),
                        ((-0.01, 0.4), (0.2, 0.4))):
            with self.subTest(corners=corners):
                self.assertIsNone(eye_box(200, 100, corners))

    def test_closed_eye_crop_uses_corners(self):
        open_eye = ((0.40, 0.50), (0.60, 0.50))
        closed_eye = ((0.40, 0.51), (0.60, 0.51))
        opened = eye_box(200, 100, open_eye)
        closed = eye_box(200, 100, closed_eye)
        self.assertEqual(opened, (70, 20, 130, 80))
        self.assertEqual(closed, (70, 21, 130, 81))
        state, _ = classify_roi(self.frame, closed, self.classifier)
        self.assertEqual(state, EyeStatus.CLOSED)
        self.assertEqual(self.classifier.classify.call_args.args[0].shape, (60, 60, 3))

    def test_tracking_loss_clears_overlay_and_recovers(self):
        locator = Mock()
        valid = ((0.4, 0.5), (0.6, 0.5))
        invalid = ((0.01, 0.5), (0.15, 0.5))
        locator.corners.side_effect = [valid, valid, valid, valid, None,
                                       invalid, valid, valid]
        rng = np.random.default_rng(17)
        opened = self.frame.copy()
        opened[20:80, 70:130] = rng.integers(
            30, 220, (60, 60, 3), dtype=np.uint8)
        closed = opened.copy()
        closed[38:62, 85:115] = 100
        frames = [opened, closed, opened, opened, opened, opened, closed, closed]
        observations = Mock(return_value=())
        self.classifier.classify.side_effect = [
            EyePrediction("open", {"open": 0.9, "closed": 0.1}, 0.5),
            self.classifier.classify.return_value,
        ]
        self.preview([32, 32, 0, 0, 0, 0, 0, 27], frames=frames,
                     locator=locator, extra_overlay=observations)
        self.assertEqual([call.args[0] for call in observations.call_args_list],
                         [EyeStatus.UNKNOWN, EyeStatus.UNKNOWN, EyeStatus.UNKNOWN,
                          EyeStatus.OPEN, EyeStatus.UNKNOWN, EyeStatus.UNKNOWN,
                          EyeStatus.UNKNOWN, EyeStatus.CLOSED])
        self.assertTrue(all(call.args[1] is None
                            for call in observations.call_args_list
                            if call.args[0] == EyeStatus.UNKNOWN))
        self.assertEqual(self.classifier.classify.call_count, 2)

    def test_glasses_loss_and_recovery_cannot_complete_pending_blink(self):
        opened, closed = eye_frames()
        absent = np.full_like(opened, 110)
        frames = [opened, closed, opened, opened, opened, closed, closed, absent,
                  closed, closed, opened, opened, closed, closed, opened, opened]
        detector = BlinkDetector()
        blink_preview = BlinkPreview(detector)
        observations = []
        counts = []

        def overlay(status, prediction, timestamp):
            observations.append((status, prediction))
            lines = blink_preview(status, prediction, timestamp)
            counts.append(detector.blink_count)
            return lines

        def classify(image):
            label = "open" if np.array_equal(image, opened[24:56, 24:64]) else "closed"
            return EyePrediction(label, {"open": 0.5, "closed": 0.5}, 1.0)

        self.classifier.classify.side_effect = classify
        self.preview([32, 32] + [0] * 13 + [27], frames=frames,
                     calibrated_roi=(0.24, 0.30, 0.64, 0.70), extra_overlay=overlay)
        self.assertEqual([status for status, _ in observations], [
            EyeStatus(status) for status in (
                "UNKNOWN UNKNOWN UNKNOWN OPEN OPEN CLOSED CLOSED UNKNOWN "
                "UNKNOWN CLOSED OPEN OPEN CLOSED CLOSED OPEN OPEN"
            ).split()
        ])
        self.assertTrue(all(prediction is None for status, prediction in observations
                            if status is EyeStatus.UNKNOWN))
        self.assertEqual(self.classifier.classify.call_count, 11)
        self.assertEqual(counts, [0] * 15 + [1])

    def test_glasses_controls_pause_resize_move_and_recalibrate(self):
        opened, closed = eye_frames()
        observations = Mock(return_value=())
        frames = [opened, closed, opened, opened, opened, opened, opened,
                  opened, closed, opened, opened, opened, opened, opened]
        self.preview([32, 32, 0, 32, 32, 0, ord('r'), 32, 32, 0, ord('+'),
                      0x270000, ord('-'), 27], frames=frames,
                     calibrated_roi=(0.24, 0.30, 0.64, 0.70), extra_overlay=observations)
        self.assertEqual([call.args[0] for call in observations.call_args_list], [
            EyeStatus.UNKNOWN, EyeStatus.UNKNOWN, EyeStatus.UNKNOWN, EyeStatus.CLOSED,
            EyeStatus.UNKNOWN, EyeStatus.UNKNOWN, EyeStatus.CLOSED, EyeStatus.UNKNOWN,
            EyeStatus.UNKNOWN, EyeStatus.UNKNOWN, EyeStatus.CLOSED, EyeStatus.UNKNOWN,
            EyeStatus.UNKNOWN, EyeStatus.UNKNOWN,
        ])
        self.assertEqual(self.classifier.classify.call_count, 3)

    def test_glasses_roi_controls_stay_inside_frame(self):
        box = (0, 0, 20, 20)
        self.assertEqual(tracking_test.adjust_roi(box, ord('a'), 30, 30), box)
        self.assertEqual(tracking_test.adjust_roi(box, 0x260000, 30, 30), box)
        self.assertEqual(tracking_test.adjust_roi(box, ord('+'), 21, 21), (0, 0, 21, 21))
        self.assertEqual(tracking_test.adjust_roi(box, ord('-'), 30, 30), (2, 2, 18, 18))

    def preview(self, keys, frames=None, **kwargs):
        camera = Mock()
        images = iter(frames) if frames is not None else None
        camera.read.side_effect = lambda: (True, (next(images) if images is not None else self.frame).copy())
        with ExitStack() as stack:
            cv = tracking_test.cv2
            stack.enter_context(patch.object(cv, "VideoCapture", return_value=camera))
            for name in ("namedWindow", "imshow", "destroyAllWindows"):
                stack.enter_context(patch.object(cv, name))
            stack.enter_context(patch.object(cv, "waitKey", side_effect=keys))
            stack.enter_context(patch.object(cv, "waitKeyEx", side_effect=keys))
            stack.enter_context(patch.object(tracking_test, "monotonic_ns",
                                            side_effect=[i * 40_000_000 for i in range(len(keys))]))
            stack.enter_context(patch.object(cv, "getWindowProperty", return_value=1))
            overlay = stack.enter_context(patch.object(cv, "putText"))
            tracking_test.run(0, self.classifier, **kwargs)
            camera.release.assert_called_once()
            if frames is not None:
                return
            labels = [call.args[1].split()[0] for call in overlay.call_args_list[::4]]
            self.assertTrue(all(call.args[1] == "UNKNOWN"
                                for call in overlay.call_args_list[::4]
                                if call.args[1].startswith("UNKNOWN")))
        return labels
