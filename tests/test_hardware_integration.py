"""Exercise the application, transport worker and gateway outcomes with Fake Serial."""
import json
import unittest
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock

from src.app_controller import AppController
from src.camera_pipeline import CameraSample
from src.camera_worker import CameraWorker, now_ms
from src.eye_roi import EyeStatus
from src.feedback_manager import message_for
from src.hardware_controller import HardwareController
from src.serial_transport import SerialTransport
from test_serial_transport import FakeSerial


class FakeGateway(FakeSerial):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.light = False

    def send_message(self, kind, **fields):
        self.inject(json.dumps({"type": kind, **fields}).encode("utf-8") + b"\n")

    def write(self, data):
        written = super().write(data)
        if json.loads(data)["type"] == "GET_STATE":
            self.send_message("STATE", light=self.light)
        return written

    def command(self):
        with self.lock:
            return next((msg for line in reversed(self.writes)
                         if (msg := json.loads(line))["type"] == "CMD"), None)


class FakeSerialIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.devices = []
        self.transport = SerialTransport(self.open_fake)
        self.app = AppController(hardware=HardwareController(self.transport))
        self.addCleanup(self.transport.disconnect)
        self.now = now_ms()

    def open_fake(self, **kwargs):
        gateway = FakeGateway(**kwargs)
        self.devices.append(gateway)
        return gateway

    def wait_for(self, condition):
        deadline = monotonic() + 2
        while monotonic() < deadline:
            if condition():
                return
            sleep(.005)
        self.fail("Timed out waiting for Fake Serial")

    def step(self, condition):
        def check():
            self.app.service_hardware(self.now)
            return condition()
        self.wait_for(check)

    def connect(self):
        self.app.set_transport("HARDWARE", self.now)
        self.app.connect_gateway("COM3")
        self.step(lambda: self.app.state().synchronization == "SYNCHRONIZED")
        return self.devices[-1]

    def feed(self, status, duration):
        for _ in range(duration // 10):
            eye = EyeStatus(status)
            sample = CameraSample(object(), eye, None, None, "READY", self.now, None)
            self.app.process_sample(sample, self.now)
            self.now += 10

    def activate(self):
        self.feed("OPEN", 100)
        self.feed("CLOSED", 1200)
        self.feed("OPEN", 100)

    def issue_light(self):
        for _ in range(2):
            self.feed("CLOSED", 1200)
            self.feed("OPEN", 1000)
        self.feed("OPEN", 2500)

    def test_blinks_write_explicit_command_and_ack_after_camera_stop(self):
        gateway = self.connect()
        self.app.start(Mock(), self.now)
        self.activate()
        self.assertEqual(self.app.state().mode, "ACTIVE")
        self.issue_light()
        self.wait_for(gateway.command)
        command = gateway.command()
        self.assertEqual(command["action"], "LIGHT_ON")
        self.assertIs(self.app.state().light, False)
        self.assertEqual(self.app.state().execution, "WAITING_ACK")
        self.assertFalse(any(message_for(*entry) == message_for("CONFIRMED", "LIGHT_ON")
                             for entry in self.app.drain_events()))
        self.app.stop(self.now)
        gateway.send_message("ACK", command_id=command["command_id"], device="LIGHT",
                             on=True, success=True)
        self.step(lambda: self.app.state().execution == "CONFIRMED")
        self.assertTrue(self.app.state().light)
        self.assertEqual(self.app.state().mode, "SLEEP")
        self.assertIn(("CONFIRMED", "LIGHT_ON"), self.app.drain_events())

    def test_firmware_diagnostic_cannot_finish_a_pending_command(self):
        gateway = self.connect()
        self.app.start(Mock(), self.now)
        self.activate()
        self.issue_light()
        self.wait_for(gateway.command)
        command = gateway.command()

        gateway.send_message("ERROR", command_id=command["command_id"], code="GATEWAY_NOT_READY")
        self.step(lambda: self.app.state().serial_parse_errors == 1)
        self.assertEqual(self.app.state().pending, "LIGHT_ON")
        self.assertEqual(self.app.state().execution, "WAITING_ACK")
        self.assertIs(self.app.state().light, False)
        self.assertTrue(self.app.state().connected)
        self.assertNotIn(("GATEWAY_ERROR", "GATEWAY_NOT_READY"), self.app.drain_events())

        gateway.send_message("ACK", command_id=command["command_id"], device="LIGHT",
                             on=True, success=True)
        self.step(lambda: self.app.state().execution == "CONFIRMED")
        self.assertIs(self.app.state().light, True)
        self.assertIn(("CONFIRMED", "LIGHT_ON"), self.app.drain_events())

    def test_restart_resets_activation_and_sensor_without_replay(self):
        gateway = self.connect()
        self.app.start(Mock(), self.now)
        self.activate()
        self.assertEqual(self.app.state().mode, "ACTIVE")
        gateway.send_message("SENSOR", ldr=0)
        self.step(lambda: self.app.state().ldr == 0)
        self.issue_light()
        self.wait_for(gateway.command)
        gateway.send_message("READY", version=1)
        self.step(lambda: self.app.state().mode == "SLEEP" and self.app.state().light is False)
        self.assertIsNone(self.app.state().pending)
        self.assertIsNone(self.app.state().ldr)
        self.feed("OPEN", 300)
        self.assertEqual(self.app.state().mode, "SLEEP")
        self.activate()
        self.assertEqual(self.app.state().mode, "ACTIVE")
        device_commands = [json.loads(data) for data in gateway.writes
                           if json.loads(data)["type"] == "CMD"]
        self.assertEqual(len(device_commands), 1)

    def test_unplug_and_reconnect_keep_simulation_states(self):
        self.app.virtual.commands.synchronize(True, True)
        previous = self.connect()
        previous.fail_read = True
        self.step(lambda: self.app.state().gateway_status == "DISCONNECTED")
        self.wait_for(lambda: not self.transport.running)
        self.assertIsNone(self.app.state().light)
        current = self.connect()
        self.assertIsNone(current.command())
        self.app.set_transport("VIRTUAL", self.now)
        self.assertEqual(self.app.state().transport, "VIRTUAL")
        self.assertEqual((self.app.state().light, self.app.state().fan), (True, True))

    def test_worker_services_gateway_while_camera_read_is_blocked_and_cleans_up(self):
        camera_entered, release_camera = Event(), Event()

        def read():
            camera_entered.set()
            release_camera.wait(3)
            return False, None

        camera = Mock()
        camera.open.return_value = True
        camera.read.side_effect = read
        locator = Mock()
        worker = CameraWorker(self.app, capture_factory=lambda: camera,
                              classifier_factory=Mock, locator_factory=lambda eye: locator)

        def cleanup():
            worker.close()
            release_camera.set()
            self.wait_for(lambda: worker.closed)

        self.addCleanup(cleanup)
        self.assertTrue(worker.request_gateway("mode", "HARDWARE"))
        self.assertTrue(worker.request_gateway("connect", "COM3"))
        self.wait_for(lambda: getattr(worker.latest().state, "synchronization", None) == "SYNCHRONIZED")
        gateway = self.devices[0]
        worker.start()
        self.assertTrue(camera_entered.wait(2))
        gateway.send_message("SENSOR", ldr=0)
        self.wait_for(lambda: worker.latest().state.ldr == 0)
        self.assertTrue(worker.latest().state.running)
        worker.close()
        self.wait_for(lambda: gateway.closed)
        release_camera.set()
        self.wait_for(lambda: worker.closed)
        camera.release.assert_called_once()
        locator.close.assert_called_once()
        self.assertFalse(self.transport.running)


if __name__ == "__main__":
    unittest.main()
