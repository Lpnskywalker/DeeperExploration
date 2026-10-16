from __future__ import annotations

from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .formats import FormatRegistry
from .mesh_ops import MeshProcessOptions
from .pipeline import ConversionOptions, ConversionPipeline, discover_assets
from .theme import COLORS


class BatchConversionDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, registry: FormatRegistry, start_directory: Path) -> None:
        super().__init__(master)
        self.registry = registry
        self.pipeline = ConversionPipeline(registry)
        self.title("Batch Conversion Manager")
        self.geometry("790x570")
        self.minsize(700, 500)
        self.transient(master)
        self.source = tk.StringVar(value=str(start_directory))
        self.destination = tk.StringVar(value=str(start_directory / "converted"))
        self.target = tk.StringVar(value="obj")
        self.recursive = tk.BooleanVar(value=True)
        self.overwrite = tk.BooleanVar(value=False)
        self.normals = tk.BooleanVar(value=True)
        self.scale = tk.DoubleVar(value=1.0)
        self.reduction = tk.DoubleVar(value=0.0)
        self.axes = tk.StringVar(value="Keep source")
        self.status = tk.StringVar(value="Ready. Choose a source folder and scan for assets.")
        self._sources: list[Path] = []
        self._build()
        self.after(120, self.scan)

    def _build(self) -> None:
        header = tk.Frame(self, background="#34434e", height=54)
        header.pack(fill="x")
        tk.Label(header, text="BATCH CONVERSION", background="#34434e", foreground="white", font=("Segoe UI", 13, "bold")).pack(side="left", padx=14, pady=(8, 0))
        tk.Label(header, text="Queue, optimize, validate", background="#34434e", foreground="#bcd2df", font=("Segoe UI", 9)).pack(side="left", pady=(12, 0))

        body = ttk.Frame(self, padding=10, style="Panel.TFrame")
        body.pack(fill="both", expand=True)
        locations = ttk.LabelFrame(body, text="Locations", padding=8)
        locations.pack(fill="x")
        locations.columnconfigure(1, weight=1)
        ttk.Label(locations, text="Source folder", style="Panel.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(locations, textvariable=self.source).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Button(locations, text="Browse…", command=self._pick_source).grid(row=0, column=2, padx=(6, 0), pady=3)
        ttk.Label(locations, text="Output folder", style="Panel.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(locations, textvariable=self.destination).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Button(locations, text="Browse…", command=self._pick_destination).grid(row=1, column=2, padx=(6, 0), pady=3)

        middle = ttk.Frame(body, style="Panel.TFrame")
        middle.pack(fill="both", expand=True, pady=8)
        queue = ttk.LabelFrame(middle, text="Conversion queue", padding=4)
        queue.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.queue = ttk.Treeview(queue, columns=("format", "size", "state"), show="tree headings", selectmode="extended")
        self.queue.heading("#0", text="Asset")
        self.queue.heading("format", text="Format")
        self.queue.heading("size", text="Size")
        self.queue.heading("state", text="State")
        self.queue.column("#0", width=220)
        self.queue.column("format", width=60, anchor="center")
        self.queue.column("size", width=72, anchor="e")
        self.queue.column("state", width=84, anchor="center")
        scroll = ttk.Scrollbar(queue, orient="vertical", command=self.queue.yview)
        self.queue.configure(yscrollcommand=scroll.set)
        self.queue.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        options = ttk.LabelFrame(middle, text="Output preset", padding=8)
        options.pack(side="right", fill="y")
        self._combo_row(options, "Target", self.target, ("obj", "stl", "ply"), 0)
        self._combo_row(options, "Axis", self.axes, ("Keep source", "Y-up to Z-up", "Z-up to Y-up", "Flip handedness"), 1)
        ttk.Label(options, text="Scale", style="Panel.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Spinbox(options, from_=0.0001, to=10000, increment=0.1, textvariable=self.scale, width=14).grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Label(options, text="Reduce %", style="Panel.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Spinbox(options, from_=0, to=95, increment=5, textvariable=self.reduction, width=14).grid(row=3, column=1, sticky="ew", pady=4)
        ttk.Checkbutton(options, text="Recalculate normals", variable=self.normals).grid(row=4, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Checkbutton(options, text="Recursive folders", variable=self.recursive).grid(row=5, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Checkbutton(options, text="Overwrite output", variable=self.overwrite).grid(row=6, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Separator(options).grid(row=7, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Label(options, text="Validation is always run\nafter every output write.", style="Muted.TLabel", justify="left").grid(row=8, column=0, columnspan=2, sticky="w")

        footer = ttk.Frame(body, style="Panel.TFrame")
        footer.pack(fill="x")
        ttk.Button(footer, text="Scan Folder", command=self.scan).pack(side="left")
        ttk.Button(footer, text="Remove Selected", command=self._remove_selected).pack(side="left", padx=5)
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel").pack(side="left", padx=10)
        self.run_button = ttk.Button(footer, text="▶  Run Queue", style="Accent.TButton", command=self.run)
        self.run_button.pack(side="right")

    @staticmethod
    def _combo_row(parent: ttk.Widget, label: str, variable: tk.Variable, values: tuple[str, ...], row: int) -> None:
        ttk.Label(parent, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 6), pady=4)
        ttk.Combobox(parent, textvariable=variable, values=values, state="readonly", width=16).grid(row=row, column=1, sticky="ew", pady=4)

    def _pick_source(self) -> None:
        selected = filedialog.askdirectory(parent=self, initialdir=self.source.get())
        if selected:
            self.source.set(selected)
            self.scan()

    def _pick_destination(self) -> None:
        selected = filedialog.askdirectory(parent=self, initialdir=self.destination.get())
        if selected:
            self.destination.set(selected)

    def scan(self) -> None:
        directory = Path(self.source.get())
        if not directory.is_dir():
            self.status.set("Source directory does not exist.")
            return
        self._sources = discover_assets(directory, self.recursive.get(), self.registry)
        self.queue.delete(*self.queue.get_children())
        for index, path in enumerate(self._sources):
            size = path.stat().st_size
            self.queue.insert("", "end", iid=str(index), text=path.name, values=(path.suffix[1:].upper(), _file_size(size), "Queued"))
        self.status.set(f"{len(self._sources)} supported asset(s) queued.")

    def _remove_selected(self) -> None:
        remove = {int(item) for item in self.queue.selection()}
        self._sources = [path for index, path in enumerate(self._sources) if index not in remove]
        self.queue.delete(*self.queue.get_children())
        for index, path in enumerate(self._sources):
            self.queue.insert("", "end", iid=str(index), text=path.name, values=(path.suffix[1:].upper(), _file_size(path.stat().st_size), "Queued"))
        self.status.set(f"{len(self._sources)} asset(s) remain.")

    def run(self) -> None:
        if not self._sources:
            messagebox.showinfo("Batch Conversion", "There are no assets in the queue.", parent=self)
            return
        destination = Path(self.destination.get())
        try:
            scale = float(self.scale.get())
            reduction = float(self.reduction.get())
        except (ValueError, tk.TclError):
            messagebox.showerror("Invalid preset", "Scale and reduction must be numeric.", parent=self)
            return
        options = ConversionOptions(
            MeshProcessOptions(scale, self.axes.get(), self.normals.get(), reduction),
            overwrite=self.overwrite.get(), validate_after_write=True,
        )
        self.run_button.state(["disabled"])
        self.status.set("Converting…")

        def progress(index: int, total: int, result: object) -> None:
            self.after(0, self._show_progress, index, total, result)

        def worker() -> None:
            results = self.pipeline.batch(self._sources, destination, self.target.get(), options, progress)
            self.after(0, self._finish, results)

        threading.Thread(target=worker, daemon=True).start()

    def _show_progress(self, index: int, total: int, result: object) -> None:
        item = str(index - 1)
        if self.queue.exists(item):
            values = list(self.queue.item(item, "values"))
            values[-1] = "Complete" if result.success else "Failed"  # type: ignore[attr-defined]
            self.queue.item(item, values=values)
        self.status.set(f"Processing {index} of {total}: {result.source.name}")  # type: ignore[attr-defined]

    def _finish(self, results: list[object]) -> None:
        failures = sum(not item.success for item in results)  # type: ignore[attr-defined]
        self.run_button.state(["!disabled"])
        self.status.set(f"Finished: {len(results) - failures} succeeded, {failures} failed.")
        if failures:
            messagebox.showwarning("Batch complete", f"{failures} conversion(s) failed. See the queue status.", parent=self)


def _file_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"
