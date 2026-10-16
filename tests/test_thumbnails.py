from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from deep_explorer.model import make_demo_scene
from deep_explorer.thumbnails import (
    MAX_IMAGE_THUMBNAIL_BYTES,
    MAX_MODEL_THUMBNAIL_BYTES,
    ThumbnailCache,
    image_thumbnail_dimensions_allowed,
    render_image_thumbnail,
    render_model_thumbnail,
    thumbnail_generation_allowed,
)


class ThumbnailTests(unittest.TestCase):
    def test_image_thumbnail_decodes_source_pixels(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "preview.png"
            Image.new("RGB", (240, 120), (210, 30, 45)).save(source)

            preview = render_image_thumbnail(source, (92, 79))

            self.assertEqual(preview.size, (92, 79))
            self.assertEqual(preview.getpixel((46, 39)), (210, 30, 45))

    def test_model_thumbnail_renders_scene_geometry(self) -> None:
        preview = render_model_thumbnail(make_demo_scene(), (92, 79))
        pixels = np.asarray(preview)
        background = np.asarray((47, 53, 57))

        self.assertEqual(preview.size, (92, 79))
        self.assertGreater(int(np.count_nonzero(np.any(pixels != background, axis=2))), 250)

    def test_cache_key_changes_when_source_changes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "asset.obj"
            source.write_text("v 0 0 0\n", encoding="utf-8")
            cache = ThumbnailCache(root / "cache")
            first_key = cache.key(source, (92, 79))
            image = Image.new("RGB", (92, 79), (1, 2, 3))
            cache.store(first_key, image)

            self.assertEqual(cache.load(first_key).getpixel((0, 0)), (1, 2, 3))
            source.write_text("v 0 0 0\nv 1 0 0\n", encoding="utf-8")
            self.assertNotEqual(first_key, cache.key(source, (92, 79)))

    def test_large_sources_are_not_automatically_thumbnailed(self) -> None:
        self.assertTrue(thumbnail_generation_allowed(Path("model.step"), MAX_MODEL_THUMBNAIL_BYTES))
        self.assertFalse(thumbnail_generation_allowed(Path("model.step"), MAX_MODEL_THUMBNAIL_BYTES + 1))
        self.assertTrue(thumbnail_generation_allowed(Path("image.png"), MAX_IMAGE_THUMBNAIL_BYTES))
        self.assertFalse(thumbnail_generation_allowed(Path("image.png"), MAX_IMAGE_THUMBNAIL_BYTES + 1))

    def test_extreme_image_dimensions_are_rejected_before_decode(self) -> None:
        self.assertTrue(image_thumbnail_dimensions_allowed(6000, 6000))
        self.assertFalse(image_thumbnail_dimensions_allowed(8000, 6000))


if __name__ == "__main__":
    unittest.main()
