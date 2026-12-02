"""Export screen for writing the portable JSON backup and showing website import steps."""

from __future__ import annotations

import pathlib

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.exceptions import ExportError
from app.core.exporter import export_backup_to_file
from app.core.models import BackupMetadata, ScanReport
from app.core.url_parser import default_backup_filename, parse_origin
from app.gui.styles import format_bytes


class ExportPage(QWidget):
    """Final screen allowing destination selection and JSON backup export."""

    back_requested = Signal()
    new_scan_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._report: ScanReport | None = None
        self._last_export: BackupMetadata | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        title = QLabel("Export JSON Backup")
        title.setObjectName("TitleLabel")
        subtitle = QLabel("Save your recovered localStorage entries to a portable offline JSON file.")
        subtitle.setObjectName("SubtitleLabel")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(16, 16, 16, 16)
        c_layout.setSpacing(10)

        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        c_layout.addWidget(self.summary_label)

        dest_header = QLabel("Destination File")
        dest_header.setObjectName("SectionHeader")
        c_layout.addWidget(dest_header)

        path_row = QHBoxLayout()
        self.path_input = QLineEdit()
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self._browse_destination)
        path_row.addWidget(self.path_input, stretch=1)
        path_row.addWidget(self.browse_btn)
        c_layout.addLayout(path_row)

        export_row = QHBoxLayout()
        export_row.addStretch()
        self.export_btn = QPushButton("Export JSON Backup")
        self.export_btn.setObjectName("PrimaryButton")
        self.export_btn.clicked.connect(self._perform_export)
        export_row.addWidget(self.export_btn)
        c_layout.addLayout(export_row)

        layout.addWidget(card)

        # Success panel (revealed after export)
        self.success_frame = QFrame()
        self.success_frame.setObjectName("SuccessBanner")
        s_layout = QVBoxLayout(self.success_frame)
        s_layout.setContentsMargins(14, 12, 14, 12)
        s_layout.setSpacing(8)

        self.success_title = QLabel("Backup exported successfully!")
        self.success_title.setObjectName("SectionHeader")
        self.success_details = QLabel("")
        self.success_details.setWordWrap(True)
        self.import_instructions = QLabel(
            "Next steps to restore your data on the new website:\n"
            "1. Open the new website in your browser.\n"
            "2. Open the website's Backup / Import tool.\n"
            "3. Upload the exported .json file above to restore your saved entries.\n"
            "Keep this file private and delete it once migration is complete."
        )
        self.import_instructions.setWordWrap(True)

        btn_row = QHBoxLayout()
        self.copy_path_btn = QPushButton("Copy File Path")
        self.copy_path_btn.clicked.connect(self._copy_path)
        self.open_folder_btn = QPushButton("Open Containing Folder")
        self.open_folder_btn.clicked.connect(self._open_folder)
        btn_row.addWidget(self.copy_path_btn)
        btn_row.addWidget(self.open_folder_btn)
        btn_row.addStretch()

        s_layout.addWidget(self.success_title)
        s_layout.addWidget(self.success_details)
        s_layout.addWidget(self.import_instructions)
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
        self._last_export = None
        self.success_frame.setVisible(False)

        entries = report.all_entries
        selected = [e for e in entries if e.selected and not e.excluded_by_default]
        excluded = sum(1 for e in entries if e.excluded_by_default)
        selected_bytes = sum(e.size_bytes for e in selected)

        self.summary_label.setText(
            f"Source origin: {report.target_origin}\n"
            f"Entries selected for export: {len(selected)} ({format_bytes(selected_bytes)})\n"
            f"Sensitive/excluded entries omitted: {excluded}"
        )
        parsed = parse_origin(report.target_origin)
        default_name = default_backup_filename(parsed)
        default_dir = pathlib.Path.home() / "Desktop"
        if not default_dir.is_dir():
            default_dir = pathlib.Path.home()
        self.path_input.setText(str(default_dir / default_name))
        self.export_btn.setEnabled(len(selected) > 0)

    def _browse_destination(self) -> None:
        current = self.path_input.text().strip()
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save JSON Backup",
            current,
            "JSON Files (*.json);;All Files (*)",
        )
        if chosen:
            self.path_input.setText(chosen)

    def _perform_export(self) -> None:
        if self._report is None:
            return
        dest_text = self.path_input.text().strip()
        if not dest_text:
            QMessageBox.warning(self, "Missing Destination", "Please choose a destination file path.")
            return

        dest_path = pathlib.Path(dest_text)
        try:
            meta = export_backup_to_file(
                dest_path,
                self._report.target_origin,
                self._report.all_entries,
                include_excluded=False,
            )
        except ExportError as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
            return

        self._last_export = meta
        resolved = meta.output_path.resolve()
        self.success_details.setText(
            f"Saved {meta.exported_count} entry/entries ({format_bytes(meta.total_size_bytes)}) to:\n{resolved}"
        )
        self.success_frame.setVisible(True)

    def _copy_path(self) -> None:
        if self._last_export is not None:
            QGuiApplication.clipboard().setText(str(self._last_export.output_path.resolve()))

    def _open_folder(self) -> None:
        if self._last_export is not None:
            folder = self._last_export.output_path.resolve().parent
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
