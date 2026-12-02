"""Scanning progress screen displaying active browser/profile and non-sensitive diagnostics."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class ScanPage(QWidget):
    """Progress view shown while ScanWorker reads browser profiles in a background thread."""

    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        title = QLabel("Scanning Browser Storage")
        title.setObjectName("TitleLabel")
        subtitle = QLabel("Reading temporary copies of localStorage databases in read-only mode...")
        subtitle.setObjectName("SubtitleLabel")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(16, 16, 16, 16)
        c_layout.setSpacing(10)

        self.browser_label = QLabel("Browser: —")
        self.browser_label.setObjectName("SectionHeader")
        self.profile_label = QLabel("Profile: —")
        self.matches_label = QLabel("Matching records found: 0")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)

        c_layout.addWidget(self.browser_label)
        c_layout.addWidget(self.profile_label)
        c_layout.addWidget(self.progress_bar)
        c_layout.addWidget(self.matches_label)

        diag_header = QLabel("Diagnostics & Warnings (technical info only — values are never logged)")
        diag_header.setObjectName("SectionHeader")
        c_layout.addWidget(diag_header)

        self.diag_log = QPlainTextEdit()
        self.diag_log.setReadOnly(True)
        c_layout.addWidget(self.diag_log, stretch=1)
        layout.addWidget(card, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_btn = QPushButton("Cancel Scan")
        self.cancel_btn.clicked.connect(self._on_cancel)
        footer.addWidget(self.cancel_btn)
        layout.addLayout(footer)

    def reset(self, total_profiles: int, target_origin: str) -> None:
        self.browser_label.setText("Browser: Preparing...")
        self.profile_label.setText("Profile: —")
        self.matches_label.setText("Matching records found: 0")
        self.progress_bar.setRange(0, max(1, total_profiles))
        self.progress_bar.setValue(0)
        self.diag_log.setPlainText(f"Starting read-only scan for origin: {target_origin}")
        self.cancel_btn.setEnabled(True)

    def update_progress(
        self,
        current: int,
        total: int,
        browser_name: str,
        profile_name: str,
        found_count: int,
    ) -> None:
        self.browser_label.setText(f"Current Browser: {browser_name}")
        self.profile_label.setText(f"Current Profile: {profile_name} ({current}/{total})")
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(current)
        self.matches_label.setText(f"Matching records found: {found_count}")

    def append_diagnostic(self, text: str) -> None:
        self.diag_log.appendPlainText(text)

    def _on_cancel(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.diag_log.appendPlainText("Cancellation requested — finishing current step...")
        self.cancel_requested.emit()
