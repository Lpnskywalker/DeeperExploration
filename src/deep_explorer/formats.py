from __future__ import annotations

import ctypes
import io
import os
import ssl
import sys
import tempfile
import urllib.request
import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from pathlib import Path
import re
import struct

from .model import Material, Mesh, SceneDocument, Vec2, Vec3


@dataclass(frozen=True, slots=True)
class FormatCapabilities:
    key: str
    label: str
    extensions: tuple[str, ...]
    can_read: bool
    can_write: bool
    geometry: bool = True
    hierarchy: bool = False
    materials: bool = False
    uv: bool = False
    animation: bool = False
    brep: bool = False
    provider: str = "Built-in"


class AssetFormatAdapter(ABC):
    capabilities: FormatCapabilities

    @abstractmethod
    def read(self, path: Path) -> SceneDocument:
        raise NotImplementedError

    @abstractmethod
    def write(self, document: SceneDocument, path: Path) -> None:
        raise NotImplementedError


class ObjAdapter(AssetFormatAdapter):
    capabilities = FormatCapabilities(
        "obj", "Wavefront OBJ", (".obj",), True, True,
        hierarchy=True, materials=True, uv=True,
    )

    def read(self, path: Path) -> SceneDocument:
        vertices: list[Vec3] = []
        uvs: list[Vec2] = []
        normals: list[Vec3] = []
        faces: list[tuple[int, ...]] = []
        face_uvs: list[tuple[int, ...]] = []
        face_normals: list[tuple[int, ...]] = []
        name = path.stem
        material_names: list[str] = []
        face_materials: list[int] = []
        active_material = -1

        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for raw_line in stream:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                command, values = parts[0].lower(), parts[1:]
                try:
                    if command == "v" and len(values) >= 3:
                        vertices.append(Vec3(float(values[0]), float(values[1]), float(values[2])))
                    elif command == "vt" and len(values) >= 2:
                        uvs.append(Vec2(float(values[0]), float(values[1])))
                    elif command == "vn" and len(values) >= 3:
                        normals.append(Vec3(float(values[0]), float(values[1]), float(values[2])))
                    elif command in {"o", "g"} and values and not faces:
                        name = " ".join(values)
                    elif command == "usemtl" and values:
                        material_name = " ".join(values)
                        if material_name not in material_names:
                            material_names.append(material_name)
                        active_material = material_names.index(material_name)
                    elif command == "f" and len(values) >= 3:
                        indices = []
                        uv_indices = []
                        normal_indices = []
                        for token in values:
                            corner = token.split("/")
                            vertex_index = self._resolve_index(corner[0], len(vertices))
                            if vertex_index < 0 or vertex_index >= len(vertices):
                                raise ValueError(f"face references invalid vertex {token}")
                            indices.append(vertex_index)
                            if len(corner) > 1 and corner[1]:
                                uv_indices.append(self._resolve_index(corner[1], len(uvs)))
                            if len(corner) > 2 and corner[2]:
                                normal_indices.append(self._resolve_index(corner[2], len(normals)))
                        faces.append(tuple(indices))
                        face_uvs.append(tuple(uv_indices) if len(uv_indices) == len(indices) else ())
                        face_normals.append(tuple(normal_indices) if len(normal_indices) == len(indices) else ())
                        face_materials.append(max(0, active_material))
                except (ValueError, IndexError) as exc:
                    raise ValueError(f"Invalid OBJ record: {line}") from exc

        materials = [Material(item) for item in material_names] or [Material("Default Material")]
        mesh = Mesh(
            name, vertices, faces, normals=normals, uvs=uvs,
            face_uvs=face_uvs, face_normals=face_normals, face_materials=face_materials,
        )
        document = SceneDocument(path.stem, path, [mesh], materials)
        document.rebuild_default_hierarchy()
        document.metadata.update({"Format": "Wavefront OBJ", "Source": str(path)})
        return document

    @staticmethod
    def _resolve_index(raw: str, count: int) -> int:
        value = int(raw)
        return count + value if value < 0 else value - 1

    def write(self, document: SceneDocument, path: Path) -> None:
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write("# Deeper Exploration OBJ export\n")
            stream.write(f"# Objects: {len(document.meshes)}, Triangles: {document.triangle_count}\n")
            vertex_offset = 1
            uv_offset = 1
            normal_offset = 1
            for mesh in document.meshes:
                stream.write(f"o {mesh.name}\n")
                tx = mesh.transform.translation
                sx = mesh.transform.scale
                for vertex in mesh.vertices:
                    stream.write(
                        f"v {vertex.x * sx.x + tx.x:.9g} "
                        f"{vertex.y * sx.y + tx.y:.9g} {vertex.z * sx.z + tx.z:.9g}\n"
                    )
                for uv in mesh.uvs:
                    stream.write(f"vt {uv.x:.9g} {uv.y:.9g}\n")
                for normal in mesh.normals:
                    stream.write(f"vn {normal.x:.9g} {normal.y:.9g} {normal.z:.9g}\n")
                for face_index, face in enumerate(mesh.faces):
                    if mesh.face_materials and face_index < len(mesh.face_materials):
                        material_index = mesh.face_materials[face_index]
                        if 0 <= material_index < len(document.materials):
                            stream.write(f"usemtl {document.materials[material_index].name}\n")
                    uv_face = mesh.face_uvs[face_index] if face_index < len(mesh.face_uvs) else ()
                    normal_face = mesh.face_normals[face_index] if face_index < len(mesh.face_normals) else ()
                    if not normal_face and len(mesh.normals) == len(mesh.vertices):
                        normal_face = face
                    corners = []
                    for corner_index, vertex_index in enumerate(face):
                        vertex_value = vertex_index + vertex_offset
                        uv_value = uv_face[corner_index] + uv_offset if corner_index < len(uv_face) else None
                        normal_value = normal_face[corner_index] + normal_offset if corner_index < len(normal_face) else None
                        if uv_value is not None and normal_value is not None:
                            corners.append(f"{vertex_value}/{uv_value}/{normal_value}")
                        elif uv_value is not None:
                            corners.append(f"{vertex_value}/{uv_value}")
                        elif normal_value is not None:
                            corners.append(f"{vertex_value}//{normal_value}")
                        else:
                            corners.append(str(vertex_value))
                    indices = " ".join(corners)
                    stream.write(f"f {indices}\n")
                vertex_offset += len(mesh.vertices)
                uv_offset += len(mesh.uvs)
                normal_offset += len(mesh.normals)


