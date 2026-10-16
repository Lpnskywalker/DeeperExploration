from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from deep_explorer.blender_worker import conversion_options_from_request, convert_request
from deep_explorer.pipeline import ConversionResult


class _RecordingPipeline:
    def __init__(self) -> None:
        self.call: tuple[Path, Path, object] | None = None

    def convert(self, source: Path, destination: Path, options: object) -> ConversionResult:
        self.call = (source, destination, options)
        return ConversionResult(source, destination, True, "Converted for Blender", 12, 4)


class BlenderWorkerTests(unittest.TestCase):
    def test_request_maps_all_processing_options(self) -> None:
        options = conversion_options_from_request(
            {
                "mesh": {
                    "scale": 2.5,
                    "axis_conversion": "Y-up to Z-up",
                    "recalculate_normals": True,
                    "reduction_percent": 35,
                },
                "overwrite": True,
                "validate_after_write": False,
            }
        )
        self.assertEqual(options.mesh.scale, 2.5)
        self.assertEqual(options.mesh.axis_conversion, "Y-up to Z-up")
        self.assertTrue(options.mesh.recalculate_normals)
        self.assertEqual(options.mesh.reduction_percent, 35)
        self.assertTrue(options.overwrite)
        self.assertFalse(options.validate_after_write)

    def test_conversion_response_is_json_ready(self) -> None:
        pipeline = _RecordingPipeline()
        response = convert_request(
            {
                "schema_version": 1,
                "source": "source.obj",
                "destination": "target.obj",
            },
            pipeline,  # type: ignore[arg-type]
        )
        self.assertTrue(response["success"])
        self.assertEqual(response["vertices"], 12)
        self.assertEqual(response["triangles"], 4)
        self.assertIsNotNone(pipeline.call)

    def test_invalid_axis_conversion_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported axis"):
            conversion_options_from_request({"mesh": {"axis_conversion": "Sideways"}})

    def test_real_sample_converts_to_blender_obj(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / "triangle_source.obj"
            sample.write_text(
                "o Triangle\n"
                "v 0 0 0\n"
                "v 1 0 0\n"
                "v 0 1 0\n"
                "f 1 2 3\n",
                encoding="utf-8",
            )
            destination = Path(folder) / "angle_bracket.obj"
            response = convert_request(
                {
                    "schema_version": 1,
                    "source": str(sample),
                    "destination": str(destination),
                }
            )
            self.assertTrue(response["success"], response["message"])
            self.assertTrue(destination.is_file())
            self.assertGreater(response["triangles"], 0)


if __name__ == "__main__":
    unittest.main()
