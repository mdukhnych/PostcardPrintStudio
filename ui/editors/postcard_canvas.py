"""Interactive physical-mm postcard canvas for both Front and Back editors.

Features:
- Drag & Drop image files directly onto the canvas.
- Front mode: mouse wheel image zoom, left-drag image pan, Ctrl+wheel viewport zoom.
- Back mode: element hit-testing, drag-to-move, 8 resize handles, top rotation handle,
  right-click context menu, Delete key deletion, overflow/out-of-bounds warning indicators.
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from config.settings import SUPPORTED_IMAGE_EXTENSIONS
from core.canvas_renderer import CanvasRenderer, SideDiagnostics
from core.models.postcard import (
    BackLayoutPreset,
    DesignElement,
    ElementType,
    PostcardProject,
)
from core.print_manager import pil_to_qimage
from core.units import format_dimensions_short_mm


class PostcardCanvasWidget(QWidget):
    """Interactive WYSIWYG postcard canvas working strictly in physical millimeters."""

    image_file_dropped = Signal(str)
    front_transform_changed = Signal(bool)  # commit_undo
    element_selected = Signal(object)  # element_id or None
    element_geometry_changed = Signal(str, bool)  # element_id, commit_undo
    element_action_requested = Signal(str, str)  # action_name, element_id
    element_double_clicked = Signal(str)
    view_zoom_changed = Signal(float)  # percentage (100.0 = fit)

    HANDLE_SIZE_PX = 8.0
    ROTATE_HANDLE_DIST_PX = 24.0

    def __init__(self, mode: str = "front", parent=None) -> None:
        super().__init__(parent)
        self._mode = mode  # "front" or "back"
        self._project: PostcardProject | None = None
        self._renderer: CanvasRenderer | None = None
        self._diagnostics: SideDiagnostics | None = None

        self._cached_pixmap: QPixmap | None = None
        self._view_zoom: float = 1.0  # relative to fit-to-widget
        self._show_safe_area: bool = True
        self._safe_area_mm: float = 3.0

        # Interaction state
        self._selected_element_id: str | None = None
        self._drag_mode: str | None = None  # "pan_front", "move", "resize:<handle>", "rotate"
        self._drag_start_pos = QPointF()
        self._drag_orig_front_offset = (0.0, 0.0)
        self._drag_orig_el: tuple[float, float, float, float, float] | None = None  # x, y, w, h, rot
        self._drag_modified = False

        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 320)

    def bind(self, project: PostcardProject, renderer: CanvasRenderer) -> None:
        self._project = project
        self._renderer = renderer
        self.refresh_render()

    def set_safe_area_visible(self, visible: bool, safe_mm: float = 3.0) -> None:
        self._show_safe_area = visible
        self._safe_area_mm = safe_mm
        self.update()

    def set_selected_element(self, element_id: str | None, emit: bool = False) -> None:
        self._selected_element_id = element_id
        self.update()
        if emit:
            self.element_selected.emit(element_id)

    def selected_element_id(self) -> str | None:
        return self._selected_element_id

    def view_zoom(self) -> float:
        return self._view_zoom

    def set_view_zoom(self, zoom: float) -> None:
        self._view_zoom = max(0.25, min(4.0, float(zoom)))
        self.view_zoom_changed.emit(self._view_zoom * 100.0)
        self.update()

    def zoom_in(self) -> None:
        self.set_view_zoom(self._view_zoom * 1.18)

    def zoom_out(self) -> None:
        self.set_view_zoom(self._view_zoom / 1.18)

    def zoom_fit(self) -> None:
        self.set_view_zoom(1.0)

    def refresh_render(self) -> None:
        """Re-render the postcard bitmap via the shared CanvasRenderer."""
        if self._project is None or self._renderer is None:
            self._cached_pixmap = None
            self.update()
            return

        # Choose crisp raster DPI scaled cleanly for editor viewport
        max_card_mm = max(self._project.postcard_width_mm, self._project.postcard_height_mm)
        render_dpi = 180.0 if max_card_mm <= 160.0 else 140.0

        if self._mode == "front":
            self._diagnostics = self._renderer.inspect_front(self._project)
            pil_img = self._renderer.render_front_pil(
                self._project, dpi=render_dpi, use_preview_cache=True
            )
        else:
            self._diagnostics = self._renderer.inspect_back(self._project)
            pil_img = self._renderer.render_back_pil(
                self._project, dpi=render_dpi, use_preview_cache=True
            )

        self._cached_pixmap = QPixmap.fromImage(pil_to_qimage(pil_img))
        self.update()

    def diagnostics(self) -> SideDiagnostics | None:
        return self._diagnostics

    # ------------------------------------------------------------------
    # Coordinate mapping: Screen pixels <-> Postcard millimeters
    # ------------------------------------------------------------------
    def _card_screen_rect(self) -> QRectF:
        if self._project is None:
            return QRectF()
        pad = 36.0
        avail_w = max(40.0, self.width() - 2 * pad)
        avail_h = max(40.0, self.height() - 2 * pad)
        cw = max(1.0, self._project.postcard_width_mm)
        ch = max(1.0, self._project.postcard_height_mm)

        fit_scale = min(avail_w / cw, avail_h / ch)
        px_per_mm = fit_scale * self._view_zoom
        rw = cw * px_per_mm
        rh = ch * px_per_mm
        rx = (self.width() - rw) / 2.0
        ry = (self.height() - rh) / 2.0
        return QRectF(rx, ry, rw, rh)

    def _px_per_mm(self) -> float:
        if self._project is None or self._project.postcard_width_mm <= 0:
            return 1.0
        return self._card_screen_rect().width() / self._project.postcard_width_mm

    def _mm_to_screen(self, x_mm: float, y_mm: float) -> QPointF:
        rect = self._card_screen_rect()
        s = self._px_per_mm()
        return QPointF(rect.left() + x_mm * s, rect.top() + y_mm * s)

    def _screen_to_mm(self, pt: QPointF) -> QPointF:
        rect = self._card_screen_rect()
        s = max(1e-6, self._px_per_mm())
        return QPointF((pt.x() - rect.left()) / s, (pt.y() - rect.top()) / s)

    def _element_handles_screen(self, el: DesignElement) -> dict[str, QPointF]:
        """Return screen positions for the 8 resize handles + 'rotate' handle of an element."""
        cx = el.position_x + el.width / 2.0
        cy = el.position_y + el.height / 2.0
        hw = el.width / 2.0
        hh = el.height / 2.0
        rad = math.radians(el.rotation)
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        def _local_to_screen(lx: float, ly: float) -> QPointF:
            mx = cx + lx * cos_a - ly * sin_a
            my = cy + lx * sin_a + ly * cos_a
            return self._mm_to_screen(mx, my)

        handles = {
            "nw": _local_to_screen(-hw, -hh),
            "n": _local_to_screen(0.0, -hh),
            "ne": _local_to_screen(hw, -hh),
            "e": _local_to_screen(hw, 0.0),
            "se": _local_to_screen(hw, hh),
            "s": _local_to_screen(0.0, hh),
            "sw": _local_to_screen(-hw, hh),
            "w": _local_to_screen(-hw, 0.0),
        }
        rot_dist_mm = self.ROTATE_HANDLE_DIST_PX / max(1e-6, self._px_per_mm())
        handles["rotate"] = _local_to_screen(0.0, -hh - rot_dist_mm)
        return handles

    def _point_in_element(self, pt_mm: QPointF, el: DesignElement) -> bool:
        cx = el.position_x + el.width / 2.0
        cy = el.position_y + el.height / 2.0
        dx = pt_mm.x() - cx
        dy = pt_mm.y() - cy
        rad = math.radians(-el.rotation)
        lx = dx * math.cos(rad) - dy * math.sin(rad)
        ly = dx * math.sin(rad) + dy * math.cos(rad)
        return abs(lx) <= el.width / 2.0 and abs(ly) <= el.height / 2.0

    def _hit_test_element(self, pt_screen: QPointF) -> DesignElement | None:
        if self._project is None or self._mode != "back" or not self._project.back_side.enabled:
            return None
        pt_mm = self._screen_to_mm(pt_screen)
        for el in reversed(self._project.back_side.sorted_elements()):
            if not el.visible:
                continue
            if self._point_in_element(pt_mm, el):
                return el
        return None

    def _hit_test_handle(self, pt_screen: QPointF, el: DesignElement) -> str | None:
        if el.locked:
            return None
        handles = self._element_handles_screen(el)
        tol = self.HANDLE_SIZE_PX + 3.0
        for name, hpt in handles.items():
            if math.hypot(pt_screen.x() - hpt.x(), pt_screen.y() - hpt.y()) <= tol:
                return name
        return None

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Clean studio workspace backdrop
        p.fillRect(self.rect(), QColor("#E2E8F0"))

        if self._project is None:
            p.end()
            return

        card_rect = self._card_screen_rect()

        # Subtle drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 32))
        p.drawRoundedRect(card_rect.translated(4, 5), 2, 2)

        # White card base + rendered pixmap
        p.fillRect(card_rect, QColor("#FFFFFF"))
        if self._cached_pixmap is not None and not self._cached_pixmap.isNull():
            p.drawPixmap(card_rect.toRect(), self._cached_pixmap)

        # Empty dropzone hint for front side without image
        if self._mode == "front" and not self._project.front_side.image_asset_id:
            p.setPen(QPen(QColor("#94A3B8"), 1.5, Qt.PenStyle.DashLine))
            p.drawRect(card_rect.adjusted(14, 14, -14, -14))
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
            p.drawText(
                card_rect,
                Qt.AlignmentFlag.AlignCenter,
                "Перетягніть зображення сюди\nабо натисніть «Завантажити зображення»",
            )

        # Disabled back side placeholder
        if self._mode == "back" and not self._project.back_side.enabled:
            p.fillRect(card_rect, QColor(248, 250, 252, 220))
            p.setPen(QPen(QColor("#CBD5E1"), 1.5, Qt.PenStyle.DashLine))
            p.drawRect(card_rect.adjusted(14, 14, -14, -14))
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(
                card_rect,
                Qt.AlignmentFlag.AlignCenter,
                "Зворотна сторона порожня (необов'язково).\n"
                "Увімкніть її або додайте текст / зображення справа.",
            )

        # Safe area guideline
        if self._show_safe_area and self._safe_area_mm > 0:
            inset = self._safe_area_mm * self._px_per_mm()
            if inset * 2 < min(card_rect.width(), card_rect.height()):
                p.setPen(QPen(QColor(37, 99, 235, 110), 1.0, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(card_rect.adjusted(inset, inset, -inset, -inset))

        # Crisp card trim border
        p.setPen(QPen(QColor("#475569"), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(card_rect)

        # Physical dimension caption above card in active display unit
        p.setPen(QColor("#475569"))
        p.setFont(QFont("Segoe UI", 8.5))
        dim_lbl = format_dimensions_short_mm(
            self._project.postcard_width_mm,
            self._project.postcard_height_mm,
            self._project.display_unit,
        )
        p.drawText(
            QRectF(card_rect.left(), max(4.0, card_rect.top() - 22.0), card_rect.width(), 18.0),
            Qt.AlignmentFlag.AlignCenter,
            dim_lbl,
        )

        # Back mode element overlays (bounding boxes, overflow alerts, selection handles)
        if self._mode == "back" and self._project.back_side.enabled:
            warned_ids = {
                w.element_id
                for w in (self._diagnostics.warnings if self._diagnostics else [])
                if w.element_id and w.code in ("text_overflow", "out_of_bounds")
            }
            for el in self._project.back_side.sorted_elements():
                if not el.visible:
                    continue
                is_sel = el.element_id == self._selected_element_id
                has_warn = el.element_id in warned_ids
                self._draw_element_overlay(p, el, is_selected=is_sel, has_warning=has_warn)

        p.end()

    def _draw_element_overlay(
        self, p: QPainter, el: DesignElement, is_selected: bool, has_warning: bool
    ) -> None:
        s = self._px_per_mm()
        center_scr = self._mm_to_screen(el.position_x + el.width / 2.0, el.position_y + el.height / 2.0)
        w_px = el.width * s
        h_px = el.height * s

        p.save()
        p.translate(center_scr)
        p.rotate(el.rotation)
        local_rect = QRectF(-w_px / 2.0, -h_px / 2.0, w_px, h_px)

        if has_warning:
            p.setPen(QPen(QColor("#DC2626"), 1.6, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(local_rect)
        elif is_selected:
            border_color = QColor("#64748B") if el.locked else QColor("#2563EB")
            p.setPen(QPen(border_color, 1.6, Qt.PenStyle.SolidLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(local_rect)
        else:
            p.setPen(QPen(QColor(148, 163, 184, 120), 1.0, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(local_rect)

        if is_selected and not el.locked:
            # Rotation stem
            p.setPen(QPen(QColor("#2563EB"), 1.2))
            p.drawLine(
                QPointF(0.0, -h_px / 2.0),
                QPointF(0.0, -h_px / 2.0 - self.ROTATE_HANDLE_DIST_PX),
            )
        p.restore()

        # Draw handles in screen coords so handles stay crisp & unrotated
        if is_selected and not el.locked:
            handles = self._element_handles_screen(el)
            hs = self.HANDLE_SIZE_PX
            for name, pt in handles.items():
                if name == "rotate":
                    p.setPen(QPen(QColor("#2563EB"), 1.5))
                    p.setBrush(QColor("#FFFFFF"))
                    p.drawEllipse(pt, hs * 0.6, hs * 0.6)
                else:
                    p.setPen(QPen(QColor("#2563EB"), 1.3))
                    p.setBrush(QColor("#FFFFFF"))
                    p.drawRect(QRectF(pt.x() - hs / 2, pt.y() - hs / 2, hs, hs))

    # ------------------------------------------------------------------
    # Mouse, Wheel, Keyboard, Drag & Drop Events
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    ext = Path(url.toLocalFile()).suffix.lower()
                    if ext in SUPPORTED_IMAGE_EXTENSIONS:
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile():
                fpath = url.toLocalFile()
                if Path(fpath).suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS:
                    self.image_file_dropped.emit(fpath)
                    event.acceptProposedAction()
                    return

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.08 if delta > 0 else (1.0 / 1.08)

        # Ctrl + Wheel zooms the viewport on both editors;
        # Plain Wheel zooms the front image in Front mode (Section 5.3)
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) or self._mode == "back":
            self.set_view_zoom(self._view_zoom * factor)
            event.accept()
            return

        if self._mode == "front" and self._project and self._project.front_side.image_asset_id:
            new_zoom = max(0.2, min(5.0, self._project.front_side.zoom * factor))
            self._project.front_side.zoom = round(new_zoom, 3)
            self.refresh_render()
            self.front_transform_changed.emit(True)
            event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._project is None:
            return
        pos = event.position()

        if event.button() == Qt.MouseButton.RightButton and self._mode == "back":
            hit = self._hit_test_element(pos)
            if hit is not None:
                self.set_selected_element(hit.element_id, emit=True)
                self._show_element_context_menu(hit, event.globalPosition().toPoint())
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        self._drag_start_pos = pos
        self._drag_modified = False

        if self._mode == "front":
            if self._project.front_side.image_asset_id:
                self._drag_mode = "pan_front"
                self._drag_orig_front_offset = (
                    self._project.front_side.offset_x_mm,
                    self._project.front_side.offset_y_mm,
                )
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        # Back mode interaction
        if not self._project.back_side.enabled:
            return

        # 1. Check handles of currently selected element first
        if self._selected_element_id:
            sel = self._project.back_side.get_element(self._selected_element_id)
            if sel is not None and sel.visible and not sel.locked:
                h = self._hit_test_handle(pos, sel)
                if h == "rotate":
                    self._drag_mode = "rotate"
                    self._drag_orig_el = (sel.position_x, sel.position_y, sel.width, sel.height, sel.rotation)
                    return
                if h is not None:
                    self._drag_mode = f"resize:{h}"
                    self._drag_orig_el = (sel.position_x, sel.position_y, sel.width, sel.height, sel.rotation)
                    return

        # 2. Hit-test elements top-down
        hit = self._hit_test_element(pos)
        if hit is not None:
            self.set_selected_element(hit.element_id, emit=True)
            if not hit.locked:
                self._drag_mode = "move"
                self._drag_orig_el = (hit.position_x, hit.position_y, hit.width, hit.height, hit.rotation)
                self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.set_selected_element(None, emit=True)
            self._drag_mode = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._project is None:
            return
        pos = event.position()

        if self._drag_mode is None:
            # Update hover cursor cleanly
            if self._mode == "front" and self._project.front_side.image_asset_id:
                if self._card_screen_rect().contains(pos):
                    self.setCursor(Qt.CursorShape.OpenHandCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
            elif self._mode == "back" and self._selected_element_id:
                sel = self._project.back_side.get_element(self._selected_element_id)
                if sel and not sel.locked:
                    h = self._hit_test_handle(pos, sel)
                    if h == "rotate":
                        self.setCursor(Qt.CursorShape.CrossCursor)
                    elif h in ("nw", "se"):
                        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                    elif h in ("ne", "sw"):
                        self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                    elif h in ("n", "s"):
                        self.setCursor(Qt.CursorShape.SizeVerCursor)
                    elif h in ("e", "w"):
                        self.setCursor(Qt.CursorShape.SizeHorCursor)
                    else:
                        self.setCursor(Qt.CursorShape.ArrowCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
            return

        s = max(1e-6, self._px_per_mm())
        dx_mm = (pos.x() - self._drag_start_pos.x()) / s
        dy_mm = (pos.y() - self._drag_start_pos.y()) / s

        if self._drag_mode == "pan_front":
            ox, oy = self._drag_orig_front_offset
            self._project.front_side.offset_x_mm = round(ox + dx_mm, 2)
            self._project.front_side.offset_y_mm = round(oy + dy_mm, 2)
            self._drag_modified = True
            self.refresh_render()
            self.front_transform_changed.emit(False)
            return

        if not self._selected_element_id or self._drag_orig_el is None:
            return
        el = self._project.back_side.get_element(self._selected_element_id)
        if el is None or el.locked:
            return

        # Moving/resizing/rotating automatically switches structured preset to FREE
        self._project.back_side.layout_preset = BackLayoutPreset.FREE
        ox, oy, ow, oh, orot = self._drag_orig_el

        if self._drag_mode == "move":
            el.position_x = round(ox + dx_mm, 2)
            el.position_y = round(oy + dy_mm, 2)
            self._drag_modified = True
            self.refresh_render()
            self.element_geometry_changed.emit(el.element_id, False)
            return

        if self._drag_mode == "rotate":
            center = self._mm_to_screen(ox + ow / 2.0, oy + oh / 2.0)
            angle_rad = math.atan2(pos.y() - center.y(), pos.x() - center.x())
            deg = (math.degrees(angle_rad) + 90.0) % 360.0
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                deg = round(deg / 15.0) * 15.0
            el.rotation = round(deg, 1)
            self._drag_modified = True
            self.refresh_render()
            self.element_geometry_changed.emit(el.element_id, False)
            return

        if self._drag_mode.startswith("resize:"):
            handle = self._drag_mode.split(":", 1)[1]
            # Transform delta into element-local axis frame
            rad = math.radians(-orot)
            ldx = dx_mm * math.cos(rad) - dy_mm * math.sin(rad)
            ldy = dx_mm * math.sin(rad) + dy_mm * math.cos(rad)

            nx, ny, nw, nh = ox, oy, ow, oh
            min_size = 5.0
            if "e" in handle:
                nw = max(min_size, ow + ldx)
            if "w" in handle:
                nw = max(min_size, ow - ldx)
                nx = ox + (ow - nw)
            if "s" in handle:
                nh = max(min_size, oh + ldy)
            if "n" in handle:
                nh = max(min_size, oh - ldy)
                ny = oy + (oh - nh)

            # Keep aspect ratio when resizing image with keep_aspect_ratio on corner handles
            if (
                el.element_type == ElementType.IMAGE
                and el.image_props().keep_aspect_ratio
                and handle in ("nw", "ne", "sw", "se")
                and ow > 0
                and oh > 0
            ):
                aspect = ow / oh
                if abs(nw - ow) >= abs(nh - oh):
                    nh = max(min_size, nw / aspect)
                    if "n" in handle:
                        ny = oy + (oh - nh)
                else:
                    nw = max(min_size, nh * aspect)
                    if "w" in handle:
                        nx = ox + (ow - nw)

            el.position_x = round(nx, 2)
            el.position_y = round(ny, 2)
            el.width = round(nw, 2)
            el.height = round(nh, 2)
            self._drag_modified = True
            self.refresh_render()
            self.element_geometry_changed.emit(el.element_id, False)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_mode is not None:
            mode = self._drag_mode
            modified = self._drag_modified
            self._drag_mode = None
            self._drag_orig_el = None
            self._drag_modified = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if modified:
                if mode == "pan_front":
                    self.front_transform_changed.emit(True)
                elif self._selected_element_id:
                    self.element_geometry_changed.emit(self._selected_element_id, True)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._mode == "back" and event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test_element(event.position())
            if hit is not None:
                self.set_selected_element(hit.element_id, emit=True)
                self.element_double_clicked.emit(hit.element_id)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if (
            self._mode == "back"
            and event.key() == Qt.Key.Key_Delete
            and self._selected_element_id
        ):
            self.element_action_requested.emit("delete", self._selected_element_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_element_context_menu(self, el: DesignElement, global_pos: QPoint) -> None:
        menu = QMenu(self)
        actions: list[tuple[str | None, str | None]] = []
        if el.element_type == ElementType.IMAGE:
            actions.append(("Обрізати зображення...", "crop_image"))
            actions.append((None, None))
        actions.extend([
            ("Перемістити вперед", "bring_forward"),
            ("Перемістити назад", "send_backward"),
            (None, None),
            ("Центрувати по горизонталі", "center_h"),
            ("Центрувати по вертикалі", "center_v"),
            (None, None),
            ("Дублювати", "duplicate"),
            ("Розблокувати" if el.locked else "Заблокувати", "toggle_lock"),
            (None, None),
            ("Видалити", "delete"),
        ])
        for label, key in actions:
            if label is None:
                menu.addSeparator()
            else:
                act = QAction(label, menu)
                if key == "delete" and el.locked:
                    act.setEnabled(False)
                act.triggered.connect(
                    lambda _checked=False, k=key, eid=el.element_id: self.element_action_requested.emit(k, eid)
                )
                menu.addAction(act)
        menu.exec(global_pos)
