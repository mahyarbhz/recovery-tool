"""Phase 1 Proof of Concept: Origin parsing, Chromium LevelDB & Firefox SQLite localStorage extraction.

This script validates:
1. Strict URL -> Origin normalization (scheme, lowercase host, non-default port).
2. Read-only temporary-copy Chromium LevelDB parsing (.ldb Snappy blocks, .log WAL, CURRENT/MANIFEST)
   with latest-sequence-number-wins and tombstone (Deleted) handling.
3. Chromium 0x00 (UTF-16-LE) and 0x01 (ISO-8859-1) key/value decoding.
4. Firefox LSNG (storage/default/<origin>/ls/data.sqlite with WAL + raw Snappy + UTF-16-LE/UTF-8)
   and legacy webappsstore.sqlite extraction.
"""

from __future__ import annotations

import dataclasses
import enum
import io
import os
import pathlib
import re
import shutil
import sqlite3
import struct
import tempfile
import urllib.parse
from typing import Iterable

import cramjam


# ---------------------------------------------------------------------------
# 1. Origin parsing & normalization
# ---------------------------------------------------------------------------

_DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclasses.dataclass(frozen=True)
class ParsedOrigin:
    scheme: str
    host: str
    port: int | None

    @property
    def origin(self) -> str:
        if self.port is not None:
            return f"{self.scheme}://{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}"

    @property
    def effective_port(self) -> int | None:
        return self.port if self.port is not None else _DEFAULT_PORTS.get(self.scheme)

    def to_firefox_lsng_dirname(self) -> str:
        if self.port is not None:
            return f"{self.scheme}+++{self.host}+{self.port}"
        return f"{self.scheme}+++{self.host}"

    def to_firefox_legacy_scope(self) -> str:
        reversed_host = self.host[::-1] + "."
        port = self.effective_port or 0
        return f"{reversed_host}:{self.scheme}:{port}"


def parse_origin(url_or_origin: str) -> ParsedOrigin:
    raw = url_or_origin.strip()
    if not raw:
        raise ValueError("URL cannot be empty")
    if "://" not in raw:
        raise ValueError(f"URL must include scheme (http:// or https://): {raw!r}")

    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported scheme {scheme!r}; expected http or https")
    if not parsed.hostname:
        raise ValueError(f"URL has no hostname: {raw!r}")

    # Convert internationalized domain names to ASCII punycode like browsers do.
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    port = parsed.port
    if port is not None and _DEFAULT_PORTS.get(scheme) == port:
        port = None

    return ParsedOrigin(scheme=scheme, host=host, port=port)


# ---------------------------------------------------------------------------
# 2. Minimal Pure-Python LevelDB Reader (with cramjam Snappy decompression)
# ---------------------------------------------------------------------------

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
    raise ValueError("Varint exceeded maximum length")


def _read_len_prefixed(stream: io.BytesIO) -> bytes:
    length = _read_varint(stream)
    if length is None:
        raise ValueError("Unexpected EOF reading varint length")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError(f"Truncated blob: expected {length} bytes, got {len(data)}")
    return data


def _iter_log_batches(raw_bytes: bytes, source_name: str, warnings: list[str]) -> Iterable[bytes]:
    block_size = 32768
    header_size = 7
    in_record = False
    fragments: list[bytes] = []

    for block_offset in range(0, len(raw_bytes), block_size):
        block = raw_bytes[block_offset : block_offset + block_size]
        pos = 0
        while len(block) - pos >= header_size:
            _crc, length, rec_type = struct.unpack_from("<IHB", block, pos)
            data_start = pos + header_size
            if data_start + length > len(block):
                warnings.append(f"{source_name}: truncated log fragment at offset {block_offset + pos}")
                in_record = False
                fragments.clear()
                break
            if rec_type == 0 and length == 0:
                # Preallocated zero padding at end of block
                if in_record:
                    warnings.append(f"{source_name}: incomplete fragmented record before zero padding")
                    in_record = False
                    fragments.clear()
                break
            payload = block[data_start : data_start + length]
            pos = data_start + length
            if rec_type == 1:  # Full
                in_record = False
                fragments.clear()
                yield payload
            elif rec_type == 2:  # First
                in_record = True
                fragments = [payload]
            elif rec_type == 3:  # Middle
                if in_record:
                    fragments.append(payload)
            elif rec_type == 4:  # Last
                if in_record:
                    fragments.append(payload)
                    in_record = False
                    yield b"".join(fragments)
                    fragments.clear()
            else:
                warnings.append(f"{source_name}: unknown log record type {rec_type}")
                in_record = False
                fragments.clear()


