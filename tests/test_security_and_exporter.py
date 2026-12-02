"""Tests for sensitive data classification, masking, and JSON backup export."""

from __future__ import annotations

import datetime
import json
import pathlib

import pytest

from app.core.exceptions import ExportError
from app.core.exporter import (
    BACKUP_FORMAT_VERSION,
    BACKUP_STORAGE_TYPE,
    export_backup_to_file,
    validate_backup_payload,
)
from app.core.models import BrowserId, LocalStorageEntry
from app.core.security import PRIVACY_NOTICE, SensitivityPolicy, mask_value


def _make_entry(key: str, value: str, *, sensitive: bool = False, selected: bool | None = None) -> LocalStorageEntry:
    policy = SensitivityPolicy()
    is_sens, reason = policy.classify(key, value)
    if sensitive:
        is_sens = True
        reason = reason or "Test sensitive"
    return LocalStorageEntry(
        key=key,
        value=value,
        origin="https://clerk.mahyarbhz.blog",
        browser_id=BrowserId.CHROME,
        browser_name="Google Chrome",
        profile_name="Default",
        is_sensitive=is_sens,
        excluded_by_default=is_sens,
        sensitivity_reason=reason,
        selected=(not is_sens) if selected is None else selected,
    )


def test_sensitivity_policy_detects_tokens_and_allows_normal_keys():
    policy = SensitivityPolicy()
    for key, val in [
        ("password", "hunter2"),
        ("access_token", "abc"),
        ("refreshToken", "xyz"),
        ("session_id", "1234"),
        ("__clerk_db_jwt", "abc"),
        ("some_key", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"),
        ("auth_header", "Bearer secret123"),
    ]:
        is_sens, reason = policy.classify(key, val)
        assert is_sens, f"Expected sensitive for {key}"
        assert reason

    for key, val in [
        ("clerk_notes", "Remember to pay rent"),
        ("نام_کاربر", "مهیار بهزادی"),
        ("theme", "dark"),
        ("numeric_id", "0042"),
    ]:
        is_sens, _ = policy.classify(key, val)
        assert not is_sens, f"Unexpected sensitive flag for {key}"


def test_mask_value_behavior():
    assert mask_value("supersecret", reveal=False).startswith("••••••••")
    assert mask_value("", reveal=False) == "[masked: empty string]"
    assert mask_value("hello", reveal=True) == "hello"
    assert "chars)" in mask_value("A" * 300, reveal=True, max_preview_chars=50)
    assert "offline" in PRIVACY_NOTICE.lower()


def test_export_excludes_sensitive_preserves_strings_and_matches_schema(tmp_path: pathlib.Path):
    entries = [
        _make_entry("theme", "dark"),
        _make_entry("empty_key", ""),
        _make_entry("numeric_str", "0042"),
        _make_entry("json_raw", '{"name":"Mahyar","count":0}'),
        _make_entry("نام_کاربر", "مهیار بهزادی"),
        _make_entry("access_token", "secret_jwt_token", selected=True),  # Even if selected, excluded by default!
        _make_entry("unselected_note", "skip me", selected=False),
    ]
    out_file = tmp_path / "website-backup-clerk-mahyarbhz-blog.json"
    fixed_dt = datetime.datetime(2026, 12, 2, 10, 0, 0, tzinfo=datetime.timezone.utc)

    meta = export_backup_to_file(
        out_file,
        "https://clerk.mahyarbhz.blog",
        entries,
        exported_at=fixed_dt,
    )

    assert meta.exported_count == 5
    assert meta.skipped_excluded_count == 1
    assert out_file.is_file()

    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["format_version"] == BACKUP_FORMAT_VERSION
    assert loaded["application"] == "recovery-tool"
    assert loaded["source_origin"] == "https://clerk.mahyarbhz.blog"
    assert loaded["exported_at"] == "2026-12-02T10:00:00Z"
    assert loaded["storage_type"] == BACKUP_STORAGE_TYPE
    assert loaded["entries"] == {
        "theme": "dark",
        "empty_key": "",
        "numeric_str": "0042",
        "json_raw": '{"name":"Mahyar","count":0}',
        "نام_کاربر": "مهیار بهزادی",
    }
    assert isinstance(loaded["entries"]["numeric_str"], str)
    assert isinstance(loaded["entries"]["json_raw"], str)
    assert "access_token" not in loaded["entries"]
    assert "unselected_note" not in loaded["entries"]


def test_export_handles_lone_utf16_surrogates(tmp_path: pathlib.Path):
    entries = [_make_entry("surrogate_key", "prefix_\ud800_suffix")]
    out_file = tmp_path / "surrogate.json"
    export_backup_to_file(out_file, "https://clerk.mahyarbhz.blog", entries)
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["entries"]["surrogate_key"] == "prefix_\ud800_suffix"


def test_validate_backup_payload_rejects_invalid():
    with pytest.raises(ExportError):
        validate_backup_payload({"format_version": 99})
    with pytest.raises(ExportError):
        validate_backup_payload({"format_version": 1, "storage_type": "indexedDB"})
    with pytest.raises(ExportError):
        validate_backup_payload(
            {
                "format_version": 1,
                "storage_type": "localStorage",
                "source_origin": "https://clerk.mahyarbhz.blog",
                "exported_at": "2026-12-02T10:00:00Z",
                "entries": {"bad": 123},
            }
        )
