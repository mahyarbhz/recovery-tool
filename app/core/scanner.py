"""Orchestration of browser discovery, running-process checks, and localStorage scanning."""

from __future__ import annotations

import logging
import pathlib
import threading
from typing import Callable, Iterable, Sequence

from app.browsers.base import BaseBrowserAdapter
from app.browsers.brave import BraveAdapter
from app.browsers.chrome import ChromeAdapter
from app.browsers.chromium_oss import ChromiumOssAdapter
from app.browsers.edge import EdgeAdapter
from app.browsers.firefox import FirefoxAdapter
from app.core.exceptions import (
    BrowserRunningError,
    CorruptedDatabaseError,
    DatabaseLockedError,
    UnsupportedFormatError,
)
from app.core.models import (
    BrowserId,
    BrowserProfile,
    LocalStorageEntry,
    ProfileScanResult,
    ScanDiagnostic,
    ScanReport,
)
from app.core.security import SensitivityPolicy
from app.core.url_parser import parse_origin
from app.storage.base import ExtractedRecord

log = logging.getLogger("recovery_tool.scanner")

ProgressCallback = Callable[[int, int, BrowserProfile, int], None]


def chromium_browser_adapters() -> list[BaseBrowserAdapter]:
    """Return Chromium-based browser adapters in standard display order."""
    return [
        ChromeAdapter(),
        BraveAdapter(),
        EdgeAdapter(),
        ChromiumOssAdapter(),
    ]


def default_browser_adapters(*, include_firefox: bool = False) -> list[BaseBrowserAdapter]:
    """Return active browser adapters (Chromium-based by default; Firefox optional)."""
    adapters = chromium_browser_adapters()
    if include_firefox:
        adapters.append(FirefoxAdapter())
    return adapters


