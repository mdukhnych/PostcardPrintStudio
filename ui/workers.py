"""Background worker threads with cancellation & progress signals for heavy tasks."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal

logger = logging.getLogger(__name__)


class BackgroundTask(QThread):
    """Executes a callable on a worker QThread with optional progress and cancellation."""

    result_ready = Signal(object)
    error_occurred = Signal(str)
    progress_changed = Signal(int, int)
    cancelled_signal = Signal()

    def __init__(
        self,
        fn: Callable[..., Any],
        *args: Any,
        pass_controls: bool = False,
        parent: QObject | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent)
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._pass_controls = pass_controls
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _emit_progress(self, current: int, total: int) -> None:
        self.progress_changed.emit(current, total)

    def run(self) -> None:
        try:
            kwargs = dict(self._kwargs)
            if self._pass_controls:
                kwargs["progress_cb"] = self._emit_progress
                kwargs["cancel_check"] = self.is_cancelled
            result = self._fn(*self._args, **kwargs)
            if self._cancel_event.is_set():
                self.cancelled_signal.emit()
                return
            self.result_ready.emit(result)
        except InterruptedError:
            self.cancelled_signal.emit()
        except Exception as exc:
            logger.exception("Background task failed: %s", exc)
            self.error_occurred.emit(str(exc))
