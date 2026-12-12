import unittest
from unittest.mock import Mock, patch
import numpy as np
from src.camera_pipeline import CameraPipeline
from src.eye_roi import EyeStatus


class CameraPipelineTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.random.default_rng(42).integers(
            0, 256, (100, 100, 3), dtype=np.uint8)
        self.classifier = Mock()

    def glasses(self):
        return CameraPipeline(self.classifier, roi=(.2, .2, .8, .8))

    def test_requires_roi(self):
        with self.assertRaises(ValueError):
            CameraPipeline(self.classifier)

    def test_uncalibrated_glasses(self):
        pipeline = self.glasses()
        sample = pipeline.process(self.frame, 0)
        self.assertEqual(sample.status, EyeStatus.UNKNOWN)
        self.assertIsNotNone(sample.frame)
        self.classifier.classify.assert_not_called()

    def test_capture_before_frame(self):
        self.assertFalse(self.glasses().capture())

    def test_invalid_frame(self):
        pipeline = self.glasses()
        pipeline.process(self.frame, 0)
        sample = pipeline.process(None, 40)
        self.assertEqual(sample.status, EyeStatus.UNKNOWN)
        self.assertIsNone(sample.frame)
        self.assertFalse(pipeline.capture())

    def test_fps(self):
        pipeline = self.glasses()
        self.assertIsNone(pipeline.process(self.frame, 0).fps)
        self.assertEqual(pipeline.process(self.frame, 40).fps, 25)

    def test_timestamp_order(self):
        pipeline = self.glasses()
        pipeline.process(self.frame, 40)
        with self.assertRaises(ValueError):
            pipeline.process(self.frame, 39)

    def test_reset(self):
        pipeline = self.glasses()
        pipeline.process(self.frame, 0)
        self.assertTrue(pipeline.capture())
        pipeline.reset()
        self.assertFalse(pipeline.capture())
        self.assertEqual(pipeline.process(self.frame, 40).status, EyeStatus.UNKNOWN)

    def test_laptop_missing_eye(self):
        locator = Mock()
        locator.corners.return_value = None
        pipeline = CameraPipeline(self.classifier, locator=locator)
        self.assertEqual(pipeline.process(self.frame, 0).status, EyeStatus.UNKNOWN)
        self.assertFalse(pipeline.capture())
        self.classifier.classify.assert_not_called()

    def test_calibrated_glasses_recovery(self):
        pipeline = self.glasses()
        pipeline.process(self.frame, 0)
        self.assertTrue(pipeline.capture())
        self.assertTrue(pipeline.capture())
        with patch("src.camera_pipeline.classify_roi",
                   side_effect=lambda frame, box, classifier:
                   (EyeStatus.OPEN if box is not None else EyeStatus.UNKNOWN, None)):
            self.assertEqual(pipeline.process(self.frame, 40).status, EyeStatus.UNKNOWN)
            self.assertEqual(pipeline.process(self.frame, 80).status, EyeStatus.OPEN)


if __name__ == "__main__":
    unittest.main()