class StlAdapter(AssetFormatAdapter):
    capabilities = FormatCapabilities("stl", "Stereolithography", (".stl",), True, True)

    def read(self, path: Path) -> SceneDocument:
        data = path.read_bytes()
        if len(data) >= 84:
            triangle_count = struct.unpack_from("<I", data, 80)[0]
            if 84 + triangle_count * 50 == len(data):
                return self._read_binary(path, data, triangle_count)
        return self._read_ascii(path, data.decode("utf-8", errors="replace"))

    def _read_binary(self, path: Path, data: bytes, triangle_count: int) -> SceneDocument:
        vertices: list[Vec3] = []
        faces: list[tuple[int, int, int]] = []
        normals: list[Vec3] = []
        lookup: dict[tuple[float, float, float], int] = {}
        offset = 84
        for _ in range(triangle_count):
            values = struct.unpack_from("<12fH", data, offset)
            face_normal = Vec3(values[0], values[1], values[2])
            face: list[int] = []
            for start in (3, 6, 9):
                key = (values[start], values[start + 1], values[start + 2])
                if key not in lookup:
                    lookup[key] = len(vertices)
                    vertices.append(Vec3(*key))
                    normals.append(face_normal)
                face.append(lookup[key])
            faces.append(tuple(face))
            offset += 50
        return self._document(path, vertices, faces, normals)

    def _read_ascii(self, path: Path, text: str) -> SceneDocument:
        values = re.findall(
            r"\bvertex\s+([-+\deE.]+)\s+([-+\deE.]+)\s+([-+\deE.]+)",
            text,
            re.IGNORECASE,
        )
        if not values or len(values) % 3:
            raise ValueError("The file is not a valid ASCII or binary STL")
        vertices: list[Vec3] = []
        lookup: dict[tuple[float, float, float], int] = {}
        faces: list[tuple[int, int, int]] = []
        for start in range(0, len(values), 3):
            face: list[int] = []
            for raw in values[start:start + 3]:
                key = tuple(float(item) for item in raw)
                if key not in lookup:
                    lookup[key] = len(vertices)
                    vertices.append(Vec3(*key))
                face.append(lookup[key])
            faces.append(tuple(face))
        return self._document(path, vertices, faces, [])

    @staticmethod
    def _document(path: Path, vertices: list[Vec3], faces: list[tuple[int, int, int]], normals: list[Vec3]) -> SceneDocument:
        mesh = Mesh(path.stem, vertices, faces, normals=normals)
        document = SceneDocument(path.stem, path, [mesh], [Material("STL Surface")])
        document.rebuild_default_hierarchy()
        document.metadata.update({"Format": "STL", "Source": str(path)})
        return document

    def write(self, document: SceneDocument, path: Path) -> None:
        triangles = []
        for mesh in document.meshes:
            tx, sx = mesh.transform.translation, mesh.transform.scale
            transformed = [
                Vec3(v.x * sx.x + tx.x, v.y * sx.y + tx.y, v.z * sx.z + tx.z)
                for v in mesh.vertices
            ]
            for a, b, c in mesh.iter_triangles():
                normal = (transformed[b] - transformed[a]).cross(transformed[c] - transformed[a]).normalized()
                triangles.append((normal, transformed[a], transformed[b], transformed[c]))
        header = b"Deeper Exploration binary STL".ljust(80, b"\0")
        with path.open("wb") as stream:
            stream.write(header)
            stream.write(struct.pack("<I", len(triangles)))
            for normal, a, b, c in triangles:
                values = (
                    normal.x, normal.y, normal.z,
                    a.x, a.y, a.z, b.x, b.y, b.z, c.x, c.y, c.z,
                )
                stream.write(struct.pack("<12fH", *values, 0))


