"""Tests for core.pdf_generator, Ukrainian font embedding, exact ISO 216 sizes, and rendering."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from core.canvas_renderer import CanvasRenderer, apply_back_layout_preset
from core.image_processor import AssetStore
from core.layout_optimizer import LayoutOptimizer
from core.models.layout import SheetFormat, SheetOrientation
from core.models.postcard import (
    BackLayoutPreset,
    DesignElement,
    ImageProperties,
    PostcardProject,
    TextProperties,
)
from core.models.printing import FlipMode, PdfExportMode, PdfExportOptions
from core.pdf_generator import PdfGenerator, render_pdf_bytes_to_pil_pages
from core.units import mm_to_pt


def _make_sample_project(
    asset_store: AssetStore, front_path: Path, small_path: Path
) -> PostcardProject:
    front_meta = asset_store.import_file(front_path)
    logo_meta = asset_store.import_file(small_path)

    proj = PostcardProject(name="Тест української листівки", postcard_width_mm=100.0, postcard_height_mm=150.0)
    proj.front_side.image_asset_id = front_meta.asset_id
    proj.front_side.image_source_name = front_meta.source_name

    proj.back_side.enabled = True
    proj.back_side.background.color = "#FFFBEB"

    txt_el = DesignElement.create_text(
        x_mm=10.0,
        y_mm=10.0,
        width_mm=80.0,
        height_mm=50.0,
        props=TextProperties(
            text="З днем народження!\nЇжак, ґанок, єдність та ідея.",
            font_family="Arial",
            font_size_pt=14.0,
            bold=True,
            underline=True,
            color="#1E3A8A",
        ),
        z_index=0,
        name="Привітання",
    )
    img_el = DesignElement.create_image(
        x_mm=20.0,
        y_mm=70.0,
        width_mm=60.0,
        height_mm=60.0,
        props=ImageProperties(asset_id=logo_meta.asset_id, source_name=logo_meta.source_name),
        z_index=1,
        name="Логотип",
    )
    proj.back_side.elements = [txt_el, img_el]
    return proj


@pytest.mark.parametrize("fmt,orient,expected_mm", [
    (SheetFormat.A4, SheetOrientation.PORTRAIT, (210.0, 297.0)),
    (SheetFormat.A4, SheetOrientation.LANDSCAPE, (297.0, 210.0)),
    (SheetFormat.A5, SheetOrientation.PORTRAIT, (148.0, 210.0)),
    (SheetFormat.A5, SheetOrientation.LANDSCAPE, (210.0, 148.0)),
])
def test_pdf_exact_iso_216_page_dimensions(
    asset_store: AssetStore,
    sample_front_image: Path,
    sample_small_image: Path,
    fmt: SheetFormat,
    orient: SheetOrientation,
    expected_mm: tuple[float, float],
) -> None:
    proj = _make_sample_project(asset_store, sample_front_image, sample_small_image)
    proj.postcard_width_mm = 70.0
    proj.postcard_height_mm = 100.0
    plan = LayoutOptimizer().optimize(70.0, 100.0, fmt, orient, total_quantity=3)

    gen = PdfGenerator(asset_store)
    pdf_bytes = gen.generate_sheets_pdf_bytes(
        proj, plan, options=PdfExportOptions(export_mode=PdfExportMode.COMBINED_DUPLEX)
    )

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        assert len(doc) == plan.page_count * 2
        for page in doc:
            rect = page.rect
            assert rect.width == pytest.approx(mm_to_pt(expected_mm[0]), abs=0.2)
            assert rect.height == pytest.approx(mm_to_pt(expected_mm[1]), abs=0.2)


def test_pdf_three_export_modes_and_ukrainian_embedded_fonts(
    asset_store: AssetStore,
    sample_front_image: Path,
    sample_small_image: Path,
    tmp_path: Path,
) -> None:
    proj = _make_sample_project(asset_store, sample_front_image, sample_small_image)
    plan = LayoutOptimizer().optimize(
        100.0, 150.0, SheetFormat.A4, SheetOrientation.PORTRAIT, total_quantity=5
    )
    assert plan.page_count == 3  # 2 per A4 sheet -> 3 sheets (2, 2, 1)

    gen = PdfGenerator(asset_store)

    # Mode 1: Combined duplex -> 6 alternating pages
    combined_path = gen.export_pdf(
        tmp_path / "combined.pdf",
        proj,
        plan,
        options=PdfExportOptions(
            export_mode=PdfExportMode.COMBINED_DUPLEX,
            crop_marks=True,
            show_safe_area=True,
            show_helper_lines=True,
            show_page_numbers=True,
        ),
    )
    with pymupdf.open(combined_path) as doc:
        assert len(doc) == 6
        # Back page (index 1) must contain Ukrainian text and embedded TTF font!
        back_text = doc[1].get_text()
        assert "З днем народження!" in back_text
        assert "Їжак" in back_text
        assert "ґанок" in back_text
        assert "єдність" in back_text
        fonts = doc[1].get_fonts()
        assert len(fonts) >= 1
        # Embedded TrueType subsets carry a 6-char subset prefix "ABCDEF+FontName"
        assert any("+" in f[3] and f[2] in ("TrueType", "Type0") for f in fonts), f"Fonts: {fonts}"

    # Mode 2: Front only -> 3 pages
    front_bytes = gen.generate_sheets_pdf_bytes(
        proj, plan, options=PdfExportOptions(export_mode=PdfExportMode.FRONT_ONLY)
    )
    with pymupdf.open(stream=front_bytes, filetype="pdf") as doc:
        assert len(doc) == 3

    # Mode 3: Back only -> 3 pages
    back_bytes = gen.generate_sheets_pdf_bytes(
        proj, plan, options=PdfExportOptions(export_mode=PdfExportMode.BACK_ONLY)
    )
    with pymupdf.open(stream=back_bytes, filetype="pdf") as doc:
        assert len(doc) == 3
        assert "Їжак" in doc[0].get_text()


def test_calibration_test_sheet_pdf_and_raster_preview(
    asset_store: AssetStore,
) -> None:
    gen = PdfGenerator(asset_store)
    cal_bytes = gen.generate_calibration_test_pdf_bytes(
        SheetFormat.A4, SheetOrientation.PORTRAIT, FlipMode.LONG_EDGE
    )
    with pymupdf.open(stream=cal_bytes, filetype="pdf") as doc:
        assert len(doc) == 2
        front_txt = doc[0].get_text()
        assert "TOP / ВЕРХ" in front_txt
        assert "BOTTOM / НИЗ" in front_txt
        assert "CAL-1" in front_txt
        back_txt = doc[1].get_text()
        assert "ЗВОРОТНА СТОРОНА" in back_txt
        assert "CAL-1" in back_txt

    imgs = render_pdf_bytes_to_pil_pages(cal_bytes, dpi=72.0)
    assert len(imgs) == 2
    assert imgs[0].width > 500 and imgs[0].height > 700


def test_canvas_renderer_diagnostics_and_back_presets(
    asset_store: AssetStore, sample_front_image: Path, sample_small_image: Path
) -> None:
    proj = _make_sample_project(asset_store, sample_front_image, sample_small_image)
    renderer = CanvasRenderer(asset_store)

    # Test all 4 structured presets place elements cleanly inside postcard bounds
    for preset in (
        BackLayoutPreset.TEXT_TOP_IMAGE_BOTTOM,
        BackLayoutPreset.IMAGE_TOP_TEXT_BOTTOM,
        BackLayoutPreset.TEXT_LEFT_IMAGE_RIGHT,
        BackLayoutPreset.IMAGE_LEFT_TEXT_RIGHT,
    ):
        apply_back_layout_preset(proj, preset)
        for el in proj.back_side.elements:
            assert el.position_x >= 0
            assert el.position_y >= 0
            assert el.position_x + el.width <= proj.postcard_width_mm + 1e-4
            assert el.position_y + el.height <= proj.postcard_height_mm + 1e-4

    # Render front & back PIL images cleanly
    front_pil = renderer.render_front_pil(proj, dpi=100.0)
    back_pil = renderer.render_back_pil(proj, dpi=100.0)
    assert front_pil.width > 350 and back_pil.width == front_pil.width

    # Overflow detection works when font is huge inside tiny box
    proj.back_side.elements[0].height = 5.0
    proj.back_side.elements[0].set_text_props(
        TextProperties(text="Дуже довгий український текст " * 10, font_size_pt=24.0)
    )
    diag = renderer.inspect_back(proj)
    assert any(w.code == "text_overflow" for w in diag.warnings)
