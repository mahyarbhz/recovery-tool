"""Headless PySide6 GUI tests covering Setup, Scanning, Results, and Export workflow."""

from __future__ import annotations

import json
import os
import pathlib
from unittest import mock

# Run Qt offscreen so tests work reliably in headless/CI environments
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app.browsers.chrome import ChromeAdapter
from app.core.models import BrowserId
from app.core.scanner import RecoveryScanner
from app.gui.main_window import MainWindow
from tests.fixtures.builders import build_chromium_leveldb, write_local_state


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_gui_full_recovery_workflow_and_masking(tmp_path: pathlib.Path):
    _qapp()
    chrome_root = tmp_path / "Chrome"
    build_chromium_leveldb(
        chrome_root / "Default" / "Local Storage" / "leveldb",
        log_entries=[
            (2, 1, "https://clerk.mahyarbhz.blog", "user_notes", "یادداشت کاربر"),
            (3, 1, "https://clerk.mahyarbhz.blog", "access_token", "super_secret_token"),
            (4, 1, "https://clerk.mahyarbhz.blog", "theme", "dark"),
            (5, 1, "http://clerk.mahyarbhz.blog", "http_only", "related_value"),
        ],
    )
    write_local_state(chrome_root, {"Default": "Personal"})

    chrome = ChromeAdapter()
    scanner = RecoveryScanner(adapters=[chrome])
    profiles = scanner.discover_profiles(custom_roots={BrowserId.CHROME: [chrome_root]})

    with (
        mock.patch.object(scanner, "discover_profiles", return_value=profiles),
        mock.patch.object(scanner, "check_running_browsers", return_value={}),
        mock.patch.object(chrome, "running_processes", return_value=[]),
    ):
        win = MainWindow(scanner=scanner, check_running_browsers=False)
        win.show()
        assert win.stack.currentWidget() is win.setup_page
        assert win.setup_page.url_input.text() == "https://clerk.mahyarbhz.blog"
        assert win.setup_page.profiles_list.count() == 1
        assert win.setup_page.scan_btn.isEnabled()

        # Invalid URL disables Scan button
        win.setup_page.url_input.setText("not-a-valid-url")
        assert not win.setup_page.scan_btn.isEnabled()

        # Restore valid URL and enable related origins
        win.setup_page.url_input.setText("https://clerk.mahyarbhz.blog")
        win.setup_page.related_checkbox.setChecked(True)
        assert win.setup_page.scan_btn.isEnabled()

        # Trigger scan and wait for background thread to finish
        win.setup_page.scan_btn.click()
        for _ in range(100):
            QApplication.processEvents()
            if win.stack.currentWidget() is win.results_page:
                break
            QTest.qWait(25)

        assert win.stack.currentWidget() is win.results_page
        table = win.results_page.exact_table
        assert table.rowCount() == 3

        # Verify sensitive value is masked by default & excluded from export
        row_by_key = {table.item(r, 0).text(): r for r in range(table.rowCount())}
        token_row = row_by_key["access_token"]
        assert table.item(token_row, 1).text().startswith("••••••••")
        assert table.item(token_row, 4).checkState() == Qt.CheckState.Unchecked
        assert "Excluded" in table.item(token_row, 4).text()

        notes_row = row_by_key["user_notes"]
        assert table.item(notes_row, 1).text() == "یادداشت کاربر"
        assert table.item(notes_row, 4).checkState() == Qt.CheckState.Checked

        # Reveal toggle unmasks preview without making it exportable
        win.results_page.reveal_checkbox.setChecked(True)
        assert table.item(token_row, 1).text() == "super_secret_token"
        assert table.item(token_row, 4).checkState() == Qt.CheckState.Unchecked

        # Related origins tab is visible and separate
        assert win.results_page.tabs.isTabVisible(win.results_page.related_tab_index)
        assert win.results_page.related_table.rowCount() == 1

        # Continue to Export and write JSON
        win.results_page.continue_btn.click()
        assert win.stack.currentWidget() is win.export_page
        dest = tmp_path / "website-backup-clerk-mahyarbhz-blog.json"
        win.export_page.path_input.setText(str(dest))
        win.export_page.export_btn.click()

        assert dest.is_file()
        assert not win.export_page.success_frame.isHidden()
        exported = json.loads(dest.read_text(encoding="utf-8"))
        assert exported["entries"] == {"theme": "dark", "user_notes": "یادداشت کاربر"}
        assert "access_token" not in exported["entries"]
        assert "http_only" not in exported["entries"]

        # Go back to results, deselect "theme", and re-export
        win.export_page.back_btn.click()
        assert win.stack.currentWidget() is win.results_page
        theme_row = row_by_key["theme"]
        table.item(theme_row, 4).setCheckState(Qt.CheckState.Unchecked)
        win.results_page.continue_btn.click()
        win.export_page.path_input.setText(str(dest))
        win.export_page.export_btn.click()
        exported_2 = json.loads(dest.read_text(encoding="utf-8"))
        assert exported_2["entries"] == {"user_notes": "یادداشت کاربر"}

        win.close()
        QApplication.processEvents()


