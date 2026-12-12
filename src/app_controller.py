"""Application orchestration without GUI or audio dependencies."""
from dataclasses import dataclass
from collections import deque
from datetime import datetime
from .virtual_actuators import VirtualController
from .command_manager import Device
from .command_recognizer import CommandKind
from .hardware_controller import HardwareController
from .mode_manager import SystemMode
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
    gateway_status: str = "CONNECTED"
    gateway_port: str | None = None
    synchronization: str = "SYNCHRONIZED"
    ldr: int | None = None
    sensor_status: str = "OFFLINE"
    sensor_age_ms: int | None = None
    serial_error: str | None = None
    serial_parse_errors: int = 0


class AppController:
    """Caller serializes state changes from frames and gateway events."""
    def __init__(self, virtual=None, hardware=None):
        self.virtual = virtual if virtual is not None else VirtualController()
        self.hardware = hardware if hardware is not None else HardwareController()
        self.transport_mode = "VIRTUAL"
        self._recognition_reset_ms = None
        self._hardware_now_ms = 0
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
                elif outcome.reason in ("STATE_UNKNOWN", "BUSY", "NOT_ACTIVE", "INVALID_COMMAND",
                                        "DEVICE_UNAVAILABLE"):
                    self.execution = outcome.reason

    def _sleep(self, now):
        modes = self.virtual.mode_manager
        if modes.previous_ms is not None:
            now = max(now, modes.previous_ms)
        modes.camera_disconnected(now)
        self._recognition_reset_ms = now

    def set_transport(self, mode, now):
        if mode not in ("VIRTUAL", "HARDWARE"):
            raise ValueError("Invalid transport mode")
        if mode == self.transport_mode:
            return
        if self.transport_mode == "VIRTUAL" and self.virtual.commands.pending is not None:
            raise RuntimeError("Wait for the pending simulation command")
        if mode == "VIRTUAL":
            self.disconnect_gateway(now)
        self.transport_mode = mode
        self._sleep(now)
        self.last_command = None
        self.execution = "IDLE"
        self._event("TRANSPORT_MODE_CHANGED", mode)

    def connect_gateway(self, port):
        if self.transport_mode != "HARDWARE":
            raise RuntimeError("Select Hardware Mode before connecting")
        self.hardware.connect(port)

    def disconnect_gateway(self, now):
        self.hardware.disconnect()
        self._gateway_notices(now)

    def service_hardware(self, now):
        self._hardware_now_ms = now
        outcomes = self.hardware.poll(now)
        if self.transport_mode == "HARDWARE":
            self._outcomes(outcomes)
        self._gateway_notices(now)
        return self.state()

    def _gateway_notices(self, now):
        for code, detail in self.hardware.drain_notices():
            if self.transport_mode != "HARDWARE":
                continue
            if code in ("GATEWAY_CONNECTED", "GATEWAY_DISCONNECTED",
                        "GATEWAY_RESTARTED", "GATEWAY_SYNCHRONIZED"):
                self._sleep(now)
            if code == "EXECUTION_UNCONFIRMED":
                self.execution = code
                self.last_command = detail
            self._event(code, detail)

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
            sample = self.pipeline.process(frame, now)
        except Exception:
            self.stop(now, failed=True)
            raise
        return self.process_sample(sample, now)

    def process_sample(self, sample, now, *, command_ms=None):
        self._time(now)
        if not self.running:
            raise RuntimeError("Camera not running")
        self.sample = sample
        if sample.frame is None:
            self.stop(now, failed=True)
            return self.state()
        # A frame captured before a gateway recovery cannot re-arm recognition.
        if self._recognition_reset_ms is not None and now < self._recognition_reset_ms:
            return self.state()
        if self.sample.calibration == "READY":
            valid = self.sample.status != EyeStatus.UNKNOWN
            if self._tracking_valid is not None and valid != self._tracking_valid:
                self._event("EYE_TRACKING_RECOVERED" if valid else "EYE_TRACKING_LOST")
            self._tracking_valid = valid
        else:
            self._tracking_valid = None
        modes = self.virtual.mode_manager
        mode = modes.mode
        status = self.sample.status.value
        if self.transport_mode == "HARDWARE":
            if mode == SystemMode.SLEEP and not self.hardware.synchronized:
                status = "UNKNOWN"
            result = modes.update(status, now)
            outcomes = ()
            if result.command in (CommandKind.LIGHT_TOGGLE, CommandKind.FAN_TOGGLE):
                outcomes = (self.hardware.request(result.command, modes.mode,
                                                  now if command_ms is None else command_ms),)
        else:
            result, outcomes = self.virtual.update(status, now)
        if modes.mode != mode:
            self._event(modes.reason)
        if result.cancelled and result.reason and result.reason != modes.reason:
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
        if self.transport_mode == "HARDWARE":
            return self.service_hardware(now)
        _, outcomes = self.virtual.update("UNKNOWN", now)
        self._outcomes(outcomes)
        return self.state()

    def state(self):
        hardware_mode = self.transport_mode == "HARDWARE"
        hw = self.hardware
        commands = hw.commands if hardware_mode else self.virtual.commands
        connected = hw.connected if hardware_mode else self.virtual.actuators.connected
        sensor = hw.sensor.snapshot(self._hardware_now_ms) if hardware_mode and connected else None
        modes = self.virtual.mode_manager
        s = self.sample
        presence = s.presence if s else None
        pending = commands.pending
        execution = self.execution
        if pending is not None:
            execution = "WAITING_ACK"
        elif execution == "WAITING_ACK":
            execution = "EXECUTION_UNCONFIRMED"
        return AppState(self.running, modes.mode.value,
                        s.status.value if s else EyeStatus.UNKNOWN.value,
                        s.calibration if s else "CAPTURE OPEN",
                        commands.state(Device.LIGHT), commands.state(Device.FAN),
                        pending.action if pending else None,
                        modes.recognizer.count,
                        s.fps if s else None,
                        s.prediction.inference_ms if s and s.prediction else None,
                        self.last_event, connected, transport=self.transport_mode,
                        last_command=pending.action if pending else self.last_command,
                        execution=execution, activity_log=tuple(self.log),
                        open_score=getattr(presence, "open_score", None),
                        closed_score=getattr(presence, "closed_score", None),
                        matching_ms=getattr(presence, "matching_ms", None),
                        tracking_reason=getattr(presence, "reason", None),
                        gateway_status=hw.connection if hardware_mode else (
                            "CONNECTED" if connected else "DISCONNECTED"),
                        gateway_port=hw.port if hardware_mode else None,
                        synchronization=hw.synchronization if hardware_mode else (
                            "SYNCHRONIZED" if connected else "OFFLINE"),
                        ldr=sensor.ldr if sensor else None,
                        sensor_status=sensor.status if sensor else "OFFLINE",
                        sensor_age_ms=sensor.age_ms if sensor else None,
                        serial_error=hw.last_error if hardware_mode else None,
                        serial_parse_errors=hw.parse_errors if hardware_mode else 0)
