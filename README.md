# Deeper Exploration

Author: **lpnskywalker**

Deeper Exploration is a Python desktop asset browser, inspector, and converter with an embedded Z-up OpenGL viewport and a progressive CPU ray-traced render view. It uses the active Assimp runtime to discover supported import/export extensions and renders the full indexed mesh on the GPU for interactive editing.

Format filters are read from the Assimp DLL at runtime. The bundled Assimp 6.0.5 build currently exposes 71 unique import extensions and 16 unique export extensions; other Assimp builds may expose a different set. Open CASCADE is a fallback for STEP, IGES, BREP, STL, glTF/GLB, and VRML imports. CAD solids are tessellated into triangles; exact BREP/NURBS, animation, and full scene semantics are not retained.

## Run the desktop app

Requirements: Python 3.11+ with Tk 8.6 (included with the standard Windows Python installer).

```powershell
python -m pip install -e .
python run_app.py
```

On Windows, the app downloads the Assimp DLL into the workspace on first launch if it is not already available; this needs internet access but not administrator privileges. Use the asset browser or **File → Open Asset** to choose any listed import format. Large STEP assemblies can take several minutes to transfer and tessellate, but load in the background.

Use **Render > Ray-Traced View** or press **F12** for the final-quality view. Its controls adjust orbit, elevation, camera distance, field of view, key-light direction/color/intensity, ambient light, exposure, samples, reflections, and the shadow-catching ground plane. Camera and lighting changes are mirrored in the interactive OpenGL viewport, and the finished render can be saved as PNG or JPEG.

The asset browser skips automatic thumbnail generation for models larger than 32 MB, images larger than 64 MB, and images above 40 megapixels. Existing cached previews are still shown, and skipped assets remain available to open normally.

## Build a Windows executable

With the project `.venv` set up, run:

```powershell
.\build_windows.ps1
```

The executable is `dist/DeeperExploration/DeeperExploration.exe`; the complete distributable is `dist/DeeperExploration-windows.zip`. Keep the executable beside its `_internal` directory; it is an onedir package, not a standalone single-file binary. MATLAB is not required.

## Headless conversion

```powershell
python run_cli.py formats
python run_cli.py inspect model.obj
python run_cli.py convert model.obj output.stl --scale 1000 --recalculate-normals
python run_cli.py batch C:\Assets C:\Converted --to glb --recursive --overwrite
```

Processing flags:

- `--scale`: uniform unit conversion.
- `--axes`: `Keep source`, `Y-up to Z-up`, `Z-up to Y-up`, or `Flip handedness`.
- `--reduce`: deterministic preview decimation percentage (0–95).
- `--recalculate-normals`: rebuild averaged vertex normals.
- `--overwrite`: allow replacement of existing output.
- `--no-validate`: skip the default read-back validation.

Writes are transactional: the adapter writes a temporary sibling file, validates it when Assimp also provides an importer for that extension, and then replaces the target. Export-only formats are reported as unvalidated rather than rejected.

## Test

```powershell
python -m unittest discover -s tests -v
python -m compileall -q src tests run_app.py run_cli.py
```

The tests cover OBJ/STL/PLY, GLB, and STEP round trips, runtime Assimp capability discovery, export-only formats, GPU mesh buffers, the ray-traced pipeline, post-write validation, axis conversion, normal generation, and reduction index integrity.

## Project map

```text
src/deep_explorer/
  app.py             Legacy-style desktop workspace and workflows
  opengl_viewport.py Full-resolution OpenGL viewport and ground grid
  render_view.py     Progressive ray-traced view and camera/light controls
  raytracer.py       BVH-accelerated CPU ray tracer
  viewport.py        Compatibility import for the viewport widget
  batch_dialog.py    Threaded batch conversion manager
  model.py           Canonical scene/material/mesh data model
  formats.py         Runtime Assimp discovery plus STEP/Open CASCADE adapter
  mesh_ops.py        Scale, axis, normals, preview reduction
  pipeline.py        Transactional conversion and batch orchestration
  cli.py             Headless converter
tests/
  test_core.py       Round-trip and processing tests
```

## Scope

This Python/Tkinter implementation is the active path. It requires the dependencies in `pyproject.toml`, but does not require Qt6 or a system C++ toolchain.

The older C++ subtree under [cpp/](cpp/README.md) remains a legacy/experimental prototype and is not required for development or shipping this workflow. See [ARCHITECTURE.md](ARCHITECTURE.md) and [FORMAT_SUPPORT.md](FORMAT_SUPPORT.md) for the design notes and format boundary decisions.

## Native C++ implementation

The native C++ code under [cpp/](cpp/README.md) is kept only as a reference prototype. It is no longer the active dependency path for this repository, and it is not required to run or extend the working Python app.

See [SDK_GUIDE.md](SDK_GUIDE.md) for current acquisition and licensing guidance for Assimp/3DS, Autodesk FBX SDK, Open CASCADE, ODA Drawings, OpenUSD, and OpenImageIO.
