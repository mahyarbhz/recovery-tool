"""Main application window coordinating Setup, Scanning, Results, and Export screens."""

from __future__ import annotations

from PySide6.QtCore import QThread
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMainWindow, QMessageBox, QStackedWidget, QStatusBar

from app import __app_name__, __version__
from app.core.models import BrowserProfile, ScanReport
from app.core.scanner import RecoveryScanner
from app.core.url_parser import parse_origin
from app.gui.export_page import ExportPage
from app.gui.port_page import PortPage
from app.gui.results_page import ResultsPage
from app.gui.scan_page import ScanPage
from app.gui.setup_page import SetupPage
from app.gui.styles import APP_STYLESHEET
from app.gui.workers import ScanWorker


class MainWindow(QMainWindow):
    """Primary PySide6 desktop window for recovery-tool."""

    def __init__(
        self,
        scanner: RecoveryScanner | None = None,
        *,
        check_running_browsers: bool = True,
    ) -> None:
        super().__init__()
        self._scanner = scanner or RecoveryScanner()
        self._check_running_browsers = check_running_browsers
        self._scan_thread: QThread | None = None
        self._scan_worker: ScanWorker | None = None

        self.setWindowTitle(f"{__app_name__} — Website Recovery ({__version__})")
        self.setMinimumSize(940, 680)
        self.setStyleSheet(APP_STYLESHEET)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.setup_page = SetupPage(self._scanner)
        self.scan_page = ScanPage()
        self.results_page = ResultsPage()
        self.export_page = ExportPage()
        self.port_page = PortPage(self._scanner, check_running_browsers=self._check_running_browsers)

        self.stack.addWidget(self.setup_page)
        self.stack.addWidget(self.scan_page)
        self.stack.addWidget(self.results_page)
        self.stack.addWidget(self.export_page)
        self.stack.addWidget(self.port_page)

        status = QStatusBar()
        status.showMessage("Offline Mode  •  Read-Only by Default  •  No Data Leaves Your Computer")
        self.setStatusBar(status)

        self.setup_page.scan_requested.connect(self._start_scan)
        self.scan_page.cancel_requested.connect(self._cancel_scan)
        self.results_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.setup_page))
        self.results_page.export_requested.connect(self._open_export)
        self.results_page.port_requested.connect(self._open_port)
        self.export_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.results_page))
        self.export_page.new_scan_requested.connect(self._reset_to_setup)
        self.port_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.results_page))
        self.port_page.new_scan_requested.connect(self._reset_to_setup)

    def _start_scan(
        self,
        target_url: str,
        profiles: list[BrowserProfile],
        include_related: bool,
    ) -> None:
        parsed = parse_origin(target_url)
        self.scan_page.reset(len(profiles), parsed.origin)
        self.stack.setCurrentWidget(self.scan_page)

        thread = QThread(self)
        worker = ScanWorker(
            self._scanner,
            parsed.origin,
            profiles,
            include_related_origins=include_related,
            check_running_browsers=self._check_running_browsers,
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress_changed.connect(self.scan_page.update_progress)
        worker.scan_finished.connect(self._on_scan_finished)
        worker.scan_failed.connect(self._on_scan_failed)
        worker.scan_finished.connect(thread.quit)
        worker.scan_failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clear_worker_refs)

        self._scan_thread = thread
        self._scan_worker = worker
        thread.start()

    def _cancel_scan(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.request_cancel()

    def _clear_worker_refs(self) -> None:
        if self._scan_thread is not None:
            self._scan_thread.deleteLater()
        self._scan_thread = None
        self._scan_worker = None

    def _stop_worker_thread(self) -> None:
        if self._scan_thread is not None and self._scan_thread.isRunning():
            self._scan_thread.quit()
            self._scan_thread.wait(3000)

    def _on_scan_finished(self, report: ScanReport) -> None:
        self._stop_worker_thread()
        for diag in report.all_diagnostics:
            self.scan_page.append_diagnostic(
                f"[{diag.level.upper()}] {diag.browser_name} ({diag.profile_name}): {diag.message}"
            )
        self.results_page.set_report(report)
        self.stack.setCurrentWidget(self.results_page)

    def _on_scan_failed(self, error_message: str) -> None:
        self._stop_worker_thread()
        QMessageBox.critical(self, "Scan Error", error_message)
        self.stack.setCurrentWidget(self.setup_page)

    def _open_export(self, report: ScanReport) -> None:
        self.export_page.set_report(report)
        self.stack.setCurrentWidget(self.export_page)

    def _open_port(self, report: ScanReport) -> None:
        self.port_page.set_report(report)
        self.stack.setCurrentWidget(self.port_page)

    def _reset_to_setup(self) -> None:
        self.setup_page.refresh_browsers_and_profiles()
        self.stack.setCurrentWidget(self.setup_page)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._scan_worker is not None:
            self._scan_worker.request_cancel()
        if self._scan_thread is not None and self._scan_thread.isRunning():
            self._scan_thread.quit()
            self._scan_thread.wait(3000)
        super().closeEvent(event)
