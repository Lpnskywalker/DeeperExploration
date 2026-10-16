from __future__ import annotations

from dataclasses import dataclass
from math import ceil, cos, floor, log10, radians, sin, tan
import tkinter as tk
from tkinter import ttk
from typing import Callable

import numpy as np
from OpenGL import GL, GLU
from pyopengltk import OpenGLFrame

from .model import Mesh, SceneDocument
from .theme import COLORS, ToolTip


@dataclass(slots=True)
class MeshRenderData:
    vertices: np.ndarray
    normals: np.ndarray
    indices: np.ndarray
    color: tuple[float, float, float]
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]]
    source_index: int
    metallic: float = 0.0
    roughness: float = 0.55


@dataclass(slots=True)
class _GpuMesh:
    vertex_buffer: int
    normal_buffer: int
    index_buffer: int
    index_count: int
    color: tuple[float, float, float]
    source_index: int


class _GLCanvas(OpenGLFrame):
    def __init__(self, master: tk.Misc, viewport: Viewport3D) -> None:
        self.viewport = viewport
        super().__init__(master, width=640, height=480)

    def initgl(self) -> None:
        self.viewport._initialize_gl()

    def redraw(self) -> None:
        self.viewport._draw_gl()


class Viewport3D(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        document: SceneDocument,
        on_select: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self.document = document
        self.on_select = on_select
        self.render_mode = tk.StringVar(value="Textured")
        self.view_name = tk.StringVar(value="User / Perspective")
        self.yaw = -28.0
        self.pitch = 19.0
        self.zoom = 1.0
        self.field_of_view = 42.0
        self.light_azimuth = 38.0
        self.light_elevation = 55.0
        self.light_intensity = 1.0
        self.ambient_strength = 0.24
        self.light_color = (1.0, 0.94, 0.84)
        self.quad_zoom = [1.0, 1.0, 1.0, 1.0]
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.quad_pan_x = [0.0, 0.0, 0.0, 0.0]
        self.quad_pan_y = [0.0, 0.0, 0.0, 0.0]
        self.selected_mesh = 0
        self.hidden_meshes: set[int] = set()
        self.show_grid = True
        self.show_lighting = True
        self.show_bounds = False
        self.show_gizmo = True
        self._drag_origin: tuple[int, int] | None = None
        self._drag_button = 1
        self._drag_quad_index = 0
        self._dragged = False
        self._render_data = self.prepare_mesh_data(document)
        self._gpu_meshes: list[_GpuMesh] = []
        self._data_generation = 0
        self._uploaded_generation = -1
        self._bounds = self._scene_bounds(self._render_data)
        self._build_toolbar()
        self.gl_canvas = _GLCanvas(self, self)
        self.gl_canvas.pack(fill="both", expand=True)
        self.gl_canvas.bind("<ButtonPress-1>", self._start_drag)
        self.gl_canvas.bind("<ButtonPress-2>", self._start_drag)
        self.gl_canvas.bind("<ButtonPress-3>", self._start_drag)
        self.gl_canvas.bind("<B1-Motion>", self._drag)
        self.gl_canvas.bind("<B2-Motion>", self._drag)
        self.gl_canvas.bind("<B3-Motion>", self._drag)
        self.gl_canvas.bind("<ButtonRelease-1>", self._end_drag)
        self.gl_canvas.bind("<ButtonRelease-2>", self._end_drag)
        self.gl_canvas.bind("<ButtonRelease-3>", self._end_drag)
        self.gl_canvas.bind("<MouseWheel>", self._wheel)
        self.fit()

    @staticmethod
    def prepare_mesh_data(document: SceneDocument) -> list[MeshRenderData]:
        render_data: list[MeshRenderData] = []
        for source_index, mesh in enumerate(document.meshes):
            if not mesh.vertices or not mesh.faces:
                continue
            scale, offset = mesh.transform.scale, mesh.transform.translation
            vertices = np.asarray(
                [
                    (vertex.x * scale.x + offset.x, vertex.y * scale.y + offset.y, vertex.z * scale.z + offset.z)
                    for vertex in mesh.vertices
                ],
                dtype=np.float32,
            )
            if all(len(face) == 3 for face in mesh.faces):
                triangles = np.asarray(mesh.faces, dtype=np.int32)
            else:
                triangles = np.fromiter(
                    (
                        vertex
                        for face in mesh.faces
                        if len(face) >= 3
                        for corner in range(1, len(face) - 1)
                        for vertex in (face[0], face[corner], face[corner + 1])
                    ),
                    dtype=np.int32,
                ).reshape(-1, 3)
            valid = np.all((triangles >= 0) & (triangles < len(vertices)), axis=1)
            triangles = triangles[valid]
            if not len(triangles):
                continue
            first = vertices[triangles[:, 0]]
            second = vertices[triangles[:, 1]]
            third = vertices[triangles[:, 2]]
            face_normals = np.cross(second - first, third - first)
            normals = np.zeros_like(vertices)
            for corner in range(3):
                np.add.at(normals, triangles[:, corner], face_normals)
            lengths = np.linalg.norm(normals, axis=1)
            lengths[lengths == 0] = 1.0
            normals /= lengths[:, None]
            material_index = mesh.face_materials[0] if mesh.face_materials else 0
            if document.materials and 0 <= material_index < len(document.materials):
                material = document.materials[material_index]
                diffuse = material.diffuse
                color = tuple(channel / 255.0 for channel in diffuse)
                metallic = material.metallic
                roughness = material.roughness
            else:
                color = (0.68, 0.73, 0.77)
                metallic = 0.0
                roughness = 0.55
            bounds = (
                tuple(float(value) for value in vertices.min(axis=0)),
                tuple(float(value) for value in vertices.max(axis=0)),
            )
            render_data.append(
                MeshRenderData(
                    vertices,
                    np.ascontiguousarray(normals),
                    np.ascontiguousarray(triangles.reshape(-1), dtype=np.uint32),
                    color,
                    bounds,
                    source_index,
                    metallic,
                    roughness,
                )
            )
        return render_data

    @staticmethod
    def _scene_bounds(render_data: list[MeshRenderData]) -> tuple[np.ndarray, np.ndarray]:
        if not render_data:
            return np.zeros(3), np.ones(3)
        minimum = np.min(np.asarray([mesh.bounds[0] for mesh in render_data]), axis=0)
        maximum = np.max(np.asarray([mesh.bounds[1] for mesh in render_data]), axis=0)
        return minimum, maximum

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self, style="Toolbar.TFrame", padding=(3, 2))
        bar.pack(fill="x")
        ttk.Label(bar, textvariable=self.view_name, style="Title.TLabel", width=23).pack(side="left", padx=(0, 8))
        for text, view in (("⌂", "Fit"), ("◩", "Perspective"), ("T", "Top"), ("F", "Front"), ("R", "Right"), ("⊞", "Quad")):
            button = ttk.Button(bar, text=text, width=3, style="Tool.TButton", command=lambda value=view: self.set_view(value))
            button.pack(side="left")
            ToolTip(button, f"{view} view")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=5)
        for text, mode in (("▧", "Wireframe"), ("⬟", "Shaded"), ("▣", "Textured")):
            button = ttk.Button(bar, text=text, width=3, style="Tool.TButton", command=lambda value=mode: self.set_render_mode(value))
            button.pack(side="left")
            ToolTip(button, mode)
        ttk.Label(bar, textvariable=self.render_mode, style="Muted.TLabel", width=11).pack(side="left", padx=4)
        ttk.Label(bar, text="LMB orbit  •  Wheel zoom  •  MMB pan  •  RMB reset", style="Muted.TLabel").pack(side="right", padx=5)

    def set_document(self, document: SceneDocument, render_data: list[MeshRenderData] | None = None) -> None:
        self.document = document
        self._render_data = render_data if render_data is not None else self.prepare_mesh_data(document)
        self._bounds = self._scene_bounds(self._render_data)
        self._data_generation += 1
        self.selected_mesh = 0
        self.hidden_meshes.clear()
        self.fit()
        if self.gl_canvas.context_created:
            self.gl_canvas.tkMakeCurrent()
            self._upload_meshes()
            self.redraw()

    def _initialize_gl(self) -> None:
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glEnable(GL.GL_NORMALIZE)
        GL.glEnable(GL.GL_MULTISAMPLE)
        GL.glEnable(GL.GL_LINE_SMOOTH)
        GL.glHint(GL.GL_LINE_SMOOTH_HINT, GL.GL_NICEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glEnable(GL.GL_LIGHTING)
        GL.glEnable(GL.GL_LIGHT0)
        GL.glEnable(GL.GL_COLOR_MATERIAL)
        GL.glColorMaterial(GL.GL_FRONT_AND_BACK, GL.GL_AMBIENT_AND_DIFFUSE)
        self._apply_lighting()
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glShadeModel(GL.GL_SMOOTH)
        if self._uploaded_generation != self._data_generation:
            self._upload_meshes()

    def _upload_meshes(self) -> None:
        if self._gpu_meshes:
            buffers = [
                buffer
                for mesh in self._gpu_meshes
                for buffer in (mesh.vertex_buffer, mesh.normal_buffer, mesh.index_buffer)
            ]
            GL.glDeleteBuffers(len(buffers), buffers)
        self._gpu_meshes.clear()
        for mesh in self._render_data:
            vertex_buffer, normal_buffer, index_buffer = (int(value) for value in GL.glGenBuffers(3))
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vertex_buffer)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, mesh.vertices.nbytes, mesh.vertices, GL.GL_STATIC_DRAW)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, normal_buffer)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, mesh.normals.nbytes, mesh.normals, GL.GL_STATIC_DRAW)
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, index_buffer)
            GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, mesh.indices.nbytes, mesh.indices, GL.GL_STATIC_DRAW)
            self._gpu_meshes.append(
                _GpuMesh(
                    vertex_buffer,
                    normal_buffer,
                    index_buffer,
                    len(mesh.indices),
                    mesh.color,
                    mesh.source_index,
                )
            )
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, 0)
        self._uploaded_generation = self._data_generation

    def _draw_gl(self) -> None:
        if not self.gl_canvas.context_created:
            return
        width, height = max(1, self.gl_canvas.winfo_width()), max(1, self.gl_canvas.winfo_height())
        GL.glViewport(0, 0, width, height)
        GL.glClearColor(0.16, 0.18, 0.19, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        if self.view_name.get() == "Four Views":
            half_width, half_height = width // 2, height // 2
            views = (
                (0, half_height, half_width, height, -28.0, 19.0, True),
                (half_width, half_height, width, height, 0.0, 90.0, False),
                (0, 0, half_width, half_height, 0.0, 0.0, False),
                (half_width, 0, width, half_height, -90.0, 0.0, False),
            )
            for index, (x0, y0, x1, y1, yaw, pitch, perspective) in enumerate(views):
                GL.glViewport(x0, y0, x1 - x0, y1 - y0)
                self._draw_view(
                    x1 - x0,
                    y1 - y0,
                    yaw,
                    pitch,
                    perspective,
                    self.quad_zoom[index],
                    self.quad_pan_x[index],
                    self.quad_pan_y[index],
                )
            GL.glViewport(0, 0, width, height)
            GL.glDisable(GL.GL_LIGHTING)
            GL.glColor3f(0.72, 0.74, 0.24)
            GL.glBegin(GL.GL_LINES)
            GL.glVertex2f(width / 2, 0)
            GL.glVertex2f(width / 2, height)
            GL.glVertex2f(0, height / 2)
            GL.glVertex2f(width, height / 2)
            GL.glEnd()
            GL.glEnable(GL.GL_LIGHTING)
        else:
            self._draw_view(
                width,
                height,
                self.yaw,
                self.pitch,
                "Ortho" not in self.view_name.get(),
                self.zoom,
                self.pan_x,
                self.pan_y,
            )

    def _draw_view(
        self,
        width: int,
        height: int,
        yaw: float,
        pitch: float,
        perspective: bool,
        zoom: float,
        pan_x: float,
        pan_y: float,
    ) -> None:
        minimum, maximum = self._bounds
        center = (minimum + maximum) * 0.5
        radius = max(float(np.max(maximum - minimum)) * 0.5, 1.0)
        aspect = max(width / max(height, 1), 1e-6)
        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glLoadIdentity()
        if perspective:
            distance = radius * 2.8 / max(zoom, 1e-6)
            near_plane, far_plane = self._perspective_clip_planes(radius, distance)
            GLU.gluPerspective(self.field_of_view, aspect, near_plane, far_plane)
        else:
            half_height = radius * 1.25 / max(zoom, 1e-6)
            GL.glOrtho(-half_height * aspect, half_height * aspect, -half_height, half_height, -radius * 10.0, radius * 10.0)
        GL.glMatrixMode(GL.GL_MODELVIEW)
        GL.glLoadIdentity()
        if perspective:
            GLU.gluLookAt(0.0, 0.0, distance, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
        else:
            GL.glTranslatef(0.0, 0.0, -radius * 3.0)
        azimuth, elevation = radians(self.light_azimuth), radians(self.light_elevation)
        GL.glLightfv(
            GL.GL_LIGHT0,
            GL.GL_POSITION,
            (
                cos(elevation) * cos(azimuth),
                sin(elevation),
                cos(elevation) * sin(azimuth),
                0.0,
            ),
        )
        GL.glTranslatef(pan_x, pan_y, 0.0)
        GL.glRotatef(pitch, 1.0, 0.0, 0.0)
        GL.glRotatef(yaw, 0.0, 1.0, 0.0)
        GL.glTranslatef(-float(center[0]), -float(center[1]), -float(center[2]))
        if self.show_grid:
            self._draw_ground_grid(minimum, maximum, radius)
        mode = self.render_mode.get()
        if self.show_lighting:
            GL.glEnable(GL.GL_LIGHTING)
        else:
            GL.glDisable(GL.GL_LIGHTING)
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE if mode == "Wireframe" else GL.GL_FILL)
        GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
        GL.glEnableClientState(GL.GL_NORMAL_ARRAY)
        for mesh in self._gpu_meshes:
            if mesh.source_index in self.hidden_meshes:
                continue
            color = mesh.color
            if mesh.source_index == self.selected_mesh:
                color = tuple(min(1.0, channel * 1.12) for channel in color)
            GL.glColor3f(*color)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, mesh.vertex_buffer)
            GL.glVertexPointer(3, GL.GL_FLOAT, 0, None)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, mesh.normal_buffer)
            GL.glNormalPointer(GL.GL_FLOAT, 0, None)
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, mesh.index_buffer)
            GL.glDrawElements(GL.GL_TRIANGLES, mesh.index_count, GL.GL_UNSIGNED_INT, None)
        GL.glDisableClientState(GL.GL_NORMAL_ARRAY)
        GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, 0)
        GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)
        self._draw_overlays(radius)

    def _draw_overlays(self, radius: float) -> None:
        if not self.show_bounds and not self.show_gizmo:
            return
        GL.glDisable(GL.GL_LIGHTING)
        GL.glLineWidth(1.25)
        if self.show_bounds:
            for mesh in self._render_data:
                if mesh.source_index in self.hidden_meshes:
                    continue
                minimum, maximum = mesh.bounds
                x0, y0, z0 = minimum
                x1, y1, z1 = maximum
                corners = (
                    (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                    (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
                )
                edges = (
                    (0, 1), (1, 2), (2, 3), (3, 0),
                    (4, 5), (5, 6), (6, 7), (7, 4),
                    (0, 4), (1, 5), (2, 6), (3, 7),
                )
                GL.glColor3f(0.86, 0.88, 0.32) if mesh.source_index == self.selected_mesh else GL.glColor3f(0.62, 0.68, 0.72)
                GL.glBegin(GL.GL_LINES)
                for start, end in edges:
                    GL.glVertex3f(*corners[start])
                    GL.glVertex3f(*corners[end])
                GL.glEnd()
        if self.show_gizmo:
            selected = next(
                (mesh for mesh in self._render_data if mesh.source_index == self.selected_mesh),
                None,
            )
            if selected is not None and selected.source_index not in self.hidden_meshes:
                minimum, maximum = np.asarray(selected.bounds[0]), np.asarray(selected.bounds[1])
                center = (minimum + maximum) * 0.5
                length = max(radius * 0.22, float(np.max(maximum - minimum)) * 0.3, 0.1)
                GL.glLineWidth(2.5)
                GL.glBegin(GL.GL_LINES)
                for color, endpoint in (
                    ((0.9, 0.2, 0.2), center + (length, 0.0, 0.0)),
                    ((0.2, 0.85, 0.25), center + (0.0, length, 0.0)),
                    ((0.25, 0.45, 1.0), center + (0.0, 0.0, length)),
                ):
                    GL.glColor3f(*color)
                    GL.glVertex3f(*center)
                    GL.glVertex3f(*endpoint)
                GL.glEnd()
        GL.glLineWidth(1.0)
        if self.show_lighting:
            GL.glEnable(GL.GL_LIGHTING)

    @staticmethod
    def _draw_ground_grid(minimum: np.ndarray, maximum: np.ndarray, radius: float) -> None:
        center_x = float((minimum[0] + maximum[0]) * 0.5)
        center_z = float((minimum[2] + maximum[2]) * 0.5)
        extent = max(float(maximum[0] - minimum[0]), float(maximum[2] - minimum[2]), radius * 2.0)
        half_span = extent * 0.7
        spacing = Viewport3D._grid_spacing(extent)
        first_x = floor((center_x - half_span) / spacing)
        last_x = ceil((center_x + half_span) / spacing)
        first_z = floor((center_z - half_span) / spacing)
        last_z = ceil((center_z + half_span) / spacing)
        GL.glDisable(GL.GL_LIGHTING)
        GL.glLineWidth(1.0)
        GL.glBegin(GL.GL_LINES)
        for index in range(first_x, last_x + 1):
            coordinate = index * spacing
            strength = 0.34 if index % 5 == 0 else 0.22
            GL.glColor3f(strength, strength + 0.025, strength + 0.035)
            GL.glVertex3f(coordinate, 0.0, center_z - half_span)
            GL.glVertex3f(coordinate, 0.0, center_z + half_span)
        for index in range(first_z, last_z + 1):
            coordinate = index * spacing
            strength = 0.34 if index % 5 == 0 else 0.22
            GL.glColor3f(strength, strength + 0.025, strength + 0.035)
            GL.glVertex3f(center_x - half_span, 0.0, coordinate)
            GL.glVertex3f(center_x + half_span, 0.0, coordinate)
        GL.glEnd()
        GL.glEnable(GL.GL_LIGHTING)

    @staticmethod
    def _perspective_clip_planes(radius: float, distance: float) -> tuple[float, float]:
        """Keep depth precision stable as the camera moves away from the scene."""
        scene_depth = radius * 2.2
        near_plane = max(radius * 0.001, distance - scene_depth)
        far_plane = max(near_plane + radius * 0.01, distance + scene_depth)
        return near_plane, far_plane

    @staticmethod
    def _grid_spacing(extent: float) -> float:
        raw_spacing = max(extent / 10.0, 1e-4)
        magnitude = 10.0 ** floor(log10(raw_spacing))
        normalized = raw_spacing / magnitude
        nice_factor = 1.0 if normalized <= 1.0 else 2.0 if normalized <= 2.0 else 5.0 if normalized <= 5.0 else 10.0
        return nice_factor * magnitude

    def set_render_mode(self, mode: str) -> None:
        self.render_mode.set(mode)
        self.redraw()

    def set_camera_parameters(
        self,
        *,
        yaw: float | None = None,
        pitch: float | None = None,
        zoom: float | None = None,
        field_of_view: float | None = None,
    ) -> None:
        if yaw is not None:
            self.yaw = float(yaw)
        if pitch is not None:
            self.pitch = max(-89.0, min(89.0, float(pitch)))
        if zoom is not None:
            self.zoom = max(0.05, min(30.0, float(zoom)))
        if field_of_view is not None:
            self.field_of_view = max(15.0, min(100.0, float(field_of_view)))
        self.view_name.set("User / Perspective")
        self.redraw()

    def set_lighting_parameters(
        self,
        *,
        azimuth: float | None = None,
        elevation: float | None = None,
        intensity: float | None = None,
        ambient: float | None = None,
        color: tuple[float, float, float] | None = None,
    ) -> None:
        if azimuth is not None:
            self.light_azimuth = float(azimuth) % 360.0
        if elevation is not None:
            self.light_elevation = max(-10.0, min(90.0, float(elevation)))
        if intensity is not None:
            self.light_intensity = max(0.0, min(4.0, float(intensity)))
        if ambient is not None:
            self.ambient_strength = max(0.0, min(1.0, float(ambient)))
        if color is not None:
            self.light_color = tuple(max(0.0, min(1.0, float(channel))) for channel in color)
        if self.gl_canvas.context_created:
            self.gl_canvas.tkMakeCurrent()
            self._apply_lighting()
        self.redraw()

    def _apply_lighting(self) -> None:
        ambient = self.ambient_strength
        diffuse = tuple(channel * self.light_intensity for channel in self.light_color)
        GL.glLightModelfv(GL.GL_LIGHT_MODEL_AMBIENT, (ambient, ambient, ambient, 1.0))
        GL.glLightfv(GL.GL_LIGHT0, GL.GL_DIFFUSE, (*diffuse, 1.0))
        GL.glLightfv(GL.GL_LIGHT0, GL.GL_SPECULAR, (*diffuse, 1.0))

    def toggle_grid(self) -> bool:
        self.show_grid = not self.show_grid
        self.redraw()
        return self.show_grid

    def toggle_lighting(self) -> bool:
        self.show_lighting = not self.show_lighting
        self.redraw()
        return self.show_lighting

    def toggle_textures(self) -> bool:
        enabled = self.render_mode.get() != "Textured"
        self.set_render_mode("Textured" if enabled else "Shaded")
        return enabled

    def toggle_bounds(self) -> bool:
        self.show_bounds = not self.show_bounds
        self.redraw()
        return self.show_bounds

    def toggle_gizmo(self) -> bool:
        self.show_gizmo = not self.show_gizmo
        self.redraw()
        return self.show_gizmo

    def set_mesh_visible(self, index: int, visible: bool) -> None:
        if visible:
            self.hidden_meshes.discard(index)
        else:
            self.hidden_meshes.add(index)
        self.redraw()

    def visible_render_data(self) -> list[MeshRenderData]:
        """Return the exact visible geometry and materials used by render views."""
        return [mesh for mesh in self._render_data if mesh.source_index not in self.hidden_meshes]

    def capture_ppm(self, path: str) -> None:
        if not self.gl_canvas.context_created:
            raise RuntimeError("The OpenGL viewport is not ready")
        self.gl_canvas.tkMakeCurrent()
        self.gl_canvas._display()
        width = max(1, self.gl_canvas.winfo_width())
        height = max(1, self.gl_canvas.winfo_height())
        GL.glReadBuffer(GL.GL_FRONT)
        raw = GL.glReadPixels(0, 0, width, height, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)
        pixels = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)[::-1]
        with open(path, "wb") as stream:
            stream.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
            stream.write(pixels.tobytes())

    def set_view(self, view: str) -> None:
        if view == "Fit":
            self.fit()
            return
        if view == "Perspective":
            self.yaw, self.pitch = -28.0, 19.0
            self.view_name.set("User / Perspective")
        elif view == "Top":
            self.yaw, self.pitch = 0.0, 90.0
            self.view_name.set("Top / Ortho")
        elif view == "Front":
            self.yaw, self.pitch = 0.0, 0.0
            self.view_name.set("Front / Ortho")
        elif view == "Right":
            self.yaw, self.pitch = -90.0, 0.0
            self.view_name.set("Right / Ortho")
        elif view == "Quad":
            self.view_name.set("Four Views")
        self.fit()

    def fit(self) -> None:
        self.zoom = 1.0
        self.quad_zoom = [1.0, 1.0, 1.0, 1.0]
        self.pan_x = self.pan_y = 0.0
        self.quad_pan_x = [0.0, 0.0, 0.0, 0.0]
        self.quad_pan_y = [0.0, 0.0, 0.0, 0.0]
        self.redraw()

    def select_mesh(self, index: int) -> None:
        self.selected_mesh = index
        self.redraw()

    def redraw(self) -> None:
        if self.gl_canvas.context_created:
            self.gl_canvas._display()

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x, event.y)
        self._drag_button = event.num
        self._drag_quad_index = self._quad_index_at(event.x, event.y)
        self._dragged = False
        if event.num == 2:
            self.gl_canvas.configure(cursor="fleur")

    def _drag(self, event: tk.Event) -> None:
        if self._drag_origin is None:
            return
        quad_view = self.view_name.get() == "Four Views"
        if quad_view and self._drag_button != 2:
            return
        dx, dy = event.x - self._drag_origin[0], event.y - self._drag_origin[1]
        if abs(dx) + abs(dy) > 2:
            self._dragged = True
        if self._drag_button == 1:
            self.yaw += dx * 0.45
            self.pitch = max(-89.0, min(89.0, self.pitch + dy * 0.45))
            self.view_name.set("User / Perspective")
        elif self._drag_button == 2:
            radius = max(float(np.max(self._bounds[1] - self._bounds[0])) * 0.5, 1.0)
            if quad_view:
                index = self._drag_quad_index
                scale = self._pan_units_per_pixel(
                    radius,
                    self.quad_zoom[index],
                    max(self.gl_canvas.winfo_height() // 2, 1),
                    index == 0,
                    self.field_of_view,
                )
                self.quad_pan_x[index] += dx * scale
                self.quad_pan_y[index] -= dy * scale
            else:
                scale = self._pan_units_per_pixel(
                    radius,
                    self.zoom,
                    max(self.gl_canvas.winfo_height(), 1),
                    "Ortho" not in self.view_name.get(),
                    self.field_of_view,
                )
                self.pan_x += dx * scale
                self.pan_y -= dy * scale
        self._drag_origin = (event.x, event.y)
        self.gl_canvas._display()

    def _end_drag(self, _event: tk.Event) -> None:
        if self._drag_button == 3 and not self._dragged:
            self._reset_view()
        self._drag_origin = None
        self.gl_canvas.configure(cursor="")

    def _wheel(self, event: tk.Event) -> None:
        factor = 1.1 if event.delta > 0 else 0.9
        if self.view_name.get() == "Four Views":
            index = self._quad_index_at(event.x, event.y)
            self.quad_zoom[index] = max(0.05, min(30.0, self.quad_zoom[index] * factor))
        else:
            self.zoom = max(0.05, min(30.0, self.zoom * factor))
        self.gl_canvas._display()

    def _quad_index_at(self, x: int, y: int) -> int:
        right = x >= self.gl_canvas.winfo_width() / 2
        lower = y >= self.gl_canvas.winfo_height() / 2
        return (2 if lower else 0) + (1 if right else 0)

    @staticmethod
    def _pan_units_per_pixel(
        radius: float,
        zoom: float,
        height: int,
        perspective: bool,
        field_of_view: float = 42.0,
    ) -> float:
        if perspective:
            distance = radius * 2.8 / max(zoom, 1e-6)
            half_height = distance * tan(radians(field_of_view) * 0.5)
        else:
            half_height = radius * 1.25 / max(zoom, 1e-6)
        return max((half_height * 2.0) / max(height, 1), 1e-9)

    def _reset_view(self) -> None:
        self.yaw, self.pitch = -28.0, 19.0
        self.view_name.set("User / Perspective")
        self.fit()
