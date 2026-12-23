"""Application Settings Dialog with live unit switching (mm / cm / in) and Light Theme."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from config.settings import AppSettings
from ui.widgets.unit_spinbox import UnitSpinBox


class SettingsDialog(QDialog):
    """Edits and saves persistent local AppSettings; unit changes apply immediately."""

    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        unit = settings.default_unit or "mm"

        self.setWindowTitle("Налаштування — Postcard Print Studio")
        self.setMinimumWidth(490)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        title = QLabel("Параметри програми")
        title.setStyleSheet("font-size: 11.5pt; font-weight: 700; color: #0F172A;")
        lay.addWidget(title)

        sub = QLabel(
            "Обрані одиниці вимірювання застосовуються одразу до поточного проєкту та всіх панелей програми."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #64748B; font-size: 8.8pt;")
        lay.addWidget(sub)

        # General & Autosave group
        gen_grp = QGroupBox("Загальні та автозбереження")
        gf = QFormLayout(gen_grp)
        gf.setSpacing(9)
        gf.setContentsMargins(12, 16, 12, 12)

        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Міліметри (мм)", "mm")
        self.unit_combo.addItem("Сантиметри (см)", "cm")
        self.unit_combo.addItem("Дюйми (in)", "in")
        self.unit_combo.setCurrentIndex(max(0, self.unit_combo.findData(unit)))
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        gf.addRow("Одиниці вимірювання:", self.unit_combo)

        self.auto_size_chk = QCheckBox(
            "Автоматично підбирати розмір листівки під відкрите зображення"
        )
        self.auto_size_chk.setChecked(settings.auto_size_from_front_image)
        gf.addRow(self.auto_size_chk)

        self.autosave_chk = QCheckBox("Увімкнути автозбереження для відновлення після збою")
        self.autosave_chk.setChecked(settings.autosave_enabled)
        gf.addRow(self.autosave_chk)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(15, 600)
        self.interval_spin.setValue(settings.autosave_interval_sec)
        self.interval_spin.setSuffix(" сек.")
        gf.addRow("Інтервал автозбереження:", self.interval_spin)
        lay.addWidget(gen_grp)

        # Print Defaults group (all physical dimensions follow chosen unit live!)
        pr_grp = QGroupBox("Параметри друку за замовчуванням")
        pf = QFormLayout(pr_grp)
        pf.setSpacing(9)
        pf.setContentsMargins(12, 16, 12, 12)

        self.margin_spin = UnitSpinBox(0.0, 30.0, settings.default_margin_mm, unit=unit, step_mm=0.5)
        pf.addRow("Поля аркуша:", self.margin_spin)

        self.gap_spin = UnitSpinBox(0.0, 20.0, settings.default_gap_mm, unit=unit, step_mm=0.5)
        pf.addRow("Проміжок між листівками:", self.gap_spin)

        self.safe_spin = UnitSpinBox(0.0, 15.0, settings.default_safe_area_mm, unit=unit, step_mm=0.5)
        pf.addRow("Безпечна зона (Safe Area):", self.safe_spin)

        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(150, 600)
        self.dpi_spin.setSingleStep(50)
        self.dpi_spin.setValue(settings.print_render_dpi)
        self.dpi_spin.setSuffix(" DPI")
        pf.addRow("Роздільна здатність друку:", self.dpi_spin)
        lay.addWidget(pr_grp)

        # Action row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Скасувати")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Зберегти")
        save_btn.setProperty("primary", True)
        save_btn.setMinimumWidth(110)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

    def _on_unit_changed(self, _idx: int) -> None:
        unit = self.unit_combo.currentData() or "mm"
        for sp in (self.margin_spin, self.gap_spin, self.safe_spin):
            sp.set_unit(unit)

    def _save(self) -> None:
        self._settings.default_unit = self.unit_combo.currentData()
        self._settings.auto_size_from_front_image = self.auto_size_chk.isChecked()
        self._settings.autosave_enabled = self.autosave_chk.isChecked()
        self._settings.autosave_interval_sec = self.interval_spin.value()
        self._settings.default_margin_mm = round(self.margin_spin.value_mm(), 2)
        self._settings.default_gap_mm = round(self.gap_spin.value_mm(), 2)
        self._settings.default_safe_area_mm = round(self.safe_spin.value_mm(), 2)
        self._settings.print_render_dpi = self.dpi_spin.value()
        self._settings.save()
        self.accept()
