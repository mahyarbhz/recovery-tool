"""Pure-Python read-only LevelDB reader using cramjam for Snappy decompression."""

from __future__ import annotations

import dataclasses
import enum
import io
import pathlib
import re
import struct
from typing import Iterable

import cramjam

from app.core.exceptions import CorruptedDatabaseError, UnsupportedFormatError

_LDB_FOOTER_SIZE = 48
_LDB_MAGIC = 0xDB4775248B80FB57
_LDB_BLOCK_TRAILER_SIZE = 5
_LOG_BLOCK_SIZE = 32768
_LOG_HEADER_SIZE = 7
_DATA_FILE_RE = re.compile(r"^(\d+)\.(ldb|sst|log)$", re.IGNORECASE)


class KeyState(enum.IntEnum):
    DELETED = 0
    LIVE = 1


@dataclasses.dataclass(frozen=True)
class LevelDbRecord:
    user_key: bytes
    value: bytes
    seq: int
    state: KeyState
    source_file: str


def _read_varint(stream: io.BytesIO, max_bytes: int = 10) -> int | None:
    result = 0
    for i in range(max_bytes):
        b = stream.read(1)
        if not b:
            return None
        val = b[0]
        result |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return result
    raise CorruptedDatabaseError("LevelDB varint exceeded maximum length.")


def _read_len_prefixed(stream: io.BytesIO) -> bytes:
    length = _read_varint(stream)
    if length is None:
        raise CorruptedDatabaseError("Unexpected EOF while reading LevelDB length prefix.")
    data = stream.read(length)
    if len(data) != length:
        raise CorruptedDatabaseError(
            f"Truncated LevelDB blob (expected {length} bytes, got {len(data)})."
        )
    return data


def _iter_log_batches(raw_bytes: bytes, source_name: str, warnings: list[str]) -> Iterable[bytes]:
    in_record = False
    fragments: list[bytes] = []

    for block_offset in range(0, len(raw_bytes), _LOG_BLOCK_SIZE):
        block = raw_bytes[block_offset : block_offset + _LOG_BLOCK_SIZE]
        pos = 0
        while len(block) - pos >= _LOG_HEADER_SIZE:
            _crc, length, rec_type = struct.unpack_from("<IHB", block, pos)
            data_start = pos + _LOG_HEADER_SIZE

            if rec_type == 0 and length == 0:
                if in_record:
                    warnings.append(f"{source_name}: incomplete fragmented log record at offset {block_offset + pos}")
                    in_record = False
                    fragments.clear()
                break

            if data_start + length > len(block):
                warnings.append(f"{source_name}: truncated log fragment at offset {block_offset + pos}")
                in_record = False
                fragments.clear()
                break

            payload = block[data_start : data_start + length]
            pos = data_start + length

            if rec_type == 1:  # Full
                if in_record:
                    warnings.append(f"{source_name}: unclosed log fragment before full record at {block_offset + pos}")
                in_record = False
                fragments.clear()
                yield payload
            elif rec_type == 2:  # First
                if in_record:
                    warnings.append(f"{source_name}: unclosed log fragment before new first record")
                in_record = True
                fragments = [payload]
            elif rec_type == 3:  # Middle
                if not in_record:
                    warnings.append(f"{source_name}: orphan middle log fragment at offset {block_offset + pos}")
                    continue
                fragments.append(payload)
            elif rec_type == 4:  # Last
                if not in_record:
                    warnings.append(f"{source_name}: orphan last log fragment at offset {block_offset + pos}")
                    continue
                fragments.append(payload)
                in_record = False
                yield b"".join(fragments)
                fragments.clear()
            else:
                warnings.append(f"{source_name}: unknown log record type {rec_type} at offset {block_offset + pos}")
                in_record = False
                fragments.clear()
                break

    if in_record:
        warnings.append(f"{source_name}: incomplete fragmented log record at end of file")


def _parse_write_batch(batch: bytes, source_name: str, warnings: list[str]) -> Iterable[LevelDbRecord]:
    if len(batch) < 12:
        warnings.append(f"{source_name}: write batch shorter than 12-byte header")
        return
    seq, count = struct.unpack_from("<QI", batch, 0)
    stream = io.BytesIO(batch[12:])
    for i in range(count):
        tag_b = stream.read(1)
        if not tag_b or tag_b[0] not in (0, 1):
            warnings.append(f"{source_name}: invalid write batch entry tag at item {i}")
            break
        state = KeyState(tag_b[0])
        try:
            key = _read_len_prefixed(stream)
            val = _read_len_prefixed(stream) if state == KeyState.LIVE else b""
        except CorruptedDatabaseError as exc:
            warnings.append(f"{source_name}: {exc}")
            break
        yield LevelDbRecord(
            user_key=key,
            value=val,
            seq=seq + i,
            state=state,
            source_file=source_name,
        )


