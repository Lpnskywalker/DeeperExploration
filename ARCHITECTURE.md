# Production architecture

## Recommendation

Ship the production application as **C++23 + Qt 6**, with Qt Widgets rather than QML for the main shell. `QMainWindow`, `QDockWidget`, `QTreeView`, `QAbstractItemModel`, proxy models, and Qt's style system map directly onto the dense, dockable Deep Exploration layout. A custom `QProxyStyle` plus a small QSS token layer can reproduce the classic visual metrics without painting the application into an inflexible pixel-perfect skin. QML can still be used for isolated experiences, but it is a weaker fit for hundreds of compact rows, mature desktop keyboard navigation, and deeply nested docks.

Use a **canonical scene document** in the application process and run import/export in **isolated worker processes**. The UI must never give a third-party parser direct access to the main process. Workers communicate through versioned FlatBuffers messages and memory-mapped bulk buffers; each job records source hashes, adapter/SDK versions, options, warnings, and a preservation report.

```text
Qt Widgets shell
  ├─ Workspace / commands / undo / layouts
  ├─ Scene model ───────────────┐
  ├─ Renderer (RHI)             │ versioned scene API
  └─ Job monitor                │
                                ▼
Conversion coordinator → sandboxed format workers
  ├─ Polygon worker: Assimp + custom OBJ/glTF
  ├─ CAD worker: Open CASCADE (+ optional commercial kernels)
  ├─ FBX worker: Autodesk FBX SDK
  ├─ DWG/DXF worker: ODA SDK
  ├─ USD worker: OpenUSD
  └─ Image worker: OpenImageIO
          │
          ├─ validation / preservation report
          ├─ mesh processing (meshoptimizer / OpenMesh)
          └─ atomic output + content-addressed cache
```

## Why no single “universal” library

Format families have incompatible semantic ceilings. Assimp is valuable for polygon scene interchange, but it is not a BREP/NURBS CAD kernel and cannot promise exact STEP/IGES round trips. Open CASCADE preserves topological and parametric CAD entities but is not an FBX rig/animation solution. FBX and DWG require format-specific SDKs for high fidelity. The coordinator therefore selects a route based on the *data that must survive*, not just the source and target extensions.

The preservation planner computes a capability intersection before a job starts:

1. Inventory source features: geometry type, hierarchy, materials, UV sets, texture dependencies, cameras/lights, skinning, morphs, animation, units, axes, metadata, PMI/GD&T, and CAD topology.
2. Ask the target adapter which features it can represent.
3. Mark every item as preserve, bake/tessellate, approximate, externalize, or unsupported.
4. Require approval for lossy interactive jobs; apply a preset policy for headless jobs.
5. Re-open the written file and compare counts, bounds, hierarchy paths, material slots, animation ranges, and—where possible—geometric hashes/tolerances.

This is what “strict fidelity” means in practice: loss is detected and reported. It cannot mean that STL will preserve a STEP assembly or that OBJ will preserve an FBX rig, because the target formats have no representation for those features.

## Core modules

### Shell and UI

- `QMainWindow` with named/restorable layouts: Asset Review, CAD Translation, Material Authoring, Batch Processing.
- Dockable Folder/Collections, Scene Graph, Object/Transform, Materials, Metadata, Conversion Report, and Job Queue panels.
- Command registry drives menus, toolbars, shortcuts, command palette, automation, and test IDs from one source.
- `QAbstractItemModel` implementations remain virtualized for multi-million-node assemblies.
- Layout settings are versioned; corrupt or incompatible layouts fall back safely.
- Full keyboard traversal, scalable metrics, high contrast, and screen-reader names are retained even under the legacy visual skin.

### Renderer

- A renderer embedded in a dedicated `QWindow`; Direct3D 12 on Windows, Metal on macOS, Vulkan where appropriate. Qt RHI is a practical abstraction only when the product pins and tests a specific Qt minor release, because Qt documents limited source/binary compatibility for QRhi. Keep the renderer interface independent so a native or third-party backend remains possible.
- GPU instancing, hierarchical frustum/occlusion culling, level of detail, selection-ID pass, outline pass, PBR materials, UV/debug modes, and progressive upload.
- Wireframe, shaded, textured, x-ray, normals, UV checker, CAD edges, section planes, measurement, annotations, multi-view, and turntable.
- Render data is a disposable projection of the canonical document. The renderer never becomes the authoritative conversion model.

### Canonical scene model

Do not force exact CAD and polygon scenes into one lossy structure. A document contains linked domains:

