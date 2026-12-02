"""Safe, opt-in direct Chromium LocalStorage writer (LevelDB WAL append with backup & verification).

NOTE: This module is ONLY invoked when the user explicitly selects the optional
'Direct Port to Another Domain' feature. The default extract-to-JSON workflow never
imports or calls this module and remains strictly read-only.
"""

from __future__ import annotations

import dataclasses
import datetime
import io
import logging
import pathlib
import re
import shutil
import struct
from typing import Sequence

from app.core.exceptions import (
    CorruptedDatabaseError,
    DatabaseLockedError,
    RecoveryToolError,
)
from app.core.models import BrowserProfile, LocalStorageEntry
from app.core.url_parser import ParsedOrigin, parse_origin
from app.storage.chromium_localstorage import ChromiumLocalStorageExtractor
from app.storage.leveldb_reader import (
    _DATA_FILE_RE,
    _LOG_BLOCK_SIZE,
    _LOG_HEADER_SIZE,
    _read_manifest_active_files,
    _read_varint,
    read_leveldb_live_records,
)

log = logging.getLogger("recovery_tool.chromium_writer")

_CHROME_EPOCH = datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc)


def _make_crc32c_table() -> tuple[int, ...]:
    poly = 0x82F63B78
    table: list[int] = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ poly if (crc & 1) else (crc >> 1)
        table.append(crc)
    return tuple(table)


_CRC32C_TABLE = _make_crc32c_table()


def crc32c(data: bytes) -> int:
    """Compute IEEE/Castagnoli CRC-32C checksum used by LevelDB."""
    crc = 0xFFFFFFFF
    for b in data:
        crc = _CRC32C_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def mask_crc(crc: int) -> int:
    """Apply LevelDB's standard CRC masking transform."""
    return (((crc >> 15) | (crc << 17)) + 0xA282EAD8) & 0xFFFFFFFF


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _encode_prefixed_string(text: str) -> bytes:
    try:
        return b"\x01" + text.encode("iso-8859-1")
    except UnicodeEncodeError:
        return b"\x00" + text.encode("utf-16-le", errors="surrogatepass")


def _encode_write_batch(start_seq: int, ops: Sequence[tuple[int, bytes, bytes]]) -> bytes:
    buf = bytearray(struct.pack("<QI", start_seq, len(ops)))
    for state, key, val in ops:
        buf.append(state)
        buf.extend(_encode_varint(len(key)))
        buf.extend(key)
        if state == 1:
            buf.extend(_encode_varint(len(val)))
            buf.extend(val)
    return bytes(buf)


def encode_log_records(payload: bytes, start_offset_in_file: int = 0) -> bytes:
    """Encode a LevelDB write batch payload into 32 KiB block-aligned log records."""
    out = bytearray()
    pos_in_block = start_offset_in_file % _LOG_BLOCK_SIZE
    remaining = memoryview(payload)
    first = True

    while True:
        leftover = _LOG_BLOCK_SIZE - pos_in_block
        if leftover < _LOG_HEADER_SIZE:
            out.extend(b"\x00" * leftover)
            pos_in_block = 0
            leftover = _LOG_BLOCK_SIZE

        avail = leftover - _LOG_HEADER_SIZE
        chunk = bytes(remaining[:avail])
        remaining = remaining[len(chunk):]
        is_last = len(remaining) == 0

        if first and is_last:
            rec_type = 1  # Full
        elif first:
            rec_type = 2  # First
        elif is_last:
            rec_type = 4  # Last
        else:
            rec_type = 3  # Middle

        first = False
        crc = mask_crc(crc32c(bytes([rec_type]) + chunk))
        out.extend(struct.pack("<IHB", crc, len(chunk), rec_type))
        out.extend(chunk)
        pos_in_block = (pos_in_block + _LOG_HEADER_SIZE + len(chunk)) % _LOG_BLOCK_SIZE

        if is_last:
            break

    return bytes(out)


