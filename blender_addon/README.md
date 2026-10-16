# Deeper Exploration Blender add-on

The add-on provides a native Blender sidebar for the Python conversion backend.
It runs Assimp and Open CASCADE in the project's virtual environment rather than
loading their native libraries into Blender.

Universal imports are converted to a temporary Wavefront OBJ and loaded with
Blender's native OBJ importer. Conversion-only jobs can still target every
writable format reported by the backend.

Both import buttons open a source-file chooser. Existing OBJ files are imported
directly; all other supported source formats are converted to OBJ automatically.

Autodesk `.max` is the exception: when the official **Autodesk MAX Importer**
extension is installed, MAX files are sent directly to its `import_scene.max`
operator without conversion. The Blender sidebar reports whether that companion
extension is ready and links to its official installation page when it is absent.

## Development installation

Install `deeper_exploration_blender.zip` from Blender's Add-ons preferences. The
local project and `.venv` are detected automatically when the repository is in
`Documents/DeeperExploration`. Other installations can select both paths in the
add-on preferences.

The UI appears under **3D Viewport → Sidebar → Deeper Exploration** and under
**File → Import → Deeper Exploration (Universal)**.
