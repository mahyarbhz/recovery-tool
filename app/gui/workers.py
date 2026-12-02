"""Background Qt worker for non-blocking localStorage scanning."""

from __future__ import annotations

import threading
from typing import Sequence

from PySide6.QtCore import QObject, Signal, Slot

from app.core.models import BrowserProfile, ScanReport
from app.core.scanner import RecoveryScanner


class ScanWorker(QObject):
    """Runs RecoveryScanner.scan_profiles inside a background QThread."""

    progress_changed = Signal(int, int, str, str, int)
    scan_finished = Signal(object)
    scan_failed = Signal(str)

    def __init__(
        self,
        scanner: RecoveryScanner,
        target_url: str,
        profiles: Sequence[BrowserProfile],
        *,
        include_related_origins: bool = False,
        check_running_browsers: bool = True,
    ) -> None:
        super().__init__()
        self._scanner = scanner
        self._target_url = target_url
        self._profiles = list(profiles)
        self._include_related_origins = include_related_origins
        self._check_running_browsers = check_running_browsers
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    @Slot()
    def run(self) -> None:
        try:
            def _on_progress(current: int, total: int, profile: BrowserProfile, found_count: int) -> None:
                self.progress_changed.emit(
                    current,
                    total,
                    profile.browser_name,
                    profile.display_name,
                    found_count,
                )

            report: ScanReport = self._scanner.scan_profiles(
                self._target_url,
                self._profiles,
                include_related_origins=self._include_related_origins,
                check_running_browsers=self._check_running_browsers,
                progress_callback=_on_progress,
                cancel_event=self._cancel_event,
            )
            self.scan_finished.emit(report)
        except Exception as exc:
            self.scan_failed.emit(str(exc))
