"""Back Side Editor (Section 6): rich Ukrainian text editor, multi-images,
5 layout presets, free element positioning, layers panel, and back background."""

from __future__ import annotations

import copy
import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import IMAGE_FILE_FILTER
from core.canvas_renderer import CanvasRenderer, apply_back_layout_preset
from core.font_manager import get_font_manager
from core.image_processor import AssetStore, ImageLoadError
from core.models.postcard import (
    BackLayoutPreset,
    DesignElement,
    ElementType,
    HorizontalAlign,
    ImageFitMode,
    ImageProperties,
    PostcardProject,
    TextProperties,
    VerticalAlign,
)
from ui.dialogs.crop_dialog import ImageCropDialog
from ui.editors.postcard_canvas import PostcardCanvasWidget
from ui.widgets.loading_spinner import LoadingOverlay
from ui.widgets.quality_badge import QualityBadge
from ui.widgets.unit_spinbox import UnitSpinBox
from ui.workers import BackgroundTask


class BackEditorWidget(QWidget):
    """Complete back-side designer with Layers, Background, Layout Presets, Text & Image inspectors."""

    project_changed = Signal(str)
    status_info_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: PostcardProject | None = None
        self._asset_store: AssetStore | None = None
        self._renderer: CanvasRenderer | None = None
        self._updating_ui = False
        self._img_worker: BackgroundTask | None = None
        self._unit_spins: list[UnitSpinBox] = []
        self._build_ui()
        self._canvas_overlay = LoadingOverlay(self.canvas)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)

        # Left/Center column: Hint + Quick Toolbar + Canvas + Warnings Strip
        left = QVBoxLayout()
        left.setSpacing(8)

        hint = QFrame()
        hint.setObjectName("HintBanner")
        hl = QHBoxLayout(hint)
        hl.setContentsMargins(10, 6, 10, 6)
        lbl = QLabel(
            "Крок 2 (необов'язково): Оформіть зворотну сторону — додайте текст, логотип чи фото, "
            "оберіть готове розміщення або вільно пересувайте, масштабуйте та повертайте елементи мишкою."
        )
        lbl.setObjectName("HintLabel")
        lbl.setWordWrap(True)
        hl.addWidget(lbl)
        left.addWidget(hint)

        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.enable_back_chk = QCheckBox("Увімкнути зворотну сторону")
        self.enable_back_chk.setStyleSheet("font-weight: 600;")
        self.enable_back_chk.toggled.connect(self._on_enable_toggled)
        tb.addWidget(self.enable_back_chk)

        self.add_text_btn = QPushButton("+ Текст")
        self.add_text_btn.setProperty("primary", True)
        self.add_text_btn.clicked.connect(self._add_text_element)
        tb.addWidget(self.add_text_btn)

        self.add_img_btn = QPushButton("+ Зображення")
        self.add_img_btn.clicked.connect(self._add_image_element)
        tb.addWidget(self.add_img_btn)

        tb.addStretch(1)

        zoom_out = QPushButton("−")
        zoom_out.setFixedWidth(36)
        zoom_out.clicked.connect(lambda: self.canvas.zoom_out())
        self.zoom_lbl = QLabel("100%")
        self.zoom_lbl.setFixedWidth(48)
        self.zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_in = QPushButton("+")
        zoom_in.setFixedWidth(36)
        zoom_in.clicked.connect(lambda: self.canvas.zoom_in())
        zoom_fit = QPushButton("За розміром")
        zoom_fit.clicked.connect(lambda: self.canvas.zoom_fit())
        tb.addWidget(zoom_out)
        tb.addWidget(self.zoom_lbl)
        tb.addWidget(zoom_in)
        tb.addWidget(zoom_fit)
        left.addLayout(tb)

        self.canvas = PostcardCanvasWidget(mode="back")
        self.canvas.image_file_dropped.connect(self._add_image_async)
        self.canvas.element_selected.connect(self._on_canvas_element_selected)
        self.canvas.element_geometry_changed.connect(self._on_canvas_element_geometry_changed)
        self.canvas.element_action_requested.connect(self._handle_element_action)
        self.canvas.element_double_clicked.connect(self._on_element_double_clicked)
        self.canvas.view_zoom_changed.connect(lambda pct: self.zoom_lbl.setText(f"{pct:.0f}%"))
        left.addWidget(self.canvas, 1)

        # Diagnostics warning strip for text overflow / out of bounds
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setVisible(False)
        self.warn_lbl.setStyleSheet(
            "background: #FEF2F2; border: 1px solid #FECACA; color: #991B1B; "
            "border-radius: 6px; padding: 6px 10px; font-size: 8.8pt;"
        )
        left.addWidget(self.warn_lbl)

        root.addLayout(left, 1)

        # Right Scrollable Sidebar
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(395)
        sidebar = QWidget()
        sidebar.setMaximumWidth(376)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(2, 0, 6, 8)
        sb.setSpacing(10)

        # 1. Preset layout selector (Section 6.3)
        preset_grp = QGroupBox("Розміщення тексту та зображень")
        pg = QVBoxLayout(preset_grp)
        pg.setSpacing(6)
        self.preset_combo = QComboBox()
        for preset in BackLayoutPreset:
            self.preset_combo.addItem(preset.label_uk(), preset.value)
        self.preset_combo.currentIndexChanged.connect(self._on_layout_preset_changed)
        pg.addWidget(self.preset_combo)
        sb.addWidget(preset_grp)

        # 2. Layers Panel (Section 6.3)
        layers_grp = QGroupBox("Шари зворотної сторони")
        lg = QVBoxLayout(layers_grp)
        lg.setSpacing(6)
        self.layers_list = QListWidget()
        self.layers_list.setMaximumHeight(130)
        self.layers_list.currentRowChanged.connect(self._on_layer_row_changed)
        lg.addWidget(self.layers_list)

        l_btns = QHBoxLayout()
        l_btns.setSpacing(4)
        self.layer_up_btn = QPushButton("▲")
        self.layer_up_btn.setToolTip("Перемістити вперед")
        self.layer_up_btn.clicked.connect(lambda: self._act_selected("bring_forward"))
        self.layer_down_btn = QPushButton("▼")
        self.layer_down_btn.setToolTip("Перемістити назад")
        self.layer_down_btn.clicked.connect(lambda: self._act_selected("send_backward"))
        self.layer_dup_btn = QPushButton("Копія")
        self.layer_dup_btn.clicked.connect(lambda: self._act_selected("duplicate"))
        self.layer_lock_btn = QPushButton("Блок")
        self.layer_lock_btn.clicked.connect(lambda: self._act_selected("toggle_lock"))
        self.layer_del_btn = QPushButton("Вид.")
        self.layer_del_btn.setProperty("danger", True)
        self.layer_del_btn.clicked.connect(lambda: self._act_selected("delete"))
        for b in (
            self.layer_up_btn,
            self.layer_down_btn,
            self.layer_dup_btn,
            self.layer_lock_btn,
            self.layer_del_btn,
        ):
            l_btns.addWidget(b)
        lg.addLayout(l_btns)
        sb.addWidget(layers_grp)

        # 3. Active Element Inspector (Stacked: 0=None, 1=Text, 2=Image)
        self.inspector_stack = QStackedWidget()
        empty_page = QLabel(
            "Оберіть елемент на полотні або у списку шарів,\nщоб редагувати його властивості."
        )
        empty_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_page.setStyleSheet(
            "color: #64748B; background: #FFFFFF; border: 1px dashed #CBD5E1; "
            "border-radius: 8px; padding: 18px;"
        )
        self.inspector_stack.addWidget(empty_page)
        self.inspector_stack.addWidget(self._build_text_inspector())
        self.inspector_stack.addWidget(self._build_image_inspector())
        sb.addWidget(self.inspector_stack)

        # 4. Back Background Panel (Section 6.4)
        bg_grp = QGroupBox("Фон зворотної сторони")
        bg_l = QVBoxLayout(bg_grp)
        bg_l.setSpacing(6)
        row1 = QHBoxLayout()
        self.bg_color_btn = QPushButton("#FFFFFF")
        self.bg_color_btn.clicked.connect(self._pick_back_bg_color)
        white_btn = QPushButton("Білий фон")
        white_btn.clicked.connect(self._reset_back_bg_white)
        row1.addWidget(QLabel("Колір:"))
        row1.addWidget(self.bg_color_btn, 1)
        row1.addWidget(white_btn)
        bg_l.addLayout(row1)

        row2 = QHBoxLayout()
        self.bg_img_btn = QPushButton("Фонове фото...")
        self.bg_img_btn.clicked.connect(self._choose_back_bg_image)
        self.bg_img_crop_btn = QPushButton("Обрізати")
        self.bg_img_crop_btn.clicked.connect(self._crop_back_bg_image)
        self.bg_img_del_btn = QPushButton("Прибрати")
        self.bg_img_del_btn.clicked.connect(self._clear_back_bg_image)
        row2.addWidget(self.bg_img_btn, 1)
        row2.addWidget(self.bg_img_crop_btn)
        row2.addWidget(self.bg_img_del_btn)
        bg_l.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Режим фону:"))
        self.bg_fit_combo = QComboBox()
        self.bg_fit_combo.addItem("Заповнити (Fill)", ImageFitMode.FILL.value)
        self.bg_fit_combo.addItem("Вписати (Fit)", ImageFitMode.FIT.value)
        self.bg_fit_combo.addItem("Обрізана область", ImageFitMode.CUSTOM_CROP.value)
        self.bg_fit_combo.currentIndexChanged.connect(self._on_bg_fit_changed)
        row3.addWidget(self.bg_fit_combo, 1)
        bg_l.addLayout(row3)

        sb.addWidget(bg_grp)
        sb.addStretch(1)

        scroll.setWidget(sidebar)
        root.addWidget(scroll)

    def _build_text_inspector(self) -> QGroupBox:
        grp = QGroupBox("Властивості тексту")
        lay = QVBoxLayout(grp)
        lay.setSpacing(7)

        self.txt_edit = QPlainTextEdit()
        self.txt_edit.setMaximumHeight(92)
        self.txt_edit.setPlaceholderText("Введіть текст українською або іншою мовою...")
        self.txt_edit.textChanged.connect(self._on_text_content_changed)
        lay.addWidget(self.txt_edit)

        form = QFormLayout()
        form.setSpacing(6)

        self.font_combo = QComboBox()
        for fam in get_font_manager().available_families():
            self.font_combo.addItem(fam, fam)
        self.font_combo.currentIndexChanged.connect(self._on_text_prop_changed)
        form.addRow("Шрифт:", self.font_combo)

        size_style = QHBoxLayout()
        self.font_size_spin = QDoubleSpinBox()
        self.font_size_spin.setRange(5.0, 144.0)
        self.font_size_spin.setDecimals(1)
        self.font_size_spin.setSuffix(" pt")
        self.font_size_spin.valueChanged.connect(self._on_text_prop_changed)
        size_style.addWidget(self.font_size_spin, 1)

        self.bold_btn = QPushButton("Ж")
        self.bold_btn.setCheckable(True)
        self.bold_btn.setFixedWidth(30)
        self.bold_btn.setToolTip("Напівжирний")
        self.bold_btn.setStyleSheet("font-weight: bold;")
        self.bold_btn.toggled.connect(self._on_text_prop_changed)

        self.italic_btn = QPushButton("К")
        self.italic_btn.setCheckable(True)
        self.italic_btn.setFixedWidth(30)
        self.italic_btn.setToolTip("Курсив")
        self.italic_btn.setStyleSheet("font-style: italic;")
        self.italic_btn.toggled.connect(self._on_text_prop_changed)

        self.underline_btn = QPushButton("П")
        self.underline_btn.setCheckable(True)
        self.underline_btn.setFixedWidth(30)
        self.underline_btn.setToolTip("Підкреслення")
        self.underline_btn.setStyleSheet("text-decoration: underline;")
        self.underline_btn.toggled.connect(self._on_text_prop_changed)

        self.txt_color_btn = QPushButton("Колір")
        self.txt_color_btn.setFixedWidth(62)
        self.txt_color_btn.clicked.connect(self._pick_text_color)

        for w in (self.bold_btn, self.italic_btn, self.underline_btn, self.txt_color_btn):
            size_style.addWidget(w)
        form.addRow("Розмір:", size_style)

        # Horizontal & Vertical Alignment
        align_row = QHBoxLayout()
        self.h_align_combo = QComboBox()
        self.h_align_combo.addItem("Ліворуч", HorizontalAlign.LEFT.value)
        self.h_align_combo.addItem("По центру", HorizontalAlign.CENTER.value)
        self.h_align_combo.addItem("Праворуч", HorizontalAlign.RIGHT.value)
        self.h_align_combo.currentIndexChanged.connect(self._on_text_prop_changed)

        self.v_align_combo = QComboBox()
        self.v_align_combo.addItem("Зверху", VerticalAlign.TOP.value)
        self.v_align_combo.addItem("Посередині", VerticalAlign.MIDDLE.value)
        self.v_align_combo.addItem("Знизу", VerticalAlign.BOTTOM.value)
        self.v_align_combo.currentIndexChanged.connect(self._on_text_prop_changed)

        align_row.addWidget(self.h_align_combo)
        align_row.addWidget(self.v_align_combo)
        form.addRow("Вирівн.:", align_row)

        # Line & Letter spacing
        sp_row = QHBoxLayout()
        self.line_sp_spin = QDoubleSpinBox()
        self.line_sp_spin.setRange(0.7, 3.0)
        self.line_sp_spin.setSingleStep(0.05)
        self.line_sp_spin.setDecimals(2)
        self.line_sp_spin.setPrefix("Ряд: ")
        self.line_sp_spin.valueChanged.connect(self._on_text_prop_changed)

        self.char_sp_spin = QDoubleSpinBox()
        self.char_sp_spin.setRange(-2.0, 20.0)
        self.char_sp_spin.setSingleStep(0.2)
        self.char_sp_spin.setDecimals(1)
        self.char_sp_spin.setSuffix(" pt")
        self.char_sp_spin.setPrefix("Симв: ")
        self.char_sp_spin.valueChanged.connect(self._on_text_prop_changed)

        sp_row.addWidget(self.line_sp_spin)
        sp_row.addWidget(self.char_sp_spin)
        form.addRow("Інтервал:", sp_row)

        self.word_wrap_chk = QCheckBox("Автоматичний перенос рядків")
        self.word_wrap_chk.toggled.connect(self._on_text_prop_changed)
        form.addRow("", self.word_wrap_chk)

        # Box Geometry (X, Y, W, H, Rotation) in active physical unit
        geom_grid = QGridLayout()
        geom_grid.setSpacing(4)
        self.txt_x_spin = self._unit_spin(-200, 400)
        self.txt_y_spin = self._unit_spin(-200, 400)
        self.txt_w_spin = self._unit_spin(5, 300)
        self.txt_h_spin = self._unit_spin(5, 300)
        self.txt_rot_spin = self._deg_spin()
        for sp in (self.txt_x_spin, self.txt_y_spin, self.txt_w_spin, self.txt_h_spin):
            sp.mm_value_changed.connect(self._on_text_geom_changed)
        self.txt_rot_spin.valueChanged.connect(self._on_text_geom_changed)
        geom_grid.addWidget(QLabel("X:"), 0, 0)
        geom_grid.addWidget(self.txt_x_spin, 0, 1)
        geom_grid.addWidget(QLabel("Y:"), 0, 2)
        geom_grid.addWidget(self.txt_y_spin, 0, 3)
        geom_grid.addWidget(QLabel("Ш:"), 1, 0)
        geom_grid.addWidget(self.txt_w_spin, 1, 1)
        geom_grid.addWidget(QLabel("В:"), 1, 2)
        geom_grid.addWidget(self.txt_h_spin, 1, 3)
        geom_grid.addWidget(QLabel("Поворот:"), 2, 0, 1, 2)
        geom_grid.addWidget(self.txt_rot_spin, 2, 2, 1, 2)
        form.addRow("Блок:", geom_grid)

        # Inner Paddings (T, B, L, R) in active physical unit
        pad_grid = QGridLayout()
        pad_grid.setSpacing(4)
        self.pad_t = self._unit_spin(0, 50, step_mm=0.5)
        self.pad_b = self._unit_spin(0, 50, step_mm=0.5)
        self.pad_l = self._unit_spin(0, 50, step_mm=0.5)
        self.pad_r = self._unit_spin(0, 50, step_mm=0.5)
        for sp in (self.pad_t, self.pad_b, self.pad_l, self.pad_r):
            sp.mm_value_changed.connect(self._on_text_prop_changed)
        pad_grid.addWidget(QLabel("Верх:"), 0, 0)
        pad_grid.addWidget(self.pad_t, 0, 1)
        pad_grid.addWidget(QLabel("Низ:"), 0, 2)
        pad_grid.addWidget(self.pad_b, 0, 3)
        pad_grid.addWidget(QLabel("Ліво:"), 1, 0)
        pad_grid.addWidget(self.pad_l, 1, 1)
        pad_grid.addWidget(QLabel("Право:"), 1, 2)
        pad_grid.addWidget(self.pad_r, 1, 3)
        form.addRow("Відступи:", pad_grid)

        lay.addLayout(form)
        return grp

    def _build_image_inspector(self) -> QGroupBox:
        grp = QGroupBox("Властивості зображення")
        lay = QVBoxLayout(grp)
        lay.setSpacing(7)

        self.el_img_name = QLabel("—")
        self.el_img_name.setWordWrap(True)
        self.el_img_name.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.el_img_name)

        self.el_img_quality = QualityBadge()
        lay.addWidget(self.el_img_quality)

        btns = QHBoxLayout()
        rep_btn = QPushButton("Замінити фото...")
        rep_btn.clicked.connect(self._replace_selected_image)
        crop_btn = QPushButton("Обрізати...")
        crop_btn.clicked.connect(self._crop_selected_image)
        btns.addWidget(rep_btn)
        btns.addWidget(crop_btn)
        lay.addLayout(btns)

        form = QFormLayout()
        form.setSpacing(6)

        geom = QGridLayout()
        geom.setSpacing(4)
        self.img_x_spin = self._unit_spin(-200, 400)
        self.img_y_spin = self._unit_spin(-200, 400)
        self.img_w_spin = self._unit_spin(5, 300)
        self.img_h_spin = self._unit_spin(5, 300)
        self.img_rot_spin = self._deg_spin()
        for sp in (self.img_x_spin, self.img_y_spin, self.img_w_spin, self.img_h_spin):
            sp.mm_value_changed.connect(self._on_img_geom_changed)
        self.img_rot_spin.valueChanged.connect(self._on_img_geom_changed)
        geom.addWidget(QLabel("X:"), 0, 0)
        geom.addWidget(self.img_x_spin, 0, 1)
        geom.addWidget(QLabel("Y:"), 0, 2)
        geom.addWidget(self.img_y_spin, 0, 3)
        geom.addWidget(QLabel("Ш:"), 1, 0)
        geom.addWidget(self.img_w_spin, 1, 1)
        geom.addWidget(QLabel("В:"), 1, 2)
        geom.addWidget(self.img_h_spin, 1, 3)
        geom.addWidget(QLabel("Поворот:"), 2, 0, 1, 2)
        geom.addWidget(self.img_rot_spin, 2, 2, 1, 2)
        form.addRow("Позиція:", geom)

        self.img_keep_aspect = QCheckBox("Зберігати пропорції")
        self.img_keep_aspect.toggled.connect(self._on_img_prop_changed)
        form.addRow("", self.img_keep_aspect)

        self.img_fit_combo = QComboBox()
        for m in ImageFitMode:
            self.img_fit_combo.addItem(m.label_uk(), m.value)
        self.img_fit_combo.currentIndexChanged.connect(self._on_img_prop_changed)
        form.addRow("Режим:", self.img_fit_combo)

        self.img_scale_spin = QDoubleSpinBox()
        self.img_scale_spin.setRange(0.2, 4.0)
        self.img_scale_spin.setSingleStep(0.05)
        self.img_scale_spin.setDecimals(2)
        self.img_scale_spin.setSuffix(" ×")
        self.img_scale_spin.valueChanged.connect(self._on_img_prop_changed)
        form.addRow("Масштаб:", self.img_scale_spin)

        self.img_pad_spin = self._unit_spin(0, 40, step_mm=0.5)
        self.img_pad_spin.mm_value_changed.connect(self._on_img_prop_changed)
        form.addRow("Відступ:", self.img_pad_spin)

        al_row = QHBoxLayout()
        self.img_ha_combo = QComboBox()
        self.img_ha_combo.addItem("Ліворуч", HorizontalAlign.LEFT.value)
        self.img_ha_combo.addItem("Центр", HorizontalAlign.CENTER.value)
        self.img_ha_combo.addItem("Праворуч", HorizontalAlign.RIGHT.value)
        self.img_ha_combo.currentIndexChanged.connect(self._on_img_prop_changed)
        self.img_va_combo = QComboBox()
        self.img_va_combo.addItem("Зверху", VerticalAlign.TOP.value)
        self.img_va_combo.addItem("Центр", VerticalAlign.MIDDLE.value)
        self.img_va_combo.addItem("Знизу", VerticalAlign.BOTTOM.value)
        self.img_va_combo.currentIndexChanged.connect(self._on_img_prop_changed)
        al_row.addWidget(self.img_ha_combo)
        al_row.addWidget(self.img_va_combo)
        form.addRow("Вирівн.:", al_row)

        lay.addLayout(form)
        return grp

    def _unit_spin(self, lo: float, hi: float, step_mm: float = 1.0) -> UnitSpinBox:
        sp = UnitSpinBox(lo, hi, max(lo, 0.0), unit="mm", step_mm=step_mm)
        self._unit_spins.append(sp)
        return sp

    @staticmethod
    def _deg_spin() -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(-360.0, 360.0)
        sp.setDecimals(1)
        sp.setSingleStep(5.0)
        sp.setSuffix("°")
        sp.setKeyboardTracking(False)
        return sp

    def bind(
        self, project: PostcardProject, asset_store: AssetStore, renderer: CanvasRenderer
    ) -> None:
        self._project = project
        self._asset_store = asset_store
        self._renderer = renderer
        self.canvas.bind(project, renderer)
        self.sync_from_project()

    def _selected_element(self) -> DesignElement | None:
        if self._project is None:
            return None
        eid = self.canvas.selected_element_id()
        return self._project.back_side.get_element(eid) if eid else None

    def sync_from_project(self) -> None:
        if self._project is None:
            return
        self._updating_ui = True
        try:
            back = self._project.back_side
            for sp in self._unit_spins:
                sp.set_unit(self._project.display_unit)
            self.enable_back_chk.setChecked(back.enabled)

            p_idx = self.preset_combo.findData(back.layout_preset.value)
            if p_idx >= 0:
                self.preset_combo.setCurrentIndex(p_idx)

            # Background controls
            bg_c = back.background.color
            self.bg_color_btn.setText(bg_c.upper())
            self.bg_color_btn.setStyleSheet(
                f"background-color: {bg_c}; color: {'#0F172A' if QColor(bg_c).lightness() > 140 else '#FFFFFF'}; "
                "border: 1px solid #94A3B8; border-radius: 5px; font-weight: 600;"
            )
            self.bg_img_crop_btn.setEnabled(bool(back.background.image_asset_id))
            self.bg_img_del_btn.setEnabled(bool(back.background.image_asset_id))
            bf_idx = self.bg_fit_combo.findData(back.background.fit_mode.value)
            if bf_idx >= 0:
                self.bg_fit_combo.setCurrentIndex(bf_idx)

            # Populate Layers list (topmost z-index first!)
            cur_sel_id = self.canvas.selected_element_id()
            self.layers_list.clear()
            sorted_top = list(reversed(back.sorted_elements()))
            sel_row = -1
            for row, el in enumerate(sorted_top):
                icon = "[T]" if el.element_type == ElementType.TEXT else "[IMG]"
                lock_mark = " (блок)" if el.locked else ""
                item = QListWidgetItem(f"{icon}  {el.name}{lock_mark}")
                item.setData(Qt.ItemDataRole.UserRole, el.element_id)
                self.layers_list.addItem(item)
                if el.element_id == cur_sel_id:
                    sel_row = row

            if sel_row >= 0:
                self.layers_list.setCurrentRow(sel_row)
            else:
                self.canvas.set_selected_element(None, emit=False)

            self.canvas.refresh_render()
            self._sync_inspector()
            self._sync_warnings()
        finally:
            self._updating_ui = False

    def _sync_inspector(self) -> None:
        el = self._selected_element()
        has_sel = el is not None
        for b in (
            self.layer_up_btn,
            self.layer_down_btn,
            self.layer_dup_btn,
            self.layer_lock_btn,
            self.layer_del_btn,
        ):
            b.setEnabled(has_sel)

        if el is None:
            self.inspector_stack.setCurrentIndex(0)
            return

        self.layer_lock_btn.setText("Розбл." if el.locked else "Блок")
        self.layer_del_btn.setEnabled(not el.locked)

        if el.element_type == ElementType.TEXT:
            self.inspector_stack.setCurrentIndex(1)
            tp = el.text_props()
            if self.txt_edit.toPlainText() != tp.text:
                self.txt_edit.setPlainText(tp.text)
            fi = self.font_combo.findData(tp.font_family)
            if fi >= 0:
                self.font_combo.setCurrentIndex(fi)
            self.font_size_spin.setValue(tp.font_size_pt)
            self.bold_btn.setChecked(tp.bold)
            self.italic_btn.setChecked(tp.italic)
            self.underline_btn.setChecked(tp.underline)
            self.txt_color_btn.setStyleSheet(
                f"background-color: {tp.color}; color: {'#0F172A' if QColor(tp.color).lightness() > 140 else '#FFFFFF'}; "
                "border: 1px solid #94A3B8; border-radius: 5px;"
            )
            self.h_align_combo.setCurrentIndex(max(0, self.h_align_combo.findData(tp.horizontal_align.value)))
            self.v_align_combo.setCurrentIndex(max(0, self.v_align_combo.findData(tp.vertical_align.value)))
            self.line_sp_spin.setValue(tp.line_spacing)
            self.char_sp_spin.setValue(tp.letter_spacing_pt)
            self.word_wrap_chk.setChecked(tp.word_wrap)
            self.txt_x_spin.set_value_mm(el.position_x)
            self.txt_y_spin.set_value_mm(el.position_y)
            self.txt_w_spin.set_value_mm(el.width)
            self.txt_h_spin.set_value_mm(el.height)
            self.txt_rot_spin.setValue(el.rotation)
            self.pad_t.set_value_mm(tp.padding_top_mm)
            self.pad_b.set_value_mm(tp.padding_bottom_mm)
            self.pad_l.set_value_mm(tp.padding_left_mm)
            self.pad_r.set_value_mm(tp.padding_right_mm)
        else:
            self.inspector_stack.setCurrentIndex(2)
            ip = el.image_props()
            self.el_img_name.setText(ip.source_name or el.name)
            self.img_x_spin.set_value_mm(el.position_x)
            self.img_y_spin.set_value_mm(el.position_y)
            self.img_w_spin.set_value_mm(el.width)
            self.img_h_spin.set_value_mm(el.height)
            self.img_rot_spin.setValue(el.rotation)
            self.img_keep_aspect.setChecked(ip.keep_aspect_ratio)
            self.img_fit_combo.setCurrentIndex(max(0, self.img_fit_combo.findData(ip.fit_mode.value)))
            self.img_scale_spin.setValue(ip.scale)
            self.img_pad_spin.set_value_mm(ip.padding_mm)
            self.img_ha_combo.setCurrentIndex(max(0, self.img_ha_combo.findData(ip.horizontal_align.value)))
            self.img_va_combo.setCurrentIndex(max(0, self.img_va_combo.findData(ip.vertical_align.value)))
            diag = self.canvas.diagnostics()
            if diag and el.element_id in diag.image_placements:
                self.el_img_quality.set_assessment(diag.image_placements[el.element_id].quality)
            else:
                self.el_img_quality.set_empty("Зображення відсутнє")

    def _sync_warnings(self) -> None:
        diag = self.canvas.diagnostics()
        if diag and diag.warnings:
            msgs = "\n".join(f"• {w.message_uk}" for w in diag.warnings)
            self.warn_lbl.setText(msgs)
            self.warn_lbl.setVisible(True)
        else:
            self.warn_lbl.setVisible(False)

    # ------------------------------------------------------------------
    # Actions & Handlers
    # ------------------------------------------------------------------
    def _on_enable_toggled(self, checked: bool) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.back_side.enabled = checked
        self.sync_from_project()
        self.project_changed.emit("Увімкнення/вимкнення звороту")

    def _add_text_element(self) -> None:
        if self._project is None:
            return
        self._project.back_side.enabled = True
        w = self._project.postcard_width_mm
        h = self._project.postcard_height_mm
        count = sum(1 for e in self._project.back_side.elements if e.element_type == ElementType.TEXT) + 1
        el = DesignElement.create_text(
            x_mm=round(w * 0.1, 1),
            y_mm=round(h * 0.12, 1),
            width_mm=round(w * 0.8, 1),
            height_mm=round(h * 0.35, 1),
            props=TextProperties(
                text="Вітаємо!\nВаш текст на звороті листівки",
                font_family=get_font_manager().default_family,
                font_size_pt=12.0,
            ),
            z_index=self._project.back_side.next_z_index(),
            name=f"Текст {count}",
        )
        self._project.back_side.elements.append(el)
        if self._project.back_side.layout_preset != BackLayoutPreset.FREE:
            apply_back_layout_preset(self._project, self._project.back_side.layout_preset)
        self.canvas.set_selected_element(el.element_id, emit=False)
        self.sync_from_project()
        self.project_changed.emit("Додавання тексту на зворот")

    def _add_image_element(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Оберіть зображення для зворотної сторони", "", IMAGE_FILE_FILTER
        )
        if path:
            self._add_image_async(path)

    def _add_image_async(self, path: str) -> None:
        if self._project is None or self._asset_store is None:
            return
        self._canvas_overlay.start("Завантаження зображення...")
        worker = BackgroundTask(self._asset_store.import_file, path, parent=self)
        worker.result_ready.connect(self._on_back_image_imported)
        worker.error_occurred.connect(self._on_back_image_error)
        self._img_worker = worker
        worker.start()

    def _on_back_image_error(self, msg: str) -> None:
        self._canvas_overlay.stop()
        QMessageBox.warning(self, "Помилка зображення", msg)

    def _on_back_image_imported(self, meta) -> None:
        self._canvas_overlay.stop()
        if self._project is None:
            return
        self._project.back_side.enabled = True
        cw = self._project.postcard_width_mm
        ch = self._project.postcard_height_mm
        aspect = meta.width_px / max(1, meta.height_px)
        ew = min(cw * 0.65, ch * 0.45 * aspect)
        eh = ew / max(0.1, aspect)
        if eh > ch * 0.5:
            eh = ch * 0.5
            ew = eh * aspect
        count = sum(1 for e in self._project.back_side.elements if e.element_type == ElementType.IMAGE) + 1
        el = DesignElement.create_image(
            x_mm=round((cw - ew) / 2.0, 1),
            y_mm=round((ch - eh) / 2.0, 1),
            width_mm=round(max(10.0, ew), 1),
            height_mm=round(max(10.0, eh), 1),
            props=ImageProperties(asset_id=meta.asset_id, source_name=meta.source_name),
            z_index=self._project.back_side.next_z_index(),
            name=f"Зображення {count}",
        )
        self._project.back_side.elements.append(el)
        if self._project.back_side.layout_preset != BackLayoutPreset.FREE:
            apply_back_layout_preset(self._project, self._project.back_side.layout_preset)
        self.canvas.set_selected_element(el.element_id, emit=False)
        self.sync_from_project()
        self.project_changed.emit("Додавання зображення на зворот")

    def _add_image_from_path(self, path: str) -> None:
        if self._project is None or self._asset_store is None:
            return
        try:
            meta = self._asset_store.import_file(path)
        except ImageLoadError as exc:
            QMessageBox.warning(self, "Помилка зображення", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Помилка", str(exc))
            return

        self._project.back_side.enabled = True
        cw = self._project.postcard_width_mm
        ch = self._project.postcard_height_mm
        aspect = meta.width_px / max(1, meta.height_px)
        ew = min(cw * 0.65, ch * 0.45 * aspect)
        eh = ew / max(0.1, aspect)
        if eh > ch * 0.5:
            eh = ch * 0.5
            ew = eh * aspect
        count = sum(1 for e in self._project.back_side.elements if e.element_type == ElementType.IMAGE) + 1
        el = DesignElement.create_image(
            x_mm=round((cw - ew) / 2.0, 1),
            y_mm=round((ch - eh) / 2.0, 1),
            width_mm=round(max(10.0, ew), 1),
            height_mm=round(max(10.0, eh), 1),
            props=ImageProperties(asset_id=meta.asset_id, source_name=meta.source_name),
            z_index=self._project.back_side.next_z_index(),
            name=f"Зображення {count}",
        )
        self._project.back_side.elements.append(el)
        if self._project.back_side.layout_preset != BackLayoutPreset.FREE:
            apply_back_layout_preset(self._project, self._project.back_side.layout_preset)
        self.canvas.set_selected_element(el.element_id, emit=False)
        self.sync_from_project()
        self.project_changed.emit("Додавання зображення на зворот")

    def _on_layout_preset_changed(self, idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        preset = BackLayoutPreset(self.preset_combo.itemData(idx))
        self._project.back_side.enabled = True
        apply_back_layout_preset(self._project, preset)
        self.sync_from_project()
        self.project_changed.emit(f"Макет звороту: {preset.label_uk()}")

    def _on_layer_row_changed(self, row: int) -> None:
        if self._updating_ui:
            return
        item = self.layers_list.item(row)
        eid = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.canvas.set_selected_element(eid, emit=False)
        self._updating_ui = True
        try:
            self._sync_inspector()
        finally:
            self._updating_ui = False

    def _on_canvas_element_selected(self, element_id) -> None:
        self._updating_ui = True
        try:
            for i in range(self.layers_list.count()):
                if self.layers_list.item(i).data(Qt.ItemDataRole.UserRole) == element_id:
                    self.layers_list.setCurrentRow(i)
                    break
            else:
                self.layers_list.clearSelection()
            self._sync_inspector()
        finally:
            self._updating_ui = False

    def _on_canvas_element_geometry_changed(self, element_id: str, commit: bool) -> None:
        self._updating_ui = True
        try:
            if self._project:
                p_idx = self.preset_combo.findData(self._project.back_side.layout_preset.value)
                if p_idx >= 0:
                    self.preset_combo.setCurrentIndex(p_idx)
            self._sync_inspector()
            self._sync_warnings()
        finally:
            self._updating_ui = False
        if commit:
            self.project_changed.emit("Зміна позиції/розміру елемента")
        else:
            self.status_info_changed.emit()

    def _on_element_double_clicked(self, element_id: str) -> None:
        el = self._selected_element()
        if el and el.element_type == ElementType.TEXT:
            self.txt_edit.setFocus()
            self.txt_edit.selectAll()

    def _act_selected(self, action: str) -> None:
        eid = self.canvas.selected_element_id()
        if eid:
            self._handle_element_action(action, eid)

    def _handle_element_action(self, action: str, element_id: str) -> None:
        if self._project is None:
            return
        back = self._project.back_side
        el = back.get_element(element_id)
        if el is None:
            return

        if action == "crop_image":
            self.canvas.set_selected_element(element_id, emit=False)
            self._crop_selected_image()
            return

        if action == "toggle_lock":
            el.locked = not el.locked
            self.sync_from_project()
            self.project_changed.emit("Блокування елемента")
            return

        if action == "delete":
            if el.locked:
                return
            back.elements = [e for e in back.elements if e.element_id != element_id]
            back.normalize_z_indices()
            self.canvas.set_selected_element(None, emit=False)
            self.sync_from_project()
            self.project_changed.emit("Видалення елемента")
            return

        if action == "duplicate":
            dup = copy.deepcopy(el)
            dup.element_id = f"el_{uuid.uuid4().hex[:10]}"
            dup.name = f"{el.name} (копія)"
            dup.position_x = round(el.position_x + 4.0, 2)
            dup.position_y = round(el.position_y + 4.0, 2)
            dup.locked = False
            dup.z_index = back.next_z_index()
            back.elements.append(dup)
            back.layout_preset = BackLayoutPreset.FREE
            self.canvas.set_selected_element(dup.element_id, emit=False)
            self.sync_from_project()
            self.project_changed.emit("Дублювання елемента")
            return

        if action in ("bring_forward", "send_backward"):
            ordered = back.sorted_elements()
            idx = next((i for i, e in enumerate(ordered) if e.element_id == element_id), -1)
            if idx < 0:
                return
            if action == "bring_forward" and idx < len(ordered) - 1:
                ordered[idx], ordered[idx + 1] = ordered[idx + 1], ordered[idx]
            elif action == "send_backward" and idx > 0:
                ordered[idx], ordered[idx - 1] = ordered[idx - 1], ordered[idx]
            for i, e in enumerate(ordered):
                e.z_index = i
            self.sync_from_project()
            self.project_changed.emit("Зміна порядку шарів")
            return

        if action == "center_h" and not el.locked:
            el.position_x = round((self._project.postcard_width_mm - el.width) / 2.0, 2)
            back.layout_preset = BackLayoutPreset.FREE
            self.sync_from_project()
            self.project_changed.emit("Центрування по горизонталі")
        elif action == "center_v" and not el.locked:
            el.position_y = round((self._project.postcard_height_mm - el.height) / 2.0, 2)
            back.layout_preset = BackLayoutPreset.FREE
            self.sync_from_project()
            self.project_changed.emit("Центрування по вертикалі")

    def _on_text_content_changed(self) -> None:
        if self._updating_ui:
            return
        el = self._selected_element()
        if el is None or el.element_type != ElementType.TEXT:
            return
        tp = el.text_props()
        tp.text = self.txt_edit.toPlainText()
        el.set_text_props(tp)
        self.canvas.refresh_render()
        self._sync_warnings()
        self.project_changed.emit("Редагування тексту")

    def _on_text_prop_changed(self, *_args) -> None:
        if self._updating_ui:
            return
        el = self._selected_element()
        if el is None or el.element_type != ElementType.TEXT:
            return
        tp = el.text_props()
        tp.font_family = self.font_combo.currentData() or tp.font_family
        tp.font_size_pt = self.font_size_spin.value()
        tp.bold = self.bold_btn.isChecked()
        tp.italic = self.italic_btn.isChecked()
        tp.underline = self.underline_btn.isChecked()
        tp.horizontal_align = HorizontalAlign(self.h_align_combo.currentData())
        tp.vertical_align = VerticalAlign(self.v_align_combo.currentData())
        tp.line_spacing = self.line_sp_spin.value()
        tp.letter_spacing_pt = self.char_sp_spin.value()
        tp.word_wrap = self.word_wrap_chk.isChecked()
        tp.padding_top_mm = self.pad_t.value_mm()
        tp.padding_bottom_mm = self.pad_b.value_mm()
        tp.padding_left_mm = self.pad_l.value_mm()
        tp.padding_right_mm = self.pad_r.value_mm()
        el.set_text_props(tp)
        self.canvas.refresh_render()
        self._sync_warnings()
        self.project_changed.emit("Форматування тексту")

    def _on_text_geom_changed(self, *_args) -> None:
        if self._updating_ui or self._project is None:
            return
        el = self._selected_element()
        if el is None or el.element_type != ElementType.TEXT or el.locked:
            return
        el.position_x = self.txt_x_spin.value_mm()
        el.position_y = self.txt_y_spin.value_mm()
        el.width = self.txt_w_spin.value_mm()
        el.height = self.txt_h_spin.value_mm()
        el.rotation = self.txt_rot_spin.value()
        self._project.back_side.layout_preset = BackLayoutPreset.FREE
        self.canvas.refresh_render()
        self._sync_warnings()
        self.project_changed.emit("Геометрія текстового блока")

    def _pick_text_color(self) -> None:
        el = self._selected_element()
        if el is None or el.element_type != ElementType.TEXT:
            return
        tp = el.text_props()
        c = QColorDialog.getColor(QColor(tp.color), self, "Оберіть колір тексту")
        if c.isValid():
            tp.color = c.name()
            el.set_text_props(tp)
            self.sync_from_project()
            self.project_changed.emit("Зміна кольору тексту")

    def _on_img_geom_changed(self, *_args) -> None:
        if self._updating_ui or self._project is None:
            return
        el = self._selected_element()
        if el is None or el.element_type != ElementType.IMAGE or el.locked:
            return
        el.position_x = self.img_x_spin.value_mm()
        el.position_y = self.img_y_spin.value_mm()
        el.width = self.img_w_spin.value_mm()
        el.height = self.img_h_spin.value_mm()
        el.rotation = self.img_rot_spin.value()
        self._project.back_side.layout_preset = BackLayoutPreset.FREE
        self.canvas.refresh_render()
        self._updating_ui = True
        try:
            self._sync_inspector()
            self._sync_warnings()
        finally:
            self._updating_ui = False
        self.project_changed.emit("Геометрія зображення")

    def _on_img_prop_changed(self, *_args) -> None:
        if self._updating_ui:
            return
        el = self._selected_element()
        if el is None or el.element_type != ElementType.IMAGE:
            return
        ip = el.image_props()
        ip.keep_aspect_ratio = self.img_keep_aspect.isChecked()
        ip.fit_mode = ImageFitMode(self.img_fit_combo.currentData())
        ip.scale = self.img_scale_spin.value()
        ip.padding_mm = self.img_pad_spin.value_mm()
        ip.horizontal_align = HorizontalAlign(self.img_ha_combo.currentData())
        ip.vertical_align = VerticalAlign(self.img_va_combo.currentData())
        el.set_image_props(ip)
        self.canvas.refresh_render()
        self._updating_ui = True
        try:
            self._sync_inspector()
            self._sync_warnings()
        finally:
            self._updating_ui = False
        self.project_changed.emit("Налаштування зображення звороту")

    def _replace_selected_image(self) -> None:
        el = self._selected_element()
        if el is None or el.element_type != ElementType.IMAGE or self._asset_store is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Замінити зображення", "", IMAGE_FILE_FILTER)
        if not path:
            return
        try:
            meta = self._asset_store.import_file(path)
        except ImageLoadError as exc:
            QMessageBox.warning(self, "Помилка", str(exc))
            return
        ip = el.image_props()
        ip.asset_id = meta.asset_id
        ip.source_name = meta.source_name
        el.set_image_props(ip)
        self.sync_from_project()
        self.project_changed.emit("Заміна зображення на звороті")

    def _crop_selected_image(self) -> None:
        el = self._selected_element()
        if el is None or el.element_type != ElementType.IMAGE or self._asset_store is None:
            return
        ip = el.image_props()
        if not ip.asset_id:
            return
        img = self._asset_store.get_preview_image(ip.asset_id, max_side_px=1400)
        meta = self._asset_store.get_metadata(ip.asset_id)
        if img is None or meta is None:
            return
        dlg = ImageCropDialog(
            preview_img=img,
            orig_width_px=meta.width_px,
            orig_height_px=meta.height_px,
            initial=ip.crop_rect,
            target_width_mm=el.width,
            target_height_mm=el.height,
            allow_adjust_box_option=True,
            title=f"Обрізання зображення — {el.name}",
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            crop = dlg.result_crop()
            ip.fit_mode = ImageFitMode.CUSTOM_CROP
            ip.crop_rect = crop
            ip.scale = 1.0
            el.set_image_props(ip)
            if dlg.should_adjust_element_box() and not el.locked:
                # Adjust element box aspect ratio to match cropped pixels while keeping center
                cw_px = max(1.0, crop.w * meta.width_px)
                ch_px = max(1.0, crop.h * meta.height_px)
                new_aspect = cw_px / ch_px
                cx = el.position_x + el.width / 2.0
                cy = el.position_y + el.height / 2.0
                if el.width / max(1.0, el.height) >= new_aspect:
                    new_h = el.height
                    new_w = max(5.0, new_h * new_aspect)
                else:
                    new_w = el.width
                    new_h = max(5.0, new_w / new_aspect)
                el.width = round(new_w, 2)
                el.height = round(new_h, 2)
                el.position_x = round(cx - el.width / 2.0, 2)
                el.position_y = round(cy - el.height / 2.0, 2)
            self.sync_from_project()
            self.project_changed.emit("Обрізання зображення звороту")

    def _crop_back_bg_image(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        bg = self._project.back_side.background
        if not bg.image_asset_id:
            return
        img = self._asset_store.get_preview_image(bg.image_asset_id, max_side_px=1400)
        meta = self._asset_store.get_metadata(bg.image_asset_id)
        if img is None or meta is None:
            return
        dlg = ImageCropDialog(
            preview_img=img,
            orig_width_px=meta.width_px,
            orig_height_px=meta.height_px,
            initial=bg.crop_rect,
            target_width_mm=self._project.postcard_width_mm,
            target_height_mm=self._project.postcard_height_mm,
            allow_adjust_box_option=False,
            title="Обрізання фонового зображення звороту",
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            bg.crop_rect = dlg.result_crop()
            bg.fit_mode = ImageFitMode.CUSTOM_CROP
            self.sync_from_project()
            self.project_changed.emit("Обрізання фонового зображення")

    # Background actions
    def _pick_back_bg_color(self) -> None:
        if self._project is None:
            return
        c = QColorDialog.getColor(QColor(self._project.back_side.background.color), self, "Колір фону звороту")
        if c.isValid():
            self._project.back_side.enabled = True
            self._project.back_side.background.color = c.name()
            self.sync_from_project()
            self.project_changed.emit("Колір фону звороту")

    def _reset_back_bg_white(self) -> None:
        if self._project is None:
            return
        self._project.back_side.background.color = "#FFFFFF"
        self.sync_from_project()
        self.project_changed.emit("Білий фон звороту")

    def _choose_back_bg_image(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Фонове зображення звороту", "", IMAGE_FILE_FILTER)
        if not path:
            return
        try:
            meta = self._asset_store.import_file(path)
        except ImageLoadError as exc:
            QMessageBox.warning(self, "Помилка", str(exc))
            return
        self._project.back_side.enabled = True
        self._project.back_side.background.image_asset_id = meta.asset_id
        self._project.back_side.background.image_source_name = meta.source_name
        from core.models.postcard import CropRect
        self._project.back_side.background.crop_rect = CropRect()
        if self._project.back_side.background.fit_mode == ImageFitMode.CUSTOM_CROP:
            self._project.back_side.background.fit_mode = ImageFitMode.FILL
        self.sync_from_project()
        self.project_changed.emit("Фонове зображення звороту")

    def _clear_back_bg_image(self) -> None:
        if self._project is None:
            return
        from core.models.postcard import CropRect
        self._project.back_side.background.image_asset_id = None
        self._project.back_side.background.image_source_name = ""
        self._project.back_side.background.crop_rect = CropRect()
        if self._project.back_side.background.fit_mode == ImageFitMode.CUSTOM_CROP:
            self._project.back_side.background.fit_mode = ImageFitMode.FILL
        self.sync_from_project()
        self.project_changed.emit("Видалення фонового зображення")

    def _on_bg_fit_changed(self, idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.back_side.background.fit_mode = ImageFitMode(self.bg_fit_combo.itemData(idx))
        self.sync_from_project()
        self.project_changed.emit("Режим фонового зображення")
