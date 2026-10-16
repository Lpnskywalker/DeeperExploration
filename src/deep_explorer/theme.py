from __future__ import annotations

import tkinter as tk
from tkinter import ttk


COLORS = {
    "window": "#b5b7b9",
    "panel": "#c8cacc",
    "panel_alt": "#bec0c2",
    "toolbar": "#c1c3c5",
    "border": "#85888b",
    "border_dark": "#5e6164",
    "text": "#242628",
    "muted": "#626568",
    "accent": "#eb9145",
    "accent_dark": "#cf7429",
    "selection": "#f4c28f",
    "highlight": "#f6b978",
    "lime": "#d4e700",
    "viewport_top": "#30363b",
    "viewport_bottom": "#7b8388",
}


def apply_theme(root: tk.Misc) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    root.option_add("*Font", ("Segoe UI", 9))
    root.option_add("*Menu.Font", ("Segoe UI", 9))
    root.option_add("*Menu.Background", "#d0d2d3")
    root.option_add("*Menu.ActiveBackground", COLORS["selection"])
    root.option_add("*Menu.ActiveForeground", COLORS["text"])

    style.configure(".", background=COLORS["window"], foreground=COLORS["text"], borderwidth=1)
    style.configure("TFrame", background=COLORS["window"])
    style.configure("Panel.TFrame", background=COLORS["panel"])
    style.configure("Toolbar.TFrame", background=COLORS["toolbar"], relief="raised")
    style.configure("TLabel", background=COLORS["window"], foreground=COLORS["text"])
    style.configure("Panel.TLabel", background=COLORS["panel"])
    style.configure("Title.TLabel", background=COLORS["panel_alt"], foreground=COLORS["text"], font=("Segoe UI", 9, "bold"))
    style.configure("Muted.TLabel", foreground=COLORS["muted"])
    style.configure("Status.TLabel", background=COLORS["panel_alt"], relief="sunken", padding=(5, 2))
    style.configure("TButton", background=COLORS["panel_alt"], bordercolor=COLORS["border"])
    style.map(
        "TButton",
        background=[("pressed", COLORS["accent"]), ("active", COLORS["highlight"])],
        foreground=[("pressed", "#ffffff"), ("active", COLORS["text"])],
        bordercolor=[("pressed", COLORS["accent_dark"]), ("active", COLORS["accent"])],
    )

    style.configure(
        "Tool.TButton", padding=(5, 2), relief="flat", background=COLORS["toolbar"],
        bordercolor=COLORS["toolbar"], focuscolor="",
    )
    style.map(
        "Tool.TButton",
        background=[("pressed", COLORS["accent"]), ("active", COLORS["highlight"])],
        foreground=[("pressed", "#ffffff"), ("active", COLORS["text"])],
        bordercolor=[("pressed", COLORS["accent_dark"]), ("active", COLORS["accent"])],
    )
    style.configure("Mode.TButton", padding=(7, 3), font=("Segoe UI", 8))
    style.configure("Accent.TButton", padding=(10, 4), background=COLORS["accent"], foreground="white")
    style.map("Accent.TButton", background=[("active", COLORS["accent_dark"]), ("pressed", "#15466e")])

    style.configure("TNotebook", background=COLORS["window"], bordercolor=COLORS["border"])
    style.configure("TNotebook.Tab", padding=(8, 3), background=COLORS["panel_alt"], font=("Segoe UI", 8))
    style.map("TNotebook.Tab", background=[("selected", "#d4d5d6"), ("active", COLORS["highlight"])])
    style.configure("Treeview", background="#d7d8d9", fieldbackground="#d7d8d9", rowheight=23, font=("Segoe UI", 8))
    style.configure("Treeview.Heading", font=("Segoe UI", 8, "bold"), padding=(4, 3))
    style.map("Treeview", background=[("selected", COLORS["selection"])], foreground=[("selected", COLORS["text"])])
    style.configure("TPanedwindow", background=COLORS["border"])
    style.configure("TSeparator", background="#aeb4b8")
    style.configure("TLabelframe", background=COLORS["panel"], bordercolor=COLORS["border"])
    style.configure("TLabelframe.Label", background=COLORS["panel"], font=("Segoe UI", 8, "bold"))


class ToolTip:
    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self.window: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event: tk.Event) -> None:
        if self.window or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.wm_geometry(f"+{x}+{y}")
        tk.Label(
            self.window, text=self.text, background="#fffbd4", foreground="#202020",
            relief="solid", borderwidth=1, padx=5, pady=2, font=("Segoe UI", 8),
        ).pack()

    def _hide(self, _event: tk.Event | None = None) -> None:
        if self.window:
            self.window.destroy()
            self.window = None
