"""Shared pytest fixtures for Postcard Print Studio."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from core.image_processor import AssetStore


@pytest.fixture
def asset_store() -> AssetStore:
    store = AssetStore()
    yield store
    store.cleanup()


@pytest.fixture
def sample_front_image(tmp_path: Path) -> Path:
    """Create a high-res asymmetric 1200x1800 RGB image (300 DPI at 101.6x152.4 mm)."""
    img = Image.new("RGB", (1200, 1800), (240, 245, 255))
    draw = ImageDraw.Draw(img)
    # Asymmetric colored corner blocks so mirroring/rotation errors are obvious
    draw.rectangle([0, 0, 250, 250], fill=(220, 38, 38))  # Red top-left
    draw.rectangle([950, 0, 1200, 250], fill=(37, 99, 235))  # Blue top-right
    draw.rectangle([0, 1550, 250, 1800], fill=(22, 163, 74))  # Green bottom-left
    draw.rectangle([950, 1550, 1200, 1800], fill=(234, 179, 8))  # Yellow bottom-right
    path = tmp_path / "sample_front.png"
    img.save(path, format="PNG")
    return path


@pytest.fixture
def sample_small_image(tmp_path: Path) -> Path:
    """Create a low-res 300x300 RGBA image with transparency."""
    img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([20, 20, 280, 280], fill=(16, 185, 129, 220))
    path = tmp_path / "logo.png"
    img.save(path, format="PNG")
    return path
