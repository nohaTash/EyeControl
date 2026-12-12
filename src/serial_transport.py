"""Independent USB serial transport for EyeControl Protocol V1."""
from dataclasses import dataclass
from queue import Queue, Empty, Full
from threading import Thread, Event, Lock
from time import monotonic_ns

import serial
from serial.tools import list_ports

from .serial_protocol import LineBuffer, encode_command, encode_get_state


@dataclass(frozen=True)
class TransportEvent:
    kind: str
    message: dict | None = None
    error: str | None = None
    generation: int | None = None
    received_at_ms: int | None = None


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
        self._generation = 0
        self._outgoing = Queue(maxsize=64)
        self._events = Queue(maxsize=1024)

    @property
    def connected(self):
        with self._lock:
            return self._connected and not self._stop.is_set()

    @property
    def running(self):
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def connect(self, port):
        if not isinstance(port, str) or not port.strip():
            raise ValueError("Port required")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Transport already running")
            self._stop.clear()
            self._generation += 1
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

    def _send(self, data, generation, *, state_request=False, expires_at_ms=None):
        with self._lock:
            if not self._connected or self._stop.is_set():
                return False
            if generation is not None and generation != self._generation:
                return False
            try:
                self._outgoing.put_nowait((data, state_request, expires_at_ms))
                return True
            except Full:
                return False

    def send_command(self, command_id, action, *, generation=None, expires_at_ms=None):
        return self._send(encode_command(command_id, action), generation,
                          expires_at_ms=expires_at_ms)

    def request_state(self, *, generation=None):
        return self._send(encode_get_state(), generation, state_request=True)

    def poll(self, limit=256):
        """Drain events in order, without waiting."""
        result = []
        with self._lock:
            for _ in range(limit):
                try:
                    result.append(self._events.get_nowait())
                except Empty:
                    break
        return result

    def _emit(self, kind, *, message=None, error=None, terminal=False):
        # Called with the transport lock held. Reserve the last slot for disconnect.
        if not terminal and self._events.qsize() >= self._events.maxsize - 1:
            raise RuntimeError("Receive queue overflow")
        self._events.put_nowait(TransportEvent(
            kind, message, error, self._generation, monotonic_ns() // 1_000_000))

    def _receive(self, device, parser):
        waiting = device.in_waiting
        chunk = device.read(min(waiting, 4096))
        for result in parser.feed(chunk):
            with self._lock:
                if self._stop.is_set():
                    return
                if result.error:
                    self._emit("PARSE_ERROR", error=result.error)
                    continue
                if result.message["type"] == "READY":
                    # Work queued for the previous gateway boot is now stale.
                    self._generation += 1
                    self._outgoing = Queue(maxsize=64)
                self._emit("MESSAGE", message=result.message)
        return waiting <= len(chunk) and not parser.in_progress

    def _write_next(self, device):
        with self._lock:
            if self._stop.is_set():
                return
            try:
                data, state_request, expires_at_ms = self._outgoing.get_nowait()
            except Empty:
                return
        if expires_at_ms is not None and monotonic_ns() // 1_000_000 >= expires_at_ms:
            return
        if not self._stop.is_set():
            if device.write(data) != len(data):
                raise OSError("Incomplete serial write")
            if state_request:
                with self._lock:
                    if not self._stop.is_set():
                        self._emit("STATE_REQUEST_SENT")

    def _run(self, port):
        device = None
        error = None
        parser = LineBuffer()
        try:
            device = self._factory(port=port, baudrate=115200,
                bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE, timeout=0, write_timeout=.5,
                xonxoff=False, rtscts=False, dsrdtr=False)
            with self._lock:
                if self._stop.is_set():
                    return
                self._connected = True
                self._emit("CONNECTED")
            while not self._stop.is_set():
                # Process buffered restart notifications before taking queued writes.
                if self._receive(device, parser):
                    self._write_next(device)
                self._stop.wait(.01)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        finally:
            with self._lock:
                self._connected = False
                self._stop.set()
                self._outgoing = Queue(maxsize=64)
            if device is not None:
                try:
                    device.close()
                except Exception as exc:
                    error = error or str(exc) or type(exc).__name__
            with self._lock:
                self._emit("DISCONNECTED", error=error, terminal=True)
