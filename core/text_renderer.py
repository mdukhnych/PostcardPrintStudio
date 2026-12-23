"""Unified physical-mm text layout and rendering engine.

Measures text strictly using ReportLab TrueType metrics (in typographic points)
and converts positions to physical millimeters so Editor, Preview, and PDF Export
render identical line breaks, sizes, alignments, and overflow diagnostics.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageColor, ImageDraw
from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas as RLCanvas

from core.font_manager import FontManager, FontVariant, get_font_manager
from core.models.postcard import (
    DesignElement,
    HorizontalAlign,
    TextProperties,
    VerticalAlign,
)
from core.units import mm_to_pt, mm_to_px, pt_to_mm, pt_to_px


@dataclass(frozen=True)
class PositionedLine:
    """One wrapped line positioned inside element-local top-left mm coordinates."""

    text: str
    x_mm: float
    baseline_y_mm: float
    top_y_mm: float
    width_mm: float
    line_height_mm: float
    underline_y_mm: float
    underline_thickness_mm: float


@dataclass(frozen=True)
class TextLayoutResult:
    """Deterministic text layout output shared by CanvasRenderer and PdfGenerator."""

    lines: list[PositionedLine]
    variant: FontVariant
    font_size_pt: float
    letter_spacing_pt: float
    ascent_mm: float
    descent_mm: float
    content_height_mm: float
    inner_width_mm: float
    inner_height_mm: float
    overflow_vertical: bool
    overflow_horizontal: bool

    @property
    def has_overflow(self) -> bool:
        return self.overflow_vertical or self.overflow_horizontal


def _parse_hex_rgba(hex_color: str) -> tuple[int, int, int, int]:
    try:
        rgb = ImageColor.getrgb(hex_color)
        if len(rgb) == 4:
            return rgb  # type: ignore[return-value]
        return (rgb[0], rgb[1], rgb[2], 255)
    except Exception:
        return (30, 41, 59, 255)


class TextLayoutEngine:
    """Computes exact physical-mm line layout and draws identically to ReportLab and Pillow."""

    def __init__(self, font_manager: FontManager | None = None) -> None:
        self.font_manager = font_manager or get_font_manager()

    def _wrap_paragraph(
        self,
        paragraph: str,
        max_width_pt: float,
        variant: FontVariant,
        font_size_pt: float,
        letter_spacing_pt: float,
        word_wrap: bool,
    ) -> list[str]:
        if paragraph == "":
            return [""]
        if not word_wrap or max_width_pt <= 1.0:
            return [paragraph]

        fm = self.font_manager
        words = paragraph.split(" ")
        lines: list[str] = []
        current = ""

        for word in words:
            candidate = word if not current else f"{current} {word}"
            if fm.measure_string_pt(candidate, variant, font_size_pt, letter_spacing_pt) <= max_width_pt + 0.01:
                current = candidate
                continue

            if current:
                lines.append(current)
                current = ""

            # Single word fits on a fresh line?
            if fm.measure_string_pt(word, variant, font_size_pt, letter_spacing_pt) <= max_width_pt + 0.01:
                current = word
            else:
                # Break overly long word by character so text never clips invisibly
                chunk = ""
                for ch in word:
                    test = chunk + ch
                    if chunk and fm.measure_string_pt(test, variant, font_size_pt, letter_spacing_pt) > max_width_pt + 0.01:
                        lines.append(chunk)
                        chunk = ch
                    else:
                        chunk = test
                current = chunk

        if current or not lines:
            lines.append(current)
        return lines

    def layout_element(self, element: DesignElement) -> TextLayoutResult:
        props = element.text_props()
        return self.layout_text(props, element.width, element.height)

    def layout_text(
        self, props: TextProperties, box_width_mm: float, box_height_mm: float
    ) -> TextLayoutResult:
        fm = self.font_manager
        variant = fm.resolve_variant(props.font_family, bold=props.bold, italic=props.italic)

        inner_w_mm = max(0.5, box_width_mm - props.padding_left_mm - props.padding_right_mm)
        inner_h_mm = max(0.5, box_height_mm - props.padding_top_mm - props.padding_bottom_mm)
        max_w_pt = mm_to_pt(inner_w_mm)

        ascent_ratio, descent_ratio = fm.get_font_metrics_ratio(variant)
        font_size_mm = pt_to_mm(props.font_size_pt)
        ascent_mm = font_size_mm * ascent_ratio
        descent_mm = font_size_mm * descent_ratio
        glyph_height_mm = ascent_mm + descent_mm
        line_step_mm = font_size_mm * max(0.6, props.line_spacing)

        paragraphs = props.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        raw_lines: list[str] = []
        for para in paragraphs:
            raw_lines.extend(
                self._wrap_paragraph(
                    para,
                    max_w_pt,
                    variant,
                    props.font_size_pt,
                    props.letter_spacing_pt,
                    props.word_wrap,
                )
            )

        if not raw_lines:
            raw_lines = [""]

        if len(raw_lines) == 1:
            content_h_mm = glyph_height_mm
        else:
            content_h_mm = glyph_height_mm + (len(raw_lines) - 1) * line_step_mm

        overflow_vertical = content_h_mm > inner_h_mm + 0.15
        overflow_horizontal = False

        # Vertical alignment offset inside inner box
        if props.vertical_align == VerticalAlign.TOP:
            start_y_mm = props.padding_top_mm
        elif props.vertical_align == VerticalAlign.BOTTOM:
            start_y_mm = props.padding_top_mm + max(0.0, inner_h_mm - content_h_mm)
        else:  # MIDDLE
            start_y_mm = props.padding_top_mm + max(0.0, (inner_h_mm - content_h_mm) / 2.0)

        underline_thickness_mm = max(0.12, font_size_mm * 0.065)
        underline_offset_mm = max(0.15, descent_mm * 0.45)

        positioned: list[PositionedLine] = []
        for i, line_text in enumerate(raw_lines):
            w_pt = fm.measure_string_pt(
                line_text, variant, props.font_size_pt, props.letter_spacing_pt
            )
            w_mm = pt_to_mm(w_pt)
            if w_mm > inner_w_mm + 0.15:
                overflow_horizontal = True

            if props.horizontal_align == HorizontalAlign.LEFT:
                x_mm = props.padding_left_mm
            elif props.horizontal_align == HorizontalAlign.RIGHT:
                x_mm = props.padding_left_mm + (inner_w_mm - w_mm)
            else:  # CENTER
                x_mm = props.padding_left_mm + (inner_w_mm - w_mm) / 2.0

            top_y_mm = start_y_mm + i * line_step_mm
            baseline_y_mm = top_y_mm + ascent_mm
            underline_y_mm = baseline_y_mm + underline_offset_mm

            positioned.append(
                PositionedLine(
                    text=line_text,
                    x_mm=x_mm,
                    baseline_y_mm=baseline_y_mm,
                    top_y_mm=top_y_mm,
                    width_mm=w_mm,
                    line_height_mm=line_step_mm,
                    underline_y_mm=underline_y_mm,
                    underline_thickness_mm=underline_thickness_mm,
                )
            )

        return TextLayoutResult(
            lines=positioned,
            variant=variant,
            font_size_pt=props.font_size_pt,
            letter_spacing_pt=props.letter_spacing_pt,
            ascent_mm=ascent_mm,
            descent_mm=descent_mm,
            content_height_mm=content_h_mm,
            inner_width_mm=inner_w_mm,
            inner_height_mm=inner_h_mm,
            overflow_vertical=overflow_vertical,
            overflow_horizontal=overflow_horizontal,
        )

    def draw_on_reportlab(
        self,
        rl_canvas: RLCanvas,
        element: DesignElement,
        layout: TextLayoutResult,
        card_height_mm: float,
    ) -> None:
        """Render the exact laid-out text onto a ReportLab canvas in card-local coordinates.

        Expects the ReportLab CTM to be already translated/rotated so (0, 0) is the
        bottom-left of the postcard and Y points upward.
        """
        props = element.text_props()
        cx_mm = element.position_x + element.width / 2.0
        cy_top_mm = element.position_y + element.height / 2.0
        cx_pt = mm_to_pt(cx_mm)
        cy_pt = mm_to_pt(card_height_mm - cy_top_mm)

        rl_canvas.saveState()
        rl_canvas.translate(cx_pt, cy_pt)
        if abs(element.rotation) > 1e-4:
            # Visual clockwise rotation == negative angle in ReportLab bottom-left space
            rl_canvas.rotate(-element.rotation)

        # Element-local top-left in centered coords is (-w/2, +h/2)
        half_w_pt = mm_to_pt(element.width / 2.0)
        half_h_pt = mm_to_pt(element.height / 2.0)

        # Clip to element bounding box
        clip_path = rl_canvas.beginPath()
        clip_path.rect(-half_w_pt, -half_h_pt, mm_to_pt(element.width), mm_to_pt(element.height))
        rl_canvas.clipPath(clip_path, stroke=0, fill=0)

        try:
            color = HexColor(props.color)
        except Exception:
            color = HexColor("#1E293B")
        rl_canvas.setFillColor(color)
        rl_canvas.setStrokeColor(color)

        for line in layout.lines:
            if not line.text:
                continue
            lx_pt = -half_w_pt + mm_to_pt(line.x_mm)
            ly_pt = half_h_pt - mm_to_pt(line.baseline_y_mm)

            text_obj = rl_canvas.beginText()
            text_obj.setFont(layout.variant.rl_name, layout.font_size_pt)
            if abs(layout.letter_spacing_pt) > 1e-4:
                text_obj.setCharSpace(layout.letter_spacing_pt)
            if layout.variant.faux_bold:
                text_obj.setTextRenderMode(2)  # Fill + stroke for faux bold
                rl_canvas.setLineWidth(layout.font_size_pt * 0.03)
            if layout.variant.faux_italic:
                # Apply shear matrix (~12 deg italic slant)
                text_obj.setTextTransform(1.0, 0.0, 0.21, 1.0, lx_pt, ly_pt)
            else:
                text_obj.setTextOrigin(lx_pt, ly_pt)
            text_obj.textOut(line.text)
            rl_canvas.drawText(text_obj)

            if props.underline:
                uy_pt = half_h_pt - mm_to_pt(line.underline_y_mm)
                rl_canvas.setLineWidth(mm_to_pt(line.underline_thickness_mm))
                rl_canvas.line(lx_pt, uy_pt, lx_pt + mm_to_pt(line.width_mm), uy_pt)

        rl_canvas.restoreState()

    def render_element_to_pil(
        self,
        element: DesignElement,
        layout: TextLayoutResult,
        dpi: float,
    ) -> Image.Image:
        """Render the element's unrotated text box onto a transparent RGBA Pillow image at DPI."""
        props = element.text_props()
        box_w_px = max(1, int(round(mm_to_px(element.width, dpi))))
        box_h_px = max(1, int(round(mm_to_px(element.height, dpi))))
        layer = Image.new("RGBA", (box_w_px, box_h_px), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        font_size_px = pt_to_px(layout.font_size_pt, dpi)
        pil_font = self.font_manager.get_pil_font(layout.variant, font_size_px)
        rgba = _parse_hex_rgba(props.color)
        stroke_w = max(1, int(round(font_size_px * 0.035))) if layout.variant.faux_bold else 0

        for line in layout.lines:
            if not line.text:
                continue
            x_px = mm_to_px(line.x_mm, dpi)
            baseline_px = mm_to_px(line.baseline_y_mm, dpi)

            if abs(layout.letter_spacing_pt) > 1e-4:
                cursor_mm = line.x_mm
                for ch in line.text:
                    draw.text(
                        (mm_to_px(cursor_mm, dpi), baseline_px),
                        ch,
                        font=pil_font,
                        fill=rgba,
                        anchor="ls",
                        stroke_width=stroke_w,
                        stroke_fill=rgba if stroke_w else None,
                    )
                    ch_w_pt = self.font_manager.measure_string_pt(
                        ch, layout.variant, layout.font_size_pt, 0.0
                    )
                    cursor_mm += pt_to_mm(ch_w_pt + layout.letter_spacing_pt)
            else:
                draw.text(
                    (x_px, baseline_px),
                    line.text,
                    font=pil_font,
                    fill=rgba,
                    anchor="ls",
                    stroke_width=stroke_w,
                    stroke_fill=rgba if stroke_w else None,
                )

            if props.underline:
                uy_px = mm_to_px(line.underline_y_mm, dpi)
                lw_px = max(1, int(round(mm_to_px(line.underline_thickness_mm, dpi))))
                draw.line(
                    [(x_px, uy_px), (x_px + mm_to_px(line.width_mm, dpi), uy_px)],
                    fill=rgba,
                    width=lw_px,
                )

        return layer
