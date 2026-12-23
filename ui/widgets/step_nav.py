"""Sequential workflow step navigation bar (Steps 1-4)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy


class StepNavBar(QFrame):
    """Interactive 4-step workflow navigation bar with Back/Next controls."""

    step_selected = Signal(int)

    STEPS: list[tuple[str, str]] = [
        ("1. Лицьова сторона", "Завантажте зображення та задайте фізичний розмір листівки"),
        ("2. Зворотна сторона", "За потреби додайте текст, зображення та фон для звороту"),
        ("3. Перегляд листівки", "Перевірте обидві сторони, пропорції, якість та відсутність обрізань"),
        ("4. Підготовка до друку", "Оберіть A4/A5, кількість, перевірте аркуші та надрукуйте або експортуйте PDF"),
    ]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("StepNavBar")
        self._current_index = 0
        self._buttons: list[QPushButton] = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        self.prev_btn = QPushButton("← Назад")
        self.prev_btn.setFixedWidth(90)
        self.prev_btn.clicked.connect(self._go_prev)
        layout.addWidget(self.prev_btn)

        layout.addStretch(1)

        for idx, (title, tooltip) in enumerate(self.STEPS):
            btn = QPushButton(title)
            btn.setProperty("class", "stepBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tooltip)
            btn.clicked.connect(lambda _checked=False, i=idx: self.set_current_step(i, emit=True))
            self._buttons.append(btn)
            layout.addWidget(btn)
            if idx < len(self.STEPS) - 1:
                arrow = QLabel("›")
                arrow.setStyleSheet("color: #94A3B8; font-size: 13pt; font-weight: bold;")
                layout.addWidget(arrow)

        layout.addStretch(1)

        self.next_btn = QPushButton("Далі →")
        self.next_btn.setProperty("primary", True)
        self.next_btn.setFixedWidth(96)
        self.next_btn.clicked.connect(self._go_next)
        layout.addWidget(self.next_btn)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_current_step(0, emit=False)

    def current_step(self) -> int:
        return self._current_index

    def current_hint(self) -> str:
        return self.STEPS[self._current_index][1]

    def set_current_step(self, index: int, emit: bool = False) -> None:
        index = max(0, min(len(self.STEPS) - 1, index))
        self._current_index = index
        for idx, btn in enumerate(self._buttons):
            btn.setProperty("active", idx == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.prev_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index < len(self.STEPS) - 1)
        if emit:
            self.step_selected.emit(index)

    def _go_prev(self) -> None:
        if self._current_index > 0:
            self.set_current_step(self._current_index - 1, emit=True)

    def _go_next(self) -> None:
        if self._current_index < len(self.STEPS) - 1:
            self.set_current_step(self._current_index + 1, emit=True)
