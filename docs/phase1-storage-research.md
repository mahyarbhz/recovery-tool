# Phase 1: Browser LocalStorage Format Research & Technical Validation

## 1. Summary of Investigated Storage Formats

### 1.1 Chromium-based Browsers (Chrome, Edge, Brave, Chromium)
- **Profile discovery**: `<User Data>/Local State` JSON (`profile.info_cache`) maps directory names (`Default`, `Profile 1`, etc.) to human-readable profile names (`name`).
- **Database location**: `<profile>/Local Storage/leveldb/`
- **LevelDB physical layout**:
  - `CURRENT` points to the active `MANIFEST-XXXXXX` file.
  - `MANIFEST-XXXXXX` tracks active `.ldb`/`.sst` SSTable file numbers (`NewFile` / `DeletedFile`) and `LogNumber` / `PrevLogNumber`.
  - `.ldb` / `.sst` files store sorted prefix-compressed blocks (often Snappy-compressed, trailer compression byte `0x01`) with 8-byte little-endian internal key suffixes `(seq << 8) | value_type` (`0` = Deleted, `1` = Live).
  - `.log` files store 32 KiB framed `WriteBatch` records (`Full=1`, `First=2`, `Middle=3`, `Last=4`) with sequence numbers and `KeyState` tags.
- **LocalStorage logical key/value encoding** (empirically verified against local Google Chrome and Microsoft Edge):
  - `VERSION` -> `b"1"`
  - `META:<storage_key>` -> protobuf (`field 1` varint FILETIME timestamp, `field 2` varint byte size)
  - `METAACCESS:<storage_key>` -> protobuf (`field 1` varint FILETIME timestamp)
  - `_<storage_key>\x00<prefixed_script_key>` -> `<prefixed_value>`
  - **String encoding prefix byte**:
    - `0x00` = UTF-16-LE (`utf-16-le`)
    - `0x01` = 8-bit Latin-1 (`iso-8859-1`)
    - Empty string `""` is serialized as `b"\x01"` (prefix byte + 0 payload bytes).
  - **Partitioned third-party StorageKeys**:
    - First-party origin: `https://clerk.mahyarbhz.blog` (or `http://127.0.0.1:57429`)
    - Cross-site iframe partitioned: `http://localhost:<port>/^0http://127.0.0.1` (`^0` / `^1` / `^3` delimiters after trailing `/`).

### 1.2 Firefox (LSNG & Legacy)
- **Profile discovery**: `profiles.ini` (`IsRelative`, `Path`, `Name`) under `%APPDATA%\Mozilla\Firefox` (Windows) or `~/Library/Application Support/Firefox` (macOS).
- **Modern LSNG (`storage/default/<encoded_origin>/ls/data.sqlite`)**:
  - Directory encoding replaces `://` with `+++` and port `:` with `+` (e.g., `https+++clerk.mahyarbhz.blog`, `https+++clerk.mahyarbhz.blog+8443`).
  - Partitioned storage appends `^partitionKey=...`.
  - Uses SQLite WAL mode (`data.sqlite`, `data.sqlite-wal`, `data.sqlite-shm`); temporary copies MUST include `-wal` and `-shm`.
  - `data` table columns: `key`, `utf16_length`, `conversion_type` (`0` = UTF-16-LE, `1` = UTF-8), `compression_type` (`0` = uncompressed, `1` = raw Snappy without framing headers), `last_access_time`, `value`.
- **Legacy fallback (`webappsstore.sqlite`)**:
  - Table `webappsstore2(scope, key, value, ...)` where `scope` uses reversed domain + trailing dot + scheme + effective port (e.g. `golb.zhbrayham.krelc.:https:443`).

## 2. Library Selection & Crucial Pitfall Discovered

- **`plyvel`**: Rejected — requires native C++ LevelDB compilation, fragile on Windows/macOS Python 3.12+.
- **`ccl_chromium_reader`**: Tested (`0.4.0` from GitHub). Found two critical issues for recovery use:
  1. Not published on PyPI (requires GitHub git clone + `ccl_simplesnappy` from GitHub).
  2. Forensic design yields **historical** live records (`iter_records_for_storage_key` returned both old `v1` and overwritten `v2`, and resurrected a key that was later deleted at a higher sequence number).
- **Chosen approach**: Self-contained pure-Python LevelDB + Chromium LocalStorage reader + Firefox SQLite reader backed by **`cramjam`** (PyPI prebuilt Rust-backed Snappy wheels for Windows x64 and macOS Intel/Apple Silicon).
  - Uses `CURRENT`/`MANIFEST` active file tracking + **latest-sequence-number-wins** per raw key (respecting `Deleted` tombstones).
  - Operates strictly on temporary copies (`LOCK` excluded) so source browser databases are never touched or modified.

## 3. Technical Risks & Limitations Identified

1. **Live Firefox binary not present in test environment**: Firefox LSNG and legacy extractors were validated against schema-accurate synthetic SQLite databases (including WAL and raw Snappy via `cramjam.snappy`), not yet against a locally installed Firefox executable. Compatibility should be explicitly noted as fixture-verified until tested on real Firefox profiles.
2. **Brave & Chromium binaries not installed in test environment**: Same Chromium `Local Storage/leveldb` engine as Chrome and Edge, but only Chrome and Edge were executed live in Phase 1.
3. **Browser lock / active writes**: While a browser is running, `LOCK` is held and recent writes may sit in memory or uncheckpointed WAL/`.log` buffers. Detecting running browser processes and instructing the user to close the browser before scanning is mandatory.
4. **Unpaired UTF-16 surrogates**: JavaScript `localStorage` permits lone surrogates (`\uD800`). Strict UTF-16-LE decoding raises `UnicodeDecodeError`; Phase 2 must handle or explicitly report undecodable records without silently dropping them.
5. **Snappy / LevelDB future changes**: If a future browser introduces a non-Snappy LevelDB block compression byte (e.g., Zstd) or Chromium migrates LocalStorage from LevelDB to SQLite, the parser must fail loudly with an explicit unsupported-format error rather than returning partial data.
