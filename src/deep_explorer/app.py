from __future__ import annotations

from copy import deepcopy
import ctypes
from math import cos, radians, sin
from pathlib import Path
import os
from queue import Empty, Queue
import string
import sys
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Callable

from PIL import Image, ImageTk

from .batch_dialog import BatchConversionDialog
from .formats import FormatRegistry
from .mesh_ops import MeshProcessOptions, process_mesh
from .model import Material, Mesh, SceneDocument, SceneNode, Vec3
from .render_view import RayTraceWindow
from .theme import COLORS, ToolTip, apply_theme
from .thumbnails import (
    IMAGE_EXTENSIONS,
    MAX_IMAGE_THUMBNAIL_BYTES,
    MAX_MODEL_THUMBNAIL_BYTES,
    THUMBNAIL_SIZE,
    ThumbnailLimitExceeded,
    ThumbnailCache,
    render_image_thumbnail,
    render_model_thumbnail,
    thumbnail_file_limit,
    thumbnail_generation_allowed,
)
from .viewport import MeshRenderData, Viewport3D


APP_NAME = "Deeper Exploration"


def _resource_path(relative_path: str) -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return root / relative_path


class DeepExplorerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} — Untitled")
        self.geometry("1440x900")
        self.minsize(1050, 680)
        self.configure(background=COLORS["window"])
        apply_theme(self)
        self._app_icon_image: tk.PhotoImage | None = None
        self._windows_icon_handles: list[int] = []
        self._apply_app_icon()
        self.registry = FormatRegistry()
        self.asset_extensions = {
            extension
            for capability in self.registry.capabilities
            if capability.can_read
            for extension in capability.extensions
        } | IMAGE_EXTENSIONS
        self.document = SceneDocument()
        documents_directory = Path.home() / "Documents"
        self.current_directory = documents_directory if documents_directory.is_dir() else Path.cwd()
        self.selected_mesh_index = 0
        self.status_text = tk.StringVar(value="Ready — open an asset")
        self.selection_text = tk.StringVar(value="No selection")
        self.render_stats = tk.StringVar(value="")
        self._folder_nodes: dict[str, Path] = {}
        self._folder_path_nodes: dict[Path, str] = {}
        self._folder_node_icons: dict[str, str] = {}
        self._folder_history = [self.current_directory]
        self._folder_history_index = 0
        self._history_navigation = False
        self._favorites: list[Path] = []
        self._selected_asset: Path | None = None
        self._hidden_assets: set[Path] = set()
        self._asset_view_mode = "thumbnails"
        self._scene_node_items: dict[str, SceneNode] = {}
        self._undo_stack: list[tuple[str, SceneDocument]] = []
        self._redo_stack: list[tuple[str, SceneDocument]] = []
        self._active_tool = "Select"
        self._load_generation = 0
        self._asset_generation = 0
        self._closing = False
        self._thumbnail_cache = ThumbnailCache()
        self._thumbnail_memory: dict[str, Image.Image] = {}
        self._thumbnail_photos: dict[tuple[int, Path], ImageTk.PhotoImage] = {}
        self._thumbnail_pending: set[str] = set()
        self._thumbnail_subscribers: dict[str, list[tuple[int, Path, str, int, int, int, int]]] = {}
        self._image_thumbnail_jobs: Queue[tuple[str, Path, tuple[int, int]]] = Queue()
        self._model_thumbnail_jobs: Queue[tuple[str, Path, tuple[int, int]]] = Queue()
        self._thumbnail_results: Queue[tuple[str, Image.Image | None, Exception | None]] = Queue()
        threading.Thread(
            target=self._thumbnail_worker,
            args=(self._image_thumbnail_jobs, True),
            name="image-thumbnail-worker",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._thumbnail_worker,
            args=(self._model_thumbnail_jobs, False),
            name="model-thumbnail-worker",
            daemon=True,
        ).start()
        self._folder_icons = self._create_folder_icons()
        self._create_menu()
        self._create_toolbars()
        self._create_workspace()
        self._create_status_bar()
        self._populate_scene_tree()
        self._populate_folder_root()
        self._refresh_assets(self.current_directory)
        self._show_document_properties()
        self.after(60, self._poll_thumbnail_results)
        self.bind_all("<Control-o>", lambda _event: self.open_asset())
        self.bind_all("<Control-s>", lambda _event: self.export_asset())
        self.bind_all("<Control-z>", lambda _event: self.undo())
        self.bind_all("<Control-y>", lambda _event: self.redo())
        self.bind_all("<Control-a>", lambda _event: self.select_all_meshes())
        self.bind_all("<Delete>", lambda _event: self.delete_selected_scene_items())
        self.bind_all("<Key-f>", lambda _event: self.viewport_fit())
        self.bind_all("<F5>", lambda _event: self._refresh_assets(self.current_directory))
        self.bind_all("<F12>", lambda _event: self.render_preview())
        self.protocol("WM_DELETE_WINDOW", self._close_app)

    def _apply_app_icon(self) -> None:
        png_path = _resource_path("assets/app_icon.png")
        ico_path = _resource_path("assets/app_icon.ico")
        if os.name == "nt" and ico_path.is_file():
            self._apply_windows_icon(ico_path)
            self.after_idle(lambda: self._apply_windows_icon(ico_path))
            return
        try:
            self._app_icon_image = tk.PhotoImage(master=self, file=str(png_path))
            self.iconphoto(True, self._app_icon_image)
        except tk.TclError:
            self._app_icon_image = None

    def _apply_windows_icon(self, ico_path: Path) -> None:
        try:
            self.iconbitmap(str(ico_path))
            self.iconbitmap(default=str(ico_path))
        except tk.TclError:
            return
        if not self.winfo_ismapped():
            return
        user32 = ctypes.windll.user32
        hwnd = user32.GetAncestor(self.winfo_id(), 2)  # GA_ROOT
        if not hwnd:
            return
        for handle in self._windows_icon_handles:
            user32.DestroyIcon(handle)
        self._windows_icon_handles.clear()
        load_image = user32.LoadImageW
        load_image.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint)
        load_image.restype = ctypes.c_void_p
        send_message = user32.SendMessageW
        send_message.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p)
        send_message.restype = ctypes.c_ssize_t
        image_icon = 1
        load_from_file = 0x0010
        wm_seticon = 0x0080
        small_icon = load_image(None, str(ico_path), image_icon, 32, 32, load_from_file)
        taskbar_icon = load_image(None, str(ico_path), image_icon, 256, 256, load_from_file)
        if small_icon:
            send_message(hwnd, wm_seticon, 0, small_icon)  # ICON_SMALL
            send_message(hwnd, wm_seticon, 2, small_icon)  # ICON_SMALL2
            self._windows_icon_handles.append(int(small_icon))
        if taskbar_icon:
            send_message(hwnd, wm_seticon, 1, taskbar_icon)  # ICON_BIG / taskbar
            self._windows_icon_handles.append(int(taskbar_icon))

    def _create_menu(self) -> None:
        menu = tk.Menu(self, tearoff=False)
        self.configure(menu=menu)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label="Open Asset…", accelerator="Ctrl+O", command=self.open_asset)
        file_menu.add_command(label="Open Folder…", command=self.choose_folder)
        file_menu.add_separator()
        file_menu.add_command(label="Export / Convert As…", accelerator="Ctrl+S", command=self.export_asset)
        file_menu.add_command(label="Batch Conversion…", command=self.open_batch)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._close_app)
        menu.add_cascade(label="File", menu=file_menu)

        edit = tk.Menu(menu, tearoff=False)
        edit.add_command(label="Undo", accelerator="Ctrl+Z", command=self.undo)
        edit.add_command(label="Redo", accelerator="Ctrl+Y", command=self.redo)
        edit.add_separator()
        edit.add_command(label="Select All", accelerator="Ctrl+A", command=self.select_all_meshes)
        edit.add_command(label="Invert Selection", command=self.invert_mesh_selection)
        edit.add_separator()
        edit.add_command(label="Preferences…", command=self._preferences)
        menu.add_cascade(label="Edit", menu=edit)

        view = tk.Menu(menu, tearoff=False)
        for mode in ("Wireframe", "Shaded", "Textured"):
            view.add_command(label=mode, command=lambda item=mode: self.viewport.set_render_mode(item))
        view.add_separator()
        for camera in ("Perspective", "Top", "Front", "Right", "Quad"):
            view.add_command(label=f"{camera} View", command=lambda item=camera: self.viewport.set_view(item))
        view.add_separator()
        view.add_command(label="Frame All", accelerator="F", command=self.viewport_fit)
        view.add_command(label="Camera & Lighting…", command=self.render_preview)
        menu.add_cascade(label="View", menu=view)

        create = tk.Menu(menu, tearoff=False)
        create.add_command(label="Group", command=lambda: self.create_scene_node("Group"))
        create.add_command(label="Camera", command=lambda: self.create_scene_node("Camera"))
        create.add_command(label="Directional Light", command=lambda: self.create_scene_node("Light"))
        create.add_command(label="Annotation", command=lambda: self.create_scene_node("Annotation"))
        menu.add_cascade(label="Create", menu=create)

        tools = tk.Menu(menu, tearoff=False)
        tools.add_command(label="Recalculate Normals", command=self.recalculate_selected_normals)
        tools.add_command(label="Scale Geometry…", command=self.scale_selected)
        tools.add_command(label="Polygon Reduction…", command=self.reduce_selected)
        tools.add_command(label="Axis Orientation…", command=self.convert_selected_axes)
        tools.add_separator()
        tools.add_command(label="Validate Scene", command=self.validate_scene)
        menu.add_cascade(label="Tools", menu=tools)

        render = tk.Menu(menu, tearoff=False)
        render.add_command(label="Ray-Traced View…", accelerator="F12", command=self.render_preview)
        render.add_command(label="Capture Viewport…", command=self.capture_viewport)
        menu.add_cascade(label="Render", menu=render)

        favorites = tk.Menu(menu, tearoff=False)
        favorites.add_command(label="Add Current Folder", command=self.add_current_folder_favorite)
        favorites.add_command(label="Manage Favorites…", command=self.manage_favorites)
        menu.add_cascade(label="Favorites", menu=favorites)

        help_menu = tk.Menu(menu, tearoff=False)
        help_menu.add_command(label="Format Support", command=self.show_format_support)
        help_menu.add_command(label="Keyboard Reference", command=self.show_keyboard_reference)
        help_menu.add_separator()
        help_menu.add_command(label=f"About {APP_NAME}", command=self.show_about)
        menu.add_cascade(label="Help", menu=help_menu)

    def _create_toolbars(self) -> None:
        wrapper = ttk.Frame(self, style="Toolbar.TFrame")
        wrapper.pack(fill="x")
        first = ttk.Frame(wrapper, style="Toolbar.TFrame", padding=(4, 2))
        first.pack(fill="x")
        self._tool_button(first, "▣", "Open asset", self.open_asset)
        self._tool_button(first, "▰", "Open folder", self.choose_folder)
        self._tool_button(first, "▥", "Export / convert", self.export_asset)
        self._separator(first)
        self._tool_button(first, "↶", "Undo", self.undo)
        self._tool_button(first, "↷", "Redo", self.redo)
        self._separator(first)
        self._tool_button(first, "⌁", "Select", self.activate_selection_tool)
        self._tool_button(first, "✥", "Move", self.move_selected)
        self._tool_button(first, "↻", "Rotate", self.rotate_selected)
        self._tool_button(first, "↗", "Scale", self.scale_selected)
        self._separator(first)
        self._tool_button(first, "⌂", "Frame all", self.viewport_fit)
        self._tool_button(first, "⊞", "Four views", lambda: self.viewport.set_view("Quad"))
        self._tool_button(first, "▧", "Wireframe", lambda: self.viewport.set_render_mode("Wireframe"))
        self._tool_button(first, "⬟", "Shaded", lambda: self.viewport.set_render_mode("Shaded"))
        self._tool_button(first, "▣", "Textured", lambda: self.viewport.set_render_mode("Textured"))
        self._separator(first)
        self._tool_button(first, "⚙", "Batch conversion", self.open_batch)
        ttk.Label(first, text="Workspace:").pack(side="left", padx=(12, 4))
        self.workspace_var = tk.StringVar(value="Asset Review")
        workspace = ttk.Combobox(
            first,
            textvariable=self.workspace_var,
            values=("Asset Review", "CAD Translation", "Material Authoring", "Batch Processing"),
            state="readonly",
            width=18,
        )
        workspace.pack(side="left")
        workspace.bind("<<ComboboxSelected>>", self._workspace_changed)

        second = ttk.Frame(wrapper, style="Toolbar.TFrame", padding=(4, 1))
        second.pack(fill="x")
        ttk.Label(second, text="Display", style="Muted.TLabel").pack(side="left", padx=(4, 5))
        for label, tip, command in (
            ("▦", "Grid", lambda: self._toggle_display("Grid", self.viewport.toggle_grid)),
            ("☀", "Lighting", lambda: self._toggle_display("Lighting", self.viewport.toggle_lighting)),
            ("◉", "Textures", lambda: self._toggle_display("Textures", self.viewport.toggle_textures)),
            ("▱", "Bounding boxes", lambda: self._toggle_display("Bounding boxes", self.viewport.toggle_bounds)),
            ("XYZ", "Transform gizmo", lambda: self._toggle_display("Transform gizmo", self.viewport.toggle_gizmo)),
        ):
            self._tool_button(second, label, tip, command)
        self._separator(second)
        self._tool_button(second, "RT", "Open ray-traced view and camera/light controls", self.render_preview)
        self._separator(second)
        ttk.Label(second, text="Selection:", style="Muted.TLabel").pack(side="left", padx=(5, 4))
        ttk.Label(second, textvariable=self.selection_text, width=30).pack(side="left")
        ttk.Button(second, text="Validate", style="Tool.TButton", command=self.validate_scene).pack(side="right", padx=2)
        ttk.Button(second, text="Optimize", style="Tool.TButton", command=self.reduce_selected).pack(side="right", padx=2)

    @staticmethod
    def _separator(parent: ttk.Widget) -> None:
        ttk.Separator(parent, orient="vertical").pack(side="left", fill="y", padx=5, pady=1)

    @staticmethod
    def _tool_button(parent: ttk.Widget, text: str, tip: str, command: Callable[[], None] | None = None) -> None:
        button = ttk.Button(parent, text=text, width=max(3, len(text)), style="Tool.TButton", command=command)
        button.pack(side="left", padx=1)
        ToolTip(button, tip)

    def _create_workspace(self) -> None:
        vertical = ttk.Panedwindow(self, orient="vertical")
        vertical.pack(fill="both", expand=True)
        upper = ttk.Panedwindow(vertical, orient="horizontal")
        vertical.add(upper, weight=5)

        left = ttk.Frame(upper, style="Panel.TFrame", width=264)
        upper.add(left, weight=0)
        self._create_left_panel(left)

        center = ttk.Frame(upper, style="Panel.TFrame")
        upper.add(center, weight=6)
        self.viewport = Viewport3D(center, self.document, self._select_mesh)
        self.viewport.pack(fill="both", expand=True)

        right = ttk.Frame(upper, style="Panel.TFrame", width=285)
        upper.add(right, weight=0)
        self._create_properties_panel(right)

        assets = ttk.Frame(vertical, style="Panel.TFrame", height=235)
        vertical.add(assets, weight=2)
        self._create_asset_browser(assets)

    def _panel_title(self, parent: ttk.Widget, text: str, suffix: str = "▾  ×") -> ttk.Frame:
        bar = ttk.Frame(parent, style="Toolbar.TFrame", padding=(5, 3))
        bar.pack(fill="x")
        ttk.Label(bar, text=text, style="Title.TLabel").pack(side="left")
        ttk.Label(bar, text=suffix, style="Muted.TLabel").pack(side="right")
        return bar

    def _create_left_panel(self, parent: ttk.Widget) -> None:
        split = ttk.Panedwindow(parent, orient="vertical")
        split.pack(fill="both", expand=True)
        folders = ttk.Frame(split, style="Panel.TFrame")
        split.add(folders, weight=3)
        self._panel_title(folders, "Folders")
        folder_tools = ttk.Frame(folders, style="Toolbar.TFrame", padding=2)
        folder_tools.pack(fill="x")
        for text, tip, command in (
            ("‹", "Back", self._folder_back),
            ("›", "Forward", self._folder_forward),
            ("⬆", "Parent folder", self._folder_up),
            ("⟳", "Refresh folders and assets", self._refresh_folder_view),
            ("＋", "Create folder", self._create_folder),
            ("★", "Add current folder to favorites", self.add_current_folder_favorite),
        ):
            self._tool_button(folder_tools, text, tip, command)
        self.folder_tree = ttk.Treeview(folders, show="tree", selectmode="browse")
        folder_scroll = ttk.Scrollbar(folders, orient="vertical", command=self.folder_tree.yview)
        self.folder_tree.configure(yscrollcommand=folder_scroll.set)
        self.folder_tree.pack(side="left", fill="both", expand=True)
        folder_scroll.pack(side="right", fill="y")
        self.folder_tree.bind("<<TreeviewOpen>>", self._expand_folder)
        self.folder_tree.bind("<<TreeviewClose>>", self._collapse_folder)
        self.folder_tree.bind("<<TreeviewSelect>>", self._folder_selected)
        self.folder_tree.bind("<Double-Button-1>", self._folder_activated)

        scene = ttk.Frame(split, style="Panel.TFrame")
        split.add(scene, weight=2)
        scene_tabs = ttk.Notebook(scene)
        scene_tabs.pack(fill="both", expand=True)
        graph = ttk.Frame(scene_tabs, style="Panel.TFrame")
        callouts = ttk.Frame(scene_tabs, style="Panel.TFrame")
        scene_tabs.add(graph, text="Scene")
        scene_tabs.add(callouts, text="Callouts")
        scene_tools = ttk.Frame(graph, style="Toolbar.TFrame", padding=2)
        scene_tools.pack(fill="x")
        for text, tip, command in (
            ("＋", "Create group", lambda: self.create_scene_node("Group")),
            ("−", "Delete selected", self.delete_selected_scene_items),
            ("▦", "Show or hide selected mesh", self.toggle_selected_visibility),
            ("⌕", "Find scene item", self.find_scene_item),
        ):
            self._tool_button(scene_tools, text, tip, command)
        self.scene_tree = ttk.Treeview(graph, show="tree", selectmode="extended")
        self.scene_tree.pack(fill="both", expand=True)
        self.scene_tree.bind("<<TreeviewSelect>>", self._scene_selected)
        ttk.Label(callouts, text="No callouts in this scene.", style="Muted.TLabel").pack(anchor="nw", padx=10, pady=10)

    def _create_properties_panel(self, parent: ttk.Widget) -> None:
        self._panel_title(parent, "Object Information")
        notebook = ttk.Notebook(parent)
        notebook.pack(fill="both", expand=True)
        info = ttk.Frame(notebook, style="Panel.TFrame")
        materials = ttk.Frame(notebook, style="Panel.TFrame")
        metadata = ttk.Frame(notebook, style="Panel.TFrame")
        notebook.add(info, text="Properties")
        notebook.add(materials, text="Materials")
        notebook.add(metadata, text="Metadata")

        summary = ttk.Frame(info, style="Panel.TFrame", padding=8)
        summary.pack(fill="x")
        self.object_icon = tk.Canvas(summary, width=42, height=42, background=COLORS["panel_alt"], highlightbackground=COLORS["border"], highlightthickness=1)
        self.object_icon.pack(side="left")
        self.object_icon.create_polygon(8, 28, 21, 9, 35, 27, 21, 36, fill="#668ba4", outline="#36566d")
        text = ttk.Frame(summary, style="Panel.TFrame")
        text.pack(side="left", padx=8)
        self.property_title = ttk.Label(text, text="No asset loaded", style="Title.TLabel")
        self.property_title.pack(anchor="w")
        self.property_kind = ttk.Label(text, text="Open a supported 3D file", style="Muted.TLabel")
        self.property_kind.pack(anchor="w")
        self.property_tree = ttk.Treeview(info, columns=("value",), show="tree headings")
        self.property_tree.heading("#0", text="Property")
        self.property_tree.heading("value", text="Value")
        self.property_tree.column("#0", width=124)
        self.property_tree.column("value", width=135)
        self.property_tree.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        material_tools = ttk.Frame(materials, style="Toolbar.TFrame", padding=3)
        material_tools.pack(fill="x")
        ttk.Button(material_tools, text="＋ New", style="Tool.TButton", command=self.create_material).pack(side="left")
        ttk.Button(material_tools, text="Assign", style="Tool.TButton", command=self.assign_material).pack(side="left")
        self.material_list = ttk.Frame(materials, style="Panel.TFrame")
        self.material_list.pack(fill="both", expand=True)
        self._populate_materials()

        self.metadata_tree = ttk.Treeview(metadata, columns=("value",), show="tree headings")
        self.metadata_tree.heading("#0", text="Key")
        self.metadata_tree.heading("value", text="Value")
        self.metadata_tree.pack(fill="both", expand=True)
        self._populate_metadata()

    def _create_asset_browser(self, parent: ttk.Widget) -> None:
        tabs = ttk.Notebook(parent)
        tabs.pack(fill="both", expand=True)
        local = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(local, text="Local")
        tabs.add(ttk.Frame(tabs, style="Panel.TFrame"), text="My 3D Models")
        tabs.add(ttk.Frame(tabs, style="Panel.TFrame"), text="Textures")
        tabs.add(ttk.Frame(tabs, style="Panel.TFrame"), text="Materials")
        tabs.add(ttk.Frame(tabs, style="Panel.TFrame"), text="Symbols")

        tools = ttk.Frame(local, style="Toolbar.TFrame", padding=(4, 2))
        tools.pack(fill="x")
        for text, tip, command in (
            ("⬆", "Parent folder", self._folder_up),
            ("▦", "Large thumbnails", lambda: self._set_asset_view("thumbnails")),
            ("▤", "Details", lambda: self._set_asset_view("details")),
            ("⟳", "Refresh", lambda: self._refresh_assets(self.current_directory, record_history=False)),
            ("✕", "Remove selected asset from view", self._hide_selected_asset),
        ):
            self._tool_button(tools, text, tip, command)
        ttk.Label(tools, text="Search:").pack(side="left", padx=(12, 4))
        self.search_var = tk.StringVar()
        search = ttk.Entry(tools, textvariable=self.search_var, width=26)
        search.pack(side="left")
        search.bind("<KeyRelease>", lambda _event: self._refresh_assets(self.current_directory))
        self.path_label = ttk.Label(tools, text="", style="Muted.TLabel")
        self.path_label.pack(side="right", padx=5)

        container = ttk.Frame(local, style="Panel.TFrame")
        container.pack(fill="both", expand=True)
        self.asset_canvas = tk.Canvas(container, background=COLORS["panel_alt"], highlightthickness=0, height=180)
        x_scroll = ttk.Scrollbar(container, orient="horizontal", command=self.asset_canvas.xview)
        y_scroll = ttk.Scrollbar(container, orient="vertical", command=self.asset_canvas.yview)
        self.asset_canvas.configure(xscrollcommand=x_scroll.set, yscrollcommand=y_scroll.set)
        self.asset_canvas.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)

    def _create_status_bar(self) -> None:
        bar = ttk.Frame(self, style="Toolbar.TFrame")
        bar.pack(fill="x", side="bottom")
        ttk.Label(bar, textvariable=self.status_text, style="Status.TLabel").pack(side="left", fill="x", expand=True)
        ttk.Label(bar, textvariable=self.render_stats, style="Status.TLabel", width=34).pack(side="left")
        ttk.Label(bar, text="FPS: interactive", style="Status.TLabel", width=15).pack(side="left")
        ttk.Label(bar, text="Renderer: Canvas 3D", style="Status.TLabel", width=20).pack(side="left")

    def _create_folder_icons(self) -> dict[str, tk.PhotoImage]:
        def image() -> tk.PhotoImage:
            return tk.PhotoImage(master=self, width=16, height=16)

        folder = image()
        folder.put("#d59b2d", to=(2, 3, 8, 6))
        folder.put("#efbd4e", to=(1, 5, 15, 14))
        folder.put("#f8d77a", to=(2, 6, 14, 8))

        folder_open = image()
        folder_open.put("#c98b21", to=(2, 3, 8, 6))
        folder_open.put("#e5a838", to=(1, 5, 15, 13))
        folder_open.put("#ffd978", to=(3, 7, 15, 14))

        home = image()
        home.put("#4f86b5", to=(3, 7, 13, 15))
        home.put("#79a9cf", to=(5, 9, 11, 15))
        for offset in range(6):
            home.put("#365f82", to=(2 + offset, 7 - offset, 14 - offset, 8 - offset))

        drive = image()
        drive.put("#74828d", to=(2, 4, 14, 13))
        drive.put("#dce2e6", to=(3, 5, 13, 10))
        drive.put("#82c269", to=(11, 11, 13, 13))

        favorite = image()
        for x0, y0, x1, y1 in (
            (7, 1, 9, 15), (1, 7, 15, 9), (3, 3, 13, 13), (4, 2, 12, 14), (2, 4, 14, 12)
        ):
            favorite.put("#e0ad36", to=(x0, y0, x1, y1))
        return {
            "folder": folder,
            "folder_open": folder_open,
            "home": home,
            "drive": drive,
            "favorite": favorite,
        }

    def _populate_folder_root(self) -> None:
        self.folder_tree.delete(*self.folder_tree.get_children())
        self._folder_nodes.clear()
        self._folder_path_nodes.clear()
        self._folder_node_icons.clear()
        home = Path.home()
        for path in self._favorites:
            if path.is_dir():
                self._insert_folder_node("", path.name, path, "favorite")
        roots = [
            ("Home", home, "home"),
            ("Desktop", home / "Desktop", "folder"),
            ("Documents", home / "Documents", "folder"),
            ("Workspace", Path.cwd(), "folder"),
        ]
        seen: set[Path] = set()
        for label, path, icon in roots:
            normalized = path.resolve()
            if path.is_dir() and normalized not in seen:
                seen.add(normalized)
                node = self._insert_folder_node("", label, normalized, icon, open=normalized == self.current_directory.resolve())
                if normalized == self.current_directory.resolve():
                    self._load_folder_children(node, normalized)
        if os.name == "nt":
            for letter in string.ascii_uppercase:
                path = Path(f"{letter}:\\")
                if path.is_dir() and path.resolve() not in seen:
                    self._insert_folder_node("", f"Local Disk ({letter}:)", path, "drive")

    def _insert_folder_node(
        self,
        parent: str,
        label: str,
        path: Path,
        icon: str = "folder",
        *,
        open: bool = False,
    ) -> str:
        normalized = path.resolve()
        node = self.folder_tree.insert(
            parent,
            "end",
            text=label,
            image=self._folder_icons[icon],
            open=open,
        )
        self._folder_nodes[node] = normalized
        self._folder_path_nodes[normalized] = node
        self._folder_node_icons[node] = icon
        self.folder_tree.insert(node, "end", text="Loading…")
        return node

    def _forget_folder_node(self, node: str) -> None:
        for child in self.folder_tree.get_children(node):
            self._forget_folder_node(child)
        path = self._folder_nodes.pop(node, None)
        self._folder_node_icons.pop(node, None)
        if path is not None and self._folder_path_nodes.get(path) == node:
            self._folder_path_nodes.pop(path, None)

    def _load_folder_children(self, node: str, path: Path) -> None:
        for child in self.folder_tree.get_children(node):
            self._forget_folder_node(child)
            self.folder_tree.delete(child)
        try:
            directories = sorted(
                (item for item in path.iterdir() if item.is_dir() and not item.name.startswith(".")),
                key=lambda item: item.name.casefold(),
            )[:300]
        except (OSError, PermissionError):
            self.folder_tree.insert(node, "end", text="Access unavailable")
            return
        for directory in directories:
            self._insert_folder_node(node, directory.name, directory)

    def _expand_folder(self, _event: tk.Event) -> None:
        node = self.folder_tree.focus()
        path = self._folder_nodes.get(node)
        if path:
            icon = self._folder_node_icons.get(node, "folder")
            if icon == "folder":
                self.folder_tree.item(node, image=self._folder_icons["folder_open"])
            self._load_folder_children(node, path)

    def _collapse_folder(self, _event: tk.Event) -> None:
        node = self.folder_tree.focus()
        if node in self._folder_nodes:
            icon = self._folder_node_icons.get(node, "folder")
            self.folder_tree.item(node, image=self._folder_icons[icon])

    def _folder_selected(self, _event: tk.Event) -> None:
        node = self.folder_tree.focus()
        path = self._folder_nodes.get(node)
        if path and path != self.current_directory:
            self._refresh_assets(path)

    def _folder_activated(self, _event: tk.Event) -> None:
        node = self.folder_tree.focus()
        if node in self._folder_nodes:
            is_open = bool(self.folder_tree.item(node, "open"))
            self.folder_tree.item(node, open=not is_open)
            if not is_open:
                self._load_folder_children(node, self._folder_nodes[node])

    def _folder_up(self) -> None:
        parent = self.current_directory.parent
        if parent != self.current_directory:
            self._refresh_assets(parent)

    def _folder_back(self) -> None:
        if self._folder_history_index > 0:
            self._folder_history_index -= 1
            self._history_navigation = True
            self._refresh_assets(self._folder_history[self._folder_history_index], record_history=False)

    def _folder_forward(self) -> None:
        if self._folder_history_index + 1 < len(self._folder_history):
            self._folder_history_index += 1
            self._history_navigation = True
            self._refresh_assets(self._folder_history[self._folder_history_index], record_history=False)

    def _refresh_folder_view(self) -> None:
        self._populate_folder_root()
        self._refresh_assets(self.current_directory, record_history=False)

    def _create_folder(self) -> None:
        name = simpledialog.askstring("Create Folder", "Folder name", parent=self)
        if not name:
            return
        if Path(name).name != name or name in {".", ".."}:
            messagebox.showerror("Create Folder", "Enter a simple folder name without path separators.", parent=self)
            return
        target = self.current_directory / name
        try:
            target.mkdir()
        except OSError as exc:
            messagebox.showerror("Create Folder", str(exc), parent=self)
            return
        self._refresh_folder_view()
        self.status_text.set(f"Created folder: {target}")

    def _refresh_assets(self, directory: Path, *, record_history: bool = True) -> None:
        if not directory.is_dir():
            return
        self._asset_generation += 1
        generation = self._asset_generation
        self._thumbnail_photos.clear()
        directory = directory.resolve()
        self.current_directory = directory
        if record_history and not self._history_navigation:
            if self._folder_history[self._folder_history_index] != directory:
                self._folder_history = self._folder_history[: self._folder_history_index + 1]
                self._folder_history.append(directory)
                self._folder_history_index = len(self._folder_history) - 1
        self._history_navigation = False
        self.path_label.configure(text=str(directory))
        self.asset_canvas.delete("all")
        self._selected_asset = None
        query = self.search_var.get().lower().strip() if hasattr(self, "search_var") else ""
        try:
            files = [
                item
                for item in directory.iterdir()
                if item.is_file()
                and any(item.name.lower().endswith(extension) for extension in self.asset_extensions)
                and query in item.name.lower()
                and item.resolve() not in self._hidden_assets
            ]
            files.sort(key=lambda item: item.name.lower())
        except (OSError, PermissionError):
            files = []
        visible = files[:250]
        if self._asset_view_mode == "details":
            width = max(self.asset_canvas.winfo_width(), 720)
            for index, path in enumerate(visible):
                self._draw_asset_detail(path, 5, 5 + index * 28, width - 14, 25)
            self.asset_canvas.configure(scrollregion=(0, 0, width, max(40, len(visible) * 28 + 10)))
        else:
            card_w, card_h, margin = 116, 132, 10
            for index, path in enumerate(visible):
                x = margin + index * card_w
                self._draw_asset_card(path, x, 8, card_w - 8, card_h - 10, generation)
            total_w = max(self.asset_canvas.winfo_width(), margin * 2 + len(visible) * card_w)
            self.asset_canvas.configure(scrollregion=(0, 0, total_w, card_h + 8))
        node = self._folder_path_nodes.get(directory)
        if node and self.folder_tree.exists(node):
            self.folder_tree.selection_set(node)
            self.folder_tree.see(node)
        self.status_text.set(f"{len(files)} assets in {directory}")

    def _draw_asset_card(self, path: Path, x: int, y: int, width: int, height: int, generation: int) -> None:
        tag = f"asset_{abs(hash(path))}"
        artwork_tag = f"{tag}_artwork"
        self.asset_canvas.create_rectangle(x, y, x + width, y + height, fill="#d8d9da", outline="#9a9c9e", tags=(tag, "asset_card"))
        self.asset_canvas.create_rectangle(x + 7, y + 7, x + width - 7, y + 88, fill="#30363a", outline="#889097", tags=(tag,))
        extension = path.suffix.lower()
        if extension in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".tga", ".exr", ".webp"}:
            self.asset_canvas.create_rectangle(x + 23, y + 24, x + width - 23, y + 72, fill="#7d9eab", outline="#b7d5dc", tags=(tag, artwork_tag))
            self.asset_canvas.create_polygon(x + 28, y + 67, x + 47, y + 46, x + 60, y + 61, x + 74, y + 39, x + width - 28, y + 67, fill="#a9c48a", tags=(tag, artwork_tag))
        else:
            color = "#73a997" if extension in {".step", ".stp", ".iges", ".igs"} else "#a9b3bc"
            self.asset_canvas.create_polygon(x + 27, y + 59, x + 52, y + 23, x + 82, y + 48, x + 55, y + 77, fill=color, outline="#e2e7e9", tags=(tag, artwork_tag))
            self.asset_canvas.create_line(x + 52, y + 23, x + 54, y + 59, x + 82, y + 48, fill="#50626b", tags=(tag, artwork_tag))
            self.asset_canvas.create_text(x + 14, y + 14, text=extension[1:].upper(), anchor="nw", fill="#d7e400", font=("Segoe UI", 7, "bold"), tags=(tag, artwork_tag))
        name = path.name if len(path.name) <= 18 else path.name[:15] + "…"
        self.asset_canvas.create_text(x + width / 2, y + 102, text=name, width=width - 10, anchor="n", justify="center", fill="#20272c", font=("Segoe UI", 8), tags=(tag,))
        self.asset_canvas.tag_bind(tag, "<Double-Button-1>", lambda _event, item=path: self._open_path(item))
        self.asset_canvas.tag_bind(tag, "<Button-1>", lambda _event, item=path: self._asset_selected(item))
        self._request_thumbnail(path, generation, tag, x + 8, y + 8, *THUMBNAIL_SIZE)

    def _request_thumbnail(
        self,
        path: Path,
        generation: int,
        tag: str,
        x: int,
        y: int,
        width: int,
        height: int,
    ) -> None:
        try:
            key = self._thumbnail_cache.key(path, (width, height))
        except OSError:
            return
        subscriber = (generation, path, tag, x, y, width, height)
        self._thumbnail_subscribers.setdefault(key, []).append(subscriber)
        cached = self._thumbnail_memory.get(key)
        if cached is not None:
            self._apply_thumbnail(cached, subscriber)
            self._thumbnail_subscribers[key].remove(subscriber)
            if not self._thumbnail_subscribers[key]:
                self._thumbnail_subscribers.pop(key, None)
            return
        if key in self._thumbnail_pending:
            return
        try:
            file_size = path.stat().st_size
        except OSError:
            self._thumbnail_subscribers.pop(key, None)
            return
        if not thumbnail_generation_allowed(path, file_size):
            # A valid cache entry is always cheap to use, even when regenerating it would not be.
            preview = self._thumbnail_cache.load(key)
            subscribers = self._thumbnail_subscribers.pop(key, [])
            if preview is not None:
                self._thumbnail_memory[key] = preview
                for item in subscribers:
                    self._apply_thumbnail(preview, item)
            else:
                for item in subscribers:
                    self._apply_thumbnail_limit(item, file_size, thumbnail_file_limit(path))
            return
        self._thumbnail_pending.add(key)
        job = (key, path, (width, height))
        jobs = self._image_thumbnail_jobs if path.suffix.lower() in IMAGE_EXTENSIONS else self._model_thumbnail_jobs
        jobs.put(job)

    def _thumbnail_worker(
        self,
        jobs: Queue[tuple[str, Path, tuple[int, int]]],
        image_file: bool,
    ) -> None:
        while True:
            key, path, size = jobs.get()
            try:
                preview = self._thumbnail_cache.load(key)
                if preview is None:
                    if image_file:
                        preview = render_image_thumbnail(path, size)
                    else:
                        preview = render_model_thumbnail(self.registry.read(path), size)
                    self._thumbnail_cache.store(key, preview)
                error = None
            except Exception as exc:
                preview = None
                error = exc
            self._thumbnail_results.put((key, preview, error))
            jobs.task_done()

    def _poll_thumbnail_results(self) -> None:
        while True:
            try:
                key, preview, _error = self._thumbnail_results.get_nowait()
            except Empty:
                break
            self._thumbnail_pending.discard(key)
            subscribers = self._thumbnail_subscribers.pop(key, [])
            if preview is not None:
                self._thumbnail_memory[key] = preview
                if len(self._thumbnail_memory) > 512:
                    self._thumbnail_memory.pop(next(iter(self._thumbnail_memory)))
                for subscriber in subscribers:
                    self._apply_thumbnail(preview, subscriber)
            elif isinstance(_error, ThumbnailLimitExceeded):
                for subscriber in subscribers:
                    try:
                        file_size = subscriber[1].stat().st_size
                    except OSError:
                        file_size = 0
                    self._apply_thumbnail_limit(
                        subscriber,
                        file_size,
                        thumbnail_file_limit(subscriber[1]),
                        str(_error),
                    )
            self._thumbnail_results.task_done()
        if not self._closing:
            self.after(60, self._poll_thumbnail_results)

    def _apply_thumbnail(
        self,
        preview: Image.Image,
        subscriber: tuple[int, Path, str, int, int, int, int],
    ) -> None:
        generation, path, tag, x, y, width, height = subscriber
        if generation != self._asset_generation or self._asset_view_mode != "thumbnails":
            return
        if not self.asset_canvas.find_withtag(tag):
            return
        photo = ImageTk.PhotoImage(preview, master=self)
        self._thumbnail_photos[(generation, path)] = photo
        self.asset_canvas.delete(f"{tag}_artwork")
        self.asset_canvas.create_image(
            x + width / 2,
            y + height / 2,
            image=photo,
            anchor="center",
            tags=(tag, "asset_preview"),
        )
        extension = path.suffix.lstrip(".").upper() or "FILE"
        badge_width = max(24, len(extension) * 7 + 8)
        self.asset_canvas.create_rectangle(
            x + 3,
            y + 3,
            x + 3 + badge_width,
            y + 18,
            fill="#263037",
            outline="",
            tags=(tag,),
        )
        self.asset_canvas.create_text(
            x + 7,
            y + 10,
            text=extension,
            anchor="w",
            fill="#d7e400",
            font=("Segoe UI", 7, "bold"),
            tags=(tag,),
        )

    def _apply_thumbnail_limit(
        self,
        subscriber: tuple[int, Path, str, int, int, int, int],
        file_size: int,
        limit: int,
        reason: str | None = None,
    ) -> None:
        generation, _path, tag, x, y, width, height = subscriber
        if generation != self._asset_generation or self._asset_view_mode != "thumbnails":
            return
        if not self.asset_canvas.find_withtag(tag):
            return
        self.asset_canvas.delete(f"{tag}_artwork")
        self.asset_canvas.create_rectangle(
            x,
            y,
            x + width,
            y + height,
            fill="#343b40",
            outline="#68747c",
            tags=(tag, "thumbnail_limited"),
        )
        size_mb = file_size / (1024 * 1024)
        limit_mb = limit // (1024 * 1024)
        self.asset_canvas.create_text(
            x + width / 2,
            y + height / 2 - 8,
            text="PREVIEW SKIPPED",
            fill="#d7e400",
            font=("Segoe UI", 7, "bold"),
            tags=(tag, "thumbnail_limited"),
        )
        detail = reason or (f"{size_mb:.0f} MB · limit {limit_mb} MB" if file_size else "Preview limit exceeded")
        self.asset_canvas.create_text(
            x + width / 2,
            y + height / 2 + 9,
            text=detail,
            width=width - 6,
            justify="center",
            fill="#b8c1c7",
            font=("Segoe UI", 7),
            tags=(tag, "thumbnail_limited"),
        )

    def _close_app(self) -> None:
        self._closing = True
        self.destroy()
        if os.name == "nt":
            for handle in self._windows_icon_handles:
                ctypes.windll.user32.DestroyIcon(handle)
            self._windows_icon_handles.clear()

    def _draw_asset_detail(self, path: Path, x: int, y: int, width: int, height: int) -> None:
        tag = f"asset_{abs(hash(path))}"
        self.asset_canvas.create_rectangle(
            x,
            y,
            x + width,
            y + height,
            fill="#d8d9da" if (y // height) % 2 else "#cfd1d2",
            outline="#a6a8aa",
            tags=(tag, "asset_card"),
        )
        extension = path.suffix.lstrip(".").upper()
        self.asset_canvas.create_text(x + 8, y + height / 2, text=extension, anchor="w", fill=COLORS["accent"], font=("Segoe UI", 8, "bold"), tags=(tag,))
        self.asset_canvas.create_text(x + 68, y + height / 2, text=path.name, anchor="w", fill=COLORS["text"], font=("Segoe UI", 8), tags=(tag,))
        self.asset_canvas.create_text(x + width - 12, y + height / 2, text=f"{path.stat().st_size:,} bytes", anchor="e", fill=COLORS["muted"], font=("Segoe UI", 8), tags=(tag,))
        self.asset_canvas.tag_bind(tag, "<Double-Button-1>", lambda _event, item=path: self._open_path(item))
        self.asset_canvas.tag_bind(tag, "<Button-1>", lambda _event, item=path: self._asset_selected(item))

    def _asset_selected(self, path: Path) -> None:
        self._selected_asset = path
        for item in self.asset_canvas.find_withtag("asset_card"):
            self.asset_canvas.itemconfigure(item, outline="#9a9c9e", width=1)
        tag = f"asset_{abs(hash(path))}"
        for item in self.asset_canvas.find_withtag(tag):
            if "asset_card" in self.asset_canvas.gettags(item):
                self.asset_canvas.itemconfigure(item, outline=COLORS["accent"], width=2)
        self.status_text.set(f"Selected: {path.name}  •  {path.stat().st_size:,} bytes")

    def _set_asset_view(self, mode: str) -> None:
        self._asset_view_mode = mode
        self._refresh_assets(self.current_directory, record_history=False)
        self.status_text.set("Asset view: details" if mode == "details" else "Asset view: large thumbnails")

    def _hide_selected_asset(self) -> None:
        if self._selected_asset is None:
            self.status_text.set("Select an asset to remove it from the current view")
            return
        self._hidden_assets.add(self._selected_asset.resolve())
        self._refresh_assets(self.current_directory, record_history=False)

    def _populate_scene_tree(self) -> None:
        self.scene_tree.delete(*self.scene_tree.get_children())
        self._scene_node_items.clear()
        root = self.scene_tree.insert("", "end", iid="scene", text=f"▾  {self.document.name}", open=True)
        self._scene_node_items[root] = self.document.root
        self._insert_scene_children(root, self.document.root.children)

    def _insert_scene_children(self, parent: str, nodes: list[SceneNode]) -> None:
        icons = {"Mesh": "◆", "Camera": "▣", "Light": "☀", "Group": "▰", "Scene": "▦"}
        for node in nodes:
            iid = f"mesh:{node.mesh_index}" if node.mesh_index is not None else f"node:{parent}:{len(self.scene_tree.get_children(parent))}"
            suffix = "" if node.visible else "  [hidden]"
            tree_node = self.scene_tree.insert(
                parent,
                "end",
                iid=iid,
                text=f"{icons.get(node.kind, '•')}  {node.name}{suffix}",
                open=True,
            )
            self._scene_node_items[tree_node] = node
            self._insert_scene_children(tree_node, node.children)

    def _scene_selected(self, _event: tk.Event) -> None:
        selection = self.scene_tree.selection()
        if not selection:
            return
        iid = selection[-1]
        if iid.startswith("mesh:"):
            self._select_mesh(int(iid.split(":", 1)[1]), from_tree=False)
        elif iid == "scene":
            self._show_document_properties()
        else:
            node = self._scene_node_items.get(iid)
            if node is not None:
                self._show_node_properties(node)

    def _select_mesh(self, index: int, from_tree: bool = True) -> None:
        if not 0 <= index < len(self.document.meshes):
            return
        self.selected_mesh_index = index
        mesh = self.document.meshes[index]
        self.selection_text.set(mesh.name)
        self.property_title.configure(text=mesh.name)
        self.property_kind.configure(text="Polygon Mesh")
        self.viewport.select_mesh(index)
        if from_tree and self.scene_tree.exists(f"mesh:{index}"):
            self.scene_tree.selection_set(f"mesh:{index}")
            self.scene_tree.see(f"mesh:{index}")
        self._show_mesh_properties(mesh)
        self.status_text.set(f"Selected {mesh.name} — {len(mesh.vertices):,} vertices, {mesh.triangle_count:,} triangles")

    def _show_mesh_properties(self, mesh: Mesh) -> None:
        self.property_tree.delete(*self.property_tree.get_children())
        geometry = self.property_tree.insert("", "end", text="Geometry", values=(""), open=True)
        self.property_tree.insert(geometry, "end", text="Vertices", values=(f"{len(mesh.vertices):,}",))
        self.property_tree.insert(geometry, "end", text="Faces", values=(f"{len(mesh.faces):,}",))
        self.property_tree.insert(geometry, "end", text="Triangles", values=(f"{mesh.triangle_count:,}",))
        self.property_tree.insert(geometry, "end", text="UV channels", values=("1" if mesh.uvs else "0",))
        transform = self.property_tree.insert("", "end", text="Transform", values=(""), open=True)
        t, r, s = mesh.transform.translation, mesh.transform.rotation, mesh.transform.scale
        self.property_tree.insert(transform, "end", text="Position", values=(f"{t.x:.3f}, {t.y:.3f}, {t.z:.3f}",))
        self.property_tree.insert(transform, "end", text="Rotation", values=(f"{r.x:.1f}°, {r.y:.1f}°, {r.z:.1f}°",))
        self.property_tree.insert(transform, "end", text="Scale", values=(f"{s.x:.3f}, {s.y:.3f}, {s.z:.3f}",))
        material = self.property_tree.insert("", "end", text="Material", values=(""), open=True)
        material_index = mesh.face_materials[0] if mesh.face_materials else 0
        name = self.document.materials[material_index].name if self.document.materials and material_index < len(self.document.materials) else "Default"
        self.property_tree.insert(material, "end", text="Assigned", values=(name,))

    def _show_document_properties(self) -> None:
        self.property_title.configure(text=self.document.name)
        self.property_kind.configure(text="Scene Document")
        self.property_tree.delete(*self.property_tree.get_children())
        values = (
            ("Meshes", len(self.document.meshes)), ("Materials", len(self.document.materials)),
            ("Vertices", f"{self.document.vertex_count:,}"), ("Triangles", f"{self.document.triangle_count:,}"),
        )
        for key, value in values:
            self.property_tree.insert("", "end", text=key, values=(value,))

    def _show_node_properties(self, node: SceneNode) -> None:
        self.property_title.configure(text=node.name)
        self.property_kind.configure(text=node.kind)
        self.property_tree.delete(*self.property_tree.get_children())
        self.property_tree.insert("", "end", text="Type", values=(node.kind,))
        self.property_tree.insert("", "end", text="Visible", values=("Yes" if node.visible else "No",))
        for key, value in node.metadata.items():
            self.property_tree.insert("", "end", text=key, values=(value,))

    def _populate_materials(self) -> None:
        for child in self.material_list.winfo_children():
            child.destroy()
        for index, material in enumerate(self.document.materials):
            row = ttk.Frame(self.material_list, style="Panel.TFrame", padding=(6, 5))
            row.pack(fill="x")
            swatch = tk.Canvas(row, width=30, height=24, highlightthickness=1, highlightbackground=COLORS["border"])
            swatch.configure(background="#{:02x}{:02x}{:02x}".format(*material.diffuse))
            swatch.pack(side="left")
            ttk.Label(row, text=material.name, style="Panel.TLabel").pack(side="left", padx=7)
            ttk.Label(row, text=f"M {material.metallic:.2f}  R {material.roughness:.2f}", style="Muted.TLabel").pack(side="right")
            if index < len(self.document.materials) - 1:
                ttk.Separator(self.material_list).pack(fill="x")

    def _populate_metadata(self) -> None:
        self.metadata_tree.delete(*self.metadata_tree.get_children())
        for key, value in self.document.metadata.items():
            self.metadata_tree.insert("", "end", text=key, values=(value,))

    def open_asset(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Open 3D Asset", filetypes=self.registry.open_patterns)
        if path:
            self._open_path(Path(path))

    def _open_path(self, path: Path) -> None:
        self._load_generation += 1
        generation = self._load_generation
        self.status_text.set(f"Loading {path.name}…")

        def load() -> None:
            try:
                document = self.registry.read(path)
                render_data = Viewport3D.prepare_mesh_data(document)
                error = None
            except Exception as exc:
                document = None
                render_data = None
                error = exc
            self.after(0, lambda: self._finish_open(generation, path, document, render_data, error))

        threading.Thread(target=load, name="asset-loader", daemon=True).start()

    def _finish_open(
        self,
        generation: int,
        path: Path,
        document: SceneDocument | None,
        render_data: list[MeshRenderData] | None,
        error: Exception | None,
    ) -> None:
        if generation != self._load_generation:
            return
        if error is not None:
            messagebox.showerror("Unable to open asset", str(error), parent=self)
            self.status_text.set("Ready")
            return
        if document is None:
            return
        self.document = document
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.viewport.set_document(document, render_data)
        self.title(f"{APP_NAME} — {document.name}")
        self._populate_scene_tree()
        self._populate_materials()
        self._populate_metadata()
        if document.meshes:
            self._select_mesh(0)
        else:
            self._show_document_properties()
        self.render_stats.set(f"{document.vertex_count:,} verts  •  {document.triangle_count:,} tris")
        self.status_text.set(f"Loaded {path.name}")

    def choose_folder(self) -> None:
        selected = filedialog.askdirectory(parent=self, initialdir=self.current_directory)
        if selected:
            self._refresh_assets(Path(selected))

    def export_asset(self) -> None:
        if not self.document.meshes:
            messagebox.showinfo("Export / Convert", "Open an asset before exporting.", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Export / Convert Asset", defaultextension=".obj",
            filetypes=self.registry.save_patterns,
            initialfile=f"{self.document.name.replace(' ', '_')}.obj",
        )
        if not path:
            return
        target = Path(path)
        try:
            self.registry.write(self.document, target)
            validated = self.registry.read(target) if self.registry.can_read(target) else None
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc), parent=self)
            return
        if validated is not None:
            summary = f"Wrote and validated:\n{target}\n\n{validated.vertex_count:,} vertices\n{validated.triangle_count:,} triangles"
            self.status_text.set(f"Exported and validated {target.name} — {validated.triangle_count:,} triangles")
        else:
            summary = f"Wrote:\n{target}\n\n{self.document.vertex_count:,} vertices\n{self.document.triangle_count:,} triangles"
            self.status_text.set(f"Exported {target.name} — {self.document.triangle_count:,} triangles")
        messagebox.showinfo("Export complete", summary, parent=self)

    def open_batch(self) -> None:
        BatchConversionDialog(self, self.registry, self.current_directory)

    def viewport_fit(self) -> None:
        if hasattr(self, "viewport"):
            self.viewport.fit()

    def _selected_mesh(self) -> Mesh | None:
        if 0 <= self.selected_mesh_index < len(self.document.meshes):
            return self.document.meshes[self.selected_mesh_index]
        return None

    def _push_undo(self, action: str) -> None:
        self._undo_stack.append((action, deepcopy(self.document)))
        del self._undo_stack[:-12]
        self._redo_stack.clear()

    def _restore_document(self, document: SceneDocument) -> None:
        self.document = document
        self.selected_mesh_index = min(self.selected_mesh_index, max(0, len(document.meshes) - 1))
        self._refresh_document_view()
        self.title(f"{APP_NAME} — {document.name}")

    def _refresh_document_view(self) -> None:
        selected = min(self.selected_mesh_index, max(0, len(self.document.meshes) - 1))
        self.viewport.set_document(self.document)
        stack = list(self.document.root.children)
        while stack:
            node = stack.pop()
            if node.mesh_index is not None and not node.visible:
                self.viewport.set_mesh_visible(node.mesh_index, False)
            stack.extend(node.children)
        self._populate_scene_tree()
        self._populate_materials()
        self._populate_metadata()
        self.render_stats.set(f"{self.document.vertex_count:,} verts  •  {self.document.triangle_count:,} tris")
        if self.document.meshes:
            self._select_mesh(selected)
        else:
            self.selection_text.set("No selection")
            self._show_document_properties()

    def undo(self) -> None:
        if not self._undo_stack:
            self.status_text.set("Nothing to undo")
            return
        action, snapshot = self._undo_stack.pop()
        self._redo_stack.append((action, deepcopy(self.document)))
        self._restore_document(snapshot)
        self.status_text.set(f"Undo: {action}")

    def redo(self) -> None:
        if not self._redo_stack:
            self.status_text.set("Nothing to redo")
            return
        action, snapshot = self._redo_stack.pop()
        self._undo_stack.append((action, deepcopy(self.document)))
        self._restore_document(snapshot)
        self.status_text.set(f"Redo: {action}")

    def activate_selection_tool(self) -> None:
        self._active_tool = "Select"
        self.scene_tree.focus_set()
        self.status_text.set("Selection tool active — choose objects in the Scene panel")

    def _ask_vector(
        self,
        title: str,
        labels: tuple[str, str, str],
        initial: tuple[float, float, float],
    ) -> tuple[float, float, float] | None:
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)
        values = [tk.StringVar(value=f"{value:g}") for value in initial]
        result: list[tuple[float, float, float]] = []
        body = ttk.Frame(dialog, padding=12, style="Panel.TFrame")
        body.pack(fill="both", expand=True)
        for row, (label, value) in enumerate(zip(labels, values)):
            ttk.Label(body, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 8), pady=4)
            ttk.Entry(body, textvariable=value, width=16).grid(row=row, column=1, pady=4)

        def apply() -> None:
            try:
                result.append(tuple(float(value.get()) for value in values))  # type: ignore[arg-type]
            except ValueError:
                messagebox.showerror(title, "All three values must be numeric.", parent=dialog)
                return
            dialog.destroy()

        buttons = ttk.Frame(body, style="Panel.TFrame")
        buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left", padx=4)
        ttk.Button(buttons, text="Apply", style="Accent.TButton", command=apply).pack(side="left")
        dialog.bind("<Return>", lambda _event: apply())
        dialog.wait_window()
        return result[0] if result else None

    def move_selected(self) -> None:
        mesh = self._selected_mesh()
        if mesh is None:
            self.status_text.set("Open an asset and select a mesh before moving")
            return
        delta = self._ask_vector("Move Geometry", ("X offset", "Y offset", "Z offset"), (0.0, 0.0, 0.0))
        if delta is None:
            return
        self._push_undo("Move geometry")
        mesh.transform.translation = mesh.transform.translation + Vec3(*delta)
        self._refresh_document_view()
        self.status_text.set(f"Moved {mesh.name} by {delta[0]:g}, {delta[1]:g}, {delta[2]:g}")

    def rotate_selected(self) -> None:
        mesh = self._selected_mesh()
        if mesh is None:
            self.status_text.set("Open an asset and select a mesh before rotating")
            return
        angles = self._ask_vector("Rotate Geometry", ("X degrees", "Y degrees", "Z degrees"), (0.0, 0.0, 0.0))
        if angles is None:
            return
        rx, ry, rz = (radians(value) for value in angles)

        def rotate(value: Vec3) -> Vec3:
            x, y, z = value.x, value.y, value.z
            y, z = y * cos(rx) - z * sin(rx), y * sin(rx) + z * cos(rx)
            x, z = x * cos(ry) + z * sin(ry), -x * sin(ry) + z * cos(ry)
            x, y = x * cos(rz) - y * sin(rz), x * sin(rz) + y * cos(rz)
            return Vec3(x, y, z)

        self._push_undo("Rotate geometry")
        mesh.vertices = [rotate(vertex) for vertex in mesh.vertices]
        mesh.normals = [rotate(normal).normalized() for normal in mesh.normals]
        mesh.metadata["Last applied rotation"] = f"{angles[0]:g}, {angles[1]:g}, {angles[2]:g} degrees"
        self._refresh_document_view()
        self.status_text.set(f"Rotated {mesh.name}")

    def select_all_meshes(self) -> None:
        items = [f"mesh:{index}" for index in range(len(self.document.meshes)) if self.scene_tree.exists(f"mesh:{index}")]
        if not items:
            self.status_text.set("No meshes to select")
            return
        self.scene_tree.selection_set(items)
        self._select_mesh(len(items) - 1, from_tree=False)
        self.selection_text.set(f"{len(items)} meshes selected")

    def invert_mesh_selection(self) -> None:
        current = set(self.scene_tree.selection())
        items = [f"mesh:{index}" for index in range(len(self.document.meshes)) if self.scene_tree.exists(f"mesh:{index}")]
        inverted = [item for item in items if item not in current]
        self.scene_tree.selection_set(inverted)
        if inverted:
            self._select_mesh(int(inverted[-1].split(":", 1)[1]), from_tree=False)
        self.selection_text.set(f"{len(inverted)} meshes selected" if inverted else "No selection")

    def _toggle_display(self, label: str, toggle: Callable[[], bool]) -> None:
        enabled = toggle()
        self.status_text.set(f"{label}: {'on' if enabled else 'off'}")

    def _workspace_changed(self, _event: tk.Event | None = None) -> None:
        workspace = self.workspace_var.get()
        if workspace == "CAD Translation":
            self.viewport.set_view("Quad")
            if not self.viewport.show_bounds:
                self.viewport.toggle_bounds()
        elif workspace == "Material Authoring":
            self.viewport.set_view("Perspective")
            self.viewport.set_render_mode("Textured")
        elif workspace == "Batch Processing":
            self.open_batch()
        else:
            self.viewport.set_view("Perspective")
            self.viewport.set_render_mode("Shaded")
        self.status_text.set(f"Workspace: {workspace}")

    def create_scene_node(self, kind: str) -> None:
        default_names = {
            "Group": "New Group",
            "Camera": "New Camera",
            "Light": "Directional Light",
            "Annotation": "Annotation",
        }
        name = simpledialog.askstring(f"Create {kind}", "Name", initialvalue=default_names.get(kind, kind), parent=self)
        if not name:
            return
        metadata: dict[str, str] = {}
        if kind == "Annotation":
            text = simpledialog.askstring("Annotation", "Annotation text", parent=self)
            if text is None:
                return
            metadata["Text"] = text
        self._push_undo(f"Create {kind.lower()}")
        self.document.root.children.append(SceneNode(name, kind, metadata=metadata))
        self._populate_scene_tree()
        self.status_text.set(f"Created {kind.lower()}: {name}")

    def delete_selected_scene_items(self) -> None:
        selected = [item for item in self.scene_tree.selection() if item != "scene"]
        if not selected:
            self.status_text.set("Select scene items to delete")
            return
        selected_nodes = {
            id(self._scene_node_items[item])
            for item in selected
            if item in self._scene_node_items
        }
        removed_meshes: set[int] = set()

        def gather(node: SceneNode) -> None:
            if node.mesh_index is not None:
                removed_meshes.add(node.mesh_index)
            for child in node.children:
                gather(child)

        for item in selected:
            node = self._scene_node_items.get(item)
            if node is not None:
                gather(node)
        self._push_undo("Delete scene items")
        for index in sorted(removed_meshes, reverse=True):
            if 0 <= index < len(self.document.meshes):
                self.document.meshes.pop(index)

        def prune(nodes: list[SceneNode]) -> list[SceneNode]:
            result: list[SceneNode] = []
            for node in nodes:
                if id(node) in selected_nodes or (
                    node.mesh_index is not None and node.mesh_index in removed_meshes
                ):
                    continue
                if node.mesh_index is not None:
                    node.mesh_index -= sum(index < node.mesh_index for index in removed_meshes)
                node.children = prune(node.children)
                result.append(node)
            return result

        self.document.root.children = prune(self.document.root.children)
        self.selected_mesh_index = 0
        self._refresh_document_view()
        self.status_text.set(f"Deleted {len(selected)} scene item(s)")

    def toggle_selected_visibility(self) -> None:
        selected = [item for item in self.scene_tree.selection() if item in self._scene_node_items and item != "scene"]
        if not selected:
            self.status_text.set("Select a scene item to show or hide")
            return
        self._push_undo("Toggle visibility")
        for item in selected:
            node = self._scene_node_items[item]
            node.visible = not node.visible
            if node.mesh_index is not None:
                self.viewport.set_mesh_visible(node.mesh_index, node.visible)
        self._populate_scene_tree()
        self.status_text.set(f"Toggled visibility for {len(selected)} item(s)")

    def find_scene_item(self) -> None:
        query = simpledialog.askstring("Find Scene Item", "Name contains", parent=self)
        if not query:
            return
        query = query.casefold()

        def walk(parent: str = "") -> str | None:
            for item in self.scene_tree.get_children(parent):
                if query in self.scene_tree.item(item, "text").casefold():
                    return item
                found = walk(item)
                if found:
                    return found
            return None

        found = walk()
        if found:
            self.scene_tree.selection_set(found)
            self.scene_tree.focus(found)
            self.scene_tree.see(found)
            self._scene_selected(tk.Event())
        else:
            self.status_text.set(f"No scene item contains “{query}”")

    def create_material(self) -> None:
        name = simpledialog.askstring("New Material", "Material name", initialvalue="New Material", parent=self)
        if not name:
            return
        rgb, _hex = colorchooser.askcolor(color="#a6b1b8", title="Material Color", parent=self)
        if rgb is None:
            return
        self._push_undo("Create material")
        self.document.materials.append(Material(name, tuple(int(channel) for channel in rgb)))
        self._populate_materials()
        self.status_text.set(f"Created material: {name}")

    def assign_material(self) -> None:
        mesh = self._selected_mesh()
        if mesh is None or not self.document.materials:
            self.status_text.set("Select a mesh and create or load a material first")
            return
        choices = "\n".join(f"{index + 1}. {material.name}" for index, material in enumerate(self.document.materials))
        selection = simpledialog.askinteger(
            "Assign Material",
            f"Material number:\n\n{choices}",
            minvalue=1,
            maxvalue=len(self.document.materials),
            parent=self,
        )
        if selection is None:
            return
        self._push_undo("Assign material")
        material_index = selection - 1
        mesh.face_materials = [material_index] * len(mesh.faces)
        self._refresh_document_view()
        self.status_text.set(f"Assigned {self.document.materials[material_index].name} to {mesh.name}")

    def add_current_folder_favorite(self) -> None:
        directory = self.current_directory.resolve()
        if directory not in self._favorites:
            self._favorites.append(directory)
            self._populate_folder_root()
            self.status_text.set(f"Added favorite: {directory}")
        else:
            self.status_text.set("Current folder is already a favorite")

    def manage_favorites(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Manage Favorites")
        dialog.geometry("540x300")
        dialog.transient(self)
        body = ttk.Frame(dialog, padding=10, style="Panel.TFrame")
        body.pack(fill="both", expand=True)
        listing = tk.Listbox(body, font=("Segoe UI", 9))
        listing.pack(fill="both", expand=True)
        for path in self._favorites:
            listing.insert("end", str(path))

        def remove() -> None:
            selection = listing.curselection()
            if not selection:
                return
            index = selection[0]
            self._favorites.pop(index)
            listing.delete(index)
            self._populate_folder_root()

        ttk.Button(body, text="Remove Selected", command=remove).pack(anchor="e", pady=(8, 0))

    def capture_viewport(self) -> None:
        if not self.document.meshes:
            messagebox.showinfo("Capture Viewport", "Open an asset before capturing the viewport.", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Capture Viewport",
            defaultextension=".ppm",
            filetypes=(("Portable Pixmap", "*.ppm"),),
        )
        if not path:
            return
        try:
            self.viewport.capture_ppm(path)
        except Exception as exc:
            messagebox.showerror("Capture Viewport", str(exc), parent=self)
            return
        self.status_text.set(f"Captured viewport: {path}")

    def render_preview(self) -> None:
        if not self.document.meshes:
            messagebox.showinfo("Ray-Traced View", "Open an asset before starting a ray-traced render.", parent=self)
            return
        RayTraceWindow(self, self.document, self.viewport.visible_render_data(), self.viewport)
        self.status_text.set("Opened ray-traced view")

    def show_keyboard_reference(self) -> None:
        messagebox.showinfo(
            "Keyboard Reference",
            "Ctrl+O   Open asset\n"
            "Ctrl+S   Export / convert\n"
            "Ctrl+Z   Undo\n"
            "Ctrl+Y   Redo\n"
            "Ctrl+A   Select all meshes\n"
            "Delete   Delete selected scene items\n"
            "F        Frame all\n"
            "F5       Refresh current folder\n"
            "F12      Open ray-traced view\n\n"
            "Viewport: LMB orbit, MMB pan, wheel zoom, RMB reset",
            parent=self,
        )

    def recalculate_selected_normals(self) -> None:
        mesh = self._selected_mesh()
        if mesh:
            self._push_undo("Recalculate normals")
            process_mesh(mesh, MeshProcessOptions(recalculate_normals=True))
            self._refresh_document_view()
            self._show_mesh_properties(mesh)
            self.status_text.set(f"Recalculated {len(mesh.normals):,} vertex normals for {mesh.name}")

    def scale_selected(self) -> None:
        mesh = self._selected_mesh()
        if not mesh:
            return
        factor = simpledialog.askfloat("Scale Geometry", "Uniform scale factor", initialvalue=1.0, minvalue=0.0001, parent=self)
        if factor is not None:
            self._push_undo("Scale geometry")
            process_mesh(mesh, MeshProcessOptions(scale=factor))
            self._refresh_document_view()
            self._show_mesh_properties(mesh)
            self.status_text.set(f"Scaled {mesh.name} by {factor:g}")

    def reduce_selected(self) -> None:
        mesh = self._selected_mesh()
        if not mesh:
            return
        percent = simpledialog.askfloat("Polygon Reduction", "Reduction percentage (preview decimator)", initialvalue=25.0, minvalue=0, maxvalue=95, parent=self)
        if percent is not None:
            before = mesh.triangle_count
            self._push_undo("Polygon reduction")
            process_mesh(mesh, MeshProcessOptions(reduction_percent=percent, recalculate_normals=True))
            self._refresh_document_view()
            self._show_mesh_properties(mesh)
            self.status_text.set(f"Reduced {mesh.name}: {before:,} → {mesh.triangle_count:,} triangles")

    def convert_selected_axes(self) -> None:
        mesh = self._selected_mesh()
        if not mesh:
            return
        dialog = tk.Toplevel(self)
        dialog.title("Axis Orientation")
        dialog.geometry("340x160")
        dialog.transient(self)
        dialog.grab_set()
        value = tk.StringVar(value="Y-up to Z-up")
        ttk.Label(dialog, text="Coordinate system conversion", font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=12, pady=(12, 6))
        ttk.Combobox(dialog, textvariable=value, state="readonly", values=("Y-up to Z-up", "Z-up to Y-up", "Flip handedness"), width=28).pack(anchor="w", padx=12)

        def apply() -> None:
            self._push_undo("Axis conversion")
            process_mesh(mesh, MeshProcessOptions(axis_conversion=value.get(), recalculate_normals=True))
            self._refresh_document_view()
            self.status_text.set(f"Applied {value.get()} to {mesh.name}")
            dialog.destroy()

        ttk.Button(dialog, text="Apply", style="Accent.TButton", command=apply).pack(side="right", padx=12, pady=14)

    def validate_scene(self) -> None:
        errors: list[str] = []
        for mesh in self.document.meshes:
            for face_index, face in enumerate(mesh.faces):
                if len(face) < 3:
                    errors.append(f"{mesh.name}: face {face_index} has fewer than three vertices")
                if any(index < 0 or index >= len(mesh.vertices) for index in face):
                    errors.append(f"{mesh.name}: face {face_index} contains an invalid vertex index")
        if errors:
            messagebox.showwarning("Scene validation", "\n".join(errors[:12]), parent=self)
            self.status_text.set(f"Validation found {len(errors)} issue(s)")
        else:
            self.status_text.set(f"Scene validation passed — {len(self.document.meshes)} meshes, {self.document.triangle_count:,} triangles")
            messagebox.showinfo("Scene validation", "No structural mesh errors were found.", parent=self)

    def show_format_support(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Format Support and Providers")
        dialog.geometry("920x520")
        dialog.transient(self)
        ttk.Label(dialog, text="ASSIMP FORMAT SUPPORT", font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=12, pady=(12, 2))
        ttk.Label(dialog, text="Import and export availability is reported by the active Assimp runtime.", style="Muted.TLabel").pack(anchor="w", padx=12, pady=(0, 8))
        tree = ttk.Treeview(dialog, columns=("status", "read", "write", "data", "provider"), show="tree headings")
        tree.heading("#0", text="Format")
        for column, label in (("status", "Status"), ("read", "Import"), ("write", "Export"), ("data", "Highest fidelity"), ("provider", "Provider")):
            tree.heading(column, text=label)
        tree.column("#0", width=175)
        tree.column("status", width=90, anchor="center")
        tree.column("read", width=60, anchor="center")
        tree.column("write", width=60, anchor="center")
        tree.column("data", width=150)
        tree.column("provider", width=200)
        active = self.registry.capabilities
        for item in active:
            fidelity = "Scene geometry" if item.geometry else "Non-geometric data"
            tree.insert(
                "",
                "end",
                text=item.label,
                values=(
                    "Active",
                    "Yes" if item.can_read else "No",
                    "Yes" if item.can_write else "No",
                    fidelity,
                    item.provider,
                ),
            )
        tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    def _preferences(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Preferences")
        dialog.geometry("520x390")
        dialog.transient(self)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=12, style="Panel.TFrame")
        body.pack(fill="both", expand=True)

        display = ttk.LabelFrame(body, text="Viewport Display", padding=10)
        display.pack(fill="x")
        grid = tk.BooleanVar(value=self.viewport.show_grid)
        lighting = tk.BooleanVar(value=self.viewport.show_lighting)
        bounds = tk.BooleanVar(value=self.viewport.show_bounds)
        gizmo = tk.BooleanVar(value=self.viewport.show_gizmo)
        ttk.Checkbutton(display, text="Ground grid", variable=grid).pack(anchor="w")
        ttk.Checkbutton(display, text="Scene lighting", variable=lighting).pack(anchor="w")
        ttk.Checkbutton(display, text="Mesh bounding boxes", variable=bounds).pack(anchor="w")
        ttk.Checkbutton(display, text="Transform gizmo", variable=gizmo).pack(anchor="w")

        browser = ttk.LabelFrame(body, text="Asset Browser", padding=10)
        browser.pack(fill="x", pady=10)
        view_mode = tk.StringVar(value=self._asset_view_mode)
        ttk.Radiobutton(browser, text="Large thumbnails", variable=view_mode, value="thumbnails").pack(anchor="w")
        ttk.Radiobutton(browser, text="Details", variable=view_mode, value="details").pack(anchor="w")
        ttk.Label(
            browser,
            text=(
                f"Automatic preview limits: models {MAX_MODEL_THUMBNAIL_BYTES // (1024 * 1024)} MB, "
                f"images {MAX_IMAGE_THUMBNAIL_BYTES // (1024 * 1024)} MB / 40 MP"
            ),
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(5, 0))

        runtime = ttk.LabelFrame(body, text="Active Providers", padding=10)
        runtime.pack(fill="x")
        readable = sum(len(item.extensions) for item in self.registry.capabilities if item.can_read)
        writable = sum(len(item.extensions) for item in self.registry.capabilities if item.can_write)
        ttk.Label(runtime, text=f"{readable} readable extensions  •  {writable} writable extensions").pack(anchor="w")

        def apply() -> None:
            self.viewport.show_grid = grid.get()
            self.viewport.show_lighting = lighting.get()
            self.viewport.show_bounds = bounds.get()
            self.viewport.show_gizmo = gizmo.get()
            self.viewport.redraw()
            self._set_asset_view(view_mode.get())
            dialog.destroy()

        buttons = ttk.Frame(body, style="Panel.TFrame")
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Apply", style="Accent.TButton", command=apply).pack(side="right")

    def show_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} 0.1\n\nAn asset review and conversion workstation with an OpenGL viewport.\n\nAuthor: lpnskywalker\n\nImport and export filters are discovered from the active Assimp runtime.",
            parent=self,
        )


def main() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeeperExploration.Desktop.v2")
        except (AttributeError, OSError):
            pass
    app = DeepExplorerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