class PlyAdapter(AssetFormatAdapter):
    capabilities = FormatCapabilities(
        "ply", "Stanford Polygon", (".ply",), True, True, materials=False, uv=False
    )

    def read(self, path: Path) -> SceneDocument:
        with path.open("r", encoding="ascii", errors="strict") as stream:
            if stream.readline().strip() != "ply":
                raise ValueError("Missing PLY header")
            if stream.readline().strip() != "format ascii 1.0":
                raise ValueError("Reference adapter supports ASCII PLY; use Assimp for binary PLY")
            vertex_count = face_count = 0
            while True:
                line = stream.readline()
                if not line:
                    raise ValueError("Truncated PLY header")
                parts = line.split()
                if parts[:2] == ["element", "vertex"]:
                    vertex_count = int(parts[2])
                elif parts[:2] == ["element", "face"]:
                    face_count = int(parts[2])
                elif parts and parts[0] == "end_header":
                    break
            vertices = [Vec3(*map(float, stream.readline().split()[:3])) for _ in range(vertex_count)]
            faces = []
            for _ in range(face_count):
                parts = stream.readline().split()
                count = int(parts[0])
                faces.append(tuple(map(int, parts[1:count + 1])))
        document = SceneDocument(path.stem, path, [Mesh(path.stem, vertices, faces)], [Material("PLY Surface")])
        document.rebuild_default_hierarchy()
        document.metadata.update({"Format": "ASCII PLY", "Source": str(path)})
        return document

    def write(self, document: SceneDocument, path: Path) -> None:
        vertices: list[Vec3] = []
        faces: list[tuple[int, ...]] = []
        offset = 0
        for mesh in document.meshes:
            tx, sx = mesh.transform.translation, mesh.transform.scale
            vertices.extend(Vec3(v.x * sx.x + tx.x, v.y * sx.y + tx.y, v.z * sx.z + tx.z) for v in mesh.vertices)
            faces.extend(tuple(index + offset for index in face) for face in mesh.faces)
            offset += len(mesh.vertices)
        with path.open("w", encoding="ascii", newline="\n") as stream:
            stream.write("ply\nformat ascii 1.0\ncomment Deeper Exploration export\n")
            stream.write(f"element vertex {len(vertices)}\n")
            stream.write("property float x\nproperty float y\nproperty float z\n")
            stream.write(f"element face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n")
            for vertex in vertices:
                stream.write(f"{vertex.x:.9g} {vertex.y:.9g} {vertex.z:.9g}\n")
            for face in faces:
                stream.write(f"{len(face)} {' '.join(map(str, face))}\n")


