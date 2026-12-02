"""End-to-end integration tests for RecoveryScanner, running-browser guard, and logging privacy."""

from __future__ import annotations

import logging
import pathlib
from unittest import mock

from app.browsers.chrome import ChromeAdapter
from app.browsers.edge import EdgeAdapter
from app.browsers.firefox import FirefoxAdapter
from app.core.exporter import export_backup_to_file
from app.core.scanner import RecoveryScanner
from tests.conftest import snapshot_dir_hashes
from tests.fixtures.builders import build_chromium_leveldb, build_firefox_lsng_origin, write_local_state


def test_scanner_multi_browser_multi_profile_and_privacy_logging(tmp_path: pathlib.Path, caplog):
    chrome_root = tmp_path / "Chrome"
    build_chromium_leveldb(
        chrome_root / "Default" / "Local Storage" / "leveldb",
        log_entries=[
            (2, 1, "https://clerk.mahyarbhz.blog", "notes", "SECRET_VALUE_MUST_NOT_BE_LOGGED"),
            (3, 1, "https://clerk.mahyarbhz.blog", "access_token", "SENSITIVE_TOKEN_VALUE"),
        ],
    )
    build_chromium_leveldb(
        chrome_root / "Profile 1" / "Local Storage" / "leveldb",
        log_entries=[
            (2, 1, "https://clerk.mahyarbhz.blog", "work_setting", "enabled"),
        ],
    )
    write_local_state(chrome_root, {"Default": "Personal", "Profile 1": "Work"})

    edge_root = tmp_path / "Edge"
    build_chromium_leveldb(
        edge_root / "Default" / "Local Storage" / "leveldb",
        log_entries=[
            (2, 1, "https://clerk.mahyarbhz.blog", "edge_item", "Edge Value"),
        ],
    )

    fx_root = tmp_path / "Firefox"
    fx_prof = fx_root / "Profiles" / "abc.default-release"
    build_firefox_lsng_origin(
        fx_prof,
        "https+++clerk.mahyarbhz.blog",
        [("fx_key", "مقدار فایرفاکس", 1, 1)],
    )

    scanner = RecoveryScanner(adapters=[ChromeAdapter(), EdgeAdapter(), FirefoxAdapter()])
    profiles = scanner.discover_profiles(
        custom_roots={
            ChromeAdapter.browser_id: [chrome_root],
            EdgeAdapter.browser_id: [edge_root],
            FirefoxAdapter.browser_id: [fx_root],
        }
    )
    assert len(profiles) == 4

    before_hashes = snapshot_dir_hashes(tmp_path)
    with caplog.at_level(logging.INFO):
        report = scanner.scan_profiles(
            "https://clerk.mahyarbhz.blog",
            profiles,
            check_running_browsers=False,
        )
    after_hashes = snapshot_dir_hashes(tmp_path)

    assert before_hashes == after_hashes
    assert not report.has_errors
    assert report.total_entries_count == 5

    # Ensure recovered values/keys NEVER appear in logs
    log_text = caplog.text
    assert "SECRET_VALUE_MUST_NOT_BE_LOGGED" not in log_text
    assert "SENSITIVE_TOKEN_VALUE" not in log_text
    assert "مقدار فایرفاکس" not in log_text

    # Export and verify sensitive token is excluded while all safe values across browsers survive
    out_path = tmp_path / "backup.json"
    meta = export_backup_to_file(out_path, report.target_origin, report.all_entries)
    assert meta.exported_count == 4
    assert meta.skipped_excluded_count == 0  # unselected by default on scan!
    assert meta.payload["entries"] == {
        "notes": "SECRET_VALUE_MUST_NOT_BE_LOGGED",
        "work_setting": "enabled",
        "edge_item": "Edge Value",
        "fx_key": "مقدار فایرفاکس",
    }


def test_scanner_blocks_when_browser_is_running(tmp_path: pathlib.Path):
    chrome_root = tmp_path / "Chrome"
    build_chromium_leveldb(
        chrome_root / "Default" / "Local Storage" / "leveldb",
        log_entries=[(2, 1, "https://clerk.mahyarbhz.blog", "k", "v")],
    )
    chrome = ChromeAdapter()
    scanner = RecoveryScanner(adapters=[chrome])
    profiles = scanner.discover_profiles(custom_roots={chrome.browser_id: [chrome_root]})

    with mock.patch.object(chrome, "running_processes", return_value=["chrome.exe"]):
        report = scanner.scan_profiles("https://clerk.mahyarbhz.blog", profiles, check_running_browsers=True)

    assert report.has_errors
    assert report.total_entries_count == 0
    assert report.all_diagnostics[0].code == "browser_running"
    assert "close Google Chrome" in report.all_diagnostics[0].message
