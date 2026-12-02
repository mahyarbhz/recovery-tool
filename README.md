# recovery-tool

**recovery-tool** is a cross-platform, 100% offline utility for recovering browser `localStorage` data belonging to an expired or unreachable website domain (default: `https://clerk.mahyarbhz.blog`) and exporting it into a portable JSON backup file for migration to a new website.

> **Current Implementation Status (Phase 4 Complete):**
> - **Implemented & tested**: Core extraction engine (`app/core`, `app/browsers`, `app/storage`), `PySide6` desktop GUI (`app/gui`), CLI mode (`app/main.py --cli`), cross-platform PyInstaller build script (`scripts/build.py`), and `pytest` test suite.
> - **Active browser focus**: Chromium-based browsers (`Google Chrome`, `Brave`, `Microsoft Edge`, `Chromium`). Firefox modules remain modular in `app/browsers/firefox.py` and `app/storage/firefox_localstorage.py` for optional future use.

---

## Why Does Expired Domain Data Still Exist?

Browsers store `localStorage` locally inside each user's browser profile on disk (LevelDB databases in Chromium-based browsers, SQLite databases in Firefox). When a domain expires or goes offline, browsers do **not** automatically delete existing `localStorage` entries. `recovery-tool` reads those local databases in read-only mode without needing the original website or any internet connection.

---

## Supported Browsers & Storage Formats

- **Chromium-based** (`Google Chrome`, `Brave`, `Microsoft Edge`, `Chromium`):
  - Reads `<profile>/Local Storage/leveldb/` (`CURRENT`, `MANIFEST-*`, Snappy-compressed `.ldb`/`.sst`, and `.log` write-ahead logs).
  - Resolves latest-sequence-number-wins so overwritten keys keep their newest value and deleted keys are not resurrected.
  - Decodes `0x00` (UTF-16-LE) and `0x01` (ISO-8859-1) prefixed strings.
- **Mozilla Firefox**:
  - Reads modern LSNG `<profile>/storage/default/<origin>/ls/data.sqlite` (including `-wal`/`-shm` companions, `conversion_type` UTF-16-LE/UTF-8, and `compression_type=1` raw Snappy).
  - Falls back to legacy `<profile>/webappsstore.sqlite` (`webappsstore2`).
  - Explicitly ignores IndexedDB (`idb/`).

---

## Running From Source (Python 3.12+)

### 1. Create a virtual environment and install dependencies

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS (Terminal):**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> Note: If you only want to run the Phase 2 CLI and tests without GUI/packaging tools, only `cramjam`, `psutil`, and `pytest` are required.

### 2. Close your browsers completely

Before scanning, close Google Chrome, Brave, Edge, Chromium, and Firefox completely (check the system tray / Dock) so databases are flushed and unlocked. `recovery-tool` will detect running browsers and refuse to scan locked profiles rather than force-closing anything.

### 3. Launch the Desktop GUI or CLI

Launch the **PySide6 Desktop GUI**:
```bash
python -m app.main
```

Or use **headless CLI mode**:
```bash
# List detected Chromium browser profiles
python -m app.main --list-profiles

# Recover https://clerk.mahyarbhz.blog (default) into website-backup-clerk-mahyarbhz-blog.json
python -m app.main --cli

# Recover a custom origin or output path
python -m app.main --cli --url https://clerk.mahyarbhz.blog --output my-backup.json

# Include related origins (subdomains, http/https, other ports) in a separate preview
python -m app.main --cli --include-related
```

### 4. Run Automated Tests

```bash
pytest -v
```

*(When running over a WSL network UNC path from Windows PowerShell, pass `-p no:cacheprovider` if pytest warns about `.pytest_cache` creation.)*

---

## Compiling Standalone Executables (Windows & macOS)

PyInstaller builds native executables **only for the host operating system it runs on** (build Windows `.exe` on Windows; build macOS `.app`/`.dmg` on macOS). You do **not** need Python installed on end-user machines once packaged.

### Windows (`recovery-tool.exe`)

Run in Windows PowerShell from the repository root with your virtual environment activated:

```powershell
python scripts/build.py
```

The standalone executable will be created at:
```text
dist\recovery-tool.exe
```

### macOS (`recovery-tool.app` and `.dmg`)

Run on macOS to produce a **Universal2** bundle (`arm64` + `x86_64` for both Apple Silicon and Intel Macs) using a `universal2` Python installation (official python.org `macos11.pkg`) and `universal2` native dependencies (`psutil` built with `ARCHFLAGS="-arch x86_64 -arch arm64"`):

```bash
python3 scripts/build.py --dmg --target-arch universal2
```

This creates `dist/recovery-tool.app` and `dist/recovery-tool-macos-universal.dmg`.

### Automated Builds via GitHub Actions

This repository includes [.github/workflows/build.yml](.github/workflows/build.yml) which automatically builds:
- **Windows (x64)**: `recovery-tool.exe`
- **macOS (Universal2 — Apple Silicon + Intel)**: `recovery-tool-macos-universal.dmg` and `recovery-tool-macos-universal-app.zip`

