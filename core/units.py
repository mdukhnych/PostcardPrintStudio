"""Physical unit conversions.

All internal geometry in Postcard Print Studio is stored in millimeters (mm).
Conversions to typographic points (PDF/fonts), pixels (display/rasterization),
centimeters, and inches happen strictly through this module.
"""

from __future__ import annotations

MM_PER_INCH = 25.4
PT_PER_INCH = 72.0
MM_PER_PT = MM_PER_INCH / PT_PER_INCH  # 0.35277777777777775
PT_PER_MM = PT_PER_INCH / MM_PER_INCH  # 2.834645669291339


def mm_to_pt(mm: float) -> float:
    """Convert millimeters to PDF/typographic points (1 pt = 1/72 inch)."""
    return mm * PT_PER_MM


def pt_to_mm(pt: float) -> float:
    """Convert typographic points to millimeters."""
    return pt * MM_PER_PT


def mm_to_px(mm: float, dpi: float) -> float:
    """Convert millimeters to pixels at the given DPI."""
    return (mm / MM_PER_INCH) * dpi


def px_to_mm(px: float, dpi: float) -> float:
    """Convert pixels to millimeters at the given DPI."""
    if dpi <= 0:
        raise ValueError("DPI must be positive")
    return (px / dpi) * MM_PER_INCH


def pt_to_px(pt: float, dpi: float) -> float:
    """Convert typographic points to pixels at the given DPI."""
    return (pt / PT_PER_INCH) * dpi


def mm_to_unit(mm: float, unit: str) -> float:
    """Convert mm to display unit ('mm', 'cm', 'in')."""
    u = unit.lower()
    if u == "mm":
        return mm
    if u == "cm":
        return mm / 10.0
    if u in ("in", "inch", "inches"):
        return mm / MM_PER_INCH
    raise ValueError(f"Unsupported unit: {unit}")


def unit_to_mm(value: float, unit: str) -> float:
    """Convert value in display unit ('mm', 'cm', 'in') to mm."""
    u = unit.lower()
    if u == "mm":
        return value
    if u == "cm":
        return value * 10.0
    if u in ("in", "inch", "inches"):
        return value * MM_PER_INCH
    raise ValueError(f"Unsupported unit: {unit}")


def unit_label_uk(unit: str) -> str:
    """Return Ukrainian short label for physical unit."""
    mapping = {
        "mm": "мм",
        "cm": "см",
        "in": "дюйм",
    }
    return mapping.get(unit.lower(), "мм")


def format_length_mm(mm: float, unit: str = "mm") -> str:
    """Format a single physical length in the active display unit."""
    u = unit.lower()
    val = mm_to_unit(mm, u)
    lbl = unit_label_uk(u)
    decimals = 1 if u == "mm" else 2
    return f"{val:.{decimals}f} {lbl}"


def format_dimensions_mm(width_mm: float, height_mm: float, unit: str = "mm") -> str:
    """Format physical dimensions cleanly in the chosen unit plus exact mm when non-mm."""
    u = unit.lower()
    if u == "mm":
        return f"{width_mm:.1f} × {height_mm:.1f} мм"
    w = mm_to_unit(width_mm, u)
    h = mm_to_unit(height_mm, u)
    lbl = unit_label_uk(u)
    decimals = 2 if u == "in" else 1
    return f"{w:.{decimals}f} × {h:.{decimals}f} {lbl} ({width_mm:.1f} × {height_mm:.1f} мм)"


def format_dimensions_short_mm(width_mm: float, height_mm: float, unit: str = "mm") -> str:
    """Compact physical dimension formatting strictly in the chosen display unit."""
    u = unit.lower()
    w = mm_to_unit(width_mm, u)
    h = mm_to_unit(height_mm, u)
    lbl = unit_label_uk(u)
    decimals = 2 if u == "in" else 1
    return f"{w:.{decimals}f} × {h:.{decimals}f} {lbl}"
