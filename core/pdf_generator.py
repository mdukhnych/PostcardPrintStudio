"""Print-ready PDF generation (ReportLab) and exact PDF rasterization (PyMuPDF).

Generates exact ISO 216 (A4/A5) PDFs without auto-scaling, embeds Ukrainian
TrueType fonts, draws prepress marks (crop marks, bleed, safe area, helper lines,
page numbers), supports all 3 export modes, and builds calibration test sheets.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Callable

import pymupdf
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas as RLCanvas

from core.canvas_renderer import CanvasRenderer
from core.duplex_transform import BackSlotPlacement, DuplexTransform
from core.font_manager import FontManager, get_font_manager
from core.image_processor import AssetStore
from core.models.layout import (
    LayoutPage,
    LayoutPlan,
    LayoutSlot,
    SheetFormat,
    SheetOrientation,
    get_sheet_dimensions_mm,
)
from core.models.postcard import PostcardProject
from core.models.printing import (
    CalibrationSettings,
    FlipMode,
    PdfExportMode,
    PdfExportOptions,
    PrintSettings,
)
from core.units import mm_to_pt

logger = logging.getLogger(__name__)


class PdfGenerator:
    """Builds exact physical-dimension PDFs from PostcardProject + LayoutPlan."""

    def __init__(
        self,
        asset_store: AssetStore,
        font_manager: FontManager | None = None,
    ) -> None:
        self.asset_store = asset_store
        self.font_manager = font_manager or get_font_manager()
        self.renderer = CanvasRenderer(asset_store, self.font_manager)

    def _ui_font_name(self, bold: bool = False) -> str:
        variant = self.font_manager.resolve_variant(self.font_manager.default_family, bold=bold)
        return variant.rl_name

    # ------------------------------------------------------------------
    # Prepress marks (in sheet ReportLab pt space)
    # ------------------------------------------------------------------
    def _draw_crop_marks(
        self,
        c: RLCanvas,
        slot_x_mm: float,
        slot_y_mm: float,
        slot_w_mm: float,
        slot_h_mm: float,
        sheet_h_mm: float,
        bleed_mm: float = 0.0,
        mark_len_mm: float = 3.2,
    ) -> None:
        """Draw crisp corner crop marks aligned strictly to the trim box edges."""
        gap = max(0.8, bleed_mm + 0.5)
        x0 = slot_x_mm
        x1 = slot_x_mm + slot_w_mm
        y_top = sheet_h_mm - slot_y_mm
        y_bot = sheet_h_mm - (slot_y_mm + slot_h_mm)

        c.saveState()
        c.setStrokeColor(HexColor("#111827"))
        c.setLineWidth(0.35)

        def _line(ax: float, ay: float, bx: float, by: float) -> None:
            c.line(mm_to_pt(ax), mm_to_pt(ay), mm_to_pt(bx), mm_to_pt(by))

        # Top-Left
        _line(x0 - gap - mark_len_mm, y_top, x0 - gap, y_top)
        _line(x0, y_top + gap, x0, y_top + gap + mark_len_mm)
        # Top-Right
        _line(x1 + gap, y_top, x1 + gap + mark_len_mm, y_top)
        _line(x1, y_top + gap, x1, y_top + gap + mark_len_mm)
        # Bottom-Left
        _line(x0 - gap - mark_len_mm, y_bot, x0 - gap, y_bot)
        _line(x0, y_bot - gap - mark_len_mm, x0, y_bot - gap)
        # Bottom-Right
        _line(x1 + gap, y_bot, x1 + gap + mark_len_mm, y_bot)
        _line(x1, y_bot - gap - mark_len_mm, x1, y_bot - gap)
        c.restoreState()

    def _draw_safe_area_box(
        self,
        c: RLCanvas,
        card_w_mm: float,
        card_h_mm: float,
        safe_mm: float,
    ) -> None:
        if safe_mm <= 0 or safe_mm * 2 >= min(card_w_mm, card_h_mm):
            return
        c.saveState()
        c.setStrokeColor(HexColor("#2563EB"))
        c.setLineWidth(0.4)
        c.setDash(3, 2)
        c.rect(
            mm_to_pt(safe_mm),
            mm_to_pt(safe_mm),
            mm_to_pt(card_w_mm - 2 * safe_mm),
            mm_to_pt(card_h_mm - 2 * safe_mm),
            stroke=1,
            fill=0,
        )
        c.restoreState()

    def _draw_sheet_helpers(
        self,
        c: RLCanvas,
        plan: LayoutPlan,
        is_back: bool,
        slots_info: list[tuple[str, float, float, float, float, int]],
    ) -> None:
        """Draw printable-area boundary, sheet center axes, and slot ID labels."""
        pa = plan.printable_area
        sh = plan.sheet_height_mm
        sw = plan.sheet_width_mm

        c.saveState()
        # Printable area dashed outline
        c.setStrokeColor(HexColor("#94A3B8"))
        c.setLineWidth(0.45)
        c.setDash(4, 3)
        c.rect(
            mm_to_pt(pa.x_mm),
            mm_to_pt(sh - (pa.y_mm + pa.height_mm)),
            mm_to_pt(pa.width_mm),
            mm_to_pt(pa.height_mm),
            stroke=1,
            fill=0,
        )

        # Sheet center hairline marks
        c.setDash(2, 2)
        c.setStrokeColor(HexColor("#CBD5E1"))
        c.line(mm_to_pt(sw / 2.0), mm_to_pt(2.0), mm_to_pt(sw / 2.0), mm_to_pt(sh - 2.0))
        c.line(mm_to_pt(2.0), mm_to_pt(sh / 2.0), mm_to_pt(sw - 2.0), mm_to_pt(sh / 2.0))

        # Slot boundary & ID tags
        c.setDash()
        c.setFont(self._ui_font_name(bold=True), 6.5)
        tag_color = HexColor("#0F766E") if is_back else HexColor("#1D4ED8")
        c.setFillColor(tag_color)
        c.setStrokeColor(tag_color)
        c.setLineWidth(0.35)
        for slot_id, x, y, w, h, rot in slots_info:
            ry = sh - (y + h)
            c.rect(mm_to_pt(x), mm_to_pt(ry), mm_to_pt(w), mm_to_pt(h), stroke=1, fill=0)
            label = f"{slot_id} ({rot}°)"
            c.drawString(mm_to_pt(x + 1.2), mm_to_pt(sh - y - 3.0), label)
        c.restoreState()

    def _draw_page_footer(
        self,
        c: RLCanvas,
        plan: LayoutPlan,
        page_index: int,
        is_back: bool,
        flip_mode: FlipMode,
    ) -> None:
        c.saveState()
        font_name = self._ui_font_name(bold=False)
        c.setFont(font_name, 7.0)
        c.setFillColor(HexColor("#64748B"))
        side_label = f"Зворотна сторона ({flip_mode.label_uk()})" if is_back else "Лицьова сторона"
        text = (
            f"Аркуш {page_index + 1} із {plan.page_count}  •  {side_label}  •  "
            f"{plan.sheet_format.value} {plan.sheet_orientation.label_uk()}  •  "
            f"Листівок на аркуші: {len(plan.pages[page_index].slots)}"
        )
        c.drawCentredString(mm_to_pt(plan.sheet_width_mm / 2.0), mm_to_pt(2.2), text)
        c.restoreState()

    # ------------------------------------------------------------------
    # Rendering Front & Back Sheet Pages onto a ReportLab Canvas
    # ------------------------------------------------------------------
    def _draw_slot_content(
        self,
        c: RLCanvas,
        project: PostcardProject,
        slot_x_mm: float,
        slot_y_mm: float,
        slot_w_mm: float,
        slot_h_mm: float,
        card_w_mm: float,
        card_h_mm: float,
        rotation_deg: int,
        sheet_h_mm: float,
        is_back: bool,
        options: PdfExportOptions,
    ) -> None:
        cx_pt = mm_to_pt(slot_x_mm + slot_w_mm / 2.0)
        cy_pt = mm_to_pt(sheet_h_mm - (slot_y_mm + slot_h_mm / 2.0))

        c.saveState()
        c.translate(cx_pt, cy_pt)
        if rotation_deg % 360 != 0:
            c.rotate(-(rotation_deg % 360))
        c.translate(-mm_to_pt(card_w_mm / 2.0), -mm_to_pt(card_h_mm / 2.0))

        if is_back:
            self.renderer.draw_back_on_reportlab(c, project, bleed_mm=options.bleed_mm)
        else:
            self.renderer.draw_front_on_reportlab(c, project, bleed_mm=options.bleed_mm)

        if options.show_safe_area:
            self._draw_safe_area_box(c, card_w_mm, card_h_mm, options.safe_area_mm)

        c.restoreState()

        if options.crop_marks:
            self._draw_crop_marks(
                c,
                slot_x_mm,
                slot_y_mm,
                slot_w_mm,
                slot_h_mm,
                sheet_h_mm,
                bleed_mm=options.bleed_mm,
            )

    def _render_front_sheet_page(
        self,
        c: RLCanvas,
        project: PostcardProject,
        plan: LayoutPlan,
        page: LayoutPage,
        options: PdfExportOptions,
        flip_mode: FlipMode,
    ) -> None:
        c.setPageSize((mm_to_pt(plan.sheet_width_mm), mm_to_pt(plan.sheet_height_mm)))
        # Crisp white paper background
        c.saveState()
        c.setFillColor(HexColor("#FFFFFF"))
        c.rect(
            0,
            0,
            mm_to_pt(plan.sheet_width_mm),
            mm_to_pt(plan.sheet_height_mm),
            stroke=0,
            fill=1,
        )
        c.restoreState()

        for slot in page.slots:
            self._draw_slot_content(
                c,
                project,
                slot.x_mm,
                slot.y_mm,
                slot.width_mm,
                slot.height_mm,
                slot.card_width_mm,
                slot.card_height_mm,
                slot.rotation_deg,
                plan.sheet_height_mm,
                is_back=False,
                options=options,
            )

        if options.show_helper_lines:
            info = [
                (s.slot_id, s.x_mm, s.y_mm, s.width_mm, s.height_mm, s.rotation_deg)
                for s in page.slots
            ]
            self._draw_sheet_helpers(c, plan, is_back=False, slots_info=info)

        if options.show_page_numbers:
            self._draw_page_footer(c, plan, page.page_index, is_back=False, flip_mode=flip_mode)

        c.showPage()

    def _apply_calibration_ctm(
        self,
        c: RLCanvas,
        sheet_w_mm: float,
        sheet_h_mm: float,
        calibration: CalibrationSettings | None,
    ) -> None:
        if calibration is None:
            return
        cal = calibration.clamped()
        if (
            abs(cal.horizontal_offset_mm) < 1e-6
            and abs(cal.vertical_offset_mm) < 1e-6
            and abs(cal.rotation_offset_deg) < 1e-6
            and abs(cal.scale_x - 1.0) < 1e-6
            and abs(cal.scale_y - 1.0) < 1e-6
        ):
            return
        cx_pt = mm_to_pt(sheet_w_mm / 2.0)
        cy_pt = mm_to_pt(sheet_h_mm / 2.0)
        c.translate(
            cx_pt + mm_to_pt(cal.horizontal_offset_mm),
            cy_pt - mm_to_pt(cal.vertical_offset_mm),
        )
        if abs(cal.rotation_offset_deg) > 1e-6:
            c.rotate(-cal.rotation_offset_deg)
        if abs(cal.scale_x - 1.0) > 1e-6 or abs(cal.scale_y - 1.0) > 1e-6:
            c.scale(cal.scale_x, cal.scale_y)
        c.translate(-cx_pt, -cy_pt)

    def _render_back_sheet_page(
        self,
        c: RLCanvas,
        project: PostcardProject,
        plan: LayoutPlan,
        page: LayoutPage,
        settings: PrintSettings,
        options: PdfExportOptions,
        calibration: CalibrationSettings | None = None,
    ) -> None:
        c.setPageSize((mm_to_pt(plan.sheet_width_mm), mm_to_pt(plan.sheet_height_mm)))
        c.saveState()
        c.setFillColor(HexColor("#FFFFFF"))
        c.rect(
            0,
            0,
            mm_to_pt(plan.sheet_width_mm),
            mm_to_pt(plan.sheet_height_mm),
            stroke=0,
            fill=1,
        )
        c.restoreState()

        back_slots: list[BackSlotPlacement] = DuplexTransform.transform_page(
            page,
            plan.sheet_width_mm,
            plan.sheet_height_mm,
            settings.flip_mode,
            custom_mirror_x=settings.custom_mirror_x,
            custom_mirror_y=settings.custom_mirror_y,
            custom_back_rotation_deg=settings.custom_back_rotation_deg,
        )

        cal = calibration if calibration is not None else settings.calibration
        c.saveState()
        self._apply_calibration_ctm(c, plan.sheet_width_mm, plan.sheet_height_mm, cal)

        for bs in back_slots:
            self._draw_slot_content(
                c,
                project,
                bs.x_mm,
                bs.y_mm,
                bs.width_mm,
                bs.height_mm,
                bs.card_width_mm,
                bs.card_height_mm,
                bs.rotation_deg,
                plan.sheet_height_mm,
                is_back=True,
                options=options,
            )

        if options.show_helper_lines:
            info = [
                (b.slot_id, b.x_mm, b.y_mm, b.width_mm, b.height_mm, b.rotation_deg)
                for b in back_slots
            ]
            self._draw_sheet_helpers(c, plan, is_back=True, slots_info=info)

        c.restoreState()

        if options.show_page_numbers:
            self._draw_page_footer(
                c, plan, page.page_index, is_back=True, flip_mode=settings.flip_mode
            )

        c.showPage()

    # ------------------------------------------------------------------
    # Public PDF Generation API
    # ------------------------------------------------------------------
    def generate_single_postcard_pdf_bytes(
        self,
        project: PostcardProject,
        side: str = "front",
        bleed_mm: float = 0.0,
    ) -> bytes:
        """Generate a 1-page PDF of a single postcard side at exact physical mm dimensions."""
        buf = io.BytesIO()
        w_pt = mm_to_pt(project.postcard_width_mm)
        h_pt = mm_to_pt(project.postcard_height_mm)
        c = RLCanvas(buf, pagesize=(w_pt, h_pt))
        c.setTitle(f"{project.name} - {side}")
        if side == "back":
            self.renderer.draw_back_on_reportlab(c, project, bleed_mm=bleed_mm)
        else:
            self.renderer.draw_front_on_reportlab(c, project, bleed_mm=bleed_mm)
        c.showPage()
        c.save()
        return buf.getvalue()

    def generate_sheets_pdf_bytes(
        self,
        project: PostcardProject,
        plan: LayoutPlan,
        options: PdfExportOptions | None = None,
        calibration: CalibrationSettings | None = None,
        page_indices: list[int] | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> bytes:
        """Generate a print-ready sheet PDF in memory according to PdfExportMode."""
        if not plan.pages:
            raise ValueError("Немає жодного аркуша для генерації PDF. Перевірте компонування.")

        opts = options or project.print_settings.pdf_options
        settings = project.print_settings
        indices = page_indices if page_indices is not None else list(range(len(plan.pages)))

        buf = io.BytesIO()
        c = RLCanvas(
            buf,
            pagesize=(mm_to_pt(plan.sheet_width_mm), mm_to_pt(plan.sheet_height_mm)),
        )
        c.setAuthor("Postcard Print Studio")
        c.setTitle(project.name)

        total_steps = (
            len(indices) * 2
            if opts.export_mode == PdfExportMode.COMBINED_DUPLEX
            else len(indices)
        )
        step = 0

        for idx in indices:
            if cancel_check and cancel_check():
                raise InterruptedError("Операцію скасовано користувачем.")
            page = plan.pages[idx]

            if opts.export_mode in (PdfExportMode.COMBINED_DUPLEX, PdfExportMode.FRONT_ONLY):
                self._render_front_sheet_page(c, project, plan, page, opts, settings.flip_mode)
                step += 1
                if progress_cb:
                    progress_cb(step, total_steps)

            if opts.export_mode in (PdfExportMode.COMBINED_DUPLEX, PdfExportMode.BACK_ONLY):
                if cancel_check and cancel_check():
                    raise InterruptedError("Операцію скасовано користувачем.")
                self._render_back_sheet_page(
                    c, project, plan, page, settings, opts, calibration=calibration
                )
                step += 1
                if progress_cb:
                    progress_cb(step, total_steps)

        c.save()
        return buf.getvalue()

    def export_pdf(
        self,
        output_path: str | Path,
        project: PostcardProject,
        plan: LayoutPlan,
        options: PdfExportOptions | None = None,
        calibration: CalibrationSettings | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Path:
        """Write a print-ready PDF atomically to disk."""
        data = self.generate_sheets_pdf_bytes(
            project,
            plan,
            options=options,
            calibration=calibration,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return target

    # ------------------------------------------------------------------
    # Calibration Test Sheet PDF (Section 11.2)
    # ------------------------------------------------------------------
    def generate_calibration_test_pdf_bytes(
        self,
        sheet_format: SheetFormat,
        sheet_orientation: SheetOrientation,
        flip_mode: FlipMode,
        calibration: CalibrationSettings | None = None,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
        custom_back_rotation_deg: int = 0,
        side_filter: str = "both",  # "both", "front", "back"
    ) -> bytes:
        """Generate a 2-page duplex calibration test sheet with TOP/BOTTOM/LEFT/RIGHT markers,
        center vernier millimeter rulers, and 4 asymmetric numbered registration targets."""
        sw, sh = get_sheet_dimensions_mm(sheet_format, sheet_orientation)
        buf = io.BytesIO()
        c = RLCanvas(buf, pagesize=(mm_to_pt(sw), mm_to_pt(sh)))
        c.setTitle("Postcard Print Studio — Калібрувальний тест")
        font_r = self._ui_font_name(bold=False)
        font_b = self._ui_font_name(bold=True)

        # Build 4 asymmetric test slots inside safe 15 mm margins
        m = 16.0
        usable_w = sw - 2 * m
        usable_h = sh - 2 * m
        box_w = min(55.0, (usable_w - 10.0) / 2.0)
        box_h = min(75.0, (usable_h - 16.0) / 2.0)
        test_slots = [
            LayoutSlot("CAL-1", 0, 0, m, m + 4.0, box_w, box_h, box_w, box_h, 0, 1),
            LayoutSlot("CAL-2", 0, 1, sw - m - box_w, m + 4.0, box_w, box_h, box_w, box_h, 0, 2),
            LayoutSlot("CAL-3", 0, 2, m, sh - m - box_h - 4.0, box_w, box_h, box_w, box_h, 0, 3),
            LayoutSlot("CAL-4", 0, 3, sw - m - box_w, sh - m - box_h - 4.0, box_w, box_h, box_w, box_h, 0, 4),
        ]

        def _draw_vernier(cx_mm: float, cy_top_mm: float, color_hex: str, is_back: bool) -> None:
            cx = mm_to_pt(cx_mm)
            cy = mm_to_pt(sh - cy_top_mm)
            c.saveState()
            c.setStrokeColor(HexColor(color_hex))
            c.setFillColor(HexColor(color_hex))
            c.setLineWidth(0.6)
            # Crosshair arms +/- 12 mm
            c.line(cx - mm_to_pt(12), cy, cx + mm_to_pt(12), cy)
            c.line(cx, cy - mm_to_pt(12), cx, cy + mm_to_pt(12))
            c.circle(cx, cy, mm_to_pt(2.0), stroke=1, fill=0)
            # 1 mm tick marks from -10 to +10
            c.setLineWidth(0.35)
            for mm_tick in range(-10, 11):
                if mm_tick == 0:
                    continue
                tick_len = 2.0 if mm_tick % 5 == 0 else 1.0
                tx = cx + mm_to_pt(mm_tick)
                ty = cy + mm_to_pt(mm_tick)
                c.line(tx, cy - mm_to_pt(tick_len), tx, cy + mm_to_pt(tick_len))
                c.line(cx - mm_to_pt(tick_len), ty, cx + mm_to_pt(tick_len), ty)
            c.setFont(font_r, 6.0)
            if not is_back:
                c.drawString(cx + mm_to_pt(12.5), cy - 2, "+X (мм)")
                c.drawCentredString(cx, cy - mm_to_pt(14.5), "+Y (мм)")
            c.restoreState()

        def _draw_target_box(
            slot_id: str, x: float, y: float, w: float, h: float, rot: int, is_back: bool
        ) -> None:
            cx_pt = mm_to_pt(x + w / 2.0)
            cy_pt = mm_to_pt(sh - (y + h / 2.0))
            color = "#DC2626" if is_back else "#1D4ED8"
            c.saveState()
            c.translate(cx_pt, cy_pt)
            if rot % 360 != 0:
                c.rotate(-(rot % 360))
            c.translate(-mm_to_pt(w / 2.0), -mm_to_pt(h / 2.0))

            c.setStrokeColor(HexColor(color))
            c.setFillColor(HexColor(color))
            c.setLineWidth(0.9)
            if is_back:
                c.setDash(4, 2)
            c.rect(0, 0, mm_to_pt(w), mm_to_pt(h), stroke=1, fill=0)
            c.setDash()

            # Orientation arrow pointing UP inside card
            mid_x = mm_to_pt(w / 2.0)
            c.line(mid_x, mm_to_pt(h * 0.30), mid_x, mm_to_pt(h * 0.78))
            c.line(mid_x, mm_to_pt(h * 0.78), mid_x - mm_to_pt(3.5), mm_to_pt(h * 0.78 - 4.5))
            c.line(mid_x, mm_to_pt(h * 0.78), mid_x + mm_to_pt(3.5), mm_to_pt(h * 0.78 - 4.5))

            # Asymmetric corner dot: Front TOP-RIGHT vs Back TOP-LEFT (they align through paper!)
            dot_x = mm_to_pt(5.0) if is_back else mm_to_pt(w - 5.0)
            dot_y = mm_to_pt(h - 5.0)
            c.circle(dot_x, dot_y, mm_to_pt(2.2), stroke=1, fill=1)

            c.setFont(font_b, 10.0)
            side_txt = "ЗВОРОТ" if is_back else "ЛИЦЕ"
            c.drawCentredString(mid_x, mm_to_pt(h * 0.16), f"{slot_id} ({side_txt})")
            c.setFont(font_r, 7.0)
            c.drawCentredString(mid_x, mm_to_pt(h * 0.84), "TOP / ВЕРХ")
            c.restoreState()

        # Page 1: FRONT
        if side_filter in ("both", "front"):
            c.setPageSize((mm_to_pt(sw), mm_to_pt(sh)))
            c.setStrokeColor(HexColor("#1D4ED8"))
            c.setFillColor(HexColor("#1D4ED8"))
            c.setFont(font_b, 10.0)
            c.drawCentredString(mm_to_pt(sw / 2.0), mm_to_pt(sh - 8.5), "TOP / ВЕРХ  —  ТЕСТ КАЛІБРУВАННЯ (ЛИЦЬОВА СТОРОНА)")
            c.drawCentredString(mm_to_pt(sw / 2.0), mm_to_pt(6.0), "BOTTOM / НИЗ")
            c.saveState()
            c.translate(mm_to_pt(7.5), mm_to_pt(sh / 2.0))
            c.rotate(90)
            c.drawCentredString(0, 0, "LEFT / ЛІВО")
            c.restoreState()
            c.saveState()
            c.translate(mm_to_pt(sw - 7.5), mm_to_pt(sh / 2.0))
            c.rotate(-90)
            c.drawCentredString(0, 0, "RIGHT / ПРАВО")
            c.restoreState()

            _draw_vernier(sw / 2.0, sh / 2.0, "#1D4ED8", is_back=False)
            for s in test_slots:
                _draw_target_box(s.slot_id, s.x_mm, s.y_mm, s.width_mm, s.height_mm, s.rotation_deg, is_back=False)
            c.showPage()

        # Page 2: BACK (transformed using DuplexTransform + Calibration)
        if side_filter in ("both", "back"):
            c.setPageSize((mm_to_pt(sw), mm_to_pt(sh)))
            c.saveState()
            self._apply_calibration_ctm(c, sw, sh, calibration)
            c.setStrokeColor(HexColor("#DC2626"))
            c.setFillColor(HexColor("#DC2626"))
            c.setFont(font_b, 9.0)
            c.drawCentredString(
                mm_to_pt(sw / 2.0),
                mm_to_pt(sh - 12.5),
                f"ЗВОРОТНА СТОРОНА  •  Режим: {flip_mode.label_uk()}",
            )
            _draw_vernier(sw / 2.0, sh / 2.0, "#DC2626", is_back=True)
            for s in test_slots:
                bs = DuplexTransform.transform_slot(
                    s,
                    sw,
                    sh,
                    flip_mode,
                    custom_mirror_x=custom_mirror_x,
                    custom_mirror_y=custom_mirror_y,
                    custom_back_rotation_deg=custom_back_rotation_deg,
                )
                _draw_target_box(bs.slot_id, bs.x_mm, bs.y_mm, bs.width_mm, bs.height_mm, bs.rotation_deg, is_back=True)
            c.restoreState()
            c.showPage()

        c.save()
        return buf.getvalue()


def render_pdf_bytes_to_pil_pages(
    pdf_bytes: bytes,
    dpi: float = 150.0,
    page_indices: list[int] | None = None,
) -> list[Image.Image]:
    """Rasterize PDF pages accurately via PyMuPDF (used for exact Preview and Printing)."""
    images: list[Image.Image] = []
    scale = dpi / 72.0
    mat = pymupdf.Matrix(scale, scale)
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        targets = page_indices if page_indices is not None else list(range(len(doc)))
        for idx in targets:
            if 0 <= idx < len(doc):
                pix = doc[idx].get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                images.append(img)
    return images


def render_pdf_page_to_pil(pdf_bytes: bytes, page_index: int = 0, dpi: float = 150.0) -> Image.Image:
    pages = render_pdf_bytes_to_pil_pages(pdf_bytes, dpi=dpi, page_indices=[page_index])
    if not pages:
        raise IndexError(f"Сторінка PDF #{page_index} не знайдена.")
    return pages[0]