- Scene graph: stable IDs, parent/child ordering, instances, visibility, transforms, cameras, lights.
- Polygon domain: indexed streams, arbitrary vertex attributes, material slots, morphs, skin clusters, animation.
- CAD domain: assemblies, products, exact BREP/NURBS, topology, tolerances, colors, layers, PMI, tessellation cache.
- Material domain: source-native properties plus normalized PBR projection and texture/color-space metadata.
- Metadata domain: typed values, namespaced source properties, provenance.

Stable IDs and copy-on-write payloads permit background conversion while the UI reads the current revision.

### Conversion workers

- One executable per risky/licensed provider; never load every SDK into the UI process.
- CPU/memory/time limits, cancellation checkpoints, heartbeat, crash diagnostics, and per-provider concurrency limits.
- Inputs are treated as untrusted. Workers have narrow filesystem access to staged files and declared dependencies.
- Textures and external references are resolved through a policy service that prevents path traversal and records missing assets.
- Output goes to a temporary sibling, is flushed, reopened, validated, then atomically committed.

### Batch and automation

- Persistent SQLite job database with job, item, artifact, warning, and metric tables.
- Presets are versioned JSON Schema documents; a frozen resolved preset is stored with every job.
- CLI and optional local gRPC service call the same coordinator API as the desktop UI.
- Deterministic naming templates, collision policy, retries, resume after crash, dependency packaging, and machine-readable JSON reports.

## UI specification derived from the supplied references

The default 1440×900 workspace uses approximately:

| Region | Default size | Behavior |
|---|---:|---|
| Menu + two toolbar rows | 78 px high | Compact 24–28 px controls, grouped by separators |
| Folder/scene dock | 260 px wide | Vertical splitter between folder tree and scene graph |
| Central viewport | Flexible, minimum 520×360 | Single perspective or four-view layout |
| Properties/materials dock | 285 px wide | Context-sensitive tabbed inspector |
| Asset browser | 220 px high | Tabbed source bar, toolbar, horizontal thumbnail grid |
| Status strip | 24 px high | Job state, scene stats, frame/render backend |

Visual tokens deliberately echo the references: neutral gray chrome, 1 px bevel/borders, very compact Segoe UI text, blue selection, yellow-green viewport labels, icon-first toolbars, dark gradient canvas, and pale content surfaces. The layout modernizes legibility and resize behavior without turning the tool into a spacious consumer UI.

## Delivery phases

1. **Foundation:** Qt shell, command registry, canonical IDs, persistence, job protocol, automated visual snapshots.
2. **Polygon MVP:** OBJ, STL, glTF/GLB, PLY, Collada/3DS import; OBJ, STL, glTF/GLB export; PBR viewport; dependency packaging.
3. **CAD:** Open CASCADE STEP/IGES/BREP, assembly browser, tessellation controls, units/tolerance reports, CAD edge/section tools.
4. **DCC fidelity:** FBX SDK, rigging, morph targets, animations, take selection, texture/material bake workflows.
5. **Enterprise formats:** ODA DWG/DXF, OpenUSD, optional JT/CATIA/SolidWorks provider agreements.
6. **Hardening:** fuzzing, adversarial corpus, crash isolation, golden-scene regression, performance budgets, signed updates and SBOM.

Release gates should be capability-based, not extension-count based. A format is not “supported” until its declared preservation tests, corrupted-file tests, cancellation tests, and legal redistribution checks pass.

## Primary technical references

- [Qt main-window framework](https://doc.qt.io/qt-6/mainwindow.html) — `QMainWindow`, toolbars, menus, status bars, and dock widgets.
- [Qt Rendering Hardware Interface](https://doc.qt.io/qt-6/qrhi.html) — supported GPU APIs and the documented compatibility caveat.
- [Open CASCADE Technology overview](https://dev.opencascade.org/doc/overview/html/) — CAD modeling and STEP/IGES data exchange.
- [Assimp repository and scope](https://github.com/assimp/assimp) — polygon-scene import and post-processing.
- [Autodesk FBX SDK C++ reference](https://help.autodesk.com/cloudhelp/2020/ENU/FBX-API-Reference/cpp_ref/index.html) — format-specific FBX import/export.
- [OpenUSD documentation](https://openusd.org/release/index.html) — composed, hierarchical, time-sampled scene data.
- [OpenImageIO documentation](https://openimageio.readthedocs.io/) — image I/O and metadata processing.
- [meshoptimizer](https://github.com/zeux/meshoptimizer) — measured mesh simplification and render-data optimization.