def _decode_ldb_block(raw_file: bytes, offset: int, length: int, file_name: str) -> bytes:
    if offset < 0 or length < 0 or offset + length + _LDB_BLOCK_TRAILER_SIZE > len(raw_file):
        raise CorruptedDatabaseError(f"{file_name}: block at offset {offset} exceeds file bounds.")
    block_data = raw_file[offset : offset + length]
    trailer = raw_file[offset + length : offset + length + _LDB_BLOCK_TRAILER_SIZE]
    comp_type = trailer[0]
    if comp_type == 0:
        return block_data
    if comp_type == 1:
        try:
            return bytes(cramjam.snappy.decompress_raw(block_data))
        except Exception as exc:
            raise CorruptedDatabaseError(
                f"{file_name}: Snappy decompression failed at offset {offset}: {exc}"
            ) from exc
    raise UnsupportedFormatError(
        f"{file_name}: unsupported LevelDB block compression type {comp_type}."
    )


def _iter_ldb_entries(block_bytes: bytes, file_name: str) -> Iterable[tuple[bytes, bytes]]:
    if len(block_bytes) < 4:
        raise CorruptedDatabaseError(f"{file_name}: data block smaller than 4 bytes.")
    (num_restarts,) = struct.unpack_from("<I", block_bytes, len(block_bytes) - 4)
    restart_offset = len(block_bytes) - (num_restarts + 1) * 4
    if restart_offset < 0 or restart_offset + 4 > len(block_bytes):
        raise CorruptedDatabaseError(f"{file_name}: invalid block restart array.")
    (first_offset,) = struct.unpack_from("<I", block_bytes, restart_offset)
    if first_offset > restart_offset:
        raise CorruptedDatabaseError(f"{file_name}: invalid first entry offset.")
    stream = io.BytesIO(block_bytes[:restart_offset])
    stream.seek(first_offset)
    prev_key = b""
    while stream.tell() < restart_offset:
        shared = _read_varint(stream, 5)
        non_shared = _read_varint(stream, 5)
        val_len = _read_varint(stream, 5)
        if shared is None or non_shared is None or val_len is None:
            raise CorruptedDatabaseError(f"{file_name}: truncated key/value header in block.")
        if shared > len(prev_key):
            raise CorruptedDatabaseError(f"{file_name}: shared key length exceeds previous key.")
        key_suffix = stream.read(non_shared)
        val = stream.read(val_len)
        if len(key_suffix) != non_shared or len(val) != val_len:
            raise CorruptedDatabaseError(f"{file_name}: truncated key/value payload in block.")
        key = prev_key[:shared] + key_suffix
        prev_key = key
        yield key, val


def _parse_ldb_file(path: pathlib.Path, warnings: list[str]) -> list[LevelDbRecord]:
    raw = path.read_bytes()
    if len(raw) < _LDB_FOOTER_SIZE:
        raise CorruptedDatabaseError(f"{path.name}: file smaller than {_LDB_FOOTER_SIZE}-byte LevelDB footer.")
    (magic,) = struct.unpack_from("<Q", raw, len(raw) - 8)
    if magic != _LDB_MAGIC:
        raise CorruptedDatabaseError(f"{path.name}: invalid LevelDB table magic number.")

    footer_stream = io.BytesIO(raw[-_LDB_FOOTER_SIZE:])
    _meta_off = _read_varint(footer_stream)
    _meta_len = _read_varint(footer_stream)
    idx_off = _read_varint(footer_stream)
    idx_len = _read_varint(footer_stream)
    if idx_off is None or idx_len is None:
        raise CorruptedDatabaseError(f"{path.name}: invalid LevelDB index block handle.")

    index_block = _decode_ldb_block(raw, idx_off, idx_len, path.name)
    records: list[LevelDbRecord] = []
    for _sep_key, handle_bytes in _iter_ldb_entries(index_block, path.name):
        hs = io.BytesIO(handle_bytes)
        blk_off = _read_varint(hs)
        blk_len = _read_varint(hs)
        if blk_off is None or blk_len is None:
            warnings.append(f"{path.name}: invalid data block handle in index")
            continue
        try:
            data_block = _decode_ldb_block(raw, blk_off, blk_len, path.name)
            for internal_key, val in _iter_ldb_entries(data_block, path.name):
                if len(internal_key) < 8:
                    warnings.append(f"{path.name}: internal key shorter than 8 bytes")
                    continue
                tag = struct.unpack_from("<Q", internal_key, len(internal_key) - 8)[0]
                seq = tag >> 8
                val_type = tag & 0xFF
                if val_type not in (0, 1):
                    warnings.append(f"{path.name}: unknown internal key type {val_type}")
                    continue
                records.append(
                    LevelDbRecord(
                        user_key=internal_key[:-8],
                        value=val,
                        seq=seq,
                        state=KeyState(val_type),
                        source_file=path.name,
                    )
                )
        except UnsupportedFormatError:
            raise
        except CorruptedDatabaseError as exc:
            warnings.append(str(exc))
    return records


