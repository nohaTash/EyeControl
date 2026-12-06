"""EyeControl layout preview; live camera integration follows separately."""
import tkinter as tk
from tkinter import ttk
from . import gui_theme as t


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
        self.value(header, "mode", "SLEEP", size=15, color=t.MUTED, bold=True, bg=t.BG).pack(side="right")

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
            self.label(card, f"{i+2} intentional blinks", 10, t.MUTED,
                       bg=t.CARD).pack(anchor="center")

        commands = self.panel(right, "Command Recognition")
        commands.pack(fill="x")
        for key, title in (("sequence", "Sequence count: 0"),
                           ("command", "Last command: --"),
                           ("execution", "Execution: Idle")):
            self.value(commands, key, title, color=t.MUTED).pack(anchor="w", pady=3)

        voice = self.panel(root, "Voice Feedback")
        voice.pack(fill="x", padx=18, pady=(0, 8))
        self.value(voice, "voice", "Audio integration pending", color=t.MUTED).pack(side="left")
        self.button(voice, "sound", "Sound ON").pack(side="right")

        diagnostics = tk.Frame(root, bg=t.PANEL, padx=14, pady=6)
        diagnostics.pack(fill="x", padx=18, pady=(0, 5))
        self.details_button = ttk.Button(diagnostics, text="Activity Log & Diagnostics  +",
                                         command=self.toggle_details)
        self.details_button.pack(anchor="w")
        self.details = tk.Frame(diagnostics, bg=t.PANEL)
        self.value(self.details, "inference", "Inference: --", color=t.MUTED).pack(anchor="w")
        self.activity = tk.Text(self.details, height=4, bg=t.PREVIEW, fg=t.TEXT,
                                font=("Consolas", 10), relief="flat", state="disabled")
        self.activity.pack(fill="x", pady=5)
        footer = tk.Frame(root, bg=t.BG, padx=18, pady=4)
        footer.pack(fill="x")
        self.label(footer, "EyeControl v1.0 | Layout preview", 9, t.MUTED, bg=t.BG).pack(side="left")
        self.label(footer, "Offline | Virtual Devices", 9, t.MUTED, bg=t.BG).pack(side="right")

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
