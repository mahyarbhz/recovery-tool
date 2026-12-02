"""Versioned JSON backup builder, validator, and atomic file exporter."""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import tempfile
from typing import Any, Sequence

from app import __app_name__
from app.core.exceptions import ExportError
from app.core.models import BackupMetadata, LocalStorageEntry

BACKUP_FORMAT_VERSION = 1
BACKUP_STORAGE_TYPE = "localStorage"


def _contains_lone_surrogate(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:
            return True
    return False


def build_backup_payload(
    source_origin: str,
    entries: Sequence[LocalStorageEntry],
    *,
    include_excluded: bool = False,
    exported_at: datetime.datetime | None = None,
) -> tuple[dict[str, Any], int, int]:
    """Build a versioned JS-compatible backup dictionary.

    By default, entries flagged as excluded/sensitive are omitted even if selected=True,
    unless include_excluded=True is explicitly requested.

    Returns: (payload_dict, skipped_excluded_count, exported_byte_size)
    """
    timestamp = exported_at or datetime.datetime.now(datetime.timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=datetime.timezone.utc)
    exported_at_iso = timestamp.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    exported_entries: dict[str, str] = {}
    skipped_excluded = 0
    total_bytes = 0

    for entry in entries:
        if not entry.selected:
            continue
        if entry.excluded_by_default and not include_excluded:
            skipped_excluded += 1
            continue
        exported_entries[entry.key] = entry.value
        total_bytes += entry.size_bytes

    payload: dict[str, Any] = {
        "format_version": BACKUP_FORMAT_VERSION,
        "application": __app_name__,
        "source_origin": source_origin,
        "exported_at": exported_at_iso,
        "storage_type": BACKUP_STORAGE_TYPE,
        "entries": exported_entries,
    }
    validate_backup_payload(payload)
    return payload, skipped_excluded, total_bytes


def validate_backup_payload(payload: dict[str, Any]) -> None:
    """Validate structure and types of a backup payload for JS importer compatibility."""
    if not isinstance(payload, dict):
        raise ExportError("Backup payload must be a JSON object.")

    if payload.get("format_version") != BACKUP_FORMAT_VERSION:
        raise ExportError(f"Unsupported format_version: {payload.get('format_version')!r}")

    if payload.get("storage_type") != BACKUP_STORAGE_TYPE:
        raise ExportError(f"Unsupported storage_type: {payload.get('storage_type')!r}")

    source_origin = payload.get("source_origin")
    if not isinstance(source_origin, str) or not source_origin.startswith(("http://", "https://")):
        raise ExportError(f"Invalid source_origin in backup payload: {source_origin!r}")

    exported_at = payload.get("exported_at")
    if not isinstance(exported_at, str) or not exported_at:
        raise ExportError("Missing exported_at timestamp in backup payload.")

    entries = payload.get("entries")
    if not isinstance(entries, dict):
        raise ExportError("Backup 'entries' field must be an object mapping string keys to string values.")

    for k, v in entries.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ExportError("All localStorage keys and values in backup 'entries' must be strings.")


def export_backup_to_file(
    output_path: pathlib.Path,
    source_origin: str,
    entries: Sequence[LocalStorageEntry],
    *,
    include_excluded: bool = False,
    exported_at: datetime.datetime | None = None,
) -> BackupMetadata:
    """Serialize and atomically write backup JSON to output_path."""
    payload, skipped_excluded, total_bytes = build_backup_payload(
        source_origin,
        entries,
        include_excluded=include_excluded,
        exported_at=exported_at,
    )

    has_surrogates = any(
        _contains_lone_surrogate(k) or _contains_lone_surrogate(v)
        for k, v in payload["entries"].items()
    )
    json_text = json.dumps(payload, indent=2, ensure_ascii=has_surrogates) + "\n"

    output_path = pathlib.Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=".recovery_tmp_", suffix=".json", dir=str(output_path.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json_text)
        os.replace(tmp_path, output_path)
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise ExportError(f"Failed to write backup file to {output_path}: {exc}") from exc

    return BackupMetadata(
        output_path=output_path,
        source_origin=source_origin,
        exported_count=len(payload["entries"]),
        skipped_excluded_count=skipped_excluded,
        total_size_bytes=total_bytes,
        exported_at=payload["exported_at"],
        payload=payload,
    )
