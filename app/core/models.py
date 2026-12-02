"""Data models for browser discovery, localStorage extraction, and JSON export."""

from __future__ import annotations

import dataclasses
import enum
import pathlib
from typing import Any


class BrowserId(str, enum.Enum):
    CHROME = "chrome"
    BRAVE = "brave"
    EDGE = "edge"
    CHROMIUM = "chromium"
    FIREFOX = "firefox"


@dataclasses.dataclass(frozen=True)
class BrowserProfile:
    """Represents a single browser profile directory on disk."""

    browser_id: BrowserId
    browser_name: str
    profile_id: str
    display_name: str
    profile_path: pathlib.Path
    storage_path: pathlib.Path | None
    engine: str  # "chromium" or "firefox"


@dataclasses.dataclass
class LocalStorageEntry:
    """A single recovered localStorage key/value pair."""

    key: str
    value: str
    origin: str
    browser_id: BrowserId
    browser_name: str
    profile_name: str
    is_sensitive: bool = False
    excluded_by_default: bool = False
    sensitivity_reason: str | None = None
    selected: bool = True
    is_related_origin: bool = False

    @property
    def size_bytes(self) -> int:
        """Estimated UTF-8 byte size of key + value."""
        return len(self.key.encode("utf-8", errors="surrogatepass")) + len(
            self.value.encode("utf-8", errors="surrogatepass")
        )


@dataclasses.dataclass(frozen=True)
class ScanDiagnostic:
    """Non-sensitive diagnostic warning or error encountered while scanning."""

    level: str  # "warning" or "error"
    code: str   # e.g., "browser_running", "locked", "corrupted_block", "unsupported_format"
    message: str
    browser_name: str = ""
    profile_name: str = ""


@dataclasses.dataclass
class ProfileScanResult:
    """Extraction results for a single browser profile."""

    profile: BrowserProfile
    target_origin: str
    entries: list[LocalStorageEntry] = dataclasses.field(default_factory=list)
    related_entries: list[LocalStorageEntry] = dataclasses.field(default_factory=list)
    discovered_origins: list[str] = dataclasses.field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = dataclasses.field(default_factory=list)
    undecodable_records: int = 0
    success: bool = True

    @property
    def total_size_bytes(self) -> int:
        return sum(e.size_bytes for e in self.entries)


@dataclasses.dataclass
class ScanReport:
    """Aggregated scan result across all selected profiles."""

    target_origin: str
    profile_results: list[ProfileScanResult] = dataclasses.field(default_factory=list)

    @property
    def all_entries(self) -> list[LocalStorageEntry]:
        items: list[LocalStorageEntry] = []
        for res in self.profile_results:
            items.extend(res.entries)
        return items

    @property
    def all_related_entries(self) -> list[LocalStorageEntry]:
        items: list[LocalStorageEntry] = []
        for res in self.profile_results:
            items.extend(res.related_entries)
        return items

    @property
    def all_diagnostics(self) -> list[ScanDiagnostic]:
        diags: list[ScanDiagnostic] = []
        for res in self.profile_results:
            diags.extend(res.diagnostics)
        return diags

    @property
    def total_entries_count(self) -> int:
        return sum(len(r.entries) for r in self.profile_results)

    @property
    def total_size_bytes(self) -> int:
        return sum(r.total_size_bytes for r in self.profile_results)

    @property
    def has_errors(self) -> bool:
        return any(not r.success or any(d.level == "error" for d in r.diagnostics) for r in self.profile_results)


@dataclasses.dataclass(frozen=True)
class BackupMetadata:
    """Summary of an exported JSON backup file."""

    output_path: pathlib.Path
    source_origin: str
    exported_count: int
    skipped_excluded_count: int
    total_size_bytes: int
    exported_at: str
    payload: dict[str, Any]
