"""Printer Duplex Calibration Dialog with test sheet print/export and per-printer profiles (Section 11.2)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from config.settings import (
    MAX_CALIBRATION_OFFSET_MM,
    MAX_CALIBRATION_ROTATION_DEG,
    MAX_CALIBRATION_SCALE,
    MIN_CALIBRATION_SCALE,
)
from core.models.layout import SheetFormat, SheetOrientation
from core.models.postcard import PostcardProject
from core.models.printing import (
    CalibrationSettings,
    DuplexMode,
    FlipMode,
    PrinterProfile,
)
from core.pdf_generator import PdfGenerator
from core.print_manager import PrintExecutionError, PrintManager
from core.printer_calibration import PrinterCalibrationStore
from ui.widgets.flip_diagram import FlipDiagramWidget
from ui.widgets.loading_spinner import LoadingOverlay
from ui.workers import BackgroundTask


class CalibrationDialog(QDialog):
    """Test sheet printing and mechanical offset calibration per Windows printer."""

    def __init__(
        self,
        project: PostcardProject,
        pdf_gen: PdfGenerator,
        print_mgr: PrintManager,
        cal_store: PrinterCalibrationStore,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._pdf_gen = pdf_gen
        self._print_mgr = print_mgr
        self._cal_store = cal_store
        self._updating = False
        self._printers_worker: BackgroundTask | None = None

        self.setWindowTitle("Калібрування принтера та тест двостороннього суміщення")
        self.setMinimumWidth(650)
        self._build_ui()
        self._loading_overlay = LoadingOverlay(self)
        self._load_printers_async()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(11)

        intro = QLabel(
            "Різні моделі принтерів по-різному подають папір після повторного завантаження. "
            "Надрукуйте тестовий аркуш із мітками <b>TOP / BOTTOM / LEFT / RIGHT</b> та міліметровою сіткою, "
            "подивіться на просвіт і введіть компенсацію зміщення для вашого принтера.\n"
            "<i>Зверніть увагу: програма не може повністю усунути нестабільну механічну похибку роликів подачі паперу, "
            "але калібрування дозволяє компенсувати постійне зміщення.</i>"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet(
            "background: #EFF6FF; border: 1px solid #BFDBFE; color: #1E3A8A; "
            "border-radius: 6px; padding: 8px; font-size: 8.8pt;"
        )
        lay.addWidget(intro)

        # Printer & Flip Mode
        top_grp = QGroupBox("Профіль принтера")
        top_v = QVBoxLayout(top_grp)
        top_v.setSpacing(8)
        tf = QFormLayout()
        tf.setSpacing(6)

        self.printer_combo = QComboBox()
        self.printer_combo.setEditable(True)
        self.printer_combo.currentTextChanged.connect(self._on_printer_changed)
        tf.addRow("Принтер:", self.printer_combo)

        self.flip_combo = QComboBox()
        for fm in FlipMode:
            self.flip_combo.addItem(fm.label_uk(), fm.value)
        self.flip_combo.currentIndexChanged.connect(self._update_diagram)
        tf.addRow("Спосіб перевертання:", self.flip_combo)
        top_v.addLayout(tf)

        self.reverse_chk = QCheckBox("Зворотний порядок сторінок при ручному друці звороту")
        top_v.addWidget(self.reverse_chk)

        self.diagram = FlipDiagramWidget()
        top_v.addWidget(self.diagram)
        top_v.addSpacing(4)
        lay.addWidget(top_grp)

        # Test Sheet Printing (Section 11.2)
        test_grp = QGroupBox("Тестовий аркуш суміщення")
        tl = QVBoxLayout(test_grp)
        tl.setSpacing(6)

        t_btns = QHBoxLayout()
        t_btns.setSpacing(8)
        self.btn_test_front = QPushButton("1. Друк лицьової")
        self.btn_test_front.setProperty("primary", True)
        self.btn_test_front.clicked.connect(lambda: self._print_test_side("front"))

        self.btn_test_back = QPushButton("2. Друк звороту (після перевертання)")
        self.btn_test_back.setProperty("success", True)
        self.btn_test_back.clicked.connect(lambda: self._print_test_side("back"))

        self.btn_test_pdf = QPushButton("Тест у PDF...")
        self.btn_test_pdf.clicked.connect(self._export_test_pdf)

        t_btns.addWidget(self.btn_test_front)
        t_btns.addWidget(self.btn_test_back)
        t_btns.addWidget(self.btn_test_pdf)
        tl.addLayout(t_btns)
        lay.addWidget(test_grp)

        # Compensation Offsets
        off_grp = QGroupBox("Компенсація зворотної сторони")
        of = QFormLayout(off_grp)
        of.setSpacing(6)

        self.dx_spin = QDoubleSpinBox()
        self.dx_spin.setRange(-MAX_CALIBRATION_OFFSET_MM, MAX_CALIBRATION_OFFSET_MM)
        self.dx_spin.setDecimals(2)
        self.dx_spin.setSingleStep(0.25)
        self.dx_spin.setSuffix(" мм (+ вправо, − вліво)")
        of.addRow("Горизонтальне зміщення (X):", self.dx_spin)

        self.dy_spin = QDoubleSpinBox()
        self.dy_spin.setRange(-MAX_CALIBRATION_OFFSET_MM, MAX_CALIBRATION_OFFSET_MM)
        self.dy_spin.setDecimals(2)
        self.dy_spin.setSingleStep(0.25)
        self.dy_spin.setSuffix(" мм (+ вниз, − вгору)")
        of.addRow("Вертикальне зміщення (Y):", self.dy_spin)

        self.rot_spin = QDoubleSpinBox()
        self.rot_spin.setRange(-MAX_CALIBRATION_ROTATION_DEG, MAX_CALIBRATION_ROTATION_DEG)
        self.rot_spin.setDecimals(2)
        self.rot_spin.setSingleStep(0.1)
        self.rot_spin.setSuffix("°")
        of.addRow("Поворот звороту:", self.rot_spin)

        sc_row = QHBoxLayout()
        self.sx_spin = QDoubleSpinBox()
        self.sx_spin.setRange(MIN_CALIBRATION_SCALE * 100.0, MAX_CALIBRATION_SCALE * 100.0)
        self.sx_spin.setDecimals(2)
        self.sx_spin.setSingleStep(0.1)
        self.sx_spin.setValue(100.0)
        self.sx_spin.setSuffix(" % (X)")
        self.sy_spin = QDoubleSpinBox()
        self.sy_spin.setRange(MIN_CALIBRATION_SCALE * 100.0, MAX_CALIBRATION_SCALE * 100.0)
        self.sy_spin.setDecimals(2)
        self.sy_spin.setSingleStep(0.1)
        self.sy_spin.setValue(100.0)
        self.sy_spin.setSuffix(" % (Y)")
        sc_row.addWidget(self.sx_spin)
        sc_row.addWidget(self.sy_spin)
        of.addRow("Тонкий масштаб (95–105%):", sc_row)

        lay.addWidget(off_grp)

        # Dialog Buttons
        b_row = QHBoxLayout()
        reset_btn = QPushButton("Скинути до 0")
        reset_btn.clicked.connect(self._reset_offsets)
        b_row.addWidget(reset_btn)
        b_row.addStretch(1)

        cancel_btn = QPushButton("Скасувати")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Зберегти профіль і застосувати")
        save_btn.setProperty("primary", True)
        save_btn.clicked.connect(self._save_and_accept)
        b_row.addWidget(cancel_btn)
        b_row.addWidget(save_btn)
        lay.addLayout(b_row)

    def _load_printers_async(self) -> None:
        self._loading_overlay.start("Завантаження профілів та списку принтерів...")
        worker = BackgroundTask(self._print_mgr.list_printers, parent=self)
        worker.result_ready.connect(self._on_printers_loaded)
        worker.error_occurred.connect(lambda _e: self._on_printers_loaded([]))
        self._printers_worker = worker
        worker.start()

    def _on_printers_loaded(self, printers) -> None:
        self._loading_overlay.stop()
        self._updating = True
        try:
            self.printer_combo.clear()
            names = [p.name for p in printers]
            sel = self._project.print_settings.selected_printer_name
            if sel and sel not in names:
                names.insert(0, sel)
            if not names:
                names = ["Принтер за замовчуванням"]
            for n in names:
                self.printer_combo.addItem(n)
            if sel and sel in names:
                self.printer_combo.setCurrentText(sel)
        finally:
            self._updating = False
        self._on_printer_changed(self.printer_combo.currentText())

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._printers_worker is not None and self._printers_worker.isRunning():
            self._printers_worker.wait(1500)
        super().closeEvent(event)

    def _on_printer_changed(self, printer_name: str) -> None:
        if self._updating or not printer_name.strip():
            return
        if self._cal_store.has_profile(printer_name):
            prof = self._cal_store.get_profile(printer_name)
            cal = prof.calibration_settings
            flip = prof.flip_mode
            rev = prof.reverse_back_page_order
        else:
            ps = self._project.print_settings
            cal = ps.calibration
            flip = ps.flip_mode
            rev = ps.reverse_back_page_order

        self._updating = True
        try:
            fi = self.flip_combo.findData(flip.value)
            if fi >= 0:
                self.flip_combo.setCurrentIndex(fi)
            self.reverse_chk.setChecked(rev)
            self.dx_spin.setValue(cal.horizontal_offset_mm)
            self.dy_spin.setValue(cal.vertical_offset_mm)
            self.rot_spin.setValue(cal.rotation_offset_deg)
            self.sx_spin.setValue(cal.scale_x * 100.0)
            self.sy_spin.setValue(cal.scale_y * 100.0)
        finally:
            self._updating = False
        self._update_diagram()

    def _update_diagram(self) -> None:
        fm = FlipMode(self.flip_combo.currentData())
        ps = self._project.print_settings
        self.diagram.set_state(
            fm, ps.sheet_orientation, ps.custom_mirror_x, ps.custom_mirror_y, ps.custom_back_rotation_deg
        )

    def _current_calibration(self) -> CalibrationSettings:
        return CalibrationSettings(
            horizontal_offset_mm=self.dx_spin.value(),
            vertical_offset_mm=self.dy_spin.value(),
            rotation_offset_deg=self.rot_spin.value(),
            scale_x=self.sx_spin.value() / 100.0,
            scale_y=self.sy_spin.value() / 100.0,
        ).clamped()

    def _print_test_side(self, side: str) -> None:
        pname = self.printer_combo.currentText().strip()
        ps = self._project.print_settings
        fm = FlipMode(self.flip_combo.currentData())
        try:
            printer = self._print_mgr.create_configured_printer(
                printer_name=pname,
                sheet_format=ps.sheet_format,
                orientation=ps.sheet_orientation,
                copies=1,
                duplex_mode=DuplexMode.SIMPLEX_FRONT_ONLY,
            )
            self._print_mgr.print_calibration_sheet(
                printer=printer,
                sheet_format=ps.sheet_format,
                sheet_orientation=ps.sheet_orientation,
                flip_mode=fm,
                calibration=self._current_calibration(),
                custom_mirror_x=ps.custom_mirror_x,
                custom_mirror_y=ps.custom_mirror_y,
                custom_back_rotation_deg=ps.custom_back_rotation_deg,
                side_filter=side,
            )
            if side == "front":
                QMessageBox.information(
                    self,
                    "Тест — Етап 1 виконано",
                    f"Лицьову сторону калібрувального тесту надіслано на принтер «{pname}».\n\n"
                    f"Переверніть аркуш способом «{fm.label_uk()}», вставте його назад у принтер "
                    "та натисніть «2. Аркуш перевернуто — друк звороту тесту».",
                )
            else:
                QMessageBox.information(
                    self,
                    "Тест завершено",
                    "Зворотну сторону тесту надруковано! Піднесіть аркуш до світла:\n"
                    "• Переконайтеся, що сині та червоні мітки CAL-1..4 збігаються і стрілки TOP дивляться в один бік.\n"
                    "• Якщо є зміщення, виміряйте його по центральній міліметровій шкалі та введіть компенсацію X/Y.",
                )
        except (PrintExecutionError, Exception) as exc:
            QMessageBox.warning(self, "Помилка тестового друку", str(exc))

    def _export_test_pdf(self) -> None:
        ps = self._project.print_settings
        fm = FlipMode(self.flip_combo.currentData())
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Зберегти калібрувальний тест у PDF",
            str(Path.home() / "calibration_test.pdf"),
            "PDF документ (*.pdf)",
        )
        if not out_path:
            return
        try:
            data = self._pdf_gen.generate_calibration_test_pdf_bytes(
                sheet_format=ps.sheet_format,
                sheet_orientation=ps.sheet_orientation,
                flip_mode=fm,
                calibration=self._current_calibration(),
                custom_mirror_x=ps.custom_mirror_x,
                custom_mirror_y=ps.custom_mirror_y,
                custom_back_rotation_deg=ps.custom_back_rotation_deg,
                side_filter="both",
            )
            Path(out_path).write_bytes(data)
            QMessageBox.information(
                self, "Тест збережено", f"Калібрувальний PDF збережено:\n{out_path}"
            )
        except Exception as exc:
            QMessageBox.critical(self, "Помилка", str(exc))

    def _reset_offsets(self) -> None:
        self.dx_spin.setValue(0.0)
        self.dy_spin.setValue(0.0)
        self.rot_spin.setValue(0.0)
        self.sx_spin.setValue(100.0)
        self.sy_spin.setValue(100.0)

    def _save_and_accept(self) -> None:
        pname = self.printer_combo.currentText().strip() or "Принтер за замовчуванням"
        fm = FlipMode(self.flip_combo.currentData())
        cal = self._current_calibration()
        ps = self._project.print_settings

        prof = PrinterProfile(
            printer_name=pname,
            flip_mode=fm,
            horizontal_offset=cal.horizontal_offset_mm,
            vertical_offset=cal.vertical_offset_mm,
            rotation_offset=cal.rotation_offset_deg,
            calibration_settings=cal,
            reverse_back_page_order=self.reverse_chk.isChecked(),
            custom_mirror_x=ps.custom_mirror_x,
            custom_mirror_y=ps.custom_mirror_y,
            custom_back_rotation_deg=ps.custom_back_rotation_deg,
        )
        self._cal_store.save_profile(prof)

        ps.selected_printer_name = pname
        ps.flip_mode = fm
        ps.calibration = cal
        ps.reverse_back_page_order = self.reverse_chk.isChecked()
        self.accept()
