"""PDF Export dialog supporting all 3 export variants, prepress marks, and async progress."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from core.canvas_renderer import CanvasRenderer
from core.models.layout import LayoutPlan
from core.models.postcard import PostcardProject
from core.models.printing import PdfExportMode, PdfExportOptions
from core.pdf_generator import PdfGenerator
from core.units import format_dimensions_short_mm
from ui.widgets.loading_spinner import InlineSpinnerBadge
from ui.widgets.unit_spinbox import UnitSpinBox
from ui.workers import BackgroundTask


class PdfExportDialog(QDialog):
    """Configures and exports print-ready ISO 216 PDF files in a background thread."""

    def __init__(
        self,
        project: PostcardProject,
        plan: LayoutPlan,
        pdf_gen: PdfGenerator,
        renderer: CanvasRenderer,
        initial_dir: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._plan = plan
        self._pdf_gen = pdf_gen
        self._renderer = renderer
        self._initial_dir = initial_dir
        self._worker: BackgroundTask | None = None
        self.exported_path: Path | None = None

        self.setWindowTitle("Експорт у PDF для друку")
        self.setMinimumWidth(590)
        self._build_ui()
        self._sync_from_project()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        # Export Mode Group (3 required variants, Section 10)
        mode_grp = QGroupBox("Варіант експорту PDF")
        ml = QVBoxLayout(mode_grp)
        ml.setSpacing(6)
        self._mode_group = QButtonGroup(self)

        self.rb_combined = QRadioButton(
            "Один PDF із двома сторонами (чергування: Лице 1, Зворот 1, Лице 2...)"
        )
        self.rb_front = QRadioButton(
            "Окремий PDF лише лицьової сторони (Аркуш 1, Аркуш 2...)"
        )
        self.rb_back = QRadioButton(
            "Окремий PDF лише зворотної сторони (з точним перевертанням паперу)"
        )
        self._mode_group.addButton(self.rb_combined, 0)
        self._mode_group.addButton(self.rb_front, 1)
        self._mode_group.addButton(self.rb_back, 2)
        ml.addWidget(self.rb_combined)
        ml.addWidget(self.rb_front)
        ml.addWidget(self.rb_back)

        dim_txt = format_dimensions_short_mm(
            self._plan.sheet_width_mm,
            self._plan.sheet_height_mm,
            self._project.display_unit,
        )
        flip_info = QLabel(
            f"Активний режим перевертання аркуша: <b>{self._project.print_settings.flip_mode.label_uk()}</b>  •  "
            f"Формат: <b>{self._plan.sheet_format.value} ({dim_txt})</b>  •  "
            f"Аркушів: <b>{self._plan.page_count}</b>"
        )
        flip_info.setWordWrap(True)
        flip_info.setStyleSheet("color: #475569; font-size: 8.8pt; padding-top: 4px;")
        ml.addWidget(flip_info)
        lay.addWidget(mode_grp)

        # Prepress Options Group
        pre_grp = QGroupBox("Параметри підготовки до друку")
        pf = QFormLayout(pre_grp)
        pf.setSpacing(6)

        self.chk_crop_marks = QCheckBox("Мітки різання (Crop Marks)")
        self.chk_safe_area = QCheckBox("Показати безпечну зону (Safe Area)")
        self.chk_helpers = QCheckBox("Допоміжні лінії та ідентифікатори слотів")
        self.chk_page_nums = QCheckBox("Номери аркушів та підпис сторони")
        self.chk_quality = QCheckBox("Контроль якості зображень перед експортом")

        u = self._project.display_unit
        self.bleed_spin = UnitSpinBox(0.0, 10.0, 0.0, unit=u, step_mm=0.5)
        self.safe_spin = UnitSpinBox(0.0, 15.0, 3.0, unit=u, step_mm=0.5)

        pf.addRow(self.chk_crop_marks)
        pf.addRow("Виліт під обріз (Bleed):", self.bleed_spin)
        pf.addRow("Відступ безпечної зони:", self.safe_spin)
        pf.addRow(self.chk_safe_area)
        pf.addRow(self.chk_helpers)
        pf.addRow(self.chk_page_nums)
        pf.addRow(self.chk_quality)
        lay.addWidget(pre_grp)

        # Quality summary banner
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setVisible(False)
        self.warn_lbl.setStyleSheet(
            "background: #FFFBEB; border: 1px solid #FDE68A; color: #92400E; "
            "border-radius: 6px; padding: 8px; font-size: 8.8pt;"
        )
        lay.addWidget(self.warn_lbl)

        # Progress & animated spinner row
        prog_row = QHBoxLayout()
        self.spinner_badge = InlineSpinnerBadge()
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        prog_row.addWidget(self.spinner_badge)
        prog_row.addWidget(self.progress, 1)
        lay.addLayout(prog_row)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton("Скасувати")
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.export_btn = QPushButton("Зберегти PDF...")
        self.export_btn.setProperty("primary", True)
        self.export_btn.clicked.connect(self._start_export)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.export_btn)
        lay.addLayout(btn_row)

    def _sync_from_project(self) -> None:
        opts = self._project.print_settings.pdf_options
        if opts.export_mode == PdfExportMode.FRONT_ONLY:
            self.rb_front.setChecked(True)
        elif opts.export_mode == PdfExportMode.BACK_ONLY:
            self.rb_back.setChecked(True)
        else:
            self.rb_combined.setChecked(True)
        self.chk_crop_marks.setChecked(opts.crop_marks)
        self.bleed_spin.set_value_mm(opts.bleed_mm)
        self.safe_spin.set_value_mm(opts.safe_area_mm)
        self.chk_safe_area.setChecked(opts.show_safe_area)
        self.chk_helpers.setChecked(opts.show_helper_lines)
        self.chk_page_nums.setChecked(opts.show_page_numbers)
        self.chk_quality.setChecked(opts.check_image_quality)

        warnings = self._renderer.inspect_project(self._project)
        if warnings:
            self.warn_lbl.setText(
                "<b>Попередження якості / верстки:</b><br>"
                + "<br>".join(f"• {w.message_uk}" for w in warnings)
            )
            self.warn_lbl.setVisible(True)

    def _collect_options(self) -> PdfExportOptions:
        if self.rb_front.isChecked():
            mode = PdfExportMode.FRONT_ONLY
        elif self.rb_back.isChecked():
            mode = PdfExportMode.BACK_ONLY
        else:
            mode = PdfExportMode.COMBINED_DUPLEX

        opts = PdfExportOptions(
            export_mode=mode,
            crop_marks=self.chk_crop_marks.isChecked(),
            bleed_mm=self.bleed_spin.value_mm(),
            safe_area_mm=self.safe_spin.value_mm(),
            show_safe_area=self.chk_safe_area.isChecked(),
            show_helper_lines=self.chk_helpers.isChecked(),
            show_page_numbers=self.chk_page_nums.isChecked(),
            check_image_quality=self.chk_quality.isChecked(),
            embed_fonts=True,
        )
        self._project.print_settings.pdf_options = opts
        return opts

    def _start_export(self) -> None:
        opts = self._collect_options()

        if opts.check_image_quality:
            warnings = self._renderer.inspect_project(self._project)
            if warnings:
                reply = QMessageBox.question(
                    self,
                    "Перевірка якості перед експортом",
                    "Виявлено попередження щодо якості зображень або переповнення тексту.\n"
                    "Продовжити експорт PDF?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return

        suffix_map = {
            PdfExportMode.COMBINED_DUPLEX: "_duplex.pdf",
            PdfExportMode.FRONT_ONLY: "_front.pdf",
            PdfExportMode.BACK_ONLY: "_back.pdf",
        }
        safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in self._project.name).strip() or "postcards"
        default_file = str(Path(self._initial_dir or Path.home()) / f"{safe_name}{suffix_map[opts.export_mode]}")

        out_path, _ = QFileDialog.getSaveFileName(
            self, "Зберегти PDF-файл", default_file, "PDF документ (*.pdf)"
        )
        if not out_path:
            return

        self.export_btn.setEnabled(False)
        self.spinner_badge.start("Генерація PDF...")
        self.progress.setVisible(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

        self._worker = BackgroundTask(
            self._pdf_gen.export_pdf,
            out_path,
            self._project,
            self._plan,
            options=opts,
            calibration=self._project.print_settings.calibration,
            pass_controls=True,
            parent=self,
        )
        self._worker.progress_changed.connect(self._on_progress)
        self._worker.result_ready.connect(self._on_finished)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.cancelled_signal.connect(self._on_cancelled)
        self._worker.start()

    def _on_progress(self, cur: int, total: int) -> None:
        if total > 0:
            self.progress.setValue(int(cur * 100 / total))

    def _on_finished(self, path: Path) -> None:
        self.exported_path = path
        self.spinner_badge.stop()
        self.progress.setValue(100)
        QMessageBox.information(
            self,
            "Експорт завершено",
            f"PDF успішно збережено:\n{path}\n\n"
            "Під час друку з PDF-переглядача обирайте масштаб «Фактичний розмір (100%)» без автопідгонки.",
        )
        self.accept()

    def _on_error(self, msg: str) -> None:
        self.export_btn.setEnabled(True)
        self.spinner_badge.stop()
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Помилка експорту PDF", f"Не вдалося створити PDF:\n{msg}")

    def _on_cancelled(self) -> None:
        self.export_btn.setEnabled(True)
        self.spinner_badge.stop()
        self.progress.setVisible(False)

    def _on_cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            return
        self.reject()
