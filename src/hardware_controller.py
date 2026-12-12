"""Single-owner controller for the Protocol V1 gateway."""
from .command_manager import CommandManager, CommandOutcome
from .command_recognizer import CommandKind
from .sensor_manager import SensorManager
from .serial_transport import SerialTransport


HEARTBEAT_INTERVAL_MS = 2000
STATE_TIMEOUT_MS = 2000


class HardwareController:
    def __init__(self, transport=None):
        self.transport = transport if transport is not None else SerialTransport()
        self.commands = CommandManager()
        self.sensor = SensorManager()
        self.connection = "DISCONNECTED"
        self.port = None
        self.synchronized = False
        self.last_error = None
        self.parse_errors = 0
        self._generation = None
        self._boot_observed = False
        self._probe_due_ms = None
        self._probe_deadline_ms = None
        self._probe_written_ms = None
        self._notices = []

    @property
    def connected(self):
        return self.connection == "CONNECTED"

    @property
    def synchronization(self):
        if not self.connected:
            return "OFFLINE"
        if not self.synchronized:
            return "SYNCHRONIZING"
        return "CHECKING" if self._probe_deadline_ms is not None else "SYNCHRONIZED"

    def connect(self, port):
        if self.connection != "DISCONNECTED":
            raise RuntimeError("Gateway connection already in progress")
        self.transport.connect(port)
        self.connection = "CONNECTING"
        self._boot_observed = False
        self.port = port
        self.last_error = None
        self.parse_errors = 0

    def disconnect(self):
        if self.connection == "DISCONNECTED":
            return
        self._clear_session()
        self._notice("GATEWAY_DISCONNECTED")
        self.connection = "DISCONNECTING"
        self.transport.disconnect(timeout=0)

    def _notice(self, code, detail=None):
        self._notices.append((code, detail))

    def drain_notices(self):
        notices = tuple(self._notices)
        self._notices.clear()
        return notices

    def _clear_probe(self):
        self._probe_deadline_ms = None
        self._probe_written_ms = None

    def _clear_session(self):
        if self.commands.pending is not None:
            self._notice("EXECUTION_UNCONFIRMED", self.commands.pending.action)
        self.commands.disconnected()
        self.sensor.reset()
        self.synchronized = False
        self._generation = None
        self._probe_due_ms = None
        self._clear_probe()

    def _lost(self, error):
        self.last_error = error or self.last_error
        self.disconnect()

    def _start_session(self, generation, now):
        self._clear_session()
        self._generation = generation
        self._probe_due_ms = now

    def request(self, kind, mode, now):
        if kind == CommandKind.FAN_TOGGLE:
            return CommandOutcome(reason="DEVICE_UNAVAILABLE")
        if not self.connected or not self.synchronized or self._probe_deadline_ms is not None:
            return CommandOutcome(reason="STATE_UNKNOWN")
        outcome = self.commands.request(kind, mode, now)
        if outcome.reason == "READY":
            command = outcome.command
            if not self.transport.send_command(command.command_id, command.action,
                                               generation=self._generation,
                                               expires_at_ms=now + self.commands.timeout_ms):
                self.last_error = "Serial command queue unavailable"
                outcome = self.commands.reject(command.command_id, now, "COMMAND_QUEUE_REJECTED")
                self._resynchronize(now)
        elif outcome.reason == "ACK_TIMEOUT":
            self._resynchronize(now)
        return outcome

    def _resynchronize(self, now):
        self.commands.disconnected()
        self.synchronized = False
        self._probe_due_ms = now

    def _process_state(self, message, received_ms, now):
        if self._probe_written_ms is None or not (
            self._probe_written_ms <= received_ms < self._probe_deadline_ms
            and now < self._probe_deadline_ms
        ):
            self._notice("IGNORED_STATE")
            return
        self.commands.synchronize_light(message["light"])
        self._boot_observed = True
        if not self.synchronized:
            self._notice("GATEWAY_SYNCHRONIZED")
        self.synchronized = True
        self._clear_probe()
        self._probe_due_ms = now + HEARTBEAT_INTERVAL_MS

    def _process_message(self, message, generation, received_ms, now):
        kind = message["type"]
        if kind == "READY":
            restarted = self._boot_observed
            self._start_session(generation, now)
            self._boot_observed = True
            self._notice("GATEWAY_RESTARTED" if restarted else "GATEWAY_READY")
        elif generation != self._generation:
            return None
        elif kind == "STATE":
            self._process_state(message, received_ms, now)
        elif kind == "ACK":
            return self.commands.acknowledge(
                message["command_id"], message["device"], message["on"], message["success"], now)
        elif kind == "SENSOR":
            self.sensor.accept(message["ldr"], received_ms)
        elif kind == "SENSOR_STATUS":
            self.sensor.set_available(message["available"])
        elif kind == "ERROR":
            self.last_error = message["code"]
            self._notice("GATEWAY_ERROR", message["code"])
            return self.commands.reject(message["command_id"], now)
        return None

    def poll(self, now):
        """Consume transport events and schedule at most one state request."""
        outcomes = []
        timeout = self.commands.tick(now)
        if timeout.reason:
            outcomes.append(timeout)
            self._resynchronize(now)

        for event in self.transport.poll(limit=1024):
            if event.kind == "DISCONNECTED":
                if self.connection in ("CONNECTING", "CONNECTED"):
                    self._notice("GATEWAY_DISCONNECTED", event.error)
                self.last_error = event.error or self.last_error
                self._clear_session()
                self.connection = "DISCONNECTED"
            elif event.kind == "CONNECTED" and self.connection == "CONNECTING":
                self.connection = "CONNECTED"
                self._start_session(event.generation, now)
                self._notice("GATEWAY_CONNECTED", self.port)
            elif self.connected:
                self._process_event(event, now, outcomes)

        if self.connected:
            self._probe(now)
        return tuple(outcomes)

    def _process_event(self, event, now, outcomes):
        received_ms = event.received_at_ms if event.received_at_ms is not None else now
        if event.kind == "STATE_REQUEST_SENT":
            if event.generation == self._generation and self._probe_deadline_ms is not None:
                self._probe_written_ms = received_ms
        elif event.kind == "PARSE_ERROR":
            self.parse_errors += 1
            self.last_error = event.error
            self._notice("SERIAL_PARSE_ERROR", event.error)
        elif event.kind == "MESSAGE":
            outcome = self._process_message(event.message, event.generation, received_ms, now)
            if outcome is not None:
                outcomes.append(outcome)
                if outcome.reason == "EXECUTION_UNCONFIRMED":
                    self._resynchronize(now)

    def _probe(self, now):
        if self._probe_deadline_ms is not None:
            if now >= self._probe_deadline_ms:
                self._notice("STATE_TIMEOUT")
                self._lost("Gateway did not answer GET_STATE")
        elif self.commands.pending is None and now >= self._probe_due_ms:
            if self.transport.request_state(generation=self._generation):
                self._probe_deadline_ms = now + STATE_TIMEOUT_MS
            elif not self.transport.connected:
                self._lost("Serial transport unavailable")
            # READY may have invalidated this generation between polling and sending.
