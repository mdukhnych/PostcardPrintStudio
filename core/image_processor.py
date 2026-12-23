"""Image loading, asset management, geometric fit/crop calculations, and DPI quality analysis."""

from __future__ import annotations

import hashlib
import io
import logging
import shutil
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from config.settings import (
    ISO_PAPER_SIZES_MM,
    LOW_PRINT_DPI,
    MAX_POSTCARD_MM,
    MIN_POSTCARD_MM,
    SUPPORTED_IMAGE_EXTENSIONS,
    TARGET_PRINT_DPI,
    WARNING_PRINT_DPI,
)
from core.models.postcard import CropRect, HorizontalAlign, ImageFitMode, VerticalAlign
from core.units import MM_PER_INCH

logger = logging.getLogger(__name__)

# Allow high-resolution print artwork (~200 MP) while still preventing zip-bomb OOM
Image.MAX_IMAGE_PIXELS = 200_000_000


class ImageLoadError(Exception):
    """Raised when an image file is missing, unsupported, or corrupted."""


@dataclass(frozen=True)
class ImageMetadata:
    asset_id: str
    source_name: str
    width_px: int
    height_px: int
    format_name: str
    mode: str
    file_size_bytes: int
    dpi_x: float | None = None
    dpi_y: float | None = None


@dataclass(frozen=True)
class AutoPostcardSize:
    """Result of computing physical postcard dimensions (mm) from a front image."""

    width_mm: float
    height_mm: float
    source_dpi_x: float
    source_dpi_y: float
    used_embedded_dpi: bool
    clamped: bool


_MIN_EMBEDDED_PRINT_DPI = 120.0
_MAX_EMBEDDED_PRINT_DPI = 2400.0
_OVERSIZED_AUTO_LONG_SIDE_MM = 150.0


def _snap_mm(val: float) -> float:
    """Snap values within ~1 pixel @ 300 DPI (0.08 mm) of an integer mm to exact integer mm."""
    nearest = round(val)
    if abs(val - nearest) <= 0.08:
        return float(nearest)
    return round(val, 1)


def compute_auto_postcard_size_mm(
    width_px: int,
    height_px: int,
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    fallback_dpi: float = TARGET_PRINT_DPI,
    min_mm: float = MIN_POSTCARD_MM,
    max_mm: float = MAX_POSTCARD_MM,
    oversized_long_side_mm: float = _OVERSIZED_AUTO_LONG_SIDE_MM,
) -> AutoPostcardSize:
    """Compute physical postcard dimensions (mm) matching an uploaded front image.

    Rules:
    1. If the image carries genuine print DPI metadata (120..2400 DPI, excluding generic
       screen/camera defaults like 72/96 DPI), convert pixels using that DPI.
    2. Otherwise convert pixels at standard print resolution (`fallback_dpi`, 300 DPI).
    3. Snap near-integer metric print dimensions (within ±0.08 mm) so standard designs
       like 100×150 mm (1181×1772 px @ 300 DPI) match presets cleanly.
    4. If the resulting physical size cannot fit on A4 (210×297 mm) or exceeds `max_mm`
       (e.g., 12MP–24MP phone/DSLR photos), scale proportionally to `oversized_long_side_mm`
       preserving exact image aspect ratio.
    5. Ensure both sides lie within `[min_mm, max_mm]` preserving aspect ratio as closely
       as possible.
    """
    w_px = max(1, int(width_px))
    h_px = max(1, int(height_px))

    has_print_dpi = (
        dpi_x is not None
        and dpi_y is not None
        and _MIN_EMBEDDED_PRINT_DPI <= dpi_x <= _MAX_EMBEDDED_PRINT_DPI
        and _MIN_EMBEDDED_PRINT_DPI <= dpi_y <= _MAX_EMBEDDED_PRINT_DPI
    )
    if has_print_dpi:
        eff_dx = float(dpi_x)  # type: ignore[arg-type]
        eff_dy = float(dpi_y)  # type: ignore[arg-type]
    else:
        eff_dx = float(fallback_dpi)
        eff_dy = float(fallback_dpi)

    raw_w = (w_px / eff_dx) * MM_PER_INCH
    raw_h = (h_px / eff_dy) * MM_PER_INCH
    aspect = raw_w / raw_h if raw_h > 0 else 1.0

    # A4 physical sheet bounds (portrait or landscape)
    a4_short, a4_long = ISO_PAPER_SIZES_MM["A4"]
    max_sheet_short = min(a4_short, max_mm)
    max_sheet_long = min(a4_long, max_mm)

    clamped = False
    w_mm, h_mm = raw_w, raw_h

    # Check sheet bounds using snapped values so exact A4 (210.0x297.0) isn't falsely flagged,
    # while keeping exact unrounded raw_w/raw_h for any proportional scaling below.
    cand_w = _snap_mm(raw_w)
    cand_h = _snap_mm(raw_h)

    if min(cand_w, cand_h) > max_sheet_short + 0.01 or max(cand_w, cand_h) > max_sheet_long + 0.01:
        # Oversized (typically high-MP camera photo) -> preserve exact aspect at standard postcard scale
        clamped = True
        target_long = max(min_mm, min(oversized_long_side_mm, max_sheet_long))
        if aspect >= 1.0:
            w_mm = target_long
            h_mm = w_mm / aspect
        else:
            h_mm = target_long
            w_mm = h_mm * aspect

    # Ensure minimum postcard size while preserving exact unrounded aspect ratio
    if min(w_mm, h_mm) < min_mm:
        clamped = True
        scale = min_mm / max(1e-6, min(w_mm, h_mm))
        w_mm *= scale
        h_mm *= scale

    # Final hard clamp to [min_mm, max_mm] (only hits extreme panoramas like 20:1)
    if w_mm > max_mm + 0.08 or h_mm > max_mm + 0.08:
        clamped = True
        scale = max_mm / max(w_mm, h_mm)
        w_mm = max(min_mm, w_mm * scale)
        h_mm = max(min_mm, h_mm * scale)

    w_mm = max(min_mm, min(max_mm, _snap_mm(w_mm)))
    h_mm = max(min_mm, min(max_mm, _snap_mm(h_mm)))

    return AutoPostcardSize(
        width_mm=w_mm,
        height_mm=h_mm,
        source_dpi_x=eff_dx,
        source_dpi_y=eff_dy,
        used_embedded_dpi=has_print_dpi,
        clamped=clamped,
    )