def _find_valid_log_end_offset(raw_bytes: bytes) -> int:
    """Return the byte offset immediately after the last valid LevelDB log record."""
    last_valid_end = 0
    in_record = False
    for block_offset in range(0, len(raw_bytes), _LOG_BLOCK_SIZE):
        block = raw_bytes[block_offset : block_offset + _LOG_BLOCK_SIZE]
        pos = 0
        while len(block) - pos >= _LOG_HEADER_SIZE:
            _crc, length, rec_type = struct.unpack_from("<IHB", block, pos)
            data_start = pos + _LOG_HEADER_SIZE
            if rec_type == 0 and length == 0:
                return last_valid_end
            if data_start + length > len(block):
                return last_valid_end
            pos = data_start + length
            if rec_type == 1:  # Full
                in_record = False
                last_valid_end = block_offset + pos
            elif rec_type == 2:  # First
                in_record = True
            elif rec_type == 3:  # Middle
                if not in_record:
                    return last_valid_end
            elif rec_type == 4:  # Last
                if not in_record:
                    return last_valid_end
                in_record = False
                last_valid_end = block_offset + pos
            else:
                return last_valid_end
    return last_valid_end


def _chrome_timestamp_us() -> int:
    delta = datetime.datetime.now(datetime.timezone.utc) - _CHROME_EPOCH
    return int(delta.total_seconds() * 1_000_000)


def _build_manifest_bytes(*, log_number: int, next_file_number: int, last_sequence: int) -> bytes:
    edit = bytearray()
    edit.extend(_encode_varint(1))
    edit.extend(_encode_varint(len(b"leveldb.BytewiseComparator")) + b"leveldb.BytewiseComparator")
    edit.extend(_encode_varint(2))
    edit.extend(_encode_varint(log_number))
    edit.extend(_encode_varint(3))
    edit.extend(_encode_varint(next_file_number))
    edit.extend(_encode_varint(4))
    edit.extend(_encode_varint(last_sequence))
    return encode_log_records(bytes(edit), 0)


def _read_manifest_last_seq(leveldb_dir: pathlib.Path) -> int:
    current = leveldb_dir / "CURRENT"
    if not current.is_file():
        return 0
    manifest_name = current.read_text(encoding="utf-8", errors="replace").strip()
    manifest_path = leveldb_dir / manifest_name
    if not manifest_path.is_file():
        return 0
    raw = manifest_path.read_bytes()
    last_seq = 0
    pos = 0
    for block_offset in range(0, len(raw), _LOG_BLOCK_SIZE):
        block = raw[block_offset : block_offset + _LOG_BLOCK_SIZE]
        pos = 0
        while len(block) - pos >= _LOG_HEADER_SIZE:
            _crc, length, rec_type = struct.unpack_from("<IHB", block, pos)
            data_start = pos + _LOG_HEADER_SIZE
            if (rec_type == 0 and length == 0) or (data_start + length > len(block)):
                break
            batch = block[data_start : data_start + length]
            pos = data_start + length
            if rec_type == 1:
                stream = io.BytesIO(batch)
                while stream.tell() < len(batch):
                    tag = _read_varint(stream, 5)
                    if tag is None:
                        break
                    if tag in (1, 5):
                        if tag == 5:
                            _read_varint(stream, 5)
                        n = _read_varint(stream)
                        if n is None:
                            break
                        stream.read(n)
                    elif tag in (2, 3, 9):
                        _read_varint(stream)
                    elif tag == 4:
                        val = _read_varint(stream)
                        if val is not None:
                            last_seq = max(last_seq, val)
                    elif tag == 6:
                        _read_varint(stream, 5)
                        _read_varint(stream)
                    elif tag == 7:
                        _read_varint(stream, 5)
                        _read_varint(stream)
                        _read_varint(stream)
                        for _ in range(2):
                            n = _read_varint(stream)
                            if n is not None:
                                stream.read(n)
                    else:
                        break
    return last_seq


def _create_backup(leveldb_dir: pathlib.Path) -> pathlib.Path | None:
    if not leveldb_dir.exists():
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = leveldb_dir.parent / f"leveldb.recovery-backup-{stamp}"
    idx = 1
    while backup_dir.exists():
        backup_dir = leveldb_dir.parent / f"leveldb.recovery-backup-{stamp}-{idx}"
        idx += 1
    try:
        shutil.copytree(
            leveldb_dir,
            backup_dir,
            ignore=shutil.ignore_patterns("LOCK"),
        )
    except PermissionError as exc:
        raise DatabaseLockedError(
            f"Cannot back up target LevelDB folder because a file is locked: {exc}. "
            "Please close the target browser completely and retry."
        ) from exc
    return backup_dir