Builds run on pushes to `main`/`master`, pull requests, manual **Actions → Run workflow** triggers, and automatically publish a GitHub Release when you push a version tag (e.g., `git tag v0.2.0 && git push origin v0.2.0`).

> **Code Signing & Notarization:** See [docs/SIGNING.md](docs/SIGNING.md) for Windows Authenticode and macOS Developer ID signing / Apple notarization instructions.

---

## Backup JSON Format & Website Import

`recovery-tool` exports versioned JSON compatible with JavaScript web apps:

```json
{
  "format_version": 1,
  "application": "recovery-tool",
  "source_origin": "https://clerk.mahyarbhz.blog",
  "exported_at": "2026-12-02T10:00:00Z",
  "storage_type": "localStorage",
  "entries": {
    "example_key": "example_value",
    "another_key": "{\"name\":\"Mahyar\"}"
  }
}
```

Example safe import function on the destination website (confirming before overwriting existing keys):

```javascript
async function importBackup(file, { overwriteExisting = false } = {}) {
  const backup = JSON.parse(await file.text());

  if (backup.format_version !== 1) {
    throw new Error("Unsupported backup version");
  }
  if (backup.storage_type !== "localStorage") {
    throw new Error("Unsupported storage type");
  }
  if (!backup.entries || typeof backup.entries !== "object" || Array.isArray(backup.entries)) {
    throw new Error("Invalid backup entries");
  }

  let imported = 0;
  let skipped = 0;
  for (const [key, value] of Object.entries(backup.entries)) {
    if (typeof value !== "string") continue;
    if (!overwriteExisting && localStorage.getItem(key) !== null) {
      skipped++;
      continue;
    }
    localStorage.setItem(key, value);
    imported++;
  }
  return { imported, skipped };
}
```

---

## Using the Desktop Application (Step-by-Step)

1. **Close your browsers completely**: Quit Chrome, Brave, Edge, and Chromium (on Windows check the system tray; on macOS press `Cmd+Q`).
2. **Launch `recovery-tool`**: Double-click `recovery-tool.exe` (Windows) or `recovery-tool.app` (macOS), or run `python -m app.main`.
3. **Enter the original website URL**: Confirm `https://clerk.mahyarbhz.blog` (or enter your target origin). Leave *"Also scan related origins separately"* unchecked unless you also want to inspect `http://`, `www.`, apex domain, or non-default port entries separately.
4. **Select browser profiles**: Review the detected Chromium browsers and profiles, select the ones you want to scan, and click **Scan Selected Profiles**.
5. **Inspect & select recovered entries**: Review keys and values in the Results table. Sensitive tokens/passwords are masked and excluded from export by default. Use **Select All Non-Excluded** or check individual entries.
6. **Export JSON Backup (Default, Read-Only)**: Click **Continue to JSON Export (Read-Only)**, choose a save location (default: `website-backup-clerk-mahyarbhz-blog.json`), and click **Export JSON Backup**.
7. **Import on the new website**: Open the new website's import/restore tool and upload the saved `.json` file.

### Optional: Direct Port to Another Domain

If you want to copy recovered entries directly into another domain inside a closed Chromium browser profile (instead of only exporting JSON):

1. On the Results screen, click **Direct Port to Another Domain...** (or pass `--port-to https://new-domain.example.com` in CLI mode).
2. Ensure the target browser is **completely closed**.
3. Enter the destination website URL, select the target Chromium profile, and choose whether to skip (default) or overwrite existing keys on the destination domain.
4. `recovery-tool` automatically creates a timestamped backup of the target `Local Storage/leveldb` folder (`leveldb.recovery-backup-*`) before appending the ported records and verifying them.

---

## Troubleshooting

- **"Browser is currently running" / Locked database error**: Browsers often keep background processes running after closing the window. On Windows, check Task Manager or the system tray icon for Chrome/Edge/Brave and exit completely. On macOS, use `Cmd+Q` or Activity Monitor.
- **No entries found for `https://clerk.mahyarbhz.blog`**:
  - Verify you selected the right browser profile (e.g., `Profile 1` vs `Default`).
  - Try enabling *"Also scan related origins separately"* in case the app previously ran on `http://`, `www.`, or a different port.
  - If browser site data was previously cleared by the user or a cleaner tool, the LevelDB entries will no longer exist on disk.
- **macOS Gatekeeper / Windows SmartScreen prompt**: Unsigned local builds require right-click → *Open* (macOS) or *More info → Run anyway* (Windows), or signing/notarizing per [docs/SIGNING.md](docs/SIGNING.md).

---

## Security & Privacy Guarantees

- Never modifies, compacts, or deletes source browser files (works strictly on temporary copies).
- Never forces browsers closed.
- Sensitive keys (`password`, `token`, `session`, `jwt`, `api_key`, `__clerk_*`, Bearer/PEM/JWT values) are masked and excluded from export by default.
- Zero network activity, telemetry, or analytics. See [PRIVACY.md](PRIVACY.md).
