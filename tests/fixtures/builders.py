"""Reusable fixture builders for Chromium LevelDB and Firefox SQLite tests."""

from __future__ import annotations

import io
import json
import pathlib
import sqlite3
import struct

import cramjam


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


def _encode_chromium_str(text: str, force_utf16: bool = False) -> bytes:
    if not force_utf16:
        try:
            return b"\x01" + text.encode("iso-8859-1")
        except UnicodeEncodeError:
            pass
    return b"\x00" + text.encode("utf-16-le", errors="surrogatepass")


def _encode_log_record_full(payload: bytes) -> bytes:
    # Header: 4-byte CRC (dummy 0 in synthetic reader unless verified), 2-byte len, 1-byte type=1 (Full)
    return struct.pack("<IHB", 0, len(payload), 1) + payload


def _encode_write_batch(start_seq: int, items: list[tuple[int, bytes, bytes]]) -> bytes:
    buf = bytearray(struct.pack("<QI", start_seq, len(items)))
    for state, key, val in items:
        buf.append(state)
        buf.extend(_encode_varint(len(key)))
        buf.extend(key)
        if state == 1:
            buf.extend(_encode_varint(len(val)))
            buf.extend(val)
    return bytes(buf)


def _encode_ldb_block(entries: list[tuple[bytes, bytes]], *, compress_type: int = 1) -> bytes:
    raw = bytearray()
    for k, v in entries:
        raw.extend(_encode_varint(0))  # shared=0
        raw.extend(_encode_varint(len(k)))
        raw.extend(_encode_varint(len(v)))
        raw.extend(k)
        raw.extend(v)
    raw.extend(struct.pack("<II", 0, 1))  # 1 restart at offset 0

    payload = bytes(raw)
    if compress_type == 1:
        payload = bytes(cramjam.snappy.compress_raw(payload))
    return payload + bytes([compress_type, 0, 0, 0, 0])


def build_ldb_file(path: pathlib.Path, records: list[tuple[int, int, bytes, bytes]], *, compress_type: int = 1) -> None:
    """Build a valid LevelDB .ldb SSTable file from (seq, state, user_key, value) tuples."""
    internal_entries: list[tuple[bytes, bytes]] = []
    for seq, state, user_key, value in records:
        ikey = user_key + struct.pack("<Q", (seq << 8) | (state & 0xFF))
        internal_entries.append((ikey, value))
    internal_entries.sort(key=lambda kv: kv[0])

    data_block = _encode_ldb_block(internal_entries, compress_type=compress_type)
    data_offset = 0
    data_len = len(data_block) - 5

    meta_index_offset = len(data_block)
    meta_index_block = _encode_ldb_block([], compress_type=0)
    meta_index_len = len(meta_index_block) - 5

    handle_bytes = _encode_varint(data_offset) + _encode_varint(data_len)
    last_key = internal_entries[-1][0] if internal_entries else b"z"
    index_offset = meta_index_offset + len(meta_index_block)
    index_block = _encode_ldb_block([(last_key, handle_bytes)], compress_type=0)
    index_len = len(index_block) - 5

    footer_handles = (
        _encode_varint(meta_index_offset)
        + _encode_varint(meta_index_len)
        + _encode_varint(index_offset)
        + _encode_varint(index_len)
    )
    footer = footer_handles.ljust(40, b"\x00") + struct.pack("<Q", 0xDB4775248B80FB57)

    path.write_bytes(data_block + meta_index_block + index_block + footer)


def build_manifest_file(
    path: pathlib.Path,
    *,
    live_tables: list[int],
    log_number: int,
) -> None:
    edit = bytearray()
    edit.extend(_encode_varint(2))  # LogNumber
    edit.extend(_encode_varint(log_number))
    for fno in live_tables:
        edit.extend(_encode_varint(7))  # NewFile
        edit.extend(_encode_varint(0))  # level 0
        edit.extend(_encode_varint(fno))
        edit.extend(_encode_varint(1024))
        edit.extend(_encode_varint(1) + b"a")
        edit.extend(_encode_varint(1) + b"z")
    path.write_bytes(_encode_log_record_full(bytes(edit)))


