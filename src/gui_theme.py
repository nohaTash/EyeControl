"""Shared visual settings for EyeControl."""
from tkinter import ttk

BG = "#0b1220"
PANEL = "#152033"
CARD = "#223047"
PREVIEW = "#050a12"
TEXT = "#f8fafc"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
SUCCESS = "#4ade80"
WARNING = "#fbbf24"
ERROR = "#ef4444"
FONT = "Segoe UI"


def configure_theme(root):
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TButton", font=(FONT, 10), padding=7,
                    background=CARD, foreground=TEXT, borderwidth=0)
    style.map("TButton", background=[("active", "#334155")],
              foreground=[("disabled", MUTED)])
    style.configure("TCombobox", font=(FONT, 10), fieldbackground=CARD,
                    background=CARD, foreground=TEXT, arrowcolor=TEXT)
    style.map("TCombobox", fieldbackground=[("readonly", CARD)],
              foreground=[("readonly", TEXT)])
    return style
