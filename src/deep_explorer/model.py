from __future__ import annotations

from dataclasses import dataclass, field
from math import cos, pi, sin
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True, slots=True)
class Vec2:
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Vec3:
    x: float
    y: float
    z: float

    def __add__(self, other: "Vec3") -> "Vec3":
        return Vec3(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: "Vec3") -> "Vec3":
        return Vec3(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, scalar: float) -> "Vec3":
        return Vec3(self.x * scalar, self.y * scalar, self.z * scalar)

    def dot(self, other: "Vec3") -> float:
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other: "Vec3") -> "Vec3":
        return Vec3(
            self.y * other.z - self.z * other.y,
            self.z * other.x - self.x * other.z,
            self.x * other.y - self.y * other.x,
        )

    def normalized(self) -> "Vec3":
        length = max(self.dot(self) ** 0.5, 1e-12)
        return self * (1.0 / length)


@dataclass(slots=True)
class Material:
    name: str
    diffuse: tuple[int, int, int] = (166, 177, 184)
    metallic: float = 0.0
    roughness: float = 0.55
    opacity: float = 1.0
    diffuse_texture: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Transform:
    translation: Vec3 = field(default_factory=lambda: Vec3(0.0, 0.0, 0.0))
    rotation: Vec3 = field(default_factory=lambda: Vec3(0.0, 0.0, 0.0))
    scale: Vec3 = field(default_factory=lambda: Vec3(1.0, 1.0, 1.0))


@dataclass(slots=True)
class Mesh:
    name: str
    vertices: list[Vec3] = field(default_factory=list)
    faces: list[tuple[int, ...]] = field(default_factory=list)
    normals: list[Vec3] = field(default_factory=list)
    uvs: list[Vec2] = field(default_factory=list)
    face_uvs: list[tuple[int, ...]] = field(default_factory=list)
    face_normals: list[tuple[int, ...]] = field(default_factory=list)
    face_materials: list[int] = field(default_factory=list)
    transform: Transform = field(default_factory=Transform)
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def triangle_count(self) -> int:
        return sum(max(0, len(face) - 2) for face in self.faces)

    def iter_triangles(self) -> Iterable[tuple[int, int, int]]:
        for face in self.faces:
            for index in range(1, len(face) - 1):
                yield face[0], face[index], face[index + 1]


@dataclass(slots=True)
class SceneNode:
    name: str
    kind: str = "Group"
    mesh_index: int | None = None
    visible: bool = True
    children: list["SceneNode"] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class SceneDocument:
    name: str = "Untitled"
    source_path: Path | None = None
    meshes: list[Mesh] = field(default_factory=list)
    materials: list[Material] = field(default_factory=list)
    root: SceneNode = field(default_factory=lambda: SceneNode("Scene", "Scene"))
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def vertex_count(self) -> int:
        return sum(len(mesh.vertices) for mesh in self.meshes)

    @property
    def triangle_count(self) -> int:
        return sum(mesh.triangle_count for mesh in self.meshes)

    def rebuild_default_hierarchy(self) -> None:
        self.root.children = [
            SceneNode(mesh.name, "Mesh", index) for index, mesh in enumerate(self.meshes)
        ]


def _box(name: str, size: tuple[float, float, float], at: Vec3, material: int) -> Mesh:
    x, y, z = (value / 2.0 for value in size)
    vertices = [
        Vec3(-x, -y, -z), Vec3(x, -y, -z), Vec3(x, y, -z), Vec3(-x, y, -z),
        Vec3(-x, -y, z), Vec3(x, -y, z), Vec3(x, y, z), Vec3(-x, y, z),
    ]
    faces = [
        (0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
        (1, 5, 6, 2), (2, 6, 7, 3), (4, 0, 3, 7),
    ]
    return Mesh(name, vertices, faces, face_materials=[material] * len(faces), transform=Transform(translation=at))


def _cylinder(
    name: str,
    radius: float,
    length: float,
    at: Vec3,
    material: int,
    segments: int = 20,
    axis: str = "x",
) -> Mesh:
    vertices: list[Vec3] = []
    half = length / 2.0
    for side in (-half, half):
        for step in range(segments):
            angle = step * 2.0 * pi / segments
            a, b = radius * cos(angle), radius * sin(angle)
            if axis == "x":
                vertices.append(Vec3(side, a, b))
            elif axis == "y":
                vertices.append(Vec3(a, side, b))
            else:
                vertices.append(Vec3(a, b, side))
    faces: list[tuple[int, ...]] = []
    for step in range(segments):
        nxt = (step + 1) % segments
        faces.append((step, nxt, segments + nxt, segments + step))
    faces.append(tuple(reversed(range(segments))))
    faces.append(tuple(range(segments, segments * 2)))
    return Mesh(name, vertices, faces, face_materials=[material] * len(faces), transform=Transform(translation=at))


def make_demo_scene() -> SceneDocument:
    """Create a compact mechanical assembly so the first launch is useful."""
    materials = [
        Material("Sea Green Housing", (119, 171, 157), metallic=0.18, roughness=0.38),
        Material("Machined Steel", (187, 194, 207), metallic=0.72, roughness=0.22),
        Material("Safety Orange", (221, 116, 52), metallic=0.1, roughness=0.48),
        Material("Rubber", (48, 53, 58), metallic=0.0, roughness=0.86),
        Material("Brass", (190, 153, 65), metallic=0.65, roughness=0.28),
    ]
    meshes = [
        _box("Main Housing", (3.8, 2.2, 1.5), Vec3(0.0, 0.2, 0.0), 0),
        _cylinder("Drive Shaft", 0.48, 5.5, Vec3(0.0, 0.0, 0.0), 1, axis="x"),
        _cylinder("Left Hub", 1.35, 0.65, Vec3(-2.1, 0.0, 0.0), 1, axis="x"),
        _cylinder("Right Hub", 1.15, 0.72, Vec3(2.05, 0.0, 0.0), 4, axis="x"),
        _cylinder("Brake Rotor", 1.62, 0.24, Vec3(-2.55, 0.0, 0.0), 3, segments=28, axis="x"),
        _box("Upper Bracket", (1.1, 0.8, 2.7), Vec3(0.45, -0.1, 0.85), 2),
        _box("Lower Bracket", (0.8, 2.8, 0.65), Vec3(-0.55, 0.0, -1.0), 1),
        _cylinder("Fastener A", 0.18, 2.8, Vec3(-0.9, 0.0, 0.75), 4, segments=12, axis="y"),
        _cylinder("Fastener B", 0.18, 2.8, Vec3(1.05, 0.0, -0.55), 4, segments=12, axis="y"),
    ]
    document = SceneDocument(
        "Transmission Assembly",
        meshes=meshes,
        materials=materials,
        metadata={"Units": "millimeters", "Up Axis": "+Z", "Author": "lpnskywalker"},
    )
    document.rebuild_default_hierarchy()
    document.root.children.extend([
        SceneNode("Perspective Camera", "Camera"),
        SceneNode("Key Light", "Light"),
    ])
    return document
