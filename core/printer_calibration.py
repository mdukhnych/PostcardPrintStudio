"""Per-printer calibration profile storage and helper calculations."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from config.settings import get_profiles_path
from core.models.printing import CalibrationSettings, FlipMode, PrinterProfile

logger = logging.getLogger(__name__)


class PrinterCalibrationStore:
    """Persists per-printer duplex flip mode and mechanical alignment offsets locally."""

    def __init__(self, store_path: Path | None = None) -> None:
        self._path = store_path or get_profiles_path()
        self._profiles: dict[str, PrinterProfile] = {}
        self.load()

    @property
    def store_path(self) -> Path:
        return self._path

    def load(self) -> None:
        self._profiles.clear()
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for name, pdata in raw.items():
                    if isinstance(pdata, dict):
                        pdata.setdefault("printer_name", name)
                        self._profiles[name] = PrinterProfile.from_dict(pdata)
        except Exception as exc:
            logger.warning("Failed reading printer profiles from %s: %s", self._path, exc)

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {name: prof.to_dict() for name, prof in self._profiles.items()}
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    def get_profile(self, printer_name: str) -> PrinterProfile:
        if printer_name in self._profiles:
            return self._profiles[printer_name]
        return PrinterProfile(
            printer_name=printer_name,
            flip_mode=FlipMode.LONG_EDGE,
            calibration_settings=CalibrationSettings(),
        )

    def has_profile(self, printer_name: str) -> bool:
        return printer_name in self._profiles

    def save_profile(self, profile: PrinterProfile) -> None:
        profile.sync_from_calibration()
        self._profiles[profile.printer_name] = profile
        self.save()

    def delete_profile(self, printer_name: str) -> None:
        if printer_name in self._profiles:
            del self._profiles[printer_name]
            self.save()

    def list_profiles(self) -> list[PrinterProfile]:
        return list(self._profiles.values())
