"""Optional Direct Port screen for porting entries directly into a closed Chromium profile."""

from __future__ import annotations

import pathlib

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.exceptions import InvalidUrlError, RecoveryToolError
from app.core.models import BrowserProfile, ScanReport
from app.core.scanner import RecoveryScanner
from app.core.url_parser import parse_origin
from app.gui.styles import format_bytes
from app.storage.chromium_writer import DirectPortResult


class PortPage(QWidget):
    """Opt-in screen to port selected entries directly to another domain in a browser profile."""

    back_requested = Signal()
    new_scan_requested = Signal()

    def __init__(
        self,
        scanner: RecoveryScanner,
        *,
        check_running_browsers: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._scanner = scanner
        self._check_running_browsers = check_running_browsers
        self._report: ScanReport | None = None
        self._last_result: DirectPortResult | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Direct Port to Another Domain (Optional)")
        title.setObjectName("TitleLabel")
        subtitle = QLabel(
            "Write selected entries directly into a closed Chromium browser profile for a new domain."
        )
        subtitle.setObjectName("SubtitleLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        warn_frame = QFrame()
        warn_frame.setObjectName("WarningBanner")
        w_layout = QVBoxLayout(warn_frame)
        w_layout.setContentsMargins(12, 10, 12, 10)
        warn_label = QLabel(
            "Safety Notice: Unlike the default read-only JSON backup, Direct Port modifies the target "
            "browser's localStorage database. The target browser MUST be closed completely. "
            "An automatic backup of the target LevelDB folder is created before any write."
        )
        warn_label.setWordWrap(True)
        w_layout.addWidget(warn_label)
        layout.addWidget(warn_frame)

        card = QFrame()
        card.setObjectName("Card")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(16, 14, 16, 14)
        c_layout.setSpacing(10)

        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        c_layout.addWidget(self.summary_label)

        dest_header = QLabel("1. Destination Website URL (New Domain)")
        dest_header.setObjectName("SectionHeader")
        c_layout.addWidget(dest_header)

        self.target_url_input = QLineEdit()
        self.target_url_input.setPlaceholderText("https://new-domain.example.com")
        self.target_url_input.textChanged.connect(self._validate_target_url)
        c_layout.addWidget(self.target_url_input)

        self.url_hint = QLabel("")
        self.url_hint.setWordWrap(True)
        c_layout.addWidget(self.url_hint)

        prof_header = QLabel("2. Target Chromium Browser Profile")
        prof_header.setObjectName("SectionHeader")
        c_layout.addWidget(prof_header)

        self.profile_combo = QComboBox()
        c_layout.addWidget(self.profile_combo)

        self.overwrite_checkbox = QCheckBox(
            "Overwrite keys that already exist on the destination domain (unchecked = safe skip)"
        )
        self.overwrite_checkbox.setChecked(False)
        c_layout.addWidget(self.overwrite_checkbox)

        action_row = QHBoxLayout()
        action_row.addStretch()
        self.port_btn = QPushButton("Port Entries to Target Domain")
        self.port_btn.setObjectName("PrimaryButton")
        self.port_btn.clicked.connect(self._perform_port)
        action_row.addWidget(self.port_btn)
        c_layout.addLayout(action_row)
        layout.addWidget(card)

        self.success_frame = QFrame()
        self.success_frame.setObjectName("SuccessBanner")
        s_layout = QVBoxLayout(self.success_frame)
        s_layout.setContentsMargins(14, 12, 14, 12)
        s_layout.setSpacing(8)

        self.success_title = QLabel("Direct port completed and verified!")
        self.success_title.setObjectName("SectionHeader")
        self.success_details = QLabel("")
        self.success_details.setWordWrap(True)

        btn_row = QHBoxLayout()
        self.open_backup_btn = QPushButton("Open Automatic Backup Folder")
        self.open_backup_btn.clicked.connect(self._open_backup_folder)
        btn_row.addWidget(self.open_backup_btn)
        btn_row.addStretch()

        s_layout.addWidget(self.success_title)
        s_layout.addWidget(self.success_details)
        s_layout.addLayout(btn_row)
        self.success_frame.setVisible(False)
        layout.addWidget(self.success_frame)

        layout.addStretch()

        footer = QHBoxLayout()
        self.back_btn = QPushButton("← Back to Results")
        self.back_btn.clicked.connect(self.back_requested.emit)
        self.new_scan_btn = QPushButton("Start New Scan")
        self.new_scan_btn.clicked.connect(self.new_scan_requested.emit)
        footer.addWidget(self.back_btn)
        footer.addStretch()
        footer.addWidget(self.new_scan_btn)
        layout.addLayout(footer)

    def set_report(self, report: ScanReport) -> None:
        self._report = report
        self._last_result = None
        self.success_frame.setVisible(False)
        self.overwrite_checkbox.setChecked(False)

        entries = report.all_entries
        selected = [e for e in entries if e.selected and not e.excluded_by_default]
        excluded = sum(1 for e in entries if e.excluded_by_default)
        selected_bytes = sum(e.size_bytes for e in selected)

        self.summary_label.setText(
            f"Source origin: {report.target_origin}\n"
            f"Entries selected to port: {len(selected)} ({format_bytes(selected_bytes)})\n"
            f"Sensitive/excluded entries omitted: {excluded}"
        )

        # Populate target Chromium profiles
        self.profile_combo.clear()
        all_profiles = [p for p in self._scanner.discover_profiles() if p.engine == "chromium"]
        source_paths = {r.profile.profile_path for r in report.profile_results if r.entries}
        default_index = 0
        for idx, prof in enumerate(all_profiles):
            self.profile_combo.addItem(
                f"{prof.browser_name} — {prof.display_name} ({prof.profile_id})",
                prof,
            )
            if prof.profile_path in source_paths:
                default_index = idx
        if all_profiles:
            self.profile_combo.setCurrentIndex(default_index)

        self._validate_target_url()

    def _validate_target_url(self) -> bool:
        raw = self.target_url_input.text().strip()
        try:
            parsed = parse_origin(raw)
            self.url_hint.setText(f"Normalized destination origin: {parsed.origin}")
            self.url_hint.setStyleSheet("color: #1a7f37;")
            valid = True
        except InvalidUrlError as exc:
            self.url_hint.setText(str(exc) if raw else "Enter the destination URL (e.g. https://new-site.com).")
            self.url_hint.setStyleSheet("color: #cf222e;" if raw else "color: #57606a;")
            valid = False

        has_selected = bool(
            self._report
            and any(e.selected and not e.excluded_by_default for e in self._report.all_entries)
        )
        has_target_profile = self.profile_combo.count() > 0
        self.port_btn.setEnabled(bool(valid and has_selected and has_target_profile))
        return valid

    def _perform_port(self) -> None:
        if self._report is None or not self._validate_target_url():
            return
        prof = self.profile_combo.currentData()
        if not isinstance(prof, BrowserProfile):
            return

        target_url = self.target_url_input.text().strip()
        parsed_target = parse_origin(target_url)

        reply = QMessageBox.question(
            self,
            "Confirm Direct Domain Port",
            f"Port selected entries from {self._report.target_origin} directly into:\n\n"
            f"• Destination origin: {parsed_target.origin}\n"
            f"• Target browser profile: {prof.browser_name} — {prof.display_name}\n\n"
            f"Make sure {prof.browser_name} is completely closed. An automatic backup of the target "
            "LevelDB folder will be created first. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            res = self._scanner.port_entries(
                self._report.all_entries,
                parsed_target.origin,
                prof,
                overwrite_existing=self.overwrite_checkbox.isChecked(),
                include_excluded=False,
                check_running_browsers=self._check_running_browsers,
            )
        except RecoveryToolError as exc:
            QMessageBox.critical(self, "Direct Port Failed", str(exc))
            return

        self._last_result = res
        backup_note = str(res.backup_dir) if res.backup_dir else "None (no existing DB needed backup)"
        self.success_details.setText(
            f"Ported {res.ported_count} entry/entries to {res.target_origin} in "
            f"{res.target_browser_name} ({res.target_profile_name}).\n"
            f"Skipped existing conflicts: {res.skipped_conflicts}   •   "
            f"Sensitive excluded: {res.skipped_excluded}\n"
            f"Automatic backup saved at:\n{backup_note}"
        )
        self.open_backup_btn.setEnabled(res.backup_dir is not None)
        self.success_frame.setVisible(True)

    def _open_backup_folder(self) -> None:
        if self._last_result and self._last_result.backup_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_result.backup_dir)))
