import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from threading import Event
import numpy as np
from src.camera_worker import CameraWorker, WorkerSnapshot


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

    def test_activity_snapshot_is_immutable(self):
        self.worker.controller._event("FIRST")
        self.worker._publish(state=self.worker.controller.state())
        old = self.worker.latest()
        self.worker.controller._event("SECOND")
        self.worker._publish(state=self.worker.controller.state())
        self.assertEqual(len(old.state.activity_log), 1)
        self.assertEqual(len(self.worker.latest().state.activity_log), 2)

    def test_camera_error_logged(self):
        self.camera.open.return_value = False
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        entries = self.worker.latest().state.activity_log
        self.assertTrue(any(e[1] == "CAMERA_ERROR" and "Cannot open" in e[2]
                            for e in entries))

    def test_activity_survives_restart(self):
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        first = self.worker.latest().state.activity_log
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        second = self.worker.latest().state.activity_log
        self.assertEqual(second[:len(first)], first)
        self.assertGreater(len(second), len(first))

    def test_feedback_dispatch_once(self):
        self.worker.feedback = Mock()
        self.worker.controller._event("ACTIVATED")
        self.worker.controller._event("CONFIRMED", "LIGHT_ON")
        self.worker._dispatch_feedback()
        self.worker._dispatch_feedback()
        self.assertEqual(self.worker.feedback.submit.call_count, 2)
        self.worker.feedback.submit.assert_any_call("ACTIVATED", None)
        self.worker.feedback.submit.assert_any_call("CONFIRMED", "LIGHT_ON")
        self.assertEqual(len(self.worker.controller.log), 2)

    def test_feedback_camera_failure(self):
        self.worker.feedback = Mock()
        self.camera.open.return_value = False
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        self.worker.feedback.submit.assert_any_call("CAMERA_DISCONNECTED", None)

    def test_feedback_failure_isolated(self):
        self.worker.feedback = Mock()
        self.worker.feedback.submit.side_effect = RuntimeError("audio failure")
        self.worker.controller._event("ACTIVATED")
        self.worker._dispatch_feedback()
        self.assertEqual(self.worker.controller.log[-1][1], "AUDIO_ERROR")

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

    def test_release_failure_preserves_locator_and_status_cleanup(self):
        self.camera.release.side_effect = OSError("Cannot release camera")
        self.worker.start()
        self.assertTrue(self.worker.join(3))
        self.locator.close.assert_called_once()
        snapshot = self.worker.latest()
        self.assertFalse(snapshot.state.running)
        self.assertTrue(any(code == "CAMERA_CLEANUP_ERROR" and "Cannot release camera" in detail
                            for _, code, detail in snapshot.state.activity_log))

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

    def prepare_calibration(self, stage="CAPTURE OPEN"):
        self.worker._thread = Mock()
        self.addCleanup(setattr, self.worker, "_thread", None)
        self.worker._thread.is_alive.return_value = True
        self.worker._thread.join.side_effect = lambda timeout: setattr(self.worker, "_thread", None)
        self.worker._latest = WorkerSnapshot(state=SimpleNamespace(
            running=True, calibration=stage))
        self.worker.controller = Mock()
        self.worker.controller.capture.return_value = True

    def test_calibration_requires_running(self):
        self.assertFalse(self.worker.request_calibration("open"))

    def test_capture_order_and_duplicate(self):
        self.prepare_calibration()
        self.assertFalse(self.worker.request_calibration("closed"))
        self.assertTrue(self.worker.request_calibration("open"))
        self.assertFalse(self.worker.request_calibration("open"))

    def test_countdown_and_capture(self):
        self.prepare_calibration()
        with patch("src.camera_worker.now_ms", return_value=100):
            self.assertTrue(self.worker.request_calibration("open"))
        self.assertIsNone(self.worker._apply_calibration(None, 3099))
        self.worker.controller.capture.assert_not_called()
        request = self.worker._apply_calibration(None, 3100)
        self.worker._complete_capture(request, self.worker.latest().state)
        self.worker.controller.capture.assert_called_once()
        self.assertEqual(self.worker._calibration_message, "Capture accepted")

    def test_rejected_capture_can_retry(self):
        self.prepare_calibration("CAPTURE CLOSED")
        self.worker.controller.capture.return_value = False
        with patch("src.camera_worker.now_ms", return_value=100):
            self.assertTrue(self.worker.request_calibration("closed"))
        request = self.worker._apply_calibration(None, 3100)
        self.worker._complete_capture(request, self.worker.latest().state)
        self.assertIn("rejected", self.worker._calibration_message)
        self.assertTrue(self.worker.request_calibration("closed"))

    def test_stop_cancels_capture(self):
        self.prepare_calibration()
        self.assertTrue(self.worker.request_calibration("open"))
        self.worker.stop()
        self.assertIsNone(self.worker._apply_calibration(None, 999999999999))
        self.worker.controller.capture.assert_not_called()

    def test_reset_calls_controller(self):
        self.prepare_calibration("READY")
        with patch("src.camera_worker.now_ms", return_value=100):
            self.assertTrue(self.worker.request_calibration("reset"))
        self.assertIsNone(self.worker._apply_calibration(None, 100))
        self.worker.controller.recalibrate.assert_called_once_with(100)
        self.worker.controller.capture.assert_not_called()


if __name__ == "__main__":
    unittest.main()
