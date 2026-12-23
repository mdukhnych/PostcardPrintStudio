"""Custom QPainter visual diagram illustrating how to flip paper in the printer."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from core.duplex_transform import resolve_flip_axis
from core.models.layout import SheetOrientation
from core.models.printing import FlipMode


class FlipDiagramWidget(QWidget):
    """Draws a clear physical diagram of Front -> Flip Axis -> Back sheet orientation."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._flip_mode = FlipMode.LONG_EDGE
        self._orientation = SheetOrientation.PORTRAIT
        self._custom_mx = True
        self._custom_my = False
        self._custom_rot = 0
        self.setMinimumHeight(132)
        self.setMaximumHeight(165)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(300, 142)

    def set_state(
        self,
        flip_mode: FlipMode,
        orientation: SheetOrientation,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
        custom_rot: int = 0,
    ) -> None:
        self._flip_mode = flip_mode
        self._orientation = orientation
        self._custom_mx = custom_mirror_x
        self._custom_my = custom_mirror_y
        self._custom_rot = custom_rot
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect()
        p.fillRect(rect, QColor("#F8FAFC"))
        p.setPen(QPen(QColor("#E2E8F0"), 1))
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)

        w, h = rect.width(), rect.height()
        is_portrait = self._orientation == SheetOrientation.PORTRAIT
        max_h = max(36.0, h - 46.0)
        sheet_h = min(74.0, max_h) if is_portrait else min(54.0, max_h)
        sheet_w = sheet_h * (210.0 / 297.0) if is_portrait else sheet_h * (297.0 / 210.0)

        sw_mm = 210.0 if is_portrait else 297.0
        sh_mm = 297.0 if is_portrait else 210.0
        spec = resolve_flip_axis(
            sw_mm, sh_mm, self._flip_mode, self._custom_mx, self._custom_my, self._custom_rot
        )

        # Left sheet (Front) and Right sheet (Back)
        left_cx = w * 0.25
        right_cx = w * 0.75
        cy = 24.0 + (h - 28.0) * 0.50

        r_front = QRectF(left_cx - sheet_w / 2, cy - sheet_h / 2, sheet_w, sheet_h)
        r_back = QRectF(right_cx - sheet_w / 2, cy - sheet_h / 2, sheet_w, sheet_h)

        font_small = QFont("Segoe UI", 8)
        font_bold = QFont("Segoe UI", 8, QFont.Weight.Bold)

        # Titles
        p.setFont(font_bold)
        p.setPen(QColor("#1E293B"))
        p.drawText(QRectF(0, 6, w * 0.5, 18), Qt.AlignmentFlag.AlignCenter, "Лицьова (вихід)")
        p.drawText(QRectF(w * 0.5, 6, w * 0.5, 18), Qt.AlignmentFlag.AlignCenter, "Зворотна (подача)")

        # Draw Front Sheet
        self._draw_sheet(p, r_front, "#EFF6FF", "#2563EB", arrow_up=True, corner_right=True, label="A")

        # Draw Back Sheet according to flip axis
        arrow_up_back = not spec.mirror_y
        corner_right_back = not spec.mirror_x
        self._draw_sheet(
            p, r_back, "#FEF2F2", "#DC2626", arrow_up=arrow_up_back, corner_right=corner_right_back, label="B"
        )

        # Draw flip axis dashed line on Front sheet
        axis_pen = QPen(QColor("#EA580C"), 2, Qt.PenStyle.DashLine)
        p.setPen(axis_pen)
        if spec.mirror_x and not spec.mirror_y:
            p.drawLine(QPointF(r_front.center().x(), r_front.top() - 6), QPointF(r_front.center().x(), r_front.bottom() + 6))
            action_txt = "Перевернути\nліво ↔ право"
        elif spec.mirror_y and not spec.mirror_x:
            p.drawLine(QPointF(r_front.left() - 6, r_front.center().y()), QPointF(r_front.right() + 6, r_front.center().y()))
            action_txt = "Перевернути\nверх ↔ низ"
        else:
            action_txt = "Власне\nналаштування"

        if self._flip_mode == FlipMode.ROTATE_180:
            action_txt = "Перевернути +\nповорот 180°"

        # Center arrow & label
        mid_x = w * 0.5
        p.setPen(QPen(QColor("#475569"), 1.8))
        p.drawLine(QPointF(mid_x - 16, cy - 8), QPointF(mid_x + 16, cy - 8))
        arrow_head = QPolygonF([
            QPointF(mid_x + 16, cy - 8),
            QPointF(mid_x + 10, cy - 12),
            QPointF(mid_x + 10, cy - 4),
        ])
        p.setBrush(QColor("#475569"))
        p.drawPolygon(arrow_head)

        p.setFont(font_small)
        p.setPen(QColor("#334155"))
        p.drawText(QRectF(mid_x - 42, cy + 2, 84, 34), Qt.AlignmentFlag.AlignCenter, action_txt)
        p.end()

    def _draw_sheet(
        self,
        p: QPainter,
        rect: QRectF,
        fill_hex: str,
        stroke_hex: str,
        arrow_up: bool,
        corner_right: bool,
        label: str,
    ) -> None:
        p.setPen(QPen(QColor(stroke_hex), 1.5))
        p.setBrush(QColor(fill_hex))
        p.drawRoundedRect(rect, 3, 3)

        # Colored corner marker showing which corner moves where
        dot_r = 4.5
        dx = (rect.right() - 8) if corner_right else (rect.left() + 8)
        dy = (rect.top() + 8) if arrow_up else (rect.bottom() - 8)
        p.setBrush(QColor("#F59E0B"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(dx, dy), dot_r, dot_r)

        # Direction arrow (TOP)
        cx = rect.center().x()
        top_y = rect.top() + 14
        bot_y = rect.bottom() - 14
        p.setPen(QPen(QColor(stroke_hex), 1.6))
        p.drawLine(QPointF(cx, top_y), QPointF(cx, bot_y))
        tip_y = top_y if arrow_up else bot_y
        dir_s = 1 if arrow_up else -1
        p.drawLine(QPointF(cx, tip_y), QPointF(cx - 5, tip_y + 6 * dir_s))
        p.drawLine(QPointF(cx, tip_y), QPointF(cx + 5, tip_y + 6 * dir_s))

        # Top edge bar
        p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        p.setPen(QColor(stroke_hex))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