@dataclass(frozen=True)
class QualityAssessment:
    effective_dpi_x: float
    effective_dpi_y: float
    effective_dpi: float
    level: str  # "good", "acceptable", "warning", "low"
    message_uk: str


@dataclass(frozen=True)
class ImagePlacement:
    """Exact shared geometry for placing an image inside a physical mm target rectangle."""

    crop_box_px: tuple[int, int, int, int]  # (left, top, right, bottom) in source image pixels
    dest_x_mm: float  # destination image top-left X on postcard (may exceed clip rect in FILL)
    dest_y_mm: float  # destination image top-left Y on postcard
    dest_w_mm: float  # destination rendered width in mm
    dest_h_mm: float  # destination rendered height in mm
    clip_x_mm: float
    clip_y_mm: float
    clip_w_mm: float
    clip_h_mm: float
    quality: QualityAssessment


def assess_dpi_quality(
    src_px_w: float,
    src_px_h: float,
    dest_w_mm: float,
    dest_h_mm: float,
) -> QualityAssessment:
    """Compute true effective print DPI without artificial upscaling claims."""
    if dest_w_mm <= 0 or dest_h_mm <= 0 or src_px_w <= 0 or src_px_h <= 0:
        return QualityAssessment(0.0, 0.0, 0.0, "low", "Неможливо визначити роздільну здатність.")

    dpi_x = src_px_w / (dest_w_mm / MM_PER_INCH)
    dpi_y = src_px_h / (dest_h_mm / MM_PER_INCH)
    eff = min(dpi_x, dpi_y)

    if eff >= TARGET_PRINT_DPI - 1.0:
        return QualityAssessment(
            dpi_x,
            dpi_y,
            eff,
            "good",
            f"Відмінна якість друку ({eff:.0f} DPI ≥ 300 DPI).",
        )
    if eff >= WARNING_PRINT_DPI:
        return QualityAssessment(
            dpi_x,
            dpi_y,
            eff,
            "acceptable",
            f"Допустима якість ({eff:.0f} DPI). Рекомендовано 300 DPI для максимальної чіткості.",
        )
    if eff >= LOW_PRINT_DPI:
        return QualityAssessment(
            dpi_x,
            dpi_y,
            eff,
            "warning",
            f"Понижена якість ({eff:.0f} DPI < 300 DPI). Можлива легка розмитість при друці.",
        )
    return QualityAssessment(
        dpi_x,
        dpi_y,
        eff,
        "low",
        f"Низька роздільна здатність ({eff:.0f} DPI)! Зображення буде пікселізованим. "
        "Рекомендується замінити на якісніше або зменшити фізичний розмір.",
    )


