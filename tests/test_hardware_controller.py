"""Hardware controller tests on a deterministic Protocol V1 transport."""
import unittest

from src.command_manager import Device
from src.command_recognizer import CommandKind
from src.hardware_controller import HardwareController
from src.mode_manager import SystemMode
from src.serial_transport import TransportEvent


class StubTransport:
    def __init__(self):
        self.events = []
        self.requests = []
        self.commands = []
        self.connected = False
        self.generation = 0
        self.accept_commands = True

    def connect(self, port):
        self.connected = True
        self.generation += 1
        self.push("CONNECTED")

    def disconnect(self, timeout=0):
        self.connected = False
        self.push("DISCONNECTED")

    def push(self, kind, message=None, error=None, at_ms=None):
        self.events.append(TransportEvent(kind, message, error, self.generation, at_ms))

    def poll(self, limit):
        result, self.events = self.events[:limit], self.events[limit:]
        return result

    def request_state(self, *, generation):
        if not self.connected or generation != self.generation:
            return False
        self.requests.append(generation)
        return True

    def send_command(self, command_id, action, *, generation, expires_at_ms):
        if not self.connected or not self.accept_commands or generation != self.generation:
            return False
        self.commands.append((command_id, action))
        return True


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.serial = StubTransport()
        self.gateway = HardwareController(self.serial)
        self.gateway.connect("COM3")
        self.gateway.poll(0)

    def message(self, kind, **fields):
        self.serial.push("MESSAGE", {"type": kind, **fields})

    def synchronize(self, now=1, light=False):
        self.serial.push("STATE_REQUEST_SENT")
        self.message("STATE", light=light)
        self.gateway.poll(now)

    def light(self, now=2):
        return self.gateway.request(CommandKind.LIGHT_TOGGLE, SystemMode.ACTIVE, now)

    def ack(self, command_id, *, on=True, success=True):
        self.message("ACK", command_id=command_id, device="LIGHT", on=on, success=success)

    def test_initial_sync_waits_for_request_write(self):
        self.assertEqual(self.serial.requests, [1])
        self.assertEqual(self.light(0).reason, "STATE_UNKNOWN")
        self.message("STATE", light=True)
        self.gateway.poll(1)
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.synchronize(2)
        self.assertIs(self.gateway.commands.state(Device.LIGHT), False)
        self.assertIsNone(self.gateway.commands.state(Device.FAN))
        self.assertEqual(self.gateway.synchronization, "SYNCHRONIZED")

    def test_light_waits_for_matching_ack_and_ignores_duplicate(self):
        self.synchronize()
        command = self.light().command
        self.assertRegex(command.command_id, r"^[0-9a-f]{32}$")
        self.assertEqual(self.serial.commands, [(command.command_id, "LIGHT_ON")])
        self.assertEqual(self.light(3).reason, "BUSY")
        self.assertIs(self.gateway.commands.state(Device.LIGHT), False)
        self.ack("0" * 32)
        self.assertEqual(self.gateway.poll(4)[0].reason, "UNMATCHED_ACK")
        self.ack(command.command_id)
        self.assertEqual(self.gateway.poll(5)[0].reason, "CONFIRMED")
        self.ack(command.command_id, on=False)
        self.assertEqual(self.gateway.poll(6)[0].reason, "UNMATCHED_ACK")
        self.assertIs(self.gateway.commands.state(Device.LIGHT), True)
        self.assertEqual(self.light(7).command.action, "LIGHT_OFF")

    def test_fan_unavailable_and_sleep_not_active(self):
        self.synchronize()
        outcome = self.gateway.request(CommandKind.FAN_TOGGLE, SystemMode.ACTIVE, 2)
        self.assertEqual(outcome.reason, "DEVICE_UNAVAILABLE")
        outcome = self.gateway.request(CommandKind.LIGHT_TOGGLE, SystemMode.SLEEP, 2)
        self.assertEqual(outcome.reason, "NOT_ACTIVE")
        self.assertEqual(self.serial.commands, [])

    def test_matching_error_preserves_confirmed_state(self):
        self.synchronize()
        command = self.light().command
        self.message("ERROR", command_id=None, code="INVALID_JSON")
        self.assertEqual(self.gateway.poll(3)[0].reason, "UNMATCHED_ERROR")
        self.assertEqual(self.gateway.commands.pending, command)
        self.message("ERROR", command_id=command.command_id, code="COMMAND_ID_CONFLICT")
        self.assertEqual(self.gateway.poll(4)[0].reason, "COMMAND_REJECTED")
        self.assertIs(self.gateway.commands.state(Device.LIGHT), False)
        self.assertTrue(self.gateway.synchronized)

    def test_failed_and_wrong_state_ack_invalidate_and_resync(self):
        for success in (False, True):
            with self.subTest(success=success):
                self.setUp()
                self.synchronize()
                command = self.light().command
                self.ack(command.command_id, on=False, success=success)
                self.assertEqual(self.gateway.poll(3)[0].reason, "EXECUTION_UNCONFIRMED")
                self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
                self.assertEqual(self.serial.requests, [1, 1])
                self.assertEqual(self.light(4).reason, "STATE_UNKNOWN")
                self.synchronize(5)
                self.assertEqual(self.light(6).command.action, "LIGHT_ON")

    def test_timeout_ignores_ack_at_deadline_and_never_replays(self):
        self.synchronize()
        command = self.light().command
        self.ack(command.command_id)
        outcomes = self.gateway.poll(2002)
        self.assertEqual([item.reason for item in outcomes], ["ACK_TIMEOUT", "UNMATCHED_ACK"])
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.synchronize(2003, light=True)
        self.assertIs(self.gateway.commands.state(Device.LIGHT), True)
        self.assertEqual(self.serial.commands, [(command.command_id, "LIGHT_ON")])

    def test_restart_invalidates_pending_and_requires_new_state(self):
        self.synchronize()
        command = self.light().command
        self.serial.generation += 1
        self.message("READY", version=1)
        self.message("STATE", light=True)
        self.ack(command.command_id)
        self.gateway.poll(3)
        self.assertIsNone(self.gateway.commands.pending)
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.assertIn(("GATEWAY_RESTARTED", None), self.gateway.drain_notices())
        self.assertEqual(self.serial.requests, [1, 2])
        self.synchronize(4)
        self.assertEqual(len(self.serial.commands), 1)

    def test_heartbeat_independent_of_sensor_traffic(self):
        self.synchronize()
        self.gateway.poll(2001)
        self.assertEqual(self.serial.requests, [1, 1])
        self.assertEqual(self.light(2002).reason, "STATE_UNKNOWN")
        self.serial.push("STATE_REQUEST_SENT")
        self.message("SENSOR", ldr=200)
        self.gateway.poll(4000)
        self.assertTrue(self.gateway.connected)
        self.message("SENSOR_STATUS", sensor="LDR", available=True)
        self.gateway.poll(4001)
        self.assertFalse(self.gateway.connected)
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.assertIn(("STATE_TIMEOUT", None), self.gateway.drain_notices())

    def test_ldr_loss_does_not_block_light(self):
        self.synchronize()
        self.message("SENSOR", ldr=0)
        self.gateway.poll(2)
        self.assertEqual(self.gateway.sensor.snapshot(2).ldr, 0)
        self.message("SENSOR_STATUS", sensor="LDR", available=False)
        self.gateway.poll(3)
        self.assertIsNone(self.gateway.sensor.snapshot(3).ldr)
        self.assertEqual(self.light(4).reason, "READY")

    def test_heartbeat_reply_updates_light_without_confirming_command(self):
        self.synchronize()
        self.gateway.poll(2001)
        self.serial.push("STATE_REQUEST_SENT")
        self.message("STATE", light=True)
        self.assertEqual(self.gateway.poll(2002), ())
        self.assertEqual(self.light(2003).command.action, "LIGHT_OFF")

    def test_disconnected_and_reconnect_never_replay(self):
        self.synchronize()
        self.light()
        self.serial.disconnect()
        self.gateway.poll(3)
        self.assertFalse(self.gateway.connected)
        self.assertIsNone(self.gateway.commands.pending)
        self.gateway.connect("COM3")
        self.gateway.poll(4)
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.synchronize(5)
        self.assertEqual(len(self.serial.commands), 1)

    def test_queue_rejection_clears_pending(self):
        self.synchronize()
        self.serial.accept_commands = False
        self.assertEqual(self.light().reason, "COMMAND_QUEUE_REJECTED")
        self.assertIsNone(self.gateway.commands.pending)
        self.assertIsNone(self.gateway.commands.state(Device.LIGHT))
        self.gateway.poll(3)
        self.assertEqual(self.serial.requests, [1, 1])


if __name__ == "__main__":
    unittest.main()
