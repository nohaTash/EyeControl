"""Transport tests with a deterministic fake serial device."""
import unittest
from threading import Event, Lock
from time import monotonic, sleep
from unittest.mock import patch
from types import SimpleNamespace
from src.serial_transport import SerialTransport, discover_ports
from src.serial_protocol import encode_command, encode_get_state, ProtocolError

ID = "a" * 32


class FakeSerial:
    def __init__(self, **kwargs):
        self.settings = kwargs
        self.lock = Lock()
        self.rx = bytearray()
        self.writes = []
        self.closed = False
        self.fail_read = False
        self.short_write = False

    @property
    def in_waiting(self):
        with self.lock:
            if self.fail_read:
                raise OSError("USB removed")
            return len(self.rx)

    def read(self, size):
        with self.lock:
            data = bytes(self.rx[:size])
            del self.rx[:size]
            return data

    def inject(self, data):
        with self.lock:
            self.rx.extend(data)

    def write(self, data):
        with self.lock:
            self.writes.append(data)
            return len(data) - int(self.short_write)

    def close(self):
        self.closed = True


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.devices = []
        def factory(**kwargs):
            device = FakeSerial(**kwargs)
            self.devices.append(device)
            return device
        self.transport = SerialTransport(factory)
        self.addCleanup(self.transport.disconnect)

    def wait_for(self, predicate):
        deadline = monotonic() + 2
        while monotonic() < deadline:
            if predicate():
                return
            sleep(.005)
        self.fail("Timed out waiting for worker")

    def start(self):
        self.transport.connect("COM3")
        self.wait_for(lambda: self.transport.connected)
        return self.devices[-1]

    def events(self, count):
        found = []
        def collect():
            found.extend(self.transport.poll())
            return len(found) >= count
        self.wait_for(collect)
        return found

    def test_discovery(self):
        with patch("src.serial_transport.list_ports.comports", return_value=[
            SimpleNamespace(device="COM4"), SimpleNamespace(device="COM2")]):
            self.assertEqual(discover_ports(), ["COM2", "COM4"])

    def test_settings(self):
        device = self.start()
        self.assertEqual(device.settings, dict(port="COM3", baudrate=115200,
            bytesize=8, parity="N", stopbits=1, timeout=0, write_timeout=.5,
            xonxoff=False, rtscts=False, dsrdtr=False))
        self.assertEqual(self.events(1)[0].kind, "CONNECTED")

    def test_send(self):
        device = self.start()
        self.assertTrue(self.transport.send_command(ID, "LIGHT_ON"))
        self.assertTrue(self.transport.request_state())
        self.wait_for(lambda: len(device.writes) == 2)
        self.assertEqual(device.writes, [encode_command(ID, "LIGHT_ON"), encode_get_state()])

    def test_disconnected_send(self):
        self.assertFalse(self.transport.request_state())
        self.assertFalse(self.transport.send_command(ID, "LIGHT_OFF"))

    def test_invalid_command(self):
        self.start()
        with self.assertRaises(ProtocolError):
            self.transport.send_command(ID, "FAN_ON")

    def test_receive_split(self):
        device = self.start()
        device.inject(b'{"type":"SEN')
        self.wait_for(lambda: device.in_waiting == 0)
        self.assertEqual([e.kind for e in self.transport.poll()], ["CONNECTED"])
        device.inject(b'SOR","ldr":0}\r\n')
        event = self.events(1)[0]
        self.assertEqual(event.message, {"type":"SENSOR", "ldr":0})

    def test_multiple_and_invalid(self):
        device = self.start()
        device.inject(b'bad\n{"type":"STATE","light":false}\n{"type":"READY","version":1}\n')
        events = self.events(4)
        self.assertEqual([e.kind for e in events],
                         ["CONNECTED","PARSE_ERROR","MESSAGE","MESSAGE"])
        self.assertEqual(events[1].error, "INVALID_JSON")
        self.assertEqual(events[2].message["light"], False)

    def test_oversized_recovery(self):
        device = self.start()
        device.inject(b'x'*300 + b'\n{"type":"SENSOR","ldr":4095}\n')
        events = self.events(3)
        self.assertEqual(events[1].error, "MESSAGE_TOO_LONG")
        self.assertEqual(events[2].message["ldr"], 4095)

    def test_disconnect(self):
        device = self.start()
        self.assertTrue(self.transport.disconnect())
        self.assertTrue(device.closed)
        self.assertFalse(self.transport.connected)
        self.assertEqual(self.events(2)[-1].kind, "DISCONNECTED")

    def test_read_failure(self):
        device = self.start()
        device.fail_read = True
        event = self.events(2)[-1]
        self.assertEqual(event.kind, "DISCONNECTED")
        self.assertIn("USB removed", event.error)
        self.assertFalse(self.transport.connected)
        self.assertTrue(device.closed)

    def test_short_write(self):
        device = self.start()
        device.short_write = True
        self.assertTrue(self.transport.request_state())
        self.assertIn("Incomplete serial write", self.events(2)[-1].error)

    def test_open_failure(self):
        def fail(**kwargs):
            raise OSError("Port busy")
        transport = SerialTransport(fail)
        self.addCleanup(transport.disconnect)
        transport.connect("COM3")
        found = []
        def collect():
            found.extend(transport.poll())
            return bool(found)
        self.wait_for(collect)
        self.assertEqual(found[0].kind, "DISCONNECTED")
        self.assertIn("Port busy", found[0].error)

    def test_reconnect_no_replay_or_partial_frame(self):
        first = self.start()
        self.transport.send_command(ID, "LIGHT_ON")
        first.inject(b'{"type":')
        self.assertTrue(self.transport.disconnect())
        second = self.start()
        second.inject(b'{"type":"STATE","light":true}\n')
        events = self.events(2)
        self.assertEqual(events[1].message, {"type":"STATE","light":True})
        self.assertEqual(second.writes, [])

    def test_duplicate_connect(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.transport.connect("COM4")

    def test_invalid_port(self):
        with self.assertRaises(ValueError):
            self.transport.connect("")

    def test_queue_overflow_fails_closed(self):
        device = self.start()
        device.inject(b'{"type":"READY","version":1}\n' * 1100)
        self.wait_for(lambda: not self.transport.connected)
        self.assertTrue(self.transport.disconnect())
        events = self.transport.poll(2048)
        self.assertEqual(events[-1].kind, "DISCONNECTED")
        self.assertIn("overflow", events[-1].error)

    def test_ready_discards_pending_writes_and_rejects_old_generation(self):
        read_entered, allow_read = Event(), Event()

        class PausedRead(FakeSerial):
            @property
            def in_waiting(self):
                read_entered.set()
                if not allow_read.wait(2):
                    raise TimeoutError("Test did not release read")
                return super().in_waiting

        device = PausedRead()
        transport = SerialTransport(lambda **kwargs: device)
        self.addCleanup(transport.disconnect)
        self.addCleanup(allow_read.set)
        transport.connect("COM3")
        self.assertTrue(read_entered.wait(2))
        connected, = transport.poll()
        self.assertEqual(connected.kind, "CONNECTED")
        self.assertTrue(transport.send_command(ID, "LIGHT_ON", generation=connected.generation))
        device.inject(b'{"type":"READY","version":1}\n')
        allow_read.set()

        events = []
        self.wait_for(lambda: events.extend(transport.poll()) or events)
        ready, = events
        self.assertEqual(ready.message["type"], "READY")
        self.assertFalse(transport.request_state(generation=connected.generation))
        self.assertTrue(transport.request_state(generation=ready.generation))
        self.wait_for(lambda: device.writes)
        self.assertEqual(device.writes, [encode_get_state()])

    def test_state_write_event_precedes_response(self):
        class RespondingSerial(FakeSerial):
            def write(self, data):
                self.inject(b'{"type":"STATE","light":false}\n')
                return super().write(data)

        device = RespondingSerial()
        transport = SerialTransport(lambda **kwargs: device)
        self.addCleanup(transport.disconnect)
        transport.connect("COM3")
        self.wait_for(lambda: transport.connected)
        self.assertTrue(transport.request_state())
        events = []
        self.wait_for(lambda: events.extend(transport.poll()) or len(events) >= 3)
        self.assertEqual([event.kind for event in events],
                         ["CONNECTED", "STATE_REQUEST_SENT", "MESSAGE"])
        self.assertEqual(events[-1].message["type"], "STATE")

    def test_partial_frame_precedes_state_write_and_expired_command_drops(self):
        device = self.start()
        device.inject(b'{"type":"STATE",')
        self.wait_for(lambda: not device.in_waiting)
        self.assertTrue(self.transport.send_command(ID, "LIGHT_ON", expires_at_ms=0))
        self.assertTrue(self.transport.request_state())
        device.inject(b'"light":true}\n')
        events = self.events(3)
        self.assertEqual([event.kind for event in events],
                         ["CONNECTED", "MESSAGE", "STATE_REQUEST_SENT"])
        self.assertEqual(device.writes, [encode_get_state()])


if __name__ == "__main__":
    unittest.main()
