"""Main setup screen: URL entry, browser status, and profile selection."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.exceptions import InvalidUrlError
from app.core.models import BrowserId, BrowserProfile
from app.core.scanner import RecoveryScanner
from app.core.security import PRIVACY_NOTICE
from app.core.url_parser import DEFAULT_TARGET_URL, parse_origin


class SetupPage(QWidget):
    """Initial configuration screen for selecting origin and browser profiles."""

    scan_requested = Signal(str, list, bool)  # (target_url, selected_profiles, include_related)

    def __init__(self, scanner: RecoveryScanner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scanner = scanner
        self._profiles: list[BrowserProfile] = []
        self._running_browsers: dict[BrowserId, list[str]] = {}
        self._build_ui()
        self.refresh_browsers_and_profiles()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Website Recovery")
        title.setObjectName("TitleLabel")
        subtitle = QLabel("Recover your previous website data without needing access to the original website.")
        subtitle.setObjectName("SubtitleLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Privacy banner
        privacy_frame = QFrame()
        privacy_frame.setObjectName("NoticeBanner")
        p_layout = QVBoxLayout(privacy_frame)
        p_layout.setContentsMargins(12, 10, 12, 10)
        privacy_label = QLabel(PRIVACY_NOTICE)
        privacy_label.setWordWrap(True)
        p_layout.addWidget(privacy_label)
        layout.addWidget(privacy_frame)

        # URL card
        url_card = QFrame()
        url_card.setObjectName("Card")
        u_layout = QVBoxLayout(url_card)
        u_layout.setContentsMargins(14, 12, 14, 12)
        u_layout.setSpacing(6)

        url_header = QLabel("1. Original Website URL")
        url_header.setObjectName("SectionHeader")
        u_layout.addWidget(url_header)

        self.url_input = QLineEdit(DEFAULT_TARGET_URL)
        self.url_input.setPlaceholderText("https://clerk.mahyarbhz.blog")
        self.url_input.textChanged.connect(self._validate_url)
        u_layout.addWidget(self.url_input)

        self.origin_hint = QLabel("")
        self.origin_hint.setWordWrap(True)
        u_layout.addWidget(self.origin_hint)

        self.related_checkbox = QCheckBox(
            "Also scan related origins separately (subdomains, http/https, other ports, partitioned storage)"
        )
        self.related_checkbox.setChecked(False)
        u_layout.addWidget(self.related_checkbox)
        layout.addWidget(url_card)

        # Browsers + running warning
        browser_card = QFrame()
        browser_card.setObjectName("Card")
        b_layout = QVBoxLayout(browser_card)
        b_layout.setContentsMargins(14, 12, 14, 12)
        b_layout.setSpacing(8)

        b_top = QHBoxLayout()
        b_header = QLabel("2. Detected Chromium Browsers")
        b_header.setObjectName("SectionHeader")
        b_top.addWidget(b_header)
        b_top.addStretch()
        self.refresh_btn = QPushButton("Refresh && Check Running Browsers")
        self.refresh_btn.clicked.connect(self.refresh_browsers_and_profiles)
        b_top.addWidget(self.refresh_btn)
        b_layout.addLayout(b_top)

        self.browser_summary_label = QLabel("")
        self.browser_summary_label.setWordWrap(True)
        b_layout.addWidget(self.browser_summary_label)

        self.running_warning_frame = QFrame()
        self.running_warning_frame.setObjectName("WarningBanner")
        rw_layout = QVBoxLayout(self.running_warning_frame)
        rw_layout.setContentsMargins(10, 8, 10, 8)
        self.running_warning_label = QLabel("")
        self.running_warning_label.setWordWrap(True)
        rw_layout.addWidget(self.running_warning_label)
        b_layout.addWidget(self.running_warning_frame)

        # Profiles list
        p_top = QHBoxLayout()
        p_header = QLabel("3. Detected Browser Profiles")
        p_header.setObjectName("SectionHeader")
        p_top.addWidget(p_header)
        p_top.addStretch()
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        self.deselect_all_btn = QPushButton("Deselect All")
        self.deselect_all_btn.clicked.connect(lambda: self._set_all_checked(False))
        p_top.addWidget(self.select_all_btn)
        p_top.addWidget(self.deselect_all_btn)
        b_layout.addLayout(p_top)

        self.profiles_list = QListWidget()
        self.profiles_list.itemChanged.connect(self._update_scan_button_state)
        b_layout.addWidget(self.profiles_list, stretch=1)
        layout.addWidget(browser_card, stretch=1)

        # Bottom action bar
        footer = QHBoxLayout()
        footer.addStretch()
        self.scan_btn = QPushButton("Scan Selected Profiles")
        self.scan_btn.setObjectName("PrimaryButton")
        self.scan_btn.clicked.connect(self._on_scan_clicked)
        footer.addWidget(self.scan_btn)
        layout.addLayout(footer)

        self._validate_url()

    def _validate_url(self) -> bool:
        text = self.url_input.text()
        try:
            parsed = parse_origin(text)
            self.origin_hint.setText(f"Exact origin to match: {parsed.origin}")
            self.origin_hint.setStyleSheet("color: #1a7f37;")
            valid = True
        except InvalidUrlError as exc:
            self.origin_hint.setText(str(exc))
            self.origin_hint.setStyleSheet("color: #cf222e;")
            valid = False
        self._update_scan_button_state(url_valid=valid)
        return valid

    def refresh_browsers_and_profiles(self) -> None:
        self._profiles = self._scanner.discover_profiles()
        self._running_browsers = self._scanner.check_running_browsers(self._profiles)

        # Summarize per adapter
        counts: dict[BrowserId, int] = {a.browser_id: 0 for a in self._scanner.adapters}
        for prof in self._profiles:
            counts[prof.browser_id] = counts.get(prof.browser_id, 0) + 1

        summary_parts: list[str] = []
        for adapter in self._scanner.adapters:
            cnt = counts.get(adapter.browser_id, 0)
            running_procs = adapter.running_processes()
            if running_procs:
                self._running_browsers[adapter.browser_id] = running_procs
            status = "Running — close before scanning" if running_procs else ("Detected" if cnt else "Not found")
            summary_parts.append(f"{adapter.browser_name}: {cnt} profile(s) [{status}]")
        self.browser_summary_label.setText("   •   ".join(summary_parts))

        if self._running_browsers:
            names = ", ".join(
                a.browser_name for a in self._scanner.adapters if a.browser_id in self._running_browsers
            )
            self.running_warning_label.setText(
                f"Browser running warning: {names} is currently open. "
                "Please close your browser completely (check system tray / Dock) and click "
                "'Refresh & Check Running Browsers' before scanning."
            )
            self.running_warning_frame.setVisible(True)
        else:
            self.running_warning_frame.setVisible(False)

        self.profiles_list.blockSignals(True)
        self.profiles_list.clear()
        for prof in self._profiles:
            storage_note = "localStorage present" if prof.storage_path else "no localStorage folder"
            label = f"{prof.browser_name}  —  {prof.display_name} ({prof.profile_id})  [{storage_note}]"
            item = QListWidgetItem(label)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if prof.storage_path is not None else Qt.CheckState.Unchecked
            )
            item.setData(Qt.ItemDataRole.UserRole, prof)
            self.profiles_list.addItem(item)
        self.profiles_list.blockSignals(False)
        self._update_scan_button_state()

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.profiles_list.blockSignals(True)
        for i in range(self.profiles_list.count()):
            self.profiles_list.item(i).setCheckState(state)
        self.profiles_list.blockSignals(False)
        self._update_scan_button_state()

    def selected_profiles(self) -> list[BrowserProfile]:
        selected: list[BrowserProfile] = []
        for i in range(self.profiles_list.count()):
            item = self.profiles_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                prof = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(prof, BrowserProfile):
                    selected.append(prof)
        return selected

    def _update_scan_button_state(self, *args, url_valid: bool | None = None) -> None:
        if url_valid is None:
            try:
                parse_origin(self.url_input.text())
                url_valid = True
            except InvalidUrlError:
                url_valid = False
        has_profiles = len(self.selected_profiles()) > 0
        self.scan_btn.setEnabled(bool(url_valid and has_profiles))

    def _on_scan_clicked(self) -> None:
        if not self._validate_url():
            return
        profiles = self.selected_profiles()
        if not profiles:
            return

        # Re-check running browsers right before launching scan
        running = self._scanner.check_running_browsers(profiles)
        if running:
            running_names = ", ".join(
                sorted({p.browser_name for p in profiles if p.browser_id in running})
            )
            QMessageBox.warning(
                self,
                "Please Close Running Browser",
                f"{running_names} is still running.\n\n"
                "To avoid reading locked or incomplete storage files, please close "
                f"{running_names} completely (including background/tray windows) and try again.",
            )
            self.refresh_browsers_and_profiles()
            return

        self.scan_requested.emit(
            self.url_input.text().strip(),
            profiles,
            self.related_checkbox.isChecked(),
        )
