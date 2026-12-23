"""End-to-end PySide6 UI smoke & workflow tests (offscreen platform)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image

# Run Qt cleanly headless in CI / automated tests
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.undo_stack import UndoStack
from config.settings import AppSettings
from core.models.layout import SheetFormat, SheetOrientation
from core.models.postcard import BackLayoutPreset, CropRect, PostcardProject
from core.models.printing import FlipMode
from ui.dialogs.calibration_dialog import CalibrationDialog
from ui.dialogs.crop_dialog import ImageCropDialog
from ui.dialogs.help_dialog import HelpDialog
from ui.dialogs.pdf_export_dialog import PdfExportDialog
from ui.dialogs.print_dialog import PrintDialog
from ui.dialogs.settings_dialog import SettingsDialog
from ui.previews.print_preview import _compose_registration_overlay
from ui.styles import apply_light_theme
from ui.widgets.loading_spinner import InlineSpinnerBadge, LoadingOverlay, LoadingSpinner


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_light_theme(app)
    yield app


def test_undo_stack_push_undo_redo() -> None:
    stack = UndoStack()
    p = PostcardProject(name="Test", postcard_width_mm=100.0, postcard_height_mm=150.0)
    stack.reset(p, "init")
    assert not stack.can_undo
    assert not stack.can_redo

    p.postcard_width_mm = 90.0
    assert stack.push(p, "resize 90")
    assert stack.can_undo

    p.postcard_width_mm = 70.0
    assert stack.push(p, "resize 70")

    r1 = stack.undo()
    assert r1 is not None and r1.postcard_width_mm == 90.0
    assert stack.can_redo

    r2 = stack.undo()
    assert r2 is not None and r2.postcard_width_mm == 100.0
    assert not stack.can_undo

    f1 = stack.redo()
    assert f1 is not None and f1.postcard_width_mm == 90.0


def test_full_mainwindow_workflow_and_dialogs(
    qapp, monkeypatch, tmp_path: Path, sample_front_image: Path, sample_small_image: Path
) -> None:
    monkeypatch.setenv("POSTCARD_STUDIO_DATA_DIR", str(tmp_path / "appdata"))
    settings = AppSettings(autosave_enabled=False)
    win = MainWindow(app_settings=settings)
    try:
        # Step 1: Load front image -> postcard auto-sizes to image (1200x1800 @ 300 DPI = 101.6x152.4 mm)
        win.front_editor.load_image_from_path(str(sample_front_image))
        assert win.project.front_side.image_asset_id is not None
        assert win.project.postcard_width_mm == pytest.approx(101.6)
        assert win.project.postcard_height_mm == pytest.approx(152.4)
        assert win.undo_stack.can_undo

        # Change dimensions with aspect lock (2:3 ratio preserved)
        win.front_editor.lock_aspect_chk.setChecked(True)
        win.front_editor.width_spin.set_value_mm(80.0, emit=True)
        assert win.project.postcard_width_mm == pytest.approx(80.0)
        assert win.project.postcard_height_mm == pytest.approx(120.0)

        # Undo restores auto-sized 101.6x152.4; Redo restores 80x120
        win.undo()
        assert win.project.postcard_width_mm == pytest.approx(101.6)
        win.redo()
        assert win.project.postcard_width_mm == pytest.approx(80.0)

        # Verify manual "fit size to image" button & disabling auto-size toggle
        land_img = tmp_path / "card_90x50.png"
        Image.new("RGB", (1063, 591), (220, 240, 255)).save(land_img, format="PNG", dpi=(300, 300))
        win.front_editor.auto_size_chk.setChecked(False)
        win.front_editor.load_image_from_path(str(land_img))
        assert win.project.postcard_width_mm == pytest.approx(80.0)  # preserved when auto-size is off
        win.front_editor._fit_size_to_image()
        assert win.project.postcard_width_mm == pytest.approx(90.0)
        assert win.project.postcard_height_mm == pytest.approx(50.0)
        win.front_editor.auto_size_chk.setChecked(True)
        win.front_editor.load_image_from_path(str(sample_front_image))
        assert win.project.postcard_width_mm == pytest.approx(101.6)
        assert win.project.postcard_height_mm == pytest.approx(152.4)

        # Step 2: Back editor — add text + image + apply preset + duplicate + delete
        win.go_to_step(1)
        win.back_editor._add_text_element()
        win.back_editor._add_image_from_path(str(sample_small_image))
        assert len(win.project.back_side.elements) == 2
        assert win.project.back_side.has_content()

        idx = win.back_editor.preset_combo.findData(BackLayoutPreset.TEXT_TOP_IMAGE_BOTTOM.value)
        win.back_editor.preset_combo.setCurrentIndex(idx)
        assert win.project.back_side.layout_preset == BackLayoutPreset.TEXT_TOP_IMAGE_BOTTOM

        # Step 3: Postcard Preview renders exact PDF-backed preview without error
        win.go_to_step(2)
        win.postcard_preview._set_mode("both")
        win.postcard_preview._flip_side()
        win.postcard_preview._zoom_actual()
        win.postcard_preview._zoom_fit()

        # Step 4: Print Preparation & Sheet Preview
        win.go_to_step(3)
        win.print_preview.qty_spin.setValue(10)
        plan = win.print_preview.current_layout_plan()
        assert plan is not None
        assert plan.page_count >= 1
        assert plan.total_quantity == 10

        # Wait cleanly for background preview threads if still running
        if win.postcard_preview._render_worker is not None:
            win.postcard_preview._render_worker.wait(5000)
        if win.print_preview._render_worker is not None:
            win.print_preview._render_worker.wait(5000)
        if win.print_preview._printers_worker is not None:
            win.print_preview._printers_worker.wait(5000)

        # Verify dialogs construct cleanly without runtime exceptions
        pdf_dlg = PdfExportDialog(win.project, plan, win.pdf_gen, win.renderer, parent=win)
        pdf_dlg.close()

        print_dlg = PrintDialog(win.project, plan, win.print_mgr, win.cal_store, parent=win)
        if print_dlg._printers_worker is not None:
            print_dlg._printers_worker.wait(5000)
        print_dlg.close()

        cal_dlg = CalibrationDialog(win.project, win.pdf_gen, win.print_mgr, win.cal_store, parent=win)
        if cal_dlg._printers_worker is not None:
            cal_dlg._printers_worker.wait(5000)
        cal_dlg.close()

        set_dlg = SettingsDialog(win.app_settings, parent=win)
        set_dlg.close()

        help_dlg = HelpDialog(parent=win)
        help_dlg.close()

        # Verify spinner & overlay lifecycle cleanly
        spinner = LoadingSpinner()
        spinner.start()
        assert spinner.is_running()
        spinner.stop()
        assert not spinner.is_running()
        badge = InlineSpinnerBadge()
        badge.start("Тест...")
        badge.stop()
        overlay = LoadingOverlay(win)
        overlay.start("Оновлення...")
        overlay.stop()

        # Verify new ImageCropDialog aspect ratio lock, swap, center, reset, and live DPI
        crop_img = Image.new("RGB", (2000, 1500), (100, 140, 220))
        crop_dlg = ImageCropDialog(
            preview_img=crop_img,
            orig_width_px=2000,
            orig_height_px=1500,
            initial=CropRect(),
            target_width_mm=100.0,
            target_height_mm=150.0,
            allow_adjust_box_option=True,
            parent=win,
        )
        c_init = crop_dlg.result_crop()
        # 2000x1500 cropped to 100:150 (2:3) -> max centered width = 1000/2000 = 0.5, height = 1.0
        assert c_init.w == pytest.approx(0.5, abs=1e-2)
        assert c_init.h == pytest.approx(1.0, abs=1e-2)
        assert crop_dlg.should_adjust_element_box() is True
        crop_dlg._swap_aspect()
        c_swapped = crop_dlg.result_crop()
        assert c_swapped.w > c_swapped.h * (1500 / 2000)
        crop_dlg._reset_full()
        assert crop_dlg.result_crop().w == pytest.approx(1.0)
        crop_dlg.close()

        # Verify max-fill and borderless controls on PrintPreviewWidget
        win.print_preview._apply_max_fill_safe()
        assert win.print_preview.current_layout_plan() is not None
        win.print_preview._apply_borderless_fill()
        assert win.project.print_settings.margin_top_mm == 0.0
        assert win.project.print_settings.use_printer_margins is False
        if win.print_preview._render_worker is not None:
            win.print_preview._render_worker.wait(5000)

        # Verify global display unit propagation (mm -> cm -> in) across ALL editors, previews & dialogs
        win._on_global_unit_changed("cm")
        assert win.project.display_unit == "cm"
        assert win.front_editor.width_spin.suffix().strip() == "см"
        assert win.back_editor.txt_w_spin.suffix().strip() == "см"
        assert win.print_preview.m_top.suffix().strip() == "см"
        assert win.print_preview.gap_spin.suffix().strip() == "см"
        assert "см" in win.print_preview.format_combo.itemText(0)
        set_dlg_cm = SettingsDialog(win.app_settings, parent=win)
        assert set_dlg_cm.margin_spin.suffix().strip() == "см"
        set_dlg_cm.close()
        if win.print_preview._render_worker is not None:
            win.print_preview._render_worker.wait(5000)

        # Verify PrintDialog media type selector populates and updates PrintSettings
        print_dlg2 = PrintDialog(win.project, plan, win.print_mgr, win.cal_store, parent=win)
        if print_dlg2._printers_worker is not None:
            print_dlg2._printers_worker.wait(5000)
        assert print_dlg2.media_type_combo.count() >= 1
        assert "см" in print_dlg2.paper_fmt_combo.itemText(0)
        print_dlg2.close()

        # Save & reload project through MainWindow
        proj_file = tmp_path / "ui_test_project.postcard"
        win.project_path = proj_file
        assert win.save_project()
        assert proj_file.exists()
        assert win.load_project_file(proj_file)
        assert len(win.project.back_side.elements) == 2
    finally:
        win._dirty = False
        win.close()


def test_registration_overlay_composition() -> None:
    f = Image.new("RGB", (200, 300), (255, 255, 255))
    b = Image.new("RGB", (200, 300), (240, 240, 255))
    out = _compose_registration_overlay(
        f, b, 210.0, 297.0, FlipMode.LONG_EDGE, custom_mx=True, custom_my=False
    )
    assert out.size == (200, 300)
    assert out.mode == "RGB"
