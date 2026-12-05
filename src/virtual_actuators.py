"""Nonblocking simulated actuator transport and command integration."""
from dataclasses import dataclass
from .command_manager import CommandManager, Device, DeviceCommand
from .mode_manager import ModeManager
from .command_recognizer import CommandKind


@dataclass(frozen=True)
class VirtualAck:
    command_id: str
    device: Device
    on: bool
    success: bool


class VirtualActuators:
    def __init__(self, delay_ms=100):
        if delay_ms < 0:
            raise ValueError("Invalid delay")
        self.delay_ms = delay_ms
        self.connected = True
        self.states = {d: False for d in Device}
        self.pending = None
        self.next_fault = None

    def inject_fault(self, fault):
        if fault not in ("FAIL", "DROP_ACK"):
            raise ValueError("Unknown fault")
        self.next_fault = fault

    def send(self, command: DeviceCommand, now):
        if not self.connected or self.pending is not None:
            return False
        self.pending = (command, now + self.delay_ms, self.next_fault)
        self.next_fault = None
        return True

    def poll(self, now):
        if not self.connected or self.pending is None:
            return None
        command, due, fault = self.pending
        if now < due:
            return None
        self.pending = None
        if fault != "FAIL":
            self.states[command.device] = command.on
        if fault == "DROP_ACK":
            return None
        return VirtualAck(command.command_id, command.device,
                          self.states[command.device], fault != "FAIL")

    def disconnect(self):
        self.connected = False
        self.pending = None
        self.next_fault = None

    def reconnect(self):
        self.connected = True


class VirtualController:
    def __init__(self, mode_manager=None, actuators=None):
        self.mode_manager = mode_manager if mode_manager is not None else ModeManager()
        self.actuators = actuators if actuators is not None else VirtualActuators()
        self.commands = CommandManager()
        self.synchronize()

    def synchronize(self):
        if not self.actuators.connected or self.actuators.pending is not None:
            return False
        self.commands.synchronize(self.actuators.states[Device.LIGHT],
                                  self.actuators.states[Device.FAN])
        return True

    def disconnect(self):
        self.actuators.disconnect()
        self.commands.disconnected()

    def reconnect(self):
        self.actuators.reconnect()
        return self.synchronize()

    def update(self, status, now):
        outcomes = []
        ack = self.actuators.poll(now)
        outcome = self.commands.tick(now)
        if outcome.reason:
            outcomes.append(outcome)
        if ack is not None:
            outcomes.append(self.commands.acknowledge(
                ack.command_id, ack.device, ack.on, ack.success, now))
        result = self.mode_manager.update(status, now)
        if result.command in (CommandKind.LIGHT_TOGGLE, CommandKind.FAN_TOGGLE):
            outcome = self.commands.request(result.command, self.mode_manager.mode, now)
            outcomes.append(outcome)
            if outcome.reason == "READY":
                if not self.actuators.send(outcome.command, now):
                    self.commands.disconnected()
        return result, tuple(outcomes)