def compute_image_placement(
    src_w_px: int,
    src_h_px: int,
    box_x_mm: float,
    box_y_mm: float,
    box_w_mm: float,
    box_h_mm: float,
    fit_mode: ImageFitMode,
    zoom: float = 1.0,
    offset_x_mm: float = 0.0,
    offset_y_mm: float = 0.0,
    crop_rect: CropRect | None = None,
    h_align: HorizontalAlign = HorizontalAlign.CENTER,
    v_align: VerticalAlign = VerticalAlign.MIDDLE,
) -> ImagePlacement:
    """Compute exact source crop + destination mm box for Fill / Fit / Stretch / Custom Crop.

    Shared by both CanvasRenderer and PdfGenerator so geometry is 100% identical.
    """
    zoom = max(0.1, float(zoom))
    crop = (crop_rect or CropRect()).clamped()

    if fit_mode == ImageFitMode.CUSTOM_CROP:
        c_left = int(round(crop.x * src_w_px))
        c_top = int(round(crop.y * src_h_px))
        c_right = max(c_left + 1, int(round((crop.x + crop.w) * src_w_px)))
        c_bottom = max(c_top + 1, int(round((crop.y + crop.h) * src_h_px)))
        c_right = min(src_w_px, c_right)
        c_bottom = min(src_h_px, c_bottom)
        crop_box = (c_left, c_top, c_right, c_bottom)
    else:
        crop_box = (0, 0, src_w_px, src_h_px)

    eff_w_px = max(1, crop_box[2] - crop_box[0])
    eff_h_px = max(1, crop_box[3] - crop_box[1])
    img_aspect = eff_w_px / eff_h_px
    box_aspect = box_w_mm / box_h_mm if box_h_mm > 0 else 1.0

    if fit_mode == ImageFitMode.STRETCH:
        dest_w = box_w_mm * zoom
        dest_h = box_h_mm * zoom
    elif fit_mode in (ImageFitMode.FILL, ImageFitMode.CUSTOM_CROP):
        if img_aspect >= box_aspect:
            # Image is wider -> match height, crop left/right
            dest_h = box_h_mm * zoom
            dest_w = dest_h * img_aspect
        else:
            # Image is taller -> match width, crop top/bottom
            dest_w = box_w_mm * zoom
            dest_h = dest_w / img_aspect
    else:  # ImageFitMode.FIT
        if img_aspect >= box_aspect:
            dest_w = box_w_mm * zoom
            dest_h = dest_w / img_aspect
        else:
            dest_h = box_h_mm * zoom
            dest_w = dest_h * img_aspect

    # Alignment inside box
    if h_align == HorizontalAlign.LEFT:
        dest_x = box_x_mm
    elif h_align == HorizontalAlign.RIGHT:
        dest_x = box_x_mm + (box_w_mm - dest_w)
    else:
        dest_x = box_x_mm + (box_w_mm - dest_w) / 2.0

    if v_align == VerticalAlign.TOP:
        dest_y = box_y_mm
    elif v_align == VerticalAlign.BOTTOM:
        dest_y = box_y_mm + (box_h_mm - dest_h)
    else:
        dest_y = box_y_mm + (box_h_mm - dest_h) / 2.0

    dest_x += offset_x_mm
    dest_y += offset_y_mm

    quality = assess_dpi_quality(eff_w_px, eff_h_px, dest_w, dest_h)
    return ImagePlacement(
        crop_box_px=crop_box,
        dest_x_mm=dest_x,
        dest_y_mm=dest_y,
        dest_w_mm=dest_w,
        dest_h_mm=dest_h,
        clip_x_mm=box_x_mm,
        clip_y_mm=box_y_mm,
        clip_w_mm=box_w_mm,
        clip_h_mm=box_h_mm,
        quality=quality,
    )


def _extract_raw_dpi(raw: Image.Image) -> tuple[float | None, float | None]:
    """Extract horizontal/vertical DPI from PIL image info or EXIF tags before conversion."""
    dpi_x: float | None = None
    dpi_y: float | None = None

    info_dpi = raw.info.get("dpi")
    if isinstance(info_dpi, (tuple, list)) and len(info_dpi) >= 2:
        try:
            dx = float(info_dpi[0])
            dy = float(info_dpi[1])
            if 10.0 <= dx <= 10000.0 and 10.0 <= dy <= 10000.0:
                dpi_x, dpi_y = dx, dy
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    exif = None
    try:
        exif = raw.getexif()
    except Exception:
        exif = None

    if (dpi_x is None or dpi_y is None) and exif:
        try:
            xr = exif.get(282)  # XResolution
            yr = exif.get(283)  # YResolution
            unit = int(exif.get(296, 2))  # 2 = inches, 3 = centimeters
            if xr is not None and yr is not None:
                dx = float(xr)
                dy = float(yr)
                if unit == 3:
                    dx *= 2.54
                    dy *= 2.54
                if 10.0 <= dx <= 10000.0 and 10.0 <= dy <= 10000.0:
                    dpi_x, dpi_y = dx, dy
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    # If EXIF Orientation rotates 90°/270° (values 5, 6, 7, 8), swap DPI axes to match transposed image
    if dpi_x is not None and dpi_y is not None and exif:
        try:
            if int(exif.get(274, 1)) in (5, 6, 7, 8):
                dpi_x, dpi_y = dpi_y, dpi_x
        except (TypeError, ValueError):
            pass

    return dpi_x, dpi_y


