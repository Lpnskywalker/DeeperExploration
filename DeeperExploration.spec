from pathlib import Path

project_root = Path(SPECPATH)
site_packages = Path(__import__("sys").executable).parent.parent / "Lib" / "site-packages"
assimp_dlls = list((project_root / ".assimp_runtime").rglob("assimp*.dll"))
if not assimp_dlls:
    raise FileNotFoundError("Assimp DLL not found under .assimp_runtime")
cadquery_libraries = list((site_packages / "cadquery_ocp.libs").glob("*.dll"))
vtk_libraries = list((site_packages / "vtk.libs").glob("*.dll"))
if not cadquery_libraries:
    raise FileNotFoundError("Open CASCADE DLLs not found in the active Python environment")

assimp_python = project_root / "cpp" / ".deps" / "assimp-src" / "port" / "PyAssimp"
search_paths = [str(project_root), str(project_root / "src")]
if assimp_python.is_dir():
    search_paths.append(str(assimp_python))

data_files = [(str(project_root / "assets"), "assets")]
if (project_root / "samples").is_dir():
    data_files.append((str(project_root / "samples"), "samples"))

analysis = Analysis(
    [str(project_root / "run_app.py")],
    pathex=search_paths,
    binaries=(
        [(str(assimp_dlls[0]), ".assimp_runtime/Release")]
        + [(str(library), "cadquery_ocp.libs") for library in cadquery_libraries]
        + [(str(library), "vtk.libs") for library in vtk_libraries]
    ),
    datas=data_files,
    hiddenimports=[
        "deep_explorer.opengl_viewport",
        "deep_explorer.raytracer",
        "deep_explorer.render_view",
        "OpenGL.GL",
        "OpenGL.GLU",
        "OpenGL.platform.win32",
        "pyassimp",
        "pyopengltk.win32",
        "OCP.BRep",
        "OCP.BRepMesh",
        "OCP.BRepTools",
        "OCP.BinTools",
        "OCP.IFSelect",
        "OCP.IGESControl",
        "OCP.Message",
        "OCP.OCP.collections",
        "OCP.RWGltf",
        "OCP.STEPControl",
        "OCP.StlAPI",
        "OCP.TCollection",
        "OCP.TDocStd",
        "OCP.TopAbs",
        "OCP.TopExp",
        "OCP.TopLoc",
        "OCP.TopoDS",
        "OCP.VrmlAPI",
        "OCP.XCAFApp",
        "OCP.XCAFDoc",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["fast_simplification"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)

executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="DeeperExploration",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(project_root / "assets" / "app_icon.ico"),
    disable_windowed_traceback=False,
)

collection = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DeeperExploration",
)
