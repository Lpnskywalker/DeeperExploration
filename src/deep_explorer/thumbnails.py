from __future__ import annotations

from hashlib import sha256
from math import ceil
import os
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from .model import Mesh, SceneDocument


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".tga", ".exr", ".webp"}
THUMBNAIL_SIZE = (92, 79)
MAX_MODEL_THUMBNAIL_BYTES = 32 * 1024 * 1024
MAX_IMAGE_THUMBNAIL_BYTES = 64 * 1024 * 1024
MAX_IMAGE_THUMBNAIL_PIXELS = 40_000_000
_CACHE_VERSION = "2"
_BACKGROUND = (47, 53, 57)


class ThumbnailLimitExceeded(RuntimeError):
    """Raised when previewing a source would be disproportionately expensive."""


def thumbnail_file_limit(path: Path) -> int:
    return MAX_IMAGE_THUMBNAIL_BYTES if path.suffix.lower() in IMAGE_EXTENSIONS else MAX_MODEL_THUMBNAIL_BYTES


def thumbnail_generation_allowed(path: Path, file_size: int | None = None) -> bool:
    """Return whether a source is small enough for automatic background previewing."""
    if file_size is None:
        file_size = path.stat().st_size
    return file_size <= thumbnail_file_limit(path)


def image_thumbnail_dimensions_allowed(width: int, height: int) -> bool:
    return width > 0 and height > 0 and width * height <= MAX_IMAGE_THUMBNAIL_PIXELS


