"""Tests for Firefox LSNG and legacy webappsstore.sqlite extraction."""

from __future__ import annotations

import pathlib
import sqlite3
from unittest import mock

import pytest

from app.core.exceptions import (
    CorruptedDatabaseError,
    DatabaseLockedError,
    UnsupportedFormatError,
)
from app.core.url_parser import parse_origin
from app.storage.firefox_localstorage import FirefoxLocalStorageExtractor
from tests.conftest import snapshot_dir_hashes
from tests.fixtures.builders import build_firefox_legacy_db, build_firefox_lsng_origin


def test_firefox_lsng_snappy_wal_unicode_and_ignores_indexeddb(tmp_path: pathlib.Path):
    profile = tmp_path / "fx_profile"
    target = parse_origin("https://clerk.mahyarbhz.blog")
    large_val = "پ" * 40_000

    build_firefox_lsng_origin(
        profile,
        "https+++clerk.mahyarbhz.blog",
        [
            ("ascii", "hello", 1, 0),
            ("نام_کاربر", "\ufeffمهیار بهزادی", 0, 0),
            ("snappy_utf8", '{"items":[1,2,3]}' * 20, 1, 1),
            ("snappy_utf16", large_val, 0, 1),
            ("empty", "", 1, 0),
            ("numeric", "0042", 1, 0),
        ],
        wal_mode=True,
    )
    # Related/other origins + IndexedDB folder that must NEVER be touched
    build_firefox_lsng_origin(profile, "http+++clerk.mahyarbhz.blog", [("bad", "1", 1, 0)])
    build_firefox_lsng_origin(profile, "https+++www.clerk.mahyarbhz.blog", [("bad", "2", 1, 0)])
    build_firefox_lsng_origin(profile, "https+++clerk.mahyarbhz.blog+8443", [("bad", "3", 1, 0)])
    build_firefox_lsng_origin(
        profile, "https+++clerk.mahyarbhz.blog^partitionKey=(https,other.com)", [("part", "4", 1, 0)]
    )
    idb_dir = profile / "storage" / "default" / "https+++clerk.mahyarbhz.blog" / "idb"
    idb_dir.mkdir(parents=True, exist_ok=True)
    (idb_dir / "12345.sqlite").write_bytes(b"INDEXEDDB_NOT_LOCALSTORAGE")

    before = snapshot_dir_hashes(profile)
    res = FirefoxLocalStorageExtractor().extract(
        profile,
        target,
        browser_name="Mozilla Firefox",
        profile_name="default-release",
        include_related_origins=False,
    )
    after = snapshot_dir_hashes(profile)

    assert before == after
    assert not res.diagnostics
    kv = {e.key: e.value for e in res.entries}
    assert kv == {
        "ascii": "hello",
        "نام_کاربر": "\ufeffمهیار بهزادی",
        "snappy_utf8": '{"items":[1,2,3]}' * 20,
        "snappy_utf16": large_val,
        "empty": "",
        "numeric": "0042",
    }

    # With include_related_origins=True, related origins are separated
    res_rel = FirefoxLocalStorageExtractor().extract(
        profile,
        target,
        browser_name="Mozilla Firefox",
        profile_name="default-release",
        include_related_origins=True,
    )
    assert len(res_rel.related_entries) == 4
    assert all(e.is_related_origin for e in res_rel.related_entries)


def test_firefox_legacy_webappsstore_fallback(tmp_path: pathlib.Path):
    profile = tmp_path / "fx_legacy"
    build_firefox_legacy_db(
        profile,
        [
            ("golb.zhbrayham.krelc.:https:443", "legacy_key", "داده قدیمی"),
            ("golb.zhbrayham.krelc.:http:80", "other_proto", "no"),
        ],
    )
    res = FirefoxLocalStorageExtractor().extract(
        profile,
        parse_origin("https://clerk.mahyarbhz.blog"),
        browser_name="Mozilla Firefox",
        profile_name="default",
    )
    assert [(e.key, e.value) for e in res.entries] == [("legacy_key", "داده قدیمی")]


def test_firefox_corrupted_unsupported_and_locked(tmp_path: pathlib.Path):
    extractor = FirefoxLocalStorageExtractor()
    target = parse_origin("https://clerk.mahyarbhz.blog")

    # Corrupted SQLite file
    p_corrupt = tmp_path / "corrupt"
    ls_dir = p_corrupt / "storage" / "default" / "https+++clerk.mahyarbhz.blog" / "ls"
    ls_dir.mkdir(parents=True)
    (ls_dir / "data.sqlite").write_bytes(b"NOT_SQLITE_BYTES")
    with pytest.raises(CorruptedDatabaseError):
        extractor.extract(p_corrupt, target, browser_name="Firefox", profile_name="default")

    # Unsupported compression_type
    p_unsup = tmp_path / "unsup"
    db = build_firefox_lsng_origin(p_unsup, "https+++clerk.mahyarbhz.blog", [("k", "v", 1, 0)], wal_mode=False)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE data SET compression_type = 99")
    conn.commit()
    conn.close()
    with pytest.raises(UnsupportedFormatError):
        extractor.extract(p_unsup, target, browser_name="Firefox", profile_name="default")

    # Locked SQLite file
    with mock.patch("app.storage.base.shutil.copy2", side_effect=PermissionError("locked")):
        with pytest.raises(DatabaseLockedError):
            extractor.extract(p_unsup, target, browser_name="Firefox", profile_name="default")
