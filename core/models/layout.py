"""Layout plan data models for sheet packing and duplex synchronization."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from config.settings import ISO_PAPER_SIZES_MM


class SheetFormat(str, Enum):
    A4 = "A4"
    A5 = "A5"

    def portrait_size_mm(self) -> tuple[float, float]:
        return ISO_PAPER_SIZES_MM[self.value]


class SheetOrientation(str, Enum):
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"

    def label_uk(self) -> str:
        return "Книжкова" if self == SheetOrientation.PORTRAIT else "Альбомна"


def get_sheet_dimensions_mm(
    sheet_format: SheetFormat, orientation: SheetOrientation
) -> tuple[float, float]:
    """Return physical (width_mm, height_mm) of the sheet for the given orientation."""
    w, h = sheet_format.portrait_size_mm()
    if orientation == SheetOrientation.LANDSCAPE:
        return (h, w)
    return (w, h)


@dataclass
class PrintableArea:
    """Usable printable rectangle in top-left sheet millimeter coordinates."""

    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    margin_top_mm: float
    margin_bottom_mm: float
    margin_left_mm: float
    margin_right_mm: float
    printer_min_margins_mm: tuple[float, float, float, float] | None = None  # top, right, bottom, left

    @property
    def right_mm(self) -> float:
        return self.x_mm + self.width_mm

    @property
    def bottom_mm(self) -> float:
        return self.y_mm + self.height_mm

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if self.printer_min_margins_mm is not None:
            d["printer_min_margins_mm"] = list(self.printer_min_margins_mm)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PrintableArea:
        margins = data.get("printer_min_margins_mm")
        return cls(
            x_mm=float(data["x_mm"]),
            y_mm=float(data["y_mm"]),
            width_mm=float(data["width_mm"]),
            height_mm=float(data["height_mm"]),
            margin_top_mm=float(data["margin_top_mm"]),
            margin_bottom_mm=float(data["margin_bottom_mm"]),
            margin_left_mm=float(data["margin_left_mm"]),
            margin_right_mm=float(data["margin_right_mm"]),
            printer_min_margins_mm=tuple(float(v) for v in margins) if margins is not None else None,
        )


@dataclass
class LayoutSlot:
    """Single postcard placement on a sheet in physical top-left sheet mm coordinates.

    Front and back sides are strictly derived from the same LayoutSlot instances.
    """

    slot_id: str
    page_index: int  # 0-based sheet index
    slot_index: int  # 0-based index within page
    x_mm: float  # left edge on sheet
    y_mm: float  # top edge on sheet
    width_mm: float  # occupied width on sheet (equals card_height_mm when rotation_deg in {90, 270})
    height_mm: float  # occupied height on sheet (equals card_width_mm when rotation_deg in {90, 270})
    card_width_mm: float  # unrotated postcard width
    card_height_mm: float  # unrotated postcard height
    rotation_deg: int = 0  # clockwise rotation in degrees (0, 90, 180, 270)
    print_order: int = 0  # 1-based global card sequence number

    @property
    def right_mm(self) -> float:
        return self.x_mm + self.width_mm

    @property
    def bottom_mm(self) -> float:
        return self.y_mm + self.height_mm

    @property
    def center_mm(self) -> tuple[float, float]:
        return (self.x_mm + self.width_mm / 2.0, self.y_mm + self.height_mm / 2.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LayoutSlot:
        return cls(
            slot_id=str(data["slot_id"]),
            page_index=int(data["page_index"]),
            slot_index=int(data["slot_index"]),
            x_mm=float(data["x_mm"]),
            y_mm=float(data["y_mm"]),
            width_mm=float(data["width_mm"]),
            height_mm=float(data["height_mm"]),
            card_width_mm=float(data["card_width_mm"]),
            card_height_mm=float(data["card_height_mm"]),
            rotation_deg=int(data.get("rotation_deg", 0)),
            print_order=int(data.get("print_order", 0)),
        )


@dataclass
class LayoutPage:
    """One physical paper sheet containing placed postcard slots."""

    page_index: int
    slots: list[LayoutSlot] = field(default_factory=list)

    @property
    def page_number(self) -> int:
        return self.page_index + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "slots": [s.to_dict() for s in self.slots],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LayoutPage:
        return cls(
            page_index=int(data["page_index"]),
            slots=[LayoutSlot.from_dict(s) for s in data.get("slots", [])],
        )


@dataclass
class OptimizationResult:
    """Summary metrics from LayoutOptimizer."""

    strategy_name: str
    strategy_label_uk: str
    cards_per_sheet: int
    total_sheets: int
    total_cards: int
    sheet_area_mm2: float
    used_area_mm2: float  # area of cards on a full sheet
    waste_area_mm2: float  # unused area on a full sheet
    utilization_percent: float  # 0..100 for a full sheet
    total_waste_area_mm2: float = 0.0  # across all sheets
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OptimizationResult:
        return cls(
            strategy_name=str(data["strategy_name"]),
            strategy_label_uk=str(data["strategy_label_uk"]),
            cards_per_sheet=int(data["cards_per_sheet"]),
            total_sheets=int(data["total_sheets"]),
            total_cards=int(data["total_cards"]),
            sheet_area_mm2=float(data["sheet_area_mm2"]),
            used_area_mm2=float(data["used_area_mm2"]),
            waste_area_mm2=float(data["waste_area_mm2"]),
            utilization_percent=float(data["utilization_percent"]),
            total_waste_area_mm2=float(data.get("total_waste_area_mm2", 0.0)),
            warnings=list(data.get("warnings", [])),
        )


@dataclass
class LayoutPlan:
    """Single source of truth for sheet imposition (both front and back sides)."""

    sheet_format: SheetFormat
    sheet_orientation: SheetOrientation
    sheet_width_mm: float
    sheet_height_mm: float
    total_quantity: int
    gap_mm: float
    cut_spacing_mm: float
    bleed_mm: float
    allow_rotation: bool
    printable_area: PrintableArea
    pages: list[LayoutPage] = field(default_factory=list)
    slots: list[LayoutSlot] = field(default_factory=list)
    optimization_result: OptimizationResult | None = None

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def get_page(self, page_index: int) -> LayoutPage:
        return self.pages[page_index]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet_format": self.sheet_format.value,
            "sheet_orientation": self.sheet_orientation.value,
            "sheet_width_mm": self.sheet_width_mm,
            "sheet_height_mm": self.sheet_height_mm,
            "total_quantity": self.total_quantity,
            "gap_mm": self.gap_mm,
            "cut_spacing_mm": self.cut_spacing_mm,
            "bleed_mm": self.bleed_mm,
            "allow_rotation": self.allow_rotation,
            "printable_area": self.printable_area.to_dict(),
            "pages": [p.to_dict() for p in self.pages],
            "slots": [s.to_dict() for s in self.slots],
            "optimization_result": (
                self.optimization_result.to_dict() if self.optimization_result else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LayoutPlan:
        pages = [LayoutPage.from_dict(p) for p in data.get("pages", [])]
        slots = [LayoutSlot.from_dict(s) for s in data.get("slots", [])]
        opt = data.get("optimization_result")
        return cls(
            sheet_format=SheetFormat(data["sheet_format"]),
            sheet_orientation=SheetOrientation(data["sheet_orientation"]),
            sheet_width_mm=float(data["sheet_width_mm"]),
            sheet_height_mm=float(data["sheet_height_mm"]),
            total_quantity=int(data["total_quantity"]),
            gap_mm=float(data["gap_mm"]),
            cut_spacing_mm=float(data.get("cut_spacing_mm", 0.0)),
            bleed_mm=float(data.get("bleed_mm", 0.0)),
            allow_rotation=bool(data.get("allow_rotation", True)),
            printable_area=PrintableArea.from_dict(data["printable_area"]),
            pages=pages,
            slots=slots,
            optimization_result=OptimizationResult.from_dict(opt) if opt else None,
        )
