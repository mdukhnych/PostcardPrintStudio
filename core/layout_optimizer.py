"""Deterministic multi-strategy 2D rectangle packing engine (LayoutOptimizer).

Evaluates uniform grids, mixed horizontal/vertical guillotine strips, recursive
2D Guillotine packing, and 2D MaxRects (BSSF/BLSF/BAF/BL) to maximize postcards
per sheet while preferring simpler guillotine-cuttable layouts on ties.

Produces a single LayoutPlan that serves as the sole source of truth for both
front and back sides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from core.models.layout import (
    LayoutPage,
    LayoutPlan,
    LayoutSlot,
    OptimizationResult,
    PrintableArea,
    SheetFormat,
    SheetOrientation,
    get_sheet_dimensions_mm,
)

EPS = 1e-6


@dataclass(frozen=True)
class _RectPlacement:
    """Intermediate unshifted placement inside [0..usable_w] x [0..usable_h]."""

    x: float
    y: float
    w: float
    h: float
    rotation_deg: int  # 0 or 90


@dataclass(frozen=True)
class _StrategyCandidate:
    name: str
    label_uk: str
    cuttability_score: int  # Higher means easier straight-line cutting
    placements: list[_RectPlacement]


def _pack_uniform_grid(
    usable_w: float, usable_h: float, card_w: float, card_h: float, spacing: float, rotation_deg: int
) -> list[_RectPlacement]:
    pw = card_h if rotation_deg == 90 else card_w
    ph = card_w if rotation_deg == 90 else card_h
    if pw > usable_w + EPS or ph > usable_h + EPS:
        return []
    cols = int(math.floor((usable_w + spacing + EPS) / (pw + spacing)))
    rows = int(math.floor((usable_h + spacing + EPS) / (ph + spacing)))
    if cols <= 0 or rows <= 0:
        return []
    result: list[_RectPlacement] = []
    for r in range(rows):
        y = r * (ph + spacing)
        for c in range(cols):
            x = c * (pw + spacing)
            result.append(_RectPlacement(x=x, y=y, w=pw, h=ph, rotation_deg=rotation_deg))
    return result


def _pack_mixed_horizontal_strips(
    usable_w: float, usable_h: float, card_w: float, card_h: float, spacing: float
) -> list[_RectPlacement]:
    """Exhaustive horizontal guillotine strip combinations of 0-deg and 90-deg rows,
    plus secondary right-strip packing when extra width exists."""
    step_w0, step_h0 = card_w + spacing, card_h + spacing
    step_w90, step_h90 = card_h + spacing, card_w + spacing
    bin_w = usable_w + spacing
    bin_h = usable_h + spacing

    cols0 = int(math.floor((bin_w + EPS) / step_w0))
    cols90 = int(math.floor((bin_w + EPS) / step_w90))
    max_r0 = int(math.floor((bin_h + EPS) / step_h0))

    best: list[_RectPlacement] = []

    for r0 in range(0, max_r0 + 1):
        used_h0 = r0 * step_h0
        rem_h = bin_h - used_h0
        r90 = int(math.floor((rem_h + EPS) / step_h90)) if rem_h > EPS else 0

        # Check secondary right-hand strip alongside the r0 band
        rem_w0 = bin_w - cols0 * step_w0 if r0 > 0 else 0.0
        extra_cols90 = int(math.floor((rem_w0 + EPS) / step_w90)) if r0 > 0 and rem_w0 > EPS else 0
        extra_rows90 = int(math.floor((used_h0 + EPS) / step_h90)) if extra_cols90 > 0 else 0

        # Check secondary right-hand strip alongside the r90 band
        rem_w90 = bin_w - cols90 * step_w90 if r90 > 0 else 0.0
        used_h90 = r90 * step_h90
        extra_cols0 = int(math.floor((rem_w90 + EPS) / step_w0)) if r90 > 0 and rem_w90 > EPS else 0
        extra_rows0 = int(math.floor((used_h90 + EPS) / step_h0)) if extra_cols0 > 0 else 0

        total = r0 * cols0 + r90 * cols90 + extra_cols90 * extra_rows90 + extra_cols0 * extra_rows0
        if total > len(best):
            items: list[_RectPlacement] = []
            for r in range(r0):
                for c in range(cols0):
                    items.append(
                        _RectPlacement(c * step_w0, r * step_h0, card_w, card_h, 0)
                    )
            base_x_extra90 = cols0 * step_w0
            for r in range(extra_rows90):
                for c in range(extra_cols90):
                    items.append(
                        _RectPlacement(
                            base_x_extra90 + c * step_w90, r * step_h90, card_h, card_w, 90
                        )
                    )
            base_y90 = r0 * step_h0
            for r in range(r90):
                for c in range(cols90):
                    items.append(
                        _RectPlacement(c * step_w90, base_y90 + r * step_h90, card_h, card_w, 90)
                    )
            base_x_extra0 = cols90 * step_w90
            for r in range(extra_rows0):
                for c in range(extra_cols0):
                    items.append(
                        _RectPlacement(
                            base_x_extra0 + c * step_w0,
                            base_y90 + r * step_h0,
                            card_w,
                            card_h,
                            0,
                        )
                    )
            best = items
    return best


def _pack_mixed_vertical_strips(
    usable_w: float, usable_h: float, card_w: float, card_h: float, spacing: float
) -> list[_RectPlacement]:
    """Exhaustive vertical guillotine strip combinations of 0-deg and 90-deg columns,
    plus secondary bottom-strip packing when extra height exists."""
    step_w0, step_h0 = card_w + spacing, card_h + spacing
    step_w90, step_h90 = card_h + spacing, card_w + spacing
    bin_w = usable_w + spacing
    bin_h = usable_h + spacing

    rows0 = int(math.floor((bin_h + EPS) / step_h0))
    rows90 = int(math.floor((bin_h + EPS) / step_h90))
    max_c0 = int(math.floor((bin_w + EPS) / step_w0))

    best: list[_RectPlacement] = []

    for c0 in range(0, max_c0 + 1):
        used_w0 = c0 * step_w0
        rem_w = bin_w - used_w0
        c90 = int(math.floor((rem_w + EPS) / step_w90)) if rem_w > EPS else 0

        # Secondary bottom strip under c0 band
        rem_h0 = bin_h - rows0 * step_h0 if c0 > 0 else 0.0
        extra_rows90 = int(math.floor((rem_h0 + EPS) / step_h90)) if c0 > 0 and rem_h0 > EPS else 0
        extra_cols90 = int(math.floor((used_w0 + EPS) / step_w90)) if extra_rows90 > 0 else 0

        # Secondary bottom strip under c90 band
        rem_h90 = bin_h - rows90 * step_h90 if c90 > 0 else 0.0
        used_w90 = c90 * step_w90
        extra_rows0 = int(math.floor((rem_h90 + EPS) / step_h0)) if c90 > 0 and rem_h90 > EPS else 0
        extra_cols0 = int(math.floor((used_w90 + EPS) / step_w0)) if extra_rows0 > 0 else 0

        total = c0 * rows0 + c90 * rows90 + extra_cols90 * extra_rows90 + extra_cols0 * extra_rows0
        if total > len(best):
            items: list[_RectPlacement] = []
            for c in range(c0):
                for r in range(rows0):
                    items.append(_RectPlacement(c * step_w0, r * step_h0, card_w, card_h, 0))
            base_y_extra90 = rows0 * step_h0
            for c in range(extra_cols90):
                for r in range(extra_rows90):
                    items.append(
                        _RectPlacement(
                            c * step_w90, base_y_extra90 + r * step_h90, card_h, card_w, 90
                        )
                    )
            base_x90 = c0 * step_w0
            for c in range(c90):
                for r in range(rows90):
                    items.append(
                        _RectPlacement(base_x90 + c * step_w90, r * step_h90, card_h, card_w, 90)
                    )
            base_y_extra0 = rows90 * step_h90
            for c in range(extra_cols0):
                for r in range(extra_rows0):
                    items.append(
                        _RectPlacement(
                            base_x90 + c * step_w0,
                            base_y_extra0 + r * step_h0,
                            card_w,
                            card_h,
                            0,
                        )
                    )
            best = items
    return best


def _pack_guillotine(
    usable_w: float,
    usable_h: float,
    card_w: float,
    card_h: float,
    spacing: float,
    allow_rotation: bool,
    split_horizontal_first: bool,
    prefer_rotated: bool,
) -> list[_RectPlacement]:
    """2D Guillotine BSSF bin packer (guarantees edge-to-edge recursive guillotine cuts)."""
    bin_w = usable_w + spacing
    bin_h = usable_h + spacing
    free_rects: list[tuple[float, float, float, float]] = [(0.0, 0.0, bin_w, bin_h)]
    placed: list[_RectPlacement] = []

    orientations = [(card_w + spacing, card_h + spacing, card_w, card_h, 0)]
    if allow_rotation and abs(card_w - card_h) > EPS:
        orientations.append((card_h + spacing, card_w + spacing, card_h, card_w, 90))
        if prefer_rotated:
            orientations.reverse()

    while free_rects:
        best_choice: tuple[tuple[float, float, float, float], int, tuple[float, float, float, float, int]] | None = None
        for idx, (fx, fy, fw, fh) in enumerate(free_rects):
            for ow, oh, cw, ch, rot in orientations:
                if ow <= fw + EPS and oh <= fh + EPS:
                    leftover_h = fw - ow
                    leftover_v = fh - oh
                    short_side = min(leftover_h, leftover_v)
                    long_side = max(leftover_h, leftover_v)
                    score = (short_side, long_side, fy, fx)
                    if best_choice is None or score < best_choice[0]:
                        best_choice = (score, idx, (ow, oh, cw, ch, rot))

        if best_choice is None:
            break

        _, rect_idx, (ow, oh, cw, ch, rot) = best_choice
        fx, fy, fw, fh = free_rects.pop(rect_idx)
        placed.append(_RectPlacement(fx, fy, cw, ch, rot))

        rem_w = fw - ow
        rem_h = fh - oh
        if split_horizontal_first:
            # Split horizontally: right rect has height oh, bottom rect has full width fw
            if rem_w > EPS:
                free_rects.append((fx + ow, fy, rem_w, oh))
            if rem_h > EPS:
                free_rects.append((fx, fy + oh, fw, rem_h))
        else:
            # Split vertically: bottom rect has width ow, right rect has full height fh
            if rem_h > EPS:
                free_rects.append((fx, fy + oh, ow, rem_h))
            if rem_w > EPS:
                free_rects.append((fx + ow, fy, rem_w, fh))

    return placed


def _pack_maxrects(
    usable_w: float,
    usable_h: float,
    card_w: float,
    card_h: float,
    spacing: float,
    allow_rotation: bool,
    heuristic: str,
    prefer_rotated: bool = False,
) -> list[_RectPlacement]:
    """2D MaxRects rectangle bin packer (BSSF, BLSF, BAF, BL heuristics)."""
    bin_w = usable_w + spacing
    bin_h = usable_h + spacing
    free_rects: list[tuple[float, float, float, float]] = [(0.0, 0.0, bin_w, bin_h)]
    placed: list[_RectPlacement] = []

    orientations = [(card_w + spacing, card_h + spacing, card_w, card_h, 0)]
    if allow_rotation and abs(card_w - card_h) > EPS:
        orientations.append((card_h + spacing, card_w + spacing, card_h, card_w, 90))
        if prefer_rotated:
            orientations.reverse()

    # Safety upper bound by area
    min_area = min(ow * oh for ow, oh, _, _, _ in orientations)
    max_possible = int(math.floor((bin_w * bin_h) / max(EPS, min_area))) + 2

    for _ in range(max_possible):
        best_score: tuple[float, float, float, float] | None = None
        best_rect: tuple[float, float, float, float, float, float, int] | None = None

        for fx, fy, fw, fh in free_rects:
            for ow, oh, cw, ch, rot in orientations:
                if ow <= fw + EPS and oh <= fh + EPS:
                    leftover_h = fw - ow
                    leftover_v = fh - oh
                    short_side = min(leftover_h, leftover_v)
                    long_side = max(leftover_h, leftover_v)
                    if heuristic == "BSSF":
                        score = (short_side, long_side, fy, fx)
                    elif heuristic == "BLSF":
                        score = (long_side, short_side, fy, fx)
                    elif heuristic == "BAF":
                        area_fit = fw * fh - ow * oh
                        score = (area_fit, short_side, fy, fx)
                    else:  # BL (Top-Left in Y-down coordinates)
                        score = (fy + oh, fx, short_side, long_side)

                    if best_score is None or score < best_score:
                        best_score = score
                        best_rect = (fx, fy, ow, oh, cw, ch, rot)

        if best_rect is None:
            break

        px, py, ow, oh, cw, ch, rot = best_rect
        placed.append(_RectPlacement(px, py, cw, ch, rot))

        # Split all intersecting free rectangles
        new_free: list[tuple[float, float, float, float]] = []
        for fx, fy, fw, fh in free_rects:
            # No intersection check
            if (
                px >= fx + fw - EPS
                or px + ow <= fx + EPS
                or py >= fy + fh - EPS
                or py + oh <= fy + EPS
            ):
                new_free.append((fx, fy, fw, fh))
                continue

            # Split horizontally
            if px > fx + EPS:
                new_free.append((fx, fy, px - fx, fh))
            if px + ow < fx + fw - EPS:
                new_free.append((px + ow, fy, (fx + fw) - (px + ow), fh))
            # Split vertically
            if py > fy + EPS:
                new_free.append((fx, fy, fw, py - fy))
            if py + oh < fy + fh - EPS:
                new_free.append((fx, py + oh, fw, (fy + fh) - (py + oh)))

        # Prune rectangles contained inside other free rectangles
        pruned: list[tuple[float, float, float, float]] = []
        n = len(new_free)
        for i in range(n):
            ax, ay, aw, ah = new_free[i]
            contained = False
            for j in range(n):
                if i == j:
                    continue
                bx, by, bw, bh = new_free[j]
                if (
                    ax >= bx - EPS
                    and ay >= by - EPS
                    and ax + aw <= bx + bw + EPS
                    and ay + ah <= by + bh + EPS
                ):
                    if (
                        abs(ax - bx) <= EPS
                        and abs(ay - by) <= EPS
                        and abs(aw - bw) <= EPS
                        and abs(ah - bh) <= EPS
                        and j > i
                    ):
                        continue
                    contained = True
                    break
            if not contained:
                pruned.append((ax, ay, aw, ah))
        free_rects = pruned

    return placed


@dataclass(frozen=True)
class OptimizationSuggestion:
    """Actionable suggestion when adjusting margins/gap/orientation fits more postcards per sheet."""

    message_uk: str
    margin_top_mm: float
    margin_bottom_mm: float
    margin_left_mm: float
    margin_right_mm: float
    gap_mm: float
    sheet_orientation: SheetOrientation
    use_printer_margins: bool
    current_cards_per_sheet: int
    suggested_cards_per_sheet: int
    suggested_utilization_percent: float


def _pack_five_block(
    usable_w: float, usable_h: float, card_w: float, card_h: float, spacing: float
) -> list[_RectPlacement]:
    """Exact 5-block / Pinwheel 2D pallet-loading packer (4 corner blocks + central block).

    Finds non-guillotine high-density patterns (e.g., pinwheels and nested L-blocks)
    that greedy MaxRects and 2-strip guillotine algorithms miss, while keeping all
    cards at 0 deg or 90 deg for exact duplex registration.
    """
    W = usable_w + spacing
    H = usable_h + spacing
    a = card_w + spacing
    b = card_h + spacing

    def _grid_count_and_rot(rw: float, rh: float) -> tuple[int, int]:
        if rw < min(a, b) - EPS or rh < min(a, b) - EPS:
            return (0, 0)
        c0 = int(math.floor((rw + EPS) / a)) * int(math.floor((rh + EPS) / b))
        c90 = int(math.floor((rw + EPS) / b)) * int(math.floor((rh + EPS) / a))
        if c0 >= c90:
            return (c0, 0)
        return (c90, 90)

    def _fill_block(rx: float, ry: float, rw: float, rh: float, rot: int) -> list[_RectPlacement]:
        if rw <= EPS or rh <= EPS:
            return []
        sw, sh, cw, ch = (a, b, card_w, card_h) if rot == 0 else (b, a, card_h, card_w)
        cols = int(math.floor((rw + EPS) / sw))
        rows = int(math.floor((rh + EPS) / sh))
        out: list[_RectPlacement] = []
        for r in range(rows):
            for c in range(cols):
                out.append(_RectPlacement(rx + c * sw, ry + r * sh, cw, ch, rot))
        return out

    # Homogeneous block boundaries are always integer multiples of a or b
    max_xa = int(math.floor((W + EPS) / a))
    max_xb = int(math.floor((W + EPS) / b))
    max_ya = int(math.floor((H + EPS) / a))
    max_yb = int(math.floor((H + EPS) / b))

    x1_vals = sorted({round(i * a, 5) for i in range(max_xa + 1)} | {round(j * b, 5) for j in range(max_xb + 1)})
    x2_vals = sorted({round(W - i * a, 5) for i in range(max_xa + 1)} | {round(W - j * b, 5) for j in range(max_xb + 1)})
    y1_vals = sorted({round(i * a, 5) for i in range(max_ya + 1)} | {round(j * b, 5) for j in range(max_yb + 1)})
    y2_vals = sorted({round(H - i * a, 5) for i in range(max_ya + 1)} | {round(H - j * b, 5) for j in range(max_yb + 1)})

    best_total = 0
    best_spec: tuple[str, float, float, float, float, tuple[int, int, int, int, int]] | None = None

    for x1 in x1_vals:
        for x2 in x2_vals:
            if x1 <= x2 + EPS:
                # Case A: [0..x1]x[0..y1], [x1..W]x[0..y2], [0..x2]x[y1..H], [x2..W]x[y2..H], hole [x1..x2]x[y2..y1]
                for y1 in y1_vals:
                    n1, r1 = _grid_count_and_rot(x1, y1)
                    n3, r3 = _grid_count_and_rot(x2, H - y1)
                    for y2 in y2_vals:
                        if y2 > y1 + EPS:
                            continue
                        n2, r2 = _grid_count_and_rot(W - x1, y2)
                        n4, r4 = _grid_count_and_rot(W - x2, H - y2)
                        n5, r5 = _grid_count_and_rot(x2 - x1, y1 - y2)
                        tot = n1 + n2 + n3 + n4 + n5
                        if tot > best_total:
                            best_total = tot
                            best_spec = ("A", x1, x2, y1, y2, (r1, r2, r3, r4, r5))
            if x1 >= x2 - EPS:
                # Case B: [0..x1]x[0..y1], [x1..W]x[0..y2], [0..x2]x[y1..H], [x2..W]x[y2..H], hole [x2..x1]x[y1..y2]
                for y1 in y1_vals:
                    n1, r1 = _grid_count_and_rot(x1, y1)
                    n3, r3 = _grid_count_and_rot(x2, H - y1)
                    for y2 in y2_vals:
                        if y2 < y1 - EPS:
                            continue
                        n2, r2 = _grid_count_and_rot(W - x1, y2)
                        n4, r4 = _grid_count_and_rot(W - x2, H - y2)
                        n5, r5 = _grid_count_and_rot(x1 - x2, y2 - y1)
                        tot = n1 + n2 + n3 + n4 + n5
                        if tot > best_total:
                            best_total = tot
                            best_spec = ("B", x1, x2, y1, y2, (r1, r2, r3, r4, r5))

    if best_spec is None or best_total == 0:
        return []

    kind, x1, x2, y1, y2, (r1, r2, r3, r4, r5) = best_spec
    placed: list[_RectPlacement] = []
    placed.extend(_fill_block(0.0, 0.0, x1, y1, r1))
    placed.extend(_fill_block(x1, 0.0, W - x1, y2, r2))
    placed.extend(_fill_block(0.0, y1, x2, H - y1, r3))
    placed.extend(_fill_block(x2, y2, W - x2, H - y2, r4))
    if kind == "A":
        placed.extend(_fill_block(x1, y2, x2 - x1, y1 - y2, r5))
    else:
        placed.extend(_fill_block(x2, y1, x1 - x2, y2 - y1, r5))
    return placed


def _validate_no_overlap_and_in_bounds(
    placements: list[_RectPlacement], usable_w: float, usable_h: float, spacing: float
) -> bool:
    for p in placements:
        if p.x < -1e-4 or p.y < -1e-4:
            return False
        if p.x + p.w > usable_w + 1e-4 or p.y + p.h > usable_h + 1e-4:
            return False
    n = len(placements)
    for i in range(n):
        a = placements[i]
        for j in range(i + 1, n):
            b = placements[j]
            sep_x = (a.x + a.w + spacing <= b.x + 1e-3) or (b.x + b.w + spacing <= a.x + 1e-3)
            sep_y = (a.y + a.h + spacing <= b.y + 1e-3) or (b.y + b.h + spacing <= a.y + 1e-3)
            if not (sep_x or sep_y):
                return False
    return True


class LayoutOptimizer:
    """Deterministic multi-strategy sheet imposition optimizer."""

    def optimize(
        self,
        card_width_mm: float,
        card_height_mm: float,
        sheet_format: SheetFormat,
        sheet_orientation: SheetOrientation,
        total_quantity: int,
        margin_top_mm: float = 6.0,
        margin_bottom_mm: float = 6.0,
        margin_left_mm: float = 6.0,
        margin_right_mm: float = 6.0,
        gap_mm: float = 2.0,
        cut_spacing_mm: float = 0.0,
        bleed_mm: float = 0.0,
        allow_rotation: bool = True,
        printer_min_margins_mm: tuple[float, float, float, float] | None = None,  # top, right, bottom, left
        enforce_printer_margins: bool = True,
    ) -> LayoutPlan:
        """Compute optimal deterministic LayoutPlan for the specified parameters."""
        if card_width_mm <= 0 or card_height_mm <= 0:
            raise ValueError("Розмір листівки повинен бути додатнім.")
        if total_quantity < 1:
            raise ValueError("Кількість листівок має бути щонайменше 1.")

        sheet_w, sheet_h = get_sheet_dimensions_mm(sheet_format, sheet_orientation)
        warnings: list[str] = []

        m_top = max(0.0, float(margin_top_mm))
        m_bottom = max(0.0, float(margin_bottom_mm))
        m_left = max(0.0, float(margin_left_mm))
        m_right = max(0.0, float(margin_right_mm))

        if printer_min_margins_mm is not None:
            pt, pr, pb, pl = (max(0.0, float(v)) for v in printer_min_margins_mm)
            exceeds = (m_top < pt - EPS) or (m_right < pr - EPS) or (m_bottom < pb - EPS) or (m_left < pl - EPS)
            if exceeds:
                if enforce_printer_margins:
                    m_top = max(m_top, pt)
                    m_right = max(m_right, pr)
                    m_bottom = max(m_bottom, pb)
                    m_left = max(m_left, pl)
                    warnings.append(
                        "Поля автоматично збільшено до мінімальної друкованої області обраного принтера."
                    )
                else:
                    warnings.append(
                        "Увага: задані поля менші за непридатну для друку область принтера — "
                        "краї листівок можуть бути обрізані!"
                    )

        bleed = max(0.0, float(bleed_mm))
        base_gap = max(0.0, float(gap_mm)) + max(0.0, float(cut_spacing_mm))
        effective_spacing = base_gap
        if bleed > 0.0 and effective_spacing < 2.0 * bleed - EPS:
            effective_spacing = 2.0 * bleed
            warnings.append(
                f"Проміжок між листівками збільшено до {effective_spacing:.1f} мм, "
                f"щоб виліт під обріз ({bleed:.1f} мм) не накладався."
            )

        printable_w = max(0.0, sheet_w - m_left - m_right)
        printable_h = max(0.0, sheet_h - m_top - m_bottom)
        printable_area = PrintableArea(
            x_mm=m_left,
            y_mm=m_top,
            width_mm=printable_w,
            height_mm=printable_h,
            margin_top_mm=m_top,
            margin_bottom_mm=m_bottom,
            margin_left_mm=m_left,
            margin_right_mm=m_right,
            printer_min_margins_mm=printer_min_margins_mm,
        )

        # Reserve bleed around the outer perimeter inside the printable area
        usable_w = max(0.0, printable_w - 2.0 * bleed)
        usable_h = max(0.0, printable_h - 2.0 * bleed)

        candidates: list[_StrategyCandidate] = []

        # 1. Pure portrait (0 deg)
        p0 = _pack_uniform_grid(usable_w, usable_h, card_width_mm, card_height_mm, effective_spacing, 0)
        if p0:
            candidates.append(
                _StrategyCandidate("portrait_grid", "Рівномірна сітка (вертикальна)", 5, p0)
            )

        is_square = abs(card_width_mm - card_height_mm) <= EPS

        # 2. Pure landscape (90 deg)
        if allow_rotation and not is_square:
            p90 = _pack_uniform_grid(usable_w, usable_h, card_width_mm, card_height_mm, effective_spacing, 90)
            if p90:
                candidates.append(
                    _StrategyCandidate("landscape_grid", "Рівномірна сітка (поворот 90°)", 5, p90)
                )

            # 3. Mixed horizontal guillotine strips
            mh = _pack_mixed_horizontal_strips(usable_w, usable_h, card_width_mm, card_height_mm, effective_spacing)
            if mh:
                candidates.append(
                    _StrategyCandidate("mixed_horizontal_strips", "Змішане компонування (горизонтальні смуги)", 4, mh)
                )

            # 4. Mixed vertical guillotine strips
            mv = _pack_mixed_vertical_strips(usable_w, usable_h, card_width_mm, card_height_mm, effective_spacing)
            if mv:
                candidates.append(
                    _StrategyCandidate("mixed_vertical_strips", "Змішане компонування (вертикальні смуги)", 4, mv)
                )

            # 5. Recursive 2D Guillotine variants
            for split_h in (True, False):
                for pref_rot in (False, True):
                    g = _pack_guillotine(
                        usable_w, usable_h, card_width_mm, card_height_mm,
                        effective_spacing, allow_rotation=True,
                        split_horizontal_first=split_h, prefer_rotated=pref_rot,
                    )
                    if g:
                        candidates.append(
                            _StrategyCandidate("guillotine_2d", "Змішане компонування (Guillotine)", 3, g)
                        )

            # 6. Exact 5-Block / Pinwheel non-guillotine packer
            fb = _pack_five_block(usable_w, usable_h, card_width_mm, card_height_mm, effective_spacing)
            if fb:
                candidates.append(
                    _StrategyCandidate("five_block_pinwheel", "Щільне 5-блокове пакування (Pinwheel)", 2, fb)
                )

            # 7. 2D MaxRects variants (BSSF, BLSF, BAF, BL)
            for heur in ("BSSF", "BLSF", "BAF", "BL"):
                for pref_rot in (False, True):
                    mr = _pack_maxrects(
                        usable_w, usable_h, card_width_mm, card_height_mm,
                        effective_spacing, allow_rotation=True,
                        heuristic=heur, prefer_rotated=pref_rot,
                    )
                    if mr:
                        candidates.append(
                            _StrategyCandidate(f"maxrects_{heur.lower()}", f"Оптимальне пакування (MaxRects {heur})", 1, mr)
                        )

        # Keep only strictly valid candidates
        valid_candidates = [
            c
            for c in candidates
            if _validate_no_overlap_and_in_bounds(c.placements, usable_w, usable_h, effective_spacing)
        ]

        sheet_area = sheet_w * sheet_h

        if not valid_candidates:
            warnings.append(
                f"Листівка розміром {card_width_mm:.1f} × {card_height_mm:.1f} мм не поміщається "
                f"у друковану область аркуша {sheet_format.value} ({printable_w:.1f} × {printable_h:.1f} мм). "
                "Зменшіть поля, змініть формат на A4 або зменшіть розмір листівки."
            )
            opt = OptimizationResult(
                strategy_name="none",
                strategy_label_uk="Не поміщається на аркуш",
                cards_per_sheet=0,
                total_sheets=0,
                total_cards=total_quantity,
                sheet_area_mm2=sheet_area,
                used_area_mm2=0.0,
                waste_area_mm2=sheet_area,
                utilization_percent=0.0,
                total_waste_area_mm2=0.0,
                warnings=warnings,
            )
            return LayoutPlan(
                sheet_format=sheet_format,
                sheet_orientation=sheet_orientation,
                sheet_width_mm=sheet_w,
                sheet_height_mm=sheet_h,
                total_quantity=total_quantity,
                gap_mm=gap_mm,
                cut_spacing_mm=cut_spacing_mm,
                bleed_mm=bleed,
                allow_rotation=allow_rotation,
                printable_area=printable_area,
                pages=[],
                slots=[],
                optimization_result=opt,
            )

        def _candidate_rank(c: _StrategyCandidate) -> tuple[int, int, int, float]:
            count = len(c.placements)
            unrotated = sum(1 for p in c.placements if p.rotation_deg == 0)
            max_x = max(p.x + p.w for p in c.placements)
            max_y = max(p.y + p.h for p in c.placements)
            bbox_area = max_x * max_y
            # Higher tuple is better
            return (count, c.cuttability_score, unrotated, -round(bbox_area, 4))

        best = max(valid_candidates, key=_candidate_rank)

        # Center the packed block inside the usable area
        block_w = max(p.x + p.w for p in best.placements)
        block_h = max(p.y + p.h for p in best.placements)
        shift_x = m_left + bleed + max(0.0, (usable_w - block_w) / 2.0)
        shift_y = m_top + bleed + max(0.0, (usable_h - block_h) / 2.0)

        # Sort template slots in deterministic reading order (top-to-bottom, left-to-right)
        template_sorted = sorted(
            best.placements, key=lambda p: (round(p.y, 3), round(p.x, 3))
        )

        cards_per_sheet = len(template_sorted)
        total_sheets = math.ceil(total_quantity / cards_per_sheet)

        pages: list[LayoutPage] = []
        all_slots: list[LayoutSlot] = []
        card_counter = 0

        for page_idx in range(total_sheets):
            remaining = total_quantity - card_counter
            count_on_page = min(cards_per_sheet, remaining)
            page_slots: list[LayoutSlot] = []

            for slot_idx in range(count_on_page):
                p = template_sorted[slot_idx]
                card_counter += 1
                slot = LayoutSlot(
                    slot_id=f"P{page_idx + 1:02d}-S{slot_idx + 1:02d}",
                    page_index=page_idx,
                    slot_index=slot_idx,
                    x_mm=round(shift_x + p.x, 4),
                    y_mm=round(shift_y + p.y, 4),
                    width_mm=round(p.w, 4),
                    height_mm=round(p.h, 4),
                    card_width_mm=round(card_width_mm, 4),
                    card_height_mm=round(card_height_mm, 4),
                    rotation_deg=p.rotation_deg,
                    print_order=card_counter,
                )
                page_slots.append(slot)
                all_slots.append(slot)

            pages.append(LayoutPage(page_index=page_idx, slots=page_slots))

        card_area = card_width_mm * card_height_mm
        used_area_full_sheet = cards_per_sheet * card_area
        waste_area_full_sheet = max(0.0, sheet_area - used_area_full_sheet)
        utilization_pct = (used_area_full_sheet / sheet_area) * 100.0 if sheet_area > 0 else 0.0
        total_waste_all_sheets = max(0.0, total_sheets * sheet_area - total_quantity * card_area)

        opt = OptimizationResult(
            strategy_name=best.name,
            strategy_label_uk=best.label_uk,
            cards_per_sheet=cards_per_sheet,
            total_sheets=total_sheets,
            total_cards=total_quantity,
            sheet_area_mm2=round(sheet_area, 2),
            used_area_mm2=round(used_area_full_sheet, 2),
            waste_area_mm2=round(waste_area_full_sheet, 2),
            utilization_percent=round(utilization_pct, 2),
            total_waste_area_mm2=round(total_waste_all_sheets, 2),
            warnings=warnings,
        )

        return LayoutPlan(
            sheet_format=sheet_format,
            sheet_orientation=sheet_orientation,
            sheet_width_mm=sheet_w,
            sheet_height_mm=sheet_h,
            total_quantity=total_quantity,
            gap_mm=gap_mm,
            cut_spacing_mm=cut_spacing_mm,
            bleed_mm=bleed,
            allow_rotation=allow_rotation,
            printable_area=printable_area,
            pages=pages,
            slots=all_slots,
            optimization_result=opt,
        )

    def suggest_better_packing(
        self,
        current_plan: LayoutPlan,
        card_width_mm: float,
        card_height_mm: float,
        printer_min_margins_mm: tuple[float, float, float, float] | None = None,
    ) -> OptimizationSuggestion | None:
        """Analyze whether safe tighter margins, smaller gap, orientation swap, or borderless
        printing can pack strictly more postcards onto each sheet."""
        cur_opt = current_plan.optimization_result
        cur_count = cur_opt.cards_per_sheet if cur_opt else 0
        pa = current_plan.printable_area

        # Real printer floor (rounded up slightly by 0.1 mm for crisp safe rounding)
        if printer_min_margins_mm is not None:
            pt, pr, pb, pl = (round(max(0.0, float(v)), 1) for v in printer_min_margins_mm)
        else:
            pt = pr = pb = pl = 3.0

        other_orient = (
            SheetOrientation.LANDSCAPE
            if current_plan.sheet_orientation == SheetOrientation.PORTRAIT
            else SheetOrientation.PORTRAIT
        )

        # Ordered from least intrusive change to most aggressive (borderless)
        trials: list[tuple[str, float, float, float, float, float, SheetOrientation, bool]] = [
            # 1. Swap sheet orientation with current margins/gap
            (
                f"Зміна орієнтації аркуша на «{other_orient.label_uk()}»",
                pa.margin_top_mm, pa.margin_bottom_mm, pa.margin_left_mm, pa.margin_right_mm,
                current_plan.gap_mm, other_orient, True,
            ),
            # 2. Safe printer minimum margins with current gap
            (
                f"Мінімальні безпечні поля принтера ({max(pt, pr, pb, pl):.1f} мм)",
                pt, pb, pl, pr, current_plan.gap_mm, current_plan.sheet_orientation, True,
            ),
            # 3. Safe printer minimum margins + 1.0 mm gap
            (
                f"Мінімальні поля ({max(pt, pr, pb, pl):.1f} мм) і проміжок 1.0 мм",
                pt, pb, pl, pr, min(1.0, current_plan.gap_mm), current_plan.sheet_orientation, True,
            ),
            # 4. Safe printer minimum margins + 0 mm gap (shared cutting line)
            (
                f"Мінімальні поля ({max(pt, pr, pb, pl):.1f} мм) і спільна лінія різу (проміжок 0 мм)",
                pt, pb, pl, pr, 0.0, current_plan.sheet_orientation, True,
            ),
            # 5. Borderless 0 mm margins + 0 mm gap (for photo printers like Epson L8050)
            (
                "Режим без полів (0 мм) і проміжок 0 мм",
                0.0, 0.0, 0.0, 0.0, 0.0, current_plan.sheet_orientation, False,
            ),
        ]

        best_safe: OptimizationSuggestion | None = None
        best_borderless: OptimizationSuggestion | None = None

        for desc, mt, mb, ml, mr, g, orient, enforce in trials:
            trial_plan = self.optimize(
                card_width_mm=card_width_mm,
                card_height_mm=card_height_mm,
                sheet_format=current_plan.sheet_format,
                sheet_orientation=orient,
                total_quantity=max(1, current_plan.total_quantity),
                margin_top_mm=mt,
                margin_bottom_mm=mb,
                margin_left_mm=ml,
                margin_right_mm=mr,
                gap_mm=g,
                cut_spacing_mm=current_plan.cut_spacing_mm,
                bleed_mm=current_plan.bleed_mm,
                allow_rotation=current_plan.allow_rotation,
                printer_min_margins_mm=printer_min_margins_mm if enforce else None,
                enforce_printer_margins=enforce,
            )
            t_opt = trial_plan.optimization_result
            if t_opt is None or t_opt.cards_per_sheet <= cur_count:
                continue

            diff = t_opt.cards_per_sheet - cur_count
            cand = OptimizationSuggestion(
                message_uk=(
                    f"{desc} дозволить розмістити {t_opt.cards_per_sheet} шт. замість {cur_count} "
                    f"(+{diff} на аркуші, {t_opt.utilization_percent:.0f}% площі)."
                ),
                margin_top_mm=mt,
                margin_bottom_mm=mb,
                margin_left_mm=ml,
                margin_right_mm=mr,
                gap_mm=g,
                sheet_orientation=orient,
                use_printer_margins=enforce,
                current_cards_per_sheet=cur_count,
                suggested_cards_per_sheet=t_opt.cards_per_sheet,
                suggested_utilization_percent=t_opt.utilization_percent,
            )
            if enforce:
                if (
                    best_safe is None
                    or cand.suggested_cards_per_sheet > best_safe.suggested_cards_per_sheet
                ):
                    best_safe = cand
            else:
                if (
                    best_borderless is None
                    or cand.suggested_cards_per_sheet > best_borderless.suggested_cards_per_sheet
                ):
                    best_borderless = cand

        # Prefer safe hardware-margin improvement first; offer borderless only when it beats safe!
        if best_safe is not None:
            return best_safe
        return best_borderless