def _parse_write_batch(batch: bytes, source_name: str, warnings: list[str]) -> Iterable[LevelDbRecord]:
    if len(batch) < 12:
        warnings.append(f"{source_name}: write batch shorter than 12 bytes")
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
        except ValueError as exc:
            warnings.append(f"{source_name}: truncated write batch entry ({exc})")
            break
        yield LevelDbRecord(user_key=key, value=val, seq=seq + i, state=state, source_file=source_name)


def _decode_ldb_block(raw_file: bytes, offset: int, length: int) -> bytes:
    block_data = raw_file[offset : offset + length]
    trailer = raw_file[offset + length : offset + length + 5]
    if len(block_data) != length or len(trailer) != 5:
        raise ValueError(f"Truncated LDB block at offset {offset}")
    comp_type = trailer[0]
    if comp_type == 0:
        return block_data
    if comp_type == 1:
        return bytes(cramjam.snappy.decompress_raw(block_data))
    raise ValueError(f"Unsupported LevelDB block compression type: {comp_type}")


def _iter_ldb_entries(block_bytes: bytes) -> Iterable[tuple[bytes, bytes]]:
    if len(block_bytes) < 4:
        return
    (num_restarts,) = struct.unpack_from("<I", block_bytes, len(block_bytes) - 4)
    restart_offset = len(block_bytes) - (num_restarts + 1) * 4
    if restart_offset < 0:
        raise ValueError("Invalid LDB block restart offset")
    (first_offset,) = struct.unpack_from("<I", block_bytes, restart_offset)
    stream = io.BytesIO(block_bytes[:restart_offset])
    stream.seek(first_offset)
    prev_key = b""
    while stream.tell() < restart_offset:
        shared = _read_varint(stream, 5)
        non_shared = _read_varint(stream, 5)
        val_len = _read_varint(stream, 5)
        if shared is None or non_shared is None or val_len is None:
            raise ValueError("Truncated varint in LDB block")
        if shared > len(prev_key):
            raise ValueError("Invalid shared key length in LDB block")
        key = prev_key[:shared] + stream.read(non_shared)
        val = stream.read(val_len)
        prev_key = key
        yield key, val


def _parse_ldb_file(path: pathlib.Path, warnings: list[str]) -> Iterable[LevelDbRecord]:
    raw = path.read_bytes()
    if len(raw) < 48:
        warnings.append(f"{path.name}: file smaller than 48-byte LevelDB footer")
        return
    (magic,) = struct.unpack_from("<Q", raw, len(raw) - 8)
    if magic != 0xDB4775248B80FB57:
        warnings.append(f"{path.name}: invalid LevelDB SSTable magic number")
        return
    footer_stream = io.BytesIO(raw[-48:])
    _meta_off = _read_varint(footer_stream)
    _meta_len = _read_varint(footer_stream)
    idx_off = _read_varint(footer_stream)
    idx_len = _read_varint(footer_stream)
    if idx_off is None or idx_len is None:
        warnings.append(f"{path.name}: invalid index BlockHandle")
        return
    index_block = _decode_ldb_block(raw, idx_off, idx_len)
    for _sep_key, handle_bytes in _iter_ldb_entries(index_block):
        hs = io.BytesIO(handle_bytes)
        blk_off = _read_varint(hs)
        blk_len = _read_varint(hs)
        if blk_off is None or blk_len is None:
            warnings.append(f"{path.name}: invalid data BlockHandle")
            continue
        try:
            data_block = _decode_ldb_block(raw, blk_off, blk_len)
            for internal_key, val in _iter_ldb_entries(data_block):
                if len(internal_key) < 8:
                    warnings.append(f"{path.name}: internal key shorter than 8 bytes")
                    continue
                tag = struct.unpack_from("<Q", internal_key, len(internal_key) - 8)[0]
                seq = tag >> 8
                val_type = tag & 0xFF
                if val_type not in (0, 1):
                    warnings.append(f"{path.name}: unknown internal key type {val_type}")
                    continue
                yield LevelDbRecord(
                    user_key=internal_key[:-8],
                    value=val,
                    seq=seq,
                    state=KeyState(val_type),
                    source_file=path.name,
                )
        except Exception as exc:
            warnings.append(f"{path.name}: error decoding block at {blk_off}: {exc}")


