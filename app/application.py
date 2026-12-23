"""QApplication bootstrap, Windows DPI scaling, explicit Light Theme, logging, and error safety."""

from __future__ import annotations

import logging
import sys
import traceback
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from app.main_window import MainWindow
from config.settings import APP_NAME, APP_ORG, APP_VERSION, AppSettings, get_logs_dir
from ui.styles import apply_light_theme


def setup_logging() -> None:
    log_file = get_logs_dir() / "postcard_print_studio.log"
    handler = RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        root.addHandler(handler)
        console = logging.StreamHandler(sys.stderr)
        console.setLevel(logging.WARNING)
        console.setFormatter(formatter)
        root.addHandler(console)


def _install_exception_hook() -> None:
    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        details = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logging.getLogger("unhandled").critical("Unhandled exception:\n%s", details)
        app = QApplication.instance()
        if app is not None:
            msg = QMessageBox()
            msg.setIcon(QMessageBox.Icon.Critical)
            msg.setWindowTitle(f"Неочікувана помилка — {APP_NAME}")
            msg.setText(
                "Виникла непередбачена помилка. Деталі збережено у журналі програми.\n"
                f"Повідомлення: {exc_value}"
            )
            msg.setDetailedText(details)
            msg.exec()

    sys.excepthook = _excepthook


def run_application(argv: list[str] | None = None) -> int:
    setup_logging()
    _install_exception_hook()

    # Smooth Windows Display Scaling across 100%, 125%, 150%, 200% monitors
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(APP_VERSION)
    apply_light_theme(app)

    settings = AppSettings.load()
    window = MainWindow(app_settings=settings)
    window.show()

    # Open .postcard file passed as command-line argument if provided
    args = app.arguments()
    if len(args) > 1 and args[1].lower().endswith(".postcard"):
        window.load_project_file(args[1])
    else:
        window.check_crash_recovery()

    return app.exec()
