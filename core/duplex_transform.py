"""Mathematical coordinate transformations for double-sided (duplex) sheet printing.

Separates physical paper flipping from logical PDF page orientation so front and
back sides of every postcard slot align physically across Portrait/Landscape A4/A5
sheets, including rotated (90 deg) slots in mixed layouts and mechanical printer
calibration offsets.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from core.models.layout import LayoutPage, LayoutPlan, LayoutSlot
from core.models.printing import CalibrationSettings, FlipMode, PrintSettings


@dataclass(frozen=True)
class FlipAxisSpec:
    """Resolved 2D sheet reflection + optional custom card rotation."""

    mirror_x: bool  # Reflect X across sheet width (vertical flip axis, left <-> right)
    mirror_y: bool  # Reflect Y across sheet height (horizontal flip axis, top <-> bottom)
    extra_card_rotation_deg: int = 0  # Extra clockwise rotation (used in CUSTOM mode)


@dataclass(frozen=True)
class BackSlotPlacement:
    """Exact back-side placement derived strictly from a front LayoutSlot."""

    slot_id: str
    page_index: int
    slot_index: int
    print_order: int
    x_mm: float  # Back-sheet top-left X before calibration CTM
    y_mm: float  # Back-sheet top-left Y before calibration CTM
    width_mm: float  # Occupied box width on back sheet
    height_mm: float  # Occupied box height on back sheet
    card_width_mm: float
    card_height_mm: float
    rotation_deg: int  # Clockwise degrees in {0, 90, 180, 270}

    @property
    def center_mm(self) -> tuple[float, float]:
        return (self.x_mm + self.width_mm / 2.0, self.y_mm + self.height_mm / 2.0)


def resolve_flip_axis(
    sheet_width_mm: float,
    sheet_height_mm: float,
    flip_mode: FlipMode,
    custom_mirror_x: bool = True,
    custom_mirror_y: bool = False,
    custom_back_rotation_deg: int = 0,
) -> FlipAxisSpec:
    """Resolve physical flip behavior given logical sheet dimensions (W, H) and FlipMode.

    Physical sheet geometry:
    - Portrait (H >= W): Long edge is vertical (mirror_x=True); Short edge is horizontal (mirror_y=True).
    - Landscape (W > H): Long edge is horizontal (mirror_y=True); Short edge is vertical (mirror_x=True).
    - ROTATE_180: Physical Long-Edge flip followed by 180 deg in-plane rotation of the sheet
      (which maps (W - x, y) -> (x, H - y) in Portrait and (x, H - y) -> (W - x, y) in Landscape).
    """
    is_portrait = sheet_height_mm >= sheet_width_mm

    if flip_mode == FlipMode.LONG_EDGE:
        return FlipAxisSpec(mirror_x=is_portrait, mirror_y=not is_portrait, extra_card_rotation_deg=0)

    if flip_mode == FlipMode.SHORT_EDGE:
        return FlipAxisSpec(mirror_x=not is_portrait, mirror_y=is_portrait, extra_card_rotation_deg=0)

    if flip_mode == FlipMode.ROTATE_180:
        # Long-edge flip composed with 180 deg in-plane sheet rotation
        return FlipAxisSpec(mirror_x=not is_portrait, mirror_y=is_portrait, extra_card_rotation_deg=0)

    # FlipMode.CUSTOM
    norm_rot = (int(custom_back_rotation_deg) // 90 * 90) % 360
    return FlipAxisSpec(
        mirror_x=bool(custom_mirror_x),
        mirror_y=bool(custom_mirror_y),
        extra_card_rotation_deg=norm_rot,
    )


def card_point_to_sheet(
    u_mm: float,
    v_mm: float,
    slot_x_mm: float,
    slot_y_mm: float,
    card_w_mm: float,
    card_h_mm: float,
    rotation_deg: int,
) -> tuple[float, float]:
    """Map a card-local point (u, v) in top-left mm to top-left sheet mm coordinates.

    For rotation_deg (clockwise):
      - 0:   (x + u,            y + v)
      - 90:  (x + card_h - v,   y + u)
      - 180: (x + card_w - u,   y + card_h - v)
      - 270: (x + v,            y + card_w - u)
    """
    rot = rotation_deg % 360
    if rot == 0:
        return (slot_x_mm + u_mm, slot_y_mm + v_mm)
    if rot == 90:
        return (slot_x_mm + card_h_mm - v_mm, slot_y_mm + u_mm)
    if rot == 180:
        return (slot_x_mm + card_w_mm - u_mm, slot_y_mm + card_h_mm - v_mm)
    if rot == 270:
        return (slot_x_mm + v_mm, slot_y_mm + card_w_mm - u_mm)
    raise ValueError(f"Unsupported slot rotation angle: {rotation_deg}")


def apply_calibration_to_point(
    x_mm: float,
    y_mm: float,
    sheet_w_mm: float,
    sheet_h_mm: float,
    calibration: CalibrationSettings | None,
) -> tuple[float, float]:
    """Apply sheet-centered scale, clockwise rotation, and translation in top-left sheet mm."""
    if calibration is None:
        return (x_mm, y_mm)
    cal = calibration.clamped()
    cx = sheet_w_mm / 2.0
    cy = sheet_h_mm / 2.0
    dx = (x_mm - cx) * cal.scale_x
    dy = (y_mm - cy) * cal.scale_y
    if abs(cal.rotation_offset_deg) > 1e-6:
        rad = math.radians(cal.rotation_offset_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        rx = dx * cos_a - dy * sin_a
        ry = dx * sin_a + dy * cos_a
    else:
        rx, ry = dx, dy
    return (cx + rx + cal.horizontal_offset_mm, cy + ry + cal.vertical_offset_mm)


class DuplexTransform:
    """Transforms front-side LayoutPlan slots into exact back-side print placements."""

    @staticmethod
    def transform_slot(
        slot: LayoutSlot,
        sheet_width_mm: float,
        sheet_height_mm: float,
        flip_mode: FlipMode,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
        custom_back_rotation_deg: int = 0,
    ) -> BackSlotPlacement:
        """Compute exact back-side box and rotation for one front LayoutSlot."""
        spec = resolve_flip_axis(
            sheet_width_mm,
            sheet_height_mm,
            flip_mode,
            custom_mirror_x=custom_mirror_x,
            custom_mirror_y=custom_mirror_y,
            custom_back_rotation_deg=custom_back_rotation_deg,
        )

        x = slot.x_mm
        y = slot.y_mm
        w = slot.width_mm
        h = slot.height_mm
        r_front = slot.rotation_deg % 360

        if spec.mirror_x and not spec.mirror_y:
            # Physical reflection across vertical axis (X -> W - X)
            # Preserves top-edge of upright cards, turns 90 CW into 270 CW!
            bx = sheet_width_mm - x - w
            by = y
            br = (-r_front) % 360
        elif spec.mirror_y and not spec.mirror_x:
            # Physical reflection across horizontal axis (Y -> H - Y)
            # Turns 0 into 180, preserves 90 CW!
            bx = x
            by = sheet_height_mm - y - h
            br = (180 - r_front) % 360
        elif spec.mirror_x and spec.mirror_y:
            # Both axes mirrored (180 deg in-plane sheet rotation)
            bx = sheet_width_mm - x - w
            by = sheet_height_mm - y - h
            br = (r_front + 180) % 360
        else:
            # Neither axis mirrored (custom diagnostic mode)
            bx = x
            by = y
            br = r_front

        bw = w
        bh = h
        if spec.extra_card_rotation_deg != 0:
            br = (br + spec.extra_card_rotation_deg) % 360
            if spec.extra_card_rotation_deg in (90, 270):
                cx = bx + bw / 2.0
                cy = by + bh / 2.0
                bw, bh = bh, bw
                bx = cx - bw / 2.0
                by = cy - bh / 2.0

        return BackSlotPlacement(
            slot_id=slot.slot_id,
            page_index=slot.page_index,
            slot_index=slot.slot_index,
            print_order=slot.print_order,
            x_mm=round(bx, 4),
            y_mm=round(by, 4),
            width_mm=round(bw, 4),
            height_mm=round(bh, 4),
            card_width_mm=slot.card_width_mm,
            card_height_mm=slot.card_height_mm,
            rotation_deg=br,
        )

    @classmethod
    def transform_page(
        cls,
        page: LayoutPage,
        sheet_width_mm: float,
        sheet_height_mm: float,
        flip_mode: FlipMode,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
        custom_back_rotation_deg: int = 0,
    ) -> list[BackSlotPlacement]:
        return [
            cls.transform_slot(
                slot,
                sheet_width_mm,
                sheet_height_mm,
                flip_mode,
                custom_mirror_x=custom_mirror_x,
                custom_mirror_y=custom_mirror_y,
                custom_back_rotation_deg=custom_back_rotation_deg,
            )
            for slot in page.slots
        ]

    @classmethod
    def transform_plan_with_settings(
        cls, plan: LayoutPlan, settings: PrintSettings
    ) -> list[list[BackSlotPlacement]]:
        """Transform every page of a LayoutPlan using PrintSettings."""
        return [
            cls.transform_page(
                page,
                plan.sheet_width_mm,
                plan.sheet_height_mm,
                settings.flip_mode,
                custom_mirror_x=settings.custom_mirror_x,
                custom_mirror_y=settings.custom_mirror_y,
                custom_back_rotation_deg=settings.custom_back_rotation_deg,
            )
            for page in plan.pages
        ]

    @staticmethod
    def physical_flip_back_point_to_front_sheet(
        bx_mm: float,
        by_mm: float,
        sheet_width_mm: float,
        sheet_height_mm: float,
        flip_mode: FlipMode,
        custom_mirror_x: bool = True,
        custom_mirror_y: bool = False,
    ) -> tuple[float, float]:
        """Inverse physical paper flip: maps a point on the back sheet back into
        the front sheet's coordinate frame (as seen looking through translucent paper).

        Used both for automated mathematical verification and UI alignment check overlay.
        """
        spec = resolve_flip_axis(
            sheet_width_mm,
            sheet_height_mm,
            flip_mode,
            custom_mirror_x=custom_mirror_x,
            custom_mirror_y=custom_mirror_y,
        )
        fx = (sheet_width_mm - bx_mm) if spec.mirror_x else bx_mm
        fy = (sheet_height_mm - by_mm) if spec.mirror_y else by_mm
        return (fx, fy)

    @staticmethod
    def back_page_sequence(page_count: int, reverse_back_page_order: bool = False) -> list[int]:
        """Return ordered list of 0-based page indices for printing back pages."""
        seq = list(range(page_count))
        if reverse_back_page_order:
            seq.reverse()
        return seq
