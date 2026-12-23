"""Comprehensive tests for core.layout_optimizer (LayoutOptimizer)."""

from __future__ import annotations

import math

import pytest

from core.layout_optimizer import LayoutOptimizer
from core.models.layout import LayoutPlan, SheetFormat, SheetOrientation


def _assert_plan_valid(plan: LayoutPlan, min_gap: float = 0.0) -> None:
    pa = plan.printable_area
    seen_ids: set[str] = set()
    total_placed = 0

    for p_idx, page in enumerate(plan.pages):
        assert page.page_index == p_idx
        for slot in page.slots:
            assert slot.slot_id not in seen_ids
            seen_ids.add(slot.slot_id)
            total_placed += 1

            # Strictly within printable area (including bleed if any)
            assert slot.x_mm >= pa.x_mm + plan.bleed_mm - 1e-3
            assert slot.y_mm >= pa.y_mm + plan.bleed_mm - 1e-3
            assert slot.right_mm <= pa.right_mm - plan.bleed_mm + 1e-3
            assert slot.bottom_mm <= pa.bottom_mm - plan.bleed_mm + 1e-3

            # Dimensions match rotation
            if slot.rotation_deg in (0, 180):
                assert pytest.approx(slot.width_mm, abs=1e-3) == slot.card_width_mm
                assert pytest.approx(slot.height_mm, abs=1e-3) == slot.card_height_mm
            else:
                assert pytest.approx(slot.width_mm, abs=1e-3) == slot.card_height_mm
                assert pytest.approx(slot.height_mm, abs=1e-3) == slot.card_width_mm

        # Pairwise non-overlap with minimum spacing check
        slots = page.slots
        for i in range(len(slots)):
            for j in range(i + 1, len(slots)):
                a, b = slots[i], slots[j]
                sep_x = (a.right_mm + min_gap <= b.x_mm + 1e-2) or (
                    b.right_mm + min_gap <= a.x_mm + 1e-2
                )
                sep_y = (a.bottom_mm + min_gap <= b.y_mm + 1e-2) or (
                    b.bottom_mm + min_gap <= a.y_mm + 1e-2
                )
                assert sep_x or sep_y, f"Slots {a.slot_id} and {b.slot_id} overlap or violate gap"

    if plan.optimization_result and plan.optimization_result.cards_per_sheet > 0:
        assert total_placed == plan.total_quantity
        assert len(plan.slots) == plan.total_quantity


@pytest.mark.parametrize("fmt", [SheetFormat.A4, SheetFormat.A5])
@pytest.mark.parametrize("orient", [SheetOrientation.PORTRAIT, SheetOrientation.LANDSCAPE])
@pytest.mark.parametrize("card_size", [
    (50.0, 90.0),
    (70.0, 100.0),
    (90.0, 130.0),
    (100.0, 150.0),
    (105.0, 148.0),
    (100.0, 100.0),
])
def test_all_presets_across_a4_a5_orientations(
    fmt: SheetFormat, orient: SheetOrientation, card_size: tuple[float, float]
) -> None:
    opt = LayoutOptimizer()
    cw, ch = card_size
    plan = opt.optimize(
        card_width_mm=cw,
        card_height_mm=ch,
        sheet_format=fmt,
        sheet_orientation=orient,
        total_quantity=10,
        margin_top_mm=5.0,
        margin_bottom_mm=5.0,
        margin_left_mm=5.0,
        margin_right_mm=5.0,
        gap_mm=2.0,
        allow_rotation=True,
    )
    _assert_plan_valid(plan, min_gap=2.0)
    assert plan.optimization_result is not None
    # A5 with 5 mm margins gives 138x200 usable -> even 105x148 fits at least 1!
    assert plan.optimization_result.cards_per_sheet >= 1
    assert plan.optimization_result.utilization_percent > 0