def test_gui_shows_running_browser_warning(tmp_path: pathlib.Path):
    _qapp()
    chrome_root = tmp_path / "Chrome"
    build_chromium_leveldb(
        chrome_root / "Default" / "Local Storage" / "leveldb",
        log_entries=[(2, 1, "https://clerk.mahyarbhz.blog", "k", "v")],
    )
    chrome = ChromeAdapter()
    scanner = RecoveryScanner(adapters=[chrome])
    profiles = scanner.discover_profiles(custom_roots={BrowserId.CHROME: [chrome_root]})

    with (
        mock.patch.object(scanner, "discover_profiles", return_value=profiles),
        mock.patch.object(scanner, "check_running_browsers", return_value={BrowserId.CHROME: ["chrome.exe"]}),
        mock.patch.object(chrome, "running_processes", return_value=["chrome.exe"]),
    ):
        win = MainWindow(scanner=scanner, check_running_browsers=True)
        assert not win.setup_page.running_warning_frame.isHidden()
        assert "Google Chrome" in win.setup_page.running_warning_label.text()
        win.close()
        QApplication.processEvents()


def test_gui_direct_port_workflow(tmp_path: pathlib.Path):
    _qapp()
    chrome_root = tmp_path / "Chrome"
    ls_dir = chrome_root / "Default" / "Local Storage" / "leveldb"
    build_chromium_leveldb(
        ls_dir,
        log_entries=[
            (2, 1, "https://clerk.mahyarbhz.blog", "notes", "متن پورت شده"),
            (3, 1, "https://clerk.mahyarbhz.blog", "access_token", "secret_token"),
        ],
    )
    write_local_state(chrome_root, {"Default": "Personal"})

    chrome = ChromeAdapter()
    scanner = RecoveryScanner(adapters=[chrome])
    profiles = scanner.discover_profiles(custom_roots={BrowserId.CHROME: [chrome_root]})

    with (
        mock.patch.object(scanner, "discover_profiles", return_value=profiles),
        mock.patch.object(scanner, "check_running_browsers", return_value={}),
        mock.patch.object(chrome, "running_processes", return_value=[]),
        mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
    ):
        win = MainWindow(scanner=scanner, check_running_browsers=False)
        win.show()
        win.setup_page.scan_btn.click()
        for _ in range(100):
            QApplication.processEvents()
            if win.stack.currentWidget() is win.results_page:
                break
            QTest.qWait(25)

        assert win.stack.currentWidget() is win.results_page
        win.results_page.port_btn.click()
        assert win.stack.currentWidget() is win.port_page
        assert not win.port_page.port_btn.isEnabled()

        win.port_page.target_url_input.setText("https://new.mahyarbhz.blog")
        assert win.port_page.port_btn.isEnabled()
        win.port_page.port_btn.click()

        assert not win.port_page.success_frame.isHidden()
        assert "Ported 1 entry/entries" in win.port_page.success_details.text()

        # Verify ported entry in LevelDB
        from app.core.url_parser import parse_origin
        from app.storage.chromium_localstorage import ChromiumLocalStorageExtractor

        res = ChromiumLocalStorageExtractor().extract(
            ls_dir, parse_origin("https://new.mahyarbhz.blog"), browser_name="Google Chrome", profile_name="Personal"
        )
        assert [(e.key, e.value) for e in res.entries] == [("notes", "متن پورت شده")]

        win.close()
        QApplication.processEvents()
