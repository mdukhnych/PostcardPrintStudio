"""Printing, duplex flipping, PDF export, and printer calibration data models."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from config.settings import (
    DEFAULT_BLEED_MM,
    DEFAULT_CUT_SPACING_MM,
    DEFAULT_GAP_MM,
    DEFAULT_MARGIN_MM,
    DEFAULT_SAFE_AREA_MM,
    MAX_CALIBRATION_OFFSET_MM,
    MAX_CALIBRATION_ROTATION_DEG,
    MAX_CALIBRATION_SCALE,
    MIN_CALIBRATION_SCALE,
)
from core.models.layout import SheetFormat, SheetOrientation


class FlipMode(str, Enum):
    """How the user flips or the printer flips paper for two-sided printing."""

    LONG_EDGE = "long_edge"
    SHORT_EDGE = "short_edge"
    ROTATE_180 = "rotate_180"
    CUSTOM = "custom"

    def label_uk(self) -> str:
        labels = {
            FlipMode.LONG_EDGE: "Перевертання по довгому краю",
            FlipMode.SHORT_EDGE: "Перевертання по короткому краю",
            FlipMode.ROTATE_180: "Поворот аркуша на 180°",
            FlipMode.CUSTOM: "Власна орієнтація зворотної сторони",
        }
        return labels[self]

    def description_uk(self) -> str:
        descriptions = {
            FlipMode.LONG_EDGE: (
                "Переверніть аркуш як сторінку книги — навколо довшого краю паперу. "
                "Для книжкової орієнтації верх залишається вгорі, лівий і правий краї міняються місцями."
            ),
            FlipMode.SHORT_EDGE: (
                "Переверніть аркуш як блокнот — навколо коротшого краю паперу. "
                "Для книжкової орієнтації верхній і нижній краї міняються місцями."
            ),
            FlipMode.ROTATE_180: (
                "Переверніть аркуш по довгому краю та додатково розверніть на 180° "
                "перед повторною подачею в лоток принтера."
            ),
            FlipMode.CUSTOM: (
                "Ручне налаштування осі дзеркалення, повороту зворотної сторони та порядку сторінок "
                "для нестандартних моделей принтерів."
            ),
        }
        return descriptions[self]


class DuplexMode(str, Enum):
    SIMPLEX_FRONT_ONLY = "simplex"
    MANUAL_DUPLEX = "manual_duplex"
    AUTO_DUPLEX = "auto_duplex"

    def label_uk(self) -> str:
        labels = {
            DuplexMode.SIMPLEX_FRONT_ONLY: "Односторонній друк (лише лицьова)",
            DuplexMode.MANUAL_DUPLEX: "Ручний двосторонній друк",
            DuplexMode.AUTO_DUPLEX: "Автоматичний двосторонній друк (Duplex)",
        }
        return labels[self]


class PdfExportMode(str, Enum):
    COMBINED_DUPLEX = "combined_duplex"
    FRONT_ONLY = "front_only"
    BACK_ONLY = "back_only"

    def label_uk(self) -> str:
        labels = {
            PdfExportMode.COMBINED_DUPLEX: "Один PDF із двома сторонами (чергування)",
            PdfExportMode.FRONT_ONLY: "Окремий PDF лише лицьової сторони",
            PdfExportMode.BACK_ONLY: "Окремий PDF лише зворотної сторони",
        }
        return labels[self]


@dataclass
class CalibrationSettings:
    """Fine mechanical alignment compensation applied to the back side."""

    horizontal_offset_mm: float = 0.0
    vertical_offset_mm: float = 0.0
    rotation_offset_deg: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0

    def clamped(self) -> CalibrationSettings:
        return CalibrationSettings(
            horizontal_offset_mm=max(
                -MAX_CALIBRATION_OFFSET_MM,
                min(MAX_CALIBRATION_OFFSET_MM, float(self.horizontal_offset_mm)),
            ),
            vertical_offset_mm=max(
                -MAX_CALIBRATION_OFFSET_MM,
                min(MAX_CALIBRATION_OFFSET_MM, float(self.vertical_offset_mm)),
            ),
            rotation_offset_deg=max(
                -MAX_CALIBRATION_ROTATION_DEG,
                min(MAX_CALIBRATION_ROTATION_DEG, float(self.rotation_offset_deg)),
            ),
            scale_x=max(MIN_CALIBRATION_SCALE, min(MAX_CALIBRATION_SCALE, float(self.scale_x))),
            scale_y=max(MIN_CALIBRATION_SCALE, min(MAX_CALIBRATION_SCALE, float(self.scale_y))),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CalibrationSettings:
        return cls(
            horizontal_offset_mm=float(data.get("horizontal_offset_mm", 0.0)),
            vertical_offset_mm=float(data.get("vertical_offset_mm", 0.0)),
            rotation_offset_deg=float(data.get("rotation_offset_deg", 0.0)),
            scale_x=float(data.get("scale_x", 1.0)),
            scale_y=float(data.get("scale_y", 1.0)),
        ).clamped()


@dataclass
class PrinterProfile:
    """Saved calibration and feed profile for a specific Windows printer."""

    printer_name: str
    flip_mode: FlipMode = FlipMode.LONG_EDGE
    horizontal_offset: float = 0.0  # mm, kept synchronized with calibration_settings
    vertical_offset: float = 0.0  # mm
    rotation_offset: float = 0.0  # degrees
    calibration_settings: CalibrationSettings = field(default_factory=CalibrationSettings)
    reverse_back_page_order: bool = False
    custom_mirror_x: bool = True
    custom_mirror_y: bool = False
    custom_back_rotation_deg: int = 0
    notes: str = ""

    def __post_init__(self) -> None:
        # Keep top-level shortcuts and nested calibration_settings consistent
        if (
            self.calibration_settings.horizontal_offset_mm == 0.0
            and self.horizontal_offset != 0.0
        ):
            self.calibration_settings.horizontal_offset_mm = self.horizontal_offset
        else:
            self.horizontal_offset = self.calibration_settings.horizontal_offset_mm

        if (
            self.calibration_settings.vertical_offset_mm == 0.0
            and self.vertical_offset != 0.0
        ):
            self.calibration_settings.vertical_offset_mm = self.vertical_offset
        else:
            self.vertical_offset = self.calibration_settings.vertical_offset_mm

        if (
            self.calibration_settings.rotation_offset_deg == 0.0
            and self.rotation_offset != 0.0
        ):
            self.calibration_settings.rotation_offset_deg = self.rotation_offset
        else:
            self.rotation_offset = self.calibration_settings.rotation_offset_deg

        self.calibration_settings = self.calibration_settings.clamped()
        self.horizontal_offset = self.calibration_settings.horizontal_offset_mm
        self.vertical_offset = self.calibration_settings.vertical_offset_mm
        self.rotation_offset = self.calibration_settings.rotation_offset_deg

    def sync_from_calibration(self) -> None:
        self.calibration_settings = self.calibration_settings.clamped()
        self.horizontal_offset = self.calibration_settings.horizontal_offset_mm
        self.vertical_offset = self.calibration_settings.vertical_offset_mm
        self.rotation_offset = self.calibration_settings.rotation_offset_deg

    def to_dict(self) -> dict[str, Any]:
        self.sync_from_calibration()
        return {
            "printer_name": self.printer_name,
            "flip_mode": self.flip_mode.value,
            "horizontal_offset": self.horizontal_offset,
            "vertical_offset": self.vertical_offset,
            "rotation_offset": self.rotation_offset,
            "calibration_settings": self.calibration_settings.to_dict(),
            "reverse_back_page_order": self.reverse_back_page_order,
            "custom_mirror_x": self.custom_mirror_x,
            "custom_mirror_y": self.custom_mirror_y,
            "custom_back_rotation_deg": self.custom_back_rotation_deg,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrinterProfile:
        cal_data = data.get("calibration_settings")
        if cal_data is None:
            cal = CalibrationSettings(
                horizontal_offset_mm=float(data.get("horizontal_offset", 0.0)),
                vertical_offset_mm=float(data.get("vertical_offset", 0.0)),
                rotation_offset_deg=float(data.get("rotation_offset", 0.0)),
            )
        else:
            cal = CalibrationSettings.from_dict(cal_data)
        return cls(
            printer_name=str(data["printer_name"]),
            flip_mode=FlipMode(data.get("flip_mode", FlipMode.LONG_EDGE.value)),
            horizontal_offset=cal.horizontal_offset_mm,
            vertical_offset=cal.vertical_offset_mm,
            rotation_offset=cal.rotation_offset_deg,
            calibration_settings=cal,
            reverse_back_page_order=bool(data.get("reverse_back_page_order", False)),
            custom_mirror_x=bool(data.get("custom_mirror_x", True)),
            custom_mirror_y=bool(data.get("custom_mirror_y", False)),
            custom_back_rotation_deg=int(data.get("custom_back_rotation_deg", 0)),
            notes=str(data.get("notes", "")),
        )


@dataclass
class PdfExportOptions:
    """Options controlling PDF generation and prepress marks."""

    export_mode: PdfExportMode = PdfExportMode.COMBINED_DUPLEX
    crop_marks: bool = True
    bleed_mm: float = DEFAULT_BLEED_MM
    safe_area_mm: float = DEFAULT_SAFE_AREA_MM
    show_safe_area: bool = False
    show_helper_lines: bool = False
    show_page_numbers: bool = True
    check_image_quality: bool = True
    embed_fonts: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_mode": self.export_mode.value,
            "crop_marks": self.crop_marks,
            "bleed_mm": self.bleed_mm,
            "safe_area_mm": self.safe_area_mm,
            "show_safe_area": self.show_safe_area,
            "show_helper_lines": self.show_helper_lines,
            "show_page_numbers": self.show_page_numbers,
            "check_image_quality": self.check_image_quality,
            "embed_fonts": self.embed_fonts,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PdfExportOptions:
        return cls(
            export_mode=PdfExportMode(data.get("export_mode", PdfExportMode.COMBINED_DUPLEX.value)),
            crop_marks=bool(data.get("crop_marks", True)),
            bleed_mm=float(data.get("bleed_mm", DEFAULT_BLEED_MM)),
            safe_area_mm=float(data.get("safe_area_mm", DEFAULT_SAFE_AREA_MM)),
            show_safe_area=bool(data.get("show_safe_area", False)),
            show_helper_lines=bool(data.get("show_helper_lines", False)),
            show_page_numbers=bool(data.get("show_page_numbers", True)),
            check_image_quality=bool(data.get("check_image_quality", True)),
            embed_fonts=bool(data.get("embed_fonts", True)),
        )


@dataclass
class PrintSettings:
    """All sheet layout, duplex, and export settings attached to a project."""

    sheet_format: SheetFormat = SheetFormat.A4
    sheet_orientation: SheetOrientation = SheetOrientation.PORTRAIT
    total_quantity: int = 10
    margin_top_mm: float = DEFAULT_MARGIN_MM
    margin_bottom_mm: float = DEFAULT_MARGIN_MM
    margin_left_mm: float = DEFAULT_MARGIN_MM
    margin_right_mm: float = DEFAULT_MARGIN_MM
    gap_mm: float = DEFAULT_GAP_MM
    cut_spacing_mm: float = DEFAULT_CUT_SPACING_MM
    allow_rotation: bool = True
    use_printer_margins: bool = True
    selected_printer_name: str = ""
    media_type_id: int | None = None
    media_type_name: str = ""
    flip_mode: FlipMode = FlipMode.LONG_EDGE
    custom_mirror_x: bool = True
    custom_mirror_y: bool = False
    custom_back_rotation_deg: int = 0
    reverse_back_page_order: bool = False
    duplex_mode: DuplexMode = DuplexMode.MANUAL_DUPLEX
    pdf_options: PdfExportOptions = field(default_factory=PdfExportOptions)
    calibration: CalibrationSettings = field(default_factory=CalibrationSettings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet_format": self.sheet_format.value,
            "sheet_orientation": self.sheet_orientation.value,
            "total_quantity": self.total_quantity,
            "margin_top_mm": self.margin_top_mm,
            "margin_bottom_mm": self.margin_bottom_mm,
            "margin_left_mm": self.margin_left_mm,
            "margin_right_mm": self.margin_right_mm,
            "gap_mm": self.gap_mm,
            "cut_spacing_mm": self.cut_spacing_mm,
            "allow_rotation": self.allow_rotation,
            "use_printer_margins": self.use_printer_margins,
            "selected_printer_name": self.selected_printer_name,
            "media_type_id": self.media_type_id,
            "media_type_name": self.media_type_name,
            "flip_mode": self.flip_mode.value,
            "custom_mirror_x": self.custom_mirror_x,
            "custom_mirror_y": self.custom_mirror_y,
            "custom_back_rotation_deg": self.custom_back_rotation_deg,
            "reverse_back_page_order": self.reverse_back_page_order,
            "duplex_mode": self.duplex_mode.value,
            "pdf_options": self.pdf_options.to_dict(),
            "calibration": self.calibration.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrintSettings:
        return cls(
            sheet_format=SheetFormat(data.get("sheet_format", SheetFormat.A4.value)),
            sheet_orientation=SheetOrientation(
                data.get("sheet_orientation", SheetOrientation.PORTRAIT.value)
            ),
            total_quantity=max(1, int(data.get("total_quantity", 10))),
            margin_top_mm=float(data.get("margin_top_mm", DEFAULT_MARGIN_MM)),
            margin_bottom_mm=float(data.get("margin_bottom_mm", DEFAULT_MARGIN_MM)),
            margin_left_mm=float(data.get("margin_left_mm", DEFAULT_MARGIN_MM)),
            margin_right_mm=float(data.get("margin_right_mm", DEFAULT_MARGIN_MM)),
            gap_mm=float(data.get("gap_mm", DEFAULT_GAP_MM)),
            cut_spacing_mm=float(data.get("cut_spacing_mm", DEFAULT_CUT_SPACING_MM)),
            allow_rotation=bool(data.get("allow_rotation", True)),
            use_printer_margins=bool(data.get("use_printer_margins", True)),
            selected_printer_name=str(data.get("selected_printer_name", "")),
            media_type_id=(
                int(data["media_type_id"]) if data.get("media_type_id") is not None else None
            ),
            media_type_name=str(data.get("media_type_name", "")),
            flip_mode=FlipMode(data.get("flip_mode", FlipMode.LONG_EDGE.value)),
            custom_mirror_x=bool(data.get("custom_mirror_x", True)),
            custom_mirror_y=bool(data.get("custom_mirror_y", False)),
            custom_back_rotation_deg=int(data.get("custom_back_rotation_deg", 0)),
            reverse_back_page_order=bool(data.get("reverse_back_page_order", False)),
            duplex_mode=DuplexMode(data.get("duplex_mode", DuplexMode.MANUAL_DUPLEX.value)),
            pdf_options=PdfExportOptions.from_dict(data.get("pdf_options", {})),
            calibration=CalibrationSettings.from_dict(data.get("calibration", {})),
        )