def build_chromium_leveldb(
    leveldb_dir: pathlib.Path,
    *,
    ldb_entries: list[tuple[int, int, str, str, str | None]] | None = None,
    log_entries: list[tuple[int, int, str, str, str | None]] | None = None,
    schema_version: bytes = b"1",
    compress_type: int = 1,
    obsolete_ldb_entries: list[tuple[int, int, str, str, str | None]] | None = None,
) -> None:
    """Create a realistic Chromium Local Storage/leveldb directory.

    Each entry tuple is (seq, state[1=live,0=del], storage_key, script_key, value_or_None).
    """
    leveldb_dir.mkdir(parents=True, exist_ok=True)
    (leveldb_dir / "LOCK").write_bytes(b"")

    def _to_kv(origin: str, skey: str, val: str | None) -> tuple[bytes, bytes]:
        raw_key = b"_" + origin.encode("iso-8859-1") + b"\x00" + _encode_chromium_str(skey)
        raw_val = _encode_chromium_str(val) if val is not None else b""
        return raw_key, raw_val

    live_tables: list[int] = []
    if ldb_entries is not None:
        recs = [(seq, state, *_to_kv(orig, k, v)) for seq, state, orig, k, v in ldb_entries]
        recs.append((1, 1, b"VERSION", schema_version))
        build_ldb_file(leveldb_dir / "000003.ldb", recs, compress_type=compress_type)
        live_tables.append(3)

    if obsolete_ldb_entries is not None:
        obs_recs = [(seq, state, *_to_kv(orig, k, v)) for seq, state, orig, k, v in obsolete_ldb_entries]
        build_ldb_file(leveldb_dir / "000002.ldb", obs_recs, compress_type=compress_type)
        # Intentionally NOT in live_tables!

    log_items: list[tuple[int, bytes, bytes]] = []
    min_seq = 1
    if ldb_entries is None:
        log_items.append((1, b"VERSION", schema_version))
    if log_entries:
        min_seq = log_entries[0][0] if ldb_entries is not None else 1
        if ldb_entries is None:
            # First write batch starts at 1 with VERSION
            batch1 = _encode_write_batch(1, [(1, b"VERSION", schema_version)])
            batch_list = [_encode_log_record_full(batch1)]
            for seq, state, orig, k, v in log_entries:
                rk, rv = _to_kv(orig, k, v)
                batch_list.append(_encode_log_record_full(_encode_write_batch(seq, [(state, rk, rv)])))
            (leveldb_dir / "000004.log").write_bytes(b"".join(batch_list))
        else:
            batches = []
            for seq, state, orig, k, v in log_entries:
                rk, rv = _to_kv(orig, k, v)
                batches.append(_encode_log_record_full(_encode_write_batch(seq, [(state, rk, rv)])))
            (leveldb_dir / "000004.log").write_bytes(b"".join(batches))
    else:
        if ldb_entries is None:
            (leveldb_dir / "000004.log").write_bytes(
                _encode_log_record_full(_encode_write_batch(1, [(1, b"VERSION", schema_version)]))
            )
        else:
            (leveldb_dir / "000004.log").write_bytes(b"")

    build_manifest_file(leveldb_dir / "MANIFEST-000001", live_tables=live_tables, log_number=4)
    (leveldb_dir / "CURRENT").write_text("MANIFEST-000001\n", encoding="utf-8")


def write_local_state(user_data_dir: pathlib.Path, profiles: dict[str, str]) -> None:
    info_cache = {folder: {"name": display_name} for folder, display_name in profiles.items()}
    (user_data_dir / "Local State").write_text(
        json.dumps({"profile": {"info_cache": info_cache}}),
        encoding="utf-8",
    )


def build_firefox_lsng_origin(
    profile_dir: pathlib.Path,
    origin_dirname: str,
    rows: list[tuple[str, str, int, int]],
    *,
    wal_mode: bool = True,
) -> pathlib.Path:
    """Create a Firefox LSNG data.sqlite under storage/default/<origin_dirname>/ls/data.sqlite.

    rows: list of (key, value, conversion_type[0=utf16le, 1=utf8], compression_type[0=raw, 1=snappy])
    """
    ls_dir = profile_dir / "storage" / "default" / origin_dirname / "ls"
    ls_dir.mkdir(parents=True, exist_ok=True)
    db_path = ls_dir / "data.sqlite"
    conn = sqlite3.connect(db_path)
    if wal_mode:
        conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE database(origin TEXT NOT NULL, usage INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "CREATE TABLE data(key TEXT PRIMARY KEY, utf16_length INTEGER NOT NULL, "
        "conversion_type INTEGER NOT NULL, compression_type INTEGER NOT NULL, "
        "last_access_time INTEGER NOT NULL DEFAULT 0, value BLOB NOT NULL)"
    )
    for key, value, conv_type, comp_type in rows:
        if conv_type == 1:
            raw = value.encode("utf-8")
        else:
            raw = value.encode("utf-16-le", errors="surrogatepass")
        blob = bytes(cramjam.snappy.compress_raw(raw)) if comp_type == 1 else raw
        u16_len = len(value.encode("utf-16-le", errors="surrogatepass")) // 2
        conn.execute("INSERT INTO data VALUES (?, ?, ?, ?, 0, ?)", (key, u16_len, conv_type, comp_type, blob))
    conn.commit()
    conn.close()
    return db_path


def build_firefox_legacy_db(
    profile_dir: pathlib.Path,
    rows: list[tuple[str, str, str]],
) -> pathlib.Path:
    """Create legacy webappsstore.sqlite with (scope, key, value) rows."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    db_path = profile_dir / "webappsstore.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE webappsstore2 (scope TEXT, key TEXT, value TEXT, secure INTEGER, owner TEXT)")
    for scope, key, value in rows:
        conn.execute("INSERT INTO webappsstore2 VALUES (?, ?, ?, 1, '')", (scope, key, value))
    conn.commit()
    conn.close()
    return db_path
