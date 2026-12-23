"""Physical dimension spinbox storing values in mm while displaying mm, cm, or inches."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDoubleSpinBox

from core.units import mm_to_unit, unit_label_uk, unit_to_mm


class UnitSpinBox(QDoubleSpinBox):
    """QDoubleSpinBox that displays physical measurements in mm / cm / in and emits exact mm."""

    mm_value_changed = Signal(float)

    def __init__(
        self,
        min_mm: float = 0.0,
        max_mm: float = 300.0,
        value_mm: float = 0.0,
        unit: str = "mm",
        step_mm: float = 1.0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._min_mm = float(min_mm)
        self._max_mm = float(max_mm)
        self._unit = unit.lower()
        self._value_mm = float(value_mm)
        self._step_mm = max(0.1, float(step_mm))
        self._updating = False

        self.setKeyboardTracking(False)
        self._apply_unit_formatting()
        self.valueChanged.connect(self._on_spin_changed)

    def _apply_unit_formatting(self) -> None:
        self._updating = True
        try:
            u = self._unit
            if u == "in":
                self.setDecimals(2)
                step = max(0.02, round(mm_to_unit(self._step_mm, "in"), 2))
                self.setSingleStep(step)
            elif u == "cm":
                self.setDecimals(2)
                step = max(0.05, round(mm_to_unit(self._step_mm, "cm"), 2))
                self.setSingleStep(step)
            else:
                self.setDecimals(1)
                self.setSingleStep(self._step_mm)
            self.setSuffix(f" {unit_label_uk(u)}")
            self.setRange(mm_to_unit(self._min_mm, u), mm_to_unit(self._max_mm, u))
            self.setValue(mm_to_unit(self._value_mm, u))
        finally:
            self._updating = False

    def set_unit(self, unit: str) -> None:
        norm = unit.lower()
        if norm == self._unit:
            return
        self._unit = norm
        self._apply_unit_formatting()

    def unit(self) -> str:
        return self._unit

    def value_mm(self) -> float:
        return self._value_mm

    def set_value_mm(self, mm: float, emit: bool = False) -> None:
        clamped = max(self._min_mm, min(self._max_mm, float(mm)))
        self._value_mm = clamped
        self._updating = True
        try:
            self.setValue(mm_to_unit(clamped, self._unit))
        finally:
            self._updating = False
        if emit:
            self.mm_value_changed.emit(self._value_mm)

    def _on_spin_changed(self, display_val: float) -> None:
        if self._updating:
            return
        self._value_mm = max(
            self._min_mm, min(self._max_mm, round(unit_to_mm(display_val, self._unit), 3))
        )
        self.mm_value_changed.emit(self._value_mm)
