"""Deeper Exploration universal conversion add-on for Blender."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup
from bpy_extras.io_utils import ImportHelper

from .bridge import (
    default_python,
    discover_project_root,
    make_conversion_request,
    read_json,
    worker_command,
    worker_environment,
    write_json,
)


bl_info = {
    "name": "Deeper Exploration",
    "author": "lpnskywalker",
    "version": (0, 2, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Deeper Exploration",
    "description": "Import and convert assets through the Deeper Exploration backend",
    "category": "Import-Export",
}


_ADDON_DIRECTORY = Path(__file__).resolve().parent
_DISCOVERED_ROOT = discover_project_root(_ADDON_DIRECTORY)
_DISCOVERED_PYTHON = default_python(_DISCOVERED_ROOT)
_FORMAT_ITEMS: list[tuple[str, str, str]] = [
    ("EXT_OBJ", "Wavefront OBJ (.obj)", "Export using Wavefront OBJ"),
]
_FORMAT_EXTENSIONS: dict[str, str] = {"EXT_OBJ": ".obj"}
_READABLE_COUNT = 0
_WRITABLE_COUNT = 1
_MAX_IMPORTER_URL = "https://extensions.blender.org/add-ons/io-scene-max/"


def _enum_identifier(extension: str) -> str:
    clean = extension.lstrip(".").upper().replace(".", "_").replace("-", "_")
    return f"EXT_{clean}"


def _output_format_items(_self: object, _context: bpy.types.Context) -> list[tuple[str, str, str]]:
    return _FORMAT_ITEMS


def _selected_extension(settings: "DEEPEREXPLORATION_PG_settings") -> str:
    return _FORMAT_EXTENSIONS.get(settings.output_format, ".obj")


def _expanded_path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(bpy.path.abspath(value)))).resolve()


def _preferences(context: bpy.types.Context) -> "DEEPEREXPLORATION_AP_preferences":
    addon = context.preferences.addons.get(__package__)
    if addon is None:
        raise RuntimeError("Deeper Exploration add-on preferences are unavailable")
    return addon.preferences


def _backend_paths(context: bpy.types.Context) -> tuple[Path, Path]:
    preferences = _preferences(context)
    if not preferences.python_executable.strip():
        raise ValueError("Configure the backend Python executable in Add-on Preferences")
    if not preferences.project_root.strip():
        raise ValueError("Configure the Deeper Exploration project folder in Add-on Preferences")
    python_executable = _expanded_path(preferences.python_executable)
    project_root = _expanded_path(preferences.project_root)
    if not python_executable.is_file():
        raise ValueError(f"Backend Python was not found: {python_executable}")
    if not (project_root / "src" / "deep_explorer" / "blender_worker.py").is_file():
        raise ValueError(f"Deeper Exploration backend was not found under: {project_root}")
    return python_executable, project_root


def _max_importer_available() -> bool:
    try:
        bpy.ops.import_scene.max.get_rna_type()
        return True
    except (AttributeError, RuntimeError):
        return False


def _update_output_path(settings: "DEEPEREXPLORATION_PG_settings") -> None:
    if not settings.source_path:
        return
    source = _expanded_path(settings.source_path)
    extension = _selected_extension(settings)
    settings.output_path = str(source.with_name(f"{source.stem}_converted{extension}"))


def _source_changed(
    settings: "DEEPEREXPLORATION_PG_settings",
    _context: bpy.types.Context,
) -> None:
    _update_output_path(settings)


def _format_changed(
    settings: "DEEPEREXPLORATION_PG_settings",
    _context: bpy.types.Context,
) -> None:
    if settings.output_path:
        output = _expanded_path(settings.output_path)
        settings.output_path = str(output.with_suffix(_selected_extension(settings)))
    else:
        _update_output_path(settings)


class DEEPEREXPLORATION_AP_preferences(AddonPreferences):
    bl_idname = __package__

    project_root: StringProperty(
        name="Project Folder",
        subtype="DIR_PATH",
        default=str(_DISCOVERED_ROOT or ""),
        description="Folder containing pyproject.toml and src/deep_explorer",
    )
    python_executable: StringProperty(
        name="Backend Python",
        subtype="FILE_PATH",
        default=str(_DISCOVERED_PYTHON or ""),
        description="Python environment containing Deeper Exploration dependencies",
    )

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout
        layout.label(text="The conversion backend runs outside Blender for stability.")
        layout.prop(self, "project_root")
        layout.prop(self, "python_executable")
        layout.operator("deeper_exploration.refresh_formats", icon="FILE_REFRESH")


class DEEPEREXPLORATION_PG_settings(PropertyGroup):
    source_path: StringProperty(
        name="Source",
        subtype="FILE_PATH",
        update=_source_changed,
    )
    output_format: EnumProperty(
        name="Output Format",
        items=_output_format_items,
        update=_format_changed,
    )
    output_path: StringProperty(name="Output", subtype="FILE_PATH")
    scale: FloatProperty(name="Scale", default=1.0, min=0.000001, soft_max=1000.0)
    axis_conversion: EnumProperty(
        name="Axes",
        items=(
            ("Keep source", "Keep Source", "Do not alter source coordinates"),
            ("Y-up to Z-up", "Y-up to Z-up", "Convert Y-up geometry to Z-up"),
            ("Z-up to Y-up", "Z-up to Y-up", "Convert Z-up geometry to Y-up"),
            ("Flip handedness", "Flip Handedness", "Mirror X and reverse face winding"),
        ),
        default="Keep source",
    )
    reduction_percent: FloatProperty(
        name="Reduce",
        description="Percentage of faces removed by the preview decimator",
        subtype="PERCENTAGE",
        default=0.0,
        min=0.0,
        max=95.0,
    )
    recalculate_normals: BoolProperty(name="Recalculate Normals", default=False)
    overwrite: BoolProperty(name="Overwrite Existing Output", default=False)
    validate_after_write: BoolProperty(name="Validate After Write", default=True)
    busy: BoolProperty(default=False, options={"SKIP_SAVE"})
    progress: FloatProperty(default=0.0, min=0.0, max=1.0, options={"SKIP_SAVE"})
    status: StringProperty(default="Ready", options={"SKIP_SAVE"})


class DEEPEREXPLORATION_OT_pick_source(Operator, ImportHelper):
    bl_idname = "deeper_exploration.pick_source"
    bl_label = "Choose Source Asset"
    bl_description = "Choose any file supported by the active backend"

    filename_ext = ""
    filter_glob: StringProperty(default="*.*", options={"HIDDEN"})

    def execute(self, context: bpy.types.Context) -> set[str]:
        context.scene.deeper_exploration.source_path = self.filepath
        return {"FINISHED"}


class DEEPEREXPLORATION_OT_choose_output(Operator):
    bl_idname = "deeper_exploration.choose_output"
    bl_label = "Choose Conversion Output"
    bl_description = "Choose where the converted asset will be written"

    filepath: StringProperty(subtype="FILE_PATH")

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        settings = context.scene.deeper_exploration
        self.filepath = settings.output_path
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        settings = context.scene.deeper_exploration
        path = Path(self.filepath)
        extension = _selected_extension(settings)
        if not path.name.lower().endswith(extension.lower()):
            path = path.with_suffix(extension)
        settings.output_path = str(path)
        return {"FINISHED"}


class DEEPEREXPLORATION_OT_refresh_formats(Operator):
    bl_idname = "deeper_exploration.refresh_formats"
    bl_label = "Refresh Backend Formats"
    bl_description = "Query the active Assimp and Open CASCADE format registry"

    def execute(self, context: bpy.types.Context) -> set[str]:
        global _FORMAT_ITEMS, _FORMAT_EXTENSIONS, _READABLE_COUNT, _WRITABLE_COUNT
        settings = getattr(context.scene, "deeper_exploration", None)
        try:
            python_executable, project_root = _backend_paths(context)
            with tempfile.TemporaryDirectory(prefix="deeper-exploration-formats-") as folder:
                response_path = Path(folder) / "response.json"
                completed = subprocess.run(
                    worker_command(python_executable, "formats", response_path),
                    cwd=project_root,
                    env=worker_environment(project_root),
                    capture_output=True,
                    text=True,
                    timeout=120,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
                if not response_path.is_file():
                    detail = (completed.stderr or completed.stdout or "No worker response").strip()
                    raise RuntimeError(detail)
                response = read_json(response_path)
            if not response.get("success"):
                raise RuntimeError(str(response.get("message", "Backend query failed")))

            entries: list[tuple[str, str, str]] = []
            extensions: dict[str, str] = {}
            for capability in response.get("formats", []):
                if not capability.get("can_write"):
                    continue
                for extension in capability.get("extensions", []):
                    identifier = _enum_identifier(extension)
                    extensions[identifier] = extension
                    label = f"{capability.get('label', extension)} ({extension})"
                    description = f"Provider: {capability.get('provider', 'Unknown')}"
                    entries.append((identifier, label, description))
            entries.sort(key=lambda item: item[1].casefold())
            if not entries:
                raise RuntimeError("The backend reported no writable formats")
            _FORMAT_ITEMS = entries
            _FORMAT_EXTENSIONS = extensions
            _READABLE_COUNT = len(response.get("readable_extensions", []))
            _WRITABLE_COUNT = len(response.get("writable_extensions", []))
            if settings is not None:
                current = settings.output_format
                if current not in extensions:
                    preferred = _enum_identifier(".obj")
                    settings.output_format = preferred if preferred in extensions else entries[0][0]
                settings.status = f"Backend ready: {_READABLE_COUNT} import, {_WRITABLE_COUNT} export extensions"
            self.report({"INFO"}, f"Found {_READABLE_COUNT} readable and {_WRITABLE_COUNT} writable extensions")
            return {"FINISHED"}
        except Exception as exc:
            if settings is not None:
                settings.status = f"Backend error: {exc}"
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class DEEPEREXPLORATION_OT_run(Operator):
    bl_idname = "deeper_exploration.run"
    bl_label = "Run Deeper Exploration"
    bl_description = "Convert using the external backend without blocking Blender"

    action: EnumProperty(
        items=(
            ("IMPORT", "Import", "Convert to temporary OBJ and import into Blender"),
            ("CONVERT", "Convert", "Write the selected output format"),
            ("CONVERT_IMPORT", "Convert and Import", "Write the output and import the asset"),
        )
    )

    _timer: Any = None
    _process: subprocess.Popen[Any] | None = None
    _temporary: tempfile.TemporaryDirectory[str] | None = None
    _log_handle: Any = None
    _phases: list[dict[str, Any]]
    _phase_index: int = 0
    _python_executable: Path
    _project_root: Path

    def execute(self, context: bpy.types.Context) -> set[str]:
        settings = context.scene.deeper_exploration
        if settings.busy:
            self.report({"WARNING"}, "A Deeper Exploration job is already running")
            return {"CANCELLED"}
        try:
            source = _expanded_path(settings.source_path)
            if not source.is_file():
                raise ValueError("Choose an existing source asset")
            if self.action in {"IMPORT", "CONVERT_IMPORT"} and source.suffix.lower() == ".max":
                self._import_max(source)
                settings.progress = 1.0
                settings.status = f"Imported MAX directly: {source.name}"
                self.report({"INFO"}, f"Imported {source.name} directly with Autodesk MAX Importer")
                return {"FINISHED"}
            if self.action == "IMPORT" and source.suffix.lower() == ".obj":
                self._import_obj(source)
                settings.progress = 1.0
                settings.status = f"Imported OBJ directly: {source.name}"
                self.report({"INFO"}, f"Imported {source.name}")
                return {"FINISHED"}
            self._python_executable, self._project_root = _backend_paths(context)
            self._temporary = tempfile.TemporaryDirectory(prefix="deeper-exploration-blender-")
            temporary_root = Path(self._temporary.name)
            self._phases = []

            if self.action in {"CONVERT", "CONVERT_IMPORT"}:
                if not settings.output_path:
                    raise ValueError("Choose an output file")
                destination = _expanded_path(settings.output_path)
                extension = _selected_extension(settings)
                if not destination.name.lower().endswith(extension.lower()):
                    destination = destination.with_suffix(extension)
                    settings.output_path = str(destination)
                self._phases.append(
                    {
                        "source": source,
                        "destination": destination,
                        "import_after": self.action == "CONVERT_IMPORT" and (
                            extension == ".obj" or source.suffix.lower() == ".obj"
                        ),
                        "import_path": destination if extension == ".obj" else source,
                        "temporary_output": False,
                    }
                )

            if self.action == "IMPORT" or (
                self.action == "CONVERT_IMPORT"
                and _selected_extension(settings) != ".obj"
                and source.suffix.lower() != ".obj"
            ):
                self._phases.append(
                    {
                        "source": source,
                        "destination": temporary_root / f"{source.stem}.obj",
                        "import_after": True,
                        "import_path": temporary_root / f"{source.stem}.obj",
                        "temporary_output": True,
                    }
                )

            settings.busy = True
            settings.progress = 0.0
            settings.status = "Starting backend…"
            self._phase_index = 0
            self._launch_phase(context)
            self._timer = context.window_manager.event_timer_add(0.2, window=context.window)
            context.window_manager.modal_handler_add(self)
            return {"RUNNING_MODAL"}
        except Exception as exc:
            self._cleanup(context)
            self.report({"ERROR"}, str(exc))
            settings.status = f"Failed: {exc}"
            return {"CANCELLED"}

    def _launch_phase(self, context: bpy.types.Context) -> None:
        settings = context.scene.deeper_exploration
        phase = self._phases[self._phase_index]
        temporary_root = Path(self._temporary.name)  # type: ignore[union-attr]
        request_path = temporary_root / f"request-{self._phase_index}.json"
        response_path = temporary_root / f"response-{self._phase_index}.json"
        log_path = temporary_root / f"worker-{self._phase_index}.log"
        phase["response_path"] = response_path
        phase["log_path"] = log_path
        request = make_conversion_request(
            phase["source"],
            phase["destination"],
            scale=settings.scale,
            axis_conversion=settings.axis_conversion,
            recalculate_normals=settings.recalculate_normals,
            reduction_percent=settings.reduction_percent,
            overwrite=True if phase["temporary_output"] else settings.overwrite,
            validate_after_write=settings.validate_after_write,
        )
        write_json(request_path, request)
        self._log_handle = log_path.open("w", encoding="utf-8")
        self._process = subprocess.Popen(
            worker_command(
                self._python_executable,
                "convert",
                response_path,
                request_path,
            ),
            cwd=self._project_root,
            env=worker_environment(self._project_root),
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        settings.status = (
            f"Converting {self._phase_index + 1} of {len(self._phases)}: "
            f"{phase['destination'].name}"
        )

    def modal(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        if event.type == "ESC":
            self._cancel_process()
            context.scene.deeper_exploration.status = "Cancelled"
            self._cleanup(context)
            self.report({"WARNING"}, "Conversion cancelled")
            return {"CANCELLED"}
        if event.type != "TIMER" or self._process is None:
            return {"PASS_THROUGH"}
        return_code = self._process.poll()
        if return_code is None:
            return {"PASS_THROUGH"}

        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None
        phase = self._phases[self._phase_index]
        response_path: Path = phase["response_path"]
        try:
            if not response_path.is_file():
                detail = "Backend exited without a response"
                log_path: Path = phase["log_path"]
                if log_path.is_file():
                    log_text = log_path.read_text(encoding="utf-8", errors="replace").strip()
                    if log_text:
                        detail = log_text[-1200:]
                raise RuntimeError(detail)
            response = read_json(response_path)
            if not response.get("success"):
                raise RuntimeError(str(response.get("message", "Conversion failed")))
            if phase["import_after"]:
                self._import_obj(phase.get("import_path", phase["destination"]))
            self._phase_index += 1
            settings = context.scene.deeper_exploration
            settings.progress = self._phase_index / len(self._phases)
            if self._phase_index < len(self._phases):
                self._launch_phase(context)
                return {"RUNNING_MODAL"}

            settings.status = (
                f"Complete: {response.get('vertices', 0):,} vertices, "
                f"{response.get('triangles', 0):,} triangles"
            )
            self._cleanup(context)
            self.report({"INFO"}, str(response.get("message", "Conversion complete")))
            return {"FINISHED"}
        except Exception as exc:
            context.scene.deeper_exploration.status = f"Failed: {exc}"
            self._cleanup(context)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    @staticmethod
    def _import_obj(path: Path) -> None:
        result = bpy.ops.wm.obj_import(filepath=str(path))
        if "FINISHED" not in result:
            raise RuntimeError("Blender's OBJ importer did not complete")

    @staticmethod
    def _import_max(path: Path) -> None:
        if not _max_importer_available():
            raise RuntimeError(
                "Autodesk MAX Importer is not installed. Install io_scene_max from "
                "Blender Extensions, then try again."
            )
        result = bpy.ops.import_scene.max(filepath=str(path))
        if "FINISHED" not in result:
            raise RuntimeError("Autodesk MAX Importer did not complete")

    def _cancel_process(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
        self._process = None

    def _cleanup(self, context: bpy.types.Context) -> None:
        settings = getattr(context.scene, "deeper_exploration", None)
        if settings is not None:
            settings.busy = False
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None
        self._process = None

    def cancel(self, context: bpy.types.Context) -> None:
        self._cancel_process()
        self._cleanup(context)


class DEEPEREXPLORATION_OT_import_file(Operator, ImportHelper):
    bl_idname = "deeper_exploration.import_file"
    bl_label = "Deeper Exploration (Universal)"
    bl_description = "Import any asset readable by the Deeper Exploration backend"

    filename_ext = ""
    filter_glob: StringProperty(default="*.*", options={"HIDDEN"})
    action: EnumProperty(
        items=(
            ("IMPORT", "Import", "Import directly or convert automatically to OBJ"),
            ("CONVERT_IMPORT", "Convert and Import", "Write the selected output and import through OBJ"),
        ),
        default="IMPORT",
        options={"HIDDEN"},
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        context.scene.deeper_exploration.source_path = self.filepath
        return bpy.ops.deeper_exploration.run("INVOKE_DEFAULT", action=self.action)


class DEEPEREXPLORATION_PT_main(Panel):
    bl_label = "Deeper Exploration"
    bl_idname = "DEEPEREXPLORATION_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Deeper Exploration"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        settings = context.scene.deeper_exploration

        source_box = layout.box()
        source_box.label(text="Source Asset", icon="FILE_3D")
        row = source_box.row(align=True)
        row.prop(settings, "source_path", text="")
        row.operator("deeper_exploration.pick_source", text="", icon="FILE_FOLDER")

        output_box = layout.box()
        output_box.label(text="Conversion Output", icon="EXPORT")
        output_box.prop(settings, "output_format")
        row = output_box.row(align=True)
        row.prop(settings, "output_path", text="")
        row.operator("deeper_exploration.choose_output", text="", icon="FILE_FOLDER")

        options = layout.box()
        options.label(text="Geometry Options", icon="MESH_DATA")
        options.prop(settings, "scale")
        options.prop(settings, "axis_conversion")
        options.prop(settings, "reduction_percent")
        options.prop(settings, "recalculate_normals")
        options.separator()
        options.prop(settings, "overwrite")
        options.prop(settings, "validate_after_write")

        actions = layout.column(align=True)
        actions.enabled = not settings.busy
        operator = actions.operator(
            "deeper_exploration.import_file",
            text="Choose File & Import…",
            icon="IMPORT",
        )
        operator.action = "IMPORT"
        row = actions.row(align=True)
        operator = row.operator(
            "deeper_exploration.run",
            text="Convert Only",
            icon="EXPORT",
        )
        operator.action = "CONVERT"
        operator = row.operator(
            "deeper_exploration.import_file",
            text="Convert + Import…",
            icon="FILE_REFRESH",
        )
        operator.action = "CONVERT_IMPORT"

        status = layout.box()
        status.label(text=settings.status, icon="TIME" if settings.busy else "INFO")
        if settings.busy:
            status.prop(settings, "progress", text="Progress", slider=True)

        backend = layout.box()
        backend.label(text="Backend", icon="SETTINGS")
        if _READABLE_COUNT:
            backend.label(text=f"{_READABLE_COUNT} import / {_WRITABLE_COUNT} export extensions")
        backend.operator("deeper_exploration.refresh_formats", icon="FILE_REFRESH")
        max_row = backend.row(align=True)
        if _max_importer_available():
            max_row.label(text="MAX direct import ready", icon="CHECKMARK")
        else:
            max_row.label(text="MAX importer not installed", icon="ERROR")
            link = max_row.operator("wm.url_open", text="Install", icon="URL")
            link.url = _MAX_IMPORTER_URL


def _import_menu(self: bpy.types.Menu, _context: bpy.types.Context) -> None:
    self.layout.operator(
        DEEPEREXPLORATION_OT_import_file.bl_idname,
        text="Deeper Exploration (Universal)",
    )


_CLASSES = (
    DEEPEREXPLORATION_AP_preferences,
    DEEPEREXPLORATION_PG_settings,
    DEEPEREXPLORATION_OT_pick_source,
    DEEPEREXPLORATION_OT_choose_output,
    DEEPEREXPLORATION_OT_refresh_formats,
    DEEPEREXPLORATION_OT_run,
    DEEPEREXPLORATION_OT_import_file,
    DEEPEREXPLORATION_PT_main,
)


def _auto_refresh_formats() -> None:
    try:
        if bpy.context.scene is not None:
            bpy.ops.deeper_exploration.refresh_formats()
    except Exception:
        pass
    return None


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.deeper_exploration = PointerProperty(type=DEEPEREXPLORATION_PG_settings)
    bpy.types.TOPBAR_MT_file_import.append(_import_menu)
    if not bpy.app.background:
        bpy.app.timers.register(_auto_refresh_formats, first_interval=0.5)


def unregister() -> None:
    bpy.types.TOPBAR_MT_file_import.remove(_import_menu)
    del bpy.types.Scene.deeper_exploration
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