def test_mixed_layout_beats_pure_grid() -> None:
    """60x95 mm on A4 Portrait (printable 200x287 mm, gap 2 mm):
    Pure portrait grid = 3x2 = 6 cards; pure landscape grid = 2x4 = 8 cards;
    Mixed guillotine / MaxRects packs 9 cards!"""
    opt = LayoutOptimizer()
    plan = opt.optimize(
        card_width_mm=60.0,
        card_height_mm=95.0,
        sheet_format=SheetFormat.A4,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=9,
        margin_top_mm=5.0,
        margin_bottom_mm=5.0,
        margin_left_mm=5.0,
        margin_right_mm=5.0,
        gap_mm=2.0,
        allow_rotation=True,
    )
    _assert_plan_valid(plan, min_gap=2.0)
    assert plan.optimization_result is not None
    assert plan.optimization_result.cards_per_sheet >= 9
    assert plan.page_count == 1
    # Verify both 0 and 90 rotations are present in mixed layout
    rotations = {s.rotation_deg for s in plan.pages[0].slots}
    assert rotations == {0, 90}


def test_indivisible_quantity_exact_last_page() -> None:
    """When 4 cards fit per sheet and user requests 10, create 3 sheets: 4, 4, 2."""
    opt = LayoutOptimizer()
    plan = opt.optimize(
        card_width_mm=90.0,
        card_height_mm=130.0,
        sheet_format=SheetFormat.A4,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=10,
        margin_top_mm=6.0,
        margin_bottom_mm=6.0,
        margin_left_mm=6.0,
        margin_right_mm=6.0,
        gap_mm=2.0,
    )
    _assert_plan_valid(plan, min_gap=2.0)
    assert plan.optimization_result is not None
    assert plan.optimization_result.cards_per_sheet == 4
    assert plan.page_count == 3
    assert [len(p.slots) for p in plan.pages] == [4, 4, 2]
    assert [s.print_order for s in plan.slots] == list(range(1, 11))


def test_determinism_and_rotation_toggle() -> None:
    opt = LayoutOptimizer()
    kwargs = dict(
        card_width_mm=65.0,
        card_height_mm=105.0,
        sheet_format=SheetFormat.A4,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=15,
        margin_top_mm=5.0,
        margin_bottom_mm=5.0,
        margin_left_mm=5.0,
        margin_right_mm=5.0,
        gap_mm=2.0,
    )
    p1 = opt.optimize(**kwargs, allow_rotation=True)
    p2 = opt.optimize(**kwargs, allow_rotation=True)
    assert p1.to_dict() == p2.to_dict()

    p_no_rot = opt.optimize(**kwargs, allow_rotation=False)
    _assert_plan_valid(p_no_rot, min_gap=2.0)
    assert all(s.rotation_deg == 0 for s in p_no_rot.slots)


def test_printer_margins_enforcement_and_warning() -> None:
    opt = LayoutOptimizer()
    plan_enforced = opt.optimize(
        card_width_mm=90.0,
        card_height_mm=130.0,
        sheet_format=SheetFormat.A4,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=4,
        margin_top_mm=1.0,
        margin_bottom_mm=1.0,
        margin_left_mm=1.0,
        margin_right_mm=1.0,
        gap_mm=2.0,
        printer_min_margins_mm=(6.0, 6.0, 6.0, 6.0),
        enforce_printer_margins=True,
    )
    assert plan_enforced.printable_area.margin_top_mm == 6.0
    assert plan_enforced.optimization_result is not None
    assert len(plan_enforced.optimization_result.warnings) >= 1
    _assert_plan_valid(plan_enforced, min_gap=2.0)


def test_oversized_postcard_returns_warning_cleanly() -> None:
    opt = LayoutOptimizer()
    plan = opt.optimize(
        card_width_mm=180.0,
        card_height_mm=220.0,
        sheet_format=SheetFormat.A5,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=5,
    )
    assert plan.page_count == 0
    assert plan.optimization_result is not None
    assert plan.optimization_result.cards_per_sheet == 0
    assert len(plan.optimization_result.warnings) >= 1


