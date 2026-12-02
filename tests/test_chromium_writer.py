"""Tests for safe, opt-in direct Chromium domain-to-domain localStorage porting."""

from __future__ import annotations

import pathlib
from unittest import mock

import pytest

from app.browsers.chrome import ChromeAdapter
from app.core.exceptions import BrowserRunningError, DatabaseLockedError
from app.core.models import BrowserId, BrowserProfile, LocalStorageEntry
from app.core.scanner import RecoveryScanner
from app.core.url_parser import parse_origin
from app.storage.chromium_localstorage import ChromiumLocalStorageExtractor
from app.storage.chromium_writer import (
    _find_valid_log_end_offset,
    encode_log_records,
    port_entries_to_chromium_profile,
)
from tests.fixtures.builders import build_chromium_leveldb, write_local_state


def _make_profile(root: pathlib.Path, folder: str = "Default") -> BrowserProfile:
    prof_dir = root / folder
    ls_dir = prof_dir / "Local Storage" / "leveldb"
    return BrowserProfile(
        browser_id=BrowserId.CHROME,
        browser_name="Google Chrome",
        profile_id=folder,
        display_name="Personal",
        profile_path=prof_dir,
        storage_path=ls_dir if ls_dir.is_dir() else None,
        engine="chromium",
    )


def _entry(key: str, value: str, *, excluded: bool = False, selected: bool = True) -> LocalStorageEntry:
    return LocalStorageEntry(
        key=key,
        value=value,
        origin="https://clerk.mahyarbhz.blog",
        browser_id=BrowserId.CHROME,
        browser_name="Google Chrome",
        profile_name="Personal",
        is_sensitive=excluded,
        excluded_by_default=excluded,
        selected=selected,
    )


def test_port_appends_to_existing_db_with_backup_and_conflict_skip(tmp_path: pathlib.Path):
    root = tmp_path / "Chrome"
    ls_dir = root / "Default" / "Local Storage" / "leveldb"
    src_origin = "https://clerk.mahyarbhz.blog"
    dst_origin = "https://new.mahyarbhz.blog"

    build_chromium_leveldb(
        ls_dir,
        ldb_entries=[
            (2, 1, src_origin, "theme", "dark"),
            (3, 1, dst_origin, "theme", "existing_light_do_not_clobber"),
            (4, 1, dst_origin, "existing_only", "keep_me"),
        ],
        log_entries=[
            (5, 1, src_origin, "نام_کاربر", "مهیار بهزادی"),
        ],
    )
    write_local_state(root, {"Default": "Personal"})
    prof = _make_profile(root)

    entries = [
        _entry("theme", "dark"),
        _entry("نام_کاربر", "مهیار بهزادی"),
        _entry("large_payload", "X" * 70_000),  # Tests >32KiB log block fragmentation
        _entry("empty_val", ""),
        _entry("access_token", "secret_jwt", excluded=True, selected=True),
    ]

    res = port_entries_to_chromium_profile(entries, dst_origin, prof, overwrite_existing=False)
    assert res.ported_count == 3  # نام_کاربر, large_payload, empty_val (theme skipped, access_token excluded)
    assert res.skipped_conflicts == 1
    assert res.skipped_excluded == 1
    assert res.backup_dir is not None and res.backup_dir.is_dir()

    # Verify target origin entries and untouched source origin entries
    extractor = ChromiumLocalStorageExtractor()
    dst_read = extractor.extract(ls_dir, parse_origin(dst_origin), browser_name="Chrome", profile_name="Default")
    assert {e.key: e.value for e in dst_read.entries} == {
        "theme": "existing_light_do_not_clobber",
        "existing_only": "keep_me",
        "نام_کاربر": "مهیار بهزادی",
        "large_payload": "X" * 70_000,
        "empty_val": "",
    }
    assert "access_token" not in {e.key for e in dst_read.entries}

    src_read = extractor.extract(ls_dir, parse_origin(src_origin), browser_name="Chrome", profile_name="Default")
    assert {e.key: e.value for e in src_read.entries} == {"theme": "dark", "نام_کاربر": "مهیار بهزادی"}

    # Now test overwrite_existing=True
    res2 = port_entries_to_chromium_profile([_entry("theme", "dark")], dst_origin, prof, overwrite_existing=True)
    assert res2.ported_count == 1
    assert res2.skipped_conflicts == 0
    dst_read2 = extractor.extract(ls_dir, parse_origin(dst_origin), browser_name="Chrome", profile_name="Default")
    assert {e.key: e.value for e in dst_read2.entries}["theme"] == "dark"


def test_port_initializes_brand_new_leveldb_and_handles_trailing_zeros(tmp_path: pathlib.Path):
    # 1. Brand new profile with no Local Storage/leveldb yet
    root = tmp_path / "FreshChrome"
    (root / "Default").mkdir(parents=True)
    prof = _make_profile(root)
    assert prof.storage_path is None

    res = port_entries_to_chromium_profile(
        [_entry("fresh_key", "fresh_val")],
        "https://new.example.com",
        prof,
    )
    assert res.ported_count == 1
    assert res.backup_dir is None
    ls_dir = root / "Default" / "Local Storage" / "leveldb"
    extracted = ChromiumLocalStorageExtractor().extract(
        ls_dir, parse_origin("https://new.example.com"), browser_name="Chrome", profile_name="Default"
    )
    assert [(e.key, e.value) for e in extracted.entries] == [("fresh_key", "fresh_val")]

    # 2. Trailing zero padding in .log file is trimmed before appending
    log_path = ls_dir / "000003.log"
    orig_len = log_path.stat().st_size
    log_path.write_bytes(log_path.read_bytes() + (b"\x00" * 512))
    assert _find_valid_log_end_offset(log_path.read_bytes()) == orig_len

    res2 = port_entries_to_chromium_profile(
        [_entry("second_key", "after_zeros")],
        "https://new.example.com",
        _make_profile(root),
    )
    assert res2.ported_count == 1
    extracted2 = ChromiumLocalStorageExtractor().extract(
        ls_dir, parse_origin("https://new.example.com"), browser_name="Chrome", profile_name="Default"
    )
    assert {e.key: e.value for e in extracted2.entries} == {
        "fresh_key": "fresh_val",
        "second_key": "after_zeros",
    }


def test_port_refuses_running_browser_and_rolls_back_on_lock(tmp_path: pathlib.Path):
    root = tmp_path / "Chrome"
    ls_dir = root / "Default" / "Local Storage" / "leveldb"
    build_chromium_leveldb(ls_dir, log_entries=[(2, 1, "https://clerk.mahyarbhz.blog", "k", "v")])
    prof = _make_profile(root)

    chrome = ChromeAdapter()
    scanner = RecoveryScanner(adapters=[chrome])
    with mock.patch.object(chrome, "running_processes", return_value=["chrome.exe"]):
        with pytest.raises(BrowserRunningError):
            scanner.port_entries([_entry("k", "v")], "https://new.example.com", prof, check_running_browsers=True)

    # Locked backup copy raises DatabaseLockedError
    with mock.patch("app.storage.chromium_writer.shutil.copytree", side_effect=PermissionError("locked")):
        with pytest.raises(DatabaseLockedError):
            port_entries_to_chromium_profile([_entry("k", "v")], "https://new.example.com", prof)
