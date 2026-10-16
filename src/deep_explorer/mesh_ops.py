from __future__ import annotations

from dataclasses import dataclass
from math import ceil

from .model import Mesh, Vec3


@dataclass(slots=True)
class MeshProcessOptions:
    scale: float = 1.0
    axis_conversion: str = "Keep source"
    recalculate_normals: bool = False
    reduction_percent: float = 0.0


def scale_mesh(mesh: Mesh, factor: float) -> None:
    if factor <= 0:
        raise ValueError("Scale factor must be greater than zero")
    mesh.vertices = [vertex * factor for vertex in mesh.vertices]
    mesh.transform.translation = mesh.transform.translation * factor


def convert_axes(mesh: Mesh, conversion: str) -> None:
    mappings = {
        "Y-up to Z-up": lambda v: Vec3(v.x, -v.z, v.y),
        "Z-up to Y-up": lambda v: Vec3(v.x, v.z, -v.y),
        "Flip handedness": lambda v: Vec3(-v.x, v.y, v.z),
    }
    transform = mappings.get(conversion)
    if transform is None:
        return
    mesh.vertices = [transform(vertex) for vertex in mesh.vertices]
    mesh.normals = [transform(normal) for normal in mesh.normals]
    if conversion == "Flip handedness":
        mesh.faces = [tuple(reversed(face)) for face in mesh.faces]


def recalculate_normals(mesh: Mesh) -> None:
    accum = [Vec3(0.0, 0.0, 0.0) for _ in mesh.vertices]
    for a, b, c in mesh.iter_triangles():
        normal = (mesh.vertices[b] - mesh.vertices[a]).cross(mesh.vertices[c] - mesh.vertices[a])
        accum[a] = accum[a] + normal
        accum[b] = accum[b] + normal
        accum[c] = accum[c] + normal
    mesh.normals = [normal.normalized() for normal in accum]


def reduce_faces(mesh: Mesh, percent: float) -> None:
    """Deterministic preview decimator; production uses meshoptimizer/OpenMesh."""
    if percent <= 0 or len(mesh.faces) < 4:
        return
    percent = min(percent, 95.0)
    keep = max(1, ceil(len(mesh.faces) * (1.0 - percent / 100.0)))
    stride = len(mesh.faces) / keep
    chosen = sorted({min(len(mesh.faces) - 1, int(index * stride)) for index in range(keep)})
    mesh.faces = [mesh.faces[index] for index in chosen]
    if mesh.face_uvs:
        mesh.face_uvs = [mesh.face_uvs[index] for index in chosen if index < len(mesh.face_uvs)]
    if mesh.face_normals:
        mesh.face_normals = [mesh.face_normals[index] for index in chosen if index < len(mesh.face_normals)]
    if mesh.face_materials:
        mesh.face_materials = [mesh.face_materials[index] for index in chosen if index < len(mesh.face_materials)]
    _remove_unused_vertices(mesh)


def _remove_unused_vertices(mesh: Mesh) -> None:
    used = sorted({index for face in mesh.faces for index in face})
    remap = {old: new for new, old in enumerate(used)}
    mesh.vertices = [mesh.vertices[index] for index in used]
    if len(mesh.normals) >= max(used, default=-1) + 1:
        mesh.normals = [mesh.normals[index] for index in used]
    if len(mesh.uvs) >= max(used, default=-1) + 1:
        mesh.uvs = [mesh.uvs[index] for index in used]
    mesh.faces = [tuple(remap[index] for index in face) for face in mesh.faces]


def process_mesh(mesh: Mesh, options: MeshProcessOptions) -> None:
    if options.scale != 1.0:
        scale_mesh(mesh, options.scale)
    convert_axes(mesh, options.axis_conversion)
    reduce_faces(mesh, options.reduction_percent)
    if options.recalculate_normals:
        recalculate_normals(mesh)
