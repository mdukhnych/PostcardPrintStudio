"""Project persistence (.postcard ZIP container), atomic saving, and crash recovery autosave."""

from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path

from config.settings import PROJECT_EXTENSION, get_autosave_dir
from core.image_processor import AssetStore
from core.models.postcard import PostcardProject

logger = logging.getLogger(__name__)

PROJECT_JSON_ENTRY = "project.json"
ASSETS_PREFIX = "assets/"


class ProjectIOError(Exception):
    """Raised when saving or loading a .postcard project fails."""


class ProjectManager:
    """Manages saving, loading, and crash-recovery autosave of .postcard ZIP archives."""

    @staticmethod
    def ensure_extension(path: str | Path) -> Path:
        p = Path(path)
        if p.suffix.lower() != PROJECT_EXTENSION:
            p = p.with_suffix(PROJECT_EXTENSION)
        return p

    @classmethod
    def save_project(
        cls,
        project: PostcardProject,
        asset_store: AssetStore,
        file_path: str | Path,
    ) -> Path:
        """Atomically write project.json and all referenced image assets into a .postcard ZIP."""
        target = cls.ensure_extension(file_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        project.touch()

        tmp_path = target.with_suffix(target.suffix + ".tmp")
        try:
            with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                payload = json.dumps(project.to_dict(), ensure_ascii=False, indent=2)
                zf.writestr(PROJECT_JSON_ENTRY, payload.encode("utf-8"))

                for asset_id in sorted(project.referenced_asset_ids()):
                    asset_path = asset_store.get_asset_path(asset_id)
                    if asset_path is not None and asset_path.is_file():
                        zf.write(asset_path, arcname=f"{ASSETS_PREFIX}{asset_id}")
                    else:
                        logger.warning("Referenced asset %s missing during save.", asset_id)

            tmp_path.replace(target)
            return target
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise ProjectIOError(f"Не вдалося зберегти проєкт у '{target}': {exc}") from exc

    @classmethod
    def load_project(
        cls,
        file_path: str | Path,
        asset_store: AssetStore,
    ) -> PostcardProject:
        """Load a .postcard ZIP archive, restoring metadata and assets into asset_store."""
        src = Path(file_path)
        if not src.exists() or not src.is_file():
            raise ProjectIOError(f"Файл проєкту не знайдено: {src}")

        try:
            with zipfile.ZipFile(src, mode="r") as zf:
                names = zf.namelist()
                if PROJECT_JSON_ENTRY not in names:
                    raise ProjectIOError(
                        f"Некоректний файл проєкту '{src.name}': відсутній {PROJECT_JSON_ENTRY}."
                    )
                raw_json = zf.read(PROJECT_JSON_ENTRY).decode("utf-8")
                data = json.loads(raw_json)
                if not isinstance(data, dict):
                    raise ProjectIOError("Некоректна структура JSON у файлі проєкту.")

                project = PostcardProject.from_dict(data)
                asset_store.clear()

                for entry in names:
                    if entry.startswith(ASSETS_PREFIX) and not entry.endswith("/"):
                        asset_id = entry[len(ASSETS_PREFIX) :]
                        if not asset_id or "/" in asset_id or "\\" in asset_id:
                            continue
                        asset_bytes = zf.read(entry)
                        try:
                            asset_store.import_bytes(asset_id, asset_bytes)
                        except Exception as asset_exc:
                            logger.warning("Failed restoring asset %s: %s", asset_id, asset_exc)

                return project
        except zipfile.BadZipFile as exc:
            raise ProjectIOError(f"Файл проєкту '{src.name}' пошкоджений або не є архівом .postcard.") from exc
        except ProjectIOError:
            raise
        except Exception as exc:
            raise ProjectIOError(f"Помилка відкриття проєкту '{src.name}': {exc}") from exc

    # ------------------------------------------------------------------
    # Autosave & Crash Recovery
    # ------------------------------------------------------------------
    @staticmethod
    def autosave_path_for(project_id: str, autosave_dir: Path | None = None) -> Path:
        base = autosave_dir or get_autosave_dir()
        base.mkdir(parents=True, exist_ok=True)
        return base / f"recovery_{project_id}{PROJECT_EXTENSION}"

    @classmethod
    def save_autosave(
        cls,
        project: PostcardProject,
        asset_store: AssetStore,
        autosave_dir: Path | None = None,
    ) -> Path:
        path = cls.autosave_path_for(project.project_id, autosave_dir)
        return cls.save_project(project, asset_store, path)

    @classmethod
    def clear_autosave(
        cls,
        project_id: str | None = None,
        autosave_dir: Path | None = None,
    ) -> None:
        base = autosave_dir or get_autosave_dir()
        if not base.exists():
            return
        if project_id:
            cls.autosave_path_for(project_id, base).unlink(missing_ok=True)
        else:
            for item in base.glob(f"recovery_*{PROJECT_EXTENSION}"):
                item.unlink(missing_ok=True)

    @staticmethod
    def find_recovery_files(autosave_dir: Path | None = None) -> list[Path]:
        base = autosave_dir or get_autosave_dir()
        if not base.exists():
            return []
        files = list(base.glob(f"recovery_*{PROJECT_EXTENSION}"))
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files
