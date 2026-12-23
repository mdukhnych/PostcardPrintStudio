"""Step 3: Full WYSIWYG Postcard Preview (Section 7).

Renders via the exact ReportLab PDF -> PyMuPDF pipeline so preview matches
exported PDF and print output identically. Supports Front, Back, Side-by-Side,
Flip toggle, Zoom In/Out/Fit/Actual 1:1 physical proportions, and quality/overflow warnings.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.canvas_renderer import CanvasRenderer
from core.models.postcard import PostcardProject
from core.pdf_generator import PdfGenerator, render_pdf_page_to_pil
from core.print_manager import pil_to_qimage
from core.units import MM_PER_INCH, format_dimensions_mm
from ui.widgets.loading_spinner import LoadingOverlay
from ui.workers import BackgroundTask


class _PostcardPreviewCanvas(QWidget):
    """Paints Front, Back, or Both sides with accurate proportions and crisp shadows."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._front_pix: QPixmap | None = None
        self._back_pix: QPixmap | None = None
        self._card_w_mm = 100.0
        self._card_h_mm = 150.0
        self._back_enabled = False
        self._view_mode = "front"  # "front", "back", "both"
        self._zoom_mode = "fit"  # "fit", "actual", "custom"
        self._zoom_factor = 1.0
        self.setMinimumSize(400, 320)

    def set_data(
        self,
        front_pix: QPixmap | None,
        back_pix: QPixmap | None,
        card_w_mm: float,
        card_h_mm: float,
        back_enabled: bool,
    ) -> None:
        self._front_pix = front_pix
        self._back_pix = back_pix
        self._card_w_mm = card_w_mm
        self._card_h_mm = card_h_mm
        self._back_enabled = back_enabled
        self.update()

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        self.update()

    def view_mode(self) -> str:
        return self._view_mode

    def set_fit(self) -> None:
        self._zoom_mode = "fit"
        self._zoom_factor = 1.0
        self.update()

    def set_actual_size(self) -> None:
        self._zoom_mode = "actual"
        self.update()

    def adjust_zoom(self, mult: float) -> None:
        if self._zoom_mode != "custom":
            self._zoom_mode = "custom"
            self._zoom_factor = 1.0
        self._zoom_factor = max(0.25, min(4.0, self._zoom_factor * mult))
        self.update()

    def current_zoom_label(self) -> str:
        if self._zoom_mode == "fit":
            return "За вікном"
        if self._zoom_mode == "actual":
            return "1:1 (Фактичний)"
        return f"{self._zoom_factor * 100:.0f}%"

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#E2E8F0"))

        sides: list[tuple[str, QPixmap | None]] = []
        if self._view_mode == "front":
            sides = [("Лицьова сторона", self._front_pix)]
        elif self._view_mode == "back":
            lbl = "Зворотна сторона" if self._back_enabled else "Зворотна сторона (порожня)"
            sides = [(lbl, self._back_pix)]
        else:
            lbl_b = "Зворотна сторона" if self._back_enabled else "Зворотна (порожня)"
            sides = [("Лицьова сторона", self._front_pix), (lbl_b, self._back_pix)]

        n = len(sides)
        gap = 32.0 if n == 2 else 0.0
        pad_x = 36.0
        pad_y = 44.0
        avail_w = max(60.0, self.width() - 2 * pad_x - gap) / n
        avail_h = max(60.0, self.height() - 2 * pad_y)

        cw = max(1.0, self._card_w_mm)
        ch = max(1.0, self._card_h_mm)

        if self._zoom_mode == "actual":
            screen = self.screen()
            phys_dpi = screen.physicalDotsPerInch() if screen else 96.0
            if phys_dpi < 50.0 or phys_dpi > 400.0:
                phys_dpi = 96.0
            px_per_mm = phys_dpi / MM_PER_INCH
        else:
            fit_scale = min(avail_w / cw, avail_h / ch)
            px_per_mm = fit_scale * (self._zoom_factor if self._zoom_mode == "custom" else 1.0)

        rw = cw * px_per_mm
        rh = ch * px_per_mm
        total_w = n * rw + gap
        start_x = (self.width() - total_w) / 2.0
        start_y = (self.height() - rh) / 2.0

        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        for idx, (title, pix) in enumerate(sides):
            rx = start_x + idx * (rw + gap)
            rect = QRectF(rx, start_y, rw, rh)

            # Shadow
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, 34))
            p.drawRoundedRect(rect.translated(4, 6), 2, 2)

            # White card + pixmap
            p.fillRect(rect, QColor("#FFFFFF"))
            if pix is not None and not pix.isNull():
                p.drawPixmap(rect.toRect(), pix)

            p.setPen(QPen(QColor("#475569"), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect)

            p.setPen(QColor("#334155"))
            p.drawText(
                QRectF(rx, start_y - 24.0, rw, 20.0),
                Qt.AlignmentFlag.AlignCenter,
                title,
            )

        p.end()


class PostcardPreviewWidget(QWidget):
    """Step 3 full postcard preview using exact PDF vector-to-raster rendering."""

    go_to_print_requested = Signal()
    go_to_edit_front_requested = Signal()
    go_to_edit_back_requested = Signal()
    zoom_text_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: PostcardProject | None = None
        self._renderer: CanvasRenderer | None = None
        self._pdf_gen: PdfGenerator | None = None
        self._render_worker: BackgroundTask | None = None
        self._render_gen = 0
        self._build_ui()
        self._overlay = LoadingOverlay(self.canvas)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        hint = QFrame()
        hint.setObjectName("HintBanner")
        hl = QHBoxLayout(hint)
        hl.setContentsMargins(10, 6, 10, 6)
        hint_lbl = QLabel(
            "Крок 3: Повний попередній перегляд готової листівки. Візуалізація формується з того самого "
            "рушія геометрії та шрифтів, що й фінальний PDF для друку."
        )
        hint_lbl.setObjectName("HintLabel")
        hint_lbl.setWordWrap(True)
        hl.addWidget(hint_lbl)
        root.addWidget(hint)

        # Toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)

        self.btn_front = QPushButton("Лицьова сторона")
        self.btn_front.setCheckable(True)
        self.btn_front.setChecked(True)
        self.btn_front.clicked.connect(lambda: self._set_mode("front"))

        self.btn_back = QPushButton("Зворотна сторона")
        self.btn_back.setCheckable(True)
        self.btn_back.clicked.connect(lambda: self._set_mode("back"))

        self.btn_both = QPushButton("Обидві сторони")
        self.btn_both.setCheckable(True)
        self.btn_both.clicked.connect(lambda: self._set_mode("both"))

        self.btn_flip = QPushButton("↔ Перевернути")
        self.btn_flip.setToolTip("Швидке перемикання між лицьовою та зворотною стороною")
        self.btn_flip.clicked.connect(self._flip_side)

        for b in (self.btn_front, self.btn_back, self.btn_both, self.btn_flip):
            tb.addWidget(b)

        tb.addStretch(1)

        z_out = QPushButton("−")
        z_out.setFixedWidth(36)
        z_out.clicked.connect(self._zoom_out)
        self.zoom_lbl = QLabel("За вікном")
        self.zoom_lbl.setMinimumWidth(86)
        self.zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        z_in = QPushButton("+")
        z_in.setFixedWidth(36)
        z_in.clicked.connect(self._zoom_in)
        z_fit = QPushButton("За вікном")
        z_fit.clicked.connect(self._zoom_fit)
        z_actual = QPushButton("Фактичний 1:1")
        z_actual.setToolTip("Перегляд у реальних фізичних пропорціях відповідно до DPI екрана")
        z_actual.clicked.connect(self._zoom_actual)

        for w in (z_out, self.zoom_lbl, z_in, z_fit, z_actual):
            tb.addWidget(w)

        root.addLayout(tb)

        # Main preview area + right diagnostics panel
        body = QHBoxLayout()
        body.setSpacing(12)

        self.canvas = _PostcardPreviewCanvas()
        body.addWidget(self.canvas, 1)

        info_panel = QFrame()
        info_panel.setProperty("class", "card")
        info_panel.setFixedWidth(310)
        ip = QVBoxLayout(info_panel)
        ip.setContentsMargins(14, 14, 14, 14)
        ip.setSpacing(10)

        hdr = QLabel("Перевірка готовності до друку")
        hdr.setStyleSheet("font-size: 10.5pt; font-weight: 700; color: #0F172A;")
        ip.addWidget(hdr)

        self.summary_lbl = QLabel()
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("color: #334155; font-size: 9pt;")
        ip.addWidget(self.summary_lbl)

        self.warnings_scroll = QScrollArea()
        self.warnings_scroll.setWidgetResizable(True)
        self.warnings_box = QLabel()
        self.warnings_box.setWordWrap(True)
        self.warnings_box.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.warnings_scroll.setWidget(self.warnings_box)
        ip.addWidget(self.warnings_scroll, 1)

        edit_row = QHBoxLayout()
        ef = QPushButton("Ред. лицьову")
        ef.clicked.connect(self.go_to_edit_front_requested.emit)
        eb = QPushButton("Ред. зворот")
        eb.clicked.connect(self.go_to_edit_back_requested.emit)
        edit_row.addWidget(ef)
        edit_row.addWidget(eb)
        ip.addLayout(edit_row)

        next_btn = QPushButton("Перейти до підготовки друку →")
        next_btn.setProperty("primary", True)
        next_btn.clicked.connect(self.go_to_print_requested.emit)
        ip.addWidget(next_btn)

        body.addWidget(info_panel)
        root.addLayout(body, 1)

    def bind(
        self, project: PostcardProject, renderer: CanvasRenderer, pdf_gen: PdfGenerator
    ) -> None:
        self._project = project
        self._renderer = renderer
        self._pdf_gen = pdf_gen

    def refresh_preview(self) -> None:
        """Render both sides through the exact PDF pipeline asynchronously with spinner overlay."""
        if self._project is None or self._renderer is None or self._pdf_gen is None:
            return
        p = self._project

        # Update summary & warnings immediately (fast geometric inspection)
        dim_str = format_dimensions_mm(p.postcard_width_mm, p.postcard_height_mm, p.display_unit)
        back_status = (
            f"Активна ({len(p.back_side.elements)} елементів)"
            if p.back_side.has_content()
            else "Порожня (одностороння листівка)"
        )
        self.summary_lbl.setText(
            f"<b>Фізичний розмір:</b> {dim_str}<br>"
            f"<b>Лицьова сторона:</b> {p.front_side.image_source_name or 'Не завантажено'}<br>"
            f"<b>Зворотна сторона:</b> {back_status}"
        )

        warnings = self._renderer.inspect_project(p)
        if not p.front_side.image_asset_id:
            self.warnings_box.setText(
                "Лицьове зображення ще не завантажено. Поверніться на крок 1, щоб додати фото."
            )
            self.warnings_box.setStyleSheet(
                "background: #EFF6FF; border: 1px solid #BFDBFE; color: #1E40AF; "
                "border-radius: 6px; padding: 10px;"
            )
        elif warnings:
            lines = "\n\n".join(f"! {w.message_uk}" for w in warnings)
            self.warnings_box.setText(lines)
            self.warnings_box.setStyleSheet(
                "background: #FFFBEB; border: 1px solid #FDE68A; color: #92400E; "
                "border-radius: 6px; padding: 10px;"
            )
        else:
            self.warnings_box.setText(
                "✓ Усі перевірки пройдено успішно!\n\n"
                "• Роздільна здатність зображень достатня для якісного друку.\n"
                "• Текст не обрізається та повністю вписується в межі.\n"
                "• Українські шрифти будуть вбудовані у PDF."
            )
            self.warnings_box.setStyleSheet(
                "background: #ECFDF5; border: 1px solid #A7F3D0; color: #065F46; "
                "border-radius: 6px; padding: 10px;"
            )

        if self._render_worker is not None and self._render_worker.isRunning():
            self._render_worker.request_cancel()

        self._render_gen += 1
        gen = self._render_gen
        pdf_gen = self._pdf_gen
        self._overlay.start("Формування точного перегляду листівки...")

        def _job():
            dpi = 180.0
            f_pdf = pdf_gen.generate_single_postcard_pdf_bytes(p, side="front")
            b_pdf = pdf_gen.generate_single_postcard_pdf_bytes(p, side="back")
            f_pil = render_pdf_page_to_pil(f_pdf, 0, dpi=dpi)
            b_pil = render_pdf_page_to_pil(b_pdf, 0, dpi=dpi)
            return (gen, f_pil, b_pil, p.postcard_width_mm, p.postcard_height_mm, p.back_side.has_content())

        worker = BackgroundTask(_job, parent=self)
        worker.result_ready.connect(self._on_preview_ready)
        worker.error_occurred.connect(lambda _e: self._overlay.stop())
        self._render_worker = worker
        worker.start()

    def _on_preview_ready(self, payload: tuple) -> None:
        gen, f_pil, b_pil, cw, ch, has_back = payload
        if gen != self._render_gen:
            return
        self._overlay.stop()
        front_pix = QPixmap.fromImage(pil_to_qimage(f_pil))
        back_pix = QPixmap.fromImage(pil_to_qimage(b_pil))
        self.canvas.set_data(front_pix, back_pix, cw, ch, has_back)

    def _set_mode(self, mode: str) -> None:
        self.canvas.set_view_mode(mode)
        self.btn_front.setChecked(mode == "front")
        self.btn_back.setChecked(mode == "back")
        self.btn_both.setChecked(mode == "both")

    def _flip_side(self) -> None:
        cur = self.canvas.view_mode()
        self._set_mode("back" if cur == "front" else "front")

    def _update_zoom_label(self) -> None:
        txt = self.canvas.current_zoom_label()
        self.zoom_lbl.setText(txt)
        self.zoom_text_changed.emit(txt)

    def _zoom_in(self) -> None:
        self.canvas.adjust_zoom(1.18)
        self._update_zoom_label()

    def _zoom_out(self) -> None:
        self.canvas.adjust_zoom(1.0 / 1.18)
        self._update_zoom_label()

    def _zoom_fit(self) -> None:
        self.canvas.set_fit()
        self._update_zoom_label()

    def _zoom_actual(self) -> None:
        self.canvas.set_actual_size()
        self._update_zoom_label()