def _read_manifest_active_files(
    leveldb_dir: pathlib.Path, warnings: list[str]
) -> tuple[set[int] | None, int | None, int | None]:
    current_path = leveldb_dir / "CURRENT"
    if not current_path.is_file():
        return None, None, None
    manifest_name = current_path.read_text(encoding="utf-8", errors="replace").strip()
    manifest_path = leveldb_dir / manifest_name
    if not manifest_path.is_file():
        warnings.append(f"CURRENT points to missing manifest {manifest_name}")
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

    return live_tables, log_number, prev_log_number


def _decode_chromium_ls_string(raw: bytes) -> str:
    if not raw:
        raise ValueError("Empty prefixed string buffer")
    prefix = raw[0]
    payload = raw[1:]
    if prefix == 0:
        return payload.decode("utf-16-le", errors="strict")
    if prefix == 1:
        return payload.decode("iso-8859-1", errors="strict")
    raise ValueError(f"Unsupported Chromium string prefix byte: {prefix:#x}")


def extract_chromium_localstorage(
    leveldb_dir: pathlib.Path,
    target_origin: str,
) -> tuple[dict[str, str], list[str], list[str]]:
    """Extract live localStorage entries for target_origin from a Chromium leveldb directory.

    Works strictly on a temporary read-only copy.
    Returns: (entries_dict, all_found_origins, warnings)
    """
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ls_ro_copy_") as tmp:
        tmp_dir = pathlib.Path(tmp)
        for item in leveldb_dir.iterdir():
            if item.is_file() and item.name != "LOCK":
                shutil.copy2(item, tmp_dir / item.name)

        live_tables, log_number, prev_log_number = _read_manifest_active_files(tmp_dir, warnings)

        all_records: list[LevelDbRecord] = []
        for f in sorted(tmp_dir.iterdir(), key=lambda p: p.name):
            if not f.is_file():
                continue
            m = re.fullmatch(r"(\d+)\.(ldb|sst|log)", f.name, re.IGNORECASE)
            if not m:
                continue
            file_no = int(m.group(1), 10)
            ext = m.group(2).lower()
            if ext in ("ldb", "sst"):
                if live_tables is not None and file_no not in live_tables:
                    continue
                all_records.extend(_parse_ldb_file(f, warnings))
            elif ext == "log":
                if log_number is not None:
                    min_log = min(log_number, prev_log_number) if prev_log_number else log_number
                    if file_no < min_log:
                        continue
                raw = f.read_bytes()
                for batch in _iter_log_batches(raw, f.name, warnings):
                    all_records.extend(_parse_write_batch(batch, f.name, warnings))

    # Latest sequence number wins per raw user_key
    latest_by_key: dict[bytes, LevelDbRecord] = {}
    for rec in all_records:
        prev = latest_by_key.get(rec.user_key)
        if prev is None or rec.seq >= prev.seq:
            latest_by_key[rec.user_key] = rec

    found_origins: set[str] = set()
    entries: dict[str, str] = {}

    for user_key, rec in latest_by_key.items():
        if user_key.startswith(b"META:"):
            if rec.state == KeyState.LIVE:
                found_origins.add(user_key[5:].decode("iso-8859-1", errors="replace"))
            continue
        if not user_key.startswith(b"_"):
            continue
        body = user_key[1:]
        if b"\x00" not in body:
            warnings.append(f"Malformed record key without null separator: {user_key!r}")
            continue
        sk_raw, script_key_raw = body.split(b"\x00", 1)
        storage_key = sk_raw.decode("iso-8859-1", errors="replace")
        found_origins.add(storage_key)

        if storage_key != target_origin:
            continue
        if rec.state != KeyState.LIVE:
            continue
        try:
            script_key = _decode_chromium_ls_string(script_key_raw)
            value = _decode_chromium_ls_string(rec.value)
        except (ValueError, UnicodeDecodeError) as exc:
            warnings.append(f"Failed decoding record in {rec.source_file} (seq={rec.seq}): {exc}")
            continue
        entries[script_key] = value

    return entries, sorted(found_origins), warnings


