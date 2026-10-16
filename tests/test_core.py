from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from deep_explorer.assimp_adapter import AssimpAdapter
from deep_explorer.formats import FormatRegistry
from deep_explorer.mesh_ops import MeshProcessOptions, process_mesh
from deep_explorer.model import Mesh, SceneDocument, Vec3, make_demo_scene
from deep_explorer.pipeline import ConversionOptions, ConversionPipeline
from deep_explorer.raytracer import CameraSettings, LightingSettings, RayTraceSettings, RayTracer
from deep_explorer.viewport import Viewport3D


class FormatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = FormatRegistry()
        self.scene = make_demo_scene()

    def test_obj_round_trip_preserves_triangle_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assembly.obj"
            self.registry.write(self.scene, path)
            loaded = self.registry.read(path)
            self.assertEqual(loaded.triangle_count, self.scene.triangle_count)
            self.assertEqual(loaded.vertex_count, self.scene.vertex_count)

    def test_obj_round_trip_preserves_corner_uv_and_normal_indices(self) -> None:
        source = """o TexturedTriangle
v 0 0 0
v 1 0 0
v 0 1 0
vt 0 0
vt 1 0
vt 0 1
vn 0 0 1
usemtl Surface
f 1/1/1 2/2/1 3/3/1
"""
        with tempfile.TemporaryDirectory() as folder:
            input_path = Path(folder) / "textured.obj"
            output_path = Path(folder) / "roundtrip.obj"
            input_path.write_text(source, encoding="utf-8")
            document = self.registry.read(input_path)
            self.registry.write(document, output_path)
            loaded = self.registry.read(output_path)
            self.assertEqual(loaded.meshes[0].face_uvs, [(0, 1, 2)])
            self.assertEqual(loaded.meshes[0].face_normals, [(0, 0, 0)])

    def test_assimp_runtime_supports_python_import_and_export(self) -> None:
        adapter = AssimpAdapter()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "assimp_roundtrip.obj"
            target = Path(folder) / "assimp_roundtrip.stl"
            self.registry.write(self.scene, source)
            adapter.read(source)
            adapter.write(self.scene, target)
            self.assertTrue(target.exists())

    def test_binary_stl_round_trip_preserves_triangles(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assembly.stl"
            self.registry.write(self.scene, path)
            loaded = self.registry.read(path)
            self.assertEqual(loaded.triangle_count, self.scene.triangle_count)
            self.assertGreater(loaded.vertex_count, 0)

    def test_ply_round_trip_preserves_polygon_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assembly.ply"
            self.registry.write(self.scene, path)
            loaded = self.registry.read(path)
            self.assertEqual(sum(len(mesh.faces) for mesh in loaded.meshes), sum(len(mesh.faces) for mesh in self.scene.meshes))

    def test_pipeline_converts_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, destination = root / "source.obj", root / "output.stl"
            self.registry.write(self.scene, source)
            result = ConversionPipeline(self.registry).convert(
                source, destination,
                ConversionOptions(MeshProcessOptions(scale=10.0, recalculate_normals=True)),
            )
            self.assertTrue(result.success, result.message)
            self.assertTrue(destination.is_file())

    def test_assimp_dynamic_formats_export_and_import_glb(self) -> None:
        glb = next((item for item in self.registry.capabilities if ".glb" in item.extensions), None)
        if glb is None or not glb.can_read or not glb.can_write:
            self.skipTest("The active Assimp runtime has no GLB importer/exporter")
        assxml = next((item for item in self.registry.capabilities if ".assxml" in item.extensions), None)
        self.assertIsNotNone(assxml)
        self.assertFalse(assxml.can_read)
        self.assertTrue(assxml.can_write)
        self.assertTrue(self.registry.can_read(Path("sample.mesh.xml")))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assembly.glb"
            self.registry.write(self.scene, path)
            loaded = self.registry.read(path)
            self.assertEqual(loaded.triangle_count, self.scene.triangle_count)

    def test_assimp_export_only_format_skips_readback_validation(self) -> None:
        capability = next((item for item in self.registry.capabilities if ".assxml" in item.extensions), None)
        if capability is None or not capability.can_write or capability.can_read:
            self.skipTest("The active Assimp runtime has no export-only ASSXML format")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.obj"
            target = Path(folder) / "result.assxml"
            self.registry.write(self.scene, source)
            result = ConversionPipeline(self.registry).convert(source, target)
            self.assertTrue(result.success, result.message)
            self.assertTrue(target.is_file())

    def test_step_ap214_import_tessellates_brep(self) -> None:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.IFSelect import IFSelect_ReturnStatus
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "box.step"
            writer = STEPControl_Writer()
            writer.Transfer(BRepPrimAPI_MakeBox(10, 20, 30).Shape(), STEPControl_AsIs)
            self.assertEqual(writer.Write(str(path)), IFSelect_ReturnStatus.IFSelect_RetDone)

            document = self.registry.read(path)

        self.assertEqual(document.metadata["Provider"], "Open CASCADE")
        self.assertGreater(document.triangle_count, 0)

    def test_opencascade_fallback_reads_iges_brep_vrml_and_gltf(self) -> None:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.BRepTools import BRepTools
        from OCP.IGESControl import IGESControl_Writer
        from OCP.STEPControl import STEPControl_AsIs
        from deep_explorer.formats import OpenCascadeAdapter

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
            brep = root / "box.brep"
            BRepTools.Write_s(shape, str(brep))
            self.assertGreater(self.registry.read(brep).triangle_count, 0)

            iges = root / "box.igs"
            writer = IGESControl_Writer("MM", 0)
            writer.AddShape(shape)
            writer.ComputeModel()
            self.assertTrue(writer.Write(str(iges)))
            self.assertGreater(self.registry.read(iges).triangle_count, 0)

            stl = root / "scene.stl"
            self.registry.write(self.scene, stl)
            assimp_stl = self.registry.adapter_for(stl)
            with patch.object(assimp_stl.runtime, "read", side_effect=ValueError("forced Assimp failure")):
                self.assertEqual(assimp_stl.read(stl).triangle_count, self.scene.triangle_count)

            glb = root / "scene.glb"
            self.registry.write(self.scene, glb)
            assimp_glb = self.registry.adapter_for(glb)
            with patch.object(assimp_glb.runtime, "read", side_effect=ValueError("forced Assimp failure")):
                self.assertEqual(assimp_glb.read(glb).triangle_count, self.scene.triangle_count)

            vrml = root / "triangle.wrl"
            vrml.write_text(
                "#VRML V2.0 utf8\n"
                "Shape { geometry IndexedFaceSet { coord Coordinate "
                "{ point [0 0 0, 10 0 0, 0 10 0] } coordIndex [0, 1, 2, -1] } }\n",
                encoding="utf-8",
            )
            self.assertGreater(OpenCascadeAdapter(".wrl").read(vrml).triangle_count, 0)


class MeshOperationTests(unittest.TestCase):
    def test_ground_grid_spacing_scales_with_model_extent(self) -> None:
        self.assertEqual(Viewport3D._grid_spacing(1740.0), 200.0)
        self.assertEqual(Viewport3D._grid_spacing(10.0), 1.0)

    def test_perspective_clip_planes_retain_depth_precision_when_zoomed_out(self) -> None:
        near_plane, far_plane = Viewport3D._perspective_clip_planes(10.0, 560.0)
        self.assertGreater(near_plane, 500.0)
        self.assertLess(far_plane / near_plane, 1.1)

        close_near, close_far = Viewport3D._perspective_clip_planes(10.0, 5.0)
        self.assertGreater(close_near, 0.0)
        self.assertGreater(close_far, close_near)

    def test_pan_speed_tracks_zoom_and_projection(self) -> None:
        fitted = Viewport3D._pan_units_per_pixel(10.0, 1.0, 500, True)
        zoomed_in = Viewport3D._pan_units_per_pixel(10.0, 4.0, 500, True)
        orthographic = Viewport3D._pan_units_per_pixel(10.0, 1.0, 500, False)

        self.assertAlmostEqual(fitted / zoomed_in, 4.0)
        self.assertGreater(fitted, 0.0)
        self.assertGreater(orthographic, 0.0)

    def test_gpu_mesh_data_keeps_all_faces(self) -> None:
        side = 70
        vertices = [Vec3(float(x), float(y), 0.0) for y in range(side) for x in range(side)]
        faces = []
        for y in range(side - 1):
            for x in range(side - 1):
                first = y * side + x
                faces.extend(((first, first + 1, first + side + 1), (first, first + side + 1, first + side)))
        mesh = Mesh("dense surface", vertices, faces)
        document = SceneDocument("dense scene", meshes=[mesh])

        render_data = Viewport3D.prepare_mesh_data(document)

        self.assertEqual(len(render_data), 1)
        self.assertEqual(len(render_data[0].indices) // 3, len(faces))
        self.assertEqual(len(mesh.faces), len(faces))
        self.assertEqual(len(mesh.vertices), len(vertices))
        self.assertEqual(render_data[0].bounds, ((0.0, 0.0, 0.0), (side - 1.0, side - 1.0, 0.0)))

    def test_ray_tracer_renders_geometry_with_lighting_and_ground(self) -> None:
        tracer = RayTracer(Viewport3D.prepare_mesh_data(make_demo_scene()))
        image = tracer.render(
            CameraSettings(),
            LightingSettings(),
            RayTraceSettings(width=64, height=48, samples=1, max_bounces=1),
        )

        self.assertEqual(image.size, (64, 48))
        self.assertEqual(image.mode, "RGB")
        self.assertGreater(max(high - low for low, high in image.getextrema()), 50)

    def test_ray_tracer_camera_uses_positive_z_as_world_up(self) -> None:
        tracer = RayTracer(Viewport3D.prepare_mesh_data(make_demo_scene()))
        origins, directions = tracer._camera_rays(CameraSettings(yaw=0.0, pitch=0.0), 3, 3, np.asarray([1]), 0)
        center_ray = directions[1]

        self.assertAlmostEqual(float(center_ray[0]), 0.0, places=6)
        self.assertGreater(float(center_ray[1]), 0.99)
        self.assertAlmostEqual(float(center_ray[2]), 0.0, places=6)
        self.assertLess(float(origins[1, 1]), float(tracer.minimum[1]))

    def test_axis_conversion_and_reduction_produce_valid_indices(self) -> None:
        mesh = Mesh(
            "quad strip",
            [Vec3(0, 0, 0), Vec3(1, 0, 0), Vec3(1, 1, 0), Vec3(0, 1, 0), Vec3(2, 0, 0), Vec3(2, 1, 0)],
            [(0, 1, 2), (0, 2, 3), (1, 4, 5), (1, 5, 2)],
        )
        process_mesh(mesh, MeshProcessOptions(axis_conversion="Y-up to Z-up", reduction_percent=50, recalculate_normals=True))
        self.assertEqual(len(mesh.faces), 2)
        self.assertTrue(all(0 <= index < len(mesh.vertices) for face in mesh.faces for index in face))
        self.assertEqual(len(mesh.normals), len(mesh.vertices))


if __name__ == "__main__":
    unittest.main()
