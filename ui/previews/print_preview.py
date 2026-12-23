"""Step 4: Print Preparation & Sheet Preview (Sections 8 & 9).

Provides paper format (A4/A5), orientation, arbitrary postcard quantity, margins/gaps/cut
spacing/bleed, printer printable area awareness, intelligent LayoutOptimizer stats,
'Як я перевертаю папір у принтері' duplex flip selector with visual diagram,
full multi-sheet preview with thumbnails, Front/Back toggle, and interactive
X-Ray Registration Check overlay.
"""

from __future__ import annotations

import numpy as np
from PIL import Image
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config.settings import MAX_QUANTITY, MIN_QUANTITY
from core.duplex_transform import resolve_flip_axis
from core.layout_optimizer import LayoutOptimizer, OptimizationSuggestion
from core.models.layout import LayoutPlan, SheetFormat, SheetOrientation
from core.models.postcard import PostcardProject
from core.models.printing import FlipMode, PdfExportMode, PdfExportOptions
from core.pdf_generator import PdfGenerator, render_pdf_page_to_pil
from core.print_manager import PrinterCapabilities, PrintManager, pil_to_qimage
from core.printer_calibration import PrinterCalibrationStore
from core.units import format_dimensions_short_mm, format_length_mm, unit_label_uk
from ui.widgets.flip_diagram import FlipDiagramWidget
from ui.widgets.loading_spinner import InlineSpinnerBadge, LoadingOverlay
from ui.widgets.unit_spinbox import UnitSpinBox
from ui.workers import BackgroundTask


