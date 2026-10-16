"""Headless JSON bridge used by the Deeper Exploration Blender add-on.

The worker runs in the application's Python environment so Blender never has
to load Assimp, Open CASCADE, or their native libraries into its own process.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Any

from .formats import FormatRegistry
from .mesh_ops import MeshProcessOptions
from .pipeline import ConversionOptions, ConversionPipeline


SCHEMA_VERSION = 1
AXIS_CONVERSIONS = {
    "Keep source",
    "Y-up to Z-up",
    "Z-up to Y-up",
    "Flip handedness",
}


def describe_formats(registry: FormatRegistry | None = None) -> dict[str, Any]:
    registry = registry or FormatRegistry()
    formats: list[dict[str, Any]] = []
    for capability in registry.capabilities:
        item = asdict(capability)
        item["extensions"] = list(capability.extensions)
        formats.append(item)
    return {
        "schema_version": SCHEMA_VERSION,
        "success": True,
        "formats": formats,
        "readable_extensions": sorted(
            {extension for item in registry.capabilities if item.can_read for extension in item.extensions}
        ),
        "writable_extensions": sorted(
            {extension for item in registry.capabilities if item.can_write for extension in item.extensions}
        ),
    }


def conversion_options_from_request(request: dict[str, Any]) -> ConversionOptions:
    mesh = request.get("mesh", {})
    axes = str(mesh.get("axis_conversion", "Keep source"))
    if axes not in AXIS_CONVERSIONS:
        raise ValueError(f"Unsupported axis conversion: {axes}")
    scale = float(mesh.get("scale", 1.0))
    reduction = float(mesh.get("reduction_percent", 0.0))
    if scale <= 0:
        raise ValueError("Scale must be greater than zero")
    if not 0.0 <= reduction <= 95.0:
        raise ValueError("Reduction percent must be between 0 and 95")
    return ConversionOptions(
        mesh=MeshProcessOptions(
            scale=scale,
            axis_conversion=axes,
            recalculate_normals=bool(mesh.get("recalculate_normals", False)),
            reduction_percent=reduction,
        ),
        overwrite=bool(request.get("overwrite", False)),
        validate_after_write=bool(request.get("validate_after_write", True)),
    )


def convert_request(
    request: dict[str, Any],
    pipeline: ConversionPipeline | None = None,
) -> dict[str, Any]:
    if int(request.get("schema_version", SCHEMA_VERSION)) != SCHEMA_VERSION:
        raise ValueError("Unsupported Blender bridge schema version")
    source_text = request.get("source")
    destination_text = request.get("destination")
    if not source_text or not destination_text:
        raise ValueError("Both source and destination paths are required")
    source = Path(str(source_text)).expanduser().resolve()
    destination = Path(str(destination_text)).expanduser().resolve()
    if source == destination:
        raise ValueError("Source and destination must be different files")

    result = (pipeline or ConversionPipeline()).convert(
        source,
        destination,
        conversion_options_from_request(request),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "success": result.success,
        "source": str(result.source),
        "destination": str(result.destination),
        "message": result.message,
        "vertices": result.vertices,
        "triangles": result.triangles,
    }


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Worker request must be a JSON object")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deeper Exploration Blender backend worker")
    subparsers = parser.add_subparsers(dest="command", required=True)

    formats = subparsers.add_parser("formats", help="Describe the active format registry")
    formats.add_argument("--output", required=True, type=Path)

    convert = subparsers.add_parser("convert", help="Run one conversion request")
    convert.add_argument("--request", required=True, type=Path)
    convert.add_argument("--output", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.command == "formats":
            response = describe_formats()
        else:
            response = convert_request(_read_json(arguments.request))
        _write_json(arguments.output, response)
        return 0 if response.get("success") else 2
    except Exception as exc:
        response = {
            "schema_version": SCHEMA_VERSION,
            "success": False,
            "message": str(exc),
        }
        try:
            _write_json(arguments.output, response)
        except Exception:
            print(json.dumps(response), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
