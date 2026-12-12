"""Application orchestration without GUI or audio dependencies."""
from dataclasses import dataclass
from collections import deque
from datetime import datetime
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
    last_command: str | None = None
    execution: str = "IDLE"
    activity_log: tuple = ()
    open_score: float | None = None
    closed_score: float | None = None
    matching_ms: float | None = None
    tracking_reason: str | None = None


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
        self.last_command = None
        self.execution = "IDLE"
        self.previous_ms = None
        self._tracking_valid = None

    def _time(self, now):
        if self.previous_ms is not None and now < self.previous_ms:
            raise ValueError("Timestamps must be monotonic")
        self.previous_ms = now

    def _event(self, code, action=None):
        self.last_event = code if action is None else f"{code}: {action}"
        self.log.append((datetime.now().strftime("%H:%M:%S.%f")[:-3], code, action))
        self.events.append((code, action))

    def drain_events(self):
        events = tuple(self.events)
        self.events.clear()
        return events

    def _outcomes(self, outcomes):
        for outcome in outcomes:
            if outcome.reason:
                self._event(outcome.reason, outcome.command.action if outcome.command else None)
                if outcome.command is not None:
                    self.last_command = outcome.command.action
                    self.execution = {"READY": "WAITING_ACK", "CONFIRMED": "CONFIRMED",
                                      "ACK_TIMEOUT": "ACK_TIMEOUT",
                                      "EXECUTION_UNCONFIRMED": "EXECUTION_UNCONFIRMED"}.get(
                                          outcome.reason, outcome.reason)
                elif outcome.reason in ("STATE_UNKNOWN", "BUSY", "NOT_ACTIVE", "INVALID_COMMAND"):
                    self.execution = outcome.reason

    def _sleep(self, now):
        self.virtual.mode_manager.camera_disconnected(now)

    def start(self, pipeline, now):
        self._time(now)
        if self.running:
            raise RuntimeError("Camera already running")
        pipeline.reset()
        self.pipeline = pipeline
        self.sample = None
        self._tracking_valid = None
        self._sleep(now)
        self.running = True
        self._event("CAMERA_STARTED")

    def stop(self, now, *, failed=False):
        self._time(now)
        if self.pipeline is not None:
            self.pipeline.reset()
        self.pipeline = None
        self.sample = None
        self._tracking_valid = None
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
        if self.sample.calibration == "READY":
            valid = self.sample.status != EyeStatus.UNKNOWN
            if self._tracking_valid is not None and valid != self._tracking_valid:
                self._event("EYE_TRACKING_RECOVERED" if valid else "EYE_TRACKING_LOST")
            self._tracking_valid = valid
        else:
            self._tracking_valid = None
        mode = self.virtual.mode_manager.mode
        result, outcomes = self.virtual.update(self.sample.status.value, now)
        if self.virtual.mode_manager.mode != mode:
            self._event(self.virtual.mode_manager.reason)
        if result.cancelled and result.reason and result.reason != self.virtual.mode_manager.reason:
            # Recognition cancellation is not a mode-transition audio alert.
            code = "SEQUENCE_TRACKING_LOST" if result.reason == "TRACKING_LOST" else result.reason
            self._event(code)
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
        presence = s.presence if s else None
        pending = c.commands.pending
        execution = self.execution
        if pending is not None:
            execution = "WAITING_ACK"
        elif execution == "WAITING_ACK":
            execution = "EXECUTION_UNCONFIRMED"
        return AppState(self.running, c.mode_manager.mode.value,
                        s.status.value if s else EyeStatus.UNKNOWN.value,
                        s.calibration if s else "CAPTURE OPEN",
                        c.commands.state(Device.LIGHT), c.commands.state(Device.FAN),
                        c.commands.pending.action if c.commands.pending else None,
                        c.mode_manager.recognizer.count,
                        s.fps if s else None,
                        s.prediction.inference_ms if s and s.prediction else None,
                        self.last_event, c.actuators.connected,
                        last_command=pending.action if pending else self.last_command,
                        execution=execution, activity_log=tuple(self.log),
                        open_score=getattr(presence, "open_score", None),
                        closed_score=getattr(presence, "closed_score", None),
                        matching_ms=getattr(presence, "matching_ms", None),
                        tracking_reason=getattr(presence, "reason", None))
