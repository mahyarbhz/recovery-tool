"""Results preview screen with masked sensitive values and per-entry export selection."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.models import LocalStorageEntry, ScanReport
from app.core.security import mask_value
from app.gui.styles import format_bytes


class ResultsPage(QWidget):
    """Displays recovered localStorage entries for inspection and export selection."""

    back_requested = Signal()
    export_requested = Signal(object)  # ScanReport
    port_requested = Signal(object)  # ScanReport

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._report: ScanReport | None = None
        self._entries: list[LocalStorageEntry] = []
        self._related_entries: list[LocalStorageEntry] = []
        self._reveal_sensitive = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel("Recovered LocalStorage Entries")
        title.setObjectName("TitleLabel")
        layout.addWidget(title)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("SubtitleLabel")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        # Sensitive data warning banner
        warn_frame = QFrame()
        warn_frame.setObjectName("WarningBanner")
        w_layout = QVBoxLayout(warn_frame)
        w_layout.setContentsMargins(10, 8, 10, 8)
        self.warning_label = QLabel(
            "Warning: localStorage may contain sensitive information. Passwords, tokens, and session "
            "credentials are masked and excluded from export by default."
        )
        self.warning_label.setWordWrap(True)
        w_layout.addWidget(self.warning_label)
        layout.addWidget(warn_frame)

        # Diagnostics box (shown only when warnings/errors exist)
        self.diag_frame = QFrame()
        self.diag_frame.setObjectName("Card")
        d_layout = QVBoxLayout(self.diag_frame)
        d_layout.setContentsMargins(10, 8, 10, 8)
        self.diag_label = QLabel("")
        self.diag_label.setWordWrap(True)
        d_layout.addWidget(self.diag_label)
        self.diag_frame.setVisible(False)
        layout.addWidget(self.diag_frame)

        # Toolbar
        tools = QHBoxLayout()
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter by key name...")
        self.filter_input.textChanged.connect(self._apply_filter)
        tools.addWidget(self.filter_input, stretch=1)

        self.reveal_checkbox = QCheckBox("Reveal masked values in preview")
        self.reveal_checkbox.toggled.connect(self._on_reveal_toggled)
        tools.addWidget(self.reveal_checkbox)

        self.select_non_excluded_btn = QPushButton("Select All Non-Excluded")
        self.select_non_excluded_btn.clicked.connect(self._select_all_non_excluded)
        self.deselect_all_btn = QPushButton("Deselect All")
        self.deselect_all_btn.clicked.connect(self._deselect_all)
        tools.addWidget(self.select_non_excluded_btn)
        tools.addWidget(self.deselect_all_btn)
        layout.addLayout(tools)

        # Tabs: Exact Origin vs Optional Related Origins
        self.tabs = QTabWidget()
        self.exact_table = self._create_table(with_origin_col=False)
        self.tabs.addTab(self.exact_table, "Exact Origin Entries (0)")

        self.related_table = self._create_table(with_origin_col=True)
        self.related_tab_index = self.tabs.addTab(self.related_table, "Related Origins (Separate, 0)")
        self.tabs.setTabVisible(self.related_tab_index, False)
        layout.addWidget(self.tabs, stretch=1)

        # Bottom navigation
        footer = QHBoxLayout()
        self.back_btn = QPushButton("← Back to Setup")
        self.back_btn.clicked.connect(self.back_requested.emit)
        footer.addWidget(self.back_btn)
        footer.addStretch()
        self.selected_count_label = QLabel("Selected for export: 0")
        footer.addWidget(self.selected_count_label)
        self.port_btn = QPushButton("Direct Port to Another Domain...")
        self.port_btn.clicked.connect(self._on_port)
        footer.addWidget(self.port_btn)
        self.continue_btn = QPushButton("Continue to JSON Export (Read-Only) →")
        self.continue_btn.setObjectName("PrimaryButton")
        self.continue_btn.clicked.connect(self._on_continue)
        footer.addWidget(self.continue_btn)
        layout.addLayout(footer)

    def _create_table(self, *, with_origin_col: bool) -> QTableWidget:
        headers = (
            ["Key", "Value", "Origin", "Browser / Profile", "Size", "Export"]
            if with_origin_col
            else ["Key", "Value", "Browser / Profile", "Size", "Export"]
        )
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for idx in range(2, len(headers) - 1):
            header.setSectionResizeMode(idx, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(headers) - 1, QHeaderView.ResizeMode.ResizeToContents)
        table.setColumnWidth(0, 200)
        table.itemChanged.connect(self._on_table_item_changed)
        return table

    def set_report(self, report: ScanReport) -> None:
        self._report = report
        self._entries = report.all_entries
        self._related_entries = report.all_related_entries
        self.filter_input.clear()
        self.reveal_checkbox.setChecked(False)
        self._reveal_sensitive = False

        diags = report.all_diagnostics
        if diags:
            lines = [
                f"[{d.level.upper()}] {d.browser_name} ({d.profile_name}): {d.message}"
                if d.browser_name
                else f"[{d.level.upper()}] {d.message}"
                for d in diags[:8]
            ]
            if len(diags) > 8:
                lines.append(f"... and {len(diags) - 8} more diagnostic message(s).")
            self.diag_label.setText("\n".join(lines))
            self.diag_frame.setVisible(True)
        else:
            self.diag_frame.setVisible(False)

        self._populate_table(self.exact_table, self._entries, with_origin_col=False)
        self.tabs.setTabText(0, f"Exact Origin Entries ({len(self._entries)})")

        if self._related_entries:
            self._populate_table(self.related_table, self._related_entries, with_origin_col=True)
            self.tabs.setTabText(
                self.related_tab_index,
                f"Related Origins (Separate, {len(self._related_entries)})",
            )
            self.tabs.setTabVisible(self.related_tab_index, True)
        else:
            self.tabs.setTabVisible(self.related_tab_index, False)

        self._refresh_summary()

    def _populate_table(
        self,
        table: QTableWidget,
        entries: list[LocalStorageEntry],
        *,
        with_origin_col: bool,
    ) -> None:
        table.blockSignals(True)
        table.setRowCount(len(entries))
        export_col = 5 if with_origin_col else 4

        for row, entry in enumerate(entries):
            key_item = QTableWidgetItem(entry.key)
            key_item.setFlags(key_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if entry.is_sensitive and entry.sensitivity_reason:
                key_item.setToolTip(f"Sensitive ({entry.sensitivity_reason})")
            table.setItem(row, 0, key_item)

            preview = mask_value(entry.value, reveal=(not entry.is_sensitive) or self._reveal_sensitive)
            val_item = QTableWidgetItem(preview)
            val_item.setFlags(val_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 1, val_item)

            col = 2
            if with_origin_col:
                orig_item = QTableWidgetItem(entry.origin)
                orig_item.setFlags(orig_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, orig_item)
                col += 1

            src_item = QTableWidgetItem(f"{entry.browser_name} / {entry.profile_name}")
            src_item.setFlags(src_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, col, src_item)

            size_item = QTableWidgetItem(format_bytes(entry.size_bytes))
            size_item.setFlags(size_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, col + 1, size_item)

            export_item = QTableWidgetItem("Excluded" if entry.excluded_by_default else "")
            export_item.setData(Qt.ItemDataRole.UserRole, entry)
            if entry.excluded_by_default:
                export_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                export_item.setCheckState(Qt.CheckState.Unchecked)
                export_item.setToolTip(
                    "Excluded by security policy (sensitive token/credential)."
                )
            else:
                export_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                export_item.setCheckState(
                    Qt.CheckState.Checked if entry.selected else Qt.CheckState.Unchecked
                )
            table.setItem(row, export_col, export_item)

        table.blockSignals(False)

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, LocalStorageEntry) and not entry.excluded_by_default:
            entry.selected = item.checkState() == Qt.CheckState.Checked
            self._refresh_summary()

    def _on_reveal_toggled(self, checked: bool) -> None:
        self._reveal_sensitive = checked
        self._populate_table(self.exact_table, self._entries, with_origin_col=False)
        if self._related_entries:
            self._populate_table(self.related_table, self._related_entries, with_origin_col=True)
        self._apply_filter(self.filter_input.text())

    def _apply_filter(self, text: str) -> None:
        query = text.strip().lower()
        for table in (self.exact_table, self.related_table):
            for row in range(table.rowCount()):
                key_item = table.item(row, 0)
                match = (not query) or (key_item is not None and query in key_item.text().lower())
                table.setRowHidden(row, not match)

    def _select_all_non_excluded(self) -> None:
        for e in self._entries:
            e.selected = not e.excluded_by_default
        self._populate_table(self.exact_table, self._entries, with_origin_col=False)
        self._apply_filter(self.filter_input.text())
        self._refresh_summary()

    def _deselect_all(self) -> None:
        for e in self._entries:
            e.selected = False
        self._populate_table(self.exact_table, self._entries, with_origin_col=False)
        self._apply_filter(self.filter_input.text())
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        if self._report is None:
            return
        total = len(self._entries)
        total_size = format_bytes(self._report.total_size_bytes)
        selected = sum(1 for e in self._entries if e.selected and not e.excluded_by_default)
        excluded = sum(1 for e in self._entries if e.excluded_by_default)
        self.summary_label.setText(
            f"Target origin: {self._report.target_origin}   •   "
            f"Recovered entries: {total}   •   "
            f"Estimated size: {total_size}   •   "
            f"Sensitive excluded: {excluded}"
        )
        self.selected_count_label.setText(f"Selected for export: {selected}")
        self.continue_btn.setEnabled(total > 0)
        self.port_btn.setEnabled(selected > 0)

    def _on_continue(self) -> None:
        if self._report is not None:
            self.export_requested.emit(self._report)

    def _on_port(self) -> None:
        if self._report is not None:
            self.port_requested.emit(self._report)