# ---------------------------------------------------------------------------
# 3. Firefox LSNG & Legacy SQLite LocalStorage Reader
# ---------------------------------------------------------------------------

def extract_firefox_localstorage(
    profile_dir: pathlib.Path,
    parsed_origin: ParsedOrigin,
) -> tuple[dict[str, str], list[str], list[str]]:
    """Extract localStorage for parsed_origin from a Firefox profile (LSNG + legacy fallback)."""
    warnings: list[str] = []
    entries: dict[str, str] = {}
    found_origins: list[str] = []

    storage_default = profile_dir / "storage" / "default"
    if storage_default.is_dir():
        for child in sorted(storage_default.iterdir()):
            if child.is_dir() and (child / "ls" / "data.sqlite").is_file():
                found_origins.append(child.name)

        target_dir = storage_default / parsed_origin.to_firefox_lsng_dirname() / "ls"
        db_file = target_dir / "data.sqlite"
        if db_file.is_file():
            with tempfile.TemporaryDirectory(prefix="fx_ls_copy_") as tmp:
                tmp_dir = pathlib.Path(tmp)
                for suffix in ("", "-wal", "-shm"):
                    src = pathlib.Path(str(db_file) + suffix)
                    if src.is_file():
                        shutil.copy2(src, tmp_dir / src.name)
                conn = sqlite3.connect(tmp_dir / "data.sqlite")
                try:
                    rows = conn.execute(
                        "SELECT key, utf16_length, conversion_type, compression_type, value FROM data"
                    ).fetchall()
                finally:
                    conn.close()

            for key, _u16_len, conv_type, comp_type, val in rows:
                if isinstance(val, str):
                    entries[key] = val
                    continue
                raw_bytes = bytes(val)
                if comp_type == 1:
                    raw_bytes = bytes(cramjam.snappy.decompress_raw(raw_bytes))
                elif comp_type != 0:
                    warnings.append(f"Firefox LSNG key {key!r}: unsupported compression_type={comp_type}")
                    continue

                if conv_type == 1:
                    entries[key] = raw_bytes.decode("utf-8", errors="strict")
                elif conv_type == 0:
                    entries[key] = raw_bytes.decode("utf-16-le", errors="strict")
                else:
                    warnings.append(f"Firefox LSNG key {key!r}: unsupported conversion_type={conv_type}")
                    continue
            return entries, found_origins, warnings

    # Legacy webappsstore.sqlite fallback
    legacy_db = profile_dir / "webappsstore.sqlite"
    if legacy_db.is_file():
        target_scope = parsed_origin.to_firefox_legacy_scope()
        with tempfile.TemporaryDirectory(prefix="fx_legacy_copy_") as tmp:
            tmp_dir = pathlib.Path(tmp)
            for suffix in ("", "-wal", "-shm"):
                src = pathlib.Path(str(legacy_db) + suffix)
                if src.is_file():
                    shutil.copy2(src, tmp_dir / src.name)
            conn = sqlite3.connect(tmp_dir / "webappsstore.sqlite")
            try:
                rows = conn.execute(
                    "SELECT key, value FROM webappsstore2 WHERE scope = ?",
                    (target_scope,),
                ).fetchall()
            finally:
                conn.close()
        for key, value in rows:
            entries[str(key)] = str(value)

    return entries, found_origins, warnings


if __name__ == "__main__":
    print("Phase 1 PoC module loaded successfully.")
    for test_url in [
        "https://clerk.mahyarbhz.blog",
        "https://clerk.mahyarbhz.blog/dashboard?x=1",
        "https://clerk.mahyarbhz.blog:443",
        "https://clerk.mahyarbhz.blog:8443",
        "http://clerk.mahyarbhz.blog",
        "https://www.clerk.mahyarbhz.blog",
    ]:
        po = parse_origin(test_url)
        print(f"{test_url!r} -> origin={po.origin!r}, fx_lsng={po.to_firefox_lsng_dirname()!r}, fx_legacy={po.to_firefox_legacy_scope()!r}")
