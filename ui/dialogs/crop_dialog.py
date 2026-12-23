"""Interactive visual ImageCropDialog with 8 resize handles, drag-to-move,
rule-of-thirds grid, aspect ratio presets, numeric inputs, and live DPI quality check."""

from __future__ import annotations

import math

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.image_processor import assess_dpi_quality
from core.models.postcard import CropRect
from core.print_manager import pil_to_qimage
from ui.widgets.quality_badge import QualityBadge


class _InteractiveCropCanvas(QWidget):
    """Canvas with movable/resizable 8-handle crop box, rule-of-thirds grid, and ratio lock."""

    crop_changed = Signal(CropRect)

    HANDLE_PX = 9.0
    MIN_NORM = 0.04

    def __init__(
        self,
        preview_img: Image.Image,
        orig_w_px: int,
        orig_h_px: int,
        initial: CropRect,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pix = QPixmap.fromImage(pil_to_qimage(preview_img))
        self._orig_w = max(1, orig_w_px)
        self._orig_h = max(1, orig_h_px)
        self._crop = initial.clamped()
        self._aspect_ratio_px: float | None = None  # desired (crop_w_px / crop_h_px) or None for free

        self._drag_mode: str | None = None  # "move", "new", "nw", "n", "ne", "e", "se", "s", "sw", "w"
        self._drag_start_norm = QPointF()
        self._drag_orig_crop = self._crop

        self.setMouseTracking(True)
        self.setMinimumSize(560, 400)

    def crop_rect(self) -> CropRect:
        return self._crop

    def set_crop_rect(self, crop: CropRect, emit: bool = False) -> None:
        self._crop = crop.clamped()
        self.update()
        if emit:
            self.crop_changed.emit(self._crop)

    def set_aspect_ratio_px(self, ratio: float | None, refit: bool = True) -> None:
        self._aspect_ratio_px = ratio if (ratio is not None and ratio > 0.01) else None
        if refit and self._aspect_ratio_px is not None:
            self.fit_max_centered(emit=True)
        else:
            self.update()

    def aspect_ratio_px(self) -> float | None:
        return self._aspect_ratio_px

    def fit_max_centered(self, emit: bool = True) -> None:
        """Compute the largest centered crop rectangle matching the active aspect ratio."""
        if self._aspect_ratio_px is None:
            self.set_crop_rect(CropRect(0.0, 0.0, 1.0, 1.0), emit=emit)
            return
        img_ratio = self._orig_w / self._orig_h
        if img_ratio >= self._aspect_ratio_px:
            # Image is wider -> use full height, narrow width
            h = 1.0
            w = min(1.0, self._aspect_ratio_px / img_ratio)
        else:
            # Image is taller -> use full width, shorten height
            w = 1.0
            h = min(1.0, img_ratio / self._aspect_ratio_px)
        self.set_crop_rect(CropRect((1.0 - w) / 2.0, (1.0 - h) / 2.0, w, h), emit=emit)

    def center_current(self, emit: bool = True) -> None:
        c = self._crop
        self.set_crop_rect(CropRect((1.0 - c.w) / 2.0, (1.0 - c.h) / 2.0, c.w, c.h), emit=emit)

    def _img_screen_rect(self) -> QRectF:
        pad = 20.0
        aw = max(40.0, self.width() - 2 * pad)
        ah = max(40.0, self.height() - 2 * pad)
        pw = max(1, self._pix.width())
        ph = max(1, self._pix.height())
        sc = min(aw / pw, ah / ph)
        rw, rh = pw * sc, ph * sc
        return QRectF((self.width() - rw) / 2.0, (self.height() - rh) / 2.0, rw, rh)

    def _crop_screen_rect(self) -> QRectF:
        r = self._img_screen_rect()
        return QRectF(
            r.left() + self._crop.x * r.width(),
            r.top() + self._crop.y * r.height(),
            self._crop.w * r.width(),
            self._crop.h * r.height(),
        )

    def _handles_screen(self) -> dict[str, QPointF]:
        s = self._crop_screen_rect()
        return {
            "nw": s.topLeft(),
            "n": QPointF(s.center().x(), s.top()),
            "ne": s.topRight(),
            "e": QPointF(s.right(), s.center().y()),
            "se": s.bottomRight(),
            "s": QPointF(s.center().x(), s.bottom()),
            "sw": s.bottomLeft(),
            "w": QPointF(s.left(), s.center().y()),
        }

    def _hit_test_handle(self, pos: QPointF) -> str | None:
        tol = self.HANDLE_PX + 4.0
        for name, pt in self._handles_screen().items():
            if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= tol:
                return name
        return None

    def _screen_to_norm(self, pt: QPointF) -> QPointF:
        r = self._img_screen_rect()
        nx = max(0.0, min(1.0, (pt.x() - r.left()) / max(1e-6, r.width())))
        ny = max(0.0, min(1.0, (pt.y() - r.top()) / max(1e-6, r.height())))
        return QPointF(nx, ny)

    def _norm_ratio_factor(self) -> float | None:
        """Desired (norm_w / norm_h) = aspect_ratio_px / (orig_w / orig_h)."""
        if self._aspect_ratio_px is None:
            return None
        return self._aspect_ratio_px * (self._orig_h / self._orig_w)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#0F172A"))

        r = self._img_screen_rect()
        p.drawPixmap(r.toRect(), self._pix)

        sel = self._crop_screen_rect()

        # Dim outside selection
        dim = QColor(15, 23, 42, 165)
        p.fillRect(QRectF(r.left(), r.top(), r.width(), max(0.0, sel.top() - r.top())), dim)
        p.fillRect(QRectF(r.left(), sel.bottom(), r.width(), max(0.0, r.bottom() - sel.bottom())), dim)
        p.fillRect(QRectF(r.left(), sel.top(), max(0.0, sel.left() - r.left()), sel.height()), dim)
        p.fillRect(QRectF(sel.right(), sel.top(), max(0.0, r.right() - sel.right()), sel.height()), dim)

        # Rule-of-thirds grid inside crop area
        p.setPen(QPen(QColor(255, 255, 255, 115), 1.0, Qt.PenStyle.SolidLine))
        for k in (1, 2):
            gx = sel.left() + sel.width() * (k / 3.0)
            gy = sel.top() + sel.height() * (k / 3.0)
            p.drawLine(QPointF(gx, sel.top()), QPointF(gx, sel.bottom()))
            p.drawLine(QPointF(sel.left(), gy), QPointF(sel.right(), gy))

        # Crisp white + accent crop frame border
        p.setPen(QPen(QColor("#FFFFFF"), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sel)
        p.setPen(QPen(QColor("#38BDF8"), 1.2, Qt.PenStyle.DashLine))
        p.drawRect(sel)

        # 8 interactive handles
        hs = self.HANDLE_PX
        for _name, pt in self._handles_screen().items():
            p.setPen(QPen(QColor("#2563EB"), 1.6))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRect(QRectF(pt.x() - hs / 2.0, pt.y() - hs / 2.0, hs, hs))

        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        self._drag_start_norm = self._screen_to_norm(pos)
        self._drag_orig_crop = self._crop

        h = self._hit_test_handle(pos)
        if h is not None:
            self._drag_mode = h
            return
        if self._crop_screen_rect().contains(pos):
            self._drag_mode = "move"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        self._drag_mode = "new"

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if self._drag_mode is None:
            h = self._hit_test_handle(pos)
            if h in ("nw", "se"):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            elif h in ("ne", "sw"):
                self.setCursor(Qt.CursorShape.SizeBDiagCursor)
            elif h in ("n", "s"):
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif h in ("e", "w"):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif self._crop_screen_rect().contains(pos):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)
            return

        cur = self._screen_to_norm(pos)
        dx = cur.x() - self._drag_start_norm.x()
        dy = cur.y() - self._drag_start_norm.y()
        oc = self._drag_orig_crop
        norm_ratio = self._norm_ratio_factor()

        if self._drag_mode == "move":
            nx = max(0.0, min(1.0 - oc.w, oc.x + dx))
            ny = max(0.0, min(1.0 - oc.h, oc.y + dy))
            self.set_crop_rect(CropRect(nx, ny, oc.w, oc.h), emit=True)
            return

        if self._drag_mode == "new":
            sx, sy = self._drag_start_norm.x(), self._drag_start_norm.y()
            raw_w = cur.x() - sx
            raw_h = cur.y() - sy
            sign_x = 1.0 if raw_w >= 0 else -1.0
            sign_y = 1.0 if raw_h >= 0 else -1.0
            aw = max(self.MIN_NORM, abs(raw_w))
            ah = max(self.MIN_NORM, abs(raw_h))
            if norm_ratio is not None:
                if aw / max(1e-6, ah) >= norm_ratio:
                    ah = aw / norm_ratio
                else:
                    aw = ah * norm_ratio
                # Clamp to image bounds from anchor (sx, sy)
                max_w = (1.0 - sx) if sign_x > 0 else sx
                max_h = (1.0 - sy) if sign_y > 0 else sy
                if aw > max_w:
                    aw = max_w
                    ah = aw / norm_ratio
                if ah > max_h:
                    ah = max_h
                    aw = ah * norm_ratio
            x0 = sx if sign_x > 0 else max(0.0, sx - aw)
            y0 = sy if sign_y > 0 else max(0.0, sy - ah)
            self.set_crop_rect(CropRect(x0, y0, min(1.0 - x0, aw), min(1.0 - y0, ah)), emit=True)
            return

        # Resizing via one of the 8 handles
        handle = self._drag_mode
        left, top = oc.x, oc.y
        right, bottom = oc.x + oc.w, oc.y + oc.h

        if "w" in handle:
            left = max(0.0, min(right - self.MIN_NORM, oc.x + dx))
        if "e" in handle:
            right = min(1.0, max(left + self.MIN_NORM, oc.x + oc.w + dx))
        if "n" in handle:
            top = max(0.0, min(bottom - self.MIN_NORM, oc.y + dy))
        if "s" in handle:
            bottom = min(1.0, max(top + self.MIN_NORM, oc.y + oc.h + dy))

        nw = max(self.MIN_NORM, right - left)
        nh = max(self.MIN_NORM, bottom - top)

        if norm_ratio is not None:
            # Anchor the opposite corner/edge so locked aspect ratio never jumps
            if handle in ("e", "w"):
                nh = nw / norm_ratio
                cy = oc.y + oc.h / 2.0
                top = cy - nh / 2.0
                bottom = cy + nh / 2.0
                if top < 0.0:
                    top, bottom = 0.0, nh
                if bottom > 1.0:
                    bottom, top = 1.0, max(0.0, 1.0 - nh)
                nh = bottom - top
                nw = nh * norm_ratio
                if handle == "w":
                    left = right - nw
                else:
                    right = left + nw
            elif handle in ("n", "s"):
                nw = nh * norm_ratio
                cx = oc.x + oc.w / 2.0
                left = cx - nw / 2.0
                right = cx + nw / 2.0
                if left < 0.0:
                    left, right = 0.0, nw
                if right > 1.0:
                    right, left = 1.0, max(0.0, 1.0 - nw)
                nw = right - left
                nh = nw / norm_ratio
                if handle == "n":
                    top = bottom - nh
                else:
                    bottom = top + nh
            else:
                # Corner handle: keep opposite corner fixed
                anchor_x = oc.x + oc.w if "w" in handle else oc.x
                anchor_y = oc.y + oc.h if "n" in handle else oc.y
                max_w = anchor_x if "w" in handle else (1.0 - anchor_x)
                max_h = anchor_y if "n" in handle else (1.0 - anchor_y)
                # Drive from whichever axis moved proportionally more
                if nw / max(1e-6, oc.w) >= nh / max(1e-6, oc.h):
                    nh = nw / norm_ratio
                else:
                    nw = nh * norm_ratio
                if nw > max_w:
                    nw = max_w
                    nh = nw / norm_ratio
                if nh > max_h:
                    nh = max_h
                    nw = nh * norm_ratio
                left = (anchor_x - nw) if "w" in handle else anchor_x
                top = (anchor_y - nh) if "n" in handle else anchor_y
                right = left + nw
                bottom = top + nh

        self.set_crop_rect(CropRect(left, top, right - left, bottom - top), emit=True)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_mode = None
        self.setCursor(Qt.CursorShape.ArrowCursor)


class ImageCropDialog(QDialog):
    """Full interactive image cropping dialog with aspect ratio lock, numeric fields, and DPI preview."""

    def __init__(
        self,
        preview_img: Image.Image,
        orig_width_px: int,
        orig_height_px: int,
        initial: CropRect,
        target_width_mm: float | None = None,
        target_height_mm: float | None = None,
        allow_adjust_box_option: bool = False,
        title: str = "Обрізання зображення",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._orig_w = max(1, orig_width_px)
        self._orig_h = max(1, orig_height_px)
        self._target_w_mm = target_width_mm
        self._target_h_mm = target_height_mm
        self._allow_adjust_box = allow_adjust_box_option
        self._updating = False

        self.setWindowTitle(title)
        self.resize(840, 620)
        self._build_ui(preview_img, initial)

    def _build_ui(self, preview_img: Image.Image, initial: CropRect) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hint = QLabel(
            "Перетягуйте рамку всередині, змінюйте її розмір за 8 маркерів або виділіть нову область мишкою."
        )
        hint.setStyleSheet("color: #475569; font-size: 9pt;")
        root.addWidget(hint)

        # Top toolbar: Aspect Ratio Presets + Quick Actions
        tb = QHBoxLayout()
        tb.setSpacing(8)
        tb.addWidget(QLabel("Пропорції:"))
        self.aspect_combo = QComboBox()
        if self._target_w_mm and self._target_h_mm:
            card_ratio = self._target_w_mm / self._target_h_mm
            self.aspect_combo.addItem(
                f"За форматом ({self._target_w_mm:.0f} × {self._target_h_mm:.0f} мм)",
                card_ratio,
            )
        self.aspect_combo.addItem("Вільні пропорції", None)
        self.aspect_combo.addItem("1:1 (Квадрат)", 1.0)
        self.aspect_combo.addItem("2:3 (Вертикальна)", 2.0 / 3.0)
        self.aspect_combo.addItem("3:2 (Горизонтальна)", 3.0 / 2.0)
        self.aspect_combo.addItem("3:4", 3.0 / 4.0)
        self.aspect_combo.addItem("4:3", 4.0 / 3.0)
        self.aspect_combo.addItem("4:5", 4.0 / 5.0)
        self.aspect_combo.addItem("16:9", 16.0 / 9.0)
        self.aspect_combo.currentIndexChanged.connect(self._on_aspect_changed)
        tb.addWidget(self.aspect_combo)

        self.swap_aspect_btn = QPushButton("↔ Повернути рамку")
        self.swap_aspect_btn.setToolTip("Поміняти ширину та висоту пропорцій рамки")
        self.swap_aspect_btn.clicked.connect(self._swap_aspect)
        tb.addWidget(self.swap_aspect_btn)

        max_btn = QPushButton("Максимум")
        max_btn.setToolTip("Максимально можлива область за обраними пропорціями")
        max_btn.clicked.connect(lambda: self.canvas.fit_max_centered(emit=True))
        tb.addWidget(max_btn)

        center_btn = QPushButton("По центру")
        center_btn.clicked.connect(lambda: self.canvas.center_current(emit=True))
        tb.addWidget(center_btn)

        reset_btn = QPushButton("Скинути (100%)")
        reset_btn.clicked.connect(self._reset_full)
        tb.addWidget(reset_btn)
        tb.addStretch(1)
        root.addLayout(tb)

        # Interactive Crop Canvas
        self.canvas = _InteractiveCropCanvas(
            preview_img, self._orig_w, self._orig_h, initial, parent=self
        )
        self.canvas.crop_changed.connect(self._on_canvas_crop_changed)
        root.addWidget(self.canvas, 1)

        # Bottom Numeric Coordinates + Live Resolution & DPI Badge
        info_card = QFrame()
        info_card.setProperty("class", "card")
        ic = QVBoxLayout(info_card)
        ic.setContentsMargins(12, 10, 12, 10)
        ic.setSpacing(8)

        num_row = QHBoxLayout()
        num_row.setSpacing(8)
        self.sp_x = self._pct_spin("X: ")
        self.sp_y = self._pct_spin("Y: ")
        self.sp_w = self._pct_spin("Ш: ", min_v=4.0)
        self.sp_h = self._pct_spin("В: ", min_v=4.0)
        for sp in (self.sp_x, self.sp_y, self.sp_w, self.sp_h):
            sp.valueChanged.connect(self._on_spin_changed)
            num_row.addWidget(sp)
        self.px_info_lbl = QLabel()
        self.px_info_lbl.setStyleSheet("color: #334155; font-weight: 600;")
        num_row.addWidget(self.px_info_lbl, 1)
        ic.addLayout(num_row)

        self.quality_badge = QualityBadge()
        ic.addWidget(self.quality_badge)

        if self._allow_adjust_box:
            self.adjust_box_chk = QCheckBox(
                "Підігнати пропорції рамки елемента під обрізане зображення"
            )
            self.adjust_box_chk.setChecked(True)
            ic.addWidget(self.adjust_box_chk)
        else:
            self.adjust_box_chk = None

        root.addWidget(info_card)

        # Action buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Скасувати")
        cancel_btn.clicked.connect(self.reject)
        apply_btn = QPushButton("Застосувати обрізання")
        apply_btn.setProperty("primary", True)
        apply_btn.setMinimumWidth(160)
        apply_btn.clicked.connect(self.accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(apply_btn)
        root.addLayout(btns)

        # Initialize aspect mode cleanly: if user already had a non-full custom crop, start in Free so we don't overwrite it!
        is_full_default = (
            abs(initial.x) < 1e-3
            and abs(initial.y) < 1e-3
            and abs(initial.w - 1.0) < 1e-3
            and abs(initial.h - 1.0) < 1e-3
        )
        if is_full_default and self._target_w_mm and self._target_h_mm:
            self.canvas.set_aspect_ratio_px(self._target_w_mm / self._target_h_mm, refit=True)
        else:
            free_idx = self.aspect_combo.findData(None)
            if free_idx >= 0:
                self._updating = True
                self.aspect_combo.setCurrentIndex(free_idx)
                self._updating = False
            self.canvas.set_aspect_ratio_px(None, refit=False)

        self._sync_readout(self.canvas.crop_rect())

    @staticmethod
    def _pct_spin(prefix: str, min_v: float = 0.0) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(min_v, 100.0)
        sp.setDecimals(1)
        sp.setSingleStep(1.0)
        sp.setPrefix(prefix)
        sp.setSuffix(" %")
        sp.setFixedWidth(104)
        sp.setKeyboardTracking(False)
        return sp

    def _on_aspect_changed(self, _idx: int) -> None:
        if self._updating:
            return
        ratio = self.aspect_combo.currentData()
        self.canvas.set_aspect_ratio_px(ratio, refit=(ratio is not None))
        self._sync_readout(self.canvas.crop_rect())

    def _swap_aspect(self) -> None:
        cur = self.canvas.aspect_ratio_px()
        if cur is None:
            c = self.canvas.crop_rect()
            cur = (c.w * self._orig_w) / max(1.0, c.h * self._orig_h)
        new_ratio = 1.0 / max(0.05, cur)
        self.canvas.set_aspect_ratio_px(new_ratio, refit=True)
        self._sync_readout(self.canvas.crop_rect())

    def _reset_full(self) -> None:
        free_idx = self.aspect_combo.findData(None)
        if free_idx >= 0:
            self._updating = True
            self.aspect_combo.setCurrentIndex(free_idx)
            self._updating = False
        self.canvas.set_aspect_ratio_px(None, refit=False)
        self.canvas.set_crop_rect(CropRect(0.0, 0.0, 1.0, 1.0), emit=True)

    def _on_spin_changed(self, *_args) -> None:
        if self._updating:
            return
        x = self.sp_x.value() / 100.0
        y = self.sp_y.value() / 100.0
        w = self.sp_w.value() / 100.0
        h = self.sp_h.value() / 100.0
        if x + w > 1.0:
            w = max(0.04, 1.0 - x)
        if y + h > 1.0:
            h = max(0.04, 1.0 - y)
        self.canvas.set_crop_rect(CropRect(x, y, w, h), emit=False)
        self._sync_readout(self.canvas.crop_rect())

    def _on_canvas_crop_changed(self, crop: CropRect) -> None:
        self._sync_readout(crop)

    def _sync_readout(self, crop: CropRect) -> None:
        self._updating = True
        try:
            self.sp_x.setValue(crop.x * 100.0)
            self.sp_y.setValue(crop.y * 100.0)
            self.sp_w.setValue(crop.w * 100.0)
            self.sp_h.setValue(crop.h * 100.0)
        finally:
            self._updating = False

        cw_px = max(1, int(round(crop.w * self._orig_w)))
        ch_px = max(1, int(round(crop.h * self._orig_h)))
        self.px_info_lbl.setText(
            f"Обрана область: {cw_px} × {ch_px} px  (із {self._orig_w} × {self._orig_h} px)"
        )
        if self._target_w_mm and self._target_h_mm:
            qa = assess_dpi_quality(cw_px, ch_px, self._target_w_mm, self._target_h_mm)
            self.quality_badge.set_assessment(qa)
            self.quality_badge.setVisible(True)
        else:
            self.quality_badge.setVisible(False)

    def result_crop(self) -> CropRect:
        return self.canvas.crop_rect()

    def should_adjust_element_box(self) -> bool:
        return bool(self.adjust_box_chk is not None and self.adjust_box_chk.isChecked())
