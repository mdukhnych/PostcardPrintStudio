# AGENTS.md — Postcard Print Studio Architecture & Development Guide

## Project Overview
**Postcard Print Studio** is a native Windows desktop application (Python 3.12+ / PySide6) for designing double-sided postcards, automatically optimizing their layout on A4/A5 sheets, verifying duplex registration, exporting print-ready PDFs with embedded Cyrillic/Ukrainian fonts, and printing directly via Windows Print System (including guided manual duplex and printer calibration).

## Architectural Invariants
1. **Single Physical Coordinate System**: All postcard, element, and sheet geometry is stored in **millimeters (mm)** with top-left `(0, 0)` origin. Conversion to PDF points (`72 / 25.4`) or pixels (`dpi / 25.4`) happens solely in renderers via `core/units.py`.
2. **Single Layout Source of Truth**: Both front and back sheets are generated exclusively from one `LayoutPlan` produced by `core/layout_optimizer.py`. Never pack front and back independently.
3. **Deterministic Duplex Math**: Back-side placement is derived strictly via `core/duplex_transform.py`, respecting physical paper flip axes (Long Edge, Short Edge, Rotate 180°, Custom) separately from logical PDF orientation, plus `PrinterProfile` mechanical calibration offsets.
4. **Unified WYSIWYG Rendering**: `core/text_renderer.py`, `core/image_processor.py`, `core/canvas_renderer.py`, and `core/pdf_generator.py` share identical layout geometry and TrueType font metrics so editor, preview, PDF export, and physical print match accurately.
5. **Ukrainian UI & Offline Operation**: All user-facing UI text is in Ukrainian. Zero cloud dependencies, zero telemetry, all assets remain local inside `.postcard` ZIP containers.

## Directory Layout
- `main.py` — application entry point with logging & High-DPI setup.
- `config/settings.py` — constants, presets, persistent local user preferences.
- `core/models/` — serializable dataclasses (`PostcardProject`, `DesignElement`, `LayoutPlan`, `PrinterProfile`, `PrintSettings`).
- `core/` — font manager, image processor, text layout engine, canvas renderer, layout optimizer, duplex transform, PDF generator, project manager, printer calibration, print manager.
- `app/` — `PostcardApplication`, `MainWindow`, `UndoStack`.
- `ui/` — styles, background workers, reusable widgets, front/back interactive editors, postcard & print sheet previews, print/calibration/PDF/settings/help dialogs.
- `tests/` — pytest suite covering image processing, layout optimization, duplex geometry, PDF generation, project persistence, and UI smoke checks.
- `build/` — PyInstaller spec and build outputs.

## Commands
- Run application: `.\.venv\Scripts\python.exe main.py`
- Run test suite: `.\.venv\Scripts\pytest.exe -v`
- Build Windows EXE: `.\.venv\Scripts\pyinstaller.exe build/postcard_print_studio.spec --noconfirm`
