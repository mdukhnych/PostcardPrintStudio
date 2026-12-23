"""System and bundled TrueType font discovery with verified Ukrainian/Cyrillic support.

Provides unified font resolution for ReportLab PDF embedding (TTFont) and Pillow/Qt
canvas rendering so typography metrics are consistent across Editor, Preview, and PDF.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError

logger = logging.getLogger(__name__)

# Ukrainian alphabet verification string (includes specific Ukrainian letters Ї І Є Ґ)
UKRAINIAN_TEST_CHARS = "АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЬЮЯабвгґдеєжзиіїйклмнопрстуфхцчшщьюя"

# Known Windows TTF mappings: Family -> (regular, bold, italic, bold_italic)
WINDOWS_FONT_MAP: dict[str, tuple[str, str | None, str | None, str | None]] = {
    "Arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
    "Segoe UI": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    "Calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    "Times New Roman": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    "Georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
    "Verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
    "Tahoma": ("tahoma.ttf", "tahomabd.ttf", None, None),
    "Trebuchet MS": ("trebuc.ttf", "trebucbd.ttf", "trebucit.ttf", "trebucbi.ttf"),
    "Courier New": ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
    "Consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf"),
    "Comic Sans MS": ("comic.ttf", "comicbd.ttf", "comici.ttf", "comicz.ttf"),
    "Palatino Linotype": ("pala.ttf", "palab.ttf", "palai.ttf", "palabi.ttf"),
    "DejaVu Sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf"),
}


@dataclass(frozen=True)
class FontVariant:
    family: str
    bold: bool
    italic: bool
    ttf_path: Path
    rl_name: str
    faux_bold: bool = False
    faux_italic: bool = False


def _resource_fonts_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "resources" / "fonts"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent / "resources" / "fonts"


def _system_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    res_dir = _resource_fonts_dir()
    if res_dir.exists():
        dirs.append(res_dir)
    windir = os.environ.get("WINDIR", r"C:\Windows")
    sys_fonts = Path(windir) / "Fonts"
    if sys_fonts.exists():
        dirs.append(sys_fonts)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        user_fonts = Path(local_app) / "Microsoft" / "Windows" / "Fonts"
        if user_fonts.exists():
            dirs.append(user_fonts)
    return dirs


def _supports_ukrainian(ttf_path: Path) -> bool:
    """Verify the TTF file contains glyphs for Ukrainian Cyrillic characters."""
    try:
        font = ImageFont.truetype(str(ttf_path), size=16)
        # Check distinct Ukrainian letters specifically: Ї, І, Є, Ґ, Ж, Д
        for ch in ("Ї", "ї", "І", "і", "Є", "є", "Ґ", "ґ", "Ж", "д"):
            bbox = font.getbbox(ch)
            if bbox is None or (bbox[2] - bbox[0]) <= 0:
                return False
        return True
    except Exception:
        return False


class FontManager:
    """Discovers Cyrillic-capable TTF fonts and registers them for ReportLab & Pillow."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._families: dict[str, dict[tuple[bool, bool], Path]] = {}
        self._registered_rl: dict[tuple[str, bool, bool], FontVariant] = {}
        self._default_family: str = "Arial"
        self._discover_fonts()

    def _find_file(self, filename: str, dirs: list[Path]) -> Path | None:
        lower = filename.lower()
        for d in dirs:
            direct = d / filename
            if direct.is_file():
                return direct
            try:
                for entry in d.iterdir():
                    if entry.is_file() and entry.name.lower() == lower:
                        return entry
            except OSError:
                continue
        return None

    def _discover_fonts(self) -> None:
        dirs = _system_font_dirs()
        for family, (reg, bold, italic, bi) in WINDOWS_FONT_MAP.items():
            reg_path = self._find_file(reg, dirs)
            if reg_path is None or not _supports_ukrainian(reg_path):
                continue
            styles: dict[tuple[bool, bool], Path] = {(False, False): reg_path}
            if bold:
                p = self._find_file(bold, dirs)
                if p and _supports_ukrainian(p):
                    styles[(True, False)] = p
            if italic:
                p = self._find_file(italic, dirs)
                if p and _supports_ukrainian(p):
                    styles[(False, True)] = p
            if bi:
                p = self._find_file(bi, dirs)
                if p and _supports_ukrainian(p):
                    styles[(True, True)] = p
            self._families[family] = styles

        # Also scan any custom TTFs dropped into resources/fonts
        res_dir = _resource_fonts_dir()
        if res_dir.exists():
            for ttf in sorted(res_dir.glob("*.ttf")):
                stem = ttf.stem
                if stem not in self._families and _supports_ukrainian(ttf):
                    self._families[stem] = {(False, False): ttf}

        if "Arial" in self._families:
            self._default_family = "Arial"
        elif "Segoe UI" in self._families:
            self._default_family = "Segoe UI"
        elif self._families:
            self._default_family = next(iter(self._families))
        else:
            logger.warning("No Ukrainian-capable TrueType fonts discovered on system.")

    @property
    def default_family(self) -> str:
        return self._default_family

    def available_families(self) -> list[str]:
        return list(self._families.keys())

    def resolve_variant(self, family: str, bold: bool = False, italic: bool = False) -> FontVariant:
        """Resolve a requested family/style to a registered ReportLab TTFont variant."""
        with self._lock:
            resolved_family = family if family in self._families else self._default_family
            if resolved_family not in self._families:
                raise RuntimeError("Не знайдено жодного TrueType-шрифту з підтримкою кирилиці.")

            cache_key = (resolved_family, bold, italic)
            if cache_key in self._registered_rl:
                return self._registered_rl[cache_key]

            styles = self._families[resolved_family]
            faux_bold = False
            faux_italic = False

            if (bold, italic) in styles:
                ttf_path = styles[(bold, italic)]
            elif bold and italic:
                if (True, False) in styles:
                    ttf_path = styles[(True, False)]
                    faux_italic = True
                elif (False, True) in styles:
                    ttf_path = styles[(False, True)]
                    faux_bold = True
                else:
                    ttf_path = styles[(False, False)]
                    faux_bold = True
                    faux_italic = True
            elif bold:
                ttf_path = styles[(False, False)]
                faux_bold = True
            elif italic:
                ttf_path = styles[(False, False)]
                faux_italic = True
            else:
                ttf_path = styles[(False, False)]

            safe_id = "".join(c if c.isalnum() else "_" for c in resolved_family)
            suffix = (
                "BI" if (bold and italic) else "B" if bold else "I" if italic else "R"
            )
            rl_name = f"PPS_{safe_id}_{suffix}"

            if rl_name not in pdfmetrics.getRegisteredFontNames():
                try:
                    pdfmetrics.registerFont(TTFont(rl_name, str(ttf_path)))
                except TTFError as exc:
                    logger.error("Failed registering TTFont %s (%s): %s", rl_name, ttf_path, exc)
                    fallback = self._families[self._default_family][(False, False)]
                    rl_name = f"PPS_Fallback_{suffix}"
                    if rl_name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(rl_name, str(fallback)))
                    ttf_path = fallback

            variant = FontVariant(
                family=resolved_family,
                bold=bold,
                italic=italic,
                ttf_path=ttf_path,
                rl_name=rl_name,
                faux_bold=faux_bold,
                faux_italic=faux_italic,
            )
            self._registered_rl[cache_key] = variant
            return variant

    def get_font_metrics_ratio(self, variant: FontVariant) -> tuple[float, float]:
        """Return (ascent_ratio, descent_ratio) as fractions of font size (positive values)."""
        font = pdfmetrics.getFont(variant.rl_name)
        face = font.face
        ascent = abs(float(getattr(face, "ascent", 800))) / 1000.0
        descent = abs(float(getattr(face, "descent", -200))) / 1000.0
        if ascent <= 0.1:
            ascent = 0.8
        if descent <= 0.01:
            descent = 0.2
        return (ascent, descent)

    def measure_string_pt(
        self,
        text: str,
        variant: FontVariant,
        font_size_pt: float,
        letter_spacing_pt: float = 0.0,
    ) -> float:
        """Exact text width in typographic points matching ReportLab."""
        if not text:
            return 0.0
        base = float(pdfmetrics.stringWidth(text, variant.rl_name, font_size_pt))
        if letter_spacing_pt != 0.0 and len(text) > 1:
            base += letter_spacing_pt * (len(text) - 1)
        return max(0.0, base)

    @staticmethod
    @lru_cache(maxsize=256)
    def _load_pil_font_cached(ttf_path_str: str, size_px_int: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(ttf_path_str, size=max(1, size_px_int))

    def get_pil_font(self, variant: FontVariant, size_px: float) -> ImageFont.FreeTypeFont:
        size_int = max(1, int(round(size_px)))
        return self._load_pil_font_cached(str(variant.ttf_path), size_int)


_GLOBAL_FONT_MANAGER: FontManager | None = None
_GLOBAL_LOCK = threading.Lock()


def get_font_manager() -> FontManager:
    global _GLOBAL_FONT_MANAGER
    with _GLOBAL_LOCK:
        if _GLOBAL_FONT_MANAGER is None:
            _GLOBAL_FONT_MANAGER = FontManager()
        return _GLOBAL_FONT_MANAGER