def _restore_backup(backup_dir: pathlib.Path | None, leveldb_dir: pathlib.Path) -> None:
    if backup_dir is None or not backup_dir.exists():
        return
    if leveldb_dir.exists():
        shutil.rmtree(leveldb_dir, ignore_errors=True)
    shutil.copytree(backup_dir, leveldb_dir)


@dataclasses.dataclass(frozen=True)
class DirectPortResult:
    """Summary of a completed direct domain-to-domain LevelDB port."""

    target_origin: str
    target_browser_name: str
    target_profile_name: str
    ported_count: int
    skipped_conflicts: int
    skipped_excluded: int
    backup_dir: pathlib.Path | None


def port_entries_to_chromium_profile(
    entries: Sequence[LocalStorageEntry],
    target_url: str,
    target_profile: BrowserProfile,
    *,
    overwrite_existing: bool = False,
    include_excluded: bool = False,
) -> DirectPortResult:
    """Write selected localStorage entries into target_profile for target_url.

    Creates an automatic backup of the target LevelDB directory before writing and
    verifies readability afterward (rolling back if verification fails).
    """
    if target_profile.engine != "chromium":
        raise RecoveryToolError("Direct domain porting currently supports Chromium-based profiles only.")

    parsed_target: ParsedOrigin = parse_origin(target_url)
    target_origin = parsed_target.origin
    leveldb_dir = target_profile.storage_path or (target_profile.profile_path / "Local Storage" / "leveldb")

    # 1. Determine candidate entries (respect selection and sensitive exclusion)
    candidates: dict[str, str] = {}
    skipped_excluded = 0
    for entry in entries:
        if not entry.selected:
            continue
        if entry.excluded_by_default and not include_excluded:
            skipped_excluded += 1
            continue
        candidates[entry.key] = entry.value

    if not candidates:
        return DirectPortResult(
            target_origin=target_origin,
            target_browser_name=target_profile.browser_name,
            target_profile_name=target_profile.display_name,
            ported_count=0,
            skipped_conflicts=0,
            skipped_excluded=skipped_excluded,
            backup_dir=None,
        )

    # 2. Check existing keys on target_origin if directory already exists
    existing_kv: dict[str, str] = {}
    if leveldb_dir.is_dir():
        extractor = ChromiumLocalStorageExtractor()
        existing_res = extractor.extract(
            leveldb_dir,
            parsed_target,
            browser_name=target_profile.browser_name,
            profile_name=target_profile.display_name,
        )
        existing_kv = {rec.key: rec.value for rec in existing_res.entries}

    to_write: dict[str, str] = {}
    skipped_conflicts = 0
    for key, val in candidates.items():
        if not overwrite_existing and key in existing_kv:
            skipped_conflicts += 1
            continue
        to_write[key] = val

    if not to_write:
        return DirectPortResult(
            target_origin=target_origin,
            target_browser_name=target_profile.browser_name,
            target_profile_name=target_profile.display_name,
            ported_count=0,
            skipped_conflicts=skipped_conflicts,
            skipped_excluded=skipped_excluded,
            backup_dir=None,
        )

    # 3. Create automatic backup before touching any file
    backup_dir = _create_backup(leveldb_dir)

    try:
        leveldb_dir.mkdir(parents=True, exist_ok=True)
        has_data_files = any(
            p.is_file() and _DATA_FILE_RE.fullmatch(p.name) for p in leveldb_dir.iterdir()
        )

        ops: list[tuple[int, bytes, bytes]] = []
        if not has_data_files:
            # Initialize schema version key for a brand-new LevelDB
            ops.append((1, b"VERSION", b"1"))
            start_seq = 1
            active_log_path = leveldb_dir / "000003.log"
            valid_end = 0
            existing_log_prefix = b""
        else:
            records, _ = read_leveldb_live_records(leveldb_dir)
            max_record_seq = max((r.seq for r in records.values()), default=0)
            manifest_seq = _read_manifest_last_seq(leveldb_dir)
            start_seq = max(max_record_seq, manifest_seq) + 1

            warnings: list[str] = []
            _live_tables, log_number, _prev = _read_manifest_active_files(leveldb_dir, warnings)
            if log_number is not None:
                active_log_path = leveldb_dir / f"{log_number:06d}.log"
            else:
                log_files = sorted(
                    [p for p in leveldb_dir.iterdir() if p.is_file() and re.fullmatch(r"\d+\.log", p.name, re.I)],
                    key=lambda p: p.name,
                )
                if log_files:
                    active_log_path = log_files[-1]
                else:
                    raise CorruptedDatabaseError("No active LevelDB .log file found to append ported entries.")

            if active_log_path.is_file():
                raw_log = active_log_path.read_bytes()
                valid_end = _find_valid_log_end_offset(raw_log)
                existing_log_prefix = raw_log[:valid_end]
            else:
                valid_end = 0
                existing_log_prefix = b""

        # Combine existing target keys + newly ported keys to compute accurate META size_in_bytes
        merged_for_meta = dict(existing_kv)
        merged_for_meta.update(to_write)
        meta_size_u16 = sum(
            (len(k.encode("utf-16-le", errors="surrogatepass")) // 2)
            + (len(v.encode("utf-16-le", errors="surrogatepass")) // 2)
            for k, v in merged_for_meta.items()
        )

        target_origin_bytes = target_origin.encode("iso-8859-1")
        for key, val in to_write.items():
            raw_key = b"_" + target_origin_bytes + b"\x00" + _encode_prefixed_string(key)
            raw_val = _encode_prefixed_string(val)
            ops.append((1, raw_key, raw_val))

        ts_us = _chrome_timestamp_us()
        ops.append((1, b"METAACCESS:" + target_origin_bytes, b"\x08" + _encode_varint(ts_us)))
        ops.append(
            (
                1,
                b"META:" + target_origin_bytes,
                b"\x08" + _encode_varint(ts_us) + b"\x10" + _encode_varint(meta_size_u16),
            )
        )

        batch_bytes = _encode_write_batch(start_seq, ops)
        new_log_bytes = encode_log_records(batch_bytes, valid_end)

        if valid_end == len(existing_log_prefix) and active_log_path.is_file() and active_log_path.stat().st_size == valid_end:
            with active_log_path.open("ab") as fh:
                fh.write(new_log_bytes)
        else:
            active_log_path.write_bytes(existing_log_prefix + new_log_bytes)

        if not has_data_files:
            manifest_bytes = _build_manifest_bytes(
                log_number=3,
                next_file_number=4,
                last_sequence=start_seq + len(ops) - 1,
            )
            (leveldb_dir / "MANIFEST-000001").write_bytes(manifest_bytes)
            (leveldb_dir / "CURRENT").write_text("MANIFEST-000001\n", encoding="utf-8")

        # 4. Post-write verification by reading back with our read-only extractor
        verify_res = ChromiumLocalStorageExtractor().extract(
            leveldb_dir,
            parsed_target,
            browser_name=target_profile.browser_name,
            profile_name=target_profile.display_name,
        )
        verified_kv = {r.key: r.value for r in verify_res.entries}
        for key, val in to_write.items():
            if verified_kv.get(key) != val:
                raise CorruptedDatabaseError(
                    "Post-write verification mismatch; target database has been restored from backup."
                )

    except PermissionError as exc:
        _restore_backup(backup_dir, leveldb_dir)
        raise DatabaseLockedError(
            f"Target browser storage is locked ({exc}). Please close {target_profile.browser_name} completely."
        ) from exc
    except Exception as exc:
        _restore_backup(backup_dir, leveldb_dir)
        if isinstance(exc, RecoveryToolError):
            raise
        raise RecoveryToolError(f"Direct port failed and was rolled back from backup: {exc}") from exc

    log.info(
        "Ported %d entry/entries to %s (%s / %s); skipped %d conflict(s), %d excluded.",
        len(to_write),
        target_origin,
        target_profile.browser_name,
        target_profile.display_name,
        skipped_conflicts,
        skipped_excluded,
    )
    return DirectPortResult(
        target_origin=target_origin,
        target_browser_name=target_profile.browser_name,
        target_profile_name=target_profile.display_name,
        ported_count=len(to_write),
        skipped_conflicts=skipped_conflicts,
        skipped_excluded=skipped_excluded,
        backup_dir=backup_dir,
    )
