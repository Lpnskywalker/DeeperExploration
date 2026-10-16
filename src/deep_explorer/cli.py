from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .formats import FormatRegistry
from .mesh_ops import MeshProcessOptions
from .pipeline import ConversionOptions, ConversionPipeline, discover_assets


def _options(arguments: argparse.Namespace) -> ConversionOptions:
    return ConversionOptions(
        MeshProcessOptions(
            scale=arguments.scale,
            axis_conversion=arguments.axes,
            recalculate_normals=arguments.recalculate_normals,
            reduction_percent=arguments.reduce,
        ),
        overwrite=arguments.overwrite,
        validate_after_write=not arguments.no_validate,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deeper-exploration-cli", description="Headless asset conversion")
    subparsers = parser.add_subparsers(dest="command", required=True)

    formats = subparsers.add_parser("formats", help="List active format adapters")
    formats.set_defaults(action="formats")

    inspect = subparsers.add_parser("inspect", help="Inspect a supported 3D asset")
    inspect.add_argument("source", type=Path)
    inspect.set_defaults(action="inspect")

    convert = subparsers.add_parser("convert", help="Convert one asset")
    convert.add_argument("source", type=Path)
    convert.add_argument("destination", type=Path)
    _add_processing_options(convert)
    convert.set_defaults(action="convert")

    batch = subparsers.add_parser("batch", help="Convert all supported assets in a folder")
    batch.add_argument("source_directory", type=Path)
    batch.add_argument("output_directory", type=Path)
    batch.add_argument("--to", required=True, help="Output extension supported by the active format runtime")
    batch.add_argument("--recursive", action="store_true")
    _add_processing_options(batch)
    batch.set_defaults(action="batch")
    return parser


def _add_processing_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument(
        "--axes", default="Keep source",
        choices=("Keep source", "Y-up to Z-up", "Z-up to Y-up", "Flip handedness"),
    )
    parser.add_argument("--reduce", type=float, default=0.0, metavar="PERCENT")
    parser.add_argument("--recalculate-normals", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--no-validate", action="store_true")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    registry = FormatRegistry()
    pipeline = ConversionPipeline(registry)

    if args.action == "formats":
        print("FORMAT  READ  WRITE  PROVIDER")
        for item in registry.capabilities:
            print(f"{item.key.upper():<7} {'yes' if item.can_read else 'no':<5} {'yes' if item.can_write else 'no':<6} {item.provider}")
        return 0

    if args.action == "inspect":
        try:
            document = registry.read(args.source)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Name: {document.name}")
        print(f"Meshes: {len(document.meshes)}")
        print(f"Vertices: {document.vertex_count}")
        print(f"Triangles: {document.triangle_count}")
        print(f"Materials: {len(document.materials)}")
        return 0

    if args.action == "convert":
        result = pipeline.convert(args.source, args.destination, _options(args))
        print(f"{'OK' if result.success else 'FAILED'}: {result.source} -> {result.destination}: {result.message}")
        return 0 if result.success else 2

    if not registry.can_write(args.to):
        parser.error(f"no active exporter for '{args.to}'")
    output_extension = args.to.lower().lstrip(".")
    sources = discover_assets(args.source_directory, args.recursive, registry)
    if not sources:
        print("No assets matched active format adapters", file=sys.stderr)
        return 1
    failures = 0
    for result in pipeline.batch(sources, args.output_directory, output_extension, _options(args)):
        print(f"{'OK' if result.success else 'FAILED'}: {result.source.name}: {result.message}")
        failures += not result.success
    return 2 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
