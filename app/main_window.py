"""Main application window orchestrating editors, previews, projects, undo/redo, and printing."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.undo_stack import UndoStack
from config.settings import APP_NAME, APP_VERSION, PROJECT_FILTER, AppSettings
from core.canvas_renderer import CanvasRenderer
from core.image_processor import AssetStore
from core.models.postcard import PostcardProject
from core.pdf_generator import PdfGenerator
from core.print_manager import PrintManager
from core.printer_calibration import PrinterCalibrationStore
from core.project_manager import ProjectIOError, ProjectManager
from core.units import format_dimensions_mm
from resources.icons.app_icon import get_app_qicon
from ui.dialogs.calibration_dialog import CalibrationDialog
from ui.dialogs.help_dialog import HelpDialog
from ui.dialogs.pdf_export_dialog import PdfExportDialog
from ui.dialogs.print_dialog import PrintDialog
from ui.dialogs.settings_dialog import SettingsDialog
from ui.editors.back_editor import BackEditorWidget
from ui.editors.front_editor import FrontEditorWidget
from ui.previews.postcard_preview import PostcardPreviewWidget
from ui.previews.print_preview import PrintPreviewWidget
from ui.widgets.loading_spinner import InlineSpinnerBadge
from ui.widgets.step_nav import StepNavBar

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Primary desktop window for Postcard Print Studio."""

    def __init__(self, app_settings: AppSettings | None = None, parent=None) -> None:
        super().__init__(parent)
        self.app_settings = app_settings or AppSettings.load()
        self.asset_store = AssetStore()
        self.renderer = CanvasRenderer(self.asset_store)
        self.pdf_gen = PdfGenerator(self.asset_store)
        self.print_mgr = PrintManager(self.pdf_gen)
        self.cal_store = PrinterCalibrationStore()
        self.undo_stack = UndoStack()

        self.project: PostcardProject = self._create_fresh_project()
        self.project_path: Path | None = None
        self._dirty: bool = False

        self.setWindowTitle(f"{APP_NAME} — {self.project.name}")
        self.setWindowIcon(get_app_qicon())
        self.resize(1340, 860)
        self.setMinimumSize(1024, 680)

        self._create_actions()
        self._build_menus_and_toolbar()
        self._build_central_ui()
        self._build_status_bar()

        self._bind_project_to_views()
        self.undo_stack.reset(self.project, "Новий проєкт")
        self._update_undo_actions()
        self._update_window_title()
        self._update_status_bar()

        # Autosave timer for crash recovery (Section 12)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._perform_autosave)
        self._configure_autosave_timer()

    def _create_fresh_project(self) -> PostcardProject:
        proj = PostcardProject(
            name="Новий проєкт",
            display_unit=self.app_settings.default_unit,
        )
        ps = proj.print_settings
        ps.margin_top_mm = self.app_settings.default_margin_mm
        ps.margin_bottom_mm = self.app_settings.default_margin_mm
        ps.margin_left_mm = self.app_settings.default_margin_mm
        ps.margin_right_mm = self.app_settings.default_margin_mm
        ps.gap_mm = self.app_settings.default_gap_mm
        ps.pdf_options.safe_area_mm = self.app_settings.default_safe_area_mm
        ps.pdf_options.bleed_mm = self.app_settings.default_bleed_mm
        return proj

    def _create_actions(self) -> None:
        self.act_new = QAction("Новий проєкт", self)
        self.act_new.setShortcut(QKeySequence("Ctrl+N"))
        self.act_new.triggered.connect(self.new_project)

        self.act_open = QAction("Відкрити проєкт...", self)
        self.act_open.setShortcut(QKeySequence("Ctrl+O"))
        self.act_open.triggered.connect(self.open_project)

        self.act_save = QAction("Зберегти", self)
        self.act_save.setShortcut(QKeySequence("Ctrl+S"))
        self.act_save.triggered.connect(self.save_project)

        self.act_save_as = QAction("Зберегти як...", self)
        self.act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_save_as.triggered.connect(self.save_project_as)

        self.act_undo = QAction("Скасувати", self)
        self.act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        self.act_undo.triggered.connect(self.undo)

        self.act_redo = QAction("Повернути", self)
        self.act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        self.act_redo.triggered.connect(self.redo)

        self.act_export_pdf = QAction("Експорт у PDF...", self)
        self.act_export_pdf.triggered.connect(self.open_pdf_export_dialog)

        self.act_print = QAction("Друк...", self)
        self.act_print.setShortcut(QKeySequence("Ctrl+P"))
        self.act_print.triggered.connect(self.open_print_dialog)

        self.act_calibrate = QAction("Калібрування принтера", self)
        self.act_calibrate.triggered.connect(self.open_calibration_dialog)

        self.act_settings = QAction("Налаштування", self)
        self.act_settings.triggered.connect(self.open_settings_dialog)

        self.act_help = QAction("Довідка", self)
        self.act_help.setShortcut(QKeySequence("F1"))
        self.act_help.triggered.connect(self.open_help_dialog)

        self.act_exit = QAction("Вихід", self)
        self.act_exit.triggered.connect(self.close)

    def _build_menus_and_toolbar(self) -> None:
        mb = self.menuBar()
        m_file = mb.addMenu("Файл")
        m_file.addAction(self.act_new)
        m_file.addAction(self.act_open)
        m_file.addSeparator()
        m_file.addAction(self.act_save)
        m_file.addAction(self.act_save_as)
        m_file.addSeparator()
        m_file.addAction(self.act_export_pdf)
        m_file.addAction(self.act_print)
        m_file.addSeparator()
        m_file.addAction(self.act_exit)

        m_edit = mb.addMenu("Редагування")
        m_edit.addAction(self.act_undo)
        m_edit.addAction(self.act_redo)

        m_tools = mb.addMenu("Інструменти")
        m_tools.addAction(self.act_calibrate)
        m_tools.addAction(self.act_settings)

        m_help = mb.addMenu("Довідка")
        m_help.addAction(self.act_help)

        # Top Toolbar (Section 4)
        tb = QToolBar("Головна панель")
        tb.setObjectName("MainToolBar")
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        tb.addAction(self.act_new)
        tb.addAction(self.act_open)
        tb.addAction(self.act_save)
        tb.addAction(self.act_save_as)
        tb.addSeparator()
        tb.addAction(self.act_undo)
        tb.addAction(self.act_redo)
        tb.addSeparator()
        tb.addAction(self.act_calibrate)
        tb.addAction(self.act_settings)
        tb.addAction(self.act_help)

    def _build_central_ui(self) -> None:
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.step_nav = StepNavBar()
        self.step_nav.step_selected.connect(self._on_step_changed)
        layout.addWidget(self.step_nav)

        self.stack = QStackedWidget()

        self.front_editor = FrontEditorWidget()
        self.front_editor.set_auto_size_enabled(self.app_settings.auto_size_from_front_image)
        self.front_editor.project_changed.connect(self._on_project_mutated)
        self.front_editor.status_info_changed.connect(self._update_status_bar)
        self.front_editor.unit_changed.connect(self._on_global_unit_changed)
        self.front_editor.auto_size_changed.connect(self._on_auto_size_changed)
        self.front_editor.canvas.view_zoom_changed.connect(
            lambda pct: self._set_zoom_status(f"{pct:.0f}%")
        )

        self.back_editor = BackEditorWidget()
        self.back_editor.project_changed.connect(self._on_project_mutated)
        self.back_editor.status_info_changed.connect(self._update_status_bar)
        self.back_editor.canvas.view_zoom_changed.connect(
            lambda pct: self._set_zoom_status(f"{pct:.0f}%")
        )

        self.postcard_preview = PostcardPreviewWidget()
        self.postcard_preview.go_to_edit_front_requested.connect(lambda: self.go_to_step(0))
        self.postcard_preview.go_to_edit_back_requested.connect(lambda: self.go_to_step(1))
        self.postcard_preview.go_to_print_requested.connect(lambda: self.go_to_step(3))
        self.postcard_preview.zoom_text_changed.connect(self._set_zoom_status)

        self.print_preview = PrintPreviewWidget()
        self.print_preview.project_changed.connect(self._on_project_mutated)
        self.print_preview.back_to_editor_requested.connect(lambda: self.go_to_step(0))
        self.print_preview.open_pdf_export_requested.connect(self.open_pdf_export_dialog)
        self.print_preview.open_print_dialog_requested.connect(self.open_print_dialog)
        self.print_preview.open_calibration_requested.connect(self.open_calibration_dialog)

        self.stack.addWidget(self.front_editor)     # 0
        self.stack.addWidget(self.back_editor)      # 1
        self.stack.addWidget(self.postcard_preview) # 2
        self.stack.addWidget(self.print_preview)    # 3

        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

    def _build_status_bar(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)

        self.st_spinner = InlineSpinnerBadge()
        self.st_hint = QLabel()
        self.st_size = QLabel()
        self.st_dpi = QLabel()
        self.st_zoom = QLabel("Масштаб: 100%")
        self.st_saved = QLabel("Новий проєкт")

        for w in (self.st_size, self.st_dpi, self.st_zoom, self.st_saved):
            w.setStyleSheet("padding: 0 10px; border-left: 1px solid #E2E8F0;")

        sb.addWidget(self.st_spinner)
        sb.addWidget(self.st_hint, 1)
        sb.addPermanentWidget(self.st_size)
        sb.addPermanentWidget(self.st_dpi)
        sb.addPermanentWidget(self.st_zoom)
        sb.addPermanentWidget(self.st_saved)

    def set_busy(self, busy: bool, message: str = "Завантаження...") -> None:
        if busy:
            self.st_spinner.start(message)
        else:
            self.st_spinner.stop()

    def _bind_project_to_views(self) -> None:
        self.front_editor.bind(self.project, self.asset_store, self.renderer)
        self.back_editor.bind(self.project, self.asset_store, self.renderer)
        self.postcard_preview.bind(self.project, self.renderer, self.pdf_gen)
        self.print_preview.bind(self.project, self.pdf_gen, self.print_mgr, self.cal_store)

    def check_crash_recovery(self) -> None:
        """Offer to restore an autosaved .postcard file if a previous session terminated abnormally."""
        recovery_files = ProjectManager.find_recovery_files()
        if not recovery_files:
            return
        latest = recovery_files[0]
        reply = QMessageBox.question(
            self,
            "Відновлення проєкту",
            "Знайдено автозбережену копію попередньої сесії.\n"
            "Бажаєте відновити незбережений проєкт?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                loaded = ProjectManager.load_project(latest, self.asset_store)
                self.project = loaded
                self.project_path = None
                self._dirty = True
                self._bind_project_to_views()
                self.undo_stack.reset(self.project, "Відновлений проєкт")
                self._update_undo_actions()
                self._update_window_title()
                self._update_status_bar()
            except ProjectIOError as exc:
                QMessageBox.warning(self, "Помилка відновлення", str(exc))
        ProjectManager.clear_autosave()

    # ------------------------------------------------------------------
    # Workflow Navigation & State Sync
    # ------------------------------------------------------------------
    def go_to_step(self, index: int) -> None:
        self.step_nav.set_current_step(index, emit=True)

    def _on_step_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.front_editor.sync_from_project()
        elif index == 1:
            self.back_editor.sync_from_project()
        elif index == 2:
            self.postcard_preview.refresh_preview()
        elif index == 3:
            self.print_preview.sync_from_project()
        self._update_status_bar()

    def _on_project_mutated(self, label: str) -> None:
        if label:
            pushed = self.undo_stack.push(self.project, label)
            if pushed:
                self._dirty = True
        else:
            self._dirty = True
        self._update_undo_actions()
        self._update_window_title()
        self._update_status_bar()

    def _set_zoom_status(self, txt: str) -> None:
        self.st_zoom.setText(f"Масштаб: {txt}")

    def _update_status_bar(self) -> None:
        p = self.project
        self.st_hint.setText(self.step_nav.current_hint())
        self.st_size.setText(
            f"Розмір: {format_dimensions_mm(p.postcard_width_mm, p.postcard_height_mm, p.display_unit)}"
        )

        # Resolution & DPI readout
        aid = p.front_side.image_asset_id
        if aid and self.asset_store.has_asset(aid):
            meta = self.asset_store.get_metadata(aid)
            diag = self.renderer.inspect_front(p)
            if meta and diag.front_dpi is not None:
                self.st_dpi.setText(
                    f"Зображення: {meta.width_px}×{meta.height_px} px • {diag.front_dpi:.0f} DPI"
                )
            else:
                self.st_dpi.setText("Зображення: завантажено")
        else:
            self.st_dpi.setText("Зображення: не обрано")

        if self._dirty:
            self.st_saved.setText("Незбережені зміни *")
        elif self.project_path:
            self.st_saved.setText(f"Збережено: {self.project_path.name}")
        else:
            self.st_saved.setText("Новий проєкт")

    def _update_window_title(self) -> None:
        star = " *" if self._dirty else ""
        fname = f" [{self.project_path.name}]" if self.project_path else ""
        self.setWindowTitle(f"{self.project.name}{fname}{star} — {APP_NAME}")

    def _update_undo_actions(self) -> None:
        self.act_undo.setEnabled(self.undo_stack.can_undo)
        self.act_redo.setEnabled(self.undo_stack.can_redo)
        u_lbl = self.undo_stack.undo_label
        r_lbl = self.undo_stack.redo_label
        self.act_undo.setToolTip(f"Скасувати: {u_lbl}" if u_lbl else "Скасувати (Ctrl+Z)")
        self.act_redo.setToolTip(f"Повернути: {r_lbl}" if r_lbl else "Повернути (Ctrl+Y)")

    # ------------------------------------------------------------------
    # Undo / Redo
    # ------------------------------------------------------------------
    def undo(self) -> None:
        restored = self.undo_stack.undo()
        if restored is None:
            return
        self.project = restored
        self._dirty = True
        self._bind_project_to_views()
        self._on_step_changed(self.stack.currentIndex())
        self._update_undo_actions()
        self._update_window_title()

    def redo(self) -> None:
        restored = self.undo_stack.redo()
        if restored is None:
            return
        self.project = restored
        self._dirty = True
        self._bind_project_to_views()
        self._on_step_changed(self.stack.currentIndex())
        self._update_undo_actions()
        self._update_window_title()

    # ------------------------------------------------------------------
    # Project File Operations & Autosave
    # ------------------------------------------------------------------
    def _confirm_discard_unsaved(self) -> bool:
        if not self._dirty:
            return True
        reply = QMessageBox.question(
            self,
            "Незбережені зміни",
            "У поточному проєкті є незбережені зміни.\nЗберегти перед продовженням?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Cancel:
            return False
        if reply == QMessageBox.StandardButton.Save:
            return self.save_project()
        return True

    def new_project(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        ProjectManager.clear_autosave(self.project.project_id)
        self.asset_store.clear()
        self.project = self._create_fresh_project()
        self.project_path = None
        self._dirty = False
        self._bind_project_to_views()
        self.undo_stack.reset(self.project, "Новий проєкт")
        self.go_to_step(0)
        self._update_undo_actions()
        self._update_window_title()
        self._update_status_bar()

    def open_project(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Відкрити проєкт", self.app_settings.last_open_dir, PROJECT_FILTER
        )
        if not path:
            return
        self.load_project_file(path)

    def load_project_file(self, path: str | Path) -> bool:
        try:
            loaded = ProjectManager.load_project(path, self.asset_store)
        except ProjectIOError as exc:
            QMessageBox.critical(self, "Помилка відкриття проєкту", str(exc))
            return False

        ProjectManager.clear_autosave(self.project.project_id)
        self.project = loaded
        self.project_path = Path(path)
        self._dirty = False
        self.app_settings.last_open_dir = str(self.project_path.parent)
        self.app_settings.add_recent_file(str(self.project_path))
        self.app_settings.save()

        self._bind_project_to_views()
        self.undo_stack.reset(self.project, "Відкритий проєкт")
        self._on_step_changed(self.stack.currentIndex())
        self._update_undo_actions()
        self._update_window_title()
        self._update_status_bar()
        return True

    def save_project(self) -> bool:
        if self.project_path is None:
            return self.save_project_as()
        try:
            saved = ProjectManager.save_project(self.project, self.asset_store, self.project_path)
            self.project_path = saved
            self._dirty = False
            ProjectManager.clear_autosave(self.project.project_id)
            self.app_settings.add_recent_file(str(saved))
            self.app_settings.save()
            self._update_window_title()
            self._update_status_bar()
            return True
        except ProjectIOError as exc:
            QMessageBox.critical(self, "Помилка збереження", str(exc))
            return False

    def save_project_as(self) -> bool:
        default_dir = str(self.project_path.parent) if self.project_path else (self.app_settings.last_open_dir or str(Path.home()))
        default_file = str(Path(default_dir) / f"{self.project.name}.postcard")
        path, _ = QFileDialog.getSaveFileName(self, "Зберегти проєкт як", default_file, PROJECT_FILTER)
        if not path:
            return False
        target = ProjectManager.ensure_extension(path)
        self.project.name = target.stem
        self.project_path = target
        return self.save_project()

    def _configure_autosave_timer(self) -> None:
        self._autosave_timer.stop()
        if self.app_settings.autosave_enabled:
            self._autosave_timer.start(max(15, self.app_settings.autosave_interval_sec) * 1000)

    def _perform_autosave(self) -> None:
        if not self._dirty:
            return
        try:
            ProjectManager.save_autosave(self.project, self.asset_store)
        except Exception as exc:
            logger.warning("Autosave skipped: %s", exc)

    # ------------------------------------------------------------------
    # Dialog Launchers
    # ------------------------------------------------------------------
    def _ensure_layout_plan(self):
        self.print_preview.sync_from_project()
        plan = self.print_preview.current_layout_plan()
        if plan is None or plan.page_count == 0:
            QMessageBox.warning(
                self,
                "Компонування недоступне",
                "Листівка не поміщається на обраний формат паперу або компонування порожнє.\n"
                "Перевірте розмір листівки, формат аркуша (A4/A5) та поля.",
            )
            return None
        return plan

    def open_pdf_export_dialog(self) -> None:
        plan = self._ensure_layout_plan()
        if plan is None:
            return
        dlg = PdfExportDialog(
            self.project,
            plan,
            self.pdf_gen,
            self.renderer,
            initial_dir=self.app_settings.last_export_dir,
            parent=self,
        )
        if dlg.exec() and dlg.exported_path:
            self.app_settings.last_export_dir = str(dlg.exported_path.parent)
            self.app_settings.save()

    def open_print_dialog(self) -> None:
        plan = self._ensure_layout_plan()
        if plan is None:
            return
        dlg = PrintDialog(
            self.project,
            plan,
            self.print_mgr,
            self.cal_store,
            open_calibration_cb=self.open_calibration_dialog,
            render_dpi=self.app_settings.print_render_dpi,
            parent=self,
        )
        dlg.exec()

    def open_calibration_dialog(self) -> None:
        dlg = CalibrationDialog(
            self.project, self.pdf_gen, self.print_mgr, self.cal_store, parent=self
        )
        if dlg.exec():
            self._on_project_mutated("Калібрування принтера")
            if self.stack.currentIndex() == 3:
                self.print_preview.sync_from_project()

    def _on_auto_size_changed(self, enabled: bool) -> None:
        self.app_settings.auto_size_from_front_image = bool(enabled)
        self.app_settings.save()

    def _on_global_unit_changed(self, unit: str) -> None:
        """Keep global AppSettings and every view synchronized when display unit changes."""
        self.project.display_unit = unit
        self.app_settings.default_unit = unit
        self.app_settings.save()
        self.front_editor.sync_from_project()
        self.back_editor.sync_from_project()
        self.print_preview.sync_from_project()
        if self.stack.currentIndex() == 2:
            self.postcard_preview.refresh_preview()
        self._update_status_bar()

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self.app_settings, parent=self)
        if dlg.exec():
            self._configure_autosave_timer()
            # Apply updated display unit & preferences immediately across the active project & all tabs!
            self.project.display_unit = self.app_settings.default_unit
            self.front_editor.set_auto_size_enabled(self.app_settings.auto_size_from_front_image)
            self.front_editor.canvas.set_safe_area_visible(True, self.app_settings.default_safe_area_mm)
            self.back_editor.canvas.set_safe_area_visible(True, self.app_settings.default_safe_area_mm)
            self.front_editor.sync_from_project()
            self.back_editor.sync_from_project()
            self.print_preview.sync_from_project()
            if self.stack.currentIndex() == 2:
                self.postcard_preview.refresh_preview()
            self._update_status_bar()

    def open_help_dialog(self) -> None:
        HelpDialog(parent=self).exec()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._confirm_discard_unsaved():
            event.ignore()
            return
        self._autosave_timer.stop()
        # Cleanly join any active background UI workers before cleanup
        for worker in (
            getattr(self.front_editor, "_img_worker", None),
            getattr(self.back_editor, "_img_worker", None),
            getattr(self.postcard_preview, "_render_worker", None),
            getattr(self.print_preview, "_render_worker", None),
            getattr(self.print_preview, "_printers_worker", None),
        ):
            if worker is not None and worker.isRunning():
                worker.request_cancel()
                worker.wait(1500)
        ProjectManager.clear_autosave(self.project.project_id)
        self.asset_store.cleanup()
        event.accept()