def _assimp_runtime_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / ".assimp_runtime"
    workspace_root = Path(__file__).resolve().parents[2]
    return workspace_root / ".assimp_runtime"


_DLL_DIRECTORY_HANDLES: list[object] = []


def _add_dll_directory(directory: Path) -> None:
    directory_text = str(directory)
    os.environ["PATH"] = f"{directory_text};{os.environ.get('PATH', '')}"
    add_dll_directory = getattr(os, "add_dll_directory", None)
    if add_dll_directory is not None:
        _DLL_DIRECTORY_HANDLES.append(add_dll_directory(directory_text))


def ensure_assimp_runtime() -> bool:
    """Make a usable assimp.dll available to the pyassimp runtime.

    The Python package only needs a native DLL on PATH; this bootstrap keeps the
    feature working even when the host machine has no Visual Studio install.
    """
    for entry in os.environ.get("PATH", "").split(";"):
        candidate = Path(entry)
        if candidate.is_file() and "assimp" in candidate.name.lower() and candidate.suffix.lower() == ".dll":
            _add_dll_directory(candidate.parent)
            return True

    runtime_root = _assimp_runtime_dir()
    dlls = [item for item in runtime_root.rglob("*.dll") if "assimp" in item.name.lower()]
    if dlls:
        _add_dll_directory(dlls[0].parent)
        return True

    try:
        runtime_root.mkdir(parents=True, exist_ok=True)
        archive_url = "https://github.com/assimp/assimp/releases/download/v6.0.5/windows-x64-v6.0.5.zip"
        with urllib.request.urlopen(archive_url, context=ssl._create_unverified_context()) as response:
            archive = response.read()
        archive_path = runtime_root / "assimp_windows.zip"
        archive_path.write_bytes(archive)
        with zipfile.ZipFile(io.BytesIO(archive), "r") as bundle:
            bundle.extractall(runtime_root)
        release_dir = runtime_root / "Release"
        dll_candidates = [item for item in release_dir.rglob("*.dll") if "assimp" in item.name.lower()]
        if not dll_candidates:
            return False
        _add_dll_directory(dll_candidates[0].parent)
        return True
    except Exception:
        return False


class _AssimpImporterDescription(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("author", ctypes.c_char_p),
        ("maintainer", ctypes.c_char_p),
        ("comments", ctypes.c_char_p),
        ("flags", ctypes.c_uint),
        ("min_major", ctypes.c_uint),
        ("min_minor", ctypes.c_uint),
        ("max_major", ctypes.c_uint),
        ("max_minor", ctypes.c_uint),
        ("extensions", ctypes.c_char_p),
    ]


class _AssimpExporterDescription(ctypes.Structure):
    _fields_ = [
        ("format_id", ctypes.c_char_p),
        ("description", ctypes.c_char_p),
        ("extension", ctypes.c_char_p),
    ]


