"""Direct Windows Print Dialog with Manual Duplex 2-Stage Wizard & Auto Duplex (Section 11)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.layout_optimizer import LayoutOptimizer
from core.models.layout import LayoutPlan, SheetFormat, SheetOrientation
from core.models.postcard import PostcardProject
from core.models.printing import DuplexMode, FlipMode, PdfExportMode
from core.print_manager import PrinterCapabilities, PrintExecutionError, PrintManager
from core.printer_calibration import PrinterCalibrationStore
from core.units import format_dimensions_short_mm, format_length_mm
from core.win_print_bridge import (
    read_devmode_media_type,
    show_native_printer_properties,
)
from ui.widgets.flip_diagram import FlipDiagramWidget
from ui.widgets.loading_spinner import LoadingOverlay
from ui.workers import BackgroundTask


class PrintDialog(QDialog):
    """Full Windows printing dialog supporting Simplex, Auto Duplex, and Guided Manual Duplex."""

    def __init__(
        self,
        project: PostcardProject,
        plan: LayoutPlan,
        print_mgr: PrintManager,
        cal_store: PrinterCalibrationStore,
        open_calibration_cb=None,
        render_dpi: int = 300,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._plan = plan
        self._print_mgr = print_mgr
        self._cal_store = cal_store
        self._open_calibration_cb = open_calibration_cb
        self._render_dpi = render_dpi
        self._printers: list[PrinterCapabilities] = []
        self._configured_printer: QPrinter | None = None
        self._custom_devmode: bytes | None = None
        self._manual_stage: int = 0  # 0 = ready for front, 1 = front done, awaiting user flip for back
        self._pending_page_indices: list[int] = []
        self._printers_worker: BackgroundTask | None = None

        self.setWindowTitle("Друк листівок — Postcard Print Studio")
        self.setMinimumWidth(640)
        self._build_ui()
        self._loading_overlay = LoadingOverlay(self)
        self._sync_from_project()
        self._load_printers_async()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(11)

        # 1. Printer & Job settings
        pr_grp = QGroupBox("Принтер та параметри завдання")
        pf = QFormLayout(pr_grp)
        pf.setSpacing(7)

        pr_row = QHBoxLayout()
        self.printer_combo = QComboBox()
        self.printer_combo.currentIndexChanged.connect(self._on_printer_selected)
        self.sys_props_btn = QPushButton("Властивості принтера...")
        self.sys_props_btn.clicked.connect(self._open_system_properties)
        self.refresh_pr_btn = QPushButton("Оновити")
        self.refresh_pr_btn.setToolTip("Оновити список принтерів")
        self.refresh_pr_btn.clicked.connect(self._load_printers_async)
        pr_row.addWidget(self.printer_combo, 1)
        pr_row.addWidget(self.refresh_pr_btn)
        pr_row.addWidget(self.sys_props_btn)
        pf.addRow("Принтер:", pr_row)

        self.printer_caps_lbl = QLabel()
        self.printer_caps_lbl.setWordWrap(True)
        self.printer_caps_lbl.setStyleSheet("color: #475569; font-size: 8.7pt;")
        pf.addRow("Можливості:", self.printer_caps_lbl)

        # Paper / Media Type selector synced directly with Windows driver (Plain, Glossy Photo, Matte Photo...)
        media_row = QHBoxLayout()
        self.media_type_combo = QComboBox()
        self.media_type_combo.addItem("За замовчуванням принтера", None)
        self.media_type_combo.currentIndexChanged.connect(self._on_media_type_changed)
        media_row.addWidget(self.media_type_combo, 1)
        pf.addRow("Тип паперу (Носій):", media_row)

        # Copies & Page Range (clean separate rows so nothing squeezes or clips)
        copies_row = QHBoxLayout()
        self.copies_spin = QSpinBox()
        self.copies_spin.setRange(1, 99)
        self.copies_spin.setValue(1)
        self.copies_spin.setFixedWidth(84)
        copies_row.addWidget(self.copies_spin)
        copies_row.addStretch(1)
        pf.addRow("Кількість копій:", copies_row)

        cr_row = QHBoxLayout()
        cr_row.setSpacing(10)
        self.rb_all_pages = QRadioButton(f"Усі аркуші (1–{self._plan.page_count})")
        self.rb_all_pages.setChecked(True)
        self.rb_range_pages = QRadioButton("Діапазон:")
        self.from_spin = QSpinBox()
        self.from_spin.setRange(1, max(1, self._plan.page_count))
        self.from_spin.setValue(1)
        self.from_spin.setFixedWidth(74)
        self.from_spin.setEnabled(False)
        self.to_spin = QSpinBox()
        self.to_spin.setRange(1, max(1, self._plan.page_count))
        self.to_spin.setValue(max(1, self._plan.page_count))
        self.to_spin.setFixedWidth(74)
        self.to_spin.setEnabled(False)
        self.rb_range_pages.toggled.connect(self._on_range_toggled)

        cr_row.addWidget(self.rb_all_pages)
        cr_row.addWidget(self.rb_range_pages)
        cr_row.addWidget(self.from_spin)
        cr_row.addWidget(QLabel("–"))
        cr_row.addWidget(self.to_spin)
        cr_row.addStretch(1)
        pf.addRow("Аркуші:", cr_row)

        # Paper format & orientation selectors (Section 11 — exact 1:1 physical scale)
        u = self._project.display_unit
        paper_row = QHBoxLayout()
        self.paper_fmt_combo = QComboBox()
        self.paper_fmt_combo.setMinimumWidth(178)
        self.paper_fmt_combo.addItem(f"A4 ({format_dimensions_short_mm(210.0, 297.0, u)})", SheetFormat.A4.value)
        self.paper_fmt_combo.addItem(f"A5 ({format_dimensions_short_mm(148.0, 210.0, u)})", SheetFormat.A5.value)
        self.paper_fmt_combo.setCurrentIndex(
            max(0, self.paper_fmt_combo.findData(self._plan.sheet_format.value))
        )
        self.paper_fmt_combo.currentIndexChanged.connect(self._on_paper_changed)

        self.paper_orient_combo = QComboBox()
        self.paper_orient_combo.addItem("Книжкова", SheetOrientation.PORTRAIT.value)
        self.paper_orient_combo.addItem("Альбомна", SheetOrientation.LANDSCAPE.value)
        self.paper_orient_combo.setCurrentIndex(
            max(0, self.paper_orient_combo.findData(self._plan.sheet_orientation.value))
        )
        self.paper_orient_combo.currentIndexChanged.connect(self._on_paper_changed)

        self.paper_info_lbl = QLabel("1:1 без авто-масштабування")
        self.paper_info_lbl.setStyleSheet("color: #64748B; font-size: 8.6pt;")
        paper_row.addWidget(self.paper_fmt_combo)
        paper_row.addWidget(self.paper_orient_combo)
        paper_row.addWidget(self.paper_info_lbl, 1)
        pf.addRow("Папір:", paper_row)
        root.addWidget(pr_grp)

        # 2. Duplex Mode Section
        dup_grp = QGroupBox("Режим двостороннього друку")
        dl = QVBoxLayout(dup_grp)
        dl.setSpacing(7)

        mode_row = QHBoxLayout()
        self.duplex_combo = QComboBox()
        for dm in DuplexMode:
            self.duplex_combo.addItem(dm.label_uk(), dm.value)
        self.duplex_combo.currentIndexChanged.connect(self._on_duplex_mode_changed)
        mode_row.addWidget(QLabel("Режим:"))
        mode_row.addWidget(self.duplex_combo, 1)
        dl.addLayout(mode_row)

        self.auto_duplex_warn = QLabel()
        self.auto_duplex_warn.setWordWrap(True)
        self.auto_duplex_warn.setVisible(False)
        self.auto_duplex_warn.setStyleSheet(
            "background: #FEF2F2; border: 1px solid #FECACA; color: #991B1B; "
            "border-radius: 6px; padding: 7px; font-size: 8.8pt;"
        )
        dl.addWidget(self.auto_duplex_warn)

        # Flip & calibration controls (for Manual & Auto Duplex)
        self.flip_container = QWidget()
        fl = QVBoxLayout(self.flip_container)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)

        f_row = QHBoxLayout()
        f_row.addWidget(QLabel("Перевертання паперу:"))
        self.flip_combo = QComboBox()
        for fm in FlipMode:
            self.flip_combo.addItem(fm.label_uk(), fm.value)
        self.flip_combo.currentIndexChanged.connect(self._on_flip_changed)
        f_row.addWidget(self.flip_combo, 1)

        if self._open_calibration_cb is not None:
            cal_btn = QPushButton("Калібрування...")
            cal_btn.clicked.connect(self._open_calibration)
            f_row.addWidget(cal_btn)
        fl.addLayout(f_row)

        self.reverse_chk = QCheckBox("Друкувати зворотні сторінки у зворотному порядку (для верхнього вихідного лотка)")
        self.reverse_chk.toggled.connect(self._on_reverse_toggled)
        fl.addWidget(self.reverse_chk)

        self.diagram = FlipDiagramWidget()
        fl.addWidget(self.diagram)

        self.cal_summary = QLabel()
        self.cal_summary.setStyleSheet("color: #475569; font-size: 8.6pt;")
        fl.addWidget(self.cal_summary)
        dl.addWidget(self.flip_container)

        # Disclaimer regarding physical printer tolerance (Section 11.2)
        note = QLabel(
            "Примітка: механічна похибка подачі паперу та конструкція конкретного принтера можуть "
            "створювати зміщення 0.5–2 мм. Для точнішого суміщення скористайтеся функцією калібрування принтера."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748B; font-size: 8.4pt;")
        dl.addWidget(note)
        root.addWidget(dup_grp)

        # 3. Guided Manual Duplex Stage-2 Banner (Hidden until Stage 1 finishes!)
        self.manual_wait_banner = QFrame()
        self.manual_wait_banner.setVisible(False)
        self.manual_wait_banner.setStyleSheet(
            "QFrame { background: #ECFDF5; border: 2px solid #10B981; border-radius: 8px; padding: 10px; }"
        )
        mwl = QVBoxLayout(self.manual_wait_banner)
        mwl.setSpacing(6)
        self.manual_stage_title = QLabel(
            "✓ Лицьові сторони надіслано на друк! Тепер переверніть папір."
        )
        self.manual_stage_title.setStyleSheet("font-weight: 700; color: #065F46; font-size: 10pt;")
        self.manual_stage_steps = QLabel()
        self.manual_stage_steps.setWordWrap(True)
        self.manual_stage_steps.setStyleSheet("color: #064E3B; font-size: 9pt;")
        mwl.addWidget(self.manual_stage_title)
        mwl.addWidget(self.manual_stage_steps)

        self.print_back_now_btn = QPushButton("Аркуші перевернуто — друкувати зворотну сторону")
        self.print_back_now_btn.setProperty("success", True)
        self.print_back_now_btn.setMinimumHeight(38)
        self.print_back_now_btn.clicked.connect(self._execute_manual_back_pass)
        mwl.addWidget(self.print_back_now_btn)
        root.addWidget(self.manual_wait_banner)

        # Progress bar
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        # Action buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.close_btn = QPushButton("Закрити")
        self.close_btn.clicked.connect(self.reject)
        self.print_btn = QPushButton("Друк")
        self.print_btn.setProperty("primary", True)
        self.print_btn.setMinimumHeight(36)
        self.print_btn.setMinimumWidth(140)
        self.print_btn.clicked.connect(self._start_print)
        btns.addWidget(self.close_btn)
        btns.addWidget(self.print_btn)
        root.addLayout(btns)

    def _load_printers_async(self) -> None:
        if self._printers_worker is not None and self._printers_worker.isRunning():
            return
        self._loading_overlay.start("Завантаження списку принтерів Windows...")
        worker = BackgroundTask(self._print_mgr.list_printers, parent=self)
        worker.result_ready.connect(self._on_printers_loaded)
        worker.error_occurred.connect(lambda _e: self._on_printers_loaded([]))
        self._printers_worker = worker
        worker.start()

    def _on_printers_loaded(self, printers: list[PrinterCapabilities]) -> None:
        self._loading_overlay.stop()
        self._printers = printers
        self.printer_combo.blockSignals(True)
        self.printer_combo.clear()
        if not self._printers:
            self.printer_combo.addItem("(Не знайдено жодного принтера)", "")
        else:
            for pr in self._printers:
                txt = f"{pr.name} (за замовч.)" if pr.is_default else pr.name
                self.printer_combo.addItem(txt, pr.name)
            sel = self._project.print_settings.selected_printer_name
            if sel:
                idx = self.printer_combo.findData(sel)
                if idx >= 0:
                    self.printer_combo.setCurrentIndex(idx)
        self.printer_combo.blockSignals(False)
        self._on_printer_selected(self.printer_combo.currentIndex())

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._printers_worker is not None and self._printers_worker.isRunning():
            self._printers_worker.wait(1500)
        super().closeEvent(event)

    def _sync_from_project(self) -> None:
        ps = self._project.print_settings
        if ps.selected_printer_name:
            idx = self.printer_combo.findData(ps.selected_printer_name)
            if idx >= 0:
                self.printer_combo.setCurrentIndex(idx)

        # Default to Simplex if back side has no content, else user's saved duplex mode
        default_mode = ps.duplex_mode
        if not self._project.back_side.has_content():
            default_mode = DuplexMode.SIMPLEX_FRONT_ONLY
        di = self.duplex_combo.findData(default_mode.value)
        if di >= 0:
            self.duplex_combo.setCurrentIndex(di)

        fi = self.flip_combo.findData(ps.flip_mode.value)
        if fi >= 0:
            self.flip_combo.setCurrentIndex(fi)
        self.reverse_chk.setChecked(ps.reverse_back_page_order)
        self._update_ui_state()

    def _current_printer_caps(self) -> PrinterCapabilities | None:
        name = self.printer_combo.currentData() or ""
        for pr in self._printers:
            if pr.name == name:
                return pr
        return None

    def _on_printer_selected(self, _idx: int) -> None:
        self._configured_printer = None
        self._custom_devmode = None
        caps = self._current_printer_caps()
        self.media_type_combo.blockSignals(True)
        self.media_type_combo.clear()
        if caps is None:
            self.media_type_combo.addItem("За замовчуванням принтера", None)
            self.media_type_combo.setEnabled(False)
            self.printer_caps_lbl.setText("Принтер не обрано або не встановлено в Windows.")
            self.print_btn.setEnabled(False)
        else:
            self._project.print_settings.selected_printer_name = caps.name
            dup_str = "Підтримує автоматичний Duplex" if caps.supports_auto_duplex else "Лише ручний двосторонній друк"
            u = self._project.display_unit
            m_str = "/".join(format_length_mm(v, u) for v in caps.min_margins_mm)
            self.printer_caps_lbl.setText(f"{dup_str}  •  Мін. поля: {m_str}")
            self.print_btn.setEnabled(True)

            # Populate exact Windows driver Media Types (Plain, Glossy Photo, Matte Photo...)
            if caps.media_types:
                self.media_type_combo.setEnabled(True)
                for mt in caps.media_types:
                    self.media_type_combo.addItem(mt.name, mt.media_id)
                saved_id = self._project.print_settings.media_type_id
                idx = self.media_type_combo.findData(saved_id) if saved_id is not None else -1
                if idx >= 0:
                    self.media_type_combo.setCurrentIndex(idx)
                else:
                    self.media_type_combo.setCurrentIndex(0)
                    self._project.print_settings.media_type_id = self.media_type_combo.currentData()
                    self._project.print_settings.media_type_name = self.media_type_combo.currentText()
            else:
                self.media_type_combo.addItem("За замовчуванням принтера", None)
                self.media_type_combo.setEnabled(False)
                self._project.print_settings.media_type_id = None
                self._project.print_settings.media_type_name = ""

            if self._cal_store.has_profile(caps.name):
                prof = self._cal_store.get_profile(caps.name)
                self._project.print_settings.calibration = prof.calibration_settings
                self._project.print_settings.flip_mode = prof.flip_mode
                self._project.print_settings.reverse_back_page_order = prof.reverse_back_page_order
                fi = self.flip_combo.findData(prof.flip_mode.value)
                if fi >= 0:
                    self.flip_combo.setCurrentIndex(fi)
                self.reverse_chk.setChecked(prof.reverse_back_page_order)
        self.media_type_combo.blockSignals(False)
        self._update_ui_state()

    def _on_media_type_changed(self, _idx: int) -> None:
        mid = self.media_type_combo.currentData()
        self._project.print_settings.media_type_id = int(mid) if mid is not None else None
        self._project.print_settings.media_type_name = self.media_type_combo.currentText() if mid is not None else ""

    def _on_range_toggled(self, checked: bool) -> None:
        self.from_spin.setEnabled(checked)
        self.to_spin.setEnabled(checked)

    def _on_paper_changed(self, _idx: int) -> None:
        ps = self._project.print_settings
        ps.sheet_format = SheetFormat(self.paper_fmt_combo.currentData())
        ps.sheet_orientation = SheetOrientation(self.paper_orient_combo.currentData())
        min_m = self._print_mgr.query_printer_margins_mm(
            ps.selected_printer_name, ps.sheet_format, ps.sheet_orientation
        )
        self._plan = LayoutOptimizer().optimize(
            card_width_mm=self._project.postcard_width_mm,
            card_height_mm=self._project.postcard_height_mm,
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
            printer_min_margins_mm=min_m,
            enforce_printer_margins=ps.use_printer_margins,
        )
        pc = max(1, self._plan.page_count)
        self.rb_all_pages.setText(f"Усі аркуші (1–{self._plan.page_count})")
        self.from_spin.setRange(1, pc)
        self.to_spin.setRange(1, pc)
        self.to_spin.setValue(pc)
        self.print_btn.setEnabled(self._plan.page_count > 0 and self._current_printer_caps() is not None)
        self._update_ui_state()

    def _on_duplex_mode_changed(self, _idx: int) -> None:
        mode = DuplexMode(self.duplex_combo.currentData())
        self._project.print_settings.duplex_mode = mode
        self._update_ui_state()

    def _on_flip_changed(self, _idx: int) -> None:
        self._project.print_settings.flip_mode = FlipMode(self.flip_combo.currentData())
        self._update_ui_state()

    def _on_reverse_toggled(self, checked: bool) -> None:
        self._project.print_settings.reverse_back_page_order = checked

    def _update_ui_state(self) -> None:
        ps = self._project.print_settings
        mode = DuplexMode(self.duplex_combo.currentData())
        is_duplex = mode != DuplexMode.SIMPLEX_FRONT_ONLY
        self.flip_container.setVisible(is_duplex)
        self.reverse_chk.setVisible(mode == DuplexMode.MANUAL_DUPLEX)

        caps = self._current_printer_caps()
        auto_unsupported = (
            mode == DuplexMode.AUTO_DUPLEX and (caps is None or not caps.supports_auto_duplex)
        )
        if auto_unsupported:
            self.auto_duplex_warn.setText(
                "Обраний принтер або драйвер не повідомляє про підтримку автоматичного двостороннього друку. "
                "Оберіть «Ручний двосторонній друк» для покрокового друку обох сторін."
            )
            self.auto_duplex_warn.setVisible(True)
        else:
            self.auto_duplex_warn.setVisible(False)

        self.diagram.set_state(
            ps.flip_mode,
            self._plan.sheet_orientation,
            ps.custom_mirror_x,
            ps.custom_mirror_y,
            ps.custom_back_rotation_deg,
        )

        cal = ps.calibration
        self.cal_summary.setText(
            f"Калібрування звороту: X={cal.horizontal_offset_mm:+.1f} мм, "
            f"Y={cal.vertical_offset_mm:+.1f} мм, Поворот={cal.rotation_offset_deg:+.1f}°, "
            f"Масштаб={cal.scale_x*100:.1f}%×{cal.scale_y*100:.1f}%"
        )

        if self._manual_stage == 0:
            if mode == DuplexMode.MANUAL_DUPLEX:
                self.print_btn.setText("Друк (Крок 1: лицьові сторони)")
            else:
                self.print_btn.setText("Друк")

    def _open_system_properties(self) -> None:
        pname = self.printer_combo.currentData() or ""
        if not pname:
            QMessageBox.warning(self, "Принтер недоступний", "Спочатку оберіть принтер.")
            return
        # Open native Windows Printing Preferences (DocumentPropertiesW) preserving full DEVMODEW
        updated = show_native_printer_properties(
            pname, parent_hwnd=int(self.winId()), base_devmode=self._custom_devmode
        )
        if updated is not None:
            self._custom_devmode = updated
            # Sync chosen Media Type from Windows dialog back into our dropdown!
            dm_media = read_devmode_media_type(updated)
            if dm_media is not None:
                idx = self.media_type_combo.findData(dm_media)
                if idx >= 0:
                    self.media_type_combo.setCurrentIndex(idx)
            return

        # Fallback for non-Windows environments
        try:
            printer = self._print_mgr.create_configured_printer(
                pname,
                self._plan.sheet_format,
                self._plan.sheet_orientation,
                copies=self.copies_spin.value(),
            )
            dlg = QPrintDialog(printer, self)
            dlg.setWindowTitle("Системні властивості принтера")
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._configured_printer = printer
                self.copies_spin.setValue(max(1, printer.copyCount()))
        except PrintExecutionError as exc:
            QMessageBox.warning(self, "Принтер недоступний", str(exc))

    def _open_calibration(self) -> None:
        if self._open_calibration_cb:
            self._open_calibration_cb()
            self._on_printer_selected(self.printer_combo.currentIndex())

    def _selected_page_indices(self) -> list[int]:
        if self.rb_all_pages.isChecked():
            return list(range(self._plan.page_count))
        start = min(self.from_spin.value(), self.to_spin.value()) - 1
        end = max(self.from_spin.value(), self.to_spin.value()) - 1
        return list(range(max(0, start), min(self._plan.page_count, end + 1)))

    def _start_print(self) -> None:
        pname = self.printer_combo.currentData() or ""
        if not pname:
            QMessageBox.warning(self, "Немає принтера", "Будь ласка, оберіть доступний принтер.")
            return

        mode = DuplexMode(self.duplex_combo.currentData())
        ps = self._project.print_settings
        indices = self._selected_page_indices()
        if not indices:
            QMessageBox.warning(self, "Порожній діапазон", "Не обрано жодного аркуша для друку.")
            return

        try:
            printer = self._print_mgr.create_configured_printer(
                printer_name=pname,
                sheet_format=self._plan.sheet_format,
                orientation=self._plan.sheet_orientation,
                copies=self.copies_spin.value(),
                duplex_mode=mode,
                flip_mode=ps.flip_mode,
            )
        except PrintExecutionError as exc:
            QMessageBox.warning(self, "Неможливо налаштувати друк", str(exc))
            return

        self.progress.setVisible(True)
        self.progress.setRange(0, len(indices) * (2 if mode == DuplexMode.AUTO_DUPLEX else 1))
        self.progress.setValue(0)
        self.print_btn.setEnabled(False)

        media_id = self.media_type_combo.currentData()
        try:
            if mode == DuplexMode.SIMPLEX_FRONT_ONLY:
                self._print_mgr.print_pass(
                    printer,
                    self._project,
                    self._plan,
                    PdfExportMode.FRONT_ONLY,
                    indices,
                    render_dpi=self._render_dpi,
                    job_suffix="Лицьова сторона",
                    media_type_id=media_id,
                    duplex_mode=mode,
                    base_devmode=self._custom_devmode,
                    progress_cb=lambda c, t: self.progress.setValue(c),
                )
                QMessageBox.information(
                    self, "Друк завершено", "Завдання одностороннього друку надіслано на принтер."
                )
                self.accept()

            elif mode == DuplexMode.AUTO_DUPLEX:
                self._print_mgr.print_pass(
                    printer,
                    self._project,
                    self._plan,
                    PdfExportMode.COMBINED_DUPLEX,
                    indices,
                    calibration=ps.calibration,
                    render_dpi=self._render_dpi,
                    job_suffix="Двосторонній друк",
                    media_type_id=media_id,
                    duplex_mode=mode,
                    base_devmode=self._custom_devmode,
                    progress_cb=lambda c, t: self.progress.setValue(c),
                )
                QMessageBox.information(
                    self,
                    "Автоматичний двосторонній друк",
                    "Завдання автоматичного двостороннього друку надіслано на принтер.",
                )
                self.accept()

            else:  # MANUAL_DUPLEX — Stage 1 ONLY! Wait strictly for user confirmation!
                self._print_mgr.print_pass(
                    printer,
                    self._project,
                    self._plan,
                    PdfExportMode.FRONT_ONLY,
                    indices,
                    render_dpi=self._render_dpi,
                    job_suffix="Лицьова сторона (Етап 1/2)",
                    media_type_id=media_id,
                    duplex_mode=DuplexMode.SIMPLEX_FRONT_ONLY,
                    base_devmode=self._custom_devmode,
                    progress_cb=lambda c, t: self.progress.setValue(c),
                )
                self._manual_stage = 1
                self._pending_page_indices = indices
                order_hint = (
                    "Аркуші будуть надруковані у зворотному порядку."
                    if ps.reverse_back_page_order
                    else "Збережіть прямий порядок аркушів (Аркуш 1 зверху)."
                )
                self.manual_stage_steps.setText(
                    f"1. Дочекайтеся завершення друку всіх {len(indices)} аркушів лицьової сторони.\n"
                    f"2. Переверніть аркуші згідно з обраним способом: «{ps.flip_mode.label_uk()}».\n"
                    f"   {ps.flip_mode.description_uk()}\n"
                    f"3. Вставте папір назад у лоток принтера. {order_hint}\n"
                    "4. Натисніть зелену кнопку нижче, щоб надрукувати зворотні сторони."
                )
                self.manual_wait_banner.setVisible(True)
                self.print_btn.setVisible(False)
                self.progress.setVisible(False)
        except (PrintExecutionError, Exception) as exc:
            self.print_btn.setEnabled(True)
            self.progress.setVisible(False)
            QMessageBox.critical(self, "Помилка друку", str(exc))

    def _execute_manual_back_pass(self) -> None:
        pname = self.printer_combo.currentData() or ""
        ps = self._project.print_settings
        indices = self._pending_page_indices
        if not pname or not indices:
            return

        self.print_back_now_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, len(indices))
        self.progress.setValue(0)

        try:
            printer = self._print_mgr.create_configured_printer(
                printer_name=pname,
                sheet_format=self._plan.sheet_format,
                orientation=self._plan.sheet_orientation,
                copies=self.copies_spin.value(),
                duplex_mode=DuplexMode.SIMPLEX_FRONT_ONLY,
            )
            self._print_mgr.print_pass(
                printer,
                self._project,
                self._plan,
                PdfExportMode.BACK_ONLY,
                indices,
                calibration=ps.calibration,
                render_dpi=self._render_dpi,
                reverse_order=ps.reverse_back_page_order,
                job_suffix="Зворотна сторона (Етап 2/2)",
                media_type_id=self.media_type_combo.currentData(),
                duplex_mode=DuplexMode.SIMPLEX_FRONT_ONLY,
                base_devmode=self._custom_devmode,
                progress_cb=lambda c, t: self.progress.setValue(c),
            )
            QMessageBox.information(
                self,
                "Двосторонній друк завершено",
                "Зворотні сторони успішно надіслано на принтер!",
            )
            self.accept()
        except (PrintExecutionError, Exception) as exc:
            self.print_back_now_btn.setEnabled(True)
            self.progress.setVisible(False)
            QMessageBox.critical(self, "Помилка друку зворотної сторони", str(exc))
