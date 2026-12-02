"""Firefox Local Storage extractor (LSNG storage/default/*/ls/data.sqlite & legacy webappsstore.sqlite)."""

from __future__ import annotations

import pathlib
import sqlite3
import tempfile

import cramjam

from app.core.exceptions import (
    CorruptedDatabaseError,
    DatabaseLockedError,
    UnsupportedFormatError,
)
from app.core.models import ScanDiagnostic
from app.core.url_parser import (
    ParsedOrigin,
    is_related_origin,
    parse_firefox_lsng_dirname,
    parse_origin,
)
from app.storage.base import (
    BaseStorageExtractor,
    ExtractedRecord,
    StorageExtractionResult,
    copy_files_readonly,
)


def _copy_sqlite_bundle(db_path: pathlib.Path, dest_dir: pathlib.Path, browser_name: str) -> pathlib.Path:
    """Copy a SQLite database along with its -wal and -shm companions if present."""
    files = [pathlib.Path(str(db_path) + suffix) for suffix in ("", "-wal", "-shm")]
    copy_files_readonly(files, dest_dir, browser_name=browser_name)
    return dest_dir / db_path.name


def _decode_lsng_row(
    key: str,
    conv_type: int,
    comp_type: int,
    val: bytes | str,
) -> tuple[str, bool]:
    if isinstance(val, str):
        return val, False

    raw = bytes(val)
    if comp_type == 1:
        try:
            raw = bytes(cramjam.snappy.decompress_raw(raw))
        except Exception as exc:
            raise CorruptedDatabaseError(f"Firefox Snappy decompression failed: {exc}") from exc
    elif comp_type != 0:
        raise UnsupportedFormatError(f"Unsupported Firefox LSNG compression_type={comp_type}.")

    if conv_type == 1:
        return raw.decode("utf-8", errors="strict"), False
    if conv_type == 0:
        try:
            return raw.decode("utf-16-le", errors="strict"), False
        except UnicodeDecodeError as exc:
            if len(raw) % 2 == 0:
                return raw.decode("utf-16-le", errors="surrogatepass"), True
            raise CorruptedDatabaseError(f"Invalid UTF-16-LE length in Firefox LSNG value: {exc}") from exc
    raise UnsupportedFormatError(f"Unsupported Firefox LSNG conversion_type={conv_type}.")


def _read_lsng_db(
    db_path: pathlib.Path,
    origin_label: str,
    *,
    is_related: bool,
    browser_name: str,
    profile_name: str,
) -> tuple[list[ExtractedRecord], list[ScanDiagnostic], int]:
    diagnostics: list[ScanDiagnostic] = []
    records: list[ExtractedRecord] = []
    undecodable = 0

    with tempfile.TemporaryDirectory(prefix="rt_fx_lsng_") as tmp:
        copied_db = _copy_sqlite_bundle(db_path, pathlib.Path(tmp), browser_name)
        try:
            conn = sqlite3.connect(copied_db)
        except sqlite3.Error as exc:
            raise CorruptedDatabaseError(f"Could not open Firefox LSNG database {db_path.name}: {exc}") from exc

        try:
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "data" not in tables:
                raise UnsupportedFormatError(
                    f"Firefox LSNG database at {db_path.parent.parent.name} is missing 'data' table."
                )
            rows = conn.execute(
                "SELECT key, conversion_type, compression_type, value FROM data ORDER BY key"
            ).fetchall()
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if "locked" in msg or "busy" in msg:
                raise DatabaseLockedError(
                    f"Firefox database is locked ({exc}). Please close Firefox completely and retry."
                ) from exc
            raise CorruptedDatabaseError(f"Error querying Firefox LSNG database: {exc}") from exc
        except sqlite3.DatabaseError as exc:
            raise CorruptedDatabaseError(f"Corrupted Firefox LSNG database: {exc}") from exc
        finally:
            conn.close()

    for key, conv_type, comp_type, val in rows:
        try:
            decoded_val, surrogate_warn = _decode_lsng_row(str(key), int(conv_type), int(comp_type), val)
        except UnsupportedFormatError:
            raise
        except (CorruptedDatabaseError, UnicodeDecodeError, ValueError) as exc:
            undecodable += 1
            diagnostics.append(
                ScanDiagnostic(
                    level="warning",
                    code="undecodable_record",
                    message=f"Could not decode Firefox LSNG record for origin {origin_label}: {exc}",
                    browser_name=browser_name,
                    profile_name=profile_name,
                )
            )
            continue

        if surrogate_warn:
            diagnostics.append(
                ScanDiagnostic(
                    level="warning",
                    code="surrogate_character",
                    message=(
                        f"Firefox LSNG record for origin {origin_label} contained unpaired UTF-16 "
                        "surrogate code units; preserved using surrogatepass."
                    ),
                    browser_name=browser_name,
                    profile_name=profile_name,
                )
            )

        records.append(
            ExtractedRecord(
                origin=origin_label,
                key=str(key),
                value=decoded_val,
                is_related_origin=is_related,
            )
        )

    return records, diagnostics, undecodable