class AssimpAdapter:
    _BUILTIN_ADAPTERS = {".obj": ObjAdapter, ".stl": StlAdapter, ".ply": PlyAdapter}
    _PREFERRED_EXPORTERS = {
        ".gltf": "gltf2",
        ".glb": "glb2",
    }

    def __init__(self) -> None:
        if not ensure_assimp_runtime():
            raise RuntimeError("Assimp runtime is unavailable")
        try:
            import pyassimp
        except Exception as exc:  # pragma: no cover - runtime bootstrap path
            raise RuntimeError("The Python Assimp runtime is not available") from exc

        self._pyassimp = pyassimp
        library = pyassimp.core.AssimpLib.dll
        library.aiGetImportFormatCount.restype = ctypes.c_uint
        library.aiGetImportFormatDescription.argtypes = [ctypes.c_uint]
        library.aiGetImportFormatDescription.restype = ctypes.POINTER(_AssimpImporterDescription)
        library.aiGetExportFormatCount.restype = ctypes.c_size_t
        library.aiGetExportFormatDescription.argtypes = [ctypes.c_size_t]
        library.aiGetExportFormatDescription.restype = ctypes.POINTER(_AssimpExporterDescription)

        importers: dict[str, list[str]] = {}
        for index in range(library.aiGetImportFormatCount()):
            descriptor = library.aiGetImportFormatDescription(index).contents
            label = descriptor.name.decode("utf-8", errors="replace")
            extensions = descriptor.extensions.decode("ascii", errors="replace").split()
            for extension in extensions:
                importers.setdefault(f".{extension.lower().lstrip('.')}" , []).append(label)
        self._importers = set(importers)

        exporters: dict[str, list[tuple[str, str]]] = {}
        for index in range(library.aiGetExportFormatCount()):
            descriptor = library.aiGetExportFormatDescription(index).contents
            extension = f".{descriptor.extension.decode('ascii', errors='replace').lower().lstrip('.') }"
            exporters.setdefault(extension, []).append(
                (
                    descriptor.format_id.decode("ascii", errors="replace"),
                    descriptor.description.decode("utf-8", errors="replace"),
                )
            )

        self._exporters: dict[str, str] = {}
        for extension, options in exporters.items():
            preferred = self._PREFERRED_EXPORTERS.get(extension)
            self._exporters[extension] = next(
                (format_id for format_id, _label in options if format_id == preferred),
                options[0][0],
            )

        extensions = sorted(importers.keys() | exporters.keys())
        self.format_adapters = [
            _AssimpFormatAdapter(
                self,
                FormatCapabilities(
                    key=extension.lstrip("."),
                    label=(importers.get(extension) or [exporters[extension][0][1]])[0],
                    extensions=(extension,),
                    can_read=extension in importers,
                    can_write=extension in exporters,
                    hierarchy=True,
                    materials=True,
                    uv=True,
                    provider="Assimp",
                ),
            )
            for extension in extensions
        ]

    def read(self, path: Path) -> SceneDocument:
        builtin_type = self._BUILTIN_ADAPTERS.get(path.suffix.lower())
        if builtin_type is not None:
            return builtin_type().read(path)

        with self._pyassimp.load(str(path)) as scene:
            meshes: list[Mesh] = []
            materials: list[Material] = []
            for index, assimp_mesh in enumerate(getattr(scene, "meshes", [])):
                vertices = [Vec3(float(value[0]), float(value[1]), float(value[2])) for value in assimp_mesh.vertices]
                faces = [tuple(int(item) for item in face) for face in getattr(assimp_mesh, "faces", [])]
                normals = [
                    Vec3(float(value[0]), float(value[1]), float(value[2]))
                    for value in getattr(assimp_mesh, "normals", [])
                ]
                uvs: list[Vec2] = []
                face_uvs: list[tuple[int, ...]] = []
                texturecoords = getattr(assimp_mesh, "texturecoords", None)
                if texturecoords is not None and len(texturecoords):
                    uv_layer = texturecoords[0]
                    if uv_layer is not None:
                        uvs = [Vec2(float(value[0]), float(value[1])) for value in uv_layer]
                        face_uvs = [tuple(face) for face in faces]
                material_index = int(getattr(assimp_mesh, "materialindex", 0))
                face_materials = [material_index] * len(faces)
                meshes.append(
                    Mesh(
                        getattr(assimp_mesh, "name", "") or f"Assimp Mesh {index + 1}",
                        vertices,
                        faces,
                        normals=normals,
                        uvs=uvs,
                        face_uvs=face_uvs,
                        face_materials=face_materials,
                    )
                )
            for material in getattr(scene, "materials", []):
                name = getattr(material, "name", None) or f"Material {len(materials) + 1}"
                materials.append(Material(name))

            document = SceneDocument(
                path.stem,
                path,
                meshes or [Mesh(path.stem, [], [])],
                materials or [Material("Assimp Material")],
            )
            document.rebuild_default_hierarchy()
            document.metadata.update({"Format": f"Assimp {path.suffix.upper()}", "Source": str(path), "Provider": "Assimp"})
            return document

    def write(self, document: SceneDocument, path: Path) -> None:
        builtin_type = self._BUILTIN_ADAPTERS.get(path.suffix.lower())
        if builtin_type is not None:
            builtin_type().write(document, path)
            return

        extension = path.suffix.lower()
        format_id = self._exporters.get(extension)
        if format_id is None and extension == ".step":
            format_id = self._exporters.get(".stp")
        if format_id is None:
            raise ValueError(f"Assimp has no exporter for {extension or path.name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="deeper-exploration-assimp-") as folder:
            source = Path(folder) / "scene.obj"
            ObjAdapter().write(document, source)
            with self._pyassimp.load(str(source)) as scene:
                self._pyassimp.export(scene, str(path), file_type=format_id)


class OpenCascadeAdapter(AssetFormatAdapter):
    _FORMATS = {
        ".step": ("STEP AP203/AP214", "step"),
        ".stp": ("STEP AP203/AP214", "step"),
        ".iges": ("IGES", "iges"),
        ".igs": ("IGES", "iges"),
        ".brep": ("Open CASCADE BREP", "brep"),
        ".stl": ("STL", "stl"),
        ".gltf": ("glTF", "gltf"),
        ".glb": ("glTF binary", "gltf"),
        ".vrml": ("VRML", "vrml"),
        ".wrl": ("VRML", "vrml"),
    }

    def __init__(self, extension: str, assimp_runtime: AssimpAdapter | None = None) -> None:
        self.extension = extension
        self.assimp_runtime = assimp_runtime
        self.label, self.reader_kind = self._FORMATS[extension]
        writer_extension = ".stp" if extension == ".step" else extension
        can_write = bool(assimp_runtime and writer_extension in assimp_runtime._exporters)
        self.capabilities = FormatCapabilities(
            extension.lstrip("."),
            self.label,
            (extension,),
            True,
            can_write,
            hierarchy=True,
            materials=True,
            uv=True,
            provider="Open CASCADE / Assimp" if can_write else "Open CASCADE",
        )

    def read(self, path: Path) -> SceneDocument:
        try:
            shape = self._read_shape(path)
            return self._shape_to_document(path, shape)
        except Exception as cad_error:
            if self.assimp_runtime is None or path.suffix.lower() not in self.assimp_runtime._importers:
                raise ValueError(f"Open CASCADE could not import {path.name}: {cad_error}") from cad_error
            try:
                return self.assimp_runtime.read(path)
            except Exception as assimp_error:
                raise ValueError(
                    f"Open CASCADE fallback failed ({cad_error}); Assimp also failed ({assimp_error})"
                ) from assimp_error

    def _read_shape(self, path: Path):
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.IFSelect import IFSelect_ReturnStatus
        from OCP.IGESControl import IGESControl_Reader
        from OCP.STEPControl import STEPControl_Reader
        from OCP.StlAPI import StlAPI_Reader
        from OCP.TopoDS import TopoDS_Shape

        if self.reader_kind in {"step", "iges"}:
            reader = STEPControl_Reader() if self.reader_kind == "step" else IGESControl_Reader()
            if reader.ReadFile(str(path)) != IFSelect_ReturnStatus.IFSelect_RetDone:
                raise ValueError("CAD reader rejected the file header")
            if reader.TransferRoots() == 0:
                raise ValueError("File contains no transferable CAD roots")
            return reader.OneShape()
        if self.reader_kind == "brep":
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
                raise ValueError("BREP reader rejected the file")
            return shape
        if self.reader_kind == "stl":
            shape = TopoDS_Shape()
            if not StlAPI_Reader().Read(shape, str(path)):
                raise ValueError("Open CASCADE STL reader rejected the file")
            return shape
        return self._read_xcaf_mesh(path)

    def _read_xcaf_mesh(self, path: Path):
        from OCP.Message import Message_ProgressRange
        from OCP.RWGltf import RWGltf_CafReader
        from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
        from OCP.TDocStd import TDocStd_Document
        from OCP.VrmlAPI import VrmlAPI_CafReader
        from OCP.XCAFApp import XCAFApp_Application
        from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
        from OCP.OCP.collections import Sequence_TDF_Label

        application = XCAFApp_Application.GetApplication_s()
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        application.NewDocument(TCollection_ExtendedString("BinXCAF"), document)
        reader_type = RWGltf_CafReader if self.reader_kind == "gltf" else VrmlAPI_CafReader
        reader = reader_type()
        reader.SetDocument(document)
        if not reader.Perform(TCollection_AsciiString(str(path)), Message_ProgressRange()):
            raise ValueError("Open CASCADE scene-mesh reader rejected the file")
        shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(
            XCAFDoc_DocumentTool.ShapesLabel_s(document.Main())
        )
        labels = Sequence_TDF_Label()
        shape_tool.GetFreeShapes(labels)
        if labels.Length() == 0:
            raise ValueError("Imported scene contains no shapes")
        return XCAFDoc_ShapeTool.GetOneShape_s(labels)

    def _shape_to_document(self, path: Path, shape) -> SceneDocument:
        from OCP.BRep import BRep_Tool
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS

        BRepMesh_IncrementalMesh(shape, 0.5, False, 0.5, True).Perform()
        vertices: list[Vec3] = []
        faces: list[tuple[int, int, int]] = []
        explorer = TopExp_Explorer(shape, TopAbs_FACE)
        while explorer.More():
            face = TopoDS.Face(explorer.Current())
            location = TopLoc_Location()
            triangulation = BRep_Tool.Triangulation_s(face, location)
            if triangulation is not None:
                offset = len(vertices)
                transform = location.Transformation()
                for node_index in range(1, triangulation.NbNodes() + 1):
                    point = triangulation.Node(node_index).Transformed(transform)
                    vertices.append(Vec3(point.X(), point.Y(), point.Z()))
                for triangle_index in range(1, triangulation.NbTriangles() + 1):
                    a, b, c = triangulation.Triangle(triangle_index).Get()
                    if face.Orientation() == TopAbs_REVERSED:
                        b, c = c, b
                    faces.append((offset + a - 1, offset + b - 1, offset + c - 1))
            explorer.Next()

        if not faces:
            raise ValueError("CAD shape contains no tessellatable faces")
        mesh = Mesh(path.stem, vertices, faces, face_materials=[0] * len(faces))
        document = SceneDocument(path.stem, path, [mesh], [Material(f"{self.label} Surface")])
        document.rebuild_default_hierarchy()
        document.metadata.update({"Format": self.label, "Source": str(path), "Provider": "Open CASCADE"})
        return document

    def write(self, document: SceneDocument, path: Path) -> None:
        if self.assimp_runtime is None or not self.capabilities.can_write:
            raise ValueError(f"No active exporter for {path.suffix.lower()}")
        self.assimp_runtime.write(document, path)


class _AssimpFormatAdapter(AssetFormatAdapter):
    def __init__(self, runtime: AssimpAdapter, capabilities: FormatCapabilities) -> None:
        self.runtime = runtime
        self.capabilities = capabilities
        self.fallback: OpenCascadeAdapter | None = None

    def read(self, path: Path) -> SceneDocument:
        if not self.capabilities.can_read:
            raise ValueError(f"Assimp has no importer for {path.suffix.lower()}")
        try:
            return self.runtime.read(path)
        except Exception as assimp_error:
            if self.fallback is None:
                raise
            try:
                return self.fallback.read(path)
            except Exception as cad_error:
                raise ValueError(
                    f"Assimp import failed ({assimp_error}); Open CASCADE fallback failed ({cad_error})"
                ) from cad_error

    def write(self, document: SceneDocument, path: Path) -> None:
        if not self.capabilities.can_write:
            raise ValueError(f"Assimp has no exporter for {path.suffix.lower()}")
        self.runtime.write(document, path)


def _build_assimp_adapters() -> list[AssetFormatAdapter]:
    try:
        return AssimpAdapter().format_adapters
    except Exception:
        return []


class FormatRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, AssetFormatAdapter] = {}
        for adapter in (ObjAdapter(), StlAdapter(), PlyAdapter()):
            self.register(adapter)
        assimp_adapters = _build_assimp_adapters()
        assimp_by_extension: dict[str, _AssimpFormatAdapter] = {}
        for adapter in assimp_adapters:
            self.register(adapter)
            if isinstance(adapter, _AssimpFormatAdapter):
                for extension in adapter.capabilities.extensions:
                    assimp_by_extension[extension] = adapter
        for extension in OpenCascadeAdapter._FORMATS:
            assimp_adapter = assimp_by_extension.get(extension)
            runtime = assimp_adapter.runtime if assimp_adapter is not None else None
            cad_adapter = OpenCascadeAdapter(extension, runtime)
            if assimp_adapter is not None and extension not in {
                ".step", ".stp", ".iges", ".igs", ".brep", ".vrml", ".wrl"
            }:
                assimp_adapter.fallback = cad_adapter
                assimp_adapter.capabilities = replace(
                    assimp_adapter.capabilities,
                    provider="Assimp / Open CASCADE fallback",
                )
            else:
                self.register(cad_adapter)

    def register(self, adapter: AssetFormatAdapter) -> None:
        for extension in adapter.capabilities.extensions:
            self._adapters[extension.lower()] = adapter

    def adapter_for(self, path_or_extension: str | Path, *, write: bool = False) -> AssetFormatAdapter:
        filename = Path(path_or_extension).name.lower()
        suffix = next(
            (extension for extension in sorted(self._adapters, key=len, reverse=True) if filename.endswith(extension)),
            Path(path_or_extension).suffix.lower(),
        )
        if not suffix and isinstance(path_or_extension, str):
            suffix = "." + path_or_extension.lower().lstrip(".")
        adapter = self._adapters.get(suffix)
        if adapter is None:
            raise ValueError(f"No active format adapter for '{suffix or path_or_extension}'")
        capability = adapter.capabilities.can_write if write else adapter.capabilities.can_read
        if not capability:
            raise ValueError(f"The {adapter.capabilities.label} adapter cannot {'write' if write else 'read'} files")
        return adapter

    def read(self, path: Path) -> SceneDocument:
        return self.adapter_for(path).read(path)

    def write(self, document: SceneDocument, path: Path) -> None:
        self.adapter_for(path, write=True).write(document, path)

    def can_read(self, path_or_extension: str | Path) -> bool:
        try:
            self.adapter_for(path_or_extension)
            return True
        except ValueError:
            return False

    def can_write(self, path_or_extension: str | Path) -> bool:
        try:
            self.adapter_for(path_or_extension, write=True)
            return True
        except ValueError:
            return False

    @property
    def capabilities(self) -> list[FormatCapabilities]:
        unique = {id(adapter): adapter.capabilities for adapter in self._adapters.values()}
        return sorted(unique.values(), key=lambda item: item.label)

    @property
    def open_patterns(self) -> list[tuple[str, str]]:
        readable = [item for item in self.capabilities if item.can_read]
        all_patterns = " ".join(f"*{ext}" for item in readable for ext in item.extensions)
        result = [("Supported 3D assets", all_patterns)]
        result.extend((item.label, " ".join(f"*{ext}" for ext in item.extensions)) for item in readable)
        return result

    @property
    def save_patterns(self) -> list[tuple[str, str]]:
        writable = [item for item in self.capabilities if item.can_write]
        all_patterns = " ".join(f"*{ext}" for item in writable for ext in item.extensions)
        result = [("Supported export formats", all_patterns)]
        result.extend((item.label, " ".join(f"*{ext}" for ext in item.extensions)) for item in writable)
        return result