def test_bleed_and_cut_spacing_respected() -> None:
    opt = LayoutOptimizer()
    plan = opt.optimize(
        card_width_mm=70.0,
        card_height_mm=100.0,
        sheet_format=SheetFormat.A4,
        sheet_orientation=SheetOrientation.PORTRAIT,
        total_quantity=8,
        margin_top_mm=5.0,
        margin_bottom_mm=5.0,
        margin_left_mm=5.0,
        margin_right_mm=5.0,
        gap_mm=1.0,
        cut_spacing_mm=1.0,
        bleed_mm=3.0,  # forces >= 6 mm gap between adjacent trim edges
    )
    _assert_plan_valid(plan, min_gap=6.0)
    assert plan.optimization_result is not None
    assert any("виліт" in w.lower() for w in plan.optimization_result.warnings)


def test_five_block_pinwheel_packs_more_cards() -> None:
    """52x74 mm and 58x86 mm on A4 Portrait (margin=3mm, gap=1mm):
    5-Block packing beats uniform grids, 2-strip guillotine, and greedy MaxRects."""
    opt = LayoutOptimizer()
    p1 = opt.optimize(
        52.0, 74.0, SheetFormat.A4, SheetOrientation.PORTRAIT,
        total_quantity=14, margin_top_mm=3.0, margin_bottom_mm=3.0,
        margin_left_mm=3.0, margin_right_mm=3.0, gap_mm=1.0,
    )
    _assert_plan_valid(p1, min_gap=1.0)
    assert p1.optimization_result is not None
    assert p1.optimization_result.cards_per_sheet == 14
    assert p1.page_count == 1

    p2 = opt.optimize(
        58.0, 86.0, SheetFormat.A4, SheetOrientation.PORTRAIT,
        total_quantity=11, margin_top_mm=3.0, margin_bottom_mm=3.0,
        margin_left_mm=3.0, margin_right_mm=3.0, gap_mm=1.0,
    )
    _assert_plan_valid(p2, min_gap=1.0)
    assert p2.optimization_result is not None
    assert p2.optimization_result.cards_per_sheet == 11
    assert p2.page_count == 1


def test_suggest_better_packing_detects_real_gains() -> None:
    opt = LayoutOptimizer()
    # 100x150 with 6mm margins fits 2; with 3mm margins fits 3 (+50%!)
    p_loose = opt.optimize(
        100.0, 150.0, SheetFormat.A4, SheetOrientation.PORTRAIT,
        total_quantity=6, margin_top_mm=6.0, margin_bottom_mm=6.0,
        margin_left_mm=6.0, margin_right_mm=6.0, gap_mm=2.0,
    )
    assert p_loose.optimization_result is not None
    assert p_loose.optimization_result.cards_per_sheet == 2
    sug = opt.suggest_better_packing(p_loose, 100.0, 150.0, printer_min_margins_mm=(3.0, 3.0, 3.0, 3.0))
    assert sug is not None
    assert sug.suggested_cards_per_sheet == 3
    assert sug.use_printer_margins is True

    # 105x148 (A6) at 3mm fits 2; borderless 0mm fits 4 (100% of A4!)
    p_a6 = opt.optimize(
        105.0, 148.0, SheetFormat.A4, SheetOrientation.PORTRAIT,
        total_quantity=4, margin_top_mm=3.0, margin_bottom_mm=3.0,
        margin_left_mm=3.0, margin_right_mm=3.0, gap_mm=1.0,
    )
    sug_a6 = opt.suggest_better_packing(p_a6, 105.0, 148.0, printer_min_margins_mm=(3.0, 3.0, 3.0, 3.0))
    assert sug_a6 is not None
    assert sug_a6.suggested_cards_per_sheet == 4
    assert sug_a6.use_printer_margins is False
