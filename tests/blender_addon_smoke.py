"""Run by Blender in background mode to validate add-on registration."""

from __future__ import annotations

from pathlib import Path
import sys

import bpy


arguments = sys.argv[sys.argv.index("--") + 1 :]
project_root = Path(arguments[0]).resolve()
sys.path.insert(0, str(project_root / "blender_addon"))

import deeper_exploration_blender as addon


addon.register()
try:
    assert hasattr(bpy.types.Scene, "deeper_exploration")
    assert hasattr(bpy.types, "DEEPEREXPLORATION_PT_main")
    assert bpy.ops.deeper_exploration.refresh_formats.poll()
    print("DEEPER_EXPLORATION_ADDON_REGISTERED")
finally:
    addon.unregister()
