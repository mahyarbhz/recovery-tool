# Privacy Policy — recovery-tool

`recovery-tool` operates **100% offline** on your local computer.

- **No network requests**: No analytics, no telemetry, no automatic uploads, no cloud storage, and no DNS lookups.
- **Read-only browser access**: Browser profile files are never modified, compacted, deleted, or repaired. Extraction runs on temporary copies in your local OS temp folder that are deleted immediately after scanning.
- **No execution of recovered data**: LocalStorage keys and values are treated strictly as inert UTF-8/UTF-16 text strings and are never evaluated as JavaScript or HTML.
- **No sensitive logging**: Diagnostic logs only record technical metadata (browser name, profile name, target origin, entry counts, and error codes). Recovered keys and values are never written to logs.
- **Sensitive entry protection**: Known authentication tokens, passwords, session IDs, and JWT-shaped values are flagged, masked in previews, and excluded from JSON export by default.

Keep your exported JSON backup file safe, as it may still contain personal application data.
