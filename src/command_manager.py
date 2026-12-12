"""Manage explicit device commands and confirmed state."""
from dataclasses import dataclass
from enum import StrEnum
from uuid import uuid4

from .command_recognizer import CommandKind
from .mode_manager import SystemMode


class Device(StrEnum):
    LIGHT = "LIGHT"
    FAN = "FAN"


@dataclass(frozen=True)
class DeviceCommand:
    command_id: str
    device: Device
    on: bool
    issued_at_ms: int

    @property
    def action(self):
        return f"{self.device}_{'ON' if self.on else 'OFF'}"


@dataclass(frozen=True)
class CommandOutcome:
    command: DeviceCommand | None = None
    reason: str | None = None


class CommandManager:
    def __init__(self, timeout_ms=2000):
        if timeout_ms <= 0:
            raise ValueError("Invalid acknowledgement timeout")
        self.timeout_ms = timeout_ms
        self._states = {device: None for device in Device}
        self.pending = None
        self._previous_ms = None

    def state(self, device):
        return self._states[Device(device)]

    def synchronize(self, light_on, fan_on):
        if self.pending is not None:
            raise RuntimeError("Cannot synchronize while command pending")
        if type(light_on) is not bool or type(fan_on) is not bool:
            raise ValueError("Expected confirmed boolean states")
        self._states = {Device.LIGHT: light_on, Device.FAN: fan_on}

    def synchronize_light(self, light_on):
        if self.pending is not None:
            raise RuntimeError("Cannot synchronize while command pending")
        if type(light_on) is not bool:
            raise ValueError("Expected confirmed boolean state")
        self._states[Device.LIGHT] = light_on

    def tick(self, now):
        if self._previous_ms is not None and now < self._previous_ms:
            raise ValueError("Timestamps must be monotonic")
        self._previous_ms = now
        if self.pending and now - self.pending.issued_at_ms >= self.timeout_ms:
            command = self.pending
            self._states[command.device] = None
            self.pending = None
            return CommandOutcome(command, "ACK_TIMEOUT")
        return CommandOutcome()

    def request(self, kind, mode, now):
        expired = self.tick(now)
        if expired.reason:
            return expired
        if kind == CommandKind.ACTIVATE or kind is None:
            return CommandOutcome(reason="NO_DEVICE_COMMAND")
        if mode != SystemMode.ACTIVE:
            return CommandOutcome(reason="NOT_ACTIVE")
        if self.pending:
            return CommandOutcome(reason="BUSY")
        device = {CommandKind.LIGHT_TOGGLE: Device.LIGHT,
                  CommandKind.FAN_TOGGLE: Device.FAN}.get(kind)
        if device is None:
            return CommandOutcome(reason="INVALID_COMMAND")
        if self._states[device] is None:
            return CommandOutcome(reason="STATE_UNKNOWN")
        self.pending = DeviceCommand(uuid4().hex, device,
                                     not self._states[device], now)
        return CommandOutcome(self.pending, "READY")

    def acknowledge(self, command_id, device, on, success, now):
        expired = self.tick(now)
        if expired.reason:
            return expired
        command = self.pending
        if command is None or command.command_id != command_id:
            return CommandOutcome(reason="UNMATCHED_ACK")
        if device != command.device:
            return CommandOutcome(reason="UNMATCHED_ACK")
        if type(success) is not bool or type(on) is not bool:
            return CommandOutcome(reason="INVALID_ACK")
        self.pending = None
        if not success or on != command.on:
            self._states[command.device] = None
            return CommandOutcome(command, "EXECUTION_UNCONFIRMED")
        self._states[command.device] = on
        return CommandOutcome(command, "CONFIRMED")

    def reject(self, command_id, now, reason="COMMAND_REJECTED"):
        """Clear a matching command that was rejected before execution."""
        expired = self.tick(now)
        if expired.reason:
            return expired
        command = self.pending
        if command is None or command.command_id != command_id:
            return CommandOutcome(reason="UNMATCHED_ERROR")
        self.pending = None
        return CommandOutcome(command, reason)

    def disconnected(self):
        self.pending = None
        self._states = {device: None for device in Device}
