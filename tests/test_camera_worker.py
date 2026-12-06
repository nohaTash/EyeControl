import unittest
from unittest.mock import Mock
from threading import Event
import numpy as np
from src.camera_worker import CameraWorker


class CameraWorkerTests(unittest.TestCase):
    def setUp(self):
        self.camera = Mock()
        self.camera.open.return_value = True
        self.camera.read.return_value = (False, None)
        self.classifier = Mock()
        self.locator = Mock()
        self.worker = CameraWorker(capture_factory=lambda: self.camera,
                                   classifier_factory=lambda: self.classifier,
                                   locator_factory=lambda eye: self.locator)

    def tearDown(self):
        self.worker.stop()
        self.worker.join(3)

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            self.worker.start("invalid")

    def test_glasses_requires_roi(self):
        with self.assertRaises(ValueError):
            self.worker.start("glasses")

    def test_open_failure_releases_camera(self):
        self.camera.open.return_value = False
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        self.camera.release.assert_called_once()
        self.assertIn("Cannot open", self.worker.latest().error)

    def test_read_failure_closes_locator(self):
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        self.camera.release.assert_called_once()
        self.locator.close.assert_called_once()
        self.assertEqual(self.worker.latest().state.mode, "SLEEP")
        self.assertIn("read failed", self.worker.latest().error)

    def test_glasses_no_locator(self):
        factory = Mock(side_effect=AssertionError("Unexpected locator"))
        self.worker.locator_factory = factory
        self.worker.start("glasses", roi=(.2,.2,.8,.8))
        self.assertTrue(self.worker.join(3))
        factory.assert_not_called()
        self.camera.release.assert_called_once()

    def test_preview_and_stop(self):
        published = Event()
        unblock = Event()
        frame = np.zeros((100,100,3), dtype=np.uint8)
        calls = 0
        def read():
            nonlocal calls
            calls += 1
            if calls == 1:
                return True, frame
            published.set()
            unblock.wait(3)
            return True, frame
        self.camera.read.side_effect = read
        self.worker.start("glasses", roi=(.2,.2,.8,.8))
        try:
            self.assertTrue(published.wait(3))
            self.assertIsNotNone(self.worker.latest().frame)
            self.assertEqual(self.worker.latest().state.eye, "UNKNOWN")
            with self.assertRaises(RuntimeError):
                self.worker.start()
            self.worker.stop()
        finally:
            unblock.set()
        self.assertTrue(self.worker.join(3))
        self.camera.release.assert_called_once()
        self.assertIsNone(self.worker.latest().frame)
        self.assertIsNone(self.worker.latest().error)


if __name__ == "__main__":
    unittest.main()
