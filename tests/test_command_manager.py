import unittest
from src.command_manager import CommandManager, Device
from src.command_recognizer import CommandKind
from src.mode_manager import SystemMode


class CommandManagerTests(unittest.TestCase):
    def setUp(self):
        self.m = CommandManager()
        self.m.synchronize(False, False)

    def request(self, kind=CommandKind.LIGHT_TOGGLE, now=0):
        return self.m.request(kind, SystemMode.ACTIVE, now)

    def ack(self, c, now=100, success=True, on=None):
        return self.m.acknowledge(c.command_id, c.device,
                                  c.on if on is None else on, success, now)

    def test_initial_unknown(self):
        m = CommandManager()
        self.assertIsNone(m.state(Device.LIGHT))
        self.assertEqual(m.request(CommandKind.LIGHT_TOGGLE, SystemMode.ACTIVE, 0).reason,
                         "STATE_UNKNOWN")

    def test_light_toggle(self):
        c = self.request().command
        self.assertEqual(c.action, "LIGHT_ON")
        self.assertFalse(self.m.state(Device.LIGHT))
        self.assertEqual(self.ack(c).reason, "CONFIRMED")
        self.assertTrue(self.m.state(Device.LIGHT))
        d = self.request(now=200).command
        self.assertEqual(d.action, "LIGHT_OFF")
        self.assertNotEqual(c.command_id, d.command_id)
        self.ack(d, 300)
        self.assertFalse(self.m.state(Device.LIGHT))

    def test_fan_toggle(self):
        c = self.request(CommandKind.FAN_TOGGLE).command
        self.assertEqual(c.action, "FAN_ON")
        self.ack(c)
        d = self.request(CommandKind.FAN_TOGGLE, 200).command
        self.assertEqual(d.action, "FAN_OFF")
        self.ack(d, 300)
        self.assertFalse(self.m.state(Device.FAN))

    def test_activation_ignored(self):
        self.assertEqual(self.request(CommandKind.ACTIVATE).reason, "NO_DEVICE_COMMAND")

    def test_inactive(self):
        for mode in (SystemMode.SLEEP, SystemMode.TRACKING_PAUSED):
            self.assertEqual(self.m.request(CommandKind.LIGHT_TOGGLE, mode, 0).reason,
                             "NOT_ACTIVE")

    def test_busy(self):
        self.request()
        self.assertEqual(self.request(CommandKind.FAN_TOGGLE, 1).reason, "BUSY")

    def test_wrong_id(self):
        c = self.request().command
        self.assertEqual(self.m.acknowledge("wrong", c.device, True, True, 10).reason,
                         "UNMATCHED_ACK")
        self.assertEqual(self.m.pending, c)

    def test_wrong_device(self):
        c = self.request().command
        self.assertEqual(self.m.acknowledge(c.command_id, Device.FAN, True, True, 10).reason,
                         "UNMATCHED_ACK")

    def test_duplicate_ack(self):
        c = self.request().command
        self.ack(c)
        self.assertEqual(self.ack(c, 200).reason, "UNMATCHED_ACK")
        self.assertTrue(self.m.state(Device.LIGHT))

    def test_timeout(self):
        c = self.request().command
        self.assertIsNone(self.m.tick(1999).reason)
        self.assertEqual(self.m.tick(2000).reason, "ACK_TIMEOUT")
        self.assertIsNone(self.m.state(Device.LIGHT))
        self.assertEqual(self.ack(c, 2001).reason, "UNMATCHED_ACK")

    def test_failure(self):
        c = self.request().command
        self.assertEqual(self.ack(c, success=False).reason, "EXECUTION_UNCONFIRMED")
        self.assertIsNone(self.m.state(Device.LIGHT))

    def test_mismatched_state(self):
        c = self.request().command
        self.assertEqual(self.ack(c, on=False).reason, "EXECUTION_UNCONFIRMED")
        self.assertIsNone(self.m.state(Device.LIGHT))

    def test_disconnect(self):
        self.request()
        self.m.disconnected()
        self.assertIsNone(self.m.pending)
        self.assertIsNone(self.m.state(Device.LIGHT))
        self.assertIsNone(self.m.state(Device.FAN))

    def test_resynchronize(self):
        self.request()
        self.m.tick(2000)
        self.m.synchronize(True, False)
        self.assertEqual(self.request(now=2001).command.action, "LIGHT_OFF")

    def test_sleep_preserves_state(self):
        c = self.request().command
        self.ack(c)
        self.m.request(CommandKind.LIGHT_TOGGLE, SystemMode.SLEEP, 200)
        self.assertTrue(self.m.state(Device.LIGHT))

    def test_invalid_ack(self):
        c = self.request().command
        self.assertEqual(self.m.acknowledge(c.command_id, c.device, 1, True, 100).reason,
                         "INVALID_ACK")
        self.assertEqual(self.m.pending, c)