class ThumbnailCache:
    """Small persistent PNG cache keyed by source identity and render size."""

    def __init__(self, root: Path | None = None) -> None:
        if root is None:
            base = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()))
            root = base / "DeeperExploration" / "ThumbnailCache"
        self.root = root
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.root = Path(tempfile.gettempdir()) / "DeeperExploration-ThumbnailCache"
            self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(path: Path, size: tuple[int, int]) -> str:
        stat = path.stat()
        identity = f"{path.resolve()}\0{stat.st_mtime_ns}\0{stat.st_size}\0{size}\0{_CACHE_VERSION}"
        return sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest()

    def load(self, key: str) -> Image.Image | None:
        cached = self.root / f"{key}.png"
        if not cached.is_file():
            return None
        try:
            with Image.open(cached) as image:
                return image.convert("RGB").copy()
        except (OSError, ValueError):
            cached.unlink(missing_ok=True)
            return None

    def store(self, key: str, image: Image.Image) -> None:
        target = self.root / f"{key}.png"
        descriptor, temporary_name = tempfile.mkstemp(prefix=f"{key}-", suffix=".png", dir=self.root)
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            image.save(temporary, format="PNG", optimize=True)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def render_image_thumbnail(path: Path, size: tuple[int, int] = THUMBNAIL_SIZE) -> Image.Image:
    try:
        with Image.open(path) as source:
            if not image_thumbnail_dimensions_allowed(source.width, source.height):
                megapixels = source.width * source.height / 1_000_000
                raise ThumbnailLimitExceeded(f"{megapixels:.1f} MP · limit 40 MP")
            source.seek(0)
            preview = ImageOps.exif_transpose(source).convert("RGBA")
            preview.thumbnail(size, Image.Resampling.LANCZOS)
    except Image.DecompressionBombError as exc:
        raise ThumbnailLimitExceeded("Dimensions exceed safe limit") from exc

    canvas = Image.new("RGB", size, _BACKGROUND)
    x = (size[0] - preview.width) // 2
    y = (size[1] - preview.height) // 2
    if preview.getextrema()[3] != (255, 255):
        draw = ImageDraw.Draw(canvas)
        tile = 8
        for row in range(0, size[1], tile):
            for column in range(0, size[0], tile):
                color = (74, 80, 84) if (row // tile + column // tile) % 2 else (57, 63, 67)
                draw.rectangle((column, row, column + tile - 1, row + tile - 1), fill=color)
    canvas.paste(preview, (x, y), preview)
    return canvas


def render_model_thumbnail(
    document: SceneDocument,
    size: tuple[int, int] = THUMBNAIL_SIZE,
    triangle_budget: int = 8_000,
) -> Image.Image:
    """Render a fast antialiased isometric preview without needing an OpenGL context."""
    mesh_data: list[tuple[Mesh, np.ndarray]] = []
    for mesh in document.meshes:
        if not mesh.vertices or not mesh.faces:
            continue
        scale = mesh.transform.scale
        translation = mesh.transform.translation
        vertices = np.asarray(
            [
                (
                    vertex.x * scale.x + translation.x,
                    vertex.y * scale.y + translation.y,
                    vertex.z * scale.z + translation.z,
                )
                for vertex in mesh.vertices
            ],
            dtype=np.float64,
        )
        mesh_data.append((mesh, vertices))
    if not mesh_data:
        raise ValueError("The asset contains no previewable mesh geometry")

    minimum = np.min(np.asarray([vertices.min(axis=0) for _, vertices in mesh_data]), axis=0)
    maximum = np.max(np.asarray([vertices.max(axis=0) for _, vertices in mesh_data]), axis=0)
    center = (minimum + maximum) * 0.5
    view_matrix = np.asarray(
        (
            (0.70710678, -0.70710678, 0.0),
            (0.40824829, 0.40824829, -0.81649658),
            (0.57735027, 0.57735027, 0.57735027),
        ),
        dtype=np.float64,
    )
    projected_meshes = [(mesh, (vertices - center) @ view_matrix.T) for mesh, vertices in mesh_data]
    projected_minimum = np.min(np.asarray([vertices[:, :2].min(axis=0) for _, vertices in projected_meshes]), axis=0)
    projected_maximum = np.max(np.asarray([vertices[:, :2].max(axis=0) for _, vertices in projected_meshes]), axis=0)
    projected_center = (projected_minimum + projected_maximum) * 0.5
    projected_span = np.maximum(projected_maximum - projected_minimum, 1e-9)

    supersample = 2
    render_size = (size[0] * supersample, size[1] * supersample)
    padding = 5 * supersample
    fit_scale = min(
        (render_size[0] - padding * 2) / projected_span[0],
        (render_size[1] - padding * 2) / projected_span[1],
    )
    total_triangles = max(1, document.triangle_count)
    triangles: list[tuple[float, tuple[tuple[float, float], ...], tuple[int, int, int]]] = []
    light = np.asarray((-0.35, -0.45, 0.82), dtype=np.float64)
    light /= np.linalg.norm(light)

    for mesh, vertices in projected_meshes:
        mesh_triangle_count = max(1, mesh.triangle_count)
        mesh_budget = max(1, round(triangle_budget * mesh_triangle_count / total_triangles))
        face_step = max(1, ceil(len(mesh.faces) / mesh_budget))
        rendered = 0
        for face_index in range(0, len(mesh.faces), face_step):
            face = mesh.faces[face_index]
            if len(face) < 3:
                continue
            for corner in range(1, len(face) - 1):
                indices = (face[0], face[corner], face[corner + 1])
                if any(index < 0 or index >= len(vertices) for index in indices):
                    continue
                points = vertices[np.asarray(indices)]
                normal = np.cross(points[1] - points[0], points[2] - points[0])
                length = np.linalg.norm(normal)
                if length <= 1e-12:
                    continue
                normal /= length
                intensity = 0.38 + 0.62 * abs(float(np.dot(normal, light)))
                material_index = mesh.face_materials[face_index] if face_index < len(mesh.face_materials) else 0
                if 0 <= material_index < len(document.materials):
                    base = document.materials[material_index].diffuse
                else:
                    base = (137, 174, 166)
                color = tuple(max(0, min(255, round(channel * intensity))) for channel in base)
                screen = []
                for point in points:
                    x = render_size[0] * 0.5 + (point[0] - projected_center[0]) * fit_scale
                    y = render_size[1] * 0.5 - (point[1] - projected_center[1]) * fit_scale
                    screen.append((float(x), float(y)))
                triangles.append((float(points[:, 2].mean()), tuple(screen), color))
                rendered += 1
                if rendered >= mesh_budget:
                    break
            if rendered >= mesh_budget:
                break

    canvas = Image.new("RGB", render_size, _BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    for _depth, points, color in sorted(triangles, key=lambda item: item[0]):
        outline = tuple(max(0, round(channel * 0.55)) for channel in color)
        draw.polygon(points, fill=color, outline=outline, width=1)
    return canvas.resize(size, Image.Resampling.LANCZOS)
