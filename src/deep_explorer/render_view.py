from __future__ import annotations

from queue import Empty, Full, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import TYPE_CHECKING

from PIL import Image, ImageTk

from .raytracer import CameraSettings, LightingSettings, RayTraceSettings, RayTracer
from .theme import COLORS

if TYPE_CHECKING:
    from .model import SceneDocument
    from .opengl_viewport import MeshRenderData, Viewport3D


class RayTraceWindow(tk.Toplevel):
    """Interactive, progressive ray-traced view of the current document."""

    def __init__(
        self,
        parent: tk.Misc,
        document: SceneDocument,
        render_data: list[MeshRenderData],
        viewport: Viewport3D,
    ) -> None:
        super().__init__(parent)
        self.title(f"Ray-Traced View — {document.name}")
        self.geometry("1100x720")
        self.minsize(820, 560)
        self.configure(background=COLORS["window"])
        self.transient(parent)
        self.viewport = viewport
        self.render_data = render_data
        self.camera = CameraSettings(
            yaw=viewport.yaw,
            pitch=viewport.pitch,
            zoom=viewport.zoom,
            pan_x=viewport.pan_x,
            pan_y=viewport.pan_y,
            field_of_view=viewport.field_of_view,
        )
        self.lighting = LightingSettings(
            azimuth=viewport.light_azimuth,
            elevation=viewport.light_elevation,
            intensity=max(0.1, viewport.light_intensity * 3.0),
            ambient=viewport.ambient_strength,
            color=viewport.light_color,
        )
        self.settings = RayTraceSettings()
        self._tracer: RayTracer | None = None
        self._cancel = Event()
        self._generation = 0
        self._results: Queue[tuple[int, Image.Image | None, float, Exception | None]] = Queue(maxsize=3)
        self._image: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._drag_origin: tuple[int, int] | None = None
        self._drag_button = 1
        self._rerender_job: str | None = None
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(50, self._poll_results)
        self.after_idle(self.render)

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self, style="Toolbar.TFrame", padding=(7, 5))
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="RAY-TRACED VIEW", style="Title.TLabel").pack(side="left")
        ttk.Button(toolbar, text="Render", style="Tool.TButton", command=self.render).pack(side="left", padx=(14, 2))
        ttk.Button(toolbar, text="Save PNG…", style="Tool.TButton", command=self._save).pack(side="left", padx=2)
        self.status = tk.StringVar(value="Preparing scene…")
        ttk.Label(toolbar, textvariable=self.status, style="Muted.TLabel").pack(side="right")

        content = ttk.Panedwindow(self, orient="horizontal")
        content.pack(fill="both", expand=True)
        image_frame = ttk.Frame(content, style="Panel.TFrame")
        controls = ttk.Frame(content, style="Panel.TFrame", width=270, padding=10)
        content.add(image_frame, weight=5)
        content.add(controls, weight=0)

        self.image_label = tk.Label(
            image_frame,
            text="Building acceleration structure…",
            foreground="#aeb8c0",
            background="#111820",
            anchor="center",
            cursor="crosshair",
        )
        self.image_label.pack(fill="both", expand=True)
        self.image_label.bind("<ButtonPress-1>", self._start_drag)
        self.image_label.bind("<ButtonPress-2>", self._start_drag)
        self.image_label.bind("<B1-Motion>", self._drag)
        self.image_label.bind("<B2-Motion>", self._drag)
        self.image_label.bind("<ButtonRelease-1>", self._end_drag)
        self.image_label.bind("<ButtonRelease-2>", self._end_drag)
        self.image_label.bind("<MouseWheel>", self._wheel)

        ttk.Label(controls, text="Camera", style="Title.TLabel").pack(anchor="w", pady=(0, 5))
        self.yaw_var = self._slider(controls, "Orbit", -180.0, 180.0, self.camera.yaw)
        self.pitch_var = self._slider(controls, "Elevation", -85.0, 85.0, self.camera.pitch)
        self.zoom_var = self._slider(controls, "Distance", 0.2, 5.0, self.camera.zoom)
        self.fov_var = self._slider(controls, "Lens / FOV", 18.0, 90.0, self.camera.field_of_view)
        ttk.Button(controls, text="Frame All", command=self._frame_all).pack(fill="x", pady=(2, 10))

        ttk.Separator(controls).pack(fill="x", pady=4)
        ttk.Label(controls, text="Lighting", style="Title.TLabel").pack(anchor="w", pady=(5, 5))
        self.light_azimuth_var = self._slider(controls, "Azimuth", 0.0, 360.0, self.lighting.azimuth)
        self.light_elevation_var = self._slider(controls, "Elevation", -5.0, 90.0, self.lighting.elevation)
        self.intensity_var = self._slider(controls, "Intensity", 0.0, 8.0, self.lighting.intensity)
        self.ambient_var = self._slider(controls, "Ambient", 0.0, 0.75, self.lighting.ambient)
        self.color_button = ttk.Button(controls, text="Key light color…", command=self._choose_light_color)
        self.color_button.pack(fill="x", pady=(2, 10))

        ttk.Separator(controls).pack(fill="x", pady=4)
        ttk.Label(controls, text="Quality", style="Title.TLabel").pack(anchor="w", pady=(5, 5))
        quality = ttk.Frame(controls, style="Panel.TFrame")
        quality.pack(fill="x")
        ttk.Label(quality, text="Resolution").grid(row=0, column=0, sticky="w", pady=3)
        self.resolution_var = tk.StringVar(value="640 × 480")
        resolution = ttk.Combobox(
            quality,
            textvariable=self.resolution_var,
            values=("480 × 360", "640 × 480", "800 × 600", "960 × 720"),
            state="readonly",
            width=12,
        )
        resolution.grid(row=0, column=1, sticky="e", padx=(8, 0), pady=3)
        resolution.bind("<<ComboboxSelected>>", lambda _event: self._schedule_render())
        ttk.Label(quality, text="Samples").grid(row=1, column=0, sticky="w", pady=3)
        self.samples_var = tk.IntVar(value=2)
        samples = ttk.Combobox(quality, textvariable=self.samples_var, values=(1, 2, 4, 8), state="readonly", width=12)
        samples.grid(row=1, column=1, sticky="e", padx=(8, 0), pady=3)
        samples.bind("<<ComboboxSelected>>", lambda _event: self._schedule_render())
        self.reflections_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(controls, text="Ray-traced reflections", variable=self.reflections_var, command=self._schedule_render).pack(anchor="w", pady=(5, 1))
        self.ground_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(controls, text="Ground plane and shadows", variable=self.ground_var, command=self._schedule_render).pack(anchor="w")
        self.exposure_var = self._slider(controls, "Exposure", 0.25, 3.0, 1.0)
        ttk.Label(
            controls,
            text="Drag to orbit · middle-drag to pan\nMouse wheel to dolly",
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(10, 0))

    def _slider(self, parent: ttk.Widget, label: str, low: float, high: float, value: float) -> tk.DoubleVar:
        row = ttk.Frame(parent, style="Panel.TFrame")
        row.pack(fill="x", pady=2)
        variable = tk.DoubleVar(value=value)
        value_label = ttk.Label(row, text=f"{value:.1f}", style="Muted.TLabel", width=6, anchor="e")
        ttk.Label(row, text=label, width=11).pack(side="left")
        scale = ttk.Scale(row, from_=low, to=high, variable=variable)
        scale.pack(side="left", fill="x", expand=True, padx=(2, 4))
        value_label.pack(side="right")

        def changed(_value: str) -> None:
            value_label.configure(text=f"{variable.get():.1f}")
            self._sync_settings()
            self._schedule_render()

        scale.configure(command=changed)
        return variable

    def _sync_settings(self) -> None:
        self.camera.yaw = self.yaw_var.get()
        self.camera.pitch = self.pitch_var.get()
        self.camera.zoom = self.zoom_var.get()
        self.camera.field_of_view = self.fov_var.get()
        self.lighting.azimuth = self.light_azimuth_var.get()
        self.lighting.elevation = self.light_elevation_var.get()
        self.lighting.intensity = self.intensity_var.get()
        self.lighting.ambient = self.ambient_var.get()
        self.viewport.set_camera_parameters(
            yaw=self.camera.yaw,
            pitch=self.camera.pitch,
            zoom=self.camera.zoom,
            field_of_view=self.camera.field_of_view,
        )
        self.viewport.set_lighting_parameters(
            azimuth=self.lighting.azimuth,
            elevation=self.lighting.elevation,
            intensity=self.lighting.intensity / 3.0,
            ambient=self.lighting.ambient,
            color=self.lighting.color,
        )

    def _schedule_render(self, delay: int = 260) -> None:
        if self._rerender_job is not None:
            self.after_cancel(self._rerender_job)
        self._rerender_job = self.after(delay, self.render)

    def render(self) -> None:
        self._rerender_job = None
        self._sync_settings()
        dimensions = self.resolution_var.get().replace("×", "x").split("x")
        self.settings.width, self.settings.height = (int(value.strip()) for value in dimensions)
        self.settings.samples = int(self.samples_var.get())
        self.settings.max_bounces = 1 if self.reflections_var.get() else 0
        self.settings.ground = self.ground_var.get()
        self.settings.exposure = self.exposure_var.get()
        self._cancel.set()
        self._cancel = Event()
        self._generation += 1
        generation, cancel = self._generation, self._cancel
        self.status.set("Ray tracing… 0%")
        camera = CameraSettings(**{name: getattr(self.camera, name) for name in CameraSettings.__dataclass_fields__})
        lighting = LightingSettings(**{name: getattr(self.lighting, name) for name in LightingSettings.__dataclass_fields__})
        settings = RayTraceSettings(**{name: getattr(self.settings, name) for name in RayTraceSettings.__dataclass_fields__})

        def worker() -> None:
            try:
                if self._tracer is None:
                    self._tracer = RayTracer(self.render_data)

                def progress(image: Image.Image, fraction: float) -> None:
                    try:
                        self._results.put_nowait((generation, image, fraction, None))
                    except Full:
                        pass

                image = self._tracer.render(camera, lighting, settings, cancel, progress)
                if not cancel.is_set():
                    self._results.put((generation, image, 1.0, None))
            except Exception as exc:
                self._results.put((generation, None, 0.0, exc))

        Thread(target=worker, name="ray-traced-preview", daemon=True).start()

    def _poll_results(self) -> None:
        latest: tuple[int, Image.Image | None, float, Exception | None] | None = None
        try:
            while True:
                latest = self._results.get_nowait()
        except Empty:
            pass
        if latest is not None:
            generation, image, fraction, error = latest
            if generation == self._generation:
                if error is not None:
                    self.status.set("Render failed")
                    messagebox.showerror("Ray-Traced View", str(error), parent=self)
                elif image is not None:
                    self._image = image
                    self._show_image(image)
                    self.status.set("Ready" if fraction >= 1.0 else f"Ray tracing… {fraction:.0%}")
        if self.winfo_exists():
            self.after(50, self._poll_results)

    def _show_image(self, image: Image.Image) -> None:
        available_width = max(self.image_label.winfo_width() - 12, 64)
        available_height = max(self.image_label.winfo_height() - 12, 64)
        preview = image.copy()
        preview.thumbnail((available_width, available_height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(preview, master=self)
        self.image_label.configure(image=self._photo, text="")

    def _choose_light_color(self) -> None:
        initial = "#" + "".join(f"{round(channel * 255):02x}" for channel in self.lighting.color)
        rgb, _hex = colorchooser.askcolor(color=initial, title="Key Light Color", parent=self)
        if rgb is not None:
            self.lighting.color = tuple(channel / 255.0 for channel in rgb)
            self._sync_settings()
            self._schedule_render(20)

    def _frame_all(self) -> None:
        self.zoom_var.set(1.0)
        self.camera.pan_x = self.camera.pan_y = 0.0
        self._sync_settings()
        self._schedule_render(20)

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x, event.y)
        self._drag_button = event.num

    def _drag(self, event: tk.Event) -> None:
        if self._drag_origin is None:
            return
        dx, dy = event.x - self._drag_origin[0], event.y - self._drag_origin[1]
        if self._drag_button == 1:
            self.camera.yaw += dx * 0.45
            self.camera.pitch = max(-85.0, min(85.0, self.camera.pitch + dy * 0.45))
            self.yaw_var.set(self.camera.yaw)
            self.pitch_var.set(self.camera.pitch)
        else:
            radius = max(float((self._tracer.maximum - self._tracer.minimum).max()) * 0.5, 1.0) if self._tracer else 1.0
            scale = radius * 2.0 / max(self.image_label.winfo_height(), 1) / max(self.camera.zoom, 0.05)
            self.camera.pan_x += dx * scale
            self.camera.pan_y -= dy * scale
        self._drag_origin = (event.x, event.y)

    def _end_drag(self, _event: tk.Event) -> None:
        if self._drag_origin is not None:
            self._sync_settings()
            self._schedule_render(20)
        self._drag_origin = None

    def _wheel(self, event: tk.Event) -> None:
        self.zoom_var.set(max(0.2, min(5.0, self.zoom_var.get() * (1.12 if event.delta > 0 else 0.89))))
        self._sync_settings()
        self._schedule_render(80)

    def _save(self) -> None:
        if self._image is None:
            messagebox.showinfo("Save Render", "Wait for the first render to complete.", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Ray-Traced Render",
            defaultextension=".png",
            filetypes=(("PNG image", "*.png"), ("JPEG image", "*.jpg;*.jpeg")),
        )
        if path:
            self._image.save(path)
            self.status.set(f"Saved {path}")

    def _close(self) -> None:
        self._cancel.set()
        self.destroy()