class _SheetCanvasWidget(QWidget):
    """Displays the currently selected A4/A5 sheet preview cleanly with zoom."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._caption = ""
        self._empty_message = "Виберіть параметри аркуша для розрахунку компонування."
        self._zoom = 1.0
        self.setMinimumSize(380, 340)

    def set_sheet_image(self, pix: QPixmap | None, caption: str, empty_msg: str = "") -> None:
        self._pixmap = pix
        self._caption = caption
        if empty_msg:
            self._empty_message = empty_msg
        self.update()

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(0.3, min(3.5, zoom))
        self.update()

    def zoom(self) -> float:
        return self._zoom

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#E2E8F0"))

        if self._pixmap is None or self._pixmap.isNull():
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(self.rect().adjusted(24, 24, -24, -24), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._empty_message)
            p.end()
            return

        pad = 36.0
        aw = max(40.0, self.width() - 2 * pad)
        ah = max(40.0, self.height() - 2 * pad)
        pw = max(1, self._pixmap.width())
        ph = max(1, self._pixmap.height())
        sc = min(aw / pw, ah / ph) * self._zoom
        rw, rh = pw * sc, ph * sc
        rect = QRectF((self.width() - rw) / 2.0, (self.height() - rh) / 2.0, rw, rh)

        # Paper shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 36))
        p.drawRoundedRect(rect.translated(4, 6), 2, 2)

        p.drawPixmap(rect.toRect(), self._pixmap)
        p.setPen(QPen(QColor("#475569"), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect)

        if self._caption:
            p.setPen(QColor("#334155"))
            p.setFont(QFont("Segoe UI", 8.8, QFont.Weight.DemiBold))
            p.drawText(
                QRectF(12.0, max(4.0, rect.top() - 22.0), max(100.0, self.width() - 24.0), 18.0),
                Qt.AlignmentFlag.AlignCenter,
                self._caption,
            )
        p.end()


def _compose_registration_overlay(
    front_img: Image.Image,
    back_img: Image.Image,
    sheet_w_mm: float,
    sheet_h_mm: float,
    flip_mode: FlipMode,
    custom_mx: bool,
    custom_my: bool,
    back_opacity: float = 0.55,
) -> Image.Image:
    """Physically flip the back image through the paper and blend over the front image
    with a crisp magenta/red tint so the user can visually verify exact registration."""
    spec = resolve_flip_axis(sheet_w_mm, sheet_h_mm, flip_mode, custom_mx, custom_my)
    flipped_back = back_img
    if spec.mirror_x:
        flipped_back = flipped_back.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if spec.mirror_y:
        flipped_back = flipped_back.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    if flipped_back.size != front_img.size:
        flipped_back = flipped_back.resize(front_img.size, Image.Resampling.BILINEAR)

    f_arr = np.asarray(front_img.convert("RGB"), dtype=np.float32)
    b_arr = np.asarray(flipped_back.convert("RGB"), dtype=np.float32)

    # Tint non-white back-side pixels slightly coral/red so front vs back separation is unmistakable
    b_tinted = b_arr.copy()
    b_tinted[:, :, 1] *= 0.86
    b_tinted[:, :, 2] *= 0.86

    # Multiply-style translucent overlay emphasizes ink registration clearly on white paper
    alpha = max(0.1, min(0.95, float(back_opacity)))
    blended = (1.0 - alpha) * f_arr + alpha * (f_arr * b_tinted / 255.0)
    blended = np.clip(blended, 0, 255).astype(np.uint8)
    return Image.fromarray(blended, mode="RGB")


class PrintPreviewWidget(QWidget):
    """Step 4 workspace: Sheet layout preparation, multi-sheet preview, and print/PDF launch."""

    project_changed = Signal(str)
    open_pdf_export_requested = Signal()
    open_print_dialog_requested = Signal()
    open_calibration_requested = Signal()
    back_to_editor_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: PostcardProject | None = None
        self._pdf_gen: PdfGenerator | None = None
        self._print_mgr: PrintManager | None = None
        self._cal_store: PrinterCalibrationStore | None = None
        self._optimizer = LayoutOptimizer()
        self._current_plan: LayoutPlan | None = None
        self._current_suggestion: OptimizationSuggestion | None = None
        self._printers: list[PrinterCapabilities] = []
        self._printer_min_margins: tuple[float, float, float, float] | None = None

        self._selected_page_idx = 0
        self._view_side = "front"  # "front", "back", "overlay"
        self._overlay_opacity = 0.55
        self._updating_ui = False
        self._unit_spins: list[UnitSpinBox] = []
        self._render_worker: BackgroundTask | None = None
        self._printers_worker: BackgroundTask | None = None
        self._printers_loaded: bool = False
        self._render_generation = 0

        self._cached_front_pil: dict[int, Image.Image] = {}
        self._cached_back_pil: dict[int, Image.Image] = {}

        self._recalc_debounce = QTimer(self)
        self._recalc_debounce.setSingleShot(True)
        self._recalc_debounce.setInterval(160)
        self._recalc_debounce.timeout.connect(self._render_all_sheet_previews)

        self._build_ui()
        self._sheet_overlay = LoadingOverlay(self.sheet_canvas)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)

        # LEFT SCROLLABLE SIDEBAR: All Print Preparation Settings
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(405)
        sb_widget = QWidget()
        sb_widget.setMaximumWidth(386)
        sb = QVBoxLayout(sb_widget)
        sb.setContentsMargins(2, 0, 6, 8)
        sb.setSpacing(10)

        # 1. Paper Format & Quantity
        paper_grp = QGroupBox("Формат паперу та кількість")
        pf = QFormLayout(paper_grp)
        pf.setSpacing(7)

        self.format_combo = QComboBox()
        self.format_combo.addItem("A4 — 210 × 297 мм", SheetFormat.A4.value)
        self.format_combo.addItem("A5 — 148 × 210 мм", SheetFormat.A5.value)
        self.format_combo.currentIndexChanged.connect(self._on_settings_changed)
        pf.addRow("Формат:", self.format_combo)

        self.orient_combo = QComboBox()
        self.orient_combo.addItem("Книжкова", SheetOrientation.PORTRAIT.value)
        self.orient_combo.addItem("Альбомна", SheetOrientation.LANDSCAPE.value)
        self.orient_combo.currentIndexChanged.connect(self._on_settings_changed)
        pf.addRow("Орієнтація:", self.orient_combo)

        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(MIN_QUANTITY, MAX_QUANTITY)
        self.qty_spin.setValue(10)
        self.qty_spin.setSuffix(" шт.")
        self.qty_spin.setKeyboardTracking(False)
        self.qty_spin.valueChanged.connect(self._on_settings_changed)
        pf.addRow("Кількість:", self.qty_spin)

        q_presets = QHBoxLayout()
        q_presets.setSpacing(4)
        for qv in (10, 20, 50, 100):
            qb = QPushButton(str(qv))
            qb.setFixedHeight(26)
            qb.clicked.connect(lambda _c=False, v=qv: self.qty_spin.setValue(v))
            q_presets.addWidget(qb)
        pf.addRow("Швидко:", q_presets)

        self.allow_rot_chk = QCheckBox("Дозволити поворот на 90°")
        self.allow_rot_chk.setToolTip("Дозволяє змішану орієнтацію для максимальної щільності на аркуші")
        self.allow_rot_chk.setChecked(True)
        self.allow_rot_chk.toggled.connect(self._on_settings_changed)
        pf.addRow("", self.allow_rot_chk)

        sb.addWidget(paper_grp)

        # 2. Margins, Spacing & Printer Printable Area
        margins_grp = QGroupBox("Поля, відступи та принтер")
        ml = QVBoxLayout(margins_grp)
        ml.setSpacing(6)

        pr_row = QHBoxLayout()
        pr_row.addWidget(QLabel("Принтер:"))
        self.printer_combo = QComboBox()
        self.printer_combo.currentIndexChanged.connect(self._on_printer_changed)
        pr_row.addWidget(self.printer_combo, 1)
        ml.addLayout(pr_row)

        self.use_printer_margins_chk = QCheckBox("Враховувати межі друку принтера")
        self.use_printer_margins_chk.setChecked(True)
        self.use_printer_margins_chk.toggled.connect(self._on_settings_changed)
        ml.addWidget(self.use_printer_margins_chk)

        self.printer_margins_lbl = QLabel("Мін. поля принтера: —")
        self.printer_margins_lbl.setStyleSheet("color: #64748B; font-size: 8.5pt;")
        ml.addWidget(self.printer_margins_lbl)

        grid = QGridLayout()
        grid.setSpacing(5)
        self.m_top = self._unit_spin(0, 50, 3.5)
        self.m_bottom = self._unit_spin(0, 50, 3.5)
        self.m_left = self._unit_spin(0, 50, 3.5)
        self.m_right = self._unit_spin(0, 50, 3.5)
        self.gap_spin = self._unit_spin(0, 30, 1.0)
        self.cut_spin = self._unit_spin(0, 20, 0.0)
        self.bleed_spin = self._unit_spin(0, 10, 0.0)
        for sp in (self.m_top, self.m_bottom, self.m_left, self.m_right, self.gap_spin, self.cut_spin, self.bleed_spin):
            sp.mm_value_changed.connect(self._on_settings_changed)

        grid.addWidget(QLabel("Верхнє:"), 0, 0)
        grid.addWidget(self.m_top, 0, 1)
        grid.addWidget(QLabel("Нижнє:"), 0, 2)
        grid.addWidget(self.m_bottom, 0, 3)
        grid.addWidget(QLabel("Ліве:"), 1, 0)
        grid.addWidget(self.m_left, 1, 1)
        grid.addWidget(QLabel("Праве:"), 1, 2)
        grid.addWidget(self.m_right, 1, 3)
        grid.addWidget(QLabel("Проміжок:"), 2, 0)
        grid.addWidget(self.gap_spin, 2, 1)
        grid.addWidget(QLabel("Для різу:"), 2, 2)
        grid.addWidget(self.cut_spin, 2, 3)
        grid.addWidget(QLabel("Виліт (Bleed):"), 3, 0, 1, 2)
        grid.addWidget(self.bleed_spin, 3, 2, 1, 2)
        ml.addLayout(grid)

        quick_fill_row = QHBoxLayout()
        quick_fill_row.setSpacing(6)
        self.max_fill_btn = QPushButton("Максимум на аркуші")
        self.max_fill_btn.setProperty("primary", True)
        self.max_fill_btn.setToolTip(
            "Автоматично підбирає мінімальні безпечні поля принтера та проміжок для найбільшої кількості листівок"
        )
        self.max_fill_btn.clicked.connect(self._apply_max_fill_safe)

        self.borderless_btn = QPushButton("Без полів (0 мм)")
        self.borderless_btn.setToolTip(
            "Режим без полів для фотопринтерів (0 мм поля і 0 мм проміжок — максимальне заповнення до 100%)"
        )
        self.borderless_btn.clicked.connect(self._apply_borderless_fill)
        quick_fill_row.addWidget(self.max_fill_btn, 1)
        quick_fill_row.addWidget(self.borderless_btn)
        ml.addLayout(quick_fill_row)

        self.recalc_btn = QPushButton("Перерахувати компонування")
        self.recalc_btn.clicked.connect(lambda: self.recalculate_and_render(debounce_render=False))
        ml.addWidget(self.recalc_btn)
        sb.addWidget(margins_grp)

        # 3. Duplex Flip Orientation ("Як я перевертаю папір у принтері")
        flip_grp = QGroupBox("Як я перевертаю папір у принтері")
        fl = QVBoxLayout(flip_grp)
        fl.setSpacing(7)

        self.flip_combo = QComboBox()
        for fm in FlipMode:
            self.flip_combo.addItem(fm.label_uk(), fm.value)
        self.flip_combo.currentIndexChanged.connect(self._on_flip_changed)
        fl.addWidget(self.flip_combo)

        self.flip_desc_lbl = QLabel()
        self.flip_desc_lbl.setWordWrap(True)
        self.flip_desc_lbl.setStyleSheet("color: #475569; font-size: 8.6pt;")
        fl.addWidget(self.flip_desc_lbl)

        self.flip_diagram = FlipDiagramWidget()
        fl.addWidget(self.flip_diagram)

        # Custom flip subpanel
        self.custom_flip_box = QFrame()
        cf = QVBoxLayout(self.custom_flip_box)
        cf.setContentsMargins(6, 4, 6, 4)
        cf.setSpacing(4)
        self.custom_mx_chk = QCheckBox("Дзеркалити горизонтально (ліво ↔ право)")
        self.custom_mx_chk.setChecked(True)
        self.custom_mx_chk.toggled.connect(self._on_flip_changed)
        self.custom_my_chk = QCheckBox("Дзеркалити вертикально (верх ↔ низ)")
        self.custom_my_chk.toggled.connect(self._on_flip_changed)
        rot_row = QHBoxLayout()
        rot_row.addWidget(QLabel("Дод. поворот звороту:"))
        self.custom_rot_combo = QComboBox()
        for deg in (0, 90, 180, 270):
            self.custom_rot_combo.addItem(f"{deg}°", deg)
        self.custom_rot_combo.currentIndexChanged.connect(self._on_flip_changed)
        rot_row.addWidget(self.custom_rot_combo)
        cf.addWidget(self.custom_mx_chk)
        cf.addWidget(self.custom_my_chk)
        cf.addLayout(rot_row)
        self.custom_flip_box.setVisible(False)
        fl.addWidget(self.custom_flip_box)

        self.reverse_order_chk = QCheckBox("Зворотний порядок сторінок звороту")
        self.reverse_order_chk.setToolTip("Увімкніть, якщо після друку лицьових сторінок аркуші виходять у зворотному порядку")
        self.reverse_order_chk.toggled.connect(self._on_settings_changed)
        fl.addWidget(self.reverse_order_chk)

        cal_btn = QPushButton("Калібрування принтера та тест суміщення...")
        cal_btn.clicked.connect(self.open_calibration_requested.emit)
        fl.addWidget(cal_btn)
        sb.addWidget(flip_grp)

        # 4. Optimization Statistics Card
        stats_grp = QGroupBox("Результати автокомпонування")
        stl = QVBoxLayout(stats_grp)
        stl.setSpacing(5)
        self.stats_lbl = QLabel("—")
        self.stats_lbl.setWordWrap(True)
        self.stats_lbl.setStyleSheet("font-size: 9pt; color: #1E293B; line-height: 1.35;")
        stl.addWidget(self.stats_lbl)

        self.layout_warn_lbl = QLabel()
        self.layout_warn_lbl.setWordWrap(True)
        self.layout_warn_lbl.setVisible(False)
        self.layout_warn_lbl.setStyleSheet(
            "background: #FFFBEB; border: 1px solid #FDE68A; color: #92400E; "
            "border-radius: 5px; padding: 6px; font-size: 8.5pt;"
        )
        stl.addWidget(self.layout_warn_lbl)

        # Smart optimization suggestion box (1-click apply when more cards can fit)
        self.suggestion_frame = QFrame()
        self.suggestion_frame.setVisible(False)
        self.suggestion_frame.setStyleSheet(
            "QFrame { background: #ECFDF5; border: 1px solid #A7F3D0; border-radius: 6px; padding: 6px; }"
        )
        sug_l = QVBoxLayout(self.suggestion_frame)
        sug_l.setContentsMargins(6, 6, 6, 6)
        sug_l.setSpacing(6)
        self.suggestion_lbl = QLabel()
        self.suggestion_lbl.setWordWrap(True)
        self.suggestion_lbl.setStyleSheet("color: #065F46; font-size: 8.6pt; border: none; background: transparent;")
        self.apply_suggestion_btn = QPushButton("Застосувати рекомендацію")
        self.apply_suggestion_btn.setProperty("success", True)
        self.apply_suggestion_btn.clicked.connect(self._apply_current_suggestion)
        sug_l.addWidget(self.suggestion_lbl)
        sug_l.addWidget(self.apply_suggestion_btn)
        stl.addWidget(self.suggestion_frame)
        sb.addWidget(stats_grp)

        sb.addStretch(1)
        scroll.setWidget(sb_widget)
        root.addWidget(scroll)

        # RIGHT MAIN AREA: Preview Toolbar + Sheet Canvas + Thumbnails + Primary Actions
        right = QVBoxLayout()
        right.setSpacing(8)

        hint = QFrame()
        hint.setObjectName("HintBanner")
        hl = QHBoxLayout(hint)
        hl.setContentsMargins(10, 6, 10, 6)
        hint_lbl = QLabel(
            "Крок 4: Перевірте автоматично скомпоновані аркуші. Скористайтеся режимом «Перевірка суміщення», "
            "щоб переконатися, що зворотна сторона точно збігається з лицьовою після перевертання паперу."
        )
        hint_lbl.setObjectName("HintLabel")
        hint_lbl.setWordWrap(True)
        hl.addWidget(hint_lbl)
        right.addWidget(hint)

        # Top View Controls
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.btn_side_front = QPushButton("Лицьова сторона")
        self.btn_side_front.setCheckable(True)
        self.btn_side_front.setChecked(True)
        self.btn_side_front.clicked.connect(lambda: self._set_view_side("front"))

        self.btn_side_back = QPushButton("Зворотна сторона")
        self.btn_side_back.setCheckable(True)
        self.btn_side_back.clicked.connect(lambda: self._set_view_side("back"))

        self.btn_side_overlay = QPushButton("Перевірка суміщення")
        self.btn_side_overlay.setCheckable(True)
        self.btn_side_overlay.setToolTip(
            "Візуальне накладання фізично перевернутого звороту поверх лицьової сторони"
        )
        self.btn_side_overlay.clicked.connect(lambda: self._set_view_side("overlay"))

        for b in (self.btn_side_front, self.btn_side_back, self.btn_side_overlay):
            top_bar.addWidget(b)

        self.overlay_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_slider.setRange(15, 90)
        self.overlay_slider.setValue(55)
        self.overlay_slider.setFixedWidth(90)
        self.overlay_slider.setToolTip("Прозорість накладання зворотної сторони")
        self.overlay_slider.setVisible(False)
        self.overlay_slider.valueChanged.connect(self._on_overlay_opacity_changed)
        top_bar.addWidget(self.overlay_slider)

        top_bar.addStretch(1)

        z_out = QPushButton("−")
        z_out.setFixedWidth(36)
        z_out.clicked.connect(lambda: self._set_sheet_zoom(self.sheet_canvas.zoom() / 1.18))
        self.sheet_zoom_lbl = QLabel("100%")
        self.sheet_zoom_lbl.setFixedWidth(44)
        self.sheet_zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        z_in = QPushButton("+")
        z_in.setFixedWidth(36)
        z_in.clicked.connect(lambda: self._set_sheet_zoom(self.sheet_canvas.zoom() * 1.18))
        z_fit = QPushButton("За розміром")
        z_fit.clicked.connect(lambda: self._set_sheet_zoom(1.0))
        for w in (z_out, self.sheet_zoom_lbl, z_in, z_fit):
            top_bar.addWidget(w)

        right.addLayout(top_bar)

        # Prepress display checkboxes
        marks_row = QHBoxLayout()
        marks_row.setSpacing(12)
        self.chk_crop_marks = QCheckBox("Мітки різання")
        self.chk_crop_marks.setChecked(True)
        self.chk_safe_area = QCheckBox("Безпечна зона")
        self.chk_helpers = QCheckBox("Допоміжні лінії та слоти")
        self.chk_page_nums = QCheckBox("Номери аркушів")
        self.chk_page_nums.setChecked(True)
        for ck in (self.chk_crop_marks, self.chk_safe_area, self.chk_helpers, self.chk_page_nums):
            ck.toggled.connect(self._on_prepress_toggled)
            marks_row.addWidget(ck)
        marks_row.addStretch(1)
        self.inline_spinner = InlineSpinnerBadge()
        marks_row.addWidget(self.inline_spinner)
        self.page_indicator_lbl = QLabel("Аркуш —")
        self.page_indicator_lbl.setStyleSheet("font-weight: 600; color: #1E293B;")
        marks_row.addWidget(self.page_indicator_lbl)
        right.addLayout(marks_row)

        # Sheet Preview Canvas
        self.sheet_canvas = _SheetCanvasWidget()
        right.addWidget(self.sheet_canvas, 1)

        # Sheet Thumbnails Strip
        self.thumbs_list = QListWidget()
        self.thumbs_list.setFlow(QListWidget.Flow.LeftToRight)
        self.thumbs_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.thumbs_list.setMovement(QListWidget.Movement.Static)
        self.thumbs_list.setWrapping(False)
        self.thumbs_list.setIconSize(QSize(72, 92))
        self.thumbs_list.setGridSize(QSize(112, 118))
        self.thumbs_list.setFixedHeight(130)
        self.thumbs_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.thumbs_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.thumbs_list.currentRowChanged.connect(self._on_thumb_selected)
        right.addWidget(self.thumbs_list)

        # Bottom Action CTA Bar
        cta = QHBoxLayout()
        cta.setSpacing(10)
        back_edit_btn = QPushButton("← До редагування листівки")
        back_edit_btn.clicked.connect(self.back_to_editor_requested.emit)
        cta.addWidget(back_edit_btn)
        cta.addStretch(1)

        self.export_pdf_btn = QPushButton("Експорт у PDF...")
        self.export_pdf_btn.setMinimumHeight(36)
        self.export_pdf_btn.clicked.connect(self.open_pdf_export_requested.emit)
        cta.addWidget(self.export_pdf_btn)

        self.print_btn = QPushButton("Друк...")
        self.print_btn.setProperty("success", True)
        self.print_btn.setMinimumHeight(36)
        self.print_btn.setMinimumWidth(145)
        self.print_btn.clicked.connect(self.open_print_dialog_requested.emit)
        cta.addWidget(self.print_btn)

        right.addLayout(cta)
        root.addLayout(right, 1)

    def _unit_spin(self, lo: float, hi: float, val: float) -> UnitSpinBox:
        sp = UnitSpinBox(lo, hi, val, unit="mm", step_mm=0.5)
        self._unit_spins.append(sp)
        return sp

    def bind(
        self,
        project: PostcardProject,
        pdf_gen: PdfGenerator,
        print_mgr: PrintManager,
        cal_store: PrinterCalibrationStore,
    ) -> None:
        self._project = project
        self._pdf_gen = pdf_gen
        self._print_mgr = print_mgr
        self._cal_store = cal_store
        if not self._printers_loaded:
            self._populate_printers_async()
        self.sync_from_project()

    def _populate_printers_async(self) -> None:
        if self._print_mgr is None:
            return
        if self._printers_worker is not None and self._printers_worker.isRunning():
            return
        self.inline_spinner.start("Опитування принтерів...")
        worker = BackgroundTask(self._print_mgr.list_printers, parent=self)
        worker.result_ready.connect(self._on_printers_loaded)
        worker.error_occurred.connect(lambda _e: self._on_printers_loaded([]))
        self._printers_worker = worker
        worker.start()

    def _on_printers_loaded(self, printers: list[PrinterCapabilities]) -> None:
        self._printers_loaded = True
        self._printers = printers
        self._updating_ui = True
        try:
            self.printer_combo.clear()
            if not self._printers:
                self.printer_combo.addItem("(Системний принтер не знайдено)", "")
            else:
                for pr in self._printers:
                    label = f"{pr.name} (за замовч.)" if pr.is_default else pr.name
                    self.printer_combo.addItem(label, pr.name)
                if self._project:
                    ps = self._project.print_settings
                    if ps.selected_printer_name:
                        pi = self.printer_combo.findData(ps.selected_printer_name)
                        if pi >= 0:
                            self.printer_combo.setCurrentIndex(pi)
                    else:
                        def_idx = next((i for i, p in enumerate(self._printers) if p.is_default), 0)
                        self.printer_combo.setCurrentIndex(def_idx)
                        ps.selected_printer_name = self.printer_combo.currentData() or ""
        finally:
            self._updating_ui = False
        self._refresh_printer_margins()
        if self._render_worker is None or not self._render_worker.isRunning():
            self.inline_spinner.stop()
        if self._project is not None and self.isVisible():
            self.recalculate_and_render()

    def current_layout_plan(self) -> LayoutPlan | None:
        return self._current_plan

    def sync_from_project(self) -> None:
        if self._project is None:
            return
        self._updating_ui = True
        try:
            ps = self._project.print_settings
            u = self._project.display_unit
            for sp in self._unit_spins:
                sp.set_unit(u)

            # Update paper format display labels in active unit
            self.format_combo.setItemText(
                0, f"A4 — {format_dimensions_short_mm(210.0, 297.0, u)}"
            )
            self.format_combo.setItemText(
                1, f"A5 — {format_dimensions_short_mm(148.0, 210.0, u)}"
            )
            self.borderless_btn.setText(f"Без полів (0 {unit_label_uk(u)})")

            self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(ps.sheet_format.value)))
            self.orient_combo.setCurrentIndex(max(0, self.orient_combo.findData(ps.sheet_orientation.value)))
            self.qty_spin.setValue(ps.total_quantity)
            self.allow_rot_chk.setChecked(ps.allow_rotation)
            self.m_top.set_value_mm(ps.margin_top_mm)
            self.m_bottom.set_value_mm(ps.margin_bottom_mm)
            self.m_left.set_value_mm(ps.margin_left_mm)
            self.m_right.set_value_mm(ps.margin_right_mm)
            self.gap_spin.set_value_mm(ps.gap_mm)
            self.cut_spin.set_value_mm(ps.cut_spacing_mm)
            self.bleed_spin.set_value_mm(ps.pdf_options.bleed_mm)
            self.use_printer_margins_chk.setChecked(ps.use_printer_margins)

            if ps.selected_printer_name:
                pi = self.printer_combo.findData(ps.selected_printer_name)
                if pi >= 0:
                    self.printer_combo.setCurrentIndex(pi)
            elif self._printers:
                def_idx = next((i for i, p in enumerate(self._printers) if p.is_default), 0)
                self.printer_combo.setCurrentIndex(def_idx)
                ps.selected_printer_name = self.printer_combo.currentData() or ""

            self.flip_combo.setCurrentIndex(max(0, self.flip_combo.findData(ps.flip_mode.value)))
            self.custom_mx_chk.setChecked(ps.custom_mirror_x)
            self.custom_my_chk.setChecked(ps.custom_mirror_y)
            self.custom_rot_combo.setCurrentIndex(max(0, self.custom_rot_combo.findData(ps.custom_back_rotation_deg)))
            self.reverse_order_chk.setChecked(ps.reverse_back_page_order)

            self.chk_crop_marks.setChecked(ps.pdf_options.crop_marks)
            self.chk_safe_area.setChecked(ps.pdf_options.show_safe_area)
            self.chk_helpers.setChecked(ps.pdf_options.show_helper_lines)
            self.chk_page_nums.setChecked(ps.pdf_options.show_page_numbers)

            self._update_flip_visuals()
            self._refresh_printer_margins()
        finally:
            self._updating_ui = False

        self.recalculate_and_render()

    def _refresh_printer_margins(self) -> None:
        if self._project is None or self._print_mgr is None:
            return
        ps = self._project.print_settings
        pname = ps.selected_printer_name
        if pname:
            m = self._print_mgr.query_printer_margins_mm(
                pname, ps.sheet_format, ps.sheet_orientation
            )
            self._printer_min_margins = m
            u = self._project.display_unit
            lbls = " / ".join(format_length_mm(v, u) for v in m)
            self.printer_margins_lbl.setText(f"Мін. поля принтера (В/П/Н/Л): {lbls}")
        else:
            self._printer_min_margins = None
            self.printer_margins_lbl.setText("Мін. поля принтера: використовуються ручні поля")

    def _update_flip_visuals(self) -> None:
        if self._project is None:
            return
        ps = self._project.print_settings
        self.flip_desc_lbl.setText(ps.flip_mode.description_uk())
        self.custom_flip_box.setVisible(ps.flip_mode == FlipMode.CUSTOM)
        self.flip_diagram.set_state(
            ps.flip_mode,
            ps.sheet_orientation,
            ps.custom_mirror_x,
            ps.custom_mirror_y,
            ps.custom_back_rotation_deg,
        )

    def _on_printer_changed(self, _idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        pname = self.printer_combo.currentData() or ""
        self._project.print_settings.selected_printer_name = pname
        # Apply saved printer calibration profile automatically when switching printer!
        if pname and self._cal_store and self._cal_store.has_profile(pname):
            prof = self._cal_store.get_profile(pname)
            ps = self._project.print_settings
            ps.flip_mode = prof.flip_mode
            ps.calibration = prof.calibration_settings
            ps.reverse_back_page_order = prof.reverse_back_page_order
            ps.custom_mirror_x = prof.custom_mirror_x
            ps.custom_mirror_y = prof.custom_mirror_y
            ps.custom_back_rotation_deg = prof.custom_back_rotation_deg
            self.sync_from_project()
            return
        self._refresh_printer_margins()
        self.recalculate_and_render()

    def _on_settings_changed(self, *_args) -> None:
        if self._updating_ui or self._project is None:
            return
        ps = self._project.print_settings
        ps.sheet_format = SheetFormat(self.format_combo.currentData())
        ps.sheet_orientation = SheetOrientation(self.orient_combo.currentData())
        ps.total_quantity = self.qty_spin.value()
        ps.allow_rotation = self.allow_rot_chk.isChecked()
        ps.margin_top_mm = self.m_top.value_mm()
        ps.margin_bottom_mm = self.m_bottom.value_mm()
        ps.margin_left_mm = self.m_left.value_mm()
        ps.margin_right_mm = self.m_right.value_mm()
        ps.gap_mm = self.gap_spin.value_mm()
        ps.cut_spacing_mm = self.cut_spin.value_mm()
        ps.pdf_options.bleed_mm = self.bleed_spin.value_mm()
        ps.use_printer_margins = self.use_printer_margins_chk.isChecked()
        ps.reverse_back_page_order = self.reverse_order_chk.isChecked()
        self._refresh_printer_margins()
        self._update_flip_visuals()
        self.project_changed.emit("Зміна параметрів компонування друку")
        self.recalculate_and_render(debounce_render=True)

    def _on_flip_changed(self, *_args) -> None:
        if self._updating_ui or self._project is None:
            return
        ps = self._project.print_settings
        ps.flip_mode = FlipMode(self.flip_combo.currentData())
        ps.custom_mirror_x = self.custom_mx_chk.isChecked()
        ps.custom_mirror_y = self.custom_my_chk.isChecked()
        ps.custom_back_rotation_deg = int(self.custom_rot_combo.currentData() or 0)
        self._update_flip_visuals()
        self.project_changed.emit("Зміна режиму перевертання аркуша")
        self.recalculate_and_render(debounce_render=True)

    def _on_prepress_toggled(self, *_args) -> None:
        if self._updating_ui or self._project is None:
            return
        opts = self._project.print_settings.pdf_options
        opts.crop_marks = self.chk_crop_marks.isChecked()
        opts.show_safe_area = self.chk_safe_area.isChecked()
        opts.show_helper_lines = self.chk_helpers.isChecked()
        opts.show_page_numbers = self.chk_page_nums.isChecked()
        self._render_all_sheet_previews()

    def recalculate_and_render(self, debounce_render: bool = False) -> None:
        if self._project is None:
            return
        p = self._project
        ps = p.print_settings
        plan = self._optimizer.optimize(
            card_width_mm=p.postcard_width_mm,
            card_height_mm=p.postcard_height_mm,
            sheet_format=ps.sheet_format,
            sheet_orientation=ps.sheet_orientation,
            total_quantity=ps.total_quantity,
            margin_top_mm=ps.margin_top_mm,
            margin_bottom_mm=ps.margin_bottom_mm,
            margin_left_mm=ps.margin_left_mm,
            margin_right_mm=ps.margin_right_mm,
            gap_mm=ps.gap_mm,
            cut_spacing_mm=ps.cut_spacing_mm,
            bleed_mm=ps.pdf_options.bleed_mm,
            allow_rotation=ps.allow_rotation,
            printer_min_margins_mm=self._printer_min_margins,
            enforce_printer_margins=ps.use_printer_margins,
        )
        self._current_plan = plan
        self._update_stats_panel(plan)

        can_export = plan.page_count > 0
        self.export_pdf_btn.setEnabled(can_export)
        self.print_btn.setEnabled(can_export)

        if not can_export:
            self._recalc_debounce.stop()
            self._sheet_overlay.stop()
            self.inline_spinner.stop()
            self._cached_front_pil.clear()
            self._cached_back_pil.clear()
            self.thumbs_list.clear()
            msg = "\n".join(plan.optimization_result.warnings) if plan.optimization_result else "Не поміщається на аркуш."
            self.sheet_canvas.set_sheet_image(None, "", empty_msg=msg)
            self.page_indicator_lbl.setText("Аркуш 0 із 0")
            return

        if self._selected_page_idx >= plan.page_count:
            self._selected_page_idx = 0

        if debounce_render:
            self.inline_spinner.start("Оновлення аркушів...")
            self._sheet_overlay.start("Оптимізація компонування та візуалізація аркушів...")
            self._recalc_debounce.start()
        else:
            self._recalc_debounce.stop()
            self._render_all_sheet_previews()

    def _update_stats_panel(self, plan: LayoutPlan) -> None:
        opt = plan.optimization_result
        if opt is None:
            return
        waste_cm2 = opt.waste_area_mm2 / 100.0
        total_waste_cm2 = opt.total_waste_area_mm2 / 100.0
        self.stats_lbl.setText(
            f"<b>Листівок на аркуші:</b> {opt.cards_per_sheet} шт.<br>"
            f"<b>Потрібно аркушів:</b> {opt.total_sheets} арк.<br>"
            f"<b>Усього листівок:</b> {opt.total_cards} шт.<br>"
            f"<b>Використання площі:</b> {opt.utilization_percent:.1f}%<br>"
            f"<b>Відходи на аркуші:</b> {waste_cm2:.1f} см² (разом {total_waste_cm2:.1f} см²)<br>"
            f"<b>Алгоритм:</b> {opt.strategy_label_uk}"
        )
        if opt.warnings:
            self.layout_warn_lbl.setText("\n".join(f"! {w}" for w in opt.warnings))
            self.layout_warn_lbl.setVisible(True)
        else:
            self.layout_warn_lbl.setVisible(False)

        # Check if tighter safe margins / gap / orientation / borderless can fit strictly more cards
        if self._project is not None:
            sug = self._optimizer.suggest_better_packing(
                plan,
                self._project.postcard_width_mm,
                self._project.postcard_height_mm,
                printer_min_margins_mm=self._printer_min_margins,
            )
            self._current_suggestion = sug
            if sug is not None:
                self.suggestion_lbl.setText(f"Можна вмістити більше: {sug.message_uk}")
                self.suggestion_frame.setVisible(True)
            else:
                self.suggestion_frame.setVisible(False)

    def _apply_current_suggestion(self) -> None:
        if self._project is None or self._current_suggestion is None:
            return
        sug = self._current_suggestion
        ps = self._project.print_settings
        ps.margin_top_mm = sug.margin_top_mm
        ps.margin_bottom_mm = sug.margin_bottom_mm
        ps.margin_left_mm = sug.margin_left_mm
        ps.margin_right_mm = sug.margin_right_mm
        ps.gap_mm = sug.gap_mm
        ps.sheet_orientation = sug.sheet_orientation
        ps.use_printer_margins = sug.use_printer_margins
        self.project_changed.emit("Оптимізація заповнення аркуша")
        self.sync_from_project()

    def _apply_max_fill_safe(self) -> None:
        """Pick the highest-density safe configuration within the printer's real hardware margins."""
        if self._project is None:
            return
        ps = self._project.print_settings
        if self._printer_min_margins is not None:
            pt, pr, pb, pl = (round(max(0.0, float(v)), 1) for v in self._printer_min_margins)
        else:
            pt = pr = pb = pl = 3.0

        # Prefer gap=1.0 mm over gap=0.0 mm if both give the same maximum card count
        best_choice = None
        for orient in (ps.sheet_orientation, SheetOrientation.LANDSCAPE if ps.sheet_orientation == SheetOrientation.PORTRAIT else SheetOrientation.PORTRAIT):
            for g in (1.0, 0.0):
                p = self._optimizer.optimize(
                    card_width_mm=self._project.postcard_width_mm,
                    card_height_mm=self._project.postcard_height_mm,
                    sheet_format=ps.sheet_format,
                    sheet_orientation=orient,
                    total_quantity=ps.total_quantity,
                    margin_top_mm=pt,
                    margin_bottom_mm=pb,
                    margin_left_mm=pl,
                    margin_right_mm=pr,
                    gap_mm=g,
                    cut_spacing_mm=0.0,
                    bleed_mm=ps.pdf_options.bleed_mm,
                    allow_rotation=True,
                    printer_min_margins_mm=self._printer_min_margins,
                    enforce_printer_margins=True,
                )
                cnt = p.optimization_result.cards_per_sheet if p.optimization_result else 0
                score = (cnt, 1 if g > 0 else 0, 1 if orient == ps.sheet_orientation else 0)
                if best_choice is None or score > best_choice[0]:
                    best_choice = (score, orient, g)

        if best_choice is not None:
            _, best_orient, best_gap = best_choice
            ps.margin_top_mm = pt
            ps.margin_bottom_mm = pb
            ps.margin_left_mm = pl
            ps.margin_right_mm = pr
            ps.gap_mm = best_gap
            ps.cut_spacing_mm = 0.0
            ps.allow_rotation = True
            ps.use_printer_margins = True
            ps.sheet_orientation = best_orient
            self.project_changed.emit("Максимальне заповнення аркуша")
            self.sync_from_project()

    def _apply_borderless_fill(self) -> None:
        """Enable 0 mm borderless margins + 0 mm gap for photo printers that support borderless print."""
        if self._project is None:
            return
        ps = self._project.print_settings
        ps.margin_top_mm = 0.0
        ps.margin_bottom_mm = 0.0
        ps.margin_left_mm = 0.0
        ps.margin_right_mm = 0.0
        ps.gap_mm = 0.0
        ps.cut_spacing_mm = 0.0
        ps.allow_rotation = True
        ps.use_printer_margins = False
        self.project_changed.emit("Режим без полів (0 мм)")
        self.sync_from_project()

    def _render_all_sheet_previews(self) -> None:
        """Render current sheet at crisp DPI and lightweight thumbnails in a background thread."""
        if self._project is None or self._pdf_gen is None or self._current_plan is None:
            return
        if self._current_plan.page_count == 0:
            return

        if self._render_worker is not None and self._render_worker.isRunning():
            self._render_worker.request_cancel()

        self.inline_spinner.start("Рендеринг аркушів...")
        self._sheet_overlay.start("Оптимізація компонування та візуалізація аркушів...")

        self._render_generation += 1
        gen_id = self._render_generation
        project = self._project
        plan = self._current_plan
        pdf_gen = self._pdf_gen
        sel_idx = self._selected_page_idx

        def _render_job():
            opts = project.print_settings.pdf_options
            cal = project.print_settings.calibration
            # Render selected sheet at crisp 130 DPI (front + back)
            front_pdf = pdf_gen.generate_sheets_pdf_bytes(
                project, plan,
                options=PdfExportOptions(**{**opts.to_dict(), "export_mode": PdfExportMode.FRONT_ONLY}),
                calibration=cal,
                page_indices=[sel_idx],
            )
            back_pdf = pdf_gen.generate_sheets_pdf_bytes(
                project, plan,
                options=PdfExportOptions(**{**opts.to_dict(), "export_mode": PdfExportMode.BACK_ONLY}),
                calibration=cal,
                page_indices=[sel_idx],
            )
            front_pil = render_pdf_page_to_pil(front_pdf, 0, dpi=130.0)
            back_pil = render_pdf_page_to_pil(back_pdf, 0, dpi=130.0)

            # Render fast 32 DPI thumbnails for up to 30 sheets (capped cleanly if quantity is 10000)
            thumb_count = min(plan.page_count, 30)
            thumb_indices = list(range(thumb_count))
            thumbs_pdf = pdf_gen.generate_sheets_pdf_bytes(
                project, plan,
                options=PdfExportOptions(**{**opts.to_dict(), "export_mode": PdfExportMode.FRONT_ONLY}),
                calibration=cal,
                page_indices=thumb_indices,
            )
            thumbs_pil = [
                render_pdf_page_to_pil(thumbs_pdf, i, dpi=30.0) for i in range(thumb_count)
            ]
            return (gen_id, sel_idx, front_pil, back_pil, thumbs_pil)

        worker = BackgroundTask(_render_job, parent=self)
        worker.result_ready.connect(self._on_sheet_render_ready)
        worker.error_occurred.connect(self._on_sheet_render_error)
        self._render_worker = worker
        worker.start()

    def _on_sheet_render_error(self, _msg: str) -> None:
        self._sheet_overlay.stop()
        self.inline_spinner.stop()

    def _on_sheet_render_ready(self, payload: tuple) -> None:
        gen_id, sel_idx, front_pil, back_pil, thumbs_pil = payload
        if gen_id != self._render_generation or self._current_plan is None:
            return
        self._sheet_overlay.stop()
        self.inline_spinner.stop()
        self._cached_front_pil[sel_idx] = front_pil
        self._cached_back_pil[sel_idx] = back_pil

        # Populate thumbnails list
        self._updating_ui = True
        try:
            self.thumbs_list.clear()
            total = self._current_plan.page_count
            for i in range(total):
                slots_n = len(self._current_plan.pages[i].slots)
                item = QListWidgetItem(f"Аркуш {i + 1} ({slots_n} шт.)")
                if i < len(thumbs_pil):
                    item.setIcon(QIcon(QPixmap.fromImage(pil_to_qimage(thumbs_pil[i]))))
                self.thumbs_list.addItem(item)
            self.thumbs_list.setCurrentRow(sel_idx)
        finally:
            self._updating_ui = False

        self._display_current_sheet()

    def _display_current_sheet(self) -> None:
        if self._current_plan is None or self._project is None:
            return
        idx = self._selected_page_idx
        total = self._current_plan.page_count
        if idx >= total or idx not in self._cached_front_pil:
            return

        front_pil = self._cached_front_pil[idx]
        back_pil = self._cached_back_pil[idx]
        slots_n = len(self._current_plan.pages[idx].slots)
        self.page_indicator_lbl.setText(f"Аркуш {idx + 1} із {total}  ({slots_n} листівок)")

        ps = self._project.print_settings
        dim_lbl = (
            f"{self._current_plan.sheet_format.value} "
            f"{format_dimensions_short_mm(self._current_plan.sheet_width_mm, self._current_plan.sheet_height_mm, self._project.display_unit)}"
        )

        if self._view_side == "front":
            pix = QPixmap.fromImage(pil_to_qimage(front_pil))
            cap = f"Аркуш {idx + 1} із {total} — Лицьова сторона  •  {dim_lbl}"
        elif self._view_side == "back":
            pix = QPixmap.fromImage(pil_to_qimage(back_pil))
            cap = f"Аркуш {idx + 1} із {total} — Зворотна сторона ({ps.flip_mode.label_uk()})  •  {dim_lbl}"
        else:
            overlaid = _compose_registration_overlay(
                front_pil,
                back_pil,
                self._current_plan.sheet_width_mm,
                self._current_plan.sheet_height_mm,
                ps.flip_mode,
                ps.custom_mirror_x,
                ps.custom_mirror_y,
                back_opacity=self._overlay_opacity,
            )
            pix = QPixmap.fromImage(pil_to_qimage(overlaid))
            cap = f"Аркуш {idx + 1} із {total} — Перевірка суміщення (лицьова + перевернутий зворот)"

        self.sheet_canvas.set_sheet_image(pix, cap)

    def _set_view_side(self, side: str) -> None:
        self._view_side = side
        self.btn_side_front.setChecked(side == "front")
        self.btn_side_back.setChecked(side == "back")
        self.btn_side_overlay.setChecked(side == "overlay")
        self.overlay_slider.setVisible(side == "overlay")
        self._display_current_sheet()

    def _on_overlay_opacity_changed(self, val: int) -> None:
        self._overlay_opacity = val / 100.0
        if self._view_side == "overlay":
            self._display_current_sheet()

    def _set_sheet_zoom(self, z: float) -> None:
        self.sheet_canvas.set_zoom(z)
        self.sheet_zoom_lbl.setText(f"{self.sheet_canvas.zoom() * 100:.0f}%")

    def _on_thumb_selected(self, row: int) -> None:
        if self._updating_ui or row < 0 or self._current_plan is None:
            return
        if row >= self._current_plan.page_count:
            return
        self._selected_page_idx = row
        self._render_all_sheet_previews()
