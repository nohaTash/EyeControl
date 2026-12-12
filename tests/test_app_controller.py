import unittest
from unittest.mock import Mock
from src.app_controller import AppController
from src.camera_pipeline import CameraSample
from src.eye_roi import EyeStatus
from src.eye_presence import PresenceResult
from src.command_manager import Device
from src.command_recognizer import CommandKind
from src.mode_manager import SystemMode


class AppControllerTests(unittest.TestCase):
    def setUp(self):
        self.app = AppController()
        self.pipeline = Mock()
        self.pipeline.capture.return_value = True

    def start(self):
        self.app.start(self.pipeline, 0)

    def test_startup(self):
        s = self.app.state()
        self.assertFalse(s.running)
        self.assertEqual(s.mode, "SLEEP")
        self.assertFalse(s.light)
        self.assertFalse(s.fan)

    def test_start(self):
        self.start()
        self.pipeline.reset.assert_called_once()
        self.assertTrue(self.app.state().running)
        self.assertEqual(self.app.state().mode, "SLEEP")

    def test_duplicate_start(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.app.start(self.pipeline, 1)

    def test_capture(self):
        self.assertFalse(self.app.capture())
        self.start()
        self.assertTrue(self.app.capture())
        self.assertIn(("CALIBRATION_CAPTURED", None), self.app.drain_events())
        self.assertEqual(self.app.drain_events(), ())

    def test_frame_state(self):
        self.start()
        self.pipeline.process.return_value = CameraSample(
            object(), EyeStatus.OPEN, None, None, "READY", 40, 25)
        s = self.app.process(object(), 40)
        self.assertEqual(s.eye, "OPEN")
        self.assertEqual(s.fps, 25)
        self.assertEqual(s.calibration, "READY")

    def test_invalid_frame_stops(self):
        self.start()
        self.pipeline.process.return_value = CameraSample(
            None, EyeStatus.UNKNOWN, None, None, "CAPTURE OPEN", 40, None)
        s = self.app.process(None, 40)
        self.assertFalse(s.running)
        self.assertEqual(s.mode, "SLEEP")
        self.assertEqual(s.last_event, "CAMERA_DISCONNECTED")

    def test_exception_stops(self):
        self.start()
        self.pipeline.process.side_effect = RuntimeError("camera failure")
        with self.assertRaises(RuntimeError):
            self.app.process(None, 40)
        self.assertFalse(self.app.state().running)

    def test_stop_preserves_devices(self):
        self.start()
        self.app.virtual.commands.synchronize(True, False)
        self.app.stop(40)
        self.assertTrue(self.app.state().light)
        self.assertEqual(self.app.state().mode, "SLEEP")

    def test_recalibrate(self):
        self.start()
        self.assertTrue(self.app.recalibrate(40))
        self.assertEqual(self.app.state().mode, "SLEEP")
        self.assertEqual(self.app.state().calibration, "CAPTURE OPEN")
        self.assertEqual(self.pipeline.reset.call_count, 2)

    def test_pending_ack_after_stop(self):
        self.start()
        c = self.app.virtual
        outcome = c.commands.request(CommandKind.LIGHT_TOGGLE, SystemMode.ACTIVE, 10)
        self.assertTrue(c.actuators.send(outcome.command, 10))
        self.assertEqual(self.app.state().pending, "LIGHT_ON")
        self.app.stop(20)
        self.assertFalse(self.app.tick(50).light)
        s = self.app.tick(110)
        self.assertTrue(s.light)
        self.assertIsNone(s.pending)
        self.assertIn(("CONFIRMED", "LIGHT_ON"), self.app.drain_events())

    def issue_light(self, fault=None):
        c = self.app.virtual
        if fault:
            c.actuators.inject_fault(fault)
        outcome = c.commands.request(CommandKind.LIGHT_TOGGLE, SystemMode.ACTIVE, 10)
        self.assertTrue(c.actuators.send(outcome.command, 10))
        self.app._outcomes((outcome,))

    def test_execution_initial(self):
        s = self.app.state()
        self.assertIsNone(s.last_command)
        self.assertEqual(s.execution, "IDLE")
        self.assertTrue(s.connected)

    def test_execution_waits_for_ack(self):
        self.issue_light()
        s = self.app.state()
        self.assertEqual(s.last_command, "LIGHT_ON")
        self.assertEqual(s.execution, "WAITING_ACK")
        self.assertFalse(s.light)
        self.assertFalse(self.app.tick(50).light)
        s = self.app.tick(110)
        self.assertTrue(s.light)
        self.assertEqual(s.execution, "CONFIRMED")
        self.assertEqual(s.last_command, "LIGHT_ON")
        self.assertFalse(s.fan)

    def test_execution_failure(self):
        self.issue_light("FAIL")
        s = self.app.tick(110)
        self.assertIsNone(s.light)
        self.assertEqual(s.execution, "EXECUTION_UNCONFIRMED")

    def test_execution_timeout(self):
        self.issue_light("DROP_ACK")
        self.app.tick(110)
        s = self.app.tick(2010)
        self.assertIsNone(s.light)
        self.assertEqual(s.execution, "ACK_TIMEOUT")

    def test_execution_survives_calibration_events(self):
        self.issue_light()
        self.app.tick(110)
        self.app.start(self.pipeline, 120)
        self.app.recalibrate(130)
        s = self.app.state()
        self.assertEqual(s.last_command, "LIGHT_ON")
        self.assertEqual(s.execution, "CONFIRMED")
        self.assertTrue(s.light)
        self.assertEqual(s.mode, "SLEEP")

    def test_disconnection_state(self):
        self.issue_light()
        self.app.virtual.disconnect()
        s = self.app.state()
        self.assertFalse(s.connected)
        self.assertIsNone(s.light)
        self.assertIsNone(s.fan)
        self.assertEqual(s.execution, "EXECUTION_UNCONFIRMED")

    def test_timestamped_activity(self):
        self.start()
        self.app.capture()
        entries = self.app.state().activity_log
        self.assertEqual([e[1] for e in entries], ["CAMERA_STARTED", "CALIBRATION_CAPTURED"])
        self.assertRegex(entries[0][0], r"^\d{2}:\d{2}:\d{2}\.\d{3}$")
        self.app.drain_events()
        self.assertEqual(self.app.state().activity_log, entries)

    def test_activity_limit(self):
        for i in range(205):
            self.app._event("TEST", str(i))
        entries = self.app.state().activity_log
        self.assertEqual(len(entries), 200)
        self.assertEqual(entries[0][2], "5")
        self.assertEqual(entries[-1][2], "204")

    def test_presence_diagnostics(self):
        self.start()
        presence = PresenceResult(open_score=.4, closed_score=.2,
                                  reason="Low score", matching_ms=2.5)
        self.pipeline.process.return_value = CameraSample(
            object(), EyeStatus.UNKNOWN, None, presence, "READY", 40, 25)
        s = self.app.process(object(), 40)
        self.assertEqual((s.open_score, s.closed_score, s.matching_ms), (.4, .2, 2.5))
        self.assertEqual(s.tracking_reason, "Low score")
        self.app.stop(50)
        self.assertIsNone(self.app.state().matching_ms)

    def test_tracking_transition_events(self):
        self.start()
        for now, eye in [(40, EyeStatus.OPEN), (80, EyeStatus.UNKNOWN),
                         (120, EyeStatus.UNKNOWN), (160, EyeStatus.OPEN)]:
            self.pipeline.process.return_value = CameraSample(
                object(), eye, None, None, "READY", now, 25)
            self.app.process(object(), now)
        codes = [e[1] for e in self.app.state().activity_log]
        self.assertEqual(codes.count("EYE_TRACKING_LOST"), 1)
        self.assertEqual(codes.count("EYE_TRACKING_RECOVERED"), 1)

    def feed_eye(self, now, eye, calibration="READY"):
        self.pipeline.process.return_value = CameraSample(
            object(), eye, None, None, calibration, now, 25)
        return self.app.process(object(), now)

    def test_calibration_unknown_has_no_tracking_alert(self):
        self.start()
        for now, stage in [(40, "CAPTURE OPEN"), (80, "CAPTURE CLOSED"),
                           (120, "READY")]:
            self.feed_eye(now, EyeStatus.UNKNOWN, stage)
        codes = [code for code, _ in self.app.drain_events()]
        self.assertNotIn("TRACKING_LOST", codes)
        self.assertEqual(self.app.state().mode, "SLEEP")

    def test_active_tracking_alert_once_and_recovery(self):
        self.start()
        for now in range(40, 121, 40):
            self.feed_eye(now, EyeStatus.OPEN)
        for now in range(160, 1361, 40):
            self.feed_eye(now, EyeStatus.CLOSED)
        for now in (1400, 1440, 1480):
            self.feed_eye(now, EyeStatus.OPEN)
        self.assertEqual(self.app.state().mode, "ACTIVE")
        for now in (1520, 1560, 1600):
            self.feed_eye(now, EyeStatus.UNKNOWN)
        self.assertEqual(self.app.state().mode, "TRACKING_PAUSED")
        for now in (1640, 1680, 1720):
            self.feed_eye(now, EyeStatus.OPEN)
        self.assertEqual(self.app.state().mode, "ACTIVE")
        codes = [code for code, _ in self.app.drain_events()]
        self.assertEqual(codes.count("TRACKING_LOST"), 1)
        self.assertEqual(codes.count("TRACKING_RECOVERED"), 1)

    def test_recalibration_unknown_has_no_tracking_alert(self):
        self.start()
        self.feed_eye(40, EyeStatus.OPEN)
        self.app.recalibrate(80)
        self.feed_eye(120, EyeStatus.UNKNOWN, "CAPTURE OPEN")
        self.assertNotIn(("TRACKING_LOST", None), self.app.drain_events())

    def test_monotonic(self):
        self.start()
        self.app.stop(40)
        with self.assertRaises(ValueError):
            self.app.tick(39)

    def test_tick_while_running_rejected(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.app.tick(40)


if __name__ == "__main__":
    unittest.main()
