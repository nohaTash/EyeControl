"""Independent USB serial transport for EyeControl Protocol V1."""
from dataclasses import dataclass
from queue import Queue, Empty, Full
from threading import Thread, Event, Lock
import serial
from serial.tools import list_ports
from .serial_protocol import LineBuffer, encode_command, encode_get_state


@dataclass(frozen=True)
class TransportEvent:
    kind: str
    message: dict | None = None
    error: str | None = None


def discover_ports():
    """Return available port names; never select a device automatically."""
    return sorted(p.device for p in list_ports.comports())


class SerialTransport:
    """One worker owns the port. Public calls enqueue work, never write directly."""
    def __init__(self, serial_factory=serial.Serial):
        self._factory = serial_factory
        self._lock = Lock()
        self._stop = Event()
        self._thread = None
        self._connected = False
        self._outgoing = Queue(maxsize=64)
        self._events = Queue(maxsize=1024)

    @property
    def connected(self):
        with self._lock:
            return self._connected

    def connect(self, port):
        if not isinstance(port, str) or not port.strip():
            raise ValueError("Port required")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Transport already running")
            self._stop.clear()
            self._outgoing = Queue(maxsize=64)
            self._events = Queue(maxsize=1024)
            self._thread = Thread(target=self._run, args=(port,),
                                  name="EyeControlSerial", daemon=True)
            self._thread.start()

    def disconnect(self, timeout=1.0):
        with self._lock:
            self._stop.set()
            worker = self._thread
        if worker is not None:
            worker.join(timeout)
            return not worker.is_alive()
        return True

    def _send(self, data):
        with self._lock:
            if not self._connected or self._stop.is_set():
                return False
            try:
                self._outgoing.put_nowait(data)
                return True
            except Full:
                return False

    def send_command(self, command_id, action):
        return self._send(encode_command(command_id, action))

    def request_state(self):
        return self._send(encode_get_state())

    def poll(self, limit=256):
        """Drain events in order, without waiting."""
        with self._lock:
            events = self._events
        result = []
        for _ in range(limit):
            try:
                result.append(events.get_nowait())
            except Empty:
                break
        return result

    def _emit(self, event):
        # Reserve one slot for terminal disconnect. Overflow fails closed.
        if self._events.qsize() >= 1023:
            raise RuntimeError("Receive queue overflow")
        self._events.put_nowait(event)

    def _run(self, port):
        device = None
        error = None
        parser = LineBuffer()
        try:
            device = self._factory(port=port, baudrate=115200,
                bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE, timeout=0, write_timeout=.5,
                xonxoff=False, rtscts=False, dsrdtr=False)
            if self._stop.is_set():
                return
            self._emit(TransportEvent("CONNECTED"))
            with self._lock:
                self._connected = True
            while not self._stop.is_set():
                # At most one write and one bounded read per iteration.
                try:
                    data = self._outgoing.get_nowait()
                except Empty:
                    data = None
                if data is not None and not self._stop.is_set():
                    if device.write(data) != len(data):
                        raise IOError("Incomplete serial write")
                if self._stop.is_set():
                    break
                chunk = device.read(min(device.in_waiting, 4096))
                for result in parser.feed(chunk):
                    if result.error:
                        self._emit(TransportEvent("PARSE_ERROR", error=result.error))
                    else:
                        self._emit(TransportEvent("MESSAGE", message=result.message))
                self._stop.wait(.01)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        finally:
            with self._lock:
                self._connected = False
                self._stop.set()
            if device is not None:
                try:
                    device.close()
                except Exception as exc:
                    error = error or str(exc)
            self._events.put_nowait(TransportEvent("DISCONNECTED", error=error))