def _load_image_and_dpi(path: str | Path) -> tuple[Image.Image, float | None, float | None]:
    """Safely open an image, read DPI metadata, apply EXIF orientation, return (PIL Image, dpi_x, dpi_y)."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise ImageLoadError(f"Файл зображення не знайдено: {p}")
    if p.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
        raise ImageLoadError(
            f"Непідтримуваний формат файлу '{p.suffix}'. "
            f"Підтримуються: {', '.join(SUPPORTED_IMAGE_EXTENSIONS)}"
        )
    try:
        with Image.open(p) as raw:
            raw.load()
            dpi_x, dpi_y = _extract_raw_dpi(raw)
            transposed = ImageOps.exif_transpose(raw)
            if transposed.mode not in ("RGB", "RGBA"):
                if "A" in transposed.getbands() or transposed.mode == "P":
                    out = transposed.convert("RGBA")
                else:
                    out = transposed.convert("RGB")
            else:
                out = transposed.copy()
            return out, dpi_x, dpi_y
    except Image.DecompressionBombError as exc:
        raise ImageLoadError(
            "Зображення занадто велике для безпечної обробки (перевищено ліміт пікселів)."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageLoadError(f"Пошкоджений або некоректний файл зображення: {p.name}") from exc


def load_image_safe(path: str | Path) -> Image.Image:
    """Safely open an image, validate format, apply EXIF orientation, return RGB/RGBA PIL Image."""
    img, _, _ = _load_image_and_dpi(path)
    return img


def compute_sharpness_and_stats(img: Image.Image) -> dict[str, float]:
    """Use NumPy for fast basic diagnostics (luminance mean and contrast) on a downsampled thumbnail."""
    thumb = img.convert("L")
    thumb.thumbnail((256, 256), Image.Resampling.BILINEAR)
    arr = np.asarray(thumb, dtype=np.float32)
    return {
        "mean_luminance": float(arr.mean()),
        "contrast_std": float(arr.std()),
    }


class AssetStore:
    """Thread-safe local storage and LRU cache for project raster images."""

    def __init__(self, cache_max_items: int = 24) -> None:
        self._lock = threading.RLock()
        self._temp_dir = Path(tempfile.mkdtemp(prefix="pps_assets_"))
        self._asset_paths: dict[str, Path] = {}
        self._metadata: dict[str, ImageMetadata] = {}
        self._image_cache: OrderedDict[str, Image.Image] = OrderedDict()
        self._preview_cache: OrderedDict[tuple[str, int], Image.Image] = OrderedDict()
        self._cache_max_items = cache_max_items

    @property
    def storage_dir(self) -> Path:
        return self._temp_dir

    def cleanup(self) -> None:
        with self._lock:
            self._image_cache.clear()
            self._preview_cache.clear()
            self._asset_paths.clear()
            self._metadata.clear()
            shutil.rmtree(self._temp_dir, ignore_errors=True)

    def clear(self) -> None:
        with self._lock:
            self._image_cache.clear()
            self._preview_cache.clear()
            self._asset_paths.clear()
            self._metadata.clear()
            for item in self._temp_dir.glob("*"):
                try:
                    item.unlink()
                except OSError:
                    pass

    def import_file(self, source_path: str | Path) -> ImageMetadata:
        """Validate, copy into the project's asset store, and return ImageMetadata."""
        src = Path(source_path)
        img, dpi_x, dpi_y = _load_image_and_dpi(src)  # Validates file, DPI, and EXIF orientation
        raw_bytes = src.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
        ext = src.suffix.lower()
        asset_id = f"asset_{digest}{ext}"
        dest = self._temp_dir / asset_id

        with self._lock:
            if not dest.exists():
                dest.write_bytes(raw_bytes)
            self._asset_paths[asset_id] = dest
            meta = ImageMetadata(
                asset_id=asset_id,
                source_name=src.name,
                width_px=img.width,
                height_px=img.height,
                format_name=(ext.lstrip(".").upper()),
                mode=img.mode,
                file_size_bytes=len(raw_bytes),
                dpi_x=dpi_x,
                dpi_y=dpi_y,
            )
            self._metadata[asset_id] = meta
            self._put_cache(asset_id, img)
            return meta

    def import_bytes(self, asset_id: str, data: bytes, source_name: str = "") -> ImageMetadata:
        """Load an image asset directly from bytes (used when opening .postcard archives)."""
        ext = Path(asset_id).suffix.lower() or ".png"
        if ext not in SUPPORTED_IMAGE_EXTENSIONS:
            ext = ".png"
        dest = self._temp_dir / asset_id
        dest.write_bytes(data)
        try:
            img, dpi_x, dpi_y = _load_image_and_dpi(dest)
        except Exception:
            dest.unlink(missing_ok=True)
            raise

        with self._lock:
            self._asset_paths[asset_id] = dest
            meta = ImageMetadata(
                asset_id=asset_id,
                source_name=source_name or asset_id,
                width_px=img.width,
                height_px=img.height,
                format_name=ext.lstrip(".").upper(),
                mode=img.mode,
                file_size_bytes=len(data),
                dpi_x=dpi_x,
                dpi_y=dpi_y,
            )
            self._metadata[asset_id] = meta
            self._put_cache(asset_id, img)
            return meta

    def register_pil_image(
        self, img: Image.Image, source_name: str = "image.png", fmt: str = "PNG"
    ) -> ImageMetadata:
        """Store an in-memory PIL image as a project asset (useful for tests/paste)."""
        buf = io.BytesIO()
        img.save(buf, format=fmt)
        raw = buf.getvalue()
        digest = hashlib.sha256(raw).hexdigest()[:16]
        ext = ".png" if fmt.upper() == "PNG" else ".jpg"
        asset_id = f"asset_{digest}{ext}"
        return self.import_bytes(asset_id, raw, source_name=source_name)

    def has_asset(self, asset_id: str | None) -> bool:
        if not asset_id:
            return False
        with self._lock:
            p = self._asset_paths.get(asset_id)
            return p is not None and p.is_file()

    def get_asset_path(self, asset_id: str) -> Path | None:
        with self._lock:
            p = self._asset_paths.get(asset_id)
            if p and p.is_file():
                return p
            return None

    def get_metadata(self, asset_id: str) -> ImageMetadata | None:
        with self._lock:
            if asset_id in self._metadata:
                return self._metadata[asset_id]
            p = self._asset_paths.get(asset_id)
            if p and p.is_file():
                img, dpi_x, dpi_y = _load_image_and_dpi(p)
                self._put_cache(asset_id, img)
                meta = ImageMetadata(
                    asset_id=asset_id,
                    source_name=p.name,
                    width_px=img.width,
                    height_px=img.height,
                    format_name=p.suffix.lstrip(".").upper(),
                    mode=img.mode,
                    file_size_bytes=p.stat().st_size,
                    dpi_x=dpi_x,
                    dpi_y=dpi_y,
                )
                self._metadata[asset_id] = meta
                return meta
            return None

    def _put_cache(self, asset_id: str, img: Image.Image) -> None:
        self._image_cache[asset_id] = img
        self._image_cache.move_to_end(asset_id)
        while len(self._image_cache) > self._cache_max_items:
            self._image_cache.popitem(last=False)

    def get_image(self, asset_id: str) -> Image.Image | None:
        with self._lock:
            if asset_id in self._image_cache:
                self._image_cache.move_to_end(asset_id)
                return self._image_cache[asset_id]
            p = self._asset_paths.get(asset_id)
            if p is None or not p.is_file():
                return None
            img = load_image_safe(p)
            self._put_cache(asset_id, img)
            return img

    def get_preview_image(self, asset_id: str, max_side_px: int = 1600) -> Image.Image | None:
        """Return a cached downsampled copy for smooth interactive canvas rendering."""
        with self._lock:
            key = (asset_id, max_side_px)
            if key in self._preview_cache:
                self._preview_cache.move_to_end(key)
                return self._preview_cache[key]
            full = self.get_image(asset_id)
            if full is None:
                return None
            if max(full.width, full.height) <= max_side_px:
                return full
            copy = full.copy()
            copy.thumbnail((max_side_px, max_side_px), Image.Resampling.LANCZOS)
            self._preview_cache[key] = copy
            self._preview_cache.move_to_end(key)
            while len(self._preview_cache) > self._cache_max_items * 2:
                self._preview_cache.popitem(last=False)
            return copy

    def all_asset_ids(self) -> list[str]:
        with self._lock:
            return list(self._asset_paths.keys())
