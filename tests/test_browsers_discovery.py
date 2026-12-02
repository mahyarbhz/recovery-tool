"""Tests for browser profile discovery and running-process detection."""

from __future__ import annotations

import pathlib

from unittest import mock

from app.browsers.brave import BraveAdapter
from app.browsers.chrome import ChromeAdapter
from app.browsers.chromium_oss import ChromiumOssAdapter
from app.browsers.edge import EdgeAdapter
from app.browsers.firefox import FirefoxAdapter
from app.core.models import BrowserId
from tests.fixtures.builders import build_chromium_leveldb, build_firefox_lsng_origin, write_local_state


def test_discovery_handles_permission_error_gracefully(tmp_path: pathlib.Path):
    chrome = ChromeAdapter()
    restricted = tmp_path / "Restricted"
    restricted.mkdir()
    with mock.patch("pathlib.Path.is_dir", side_effect=PermissionError("Access denied")):
        assert chrome.discover_profiles(custom_roots=[restricted]) == []


def test_default_paths_for_windows_and_macos():
    for cls in (ChromeAdapter, BraveAdapter, EdgeAdapter, ChromiumOssAdapter, FirefoxAdapter):
        adapter = cls()
        win_dirs = adapter.default_user_data_dirs("Windows")
        mac_dirs = adapter.default_user_data_dirs("Darwin")
        assert win_dirs and all(isinstance(p, pathlib.Path) for p in win_dirs)
        assert mac_dirs and all(isinstance(p, pathlib.Path) for p in mac_dirs)
        assert adapter.process_names("Windows")
        assert adapter.process_names("Darwin")


def test_chromium_multi_profile_discovery_and_missing_dirs(tmp_path: pathlib.Path):
    user_data = tmp_path / "ChromeUserData"
    build_chromium_leveldb(user_data / "Default" / "Local Storage" / "leveldb")
    build_chromium_leveldb(user_data / "Profile 1" / "Local Storage" / "leveldb")
    (user_data / "Profile 2").mkdir(parents=True)
    (user_data / "Profile 2" / "Preferences").write_text("{}", encoding="utf-8")
    write_local_state(
        user_data,
        {"Default": "Personal", "Profile 1": "Work", "MissingProfile": "Ghost"},
    )

    chrome = ChromeAdapter()
    profiles = chrome.discover_profiles(custom_roots=[user_data])
    by_id = {p.profile_id: p for p in profiles}

    assert set(by_id.keys()) == {"Default", "Profile 1", "Profile 2"}
    assert by_id["Default"].display_name == "Personal"
    assert by_id["Default"].storage_path is not None
    assert by_id["Profile 1"].display_name == "Work"
    assert by_id["Profile 2"].display_name == "Profile 2"
    assert by_id["Profile 2"].storage_path is None

    # Non-existent root returns empty without error
    assert chrome.discover_profiles(custom_roots=[tmp_path / "DoesNotExist"]) == []


def test_firefox_profiles_ini_and_fallback_discovery(tmp_path: pathlib.Path):
    fx_root = tmp_path / "Firefox"
    rel_profile = fx_root / "Profiles" / "abcd1234.default-release"
    abs_profile = tmp_path / "ExternalProfile"
    unlisted_profile = fx_root / "Profiles" / "xyz99999.dev"

    build_firefox_lsng_origin(rel_profile, "https+++clerk.mahyarbhz.blog", [("k", "v", 1, 0)])
    abs_profile.mkdir(parents=True)
    unlisted_profile.mkdir(parents=True)
    (unlisted_profile / "prefs.js").write_text("", encoding="utf-8")

    (fx_root / "profiles.ini").write_text(
        f"[General]\nStartWithLastProfile=1\n\n"
        f"[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles/abcd1234.default-release\n\n"
        f"[Profile1]\nName=External\nIsRelative=0\nPath={abs_profile}\n",
        encoding="utf-8",
    )

    fx = FirefoxAdapter()
    profiles = fx.discover_profiles(custom_roots=[fx_root])
    assert {p.display_name for p in profiles} == {"default-release", "External", "xyz99999.dev"}
    by_name = {p.display_name: p for p in profiles}
    assert by_name["default-release"].browser_id == BrowserId.FIREFOX
    assert by_name["default-release"].storage_path == rel_profile
    assert by_name["External"].storage_path is None
