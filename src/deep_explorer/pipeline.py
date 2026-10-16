from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
import os
import tempfile
from typing import Callable, Iterable

from .formats import FormatRegistry
from .mesh_ops import MeshProcessOptions, process_mesh
from .model import SceneDocument


@dataclass(slots=True)
class ConversionOptions:
    mesh: MeshProcessOptions = field(default_factory=MeshProcessOptions)
    overwrite: bool = False
    validate_after_write: bool = True


@dataclass(slots=True)
class ConversionResult:
    source: Path
    destination: Path
    success: bool
    message: str
    vertices: int = 0
    triangles: int = 0


class ConversionPipeline:
    def __init__(self, registry: FormatRegistry | None = None) -> None:
        self.registry = registry or FormatRegistry()

    def convert(
        self,
        source: Path,
        destination: Path,
        options: ConversionOptions | None = None,
    ) -> ConversionResult:
        options = options or ConversionOptions()
        source, destination = Path(source), Path(destination)
        if not source.is_file():
            return ConversionResult(source, destination, False, "Source file does not exist")
        if destination.exists() and not options.overwrite:
            return ConversionResult(source, destination, False, "Destination exists (use overwrite)")
        try:
            document = self.registry.read(source)
            processed = deepcopy(document)
            for mesh in processed.meshes:
                process_mesh(mesh, options.mesh)
            destination.parent.mkdir(parents=True, exist_ok=True)
            validated = self._atomic_write(processed, destination, options.validate_after_write)
            if validated is not None:
                if processed.triangle_count and not validated.triangle_count:
                    raise ValueError("Validation failed: output contains no triangles")
            message = "Converted successfully"
            if options.validate_after_write and not self.registry.can_read(destination):
                message = "Exported successfully; no matching importer is available for read-back validation"
            return ConversionResult(
                source, destination, True, message,
                processed.vertex_count, processed.triangle_count,
            )
        except Exception as exc:  # conversion boundary returns structured failures
            return ConversionResult(source, destination, False, str(exc))

    def _atomic_write(
        self,
        document: SceneDocument,
        destination: Path,
        validate: bool,
    ) -> SceneDocument | None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.stem}-", suffix=destination.suffix, dir=destination.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            self.registry.write(document, temporary)
            validated = self.registry.read(temporary) if validate and self.registry.can_read(temporary) else None
            if validated is not None and document.triangle_count and not validated.triangle_count:
                raise ValueError("Validation failed: temporary output contains no triangles")
            os.replace(temporary, destination)
            return validated
        finally:
            temporary.unlink(missing_ok=True)

    def batch(
        self,
        sources: Iterable[Path],
        output_directory: Path,
        output_extension: str,
        options: ConversionOptions | None = None,
        progress: Callable[[int, int, ConversionResult], None] | None = None,
    ) -> list[ConversionResult]:
        items = list(sources)
        results: list[ConversionResult] = []
        extension = "." + output_extension.lower().lstrip(".")
        for index, source in enumerate(items, 1):
            destination = output_directory / f"{source.stem}{extension}"
            result = self.convert(source, destination, options)
            results.append(result)
            if progress:
                progress(index, len(items), result)
        return results


def discover_assets(directory: Path, recursive: bool, registry: FormatRegistry) -> list[Path]:
    iterator = directory.rglob("*") if recursive else directory.glob("*")
    return sorted(path for path in iterator if path.is_file() and registry.can_read(path))
