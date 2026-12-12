"""Tkinter interface for EyeControl camera, simulation and gateway control."""
import base64
import tkinter as tk
from tkinter import ttk
from . import gui_theme as t
from .camera_worker import CameraWorker
from .feedback_manager import FeedbackManager
import cv2


class EyeControlGUI:
    def __init__(self, root):
        self.root = root
        root.title("EyeControl")
        root.geometry("1100x750")
        root.minsize(900, 600)
        t.configure_theme(root)
        self.values = {}
        self.buttons = {}
        self.build()
        self.feedback = FeedbackManager()
        self.muted = False
        self.worker = CameraWorker(feedback=self.feedback)
        self.buttons["sound"].configure(state="normal", command=self.toggle_sound)
        self.closing = False
        self.photo = None
        self.preview_error = None
        self.displayed_log = ()
        self.buttons["start"].configure(state="normal", command=self.start_camera)
        self.buttons["stop"].configure(command=self.stop_camera)
        self.device_select.bind("<<ComboboxSelected>>", self.select_transport)
        self.buttons["discover"].configure(command=lambda: self.worker.request_gateway("discover"))
        self.buttons["connect"].configure(command=self.connect_gateway)
        self.buttons["disconnect"].configure(command=lambda: self.worker.request_gateway("disconnect"))
        for action in ("open", "closed", "reset"):
            self.buttons[action].configure(command=lambda a=action: self.calibrate(a))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(30, self.refresh)

    def label(self, parent, text, size=11, color=t.TEXT, bold=False, bg=t.PANEL):
        return tk.Label(parent, text=text, bg=bg, fg=color,
                        font=(t.FONT, size, "bold" if bold else "normal"),
                        anchor="w")

    def value(self, parent, key, text, **kwargs):
        widget = self.label(parent, text, **kwargs)
        self.values[key] = widget
        return widget

    def panel(self, parent, title):
        frame = tk.Frame(parent, bg=t.PANEL, padx=14, pady=10)
        self.label(frame, title, 13, bold=True).pack(anchor="w", pady=(0, 8))
        return frame

    def button(self, parent, key, text):
        widget = ttk.Button(parent, text=text, state="disabled")
        self.buttons[key] = widget
        return widget

    def build(self):
        root = self.root
        header = tk.Frame(root, bg=t.BG, padx=18, pady=10)
        header.pack(fill="x")
        brand = tk.Frame(header, bg=t.BG)
        brand.pack(side="left")
        self.label(brand, "EyeControl", 23, t.ACCENT, True, t.BG).pack(anchor="w")
        self.label(brand, "Assistive Environment Control", 10, t.MUTED, bg=t.BG).pack(anchor="w")
        self.value(header, "transport", "SIMULATION", color=t.ACCENT, bg=t.BG).pack(side="right", padx=10)
        self.value(header, "gateway", "Virtual Gateway: Connected", color=t.SUCCESS, bg=t.BG).pack(side="right", padx=10)
        self.value(header, "mode", "SLEEP", size=15, color=t.MUTED, bold=True, bg=t.BG).pack(side="right")

        connection = tk.Frame(root, bg=t.PANEL, padx=14, pady=7)
        connection.pack(fill="x", padx=18, pady=(0, 8))
        self.label(connection, "Device mode", color=t.MUTED).pack(side="left", padx=(0, 6))
        self.device_mode = tk.StringVar(value="Simulation")
        self.device_select = ttk.Combobox(connection, textvariable=self.device_mode,
                                          values=("Simulation", "Hardware"), state="readonly", width=12)
        self.device_select.pack(side="left", padx=(0, 12))
        self.label(connection, "Serial port", color=t.MUTED).pack(side="left", padx=(0, 6))
        self.serial_port = tk.StringVar()
        self.port_select = ttk.Combobox(connection, textvariable=self.serial_port, state="disabled", width=10)
        self.port_select.pack(side="left", padx=(0, 5))
        self.button(connection, "discover", "Refresh ports").pack(side="left", padx=(0, 5))
        self.button(connection, "connect", "Connect").pack(side="left", padx=(0, 5))
        self.button(connection, "disconnect", "Disconnect").pack(side="left")
        self.value(connection, "sync", "", size=10, color=t.MUTED).pack(side="right")

        body = tk.Frame(root, bg=t.BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        body.columnconfigure(0, weight=3, minsize=470)
        body.columnconfigure(1, weight=2, minsize=300)
        body.rowconfigure(0, weight=1)

        camera = self.panel(body, "Camera & Calibration")
        camera.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        settings = tk.Frame(camera, bg=t.PANEL)
        settings.pack(fill="x", pady=(0, 8))
        self.camera_mode = tk.StringVar(value="Laptop")
        self.camera_select = ttk.Combobox(settings, textvariable=self.camera_mode,
                                          values=("Laptop", "Glasses"), state="readonly", width=12)
        self.camera_select.pack(side="left")
        self.button(settings, "start", "Start Camera").pack(side="left", padx=6)
        self.button(settings, "stop", "Stop Camera").pack(side="left")
        self.preview = tk.Label(camera, text="Camera stopped", bg=t.PREVIEW,
                                fg=t.MUTED, font=(t.FONT, 14))
        self.preview.pack(fill="both", expand=True)
        controls = tk.Frame(camera, bg=t.PANEL)
        controls.pack(fill="x", pady=8)
        for key, title in (("open", "Capture Open"), ("closed", "Capture Closed"),
                           ("reset", "Recalibrate")):
            self.button(controls, key, title).pack(side="left", padx=(0, 5))
        self.value(camera, "calibration", "Calibration: Not started", color=t.WARNING).pack(anchor="w")
        self.value(camera, "calibration_message", "", color=t.MUTED).pack(anchor="w")
        metrics = tk.Frame(camera, bg=t.PANEL)
        metrics.pack(fill="x", pady=(5, 0))
        for key, title in (("eye", "Eye: UNKNOWN"), ("tracking", "Tracking: INVALID"),
                           ("fps", "FPS: --")):
            self.value(metrics, key, title, size=10, color=t.MUTED).pack(side="left", padx=(0, 14))

        right = tk.Frame(body, bg=t.BG)
        right.grid(row=0, column=1, sticky="nsew")
        devices = self.panel(right, "Smart Devices")
        devices.pack(fill="both", expand=True, pady=(0, 8))
        cards = tk.Frame(devices, bg=t.PANEL)
        cards.pack(fill="both", expand=True)
        for i, (key, title) in enumerate((("light", "Light"), ("fan", "Fan"))):
            cards.columnconfigure(i, weight=1, uniform="device")
            cards.rowconfigure(0, weight=1)
            card = tk.Frame(cards, bg=t.CARD, padx=10, pady=12)
            card.grid(row=0, column=i, sticky="nsew", padx=3)
            self.label(card, title, 15, bold=True, bg=t.CARD).pack(anchor="center")
            self.value(card, key, "OFF", size=24, color=t.MUTED,
                       bold=True, bg=t.CARD).pack(expand=True)
            self.value(card, key + "_hint", f"{i+2} intentional blinks", size=10,
                       color=t.MUTED, bg=t.CARD).pack(anchor="center")

        self.sensor_row = tk.Frame(devices, bg=t.PANEL)
        self.value(self.sensor_row, "ldr", "", color=t.TEXT).pack(anchor="w")
        self.value(self.sensor_row, "sensor", "", size=10, color=t.MUTED).pack(anchor="w")

        commands = self.panel(right, "Command Recognition")
        commands.pack(fill="x")
        for key, title in (("sequence", "Sequence count: 0"),
                           ("command", "Last command: --"),
                           ("execution", "Execution: Idle")):
            self.value(commands, key, title, color=t.MUTED).pack(anchor="w", pady=3)

        voice = self.panel(root, "Voice Feedback")
        voice.pack(fill="x", padx=18, pady=(0, 8))
        self.value(voice, "voice", "Ready", color=t.MUTED).pack(side="left")
        self.button(voice, "sound", "Sound ON").pack(side="right")

        diagnostics = tk.Frame(root, bg=t.PANEL, padx=14, pady=6)
        diagnostics.pack(fill="x", padx=18, pady=(0, 5))
        self.details_button = ttk.Button(diagnostics, text="Activity Log & Diagnostics  +",
                                         command=self.toggle_details)
        self.details_button.pack(anchor="w")
        self.details = tk.Frame(diagnostics, bg=t.PANEL)
        self.value(self.details, "inference", "Inference: --", color=t.MUTED).pack(anchor="w")
        self.value(self.details, "presence", "Eye presence: --", color=t.MUTED).pack(anchor="w")
        self.value(self.details, "tracking_reason", "Tracking reason: --", color=t.MUTED).pack(anchor="w")
        self.value(self.details, "serial_diagnostics", "", color=t.MUTED, size=10).configure(wraplength=800)
        self.activity = tk.Text(self.details, height=4, bg=t.PREVIEW, fg=t.TEXT,
                                font=("Consolas", 10), relief="flat", state="disabled")
        self.activity.pack(fill="x", pady=5)
        for tag, color in (("success", t.SUCCESS), ("warning", t.WARNING),
                           ("error", t.ERROR), ("normal", t.MUTED)):
            self.activity.tag_configure(tag, foreground=color)
        footer = tk.Frame(root, bg=t.BG, padx=18, pady=4)
        footer.pack(fill="x")
        self.label(footer, "EyeControl v1.0", 9, t.MUTED, bg=t.BG).pack(side="left")

    def select_transport(self, _event):
        hardware = self.device_mode.get() == "Hardware"
        if self.worker.request_gateway("mode", "HARDWARE" if hardware else "VIRTUAL") and hardware:
            self.worker.request_gateway("discover")

    def connect_gateway(self):
        port = self.serial_port.get()
        if port and self.worker.request_gateway("connect", port):
            self.buttons["connect"].configure(state="disabled")

    def toggle_sound(self):
        self.muted = not self.muted
        self.feedback.set_muted(self.muted)
        self.buttons["sound"].configure(text="Sound OFF" if self.muted else "Sound ON")

    def refresh_voice(self):
        error = self.feedback.last_error
        message = self.feedback.last_message or "Ready"
        self.values["voice"].configure(
            text="Audio error: " + error if error else message,
            fg=t.ERROR if error else t.MUTED)

    def start_camera(self):
        if self.worker.busy:
            return
        mode = self.camera_mode.get().lower()
        self.worker.start(mode, index=0, roi=(.3, .3, .7, .7) if mode == "glasses" else None)
        self.buttons["start"].configure(state="disabled")
        self.buttons["stop"].configure(state="normal")
        self.camera_select.configure(state="disabled")
        self.preview.configure(image="", text="Starting camera...")

    def calibrate(self, action):
        if self.worker.request_calibration(action):
            for key in ("open", "closed", "reset"):
                self.buttons[key].configure(state="disabled")
            self.values["calibration_message"].configure(text="Preparing calibration...")

    def stop_camera(self):
        self.worker.stop()
        for key in ("open", "closed", "reset"):
            self.buttons[key].configure(state="disabled")
        self.buttons["stop"].configure(state="disabled")

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.buttons["start"].configure(state="disabled")
        self.stop_camera()
        self.worker.close()
        self.root.after(0, self.finish_close)

    def finish_close(self):
        if not self.worker.closed:
            self.root.after(50, self.finish_close)
        elif not self.feedback.close(timeout=0):
            self.root.after(50, self.finish_close)
        else:
            self.root.destroy()

    def refresh(self):
        if self.closing:
            return
        try:
            self.refresh_preview()
            self.refresh_voice()
        finally:
            if not self.closing:
                self.root.after(30, self.refresh)

    def refresh_preview(self):
        snapshot = self.worker.latest()
        if snapshot.frame is not None:
            frame = snapshot.frame
            h, w = frame.shape[:2]
            scale = min(max(1, self.preview.winfo_width()-4)/w,
                        max(1, self.preview.winfo_height()-4)/h, 1.0)
            try:
                resized = cv2.resize(frame, (max(1, int(w*scale)),
                                             max(1, int(h*scale))))
                ok, encoded = cv2.imencode(".png", resized)
                if not ok:
                    raise ValueError("PNG encoding failed")
                data = base64.b64encode(encoded.tobytes()).decode("ascii")
                self.photo = tk.PhotoImage(master=self.root, data=data, format="png")
                self.preview.configure(image=self.photo, text="")
                self.preview_error = None
            except (tk.TclError, cv2.error, ValueError) as exc:
                message = str(exc)
                if message != self.preview_error:
                    print(f"EyeControl preview: {message}", flush=True)
                self.preview_error = message
                self.preview.configure(image="", text="Preview error: " + message)
                self.photo = None
        elif not self.worker.busy:
            self.preview.configure(image="", text=snapshot.error or "Camera stopped")
            self.photo = None
        if snapshot.state is not None:
            fps = snapshot.state.fps
            self.values["fps"].configure(text=f"FPS: {fps:.1f}" if fps is not None else "FPS: --")
            self.values["eye"].configure(text=f"Eye: {snapshot.state.eye}")
            self.values["tracking"].configure(text="Tracking: " + ("INVALID" if snapshot.state.eye == "UNKNOWN" else "VALID"))
            self.values["calibration"].configure(text=f"Calibration: {snapshot.state.calibration}")
        state = snapshot.state
        if state is not None:
            self.update_system_status(state)
            self.update_gateway(state, snapshot.ports)
            self.update_diagnostics(state)
        running = bool(self.worker.busy and state and state.running
                       and str(self.buttons["stop"].cget("state")) != "disabled")
        available = running and snapshot.calibration_pending is None
        for key, stage in (("open", "CAPTURE OPEN"), ("closed", "CAPTURE CLOSED"), ("reset", None)):
            enabled = available and (stage is None or state.calibration == stage)
            self.buttons[key].configure(state="normal" if enabled else "disabled")
        if running and snapshot.calibration_pending:
            seconds = (snapshot.calibration_remaining_ms + 999) // 1000
            action = snapshot.calibration_pending
            message = ("Recalibrating..." if action == "reset" else
                       f"Keep eye {action} - capture in {seconds}s")
        else:
            message = snapshot.calibration_message or "" if running else ""
        self.values["calibration_message"].configure(text=message)
        if not self.worker.busy and not self.closing:
            self.buttons["start"].configure(state="normal")
            self.buttons["stop"].configure(state="disabled")
            self.camera_select.configure(state="readonly")

    def update_system_status(self, state):
        mode_color = {"SLEEP": t.MUTED, "ACTIVE": t.SUCCESS,
                      "TRACKING_PAUSED": t.WARNING}.get(state.mode, t.WARNING)
        self.values["mode"].configure(text=state.mode.replace("_", " "), fg=mode_color)
        hardware = state.transport == "HARDWARE"
        self.values["transport"].configure(text="HARDWARE" if hardware else "SIMULATION")
        for key, value in (("light", state.light), ("fan", state.fan)):
            if key == "fan" and hardware:
                label, color = "UNAVAILABLE", t.MUTED
            elif value is None:
                label, color = "UNKNOWN", t.WARNING
            else:
                label, color = ("ON", t.SUCCESS) if value else ("OFF", t.MUTED)
            self.values[key].configure(text=label, fg=color, font=(t.FONT, 15 if label == "UNAVAILABLE" else 24, "bold"))
        self.values["fan_hint"].configure(text="" if hardware else "3 intentional blinks")
        self.values["sequence"].configure(text=f"Sequence count: {state.sequence_count}")
        self.values["command"].configure(text=f"Last command: {state.last_command or '--'}")
        color = {"IDLE": t.MUTED, "WAITING_ACK": t.WARNING,
                 "CONFIRMED": t.SUCCESS}.get(state.execution, t.ERROR)
        self.values["execution"].configure(
            text="Execution: " + state.execution.replace("_", " ").title(), fg=color)
        name = "Gateway" if hardware else "Virtual Gateway"
        if state.gateway_port:
            name += f" ({state.gateway_port})"
        self.values["gateway"].configure(
            text=f"{name} · {state.gateway_status.title()}",
            fg=t.SUCCESS if state.connected else t.MUTED)

    def update_gateway(self, state, ports):
        hardware = state.transport == "HARDWARE"
        mode = "Hardware" if hardware else "Simulation"
        if self.device_mode.get() != mode:
            self.device_mode.set(mode)
        self.device_select.configure(state="disabled" if state.pending and not hardware else "readonly")
        idle = state.gateway_status == "DISCONNECTED"
        available = hardware and idle
        if tuple(self.port_select.cget("values")) != ports:
            self.port_select.configure(values=ports)
            if idle and self.serial_port.get() not in ports:
                self.serial_port.set("")
        self.port_select.configure(state="readonly" if available else "disabled")
        self.buttons["discover"].configure(state="normal" if available else "disabled")
        selected = self.serial_port.get() in ports
        self.buttons["connect"].configure(state="normal" if available and selected else "disabled")
        disconnect = hardware and state.gateway_status in ("CONNECTING", "CONNECTED")
        self.buttons["disconnect"].configure(state="normal" if disconnect else "disabled")

        sync = state.synchronization
        self.values["sync"].configure(text=f"Sync · {sync.title()}" if hardware else "",
                                      fg=t.SUCCESS if sync == "SYNCHRONIZED" else t.MUTED)
        diagnostics = self.values["serial_diagnostics"]
        if hardware:
            self.values["ldr"].configure(text=f"LDR raw ADC · {state.ldr if state.ldr is not None else '—'}")
            age = f" · last reading {state.sensor_age_ms // 1000}s ago" if state.sensor_age_ms is not None else ""
            self.values["sensor"].configure(text=f"Sensor · {state.sensor_status.title()}{age}",
                                            fg=t.SUCCESS if state.sensor_status == "AVAILABLE" else t.MUTED)
            diagnostics.configure(text=f"Serial 115200 8N1 · Parse errors {state.serial_parse_errors}"
                                       + (f" · {state.serial_error}" if state.serial_error else ""))
            if not self.sensor_row.winfo_manager():
                self.sensor_row.pack(fill="x", pady=(6, 0))
                diagnostics.pack(anchor="w", before=self.activity)
        elif self.sensor_row.winfo_manager():
            self.sensor_row.pack_forget()
            diagnostics.pack_forget()

    def update_diagnostics(self, state):
        def metric(value, digits=2):
            return "--" if value is None else f"{value:.{digits}f}"
        self.values["inference"].configure(
            text=f"Inference: {metric(state.inference_ms)} ms")
        self.values["presence"].configure(
            text=f"Open score: {metric(state.open_score, 3)} | "
                 f"Closed score: {metric(state.closed_score, 3)} | "
                 f"Matching: {metric(state.matching_ms)} ms")
        self.values["tracking_reason"].configure(
            text="Tracking reason: " + (state.tracking_reason or "--"))
        if state.activity_log == self.displayed_log:
            return
        self.displayed_log = state.activity_log
        self.activity.configure(state="normal")
        self.activity.delete("1.0", "end")
        for timestamp, code, action in state.activity_log:
            if any(word in code for word in ("ERROR", "TIMEOUT", "UNCONFIRMED", "DISCONNECTED")):
                tag = "error"
            elif any(word in code for word in ("LOST", "REJECT", "CANCEL", "INVALID", "READY", "UNKNOWN", "BUSY")):
                tag = "warning"
            elif any(word in code for word in ("CONFIRMED", "CAPTURED", "RECOVERED", "ACTIVATED")):
                tag = "success"
            else:
                tag = "normal"
            message = code if action is None else f"{code}: {action}"
            self.activity.insert("end", f"[{timestamp}] {message}\n", tag)
        self.activity.configure(state="disabled")
        self.activity.see("end")

    def toggle_details(self):
        if self.details.winfo_manager():
            self.details.pack_forget()
            self.details_button.configure(text="Activity Log & Diagnostics  +")
        else:
            self.details.pack(fill="x")
            self.details_button.configure(text="Activity Log & Diagnostics  -")


def main():
    root = tk.Tk()
    EyeControlGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
