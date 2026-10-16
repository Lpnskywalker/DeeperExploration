# Assimp format support

The Python app queries the active Assimp DLL at startup. Its Open dialog is generated from importer descriptors; the Save dialog and CLI batch targets are generated from exporter descriptors. On the bundled Assimp 6.0.5 runtime, this reports 71 unique import extensions and 16 unique export extensions. Counts vary with the Assimp build. Open CASCADE provides read fallbacks for STEP, IGES, BREP, STL, glTF/GLB, and VRML when the Assimp importer is absent or rejects a file.

An extension being supported does not mean every format-specific feature is retained. Import currently maps scene meshes, polygon indices, normals, one UV set, and material names into the app’s mesh model. Export sends that model through an OBJ intermediate, so animation, full scene hierarchy, embedded assets, advanced material properties, and CAD BREP/NURBS are not preserved.

Exporter-only extensions are valid outputs. Since Assimp cannot re-import them, the conversion pipeline skips read-back validation and reports that limitation.

## Planned fidelity matrix

The following rows describe future fidelity work unless explicitly marked active under Runtime behavior.

| Family | Production provider | Mesh | Hierarchy | Materials/UV | Rig/animation | Exact BREP/NURBS | Notes |
|---|---|:---:|:---:|:---:|:---:|:---:|---|
| OBJ/MTL | Custom streaming adapter | ✓ | Limited | ✓ | — | — | Split indices and smoothing groups need canonical remapping |
| STL | Custom streaming adapter | ✓ | — | — | — | — | Binary and ASCII; geometry only |
| PLY | Custom + Assimp fallback | ✓ | — | Limited | — | — | Vertex property schemas vary |
| glTF/GLB | cgltf + meshoptimizer | ✓ | ✓ | ✓ | ✓ | — | Preferred real-time interchange target |
| FBX | Autodesk FBX SDK | ✓ | ✓ | ✓ | ✓ | — | Preserve pivots, layers, takes, constraints when representable |
| STEP | Open CASCADE | Tessellation | ✓ | Colors | — | ✓ | AP242/PMI coverage must be measured per release |
| IGES | Open CASCADE | Tessellation | Limited | Colors | — | ✓ | Healing/tolerance changes require reporting |
| Collada/3DS | Assimp | ✓ | ✓ | ✓ | Limited | — | Older formats have material/size constraints |
| DXF | ODA SDK or libdxfrw tier | ✓ | Layers/blocks | Limited | — | Curves/surfaces | Provider tier chosen by fidelity/license requirements |
| DWG | ODA SDK | ✓ | Layers/blocks | Limited | — | Curves/solids | Commercial SDK and redistribution review required |
| USD/USDZ | OpenUSD | ✓ | ✓ | ✓ | ✓ | — | Preserve composition arcs when USD is the target |
| 2D images | OpenImageIO | — | — | Color/metadata | — | — | ICC/OCIO policy, alpha, bit depth, EXR channels |

## Runtime behavior

The application also retains built-in OBJ, STL, and PLY adapters for its reference geometry path. Assimp-specific extensions are registered dynamically. Use `python run_cli.py formats` to see the exact import/export flags from the current DLL.

STEP AP203/AP214 (`.step`, `.stp`), IGES (`.iges`, `.igs`), and BREP (`.brep`) use Open CASCADE readers and BREP tessellation. STL uses its Open CASCADE reader if Assimp fails. glTF/GLB and VRML (`.gltf`, `.glb`, `.vrml`, `.wrl`) use Open CASCADE’s XCAF mesh readers as fallbacks. CAD shapes are converted to triangle geometry; exact surfaces, solids, topology, embedded assets, and scene semantics are not retained. Very large CAD files can take several minutes to transfer and tessellate. Export remains routed through available Assimp exporters.

The desktop renderer uploads all indexed faces to OpenGL; it does not decimate the source geometry.

## Fidelity policy

Every adapter declares features it reads, retains internally, and writes. Conversion planning must distinguish:

- **Preserved:** round-trips within an agreed numeric tolerance.
- **Baked:** source semantics converted to an evaluated representation, such as NURBS to triangles.
- **Approximated:** represented with a known tolerance or reduced model.
- **Externalized:** written as sidecar data or dependencies.
- **Dropped:** unsupported by the target; never silent.

A job succeeds with warnings only when its preset permits every non-preserved item. Regulated or archival presets can require lossless-only behavior and fail before writing.
