"""Shared postcard rendering engine for Editor, Preview, and ReportLab PDF export.

Ensures front and back sides render with identical physical mm geometry across
raster previews (PIL/QImage) and vector PDF generation (ReportLab).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from PIL import Image, ImageColor
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas as RLCanvas

from core.font_manager import FontManager, get_font_manager
from core.image_processor import AssetStore, ImagePlacement, compute_image_placement
from core.models.postcard import (
    BackLayoutPreset,
    DesignElement,
    ElementType,
    HorizontalAlign,
    ImageFitMode,
    PostcardProject,
    VerticalAlign,
)
from core.text_renderer import TextLayoutEngine, TextLayoutResult
from core.units import mm_to_pt, mm_to_px


@dataclass
class RenderWarning:
    code: str  # "low_dpi", "text_overflow", "out_of_bounds", "missing_asset"
    side: str  # "front" or "back"
    message_uk: str
    element_id: str | None = None


@dataclass
class SideDiagnostics:
    warnings: list[RenderWarning] = field(default_factory=list)
    front_dpi: float | None = None
    text_layouts: dict[str, TextLayoutResult] = field(default_factory=dict)
    image_placements: dict[str, ImagePlacement] = field(default_factory=dict)


def _parse_rgb(hex_color: str, fallback: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    try:
        rgb = ImageColor.getrgb(hex_color)
        return (rgb[0], rgb[1], rgb[2])
    except Exception:
        return fallback


def apply_back_layout_preset(project: PostcardProject, preset: BackLayoutPreset) -> None:
    """Arrange text and image elements on the back side according to one of the 4 structured presets."""
    back = project.back_side
    back.layout_preset = preset
    if preset == BackLayoutPreset.FREE:
        return

    w = project.postcard_width_mm
    h = project.postcard_height_mm
    margin = max(3.0, min(w, h) * 0.06)
    gap = max(2.5, min(w, h) * 0.03)
    usable_w = max(4.0, w - 2 * margin)
    usable_h = max(4.0, h - 2 * margin)

    texts = [e for e in back.sorted_elements() if e.element_type == ElementType.TEXT and e.visible]
    images = [e for e in back.sorted_elements() if e.element_type == ElementType.IMAGE and e.visible]

    if not texts and not images:
        return

    def _assign_group(items: list[DesignElement], rx: float, ry: float, rw: float, rh: float, vertical_stack: bool) -> None:
        if not items:
            return
        n = len(items)
        if vertical_stack:
            item_h = max(2.0, (rh - gap * (n - 1)) / n)
            for i, el in enumerate(items):
                el.position_x = rx
                el.position_y = ry + i * (item_h + gap)
                el.width = rw
                el.height = item_h
                el.rotation = 0.0
        else:
            item_w = max(2.0, (rw - gap * (n - 1)) / n)
            for i, el in enumerate(items):
                el.position_x = rx + i * (item_w + gap)
                el.position_y = ry
                el.width = item_w
                el.height = rh
                el.rotation = 0.0

    if not images:
        _assign_group(texts, margin, margin, usable_w, usable_h, vertical_stack=True)
        return
    if not texts:
        _assign_group(images, margin, margin, usable_w, usable_h, vertical_stack=True)
        return

    if preset == BackLayoutPreset.TEXT_TOP_IMAGE_BOTTOM:
        top_h = (usable_h - gap) * 0.48
        bot_h = usable_h - gap - top_h
        _assign_group(texts, margin, margin, usable_w, top_h, vertical_stack=True)
        _assign_group(images, margin, margin + top_h + gap, usable_w, bot_h, vertical_stack=False)
    elif preset == BackLayoutPreset.IMAGE_TOP_TEXT_BOTTOM:
        top_h = (usable_h - gap) * 0.52
        bot_h = usable_h - gap - top_h
        _assign_group(images, margin, margin, usable_w, top_h, vertical_stack=False)
        _assign_group(texts, margin, margin + top_h + gap, usable_w, bot_h, vertical_stack=True)
    elif preset == BackLayoutPreset.TEXT_LEFT_IMAGE_RIGHT:
        left_w = (usable_w - gap) * 0.50
        right_w = usable_w - gap - left_w
        _assign_group(texts, margin, margin, left_w, usable_h, vertical_stack=True)
        _assign_group(images, margin + left_w + gap, margin, right_w, usable_h, vertical_stack=True)
    elif preset == BackLayoutPreset.IMAGE_LEFT_TEXT_RIGHT:
        left_w = (usable_w - gap) * 0.50
        right_w = usable_w - gap - left_w
        _assign_group(images, margin, margin, left_w, usable_h, vertical_stack=True)
        _assign_group(texts, margin + left_w + gap, margin, right_w, usable_h, vertical_stack=True)


def _element_corners_out_of_bounds(el: DesignElement, card_w: float, card_h: float, tol: float = 0.25) -> bool:
    cx = el.position_x + el.width / 2.0
    cy = el.position_y + el.height / 2.0
    rad = math.radians(el.rotation)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    hw = el.width / 2.0
    hh = el.height / 2.0
    for dx, dy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
        px = cx + dx * cos_a - dy * sin_a
        py = cy + dx * sin_a + dy * cos_a
        if px < -tol or py < -tol or px > card_w + tol or py > card_h + tol:
            return True
    return False


class CanvasRenderer:
    """Single source of truth for inspecting diagnostics and rendering postcard sides."""

    def __init__(
        self,
        asset_store: AssetStore,
        font_manager: FontManager | None = None,
    ) -> None:
        self.asset_store = asset_store
        self.font_manager = font_manager or get_font_manager()
        self.text_engine = TextLayoutEngine(self.font_manager)

    def inspect_front(self, project: PostcardProject) -> SideDiagnostics:
        diag = SideDiagnostics()
        front = project.front_side
        if not front.image_asset_id:
            return diag
        meta = self.asset_store.get_metadata(front.image_asset_id)
        if meta is None:
            diag.warnings.append(
                RenderWarning(
                    code="missing_asset",
                    side="front",
                    message_uk="Не знайдено файл зображення лицьової сторони.",
                )
            )
            return diag
        placement = compute_image_placement(
            src_w_px=meta.width_px,
            src_h_px=meta.height_px,
            box_x_mm=0.0,
            box_y_mm=0.0,
            box_w_mm=project.postcard_width_mm,
            box_h_mm=project.postcard_height_mm,
            fit_mode=front.fit_mode,
            zoom=front.zoom,
            offset_x_mm=front.offset_x_mm,
            offset_y_mm=front.offset_y_mm,
            crop_rect=front.crop_rect,
        )
        diag.front_dpi = placement.quality.effective_dpi
        diag.image_placements["front"] = placement
        if placement.quality.level in ("warning", "low"):
            diag.warnings.append(
                RenderWarning(
                    code="low_dpi",
                    side="front",
                    message_uk=f"Лицьова сторона: {placement.quality.message_uk}",
                )
            )
        return diag

    def inspect_back(self, project: PostcardProject) -> SideDiagnostics:
        diag = SideDiagnostics()
        back = project.back_side
        if not back.enabled:
            return diag

        # Check background image if any
        if back.background.image_asset_id:
            bg_meta = self.asset_store.get_metadata(back.background.image_asset_id)
            if bg_meta is None:
                diag.warnings.append(
                    RenderWarning(
                        code="missing_asset",
                        side="back",
                        message_uk="Не знайдено фонове зображення зворотної сторони.",
                    )
                )
            else:
                bg_pl = compute_image_placement(
                    src_w_px=bg_meta.width_px,
                    src_h_px=bg_meta.height_px,
                    box_x_mm=0.0,
                    box_y_mm=0.0,
                    box_w_mm=project.postcard_width_mm,
                    box_h_mm=project.postcard_height_mm,
                    fit_mode=back.background.fit_mode,
                    crop_rect=back.background.crop_rect,
                )
                diag.image_placements["__back_bg__"] = bg_pl
                if bg_pl.quality.level in ("warning", "low"):
                    diag.warnings.append(
                        RenderWarning(
                            code="low_dpi",
                            side="back",
                            message_uk=f"Фон звороту: {bg_pl.quality.message_uk}",
                        )
                    )

        for el in back.sorted_elements():
            if not el.visible:
                continue
            if _element_corners_out_of_bounds(el, project.postcard_width_mm, project.postcard_height_mm):
                diag.warnings.append(
                    RenderWarning(
                        code="out_of_bounds",
                        side="back",
                        element_id=el.element_id,
                        message_uk=f"Елемент «{el.name}» виходить за межі полотна листівки.",
                    )
                )
            if el.element_type == ElementType.TEXT:
                layout = self.text_engine.layout_element(el)
                diag.text_layouts[el.element_id] = layout
                if layout.has_overflow:
                    diag.warnings.append(
                        RenderWarning(
                            code="text_overflow",
                            side="back",
                            element_id=el.element_id,
                            message_uk=(
                                f"Текст у блоці «{el.name}» не поміщається у задані межі "
                                "(зменшіть шрифт або збільште блок)."
                            ),
                        )
                    )
            elif el.element_type == ElementType.IMAGE:
                ip = el.image_props()
                meta = self.asset_store.get_metadata(ip.asset_id) if ip.asset_id else None
                if meta is None:
                    diag.warnings.append(
                        RenderWarning(
                            code="missing_asset",
                            side="back",
                            element_id=el.element_id,
                            message_uk=f"Не знайдено зображення для елемента «{el.name}».",
                        )
                    )
                    continue
                pad = ip.padding_mm
                inner_w = max(0.5, el.width - 2 * pad)
                inner_h = max(0.5, el.height - 2 * pad)
                fit_mode = ip.fit_mode if ip.keep_aspect_ratio else ImageFitMode.STRETCH
                pl = compute_image_placement(
                    src_w_px=meta.width_px,
                    src_h_px=meta.height_px,
                    box_x_mm=pad,
                    box_y_mm=pad,
                    box_w_mm=inner_w,
                    box_h_mm=inner_h,
                    fit_mode=fit_mode,
                    zoom=ip.scale,
                    crop_rect=ip.crop_rect,
                    h_align=ip.horizontal_align,
                    v_align=ip.vertical_align,
                )
                diag.image_placements[el.element_id] = pl
                if pl.quality.level in ("warning", "low"):
                    diag.warnings.append(
                        RenderWarning(
                            code="low_dpi",
                            side="back",
                            element_id=el.element_id,
                            message_uk=f"Зображення «{el.name}»: {pl.quality.message_uk}",
                        )
                    )
        return diag

    def inspect_project(self, project: PostcardProject) -> list[RenderWarning]:
        return self.inspect_front(project).warnings + self.inspect_back(project).warnings

    # ------------------------------------------------------------------
    # Raster Rendering (PIL) for fast interactive editors and thumbnails
    # ------------------------------------------------------------------
    def _paste_image_with_placement_pil(
        self,
        canvas_img: Image.Image,
        src_img: Image.Image,
        placement: ImagePlacement,
        dpi: float,
        origin_offset_mm: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        ox, oy = origin_offset_mm
        c_left, c_top, c_right, c_bottom = placement.crop_box_px
        if (c_left, c_top, c_right, c_bottom) != (0, 0, src_img.width, src_img.height):
            cropped = src_img.crop((c_left, c_top, c_right, c_bottom))
        else:
            cropped = src_img

        dest_w_px = max(1, int(round(mm_to_px(placement.dest_w_mm, dpi))))
        dest_h_px = max(1, int(round(mm_to_px(placement.dest_h_mm, dpi))))
        resized = cropped.resize((dest_w_px, dest_h_px), Image.Resampling.LANCZOS)

        clip_x_px = int(round(mm_to_px(placement.clip_x_mm + ox, dpi)))
        clip_y_px = int(round(mm_to_px(placement.clip_y_mm + oy, dpi)))
        clip_w_px = max(1, int(round(mm_to_px(placement.clip_w_mm, dpi))))
        clip_h_px = max(1, int(round(mm_to_px(placement.clip_h_mm, dpi))))

        # Render into clip buffer so overflowing parts in FILL / zoom are clipped cleanly
        clip_buf = Image.new("RGBA", (clip_w_px, clip_h_px), (0, 0, 0, 0))
        rel_x = int(round(mm_to_px(placement.dest_x_mm - placement.clip_x_mm, dpi)))
        rel_y = int(round(mm_to_px(placement.dest_y_mm - placement.clip_y_mm, dpi)))
        if resized.mode == "RGBA":
            clip_buf.alpha_composite(resized, dest=(rel_x, rel_y))
        else:
            clip_buf.paste(resized, (rel_x, rel_y))

        canvas_img.alpha_composite(clip_buf, dest=(clip_x_px, clip_y_px))

    def render_front_pil(
        self,
        project: PostcardProject,
        dpi: float = 150.0,
        bleed_mm: float = 0.0,
        use_preview_cache: bool = True,
    ) -> Image.Image:
        """Render the front side of the postcard as an RGB PIL image."""
        w_mm = project.postcard_width_mm + 2.0 * bleed_mm
        h_mm = project.postcard_height_mm + 2.0 * bleed_mm
        w_px = max(1, int(round(mm_to_px(w_mm, dpi))))
        h_px = max(1, int(round(mm_to_px(h_mm, dpi))))

        bg_rgb = _parse_rgb(project.front_side.background_color)
        canvas_img = Image.new("RGBA", (w_px, h_px), (*bg_rgb, 255))

        aid = project.front_side.image_asset_id
        if aid:
            meta = self.asset_store.get_metadata(aid)
            src = (
                self.asset_store.get_preview_image(aid, max_side_px=max(1600, max(w_px, h_px) * 2))
                if use_preview_cache
                else self.asset_store.get_image(aid)
            )
            if src is not None and meta is not None:
                # Scale crop box proportionally if preview image was downsampled
                placement = compute_image_placement(
                    src_w_px=src.width,
                    src_h_px=src.height,
                    box_x_mm=-bleed_mm,
                    box_y_mm=-bleed_mm,
                    box_w_mm=w_mm,
                    box_h_mm=h_mm,
                    fit_mode=project.front_side.fit_mode,
                    zoom=project.front_side.zoom,
                    offset_x_mm=project.front_side.offset_x_mm,
                    offset_y_mm=project.front_side.offset_y_mm,
                    crop_rect=project.front_side.crop_rect,
                )
                self._paste_image_with_placement_pil(
                    canvas_img, src, placement, dpi, origin_offset_mm=(bleed_mm, bleed_mm)
                )

        return canvas_img.convert("RGB")

    def render_back_pil(
        self,
        project: PostcardProject,
        dpi: float = 150.0,
        bleed_mm: float = 0.0,
        use_preview_cache: bool = True,
    ) -> Image.Image:
        """Render the back side of the postcard as an RGB PIL image."""
        w_mm = project.postcard_width_mm + 2.0 * bleed_mm
        h_mm = project.postcard_height_mm + 2.0 * bleed_mm
        w_px = max(1, int(round(mm_to_px(w_mm, dpi))))
        h_px = max(1, int(round(mm_to_px(h_mm, dpi))))

        back = project.back_side
        if not back.enabled:
            return Image.new("RGB", (w_px, h_px), (255, 255, 255))

        bg_rgb = _parse_rgb(back.background.color)
        canvas_img = Image.new("RGBA", (w_px, h_px), (*bg_rgb, 255))

        # Background image
        if back.background.image_asset_id:
            src_bg = (
                self.asset_store.get_preview_image(
                    back.background.image_asset_id, max_side_px=max(1600, max(w_px, h_px) * 2)
                )
                if use_preview_cache
                else self.asset_store.get_image(back.background.image_asset_id)
            )
            if src_bg is not None:
                bg_pl = compute_image_placement(
                    src_w_px=src_bg.width,
                    src_h_px=src_bg.height,
                    box_x_mm=-bleed_mm,
                    box_y_mm=-bleed_mm,
                    box_w_mm=w_mm,
                    box_h_mm=h_mm,
                    fit_mode=back.background.fit_mode,
                    crop_rect=back.background.crop_rect,
                )
                self._paste_image_with_placement_pil(
                    canvas_img, src_bg, bg_pl, dpi, origin_offset_mm=(bleed_mm, bleed_mm)
                )

        # Elements sorted by z_index
        for el in back.sorted_elements():
            if not el.visible:
                continue
            el_layer = self._render_element_layer_pil(el, dpi, use_preview_cache=use_preview_cache)
            if el_layer is None:
                continue

            if abs(el.rotation) > 1e-4:
                # PIL rotate is CCW, so clockwise rotation is -el.rotation
                el_layer = el_layer.rotate(-el.rotation, resample=Image.Resampling.BICUBIC, expand=True)

            cx_px = mm_to_px(el.position_x + el.width / 2.0 + bleed_mm, dpi)
            cy_px = mm_to_px(el.position_y + el.height / 2.0 + bleed_mm, dpi)
            paste_x = int(round(cx_px - el_layer.width / 2.0))
            paste_y = int(round(cy_px - el_layer.height / 2.0))
            self._alpha_composite_clipped(canvas_img, el_layer, paste_x, paste_y)

        return canvas_img.convert("RGB")

    def _render_element_layer_pil(
        self, el: DesignElement, dpi: float, use_preview_cache: bool = True
    ) -> Image.Image | None:
        if el.element_type == ElementType.TEXT:
            layout = self.text_engine.layout_element(el)
            return self.text_engine.render_element_to_pil(el, layout, dpi)

        if el.element_type == ElementType.IMAGE:
            ip = el.image_props()
            if not ip.asset_id:
                return None
            box_w_px = max(1, int(round(mm_to_px(el.width, dpi))))
            box_h_px = max(1, int(round(mm_to_px(el.height, dpi))))
            src = (
                self.asset_store.get_preview_image(ip.asset_id, max_side_px=max(1600, max(box_w_px, box_h_px) * 2))
                if use_preview_cache
                else self.asset_store.get_image(ip.asset_id)
            )
            if src is None:
                return None
            layer = Image.new("RGBA", (box_w_px, box_h_px), (0, 0, 0, 0))
            pad = ip.padding_mm
            inner_w = max(0.5, el.width - 2 * pad)
            inner_h = max(0.5, el.height - 2 * pad)
            fit_mode = ip.fit_mode if ip.keep_aspect_ratio else ImageFitMode.STRETCH
            pl = compute_image_placement(
                src_w_px=src.width,
                src_h_px=src.height,
                box_x_mm=pad,
                box_y_mm=pad,
                box_w_mm=inner_w,
                box_h_mm=inner_h,
                fit_mode=fit_mode,
                zoom=ip.scale,
                crop_rect=ip.crop_rect,
                h_align=ip.horizontal_align,
                v_align=ip.vertical_align,
            )
            self._paste_image_with_placement_pil(layer, src, pl, dpi)
            return layer
        return None

    @staticmethod
    def _alpha_composite_clipped(
        dest: Image.Image, src: Image.Image, x: int, y: int
    ) -> None:
        """Safely alpha-composite src onto dest even if (x, y) is partially negative or outside dest."""
        dw, dh = dest.size
        sw, sh = src.size
        src_x0 = max(0, -x)
        src_y0 = max(0, -y)
        dest_x0 = max(0, x)
        dest_y0 = max(0, y)
        copy_w = min(sw - src_x0, dw - dest_x0)
        copy_h = min(sh - src_y0, dh - dest_y0)
        if copy_w <= 0 or copy_h <= 0:
            return
        sub = src.crop((src_x0, src_y0, src_x0 + copy_w, src_y0 + copy_h))
        dest.alpha_composite(sub, dest=(dest_x0, dest_y0))

    # ------------------------------------------------------------------
    # Vector + High-Res ReportLab Drawing (PDF Export & Exact Preview)
    # ------------------------------------------------------------------
    def _draw_image_on_reportlab(
        self,
        rl_canvas: RLCanvas,
        src_img: Image.Image,
        placement: ImagePlacement,
        container_height_mm: float,
    ) -> None:
        """Draw image with exact crop & clipping in ReportLab bottom-left pt coordinates."""
        c_left, c_top, c_right, c_bottom = placement.crop_box_px
        if (c_left, c_top, c_right, c_bottom) != (0, 0, src_img.width, src_img.height):
            to_draw = src_img.crop((c_left, c_top, c_right, c_bottom))
        else:
            to_draw = src_img

        rl_canvas.saveState()
        clip_x_pt = mm_to_pt(placement.clip_x_mm)
        clip_y_pt = mm_to_pt(container_height_mm - (placement.clip_y_mm + placement.clip_h_mm))
        clip_path = rl_canvas.beginPath()
        clip_path.rect(clip_x_pt, clip_y_pt, mm_to_pt(placement.clip_w_mm), mm_to_pt(placement.clip_h_mm))
        rl_canvas.clipPath(clip_path, stroke=0, fill=0)

        dest_x_pt = mm_to_pt(placement.dest_x_mm)
        dest_y_pt = mm_to_pt(container_height_mm - (placement.dest_y_mm + placement.dest_h_mm))
        dest_w_pt = mm_to_pt(placement.dest_w_mm)
        dest_h_pt = mm_to_pt(placement.dest_h_mm)

        reader = ImageReader(to_draw)
        rl_canvas.drawImage(
            reader,
            dest_x_pt,
            dest_y_pt,
            width=dest_w_pt,
            height=dest_h_pt,
            mask="auto",
            preserveAspectRatio=False,
        )
        rl_canvas.restoreState()

    def draw_front_on_reportlab(
        self,
        rl_canvas: RLCanvas,
        project: PostcardProject,
        bleed_mm: float = 0.0,
    ) -> None:
        """Draw the postcard front side in card-local ReportLab space.

        Origin (0, 0) is bottom-left of the trim box; trim box spans [0..card_w] x [0..card_h].
        Bleed extends outward to [-bleed_mm .. card_w + bleed_mm].
        """
        card_w = project.postcard_width_mm
        card_h = project.postcard_height_mm
        rl_canvas.saveState()

        # Clip to trim + bleed rectangle
        clip_x = mm_to_pt(-bleed_mm)
        clip_y = mm_to_pt(-bleed_mm)
        clip_w = mm_to_pt(card_w + 2 * bleed_mm)
        clip_h = mm_to_pt(card_h + 2 * bleed_mm)
        clip_path = rl_canvas.beginPath()
        clip_path.rect(clip_x, clip_y, clip_w, clip_h)
        rl_canvas.clipPath(clip_path, stroke=0, fill=0)

        try:
            rl_canvas.setFillColor(HexColor(project.front_side.background_color))
        except Exception:
            rl_canvas.setFillColor(HexColor("#FFFFFF"))
        rl_canvas.rect(clip_x, clip_y, clip_w, clip_h, stroke=0, fill=1)

        aid = project.front_side.image_asset_id
        if aid:
            src = self.asset_store.get_image(aid)
            if src is not None:
                placement = compute_image_placement(
                    src_w_px=src.width,
                    src_h_px=src.height,
                    box_x_mm=-bleed_mm,
                    box_y_mm=-bleed_mm,
                    box_w_mm=card_w + 2 * bleed_mm,
                    box_h_mm=card_h + 2 * bleed_mm,
                    fit_mode=project.front_side.fit_mode,
                    zoom=project.front_side.zoom,
                    offset_x_mm=project.front_side.offset_x_mm,
                    offset_y_mm=project.front_side.offset_y_mm,
                    crop_rect=project.front_side.crop_rect,
                )
                self._draw_image_on_reportlab(rl_canvas, src, placement, card_h)

        rl_canvas.restoreState()

    def draw_back_on_reportlab(
        self,
        rl_canvas: RLCanvas,
        project: PostcardProject,
        bleed_mm: float = 0.0,
    ) -> None:
        """Draw the postcard back side in card-local ReportLab space with vector embedded fonts."""
        card_w = project.postcard_width_mm
        card_h = project.postcard_height_mm
        back = project.back_side

        rl_canvas.saveState()
        clip_x = mm_to_pt(-bleed_mm)
        clip_y = mm_to_pt(-bleed_mm)
        clip_w = mm_to_pt(card_w + 2 * bleed_mm)
        clip_h = mm_to_pt(card_h + 2 * bleed_mm)
        clip_path = rl_canvas.beginPath()
        clip_path.rect(clip_x, clip_y, clip_w, clip_h)
        rl_canvas.clipPath(clip_path, stroke=0, fill=0)

        bg_hex = back.background.color if back.enabled else "#FFFFFF"
        try:
            rl_canvas.setFillColor(HexColor(bg_hex))
        except Exception:
            rl_canvas.setFillColor(HexColor("#FFFFFF"))
        rl_canvas.rect(clip_x, clip_y, clip_w, clip_h, stroke=0, fill=1)

        if not back.enabled:
            rl_canvas.restoreState()
            return

        if back.background.image_asset_id:
            src_bg = self.asset_store.get_image(back.background.image_asset_id)
            if src_bg is not None:
                bg_pl = compute_image_placement(
                    src_w_px=src_bg.width,
                    src_h_px=src_bg.height,
                    box_x_mm=-bleed_mm,
                    box_y_mm=-bleed_mm,
                    box_w_mm=card_w + 2 * bleed_mm,
                    box_h_mm=card_h + 2 * bleed_mm,
                    fit_mode=back.background.fit_mode,
                    crop_rect=back.background.crop_rect,
                )
                self._draw_image_on_reportlab(rl_canvas, src_bg, bg_pl, card_h)

        for el in back.sorted_elements():
            if not el.visible:
                continue
            if el.element_type == ElementType.TEXT:
                layout = self.text_engine.layout_element(el)
                self.text_engine.draw_on_reportlab(rl_canvas, el, layout, card_h)
            elif el.element_type == ElementType.IMAGE:
                ip = el.image_props()
                if not ip.asset_id:
                    continue
                src = self.asset_store.get_image(ip.asset_id)
                if src is None:
                    continue
                cx_pt = mm_to_pt(el.position_x + el.width / 2.0)
                cy_pt = mm_to_pt(card_h - (el.position_y + el.height / 2.0))
                rl_canvas.saveState()
                rl_canvas.translate(cx_pt, cy_pt)
                if abs(el.rotation) > 1e-4:
                    rl_canvas.rotate(-el.rotation)
                # Shift origin to element bottom-left so element-local draw matches container_height_mm=el.height
                rl_canvas.translate(-mm_to_pt(el.width / 2.0), -mm_to_pt(el.height / 2.0))
                pad = ip.padding_mm
                inner_w = max(0.5, el.width - 2 * pad)
                inner_h = max(0.5, el.height - 2 * pad)
                fit_mode = ip.fit_mode if ip.keep_aspect_ratio else ImageFitMode.STRETCH
                pl = compute_image_placement(
                    src_w_px=src.width,
                    src_h_px=src.height,
                    box_x_mm=pad,
                    box_y_mm=pad,
                    box_w_mm=inner_w,
                    box_h_mm=inner_h,
                    fit_mode=fit_mode,
                    zoom=ip.scale,
                    crop_rect=ip.crop_rect,
                    h_align=ip.horizontal_align,
                    v_align=ip.vertical_align,
                )
                self._draw_image_on_reportlab(rl_canvas, src, pl, el.height)
                rl_canvas.restoreState()

        rl_canvas.restoreState()
