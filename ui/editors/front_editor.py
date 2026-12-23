"""Front Side Editor (Steps 1-3): image loading, physical postcard size, and scaling/cropping."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from config.settings import (
    IMAGE_FILE_FILTER,
    MAX_POSTCARD_MM,
    MIN_POSTCARD_MM,
    POSTCARD_SIZE_PRESETS,
)
from core.canvas_renderer import CanvasRenderer
from core.image_processor import (
    AssetStore,
    AutoPostcardSize,
    ImageLoadError,
    ImageMetadata,
    compute_auto_postcard_size_mm,
)
from core.models.postcard import CropRect, ImageFitMode, PostcardProject
from core.print_manager import pil_to_qimage
from core.units import format_dimensions_mm, format_dimensions_short_mm
from ui.dialogs.crop_dialog import ImageCropDialog
from ui.editors.postcard_canvas import PostcardCanvasWidget
from ui.widgets.loading_spinner import LoadingOverlay
from ui.widgets.quality_badge import QualityBadge
from ui.widgets.unit_spinbox import UnitSpinBox
from ui.workers import BackgroundTask


class OriginalImageDialog(QDialog):
    """Modal viewer showing the unmodified source image and its metadata."""

    def __init__(self, img: Image.Image, title: str, info_text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Оригінал зображення — {title}")
        self.resize(780, 620)
        layout = QVBoxLayout(self)
        info = QLabel(info_text)
        info.setStyleSheet("color: #334155; font-weight: 500; padding: 4px;")
        layout.addWidget(info)

        lbl = QLabel()
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap.fromImage(pil_to_qimage(img))
        lbl.setPixmap(
            pix.scaled(720, 500, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )
        layout.addWidget(lbl, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("Закрити")
        layout.addWidget(btns)


class FrontEditorWidget(QWidget):
    """Complete front-side workspace: interactive canvas + right inspector sidebar."""

    project_changed = Signal(str)  # undo description (empty if live preview only)
    status_info_changed = Signal()
    unit_changed = Signal(str)
    auto_size_changed = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: PostcardProject | None = None
        self._asset_store: AssetStore | None = None
        self._renderer: CanvasRenderer | None = None
        self._updating_ui = False
        self._aspect_ratio = 100.0 / 150.0
        self._img_worker: BackgroundTask | None = None
        self._build_ui()
        self._canvas_overlay = LoadingOverlay(self.canvas)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)

        # Left/Center: Hint banner + Toolbar + Canvas
        left_col = QVBoxLayout()
        left_col.setSpacing(8)

        hint_frame = QFrame()
        hint_frame.setObjectName("HintBanner")
        hl = QHBoxLayout(hint_frame)
        hl.setContentsMargins(10, 6, 10, 6)
        hint_lbl = QLabel(
            "Крок 1: Завантажте зображення лицьової сторони (або перетягніть файл на полотно), "
            "оберіть фізичний розмір листівки та налаштуйте кадрування. Колесо миші масштабує фото, перетягування — зміщує."
        )
        hint_lbl.setObjectName("HintLabel")
        hint_lbl.setWordWrap(True)
        hl.addWidget(hint_lbl)
        left_col.addWidget(hint_frame)

        # Canvas toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.upload_top_btn = QPushButton("Завантажити зображення")
        self.upload_top_btn.setProperty("primary", True)
        self.upload_top_btn.clicked.connect(self._choose_image_file)
        tb.addWidget(self.upload_top_btn)

        self.view_orig_btn = QPushButton("Оригінал")
        self.view_orig_btn.clicked.connect(self._view_original)
        tb.addWidget(self.view_orig_btn)

        self.crop_top_btn = QPushButton("Обрізати")
        self.crop_top_btn.setToolTip("Відкрити інтерактивний редактор обрізання зображення")
        self.crop_top_btn.clicked.connect(self._open_custom_crop)
        tb.addWidget(self.crop_top_btn)

        tb.addStretch(1)

        zoom_out = QPushButton("−")
        zoom_out.setFixedWidth(36)
        zoom_out.setToolTip("Зменшити масштаб перегляду")
        zoom_out.clicked.connect(lambda: self.canvas.zoom_out())
        self.zoom_lbl = QLabel("100%")
        self.zoom_lbl.setFixedWidth(48)
        self.zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_in = QPushButton("+")
        zoom_in.setFixedWidth(36)
        zoom_in.setToolTip("Збільшити масштаб перегляду")
        zoom_in.clicked.connect(lambda: self.canvas.zoom_in())
        zoom_fit = QPushButton("За розміром")
        zoom_fit.clicked.connect(lambda: self.canvas.zoom_fit())
        tb.addWidget(zoom_out)
        tb.addWidget(self.zoom_lbl)
        tb.addWidget(zoom_in)
        tb.addWidget(zoom_fit)
        left_col.addLayout(tb)

        self.canvas = PostcardCanvasWidget(mode="front")
        self.canvas.image_file_dropped.connect(self.load_image_async)
        self.canvas.front_transform_changed.connect(self._on_canvas_transform_changed)
        self.canvas.view_zoom_changed.connect(lambda pct: self.zoom_lbl.setText(f"{pct:.0f}%"))
        left_col.addWidget(self.canvas, 1)

        root.addLayout(left_col, 1)

        # Right Scrollable Sidebar
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(370)
        sidebar = QWidget()
        sidebar.setMaximumWidth(352)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(2, 0, 6, 8)
        sb_layout.setSpacing(10)

        # 1. Image section
        img_group = QGroupBox("Зображення лицьової сторони")
        ig = QVBoxLayout(img_group)
        ig.setSpacing(8)
        self.img_name_lbl = QLabel("Файл не обрано")
        self.img_name_lbl.setWordWrap(True)
        self.img_name_lbl.setStyleSheet("font-weight: 600; color: #1E293B;")
        ig.addWidget(self.img_name_lbl)

        self.img_res_lbl = QLabel("Роздільна здатність: —")
        self.img_res_lbl.setStyleSheet("color: #64748B; font-size: 8.8pt;")
        ig.addWidget(self.img_res_lbl)

        self.quality_badge = QualityBadge()
        ig.addWidget(self.quality_badge)

        img_btns = QHBoxLayout()
        self.replace_btn = QPushButton("Замінити")
        self.replace_btn.clicked.connect(self._choose_image_file)
        self.delete_img_btn = QPushButton("Видалити")
        self.delete_img_btn.setProperty("danger", True)
        self.delete_img_btn.clicked.connect(self._delete_image)
        img_btns.addWidget(self.replace_btn)
        img_btns.addWidget(self.delete_img_btn)
        ig.addLayout(img_btns)
        sb_layout.addWidget(img_group)

        # 2. Physical size section
        size_group = QGroupBox("Фізичний розмір листівки")
        sg = QFormLayout(size_group)
        sg.setSpacing(8)

        self.preset_combo = QComboBox()
        for label, pw, ph in POSTCARD_SIZE_PRESETS:
            self.preset_combo.addItem(label, (pw, ph))
        self.preset_combo.addItem("Власний розмір", None)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        sg.addRow("Пресет:", self.preset_combo)

        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Міліметри (мм)", "mm")
        self.unit_combo.addItem("Сантиметри (см)", "cm")
        self.unit_combo.addItem("Дюйми (in)", "in")
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        sg.addRow("Одиниці:", self.unit_combo)

        self.width_spin = UnitSpinBox(MIN_POSTCARD_MM, MAX_POSTCARD_MM, 100.0)
        self.width_spin.mm_value_changed.connect(self._on_width_changed)
        sg.addRow("Ширина:", self.width_spin)

        self.height_spin = UnitSpinBox(MIN_POSTCARD_MM, MAX_POSTCARD_MM, 150.0)
        self.height_spin.mm_value_changed.connect(self._on_height_changed)
        sg.addRow("Висота:", self.height_spin)

        self.lock_aspect_chk = QCheckBox("Блокувати пропорції")
        self.lock_aspect_chk.toggled.connect(self._on_lock_aspect_toggled)
        sg.addRow(self.lock_aspect_chk)

        self.auto_size_chk = QCheckBox("Авторозмір при відкритті фото")
        self.auto_size_chk.setChecked(True)
        self.auto_size_chk.setToolTip(
            "При завантаженні лицьового зображення автоматично підбирати фізичний розмір "
            "листівки відповідно до розмірів зображення (за його DPI або 300 DPI) зі збереженням пропорцій."
        )
        self.auto_size_chk.toggled.connect(self._on_auto_size_toggled)
        sg.addRow(self.auto_size_chk)

        self.swap_wh_btn = QPushButton("Поміняти ширину і висоту (↔)")
        self.swap_wh_btn.clicked.connect(self._swap_dimensions)
        sg.addRow(self.swap_wh_btn)

        self.fit_to_img_btn = QPushButton("Підігнати розмір під зображення")
        self.fit_to_img_btn.setToolTip(
            "Встановити ширину та висоту листівки відповідно до фізичних розмірів відкритого зображення."
        )
        self.fit_to_img_btn.clicked.connect(self._fit_size_to_image)
        sg.addRow(self.fit_to_img_btn)

        self.actual_size_lbl = QLabel()
        self.actual_size_lbl.setStyleSheet(
            "background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 5px; "
            "padding: 5px 8px; color: #1E293B; font-weight: 600;"
        )
        sg.addRow("Фактично:", self.actual_size_lbl)
        sb_layout.addWidget(size_group)

        # 3. Scaling & Cropping section
        fit_group = QGroupBox("Масштабування та позиція")
        fg = QVBoxLayout(fit_group)
        fg.setSpacing(8)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Режим:"))
        self.fit_mode_combo = QComboBox()
        for mode in ImageFitMode:
            self.fit_mode_combo.addItem(mode.label_uk(), mode.value)
        self.fit_mode_combo.currentIndexChanged.connect(self._on_fit_mode_changed)
        mode_row.addWidget(self.fit_mode_combo, 1)
        fg.addLayout(mode_row)

        self.crop_btn = QPushButton("Вибрати область обрізання...")
        self.crop_btn.clicked.connect(self._open_custom_crop)
        fg.addWidget(self.crop_btn)

        bg_row = QHBoxLayout()
        bg_row.addWidget(QLabel("Колір фону (Fit):"))
        self.bg_color_btn = QPushButton()
        self.bg_color_btn.setFixedWidth(74)
        self.bg_color_btn.clicked.connect(self._pick_bg_color)
        bg_row.addWidget(self.bg_color_btn)
        bg_row.addStretch(1)
        fg.addLayout(bg_row)

        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Масштаб:"))
        self.img_zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.img_zoom_slider.setRange(25, 300)
        self.img_zoom_slider.setValue(100)
        self.img_zoom_slider.valueChanged.connect(self._on_zoom_slider_changed)
        self.img_zoom_slider.sliderReleased.connect(
            lambda: self.project_changed.emit("Масштабування зображення")
        )
        self.img_zoom_val = QLabel("100%")
        self.img_zoom_val.setFixedWidth(42)
        zoom_row.addWidget(self.img_zoom_slider, 1)
        zoom_row.addWidget(self.img_zoom_val)
        fg.addLayout(zoom_row)

        pos_btns = QHBoxLayout()
        center_btn = QPushButton("Центрувати")
        center_btn.clicked.connect(self._center_image)
        reset_scale_btn = QPushButton("Масштаб 100%")
        reset_scale_btn.clicked.connect(self._reset_scale)
        pos_btns.addWidget(center_btn)
        pos_btns.addWidget(reset_scale_btn)
        fg.addLayout(pos_btns)

        reset_all_btn = QPushButton("Скинути позицію та обрізання")
        reset_all_btn.clicked.connect(self._reset_transform)
        fg.addWidget(reset_all_btn)

        sb_layout.addWidget(fit_group)
        sb_layout.addStretch(1)

        scroll.setWidget(sidebar)
        root.addWidget(scroll)

    def bind(
        self, project: PostcardProject, asset_store: AssetStore, renderer: CanvasRenderer
    ) -> None:
        self._project = project
        self._asset_store = asset_store
        self._renderer = renderer
        self.canvas.bind(project, renderer)
        self.sync_from_project()

    def sync_from_project(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        self._updating_ui = True
        try:
            p = self._project
            front = p.front_side
            if p.postcard_height_mm > 0:
                self._aspect_ratio = p.postcard_width_mm / p.postcard_height_mm

            # Unit
            u_idx = self.unit_combo.findData(p.display_unit)
            if u_idx >= 0:
                self.unit_combo.setCurrentIndex(u_idx)
            self.width_spin.set_unit(p.display_unit)
            self.height_spin.set_unit(p.display_unit)
            self.width_spin.set_value_mm(p.postcard_width_mm)
            self.height_spin.set_value_mm(p.postcard_height_mm)
            self.lock_aspect_chk.setChecked(p.lock_aspect_ratio)

            # Update preset labels to reflect active display unit cleanly
            for i, (raw_label, pw, ph) in enumerate(POSTCARD_SIZE_PRESETS):
                suffix = raw_label.split("(", 1)[1] if "(" in raw_label else ""
                dim_txt = format_dimensions_short_mm(pw, ph, p.display_unit)
                self.preset_combo.setItemText(i, f"{dim_txt} ({suffix}" if suffix else dim_txt)

            # Match preset combo
            matched_idx = self.preset_combo.count() - 1  # Custom
            for i in range(self.preset_combo.count() - 1):
                pw, ph = self.preset_combo.itemData(i)
                if abs(pw - p.postcard_width_mm) < 0.05 and abs(ph - p.postcard_height_mm) < 0.05:
                    matched_idx = i
                    break
            self.preset_combo.setCurrentIndex(matched_idx)
            self.actual_size_lbl.setText(
                format_dimensions_mm(p.postcard_width_mm, p.postcard_height_mm, p.display_unit)
            )

            # Fit mode & transform
            m_idx = self.fit_mode_combo.findData(front.fit_mode.value)
            if m_idx >= 0:
                self.fit_mode_combo.setCurrentIndex(m_idx)
            self.crop_btn.setEnabled(bool(front.image_asset_id))
            self.img_zoom_slider.setValue(int(round(front.zoom * 100)))
            self.img_zoom_val.setText(f"{front.zoom * 100:.0f}%")
            self._update_color_button(front.background_color)

            # Image metadata & quality
            has_img = bool(front.image_asset_id and self._asset_store.has_asset(front.image_asset_id))
            self.view_orig_btn.setEnabled(has_img)
            self.crop_top_btn.setEnabled(has_img)
            self.delete_img_btn.setEnabled(has_img)
            self.fit_to_img_btn.setEnabled(has_img)
            if has_img and front.image_asset_id:
                meta = self._asset_store.get_metadata(front.image_asset_id)
                if meta:
                    self.img_name_lbl.setText(front.image_source_name or meta.source_name)
                    kb = meta.file_size_bytes / 1024.0
                    size_txt = f"{kb/1024.0:.1f} МБ" if kb >= 1024 else f"{kb:.0f} КБ"
                    dpi_part = ""
                    if meta.dpi_x and meta.dpi_y and meta.dpi_x >= 120.0 and meta.dpi_y >= 120.0:
                        dpi_part = f" • {meta.dpi_x:.0f} DPI"
                    self.img_res_lbl.setText(
                        f"Роздільна здатність: {meta.width_px} × {meta.height_px} px{dpi_part} • {meta.format_name} ({size_txt})"
                    )
            else:
                self.img_name_lbl.setText("Файл не обрано")
                self.img_res_lbl.setText("Роздільна здатність: —")
                self.quality_badge.set_empty()

            self.canvas.refresh_render()
            self._refresh_quality_badge()
        finally:
            self._updating_ui = False

    def _refresh_quality_badge(self) -> None:
        diag = self.canvas.diagnostics()
        if diag and "front" in diag.image_placements:
            self.quality_badge.set_assessment(diag.image_placements["front"].quality)
        elif self._project and not self._project.front_side.image_asset_id:
            self.quality_badge.set_empty()

    def _update_color_button(self, hex_color: str) -> None:
        self.bg_color_btn.setText(hex_color.upper())
        self.bg_color_btn.setStyleSheet(
            f"background-color: {hex_color}; color: {'#0F172A' if QColor(hex_color).lightness() > 140 else '#FFFFFF'}; "
            "border: 1px solid #94A3B8; border-radius: 5px; font-weight: 600;"
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _choose_image_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Оберіть зображення лицьової сторони", "", IMAGE_FILE_FILTER
        )
        if path:
            self.load_image_async(path)

    def load_image_async(self, path: str) -> None:
        """Import a potentially large raster image on a worker thread with animated spinner."""
        if self._project is None or self._asset_store is None:
            return
        self._canvas_overlay.start("Завантаження та аналіз зображення...")
        worker = BackgroundTask(self._asset_store.import_file, path, parent=self)
        worker.result_ready.connect(self._on_async_image_imported)
        worker.error_occurred.connect(self._on_async_image_error)
        self._img_worker = worker
        worker.start()

    def set_auto_size_enabled(self, enabled: bool) -> None:
        self._updating_ui = True
        try:
            self.auto_size_chk.setChecked(bool(enabled))
        finally:
            self._updating_ui = False

    def _on_auto_size_toggled(self, checked: bool) -> None:
        if self._updating_ui:
            return
        self.auto_size_changed.emit(checked)

    def _apply_size_from_metadata(self, meta: ImageMetadata) -> AutoPostcardSize:
        assert self._project is not None
        auto = compute_auto_postcard_size_mm(
            meta.width_px,
            meta.height_px,
            meta.dpi_x,
            meta.dpi_y,
        )
        self._project.postcard_width_mm = auto.width_mm
        self._project.postcard_height_mm = auto.height_mm
        self._aspect_ratio = auto.width_mm / max(1.0, auto.height_mm)
        return auto

    def _apply_imported_front_image(self, meta: ImageMetadata) -> None:
        if self._project is None:
            return
        self._project.front_side.image_asset_id = meta.asset_id
        self._project.front_side.image_source_name = meta.source_name
        self._project.front_side.reset_transform()
        if self._project.front_side.fit_mode == ImageFitMode.CUSTOM_CROP:
            self._project.front_side.fit_mode = ImageFitMode.FILL
        if self.auto_size_chk.isChecked():
            self._apply_size_from_metadata(meta)
        self.sync_from_project()
        self.project_changed.emit("Завантаження лицьового зображення")

    def _fit_size_to_image(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        aid = self._project.front_side.image_asset_id
        if not aid:
            return
        meta = self._asset_store.get_metadata(aid)
        if meta is None:
            return
        self._apply_size_from_metadata(meta)
        self.sync_from_project()
        self.project_changed.emit("Розмір листівки за зображенням")

    def _on_async_image_imported(self, meta: ImageMetadata) -> None:
        self._canvas_overlay.stop()
        self._apply_imported_front_image(meta)

    def _on_async_image_error(self, msg: str) -> None:
        self._canvas_overlay.stop()
        QMessageBox.warning(self, "Помилка завантаження зображення", msg)

    def load_image_from_path(self, path: str) -> None:
        if self._project is None or self._asset_store is None:
            return
        try:
            meta = self._asset_store.import_file(path)
        except ImageLoadError as exc:
            QMessageBox.warning(self, "Помилка завантаження зображення", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Помилка", f"Не вдалося відкрити файл:\n{exc}")
            return

        self._apply_imported_front_image(meta)

    def _delete_image(self) -> None:
        if self._project is None:
            return
        self._project.front_side.image_asset_id = None
        self._project.front_side.image_source_name = ""
        self._project.front_side.reset_transform()
        self.sync_from_project()
        self.project_changed.emit("Видалення лицьового зображення")

    def _view_original(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        aid = self._project.front_side.image_asset_id
        if not aid:
            return
        img = self._asset_store.get_image(aid)
        meta = self._asset_store.get_metadata(aid)
        if img is None or meta is None:
            return
        info = f"{self._project.front_side.image_source_name}  •  {meta.width_px} × {meta.height_px} px  •  {meta.format_name}"
        dlg = OriginalImageDialog(img, meta.source_name, info, parent=self)
        dlg.exec()

    def _on_preset_changed(self, idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        data = self.preset_combo.itemData(idx)
        if data is None:
            return
        pw, ph = data
        self._project.postcard_width_mm = float(pw)
        self._project.postcard_height_mm = float(ph)
        self._aspect_ratio = pw / ph
        self.sync_from_project()
        self.project_changed.emit(f"Розмір листівки {pw:.0f}×{ph:.0f} мм")

    def _on_unit_changed(self, idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        unit = self.unit_combo.itemData(idx)
        self._project.display_unit = unit
        self.sync_from_project()
        self.unit_changed.emit(unit)
        self.status_info_changed.emit()

    def _on_width_changed(self, new_w_mm: float) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.postcard_width_mm = round(new_w_mm, 2)
        if self._project.lock_aspect_ratio and self._aspect_ratio > 0:
            new_h = max(MIN_POSTCARD_MM, min(MAX_POSTCARD_MM, new_w_mm / self._aspect_ratio))
            self._project.postcard_height_mm = round(new_h, 2)
        else:
            self._aspect_ratio = self._project.postcard_width_mm / max(1.0, self._project.postcard_height_mm)
        self.sync_from_project()
        self.project_changed.emit("Зміна ширини листівки")

    def _on_height_changed(self, new_h_mm: float) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.postcard_height_mm = round(new_h_mm, 2)
        if self._project.lock_aspect_ratio and self._aspect_ratio > 0:
            new_w = max(MIN_POSTCARD_MM, min(MAX_POSTCARD_MM, new_h_mm * self._aspect_ratio))
            self._project.postcard_width_mm = round(new_w, 2)
        else:
            self._aspect_ratio = self._project.postcard_width_mm / max(1.0, self._project.postcard_height_mm)
        self.sync_from_project()
        self.project_changed.emit("Зміна висоти листівки")

    def _on_lock_aspect_toggled(self, checked: bool) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.lock_aspect_ratio = checked
        if self._project.postcard_height_mm > 0:
            self._aspect_ratio = self._project.postcard_width_mm / self._project.postcard_height_mm

    def _swap_dimensions(self) -> None:
        if self._project is None:
            return
        self._project.postcard_width_mm, self._project.postcard_height_mm = (
            self._project.postcard_height_mm,
            self._project.postcard_width_mm,
        )
        self._aspect_ratio = self._project.postcard_width_mm / max(1.0, self._project.postcard_height_mm)
        self.sync_from_project()
        self.project_changed.emit("Поворот формату листівки")

    def _on_fit_mode_changed(self, idx: int) -> None:
        if self._updating_ui or self._project is None:
            return
        val = self.fit_mode_combo.itemData(idx)
        mode = ImageFitMode(val)
        self._project.front_side.fit_mode = mode
        if mode == ImageFitMode.CUSTOM_CROP and self._project.front_side.image_asset_id:
            self._open_custom_crop()
            return
        self.sync_from_project()
        self.project_changed.emit(f"Режим масштабування: {mode.label_uk()}")

    def _open_custom_crop(self) -> None:
        if self._project is None or self._asset_store is None:
            return
        aid = self._project.front_side.image_asset_id
        if not aid:
            return
        img = self._asset_store.get_preview_image(aid, max_side_px=1400)
        meta = self._asset_store.get_metadata(aid)
        if img is None or meta is None:
            return
        dlg = ImageCropDialog(
            preview_img=img,
            orig_width_px=meta.width_px,
            orig_height_px=meta.height_px,
            initial=self._project.front_side.crop_rect,
            target_width_mm=self._project.postcard_width_mm,
            target_height_mm=self._project.postcard_height_mm,
            allow_adjust_box_option=False,
            title="Обрізання лицьового зображення",
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._project.front_side.fit_mode = ImageFitMode.CUSTOM_CROP
            self._project.front_side.crop_rect = dlg.result_crop()
            self._project.front_side.offset_x_mm = 0.0
            self._project.front_side.offset_y_mm = 0.0
            self._project.front_side.zoom = 1.0
            self.sync_from_project()
            self.project_changed.emit("Обрізання лицьового зображення")

    def _pick_bg_color(self) -> None:
        if self._project is None:
            return
        cur = QColor(self._project.front_side.background_color)
        chosen = QColorDialog.getColor(cur, self, "Оберіть колір фону")
        if chosen.isValid():
            self._project.front_side.background_color = chosen.name()
            self.sync_from_project()
            self.project_changed.emit("Зміна кольору фону лицьової сторони")

    def _on_zoom_slider_changed(self, val: int) -> None:
        if self._updating_ui or self._project is None:
            return
        self._project.front_side.zoom = val / 100.0
        self.img_zoom_val.setText(f"{val}%")
        self.canvas.refresh_render()
        self._refresh_quality_badge()
        self.status_info_changed.emit()

    def _on_canvas_transform_changed(self, commit: bool) -> None:
        if self._project is None:
            return
        self._updating_ui = True
        try:
            z = int(round(self._project.front_side.zoom * 100))
            self.img_zoom_slider.setValue(max(25, min(300, z)))
            self.img_zoom_val.setText(f"{z}%")
            self._refresh_quality_badge()
        finally:
            self._updating_ui = False
        if commit:
            self.project_changed.emit("Переміщення / масштаб зображення")
        else:
            self.status_info_changed.emit()

    def _center_image(self) -> None:
        if self._project is None:
            return
        self._project.front_side.offset_x_mm = 0.0
        self._project.front_side.offset_y_mm = 0.0
        self.sync_from_project()
        self.project_changed.emit("Центрування зображення")

    def _reset_scale(self) -> None:
        if self._project is None:
            return
        self._project.front_side.zoom = 1.0
        self.sync_from_project()
        self.project_changed.emit("Скидання масштабу")

    def _reset_transform(self) -> None:
        if self._project is None:
            return
        self._project.front_side.reset_transform()
        self.sync_from_project()
        self.project_changed.emit("Скидання позиції та обрізання")
