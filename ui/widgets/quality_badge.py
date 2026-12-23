"""Color-coded real-time image print quality (DPI) indicator badge."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from core.image_processor import QualityAssessment


class QualityBadge(QFrame):
    """Displays truthful print DPI quality without artificial upscaling."""

    STYLES = {
        "good": ("#ECFDF5", "#A7F3D0", "#065F46", "●"),
        "acceptable": ("#EFF6FF", "#BFDBFE", "#1E40AF", "●"),
        "warning": ("#FFFBEB", "#FDE68A", "#92400E", "▲"),
        "low": ("#FEF2F2", "#FECACA", "#991B1B", "!"),
        "empty": ("#F8FAFC", "#E2E8F0", "#64748B", "○"),
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)
        self._icon = QLabel("○")
        self._icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._text = QLabel("Зображення не завантажено")
        self._text.setWordWrap(True)
        layout.addWidget(self._icon)
        layout.addWidget(self._text, 1)
        self.set_empty()

    def set_empty(self, text: str = "Зображення ще не завантажено") -> None:
        self._apply_style("empty", text)

    def set_assessment(self, qa: QualityAssessment) -> None:
        self._apply_style(qa.level, qa.message_uk)

    def _apply_style(self, level: str, text: str) -> None:
        bg, border, fg, symbol = self.STYLES.get(level, self.STYLES["empty"])
        self.setStyleSheet(
            f"QualityBadge {{ background-color: {bg}; border: 1px solid {border}; border-radius: 6px; }}"
        )
        self._icon.setText(symbol)
        self._icon.setStyleSheet(f"color: {fg}; font-weight: bold;")
        self._text.setText(text)
        self._text.setStyleSheet(f"color: {fg}; font-size: 8.8pt;")
