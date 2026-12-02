"""Tests for Chromium LevelDB LocalStorage extraction, edge cases, corruption, and locks."""

from __future__ import annotations

import pathlib
from unittest import mock

import pytest

from app.core.exceptions import (
    CorruptedDatabaseError,
    DatabaseLockedError,
    UnsupportedFormatError,
)
from app.core.url_parser import parse_origin
from app.storage.chromium_localstorage import ChromiumLocalStorageExtractor
from tests.conftest import snapshot_dir_hashes
from tests.fixtures.builders import build_chromium_leveldb


def test_chromium_exact_origin_isolation_unicode_large_and_tombstones(tmp_path: pathlib.Path):
    ldb_dir = tmp_path / "Default" / "Local Storage" / "leveldb"
    target = "https://clerk.mahyarbhz.blog"
    large_val = "M" * 120_000

    build_chromium_leveldb(
        ldb_dir,
        ldb_entries=[
            (2, 1, target, "ascii", "hello"),
            (3, 1, target, "latin1", "café résumé"),
            (4, 1, target, "نام_کاربر", "مهیار بهزادی - تست\u200cها"),
            (5, 1, target, "empty", ""),
            (6, 1, target, "numeric", "0042"),
            (7, 1, target, "json_str", '{"k":"v","n":1}'),
            (8, 1, target, "special", 'a\nb\tc"d\\e 🚀'),
            (9, 1, target, "large", large_val),
            (10, 1, target, "overwrite_me", "old_value"),
            (11, 1, target, "delete_me", "to_be_deleted"),
            (12, 1, "http://clerk.mahyarbhz.blog", "wrong_proto", "no"),
            (13, 1, "https://www.clerk.mahyarbhz.blog", "wrong_sub", "no"),
            (14, 1, "https://mahyarbhz.blog", "wrong_apex", "no"),
            (15, 1, "https://clerk.mahyarbhz.blog:8443", "wrong_port", "no"),
            (16, 1, f"{target}/^0https://other.site", "partitioned_key", "iframe_val"),
        ],
        log_entries=[
            (20, 1, target, "overwrite_me", "new_value"),
            (21, 0, target, "delete_me", None),
        ],
        obsolete_ldb_entries=[
            (50, 1, target, "resurrected_from_obsolete_ldb", "should_not_appear"),
        ],
    )

    before = snapshot_dir_hashes(ldb_dir)
    extractor = ChromiumLocalStorageExtractor()
    res = extractor.extract(
        ldb_dir,
        parse_origin(target),
        browser_name="Google Chrome",
        profile_name="Default",
        include_related_origins=False,
    )
    after = snapshot_dir_hashes(ldb_dir)

    assert before == after, "Source Chromium LevelDB directory was modified!"
    assert not res.diagnostics
    assert res.undecodable_records == 0
    kv = {e.key: e.value for e in res.entries}
    assert kv == {
        "ascii": "hello",
        "latin1": "café résumé",
        "نام_کاربر": "مهیار بهزادی - تست\u200cها",
        "empty": "",
        "numeric": "0042",
        "json_str": '{"k":"v","n":1}',
        "special": 'a\nb\tc"d\\e 🚀',
        "large": large_val,
        "overwrite_me": "new_value",
    }
    assert not res.related_entries


def test_chromium_related_origins_kept_separate_when_enabled(tmp_path: pathlib.Path):
    ldb_dir = tmp_path / "leveldb"
    target = "https://clerk.mahyarbhz.blog"
    build_chromium_leveldb(
        ldb_dir,
        ldb_entries=[
            (2, 1, target, "primary", "main"),
            (3, 1, "http://clerk.mahyarbhz.blog", "http_only", "v1"),
            (4, 1, "https://clerk.mahyarbhz.blog:8443", "port_only", "v2"),
            (5, 1, f"{target}/^0https://embedder.org", "iframe_k", "v3"),
            (6, 1, "https://evil.com", "unrelated", "v4"),
        ],
    )
    res = ChromiumLocalStorageExtractor().extract(
        ldb_dir,
        parse_origin(target),
        browser_name="Brave",
        profile_name="Default",
        include_related_origins=True,
    )
    assert [(e.origin, e.key) for e in res.entries] == [(target, "primary")]
    related_origins = {e.origin for e in res.related_entries}
    assert related_origins == {
        "http://clerk.mahyarbhz.blog",
        "https://clerk.mahyarbhz.blog:8443",
        f"{target}/^0https://embedder.org",
    }


def test_chromium_corrupted_and_unsupported_formats(tmp_path: pathlib.Path):
    extractor = ChromiumLocalStorageExtractor()
    target = parse_origin("https://clerk.mahyarbhz.blog")

    # 1. Corrupted .ldb file
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "000003.ldb").write_bytes(b"NOT_A_VALID_LDB_FILE")
    with pytest.raises(CorruptedDatabaseError):
        extractor.extract(corrupt_dir, target, browser_name="Chrome", profile_name="Default")

    # 2. Unsupported LevelDB compression type (e.g., 2)
    bad_comp_dir = tmp_path / "bad_comp"
    build_chromium_leveldb(
        bad_comp_dir,
        ldb_entries=[(2, 1, target.origin, "k", "v")],
        compress_type=2,
    )
    with pytest.raises(UnsupportedFormatError):
        extractor.extract(bad_comp_dir, target, browser_name="Chrome", profile_name="Default")

    # 3. Unsupported Chromium VERSION
    bad_ver_dir = tmp_path / "bad_ver"
    build_chromium_leveldb(
        bad_ver_dir,
        log_entries=[(2, 1, target.origin, "k", "v")],
        schema_version=b"99",
    )
    with pytest.raises(UnsupportedFormatError):
        extractor.extract(bad_ver_dir, target, browser_name="Chrome", profile_name="Default")


def test_chromium_locked_database_raises_database_locked(tmp_path: pathlib.Path):
    ldb_dir = tmp_path / "locked"
    build_chromium_leveldb(ldb_dir, log_entries=[(2, 1, "https://clerk.mahyarbhz.blog", "k", "v")])

    with mock.patch("app.storage.base.shutil.copy2", side_effect=PermissionError("WinError 32")):
        with pytest.raises(DatabaseLockedError):
            ChromiumLocalStorageExtractor().extract(
                ldb_dir,
                parse_origin("https://clerk.mahyarbhz.blog"),
                browser_name="Google Chrome",
                profile_name="Default",
            )


def test_chromium_real_browser_generated_fixture():
    fixture_dir = pathlib.Path(__file__).resolve().parent / "fixtures" / "real_chrome_leveldb"
    origin_str = (fixture_dir / "ORIGIN.txt").read_text(encoding="utf-8").strip()

    before = snapshot_dir_hashes(fixture_dir)
    res = ChromiumLocalStorageExtractor().extract(
        fixture_dir,
        parse_origin(origin_str),
        browser_name="Google Chrome",
        profile_name="Default",
    )
    after = snapshot_dir_hashes(fixture_dir)

    assert before == after
    assert not res.diagnostics
    kv = {e.key: e.value for e in res.entries}
    assert kv == {
        "app_theme": "dark",
        "نام_کاربر": "مهیار بهزادی",
        "empty_str": "",
        "numeric_str": "0042",
        "json_payload": '{"items":["a","ب"],"count":2}',
        "access_token": "secret_token_should_be_masked",
        "counter": "2",
    }
    assert "temp_key" not in kv

