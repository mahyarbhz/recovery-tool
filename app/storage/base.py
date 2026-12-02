"""Storage extraction base classes and read-only temporary copy helpers."""

from __future__ import annotations

import abc
import dataclasses
import errno
import pathlib
import shutil
from typing import Iterable

from app.core.exceptions import DatabaseLockedError
from app.core.models import ScanDiagnostic
from app.core.url_parser import ParsedOrigin


@dataclasses.dataclass(frozen=True)
class ExtractedRecord:
    """Raw decoded localStorage item tagged with its exact origin."""

    origin: str
    key: str
    value: str
    is_related_origin: bool = False


@dataclasses.dataclass
class StorageExtractionResult:
    """Result returned by a storage extractor for one browser profile."""

    entries: list[ExtractedRecord] = dataclasses.field(default_factory=list)
    related_entries: list[ExtractedRecord] = dataclasses.field(default_factory=list)
    discovered_origins: list[str] = dataclasses.field(default_factory=list)
    diagnostics: list[ScanDiagnostic] = dataclasses.field(default_factory=list)
    undecodable_records: int = 0


def copy_files_readonly(
    files: Iterable[pathlib.Path],
    dest_dir: pathlib.Path,
    *,
    browser_name: str,
) -> list[pathlib.Path]:
    """Copy source files into dest_dir without modifying source files.

    Raises DatabaseLockedError if any source file is locked by another process.
    """
    copied: list[pathlib.Path] = []
    for src in files:
        if not src.is_file():
            continue
        dst = dest_dir / src.name
        try:
            shutil.copy2(src, dst)
        except PermissionError as exc:
            raise DatabaseLockedError(
                f"Cannot read {browser_name} storage file ({src.name}) because it is locked. "
                f"Please close {browser_name} completely and retry."
            ) from exc
        except OSError as exc:
            win_err = getattr(exc, "winerror", None)
            if exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY) or win_err in (5, 32, 33):
                raise DatabaseLockedError(
                    f"Cannot read {browser_name} storage file ({src.name}) because it is locked. "
                    f"Please close {browser_name} completely and retry."
                ) from exc
            raise
        copied.append(dst)
    return copied


class BaseStorageExtractor(abc.ABC):
    """Abstract interface for browser-specific localStorage extractors."""

    @abc.abstractmethod
    def extract(
        self,
        storage_path: pathlib.Path,
        target_origin: ParsedOrigin,
        *,
        browser_name: str,
        profile_name: str,
        include_related_origins: bool = False,
    ) -> StorageExtractionResult:
        """Extract localStorage entries for target_origin without modifying source files."""
