"""Tests for core.project_manager (.postcard ZIP save/load, autosave recovery) and PrinterCalibrationStore."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.image_processor import AssetStore
from core.models.postcard import CropRect, DesignElement, ImageFitMode, ImageProperties, PostcardProject, TextProperties
from core.models.printing import CalibrationSettings, FlipMode, PrinterProfile
from core.printer_calibration import PrinterCalibrationStore
from core.project_manager import ProjectIOError, ProjectManager


def test_project_save_load_roundtrip(
    tmp_path: Path, sample_front_image: Path, sample_small_image: Path
) -> None:
    store1 = AssetStore()
    try:
        m_front = store1.import_file(sample_front_image)
        m_logo = store1.import_file(sample_small_image)

        proj = PostcardProject(
            name="Святкова листівка 2026",
            postcard_width_mm=105.0,
            postcard_height_mm=148.0,
            lock_aspect_ratio=True,
        )
        proj.front_side.image_asset_id = m_front.asset_id
        proj.front_side.image_source_name = m_front.source_name
        proj.front_side.zoom = 1.15
        proj.front_side.offset_x_mm = 3.5

        proj.back_side.enabled = True
        proj.back_side.background.color = "#F8FAFC"
        proj.back_side.background.image_asset_id = m_front.asset_id
        proj.back_side.background.fit_mode = ImageFitMode.CUSTOM_CROP
        proj.back_side.background.crop_rect = CropRect(0.1, 0.2, 0.7, 0.6)
        proj.back_side.elements = [
            DesignElement.create_text(
                10, 15, 85, 40,
                props=TextProperties(text="Щиро вітаємо!\nЇї ґанок єдиний.", font_size_pt=16.0, bold=True),
                name="Заголовок",
            ),
            DesignElement.create_image(
                25, 70, 55, 55,
                props=ImageProperties(asset_id=m_logo.asset_id, source_name=m_logo.source_name),
                name="Іконка",
            ),
        ]
        proj.print_settings.total_quantity = 25
        proj.print_settings.flip_mode = FlipMode.SHORT_EDGE
        proj.print_settings.media_type_id = 3
        proj.print_settings.media_type_name = "Photo Paper (Glossy)"
        proj.print_settings.calibration = CalibrationSettings(horizontal_offset_mm=1.2, vertical_offset_mm=-0.8)

        saved_path = ProjectManager.save_project(proj, store1, tmp_path / "my_card")
        assert saved_path.suffix == ".postcard"
        assert saved_path.exists()
    finally:
        store1.cleanup()

    store2 = AssetStore()
    try:
        loaded = ProjectManager.load_project(saved_path, store2)
        assert loaded.name == "Святкова листівка 2026"
        assert loaded.postcard_width_mm == 105.0
        assert loaded.postcard_height_mm == 148.0
        assert loaded.front_side.zoom == pytest.approx(1.15)
        assert loaded.front_side.offset_x_mm == pytest.approx(3.5)
        assert store2.has_asset(loaded.front_side.image_asset_id)
        assert len(loaded.back_side.elements) == 2
        assert loaded.back_side.elements[0].text_props().text == "Щиро вітаємо!\nЇї ґанок єдиний."
        assert loaded.back_side.background.fit_mode == ImageFitMode.CUSTOM_CROP
        assert loaded.back_side.background.crop_rect.x == pytest.approx(0.1)
        assert loaded.back_side.background.crop_rect.w == pytest.approx(0.7)
        assert store2.has_asset(loaded.back_side.elements[1].image_props().asset_id)
        assert loaded.print_settings.total_quantity == 25
        assert loaded.print_settings.flip_mode == FlipMode.SHORT_EDGE
        assert loaded.print_settings.media_type_id == 3
        assert loaded.print_settings.media_type_name == "Photo Paper (Glossy)"
        assert loaded.print_settings.calibration.horizontal_offset_mm == pytest.approx(1.2)
    finally:
        store2.cleanup()


def test_corrupted_project_raises(tmp_path: Path, asset_store: AssetStore) -> None:
    bad = tmp_path / "broken.postcard"
    bad.write_bytes(b"corrupted zip bytes")
    with pytest.raises(ProjectIOError):
        ProjectManager.load_project(bad, asset_store)


def test_autosave_recovery_lifecycle(tmp_path: Path, asset_store: AssetStore) -> None:
    proj = PostcardProject(name="Автозбереження")
    auto_dir = tmp_path / "autosave"
    p = ProjectManager.save_autosave(proj, asset_store, autosave_dir=auto_dir)
    assert p.exists()
    found = ProjectManager.find_recovery_files(autosave_dir=auto_dir)
    assert p in found
    ProjectManager.clear_autosave(proj.project_id, autosave_dir=auto_dir)
    assert ProjectManager.find_recovery_files(autosave_dir=auto_dir) == []


def test_printer_calibration_store_persistence(tmp_path: Path) -> None:
    store_path = tmp_path / "profiles.json"
    cal_store = PrinterCalibrationStore(store_path)
    prof = PrinterProfile(
        printer_name="Canon PIXMA G3411",
        flip_mode=FlipMode.ROTATE_180,
        calibration_settings=CalibrationSettings(
            horizontal_offset_mm=1.8, vertical_offset_mm=-1.1, rotation_offset_deg=0.4, scale_x=1.005
        ),
        reverse_back_page_order=True,
    )
    cal_store.save_profile(prof)

    reloaded = PrinterCalibrationStore(store_path)
    assert reloaded.has_profile("Canon PIXMA G3411")
    p2 = reloaded.get_profile("Canon PIXMA G3411")
    assert p2.flip_mode == FlipMode.ROTATE_180
    assert p2.horizontal_offset == pytest.approx(1.8)
    assert p2.vertical_offset == pytest.approx(-1.1)
    assert p2.rotation_offset == pytest.approx(0.4)
    assert p2.calibration_settings.scale_x == pytest.approx(1.005)
    assert p2.reverse_back_page_order is True