class RecoveryScanner:
    """Coordinates read-only browser profile discovery and localStorage extraction."""

    def __init__(
        self,
        adapters: Sequence[BaseBrowserAdapter] | None = None,
        sensitivity_policy: SensitivityPolicy | None = None,
    ) -> None:
        adapter_list = list(adapters) if adapters is not None else default_browser_adapters()
        self._adapters: dict[BrowserId, BaseBrowserAdapter] = {
            a.browser_id: a for a in adapter_list
        }
        self._policy = sensitivity_policy or SensitivityPolicy()

    @property
    def adapters(self) -> list[BaseBrowserAdapter]:
        return list(self._adapters.values())

    def discover_profiles(
        self,
        custom_roots: dict[BrowserId, Iterable[pathlib.Path]] | None = None,
    ) -> list[BrowserProfile]:
        """Discover all profiles across supported browsers without reading storage contents."""
        discovered: list[BrowserProfile] = []
        for browser_id, adapter in self._adapters.items():
            roots = custom_roots.get(browser_id) if custom_roots else None
            profiles = adapter.discover_profiles(custom_roots=roots)
            log.info("Discovered %d profile(s) for %s", len(profiles), adapter.browser_name)
            discovered.extend(profiles)
        return discovered

    def check_running_browsers(
        self,
        profiles: Sequence[BrowserProfile],
    ) -> dict[BrowserId, list[str]]:
        """Return map of BrowserId -> running process names for browsers in profiles."""
        running: dict[BrowserId, list[str]] = {}
        checked: set[BrowserId] = set()
        for profile in profiles:
            if profile.browser_id in checked:
                continue
            checked.add(profile.browser_id)
            adapter = self._adapters.get(profile.browser_id)
            if adapter is None:
                continue
            procs = adapter.running_processes()
            if procs:
                running[profile.browser_id] = procs
        return running

    def _to_entry(self, record: ExtractedRecord, profile: BrowserProfile) -> LocalStorageEntry:
        is_sensitive, reason = self._policy.classify(record.key, record.value)
        return LocalStorageEntry(
            key=record.key,
            value=record.value,
            origin=record.origin,
            browser_id=profile.browser_id,
            browser_name=profile.browser_name,
            profile_name=profile.display_name,
            is_sensitive=is_sensitive,
            excluded_by_default=is_sensitive,
            sensitivity_reason=reason,
            selected=not is_sensitive,
            is_related_origin=record.is_related_origin,
        )

    def scan_profiles(
        self,
        target_url: str,
        profiles: Sequence[BrowserProfile],
        *,
        include_related_origins: bool = False,
        check_running_browsers: bool = True,
        progress_callback: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ScanReport:
        """Scan selected browser profiles for target_url localStorage entries.

        Does not perform network requests or modify source browser files.
        """
        parsed_origin = parse_origin(target_url)
        report = ScanReport(target_origin=parsed_origin.origin)
        total = len(profiles)
        running_map = self.check_running_browsers(profiles) if check_running_browsers else {}
        found_total = 0

        for idx, profile in enumerate(profiles, start=1):
            if cancel_event is not None and cancel_event.is_set():
                log.info("Scan cancelled by user after %d/%d profile(s).", idx - 1, total)
                break
            if progress_callback:
                progress_callback(idx - 1, total, profile, found_total)
            adapter = self._adapters.get(profile.browser_id)
            if adapter is None:
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=False,
                    diagnostics=[
                        ScanDiagnostic(
                            level="error",
                            code="unsupported_browser",
                            message=f"No adapter registered for {profile.browser_name}.",
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
                report.profile_results.append(res)
                if progress_callback:
                    progress_callback(idx, total, profile, found_total)
                continue

            if profile.browser_id in running_map:
                procs = ", ".join(running_map[profile.browser_id])
                log.warning(
                    "Skipping %s (%s): browser is running (%s)",
                    profile.browser_name,
                    profile.display_name,
                    procs,
                )
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=False,
                    diagnostics=[
                        ScanDiagnostic(
                            level="error",
                            code="browser_running",
                            message=(
                                f"{profile.browser_name} is currently running ({procs}). "
                                f"Please close {profile.browser_name} completely and retry."
                            ),
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
                report.profile_results.append(res)
                if progress_callback:
                    progress_callback(idx, total, profile, found_total)
                continue

            if profile.storage_path is None or not profile.storage_path.exists():
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=True,
                    diagnostics=[
                        ScanDiagnostic(
                            level="warning",
                            code="missing_storage",
                            message=f"No localStorage database found in profile '{profile.display_name}'.",
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
                report.profile_results.append(res)
                if progress_callback:
                    progress_callback(idx, total, profile, found_total)
                continue

            extractor = adapter.get_extractor()
            try:
                raw_res = extractor.extract(
                    profile.storage_path,
                    parsed_origin,
                    browser_name=profile.browser_name,
                    profile_name=profile.display_name,
                    include_related_origins=include_related_origins,
                )
            except DatabaseLockedError as exc:
                log.warning("Database locked for %s (%s)", profile.browser_name, profile.display_name)
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=False,
                    diagnostics=[
                        ScanDiagnostic(
                            level="error",
                            code="database_locked",
                            message=str(exc),
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
            except UnsupportedFormatError as exc:
                log.error("Unsupported storage format for %s (%s): %s", profile.browser_name, profile.display_name, exc)
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=False,
                    diagnostics=[
                        ScanDiagnostic(
                            level="error",
                            code="unsupported_format",
                            message=str(exc),
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
            except CorruptedDatabaseError as exc:
                log.error("Corrupted database for %s (%s): %s", profile.browser_name, profile.display_name, exc)
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    success=False,
                    diagnostics=[
                        ScanDiagnostic(
                            level="error",
                            code="corrupted_database",
                            message=str(exc),
                            browser_name=profile.browser_name,
                            profile_name=profile.display_name,
                        )
                    ],
                )
            else:
                entries = [self._to_entry(r, profile) for r in raw_res.entries]
                related = [self._to_entry(r, profile) for r in raw_res.related_entries]
                found_total += len(entries)
                log.info(
                    "Scanned %s (%s) for %s: %d exact record(s), %d related, %d warning(s)",
                    profile.browser_name,
                    profile.display_name,
                    parsed_origin.origin,
                    len(entries),
                    len(related),
                    len(raw_res.diagnostics),
                )
                res = ProfileScanResult(
                    profile=profile,
                    target_origin=parsed_origin.origin,
                    entries=entries,
                    related_entries=related,
                    discovered_origins=raw_res.discovered_origins,
                    diagnostics=raw_res.diagnostics,
                    undecodable_records=raw_res.undecodable_records,
                    success=True,
                )

            report.profile_results.append(res)
            if progress_callback:
                progress_callback(idx, total, profile, found_total)

        return report

    def port_entries(
        self,
        entries: Sequence[LocalStorageEntry],
        target_url: str,
        target_profile: BrowserProfile,
        *,
        overwrite_existing: bool = False,
        include_excluded: bool = False,
        check_running_browsers: bool = True,
    ):
        """Opt-in direct port of selected entries into a closed Chromium profile."""
        from app.storage.chromium_writer import port_entries_to_chromium_profile

        if check_running_browsers:
            adapter = self._adapters.get(target_profile.browser_id)
            if adapter is not None:
                running = adapter.running_processes()
                if running:
                    raise BrowserRunningError(target_profile.browser_name, running)

        return port_entries_to_chromium_profile(
            entries,
            target_url,
            target_profile,
            overwrite_existing=overwrite_existing,
            include_excluded=include_excluded,
        )
