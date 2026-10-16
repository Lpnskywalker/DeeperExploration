# SDK acquisition guide

Verified against vendor and package documentation on October 15, 2026. Recheck licenses and supported compilers before every product release; this is engineering guidance, not legal advice.

## Start with this toolchain

| Component | Obtain it from | Purpose | License/deployment checkpoint |
|---|---|---|---|
| Visual Studio 2022 | Visual Studio Installer | MSVC compiler, Windows SDK, debugger | Select **Desktop development with C++** |
| Qt 6 | [Qt Online Installer](https://doc.qt.io/qt-6/get-and-install-qt.html) | Native desktop shell | Choose commercial Qt or comply with the applicable LGPL/GPL terms from the start |
| CMake + Ninja | Visual Studio Installer or upstream packages | Reproducible builds | Use the same architecture as the Qt kit |
| vcpkg | [Microsoft vcpkg](https://learn.microsoft.com/vcpkg/) | Open-source C/C++ dependencies | Commit the manifest/baseline; cache binaries in CI |
| Assimp | Included in `cpp/vcpkg.json` | 3DS and broad polygon interchange | Permissive library; audit licenses of transitive dependencies |

Qt's installer is the easiest desktop route. Install an MSVC 2022 64-bit Qt kit that matches the compiler used for every C++ dependency. Before distributing a proprietary product, decide between a commercial Qt license and a compliant dynamic-link LGPL deployment; Qt's own [licensing overview](https://www.qt.io/development/qt-framework/qt-licensing) should be reviewed with counsel.

## 3DS: use Assimp first

You do **not** need the 3ds Max SDK for `.3ds` interchange. The 3DS file format is a legacy polygon format, and Assimp currently supplies both an importer and exporter.

The repository already declares Assimp. With `VCPKG_ROOT` set, configuring the `windows-msvc` preset installs it. The equivalent manual commands are:

```powershell
cd cpp
vcpkg add port assimp
cmake --preset windows-msvc -DQt6_ROOT="C:\Qt\6.12.0\msvc2022_64"
cmake --build --preset windows-msvc
```

The native format dialog detects whether the linked Assimp build actually contains the 3DS exporter. Treat 3DS as mesh/basic-material interchange: it is an old, constrained format and is not a suitable preservation target for modern PBR materials, CAD topology, large scenes, rigs, or rich metadata.

Use the **3ds Max SDK** only if you intend to build a plug-in that runs inside 3ds Max or must read native `.max` project files. It is not needed for `.3ds` files, and `.max` is not a general interchange format.

## FBX: Autodesk FBX SDK

For production FBX support, download the free C++ SDK from the [Autodesk Platform Services FBX SDK page](https://aps.autodesk.com/developer/overview/fbx-sdk). As of this guide, Autodesk lists FBX SDK 2020.3.11 packages including a Visual Studio 2022 Windows build.

Recommended workflow:

1. Download the build matching the compiler and architecture used by Qt.
2. Install it in a versioned, machine-wide SDK directory outside the repository.
3. Keep its installer and EULA out of source control.
4. Point a local CMake cache variable such as `FBXSDK_ROOT` at that directory.
5. Build a separate `format-worker-fbx` process that links the SDK; do not load it directly into the main UI process.
6. Test ASCII/binary FBX, multiple takes, pivots, pre/post rotations, skin clusters, blend shapes, embedded/external textures, custom properties, units, and axes.
7. Review the accompanying EULA for redistribution requirements before shipping its runtime libraries.

Assimp can remain a convenient FBX fallback, but its own documentation labels export coverage as experimental. Route fidelity-critical FBX jobs to Autodesk's SDK and report any feature that the target format or adapter drops.

## STEP and IGES: Open CASCADE Technology

Use Open CASCADE Technology (OCCT) for exact CAD topology, BREP/NURBS, assemblies, colors, names, layers, units, and controlled tessellation. Do not route STEP/IGES through a polygon-only representation if round-trip CAD fidelity matters.

For a reproducible Windows setup, enable the optional vcpkg feature:

```powershell
cmake --preset windows-msvc -DQt6_ROOT="C:\Qt\6.12.0\msvc2022_64" -DVCPKG_MANIFEST_FEATURES="cad"
```

Or add it permanently:

```powershell
vcpkg add port opencascade
```

The upstream alternative is the [official OCCT source and documentation portal](https://dev.opencascade.org/doc/overview/html/). Build OCCT and all of its dependencies with the same MSVC runtime as the application. Put OCCT in an isolated CAD worker because its data model and failure modes are distinct from polygon import.

## glTF and GLB

The current C++ build enables glTF/GLB through Assimp. For a tightly controlled production route, add a dedicated glTF adapter using cgltf or the Khronos glTF tooling, plus meshoptimizer and KTX/Basis Universal as needed. Make extension handling explicit: reject, preserve, or declare every unsupported `KHR_*`/`EXT_*` extension instead of silently discarding it.

Prefer GLB or packaged glTF for web/real-time delivery. It preserves scenes, PBR materials, skins, morph targets, and animation far better than OBJ, STL, or 3DS, but it still cannot preserve exact CAD BREP.

## Collada, OBJ, STL, PLY, and basic DXF

Assimp is the practical first provider for these polygon formats. Add golden-file tests for every format you enable because support depth differs by format and exporter. In particular:

- STL is triangle geometry only.
- OBJ supports polygon geometry, normals, UVs, and MTL-era materials but no rig/animation standard.
- Collada implementations differ significantly; test against the applications your customers actually use.
- Assimp DXF is useful for basic exchange, not a substitute for a full DWG/DXF CAD database.

## DWG and high-fidelity DXF: ODA Drawings SDK

For commercial DWG/DXF fidelity, use the [Open Design Alliance membership process](https://www.opendesign.com/faq/question/how-can-i-join-open-design-alliance-and-use-your-sdks). ODA requires membership, and the appropriate level depends on the distribution model. Their published terms distinguish limited commercial distribution, unlimited desktop/SaaS distribution, and source-access tiers.

Before purchasing:

1. Define whether you need plain Drawings, Architecture, Civil, Mechanical, Map, or other extensions.
2. Confirm desktop-seat, SaaS, and redistribution terms for the intended product.
3. Request an evaluation and test a representative customer corpus.
4. Budget for annual membership and the loss of distribution rights if a subscription lapses, as described by ODA's current pricing FAQ.
5. Keep the ODA adapter in its own licensed worker and CI lane.

## USD

Use Pixar's [OpenUSD](https://openusd.org/release/index.html), not a flattened generic importer, when composition arcs, variants, payloads, instancing, layers, or time samples must survive.

The optional manifest feature is:

```powershell
cmake --preset windows-msvc -DQt6_ROOT="C:\Qt\6.12.0\msvc2022_64" -DVCPKG_MANIFEST_FEATURES="usd"
```

OpenUSD is a substantial dependency. Preserve the original layer stack for USD-to-USD operations rather than collapsing everything into the application's normalized scene representation.

## 2D images

Use [OpenImageIO](https://openimageio.readthedocs.io/) for production image conversion, bit depth, multi-channel images, EXR, metadata, and format plug-ins. Enable it through the optional manifest feature:

```powershell
cmake --preset windows-msvc -DQt6_ROOT="C:\Qt\6.12.0\msvc2022_64" -DVCPKG_MANIFEST_FEATURES="images"
```

Add OpenColorIO separately when conversions must apply color-space transforms rather than merely retain or relabel color metadata.

## Provider policy

Use extension support as discovery, never as a fidelity promise. Each provider should publish separate read, internal-retention, and write capabilities for:

- Geometry type and numeric tolerance
- Hierarchy, instances, transforms, units, and axes
- Materials, texture dependencies, UV sets, and color spaces
- Skinning, morph targets, constraints, and animation
- Cameras, lights, metadata, and custom properties
- CAD topology, assemblies, PMI/GD&T, layers, and healing operations

Every conversion should emit a preservation report with `preserved`, `baked`, `approximated`, `externalized`, and `dropped` outcomes. Re-open and validate each output before atomically committing it.