def _read_manifest_active_files(
    leveldb_dir: pathlib.Path, warnings: list[str]
) -> tuple[set[int] | None, int | None, int | None]:
    current_path = leveldb_dir / "CURRENT"
    if not current_path.is_file():
        return None, None, None

    manifest_name = current_path.read_text(encoding="utf-8", errors="replace").strip()
    manifest_path = leveldb_dir / manifest_name
    if not manifest_path.is_file():
        warnings.append(f"CURRENT references missing manifest {manifest_name}")
        return None, None, None

    live_tables: set[int] = set()
    log_number: int | None = None
    prev_log_number: int | None = None

    raw = manifest_path.read_bytes()
    for batch in _iter_log_batches(raw, manifest_name, warnings):
        stream = io.BytesIO(batch)
        while stream.tell() < len(batch):
            tag = _read_varint(stream, 5)
            if tag is None:
                break
            try:
                if tag == 1:  # Comparator
                    _read_len_prefixed(stream)
                elif tag == 2:  # LogNumber
                    log_number = _read_varint(stream)
                elif tag == 3:  # NextFileNumber
                    _read_varint(stream)
                elif tag == 4:  # LastSequence
                    _read_varint(stream)
                elif tag == 5:  # CompactPointer
                    _read_varint(stream, 5)
                    _read_len_prefixed(stream)
                elif tag == 6:  # DeletedFile
                    _read_varint(stream, 5)
                    fno = _read_varint(stream)
                    if fno is not None:
                        live_tables.discard(fno)
                elif tag == 7:  # NewFile
                    _read_varint(stream, 5)
                    fno = _read_varint(stream)
                    _read_varint(stream)
                    _read_len_prefixed(stream)
                    _read_len_prefixed(stream)
                    if fno is not None:
                        live_tables.add(fno)
                elif tag == 9:  # PrevLogNumber
                    prev_log_number = _read_varint(stream)
                else:
                    warnings.append(f"{manifest_name}: unknown VersionEdit tag {tag}")
                    break
            except CorruptedDatabaseError as exc:
                warnings.append(f"{manifest_name}: {exc}")
                return None, None, None

    return live_tables, log_number, prev_log_number


def read_leveldb_live_records(leveldb_dir: pathlib.Path) -> tuple[dict[bytes, LevelDbRecord], list[str]]:
    """Read all active records from a copied LevelDB directory, resolving latest-seq-wins.

    Returns (latest_records_by_user_key, warning_messages).
    """
    if not leveldb_dir.is_dir():
        raise CorruptedDatabaseError(f"LevelDB directory does not exist: {leveldb_dir}")

    warnings: list[str] = []
    data_files = [
        p for p in sorted(leveldb_dir.iterdir(), key=lambda x: x.name)
        if p.is_file() and _DATA_FILE_RE.fullmatch(p.name)
    ]
    if not data_files:
        raise CorruptedDatabaseError("No LevelDB table (.ldb/.sst) or log (.log) files found.")

    live_tables, log_number, prev_log_number = _read_manifest_active_files(leveldb_dir, warnings)

    all_records: list[LevelDbRecord] = []
    fatal_errors: list[str] = []

    for f in data_files:
        match = _DATA_FILE_RE.fullmatch(f.name)
        assert match is not None
        file_no = int(match.group(1), 10)
        ext = match.group(2).lower()

        if ext in ("ldb", "sst"):
            if live_tables is not None and file_no not in live_tables:
                continue
            try:
                all_records.extend(_parse_ldb_file(f, warnings))
            except UnsupportedFormatError:
                raise
            except CorruptedDatabaseError as exc:
                fatal_errors.append(str(exc))
        elif ext == "log":
            if log_number is not None:
                min_log = min(log_number, prev_log_number) if prev_log_number else log_number
                if file_no < min_log:
                    continue
            raw = f.read_bytes()
            for batch in _iter_log_batches(raw, f.name, warnings):
                all_records.extend(_parse_write_batch(batch, f.name, warnings))

    if fatal_errors and not all_records:
        raise CorruptedDatabaseError("; ".join(fatal_errors))
    warnings.extend(fatal_errors)

    if not all_records and warnings:
        raise CorruptedDatabaseError(
            "LevelDB database appears corrupted and yielded no readable records: " + "; ".join(warnings)
        )

    latest: dict[bytes, LevelDbRecord] = {}
    for rec in all_records:
        prev = latest.get(rec.user_key)
        if prev is None or rec.seq >= prev.seq:
            latest[rec.user_key] = rec

    return latest, warnings
