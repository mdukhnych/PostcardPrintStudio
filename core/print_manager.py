"""Direct Windows printing integration via Qt PrintSupport (QPrinter / QPainter).

Prints exact 1:1 physical-dimension pages (fullPage=True, zero auto-scaling),
supports printer enumeration, non-printable margin queries, automatic hardware
duplex (with driver capability verification), and 2-stage manual duplex printing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from PIL import Image
from PySide6.QtCore import QMarginsF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo

from core.duplex_transform import DuplexTransform
from core.models.layout import LayoutPlan, SheetFormat, SheetOrientation
from core.models.postcard import PostcardProject
from core.models.printing import (
    CalibrationSettings,
    DuplexMode,
    FlipMode,
    PdfExportMode,
    PdfExportOptions,
)
from core.pdf_generator import PdfGenerator, render_pdf_bytes_to_pil_pages
from core.win_print_bridge import (
    PrinterMediaType,
    build_validated_devmode,
    print_pil_pages_win32_gdi,
    query_printer_media_types,
    show_native_printer_properties,
)

logger = logging.getLogger(__name__)


class PrintExecutionError(Exception):
    """Raised when a Windows print job fails or cannot start."""


@dataclass(frozen=True)
class PrinterCapabilities:
    name: str
    is_default: bool
    supports_auto_duplex: bool
    supported_duplex_modes: list[str]
    min_margins_mm: tuple[float, float, float, float]  # top, right, bottom, left
    description: str
    media_types: list[PrinterMediaType] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.media_types is None:
            object.__setattr__(self, "media_types", [])


def pil_to_qimage(img: Image.Image) -> QImage:
    """Convert an RGB/RGBA PIL image to an owned QImage copy."""
    if img.mode == "RGBA":
        data = img.tobytes("raw", "RGBA")
        qimg = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
        return qimg.copy()
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return qimg.copy()


def _qt_page_size(sheet_format: SheetFormat) -> QPageSize:
    if sheet_format == SheetFormat.A5:
        return QPageSize(QPageSize.PageSizeId.A5)
    return QPageSize(QPageSize.PageSizeId.A4)


def _qt_orientation(orientation: SheetOrientation) -> QPageLayout.Orientation:
    if orientation == SheetOrientation.LANDSCAPE:
        return QPageLayout.Orientation.Landscape
    return QPageLayout.Orientation.Portrait


class PrintManager:
    """Interfaces with Windows Print System via Qt PrintSupport."""

    def __init__(self, pdf_generator: PdfGenerator) -> None:
        self.pdf_generator = pdf_generator

    @staticmethod
    def list_printers() -> list[PrinterCapabilities]:
        """Enumerate installed Windows printers and their duplex / margin capabilities."""
        result: list[PrinterCapabilities] = []
        try:
            infos = QPrinterInfo.availablePrinters()
        except Exception as exc:
            logger.error("Could not enumerate Windows printers: %s", exc)
            return result

        for info in infos:
            try:
                modes = info.supportedDuplexModes()
                mode_names: list[str] = []
                supports_auto = False
                for m in modes:
                    if m == QPrinter.DuplexMode.DuplexLongSide:
                        mode_names.append("long_edge")
                        supports_auto = True
                    elif m == QPrinter.DuplexMode.DuplexShortSide:
                        mode_names.append("short_edge")
                        supports_auto = True
                    elif m == QPrinter.DuplexMode.DuplexAuto:
                        mode_names.append("auto")
                        supports_auto = True

                margins = PrintManager.query_printer_margins_mm(
                    info.printerName(), SheetFormat.A4, SheetOrientation.PORTRAIT
                )
                media_types = query_printer_media_types(info.printerName())
                result.append(
                    PrinterCapabilities(
                        name=info.printerName(),
                        is_default=info.isDefault(),
                        supports_auto_duplex=supports_auto,
                        supported_duplex_modes=mode_names,
                        min_margins_mm=margins,
                        description=info.description() or "",
                        media_types=media_types,
                    )
                )
            except Exception as exc:
                logger.warning("Error inspecting printer '%s': %s", info.printerName(), exc)
        return result

    @staticmethod
    def default_printer_name() -> str:
        info = QPrinterInfo.defaultPrinter()
        return info.printerName() if not info.isNull() else ""

    @staticmethod
    def query_printer_margins_mm(
        printer_name: str,
        sheet_format: SheetFormat,
        orientation: SheetOrientation,
    ) -> tuple[float, float, float, float]:
        """Query the real hardware non-printable margins (top, right, bottom, left) in mm.

        Computes actual physical margins from paperRect - pageRect rather than
        QPageLayout.minimumMargins(), which on Windows Qt 6 often returns a generic
        24 pt (~8.4 mm) default instead of the printer driver's true 3 mm printable area.
        """
        try:
            info = (
                QPrinterInfo.printerInfo(printer_name)
                if printer_name
                else QPrinterInfo.defaultPrinter()
            )
            if info.isNull():
                return (3.5, 3.5, 3.5, 3.5)
            printer = QPrinter(info, QPrinter.PrinterMode.HighResolution)
            printer.setFullPage(False)
            printer.setPageSize(_qt_page_size(sheet_format))
            printer.setPageOrientation(_qt_orientation(orientation))

            paper = printer.paperRect(QPrinter.Unit.Millimeter)
            paint = printer.pageRect(QPrinter.Unit.Millimeter)
            if paper.width() > 10.0 and paint.width() > 10.0 and paint.height() > 10.0:
                left = max(0.0, float(paint.left() - paper.left()))
                top = max(0.0, float(paint.top() - paper.top()))
                right = max(0.0, float(paper.right() - paint.right()))
                bottom = max(0.0, float(paper.bottom() - paint.bottom()))
                if max(top, right, bottom, left) <= 30.0:
                    return (round(top, 2), round(right, 2), round(bottom, 2), round(left, 2))

            min_m = printer.pageLayout().minimumMargins()
            return (
                round(max(0.0, float(min_m.top())), 2),
                round(max(0.0, float(min_m.right())), 2),
                round(max(0.0, float(min_m.bottom())), 2),
                round(max(0.0, float(min_m.left())), 2),
            )
        except Exception as exc:
            logger.debug("Fallback margins for printer '%s': %s", printer_name, exc)
            return (3.5, 3.5, 3.5, 3.5)

    @staticmethod
    def create_configured_printer(
        printer_name: str,
        sheet_format: SheetFormat,
        orientation: SheetOrientation,
        copies: int = 1,
        dpi: int = 300,
        duplex_mode: DuplexMode = DuplexMode.SIMPLEX_FRONT_ONLY,
        flip_mode: FlipMode = FlipMode.LONG_EDGE,
    ) -> QPrinter:
        """Create and configure a QPrinter for exact 1:1 full-page physical printing."""
        info = QPrinterInfo.printerInfo(printer_name) if printer_name else QPrinterInfo.defaultPrinter()
        if info.isNull():
            raise PrintExecutionError(
                "Не знайдено жодного доступного принтера в системі Windows. "
                "Перевірте підключення принтера або скористайтеся експортом у PDF."
            )

        printer = QPrinter(info, QPrinter.PrinterMode.HighResolution)
        printer.setResolution(dpi)
        printer.setCopyCount(max(1, int(copies)))
        printer.setFullPage(True)

        layout = QPageLayout(
            _qt_page_size(sheet_format),
            _qt_orientation(orientation),
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Unit.Millimeter,
        )
        layout.setMode(QPageLayout.Mode.FullPageMode)
        printer.setPageLayout(layout)

        if duplex_mode == DuplexMode.AUTO_DUPLEX:
            supported = info.supportedDuplexModes()
            target_qt_duplex = (
                QPrinter.DuplexMode.DuplexShortSide
                if flip_mode == FlipMode.SHORT_EDGE
                else QPrinter.DuplexMode.DuplexLongSide
            )
            if target_qt_duplex not in supported:
                if QPrinter.DuplexMode.DuplexAuto in supported:
                    target_qt_duplex = QPrinter.DuplexMode.DuplexAuto
                else:
                    raise PrintExecutionError(
                        f"Обраний принтер «{info.printerName()}» або його драйвер не підтримує "
                        f"автоматичний двосторонній друк ({flip_mode.label_uk()}). "
                        "Будь ласка, скористайтеся режимом «Ручний двосторонній друк»."
                    )
            printer.setDuplex(target_qt_duplex)
        else:
            printer.setDuplex(QPrinter.DuplexMode.DuplexNone)

        return printer

    @staticmethod
    def _paint_images_to_printer(
        printer: QPrinter,
        pages_pil: list[Image.Image],
        job_name: str,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        if not pages_pil:
            raise PrintExecutionError("Немає сторінок для друку.")
        printer.setDocName(job_name)
        painter = QPainter()
        if not painter.begin(printer):
            raise PrintExecutionError(
                f"Не вдалося розпочати друк на принтері «{printer.printerName()}». "
                "Перевірте, чи принтер увімкнений, підключений та готовий до роботи."
            )
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
            target_rect = QRectF(0.0, 0.0, float(page_rect.width()), float(page_rect.height()))
            total = len(pages_pil)
            for idx, pil_img in enumerate(pages_pil):
                if cancel_check and cancel_check():
                    printer.abort()
                    raise InterruptedError("Друк скасовано користувачем.")
                if idx > 0:
                    if not printer.newPage():
                        raise PrintExecutionError("Помилка переходу на наступну сторінку принтера.")
                qimg = pil_to_qimage(pil_img)
                src_rect = QRectF(0.0, 0.0, float(qimg.width()), float(qimg.height()))
                painter.drawImage(target_rect, qimg, src_rect)
                if progress_cb:
                    progress_cb(idx + 1, total)
        finally:
            painter.end()

    def print_pass(
        self,
        printer: QPrinter,
        project: PostcardProject,
        plan: LayoutPlan,
        mode: PdfExportMode,
        page_indices: list[int],
        calibration: CalibrationSettings | None = None,
        render_dpi: int = 300,
        reverse_order: bool = False,
        job_suffix: str = "",
        media_type_id: int | None = None,
        duplex_mode: DuplexMode = DuplexMode.SIMPLEX_FRONT_ONLY,
        base_devmode: bytes | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Render exact PDF pages for the requested pass and paint 1:1 onto the printer.

        On Windows, when a driver media type (e.g., Glossy/Matte Photo Paper) or custom
        driver DEVMODE is provided, prints directly via Win32 GDI CreateDCW with validated
        DEVMODEW so the printer driver genuinely applies the selected media/paper profile.
        """
        ordered_indices = list(page_indices)
        if reverse_order:
            ordered_indices.reverse()

        base_opts = project.print_settings.pdf_options
        pass_opts = PdfExportOptions(
            export_mode=mode,
            crop_marks=base_opts.crop_marks,
            bleed_mm=base_opts.bleed_mm,
            safe_area_mm=base_opts.safe_area_mm,
            show_safe_area=base_opts.show_safe_area,
            show_helper_lines=base_opts.show_helper_lines,
            show_page_numbers=base_opts.show_page_numbers,
            check_image_quality=base_opts.check_image_quality,
            embed_fonts=True,
        )

        pdf_bytes = self.pdf_generator.generate_sheets_pdf_bytes(
            project,
            plan,
            options=pass_opts,
            calibration=calibration,
            page_indices=ordered_indices,
            cancel_check=cancel_check,
        )
        pil_pages = render_pdf_bytes_to_pil_pages(pdf_bytes, dpi=float(render_dpi))
        job_title = f"{project.name}{(' — ' + job_suffix) if job_suffix else ''}"

        # Use Win32 GDI DEVMODE path when a media type or native driver DEVMODE is active
        if media_type_id is not None or base_devmode is not None:
            dm_bytes = build_validated_devmode(
                printer_name=printer.printerName(),
                sheet_format=plan.sheet_format,
                orientation=plan.sheet_orientation,
                copies=printer.copyCount(),
                duplex_mode=duplex_mode,
                flip_mode=project.print_settings.flip_mode,
                media_type_id=media_type_id,
                base_devmode=base_devmode,
            )
            if dm_bytes is not None:
                try:
                    print_pil_pages_win32_gdi(
                        printer_name=printer.printerName(),
                        devmode_bytes=dm_bytes,
                        pages_pil=pil_pages,
                        job_name=job_title,
                        progress_cb=progress_cb,
                        cancel_check=cancel_check,
                    )
                    return
                except InterruptedError:
                    raise
                except Exception as exc:
                    raise PrintExecutionError(str(exc)) from exc

        self._paint_images_to_printer(
            printer, pil_pages, job_name=job_title, progress_cb=progress_cb, cancel_check=cancel_check
        )

    def print_calibration_sheet(
        self,
        printer: QPrinter,
        sheet_format: SheetFormat,
        sheet_orientation: SheetOrientation,
        flip_mode: FlipMode,
        calibration: CalibrationSettings | None = None,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
        custom_back_rotation_deg: int = 0,
        side_filter: str = "both",
        render_dpi: int = 300,
    ) -> None:
        """Print front, back, or both sides of the calibration test sheet directly."""
        pdf_bytes = self.pdf_generator.generate_calibration_test_pdf_bytes(
            sheet_format=sheet_format,
            sheet_orientation=sheet_orientation,
            flip_mode=flip_mode,
            calibration=calibration,
            custom_mirror_x=custom_mirror_x,
            custom_mirror_y=custom_mirror_y,
            custom_back_rotation_deg=custom_back_rotation_deg,
            side_filter=side_filter,
        )
        pil_pages = render_pdf_bytes_to_pil_pages(pdf_bytes, dpi=float(render_dpi))
        self._paint_images_to_printer(
            printer,
            pil_pages,
            job_name=f"Postcard Print Studio — Калібрування ({side_filter})",
        )
