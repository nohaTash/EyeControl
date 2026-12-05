import unittest
from src.virtual_actuators import VirtualActuators
from src.command_manager import Device, DeviceCommand


class VirtualActuatorTests(unittest.TestCase):
    def setUp(self):
        self.a = VirtualActuators()
        self.c = DeviceCommand("test", Device.LIGHT, True, 0)

    def test_initial(self):
        self.assertEqual(self.a.states, {Device.LIGHT: False, Device.FAN: False})

    def test_delay(self):
        self.assertTrue(self.a.send(self.c, 0))
        self.assertIsNone(self.a.poll(99))
        self.assertFalse(self.a.states[Device.LIGHT])
        ack = self.a.poll(100)
        self.assertTrue(ack.success)
        self.assertEqual(ack.command_id, "test")
        self.assertTrue(self.a.states[Device.LIGHT])
        self.assertIsNone(self.a.poll(101))

    def test_busy(self):
        self.a.send(self.c, 0)
        self.assertFalse(self.a.send(self.c, 1))

    def test_failure(self):
        self.a.inject_fault("FAIL")
        self.a.send(self.c, 0)
        self.assertFalse(self.a.poll(100).success)
        self.assertFalse(self.a.states[Device.LIGHT])

    def test_drop_ack(self):
        self.a.inject_fault("DROP_ACK")
        self.a.send(self.c, 0)
        self.assertIsNone(self.a.poll(100))
        self.assertTrue(self.a.states[Device.LIGHT])

    def test_disconnect(self):
        self.a.send(self.c, 0)
        self.a.disconnect()
        self.assertIsNone(self.a.poll(100))
        self.assertFalse(self.a.send(self.c, 100))
        self.a.reconnect()
        self.assertTrue(self.a.send(self.c, 101))
