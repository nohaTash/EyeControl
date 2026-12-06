"""Application orchestration without GUI or audio dependencies."""
from dataclasses import dataclass
from collections import deque
from .virtual_actuators import VirtualController
from .command_manager import Device
from .eye_roi import EyeStatus


@dataclass(frozen=True)
class AppState:
    running: bool
    mode: str
    eye: str
    calibration: str
    light: bool | None
    fan: bool | None
    pending: str | None
    sequence_count: int
    fps: float | None
    inference_ms: float | None
    last_event: str | None
    connected: bool
    transport: str = "VIRTUAL"


class AppController:
    """Single-owner controller; caller schedules frames and idle ticks."""
    def __init__(self, virtual=None):
        self.virtual = virtual if virtual is not None else VirtualController()
        self.pipeline = None
        self.running = False
        self.sample = None
        self.log = deque(maxlen=200)
        self.events = deque(maxlen=200)
        self.last_event = None
        self.previous_ms = None

    def _time(self, now):
        if self.previous_ms is not None and now < self.previous_ms:
            raise ValueError("Timestamps must be monotonic")
        self.previous_ms = now

    def _event(self, code, action=None):
        self.last_event = code if action is None else f"{code}: {action}"
        self.log.append(self.last_event)
        self.events.append((code, action))

    def drain_events(self):
        events = tuple(self.events)
        self.events.clear()
        return events

    def _outcomes(self, outcomes):
        for outcome in outcomes:
            if outcome.reason:
                self._event(outcome.reason, outcome.command.action if outcome.command else None)

    def _sleep(self, now):
        self.virtual.mode_manager.camera_disconnected(now)

    def start(self, pipeline, now):
        self._time(now)
        if self.running:
            raise RuntimeError("Camera already running")
        pipeline.reset()
        self.pipeline = pipeline
        self.sample = None
        self._sleep(now)
        self.running = True
        self._event("CAMERA_STARTED")

    def stop(self, now, *, failed=False):
        self._time(now)
        if self.pipeline is not None:
            self.pipeline.reset()
        self.pipeline = None
        self.sample = None
        self.running = False
        self._sleep(now)
        self._event("CAMERA_DISCONNECTED" if failed else "CAMERA_STOPPED")

    def recalibrate(self, now):
        self._time(now)
        if not self.running:
            return False
        self.pipeline.reset()
        self.sample = None
        self._sleep(now)
        self._event("RECALIBRATION")
        return True

    def capture(self):
        if not self.running:
            return False
        accepted = self.pipeline.capture()
        self._event("CALIBRATION_CAPTURED" if accepted else "CALIBRATION_REJECTED")
        return accepted

    def process(self, frame, now):
        self._time(now)
        if not self.running:
            raise RuntimeError("Camera not running")
        try:
            self.sample = self.pipeline.process(frame, now)
        except Exception:
            self.stop(now, failed=True)
            raise
        if self.sample.frame is None:
            self.stop(now, failed=True)
            return self.state()
        mode = self.virtual.mode_manager.mode
        result, outcomes = self.virtual.update(self.sample.status.value, now)
        if self.virtual.mode_manager.mode != mode:
            self._event(self.virtual.mode_manager.reason)
        if result.cancelled and result.reason and result.reason != self.virtual.mode_manager.reason:
            self._event(result.reason)
        self._outcomes(outcomes)
        return self.state()

    def tick(self, now):
        """Poll outstanding virtual acknowledgements when no frame is processed.
        Call only when capture is stopped; active tracking requires fresh frames.
        """
        self._time(now)
        if self.running:
            raise RuntimeError("Use process while camera is running")
        _, outcomes = self.virtual.update("UNKNOWN", now)
        self._outcomes(outcomes)
        return self.state()

    def state(self):
        c = self.virtual
        s = self.sample
        return AppState(self.running, c.mode_manager.mode.value,
                        s.status.value if s else EyeStatus.UNKNOWN.value,
                        s.calibration if s else "CAPTURE OPEN",
                        c.commands.state(Device.LIGHT), c.commands.state(Device.FAN),
                        c.commands.pending.action if c.commands.pending else None,
                        c.mode_manager.recognizer.count,
                        s.fps if s else None,
                        s.prediction.inference_ms if s and s.prediction else None,
                        self.last_event, c.actuators.connected)
