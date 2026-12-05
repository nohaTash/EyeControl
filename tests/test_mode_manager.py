import unittest
from src.mode_manager import ModeManager, SystemMode
from src.command_recognizer import CommandKind


class ModeManagerTests(unittest.TestCase):
    def setUp(self):
        self.m = ModeManager()
        self.t = 0
        self.commands = []

    def feed(self, status, duration):
        end = self.t + duration
        while self.t < end:
            r = self.m.update(status, self.t)
            if r.command:
                self.commands.append(r.command)
            self.t = min(end, self.t + 10)

    def activate(self):
        self.feed("OPEN", 100)
        self.feed("CLOSED", 1200)
        self.feed("OPEN", 100)
        self.assertEqual(self.m.mode, SystemMode.ACTIVE)

    def test_startup(self):
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_activation(self):
        self.activate()
        self.assertEqual(self.commands, [CommandKind.ACTIVATE])

    def test_idle(self):
        self.activate()
        self.feed("OPEN", 20000)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_natural_does_not_extend(self):
        self.activate()
        for _ in range(21):
            self.feed("CLOSED", 100)
            self.feed("OPEN", 900)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_valid_command_resets_idle(self):
        self.activate()
        self.feed("OPEN", 12000)
        for _ in range(2):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1000)
        self.feed("OPEN", 4000)
        self.assertIn(CommandKind.LIGHT_TOGGLE, self.commands)
        self.assertEqual(self.m.mode, SystemMode.ACTIVE)

    def test_loss_recovery(self):
        self.activate()
        self.feed("UNKNOWN", 100)
        self.assertEqual(self.m.mode, SystemMode.TRACKING_PAUSED)
        self.feed("OPEN", 100)
        self.assertEqual(self.m.mode, SystemMode.ACTIVE)

    def test_loss_timeout(self):
        self.activate()
        self.feed("UNKNOWN", 2010)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_closed_not_recovery(self):
        self.activate()
        self.feed("UNKNOWN", 100)
        self.feed("CLOSED", 2000)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_pending_cancelled(self):
        self.activate()
        for _ in range(2):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1000)
        self.feed("UNKNOWN", 100)
        self.feed("OPEN", 4000)
        self.assertEqual(self.commands, [CommandKind.ACTIVATE])

    def test_disconnect(self):
        self.activate()
        self.m.camera_disconnected(self.t)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)

    def test_extension(self):
        self.activate()
        self.feed("OPEN", 16000)
        for _ in range(3):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1500)
        self.feed("OPEN", 2000)
        self.assertIn(CommandKind.FAN_TOGGLE, self.commands)
        self.assertEqual(self.m.mode, SystemMode.ACTIVE)

    def test_incomplete_does_not_extend_indefinitely(self):
        self.activate()
        self.feed("OPEN", 18000)
        self.feed("CLOSED", 1200)
        self.feed("OPEN", 4000)
        self.assertEqual(self.m.mode, SystemMode.SLEEP)
