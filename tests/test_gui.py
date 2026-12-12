"""Tk gateway control tests with mocked workers and no COM port I/O."""
from dataclasses import replace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from src.app_controller import AppController
from src.camera_worker import WorkerSnapshot
from src.gui import EyeControlGUI


class GuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.worker = Mock(busy=False, closed=False)
        self.worker.request_gateway.return_value = True
        with patch("src.gui.CameraWorker", return_value=self.worker), patch("src.gui.FeedbackManager"):
            self.gui = EyeControlGUI(self.root)
        self.state = AppController().state()

    def render(self, ports=(), **changes):
        state = replace(self.state, **changes)
        self.worker.latest.return_value = WorkerSnapshot(state=state, ports=ports)
        self.gui.refresh_preview()

    def test_simulation_starts_with_virtual_controls_and_no_serial(self):
        self.render()
        self.assertEqual(self.gui.values["transport"].cget("text"), "SIMULATION")
        self.assertEqual(self.gui.values["fan"].cget("text"), "OFF")
        self.assertEqual(str(self.gui.buttons["connect"].cget("state")), "disabled")
        self.assertEqual(self.gui.sensor_row.winfo_manager(), "")
        self.assertEqual(self.gui.device_mode.get(), "Simulation")

    def test_ports_are_explicitly_selected_before_connect(self):
        self.gui.device_mode.set("Hardware")
        self.gui.select_transport(None)
        self.worker.request_gateway.assert_any_call("mode", "HARDWARE")
        self.worker.request_gateway.assert_any_call("discover")
        self.render(("COM3",), transport="HARDWARE", gateway_status="DISCONNECTED",
                    connected=False, fan=None, light=None)
        self.assertEqual(self.gui.serial_port.get(), "")
        self.assertEqual(str(self.gui.buttons["connect"].cget("state")), "disabled")
        self.gui.serial_port.set("COM3")
        self.gui.refresh_preview()
        self.gui.buttons["connect"].invoke()
        self.worker.request_gateway.assert_called_with("connect", "COM3")

    def test_connected_hardware_shows_zero_ldr_and_unavailable_fan(self):
        self.render(("COM3",), transport="HARDWARE", gateway_port="COM3",
                    ldr=0, sensor_status="AVAILABLE", sensor_age_ms=1250,
                    fan=None, light=True, serial_parse_errors=1, execution="CONFIRMED")
        self.assertIn("COM3", self.gui.values["gateway"].cget("text"))
        self.assertEqual(self.gui.values["fan"].cget("text"), "UNAVAILABLE")
        self.assertEqual(self.gui.values["light"].cget("text"), "ON")
        self.assertTrue(self.gui.values["ldr"].cget("text").endswith("0"))
        self.assertIn("last reading 1s ago", self.gui.values["sensor"].cget("text"))
        self.assertIn("Parse errors 1", self.gui.values["serial_diagnostics"].cget("text"))
        self.gui.buttons["disconnect"].invoke()
        self.worker.request_gateway.assert_called_with("disconnect")

    def test_close_signals_worker_without_joining_on_tk(self):
        self.gui.close()
        self.worker.stop.assert_called_once()
        self.worker.close.assert_called_once()
        self.worker.join.assert_not_called()


if __name__ == "__main__":
    unittest.main()
