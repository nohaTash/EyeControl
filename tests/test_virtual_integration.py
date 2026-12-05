import unittest
from src.virtual_actuators import VirtualController
from src.command_manager import Device
from src.mode_manager import SystemMode


class VirtualIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.c = VirtualController()
        self.t = 0
        self.reasons = []

    def feed(self, status, duration):
        for _ in range(duration // 10):
            _, outcomes = self.c.update(status, self.t)
            self.reasons.extend(o.reason for o in outcomes)
            self.t += 10

    def activate(self):
        self.feed("OPEN", 100)
        self.feed("CLOSED", 1200)
        self.feed("OPEN", 100)
        self.assertEqual(self.c.mode_manager.mode, SystemMode.ACTIVE)

    def sequence(self, count):
        for _ in range(count):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1000)
        self.feed("OPEN", 2500)

    def test_light(self):
        self.activate()
        self.sequence(2)
        self.assertTrue(self.c.commands.state(Device.LIGHT))
        self.assertIn("CONFIRMED", self.reasons)
        self.sequence(2)
        self.assertFalse(self.c.commands.state(Device.LIGHT))

    def test_fan(self):
        self.activate()
        self.sequence(3)
        self.assertTrue(self.c.commands.state(Device.FAN))
        self.assertFalse(self.c.commands.state(Device.LIGHT))

    def test_sleep_preserves(self):
        self.activate()
        self.sequence(2)
        self.feed("OPEN", 21000)
        self.assertEqual(self.c.mode_manager.mode, SystemMode.SLEEP)
        self.assertTrue(self.c.commands.state(Device.LIGHT))

    def test_natural(self):
        self.activate()
        for _ in range(5):
            self.feed("CLOSED", 100)
            self.feed("OPEN", 1000)
        self.assertFalse(self.c.commands.state(Device.LIGHT))
        self.assertNotIn("READY", self.reasons)

    def test_loss_cancels(self):
        self.activate()
        for _ in range(2):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1000)
        self.feed("UNKNOWN", 100)
        self.feed("OPEN", 4000)
        self.assertFalse(self.c.commands.state(Device.LIGHT))
        self.assertNotIn("READY", self.reasons)

    def test_failure(self):
        self.activate()
        self.c.actuators.inject_fault("FAIL")
        self.sequence(2)
        self.assertIsNone(self.c.commands.state(Device.LIGHT))
        self.assertIn("EXECUTION_UNCONFIRMED", self.reasons)

    def test_timeout_and_sync(self):
        self.activate()
        self.c.actuators.inject_fault("DROP_ACK")
        self.sequence(2)
        self.feed("OPEN", 2100)
        self.assertIn("ACK_TIMEOUT", self.reasons)
        self.assertIsNone(self.c.commands.state(Device.LIGHT))
        self.c.synchronize()
        self.assertTrue(self.c.commands.state(Device.LIGHT))

    def test_reconnect(self):
        self.activate()
        self.sequence(2)
        self.c.disconnect()
        self.assertIsNone(self.c.commands.state(Device.LIGHT))
        self.c.reconnect()
        self.assertTrue(self.c.commands.state(Device.LIGHT))
