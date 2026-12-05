"""Live virtual device test using the existing camera pipeline."""
from .tracking_test import camera_parser, run_from_args
from .virtual_actuators import VirtualController
from .command_manager import Device


class VirtualPreview:
    def __init__(self):
        self.controller = VirtualController()
        self.last = "--"
        self.mode = self.controller.mode_manager.mode

    def __call__(self, status, prediction, timestamp_ms):
        c = self.controller
        result, outcomes = c.update(status.value, timestamp_ms)
        if c.mode_manager.mode != self.mode:
            self.mode = c.mode_manager.mode
            print(f"[MODE] {self.mode} | {c.mode_manager.reason}", flush=True)
        if result.command:
            print(f"[COMMAND] {result.command}", flush=True)
        for outcome in outcomes:
            action = outcome.command.action if outcome.command else "--"
            self.last = f"{action} | {outcome.reason}"
            print(f"[VIRTUAL] {self.last}", flush=True)
        def state(device):
            value = c.commands.state(device)
            return "UNKNOWN" if value is None else "ON" if value else "OFF"
        return (
            f"VIRTUAL ONLY | Mode: {self.mode}",
            f"Light: {state(Device.LIGHT)} | Fan: {state(Device.FAN)}",
            f"Sequence count: {c.mode_manager.recognizer.count}",
            f"Last: {self.last}",
        )


def main():
    parser = camera_parser(__doc__)
    args = parser.parse_args()
    return run_from_args(parser, args, VirtualPreview())


if __name__ == "__main__":
    raise SystemExit(main())