def _scope_to_origin(scope: str) -> str | None:
    """Convert legacy Firefox webappsstore2 scope 'golb.zhbrayham.krelc.:https:443' -> 'https://clerk.mahyarbhz.blog'."""
    parts = scope.rsplit(":", 2)
    if len(parts) != 3:
        return None
    rev_host, scheme, port_str = parts
    if not rev_host.endswith(".") or not port_str.isdigit():
        return None
    host = rev_host[:-1][::-1]
    try:
        return parse_origin(f"{scheme}://{host}:{port_str}").origin
    except Exception:
        return None


class FirefoxLocalStorageExtractor(BaseStorageExtractor):
    """Extracts localStorage from Firefox profiles (LSNG storage/default/*/ls/data.sqlite or webappsstore.sqlite).

    Explicitly reads ONLY localStorage databases ('ls/data.sqlite' and 'webappsstore.sqlite'),
    ignoring IndexedDB ('idb/').
    """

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

        exact_entries: list[ExtractedRecord] = []
        related_entries: list[ExtractedRecord] = []
        discovered_origins: set[str] = set()
        diagnostics: list[ScanDiagnostic] = []
        undecodable_records = 0

        storage_default = storage_path / "storage" / "default"
        lsng_found_any = False

        if storage_default.is_dir():
            target_dirname = target_origin.to_firefox_lsng_dirname()
            for child in sorted(storage_default.iterdir(), key=lambda p: p.name):
                if not child.is_dir():
                    continue
                db_file = child / "ls" / "data.sqlite"
                if not db_file.is_file():
                    continue
                lsng_found_any = True
                parsed_dir = parse_firefox_lsng_dirname(child.name)
                if parsed_dir is None:
                    continue
                origin_str, is_partitioned = parsed_dir
                label = child.name if is_partitioned else origin_str
                discovered_origins.add(label)

                is_exact = (child.name == target_dirname) and (not is_partitioned)
                cand_key = f"{origin_str}/^{child.name.split('^', 1)[1]}" if is_partitioned else origin_str
                is_related = (not is_exact) and include_related_origins and is_related_origin(cand_key, target_origin)

                if not is_exact and not is_related:
                    continue

                recs, diags, bad_count = _read_lsng_db(
                    db_file,
                    label,
                    is_related=is_related,
                    browser_name=browser_name,
                    profile_name=profile_name,
                )
                diagnostics.extend(diags)
                undecodable_records += bad_count
                if is_exact:
                    exact_entries.extend(recs)
                else:
                    related_entries.extend(recs)

        # Fallback to legacy webappsstore.sqlite if LSNG directory had no match
        legacy_db = storage_path / "webappsstore.sqlite"
        if legacy_db.is_file() and (not lsng_found_any or not exact_entries):
            with tempfile.TemporaryDirectory(prefix="rt_fx_legacy_") as tmp:
                copied_db = _copy_sqlite_bundle(legacy_db, pathlib.Path(tmp), browser_name)
                try:
                    conn = sqlite3.connect(copied_db)
                except sqlite3.Error as exc:
                    raise CorruptedDatabaseError(f"Could not open Firefox webappsstore.sqlite: {exc}") from exc
                try:
                    tables = {
                        row[0]
                        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    if "webappsstore2" not in tables:
                        raise UnsupportedFormatError("Firefox webappsstore.sqlite is missing 'webappsstore2' table.")
                    scopes = [
                        row[0] for row in conn.execute("SELECT DISTINCT scope FROM webappsstore2").fetchall()
                    ]
                    target_scope = target_origin.to_firefox_legacy_scope()
                    for scope in scopes:
                        origin_str = _scope_to_origin(str(scope))
                        if origin_str:
                            discovered_origins.add(origin_str)

                    if not exact_entries:
                        rows = conn.execute(
                            "SELECT key, value FROM webappsstore2 WHERE scope = ? ORDER BY key",
                            (target_scope,),
                        ).fetchall()
                        for k, v in rows:
                            exact_entries.append(
                                ExtractedRecord(origin=target_origin.origin, key=str(k), value=str(v))
                            )

                    if include_related_origins:
                        for scope in scopes:
                            if scope == target_scope:
                                continue
                            origin_str = _scope_to_origin(str(scope))
                            if origin_str and is_related_origin(origin_str, target_origin):
                                rows = conn.execute(
                                    "SELECT key, value FROM webappsstore2 WHERE scope = ? ORDER BY key",
                                    (scope,),
                                ).fetchall()
                                for k, v in rows:
                                    related_entries.append(
                                        ExtractedRecord(
                                            origin=origin_str,
                                            key=str(k),
                                            value=str(v),
                                            is_related_origin=True,
                                        )
                                    )
                except sqlite3.OperationalError as exc:
                    msg = str(exc).lower()
                    if "locked" in msg or "busy" in msg:
                        raise DatabaseLockedError(
                            f"Firefox database is locked ({exc}). Please close Firefox completely and retry."
                        ) from exc
                    raise CorruptedDatabaseError(f"Error querying Firefox legacy database: {exc}") from exc
                except sqlite3.DatabaseError as exc:
                    raise CorruptedDatabaseError(f"Corrupted Firefox legacy database: {exc}") from exc
                finally:
                    conn.close()

        exact_entries.sort(key=lambda r: r.key)
        related_entries.sort(key=lambda r: (r.origin, r.key))

        return StorageExtractionResult(
            entries=exact_entries,
            related_entries=related_entries,
            discovered_origins=sorted(discovered_origins),
            diagnostics=diagnostics,
            undecodable_records=undecodable_records,
        )
