"""Application configuration, constants, presets, and persistent user preferences."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "Postcard Print Studio"
APP_VERSION = "1.0.0"
APP_ORG = "PostcardPrintStudio"
PROJECT_EXTENSION = ".postcard"
PROJECT_FILTER = "Проєкт Postcard Print Studio (*.postcard)"

# Supported raster image formats (Section 5.1)
SUPPORTED_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif")
IMAGE_FILE_FILTER = (
    "Зображення (*.jpg *.jpeg *.png *.webp *.bmp *.tiff *.tif);;"
    "JPEG (*.jpg *.jpeg);;PNG (*.png);;WEBP (*.webp);;BMP (*.bmp);;TIFF (*.tiff *.tif)"
)

# Standard postcard presets in mm (Section 5.2)
POSTCARD_SIZE_PRESETS: list[tuple[str, float, float]] = [
    ("50 × 90 мм (Візитівка)", 50.0, 90.0),
    ("70 × 100 мм (Міні-листівка)", 70.0, 100.0),
    ("90 × 130 мм (Класична мала)", 90.0, 130.0),
    ("100 × 150 мм (Стандарт 10×15)", 100.0, 150.0),
    ("105 × 148 мм (A6 Євростандарт)", 105.0, 148.0),
    ("100 × 100 мм (Квадратна)", 100.0, 100.0),
]

# ISO 216 Paper sizes in mm (Portrait width x height)
ISO_PAPER_SIZES_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
}

# Quality thresholds (DPI)
TARGET_PRINT_DPI = 300.0
WARNING_PRINT_DPI = 200.0
LOW_PRINT_DPI = 150.0

# Safe defaults for printing (mm) — balanced for high sheet utilization on modern printers
DEFAULT_MARGIN_MM = 3.5
DEFAULT_GAP_MM = 1.0
DEFAULT_CUT_SPACING_MM = 0.0
DEFAULT_SAFE_AREA_MM = 3.0
DEFAULT_BLEED_MM = 0.0

# Constraints (mm)
MIN_POSTCARD_MM = 20.0
MAX_POSTCARD_MM = 297.0
MIN_QUANTITY = 1
MAX_QUANTITY = 10000

# Calibration safety bounds
MAX_CALIBRATION_OFFSET_MM = 25.0
MAX_CALIBRATION_ROTATION_DEG = 5.0
MIN_CALIBRATION_SCALE = 0.95
MAX_CALIBRATION_SCALE = 1.05


def get_app_data_dir() -> Path:
    """Return persistent local app data directory on Windows with safe fallbacks."""
    import tempfile

    override = os.environ.get("POSTCARD_STUDIO_DATA_DIR")
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    for env_key in ("APPDATA", "LOCALAPPDATA"):
        val = os.environ.get(env_key)
        if val:
            candidates.append(Path(val) / APP_ORG)
    candidates.append(Path.home() / f".{APP_ORG.lower()}")
    candidates.append(Path(tempfile.gettempdir()) / APP_ORG)

    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    return Path(tempfile.gettempdir())


def get_autosave_dir() -> Path:
    path = get_app_data_dir() / "autosave"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_logs_dir() -> Path:
    path = get_app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_profiles_path() -> Path:
    return get_app_data_dir() / "printer_profiles.json"


def get_user_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


@dataclass
class AppSettings:
    """Persistent user preferences stored locally."""

    default_unit: str = "mm"
    auto_size_from_front_image: bool = True
    autosave_enabled: bool = True
    autosave_interval_sec: int = 60
    default_margin_mm: float = DEFAULT_MARGIN_MM
    default_gap_mm: float = DEFAULT_GAP_MM
    default_safe_area_mm: float = DEFAULT_SAFE_AREA_MM
    default_bleed_mm: float = DEFAULT_BLEED_MM
    preview_dpi: int = 150
    print_render_dpi: int = 300
    recent_files: list[str] = field(default_factory=list)
    last_open_dir: str = ""
    last_export_dir: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)

    def save(self, path: Path | None = None) -> None:
        target = path or get_user_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)

    @classmethod
    def load(cls, path: Path | None = None) -> AppSettings:
        target = path or get_user_settings_path()
        if not target.exists():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return cls.from_dict(data)
        except Exception:
            pass
        return cls()

    def add_recent_file(self, filepath: str, max_items: int = 10) -> None:
        normalized = str(Path(filepath).resolve())
        self.recent_files = [p for p in self.recent_files if p != normalized]
        self.recent_files.insert(0, normalized)
        self.recent_files = self.recent_files[:max_items]
