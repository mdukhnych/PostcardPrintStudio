"""Smooth vector-drawn animated LoadingSpinner and translucent LoadingOverlay widgets."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget


class LoadingSpinner(QWidget):
    """Crisp Fluent-style rotating arc spinner (DPI-independent, 60 FPS, 0% CPU when stopped)."""

    def __init__(
        self,
        diameter: int = 24,
        line_width: float = 3.0,
        color: str = "#2563EB",
        track_color: str = "#DBEAFE",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._diameter = diameter
        self._line_width = line_width
        self._color = QColor(color)
        self._track_color = QColor(track_color)
        self._angle = 0.0
        self._running = False

        self.setFixedSize(diameter, diameter)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if not self._running:
            self._running = True
            self._timer.start()
        self.show()
        self.update()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self.hide()

    def is_running(self) -> bool:
        return self._running

    def _tick(self) -> None:
        self._angle = (self._angle + 7.5) % 360.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        margin = self._line_width / 2.0 + 1.5
        rect = QRectF(
            margin,
            margin,
            self.width() - 2.0 * margin,
            self.height() - 2.0 * margin,
        )

        # Subtle background track ring
        track_pen = QPen(self._track_color, self._line_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.drawEllipse(rect)

        # Rotating active arc
        arc_pen = QPen(self._color, self._line_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        # Qt drawArc uses 1/16th of a degree, counter-clockwise; negative advances clockwise
        start_angle = int(round(-self._angle * 16))
        span_angle = -110 * 16
        p.drawArc(rect, start_angle, span_angle)
        p.end()


class InlineSpinnerBadge(QWidget):
    """Compact inline spinner + Ukrainian status message for headers, toolbars, and status bars."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(6)
        self._spinner = LoadingSpinner(diameter=16, line_width=2.2, parent=self)
        self._label = QLabel()
        self._label.setStyleSheet("color: #1D4ED8; font-size: 8.8pt; font-weight: 500;")
        lay.addWidget(self._spinner)
        lay.addWidget(self._label)
        self.hide()

    def start(self, text: str = "Завантаження...") -> None:
        self._label.setText(text)
        self._spinner.start()
        self.show()

    def stop(self) -> None:
        self._spinner.stop()
        self.hide()


class LoadingOverlay(QWidget):
    """Frosted translucent overlay card with centered LoadingSpinner covering any target widget."""

    def __init__(self, target: QWidget) -> None:
        super().__init__(target)
        self._target = target
        self._target.installEventFilter(self)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._card = QFrame(self)
        self._card.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 12px; }"
        )
        card_lay = QVBoxLayout(self._card)
        card_lay.setContentsMargins(24, 18, 24, 18)
        card_lay.setSpacing(10)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._spinner = LoadingSpinner(diameter=36, line_width=3.6, parent=self._card)
        card_lay.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignHCenter)

        self._label = QLabel("Завантаження...")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(280)
        self._label.setStyleSheet(
            "color: #1E293B; font-size: 9.5pt; font-weight: 600; border: none; background: transparent;"
        )
        card_lay.addWidget(self._label)

        root.addWidget(self._card)
        self.hide()

    def start(self, message: str = "Завантаження...") -> None:
        self._label.setText(message)
        self.setGeometry(self._target.rect())
        self.raise_()
        self._spinner.start()
        self.show()

    def stop(self) -> None:
        self._spinner.stop()
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(241, 245, 249, 195))
        p.end()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._target and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._target.rect())
        return super().eventFilter(obj, event)
