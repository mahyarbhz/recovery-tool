"""Chromium Local Storage (LevelDB) extractor."""

from __future__ import annotations

import pathlib
import tempfile

from app.core.exceptions import CorruptedDatabaseError, UnsupportedFormatError
from app.core.models import ScanDiagnostic
from app.core.url_parser import (
    ParsedOrigin,
    is_related_origin,
    parse_chromium_storage_key,
)
from app.storage.base import (
    BaseStorageExtractor,
    ExtractedRecord,
    StorageExtractionResult,
    copy_files_readonly,
)
from app.storage.leveldb_reader import KeyState, read_leveldb_live_records

_SUPPORTED_SCHEMA_VERSION = b"1"


def _decode_prefixed_string(raw: bytes) -> tuple[str, bool]:
    """Decode Chromium's 1-byte encoding-prefixed string.

    Returns (decoded_text, had_surrogate_fallback_warning).
    """
    if not raw:
        raise CorruptedDatabaseError("Empty Chromium string buffer (missing encoding prefix).")
    prefix = raw[0]
    payload = raw[1:]
    if prefix == 0:
        try:
            return payload.decode("utf-16-le", errors="strict"), False
        except UnicodeDecodeError as exc:
            if len(payload) % 2 == 0:
                return payload.decode("utf-16-le", errors="surrogatepass"), True
            raise CorruptedDatabaseError(f"Odd-length UTF-16-LE payload: {exc}") from exc
    if prefix == 1:
        return payload.decode("iso-8859-1", errors="strict"), False
    raise UnsupportedFormatError(f"Unsupported Chromium localStorage string encoding prefix: {prefix:#x}")


class ChromiumLocalStorageExtractor(BaseStorageExtractor):
    """Extracts localStorage records from a Chromium-family 'Local Storage/leveldb' folder."""

    def extract(
        self,
        storage_path: pathlib.Path,
        target_origin: ParsedOrigin,
        *,
        browser_name: str,
        profile_name: str,
        include_related_origins: bool = False,
    ) -> StorageExtractionResult:
        if not storage_path.is_dir():
            return StorageExtractionResult()

        source_files = [p for p in storage_path.iterdir() if p.is_file() and p.name != "LOCK"]
        if not source_files:
            return StorageExtractionResult()

        with tempfile.TemporaryDirectory(prefix="rt_chromium_") as tmp:
            tmp_dir = pathlib.Path(tmp)
            copy_files_readonly(source_files, tmp_dir, browser_name=browser_name)
            latest_records, leveldb_warnings = read_leveldb_live_records(tmp_dir)

        diagnostics: list[ScanDiagnostic] = [
            ScanDiagnostic(
                level="warning",
                code="leveldb_damage",
                message=msg,
                browser_name=browser_name,
                profile_name=profile_name,
            )
            for msg in leveldb_warnings
        ]

        version_rec = latest_records.get(b"VERSION")
        if version_rec is not None and version_rec.state == KeyState.LIVE:
            if version_rec.value != _SUPPORTED_SCHEMA_VERSION:
                raise UnsupportedFormatError(
                    f"Unsupported Chromium Local Storage VERSION={version_rec.value!r} "
                    f"(expected {_SUPPORTED_SCHEMA_VERSION!r})."
                )

        discovered_origins: set[str] = set()
        exact_entries: list[ExtractedRecord] = []
        related_entries: list[ExtractedRecord] = []
        undecodable_records = 0

        for user_key, rec in latest_records.items():
            if user_key.startswith(b"META:"):
                if rec.state == KeyState.LIVE:
                    discovered_origins.add(user_key[5:].decode("iso-8859-1", errors="replace"))
                continue
            if user_key.startswith(b"METAACCESS:") or user_key == b"VERSION":
                continue
            if not user_key.startswith(b"_"):
                continue

            body = user_key[1:]
            if b"\x00" not in body:
                undecodable_records += 1
                diagnostics.append(
                    ScanDiagnostic(
                        level="warning",
                        code="malformed_key",
                        message=f"Encountered malformed LevelDB key in {rec.source_file} (seq={rec.seq}).",
                        browser_name=browser_name,
                        profile_name=profile_name,
                    )
                )
                continue

            sk_raw, script_key_raw = body.split(b"\x00", 1)
            storage_key = sk_raw.decode("iso-8859-1", errors="replace")
            discovered_origins.add(storage_key)

            if rec.state != KeyState.LIVE:
                continue

            base_origin, is_partitioned = parse_chromium_storage_key(storage_key)
            is_exact = (base_origin == target_origin.origin) and (not is_partitioned)
            is_related = (not is_exact) and include_related_origins and is_related_origin(storage_key, target_origin)
            if not is_exact and not is_related:
                continue

            try:
                script_key, key_surrogate = _decode_prefixed_string(script_key_raw)
                value, val_surrogate = _decode_prefixed_string(rec.value)
            except UnsupportedFormatError:
                raise
            except (CorruptedDatabaseError, UnicodeDecodeError) as exc:
                undecodable_records += 1
                diagnostics.append(
                    ScanDiagnostic(
                        level="warning",
                        code="undecodable_record",
                        message=f"Could not decode record in {rec.source_file} (seq={rec.seq}): {exc}",
                        browser_name=browser_name,
                        profile_name=profile_name,
                    )
                )
                continue

            if key_surrogate or val_surrogate:
                diagnostics.append(
                    ScanDiagnostic(
                        level="warning",
                        code="surrogate_character",
                        message=(
                            f"Record in {rec.source_file} (seq={rec.seq}) contained unpaired UTF-16 "
                            "surrogate code units; preserved using surrogatepass."
                        ),
                        browser_name=browser_name,
                        profile_name=profile_name,
                    )
                )

            item = ExtractedRecord(
                origin=storage_key,
                key=script_key,
                value=value,
                is_related_origin=is_related,
            )
            if is_exact:
                exact_entries.append(item)
            else:
                related_entries.append(item)

        exact_entries.sort(key=lambda r: r.key)
        related_entries.sort(key=lambda r: (r.origin, r.key))

        return StorageExtractionResult(
            entries=exact_entries,
            related_entries=related_entries,
            discovered_origins=sorted(discovered_origins),
            diagnostics=diagnostics,
            undecodable_records=undecodable_records,
        )
