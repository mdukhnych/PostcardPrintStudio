"""Tests for core.image_processor (loading, fit/crop geometry, DPI checks, AssetStore)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from core.image_processor import (
    AssetStore,
    ImageLoadError,
    assess_dpi_quality,
    compute_auto_postcard_size_mm,
    compute_image_placement,
    load_image_safe,
)
from core.models.postcard import CropRect, ImageFitMode


@pytest.mark.parametrize("ext,fmt", [
    (".jpg", "JPEG"),
    (".jpeg", "JPEG"),
    (".png", "PNG"),
    (".webp", "WEBP"),
    (".bmp", "BMP"),
    (".tiff", "TIFF"),
])
def test_supported_image_formats_load(tmp_path: Path, ext: str, fmt: str) -> None:
    p = tmp_path / f"img{ext}"
    Image.new("RGB", (400, 300), (100, 150, 200)).save(p, format=fmt)
    loaded = load_image_safe(p)
    assert loaded.size == (400, 300)


def test_corrupted_and_unsupported_images_raise(tmp_path: Path) -> None:
    bad_jpg = tmp_path / "corrupt.jpg"
    bad_jpg.write_bytes(b"not a real jpeg file at all")
    with pytest.raises(ImageLoadError):
        load_image_safe(bad_jpg)

    bad_ext = tmp_path / "doc.txt"
    bad_ext.write_text("hello", encoding="utf-8")
    with pytest.raises(ImageLoadError):
        load_image_safe(bad_ext)

    with pytest.raises(ImageLoadError):
        load_image_safe(tmp_path / "nonexistent.png")


def test_dpi_quality_assessment_truthful() -> None:
    # 1181 px across 100 mm = 300 DPI
    q_good = assess_dpi_quality(1182, 1772, 100.0, 150.0)
    assert q_good.level == "good"
    assert q_good.effective_dpi >= 300.0

    # 300 px across 100 mm = 76.2 DPI -> low
    q_low = assess_dpi_quality(300, 450, 100.0, 150.0)
    assert q_low.level == "low"
    assert abs(q_low.effective_dpi - 76.2) < 0.2


def test_fill_fit_stretch_custom_crop_geometry() -> None:
    # Wide 2000x1000 image (2:1) into square 100x100 mm box
    pl_fill = compute_image_placement(2000, 1000, 0, 0, 100, 100, ImageFitMode.FILL)
    assert pytest.approx(pl_fill.dest_h_mm, abs=1e-4) == 100.0
    assert pytest.approx(pl_fill.dest_w_mm, abs=1e-4) == 200.0
    assert pytest.approx(pl_fill.dest_x_mm, abs=1e-4) == -50.0  # centered overflow

    pl_fit = compute_image_placement(2000, 1000, 0, 0, 100, 100, ImageFitMode.FIT)
    assert pytest.approx(pl_fit.dest_w_mm, abs=1e-4) == 100.0
    assert pytest.approx(pl_fit.dest_h_mm, abs=1e-4) == 50.0
    assert pytest.approx(pl_fit.dest_y_mm, abs=1e-4) == 25.0  # centered vertically

    pl_stretch = compute_image_placement(2000, 1000, 0, 0, 100, 100, ImageFitMode.STRETCH)
    assert pytest.approx(pl_stretch.dest_w_mm, abs=1e-4) == 100.0
    assert pytest.approx(pl_stretch.dest_h_mm, abs=1e-4) == 100.0
    assert pl_stretch.quality.effective_dpi_x > pl_stretch.quality.effective_dpi_y

    crop = CropRect(x=0.25, y=0.0, w=0.5, h=1.0)  # crops to 1000x1000 square!
    pl_crop = compute_image_placement(
        2000, 1000, 0, 0, 100, 100, ImageFitMode.CUSTOM_CROP, crop_rect=crop
    )
    assert pl_crop.crop_box_px == (500, 0, 1500, 1000)
    assert pytest.approx(pl_crop.dest_w_mm, abs=1e-4) == 100.0
    assert pytest.approx(pl_crop.dest_h_mm, abs=1e-4) == 100.0


def test_asset_store_import_and_preview(asset_store: AssetStore, sample_front_image: Path) -> None:
    meta = asset_store.import_file(sample_front_image)
    assert meta.width_px == 1200
    assert meta.height_px == 1800
    assert asset_store.has_asset(meta.asset_id)
    img = asset_store.get_image(meta.asset_id)
    assert img is not None and img.size == (1200, 1800)
    prev = asset_store.get_preview_image(meta.asset_id, max_side_px=600)
    assert prev is not None and max(prev.size) == 600


def test_auto_postcard_size_from_print_dpi_and_fallbacks() -> None:
    # Exact metric print sizes at 300 DPI snap cleanly to integer mm
    s1 = compute_auto_postcard_size_mm(1181, 1772, 300.0, 300.0)
    assert s1.used_embedded_dpi is True
    assert s1.clamped is False
    assert s1.width_mm == pytest.approx(100.0)
    assert s1.height_mm == pytest.approx(150.0)

    s_a6 = compute_auto_postcard_size_mm(1240, 1748, 300.0, 300.0)
    assert (s_a6.width_mm, s_a6.height_mm) == (105.0, 148.0)

    s_biz_land = compute_auto_postcard_size_mm(1063, 591, 300.0, 300.0)
    assert (s_biz_land.width_mm, s_biz_land.height_mm) == (90.0, 50.0)

    # 600 DPI print image -> exact physical mm (not doubled!)
    s_600 = compute_auto_postcard_size_mm(2362, 3543, 600.0, 600.0)
    assert s_600.used_embedded_dpi is True
    assert (s_600.width_mm, s_600.height_mm) == (100.0, 150.0)

    # Full A4 print design at 300 DPI fits without clamping
    s_a4 = compute_auto_postcard_size_mm(2480, 3508, 300.0, 300.0)
    assert s_a4.clamped is False
    assert (s_a4.width_mm, s_a4.height_mm) == (210.0, 297.0)

    # No embedded DPI -> 300 DPI fallback (4x6 in = 101.6x152.4 mm)
    s_nodpi = compute_auto_postcard_size_mm(1200, 1800, None, None)
    assert s_nodpi.used_embedded_dpi is False
    assert s_nodpi.width_mm == pytest.approx(101.6)
    assert s_nodpi.height_mm == pytest.approx(152.4)

    # Screen 72 / 96 DPI treated as screen metadata -> 300 DPI fallback
    s_72 = compute_auto_postcard_size_mm(1080, 1350, 72.0, 72.0)
    assert s_72.used_embedded_dpi is False
    assert s_72.width_mm == pytest.approx(91.4)
    assert s_72.height_mm == pytest.approx(114.3)

    s_96 = compute_auto_postcard_size_mm(1920, 1080, 96.0, 96.0)
    assert s_96.used_embedded_dpi is False
    assert s_96.width_mm == pytest.approx(162.6)
    assert s_96.height_mm == pytest.approx(91.4)

    # High-MP phone / DSLR photo (> A4) -> scales proportionally to 150 mm long side
    s_phone = compute_auto_postcard_size_mm(3024, 4032, 72.0, 72.0)
    assert s_phone.clamped is True
    assert s_phone.width_mm == pytest.approx(112.5)
    assert s_phone.height_mm == pytest.approx(150.0)

    s_dslr = compute_auto_postcard_size_mm(6000, 4000, 300.0, 300.0)
    assert s_dslr.clamped is True
    assert s_dslr.width_mm == pytest.approx(150.0)
    assert s_dslr.height_mm == pytest.approx(100.0)

    # Tiny image (< MIN_POSTCARD_MM) -> scales up proportionally to MIN_POSTCARD_MM
    s_tiny = compute_auto_postcard_size_mm(150, 100, None, None)
    assert s_tiny.clamped is True
    assert s_tiny.width_mm == pytest.approx(30.0)
    assert s_tiny.height_mm == pytest.approx(20.0)

    # Extreme panorama clamped strictly within [20, 297]
    s_pano = compute_auto_postcard_size_mm(2000, 100, None, None)
    assert s_pano.clamped is True
    assert 20.0 <= s_pano.width_mm <= 297.0
    assert 20.0 <= s_pano.height_mm <= 297.0


def test_asset_store_extracts_embedded_dpi_and_exif_orientation(
    asset_store: AssetStore, tmp_path: Path
) -> None:
    png_300 = tmp_path / "card_70x100_300dpi.png"
    Image.new("RGB", (827, 1181), (200, 220, 255)).save(png_300, format="PNG", dpi=(300, 300))
    meta_png = asset_store.import_file(png_300)
    assert meta_png.dpi_x == pytest.approx(300.0, abs=0.2)
    assert meta_png.dpi_y == pytest.approx(300.0, abs=0.2)
    auto = compute_auto_postcard_size_mm(meta_png.width_px, meta_png.height_px, meta_png.dpi_x, meta_png.dpi_y)
    assert (auto.width_mm, auto.height_mm) == (70.0, 100.0)

    # JPEG with EXIF Orientation=6 (90° CW) turns raw 1181x827 into portrait 827x1181
    jpg_rot = tmp_path / "exif_rot.jpg"
    im = Image.new("RGB", (1181, 827), (255, 220, 200))
    exif = im.getexif()
    exif[274] = 6  # Rotate 90 CW
    im.save(jpg_rot, format="JPEG", dpi=(300, 300), exif=exif)
    meta_rot = asset_store.import_file(jpg_rot)
    assert (meta_rot.width_px, meta_rot.height_px) == (827, 1181)
    assert meta_rot.dpi_x == pytest.approx(300.0, abs=0.5)
    auto_rot = compute_auto_postcard_size_mm(meta_rot.width_px, meta_rot.height_px, meta_rot.dpi_x, meta_rot.dpi_y)
    assert (auto_rot.width_mm, auto_rot.height_mm) == (70.0, 100.0)
