"""Typed exceptions for recovery-tool."""

from __future__ import annotations


class RecoveryToolError(Exception):
    """Base exception for all recovery-tool errors."""


class InvalidUrlError(RecoveryToolError):
    """Raised when a user-supplied URL or origin cannot be parsed cleanly."""


class BrowserRunningError(RecoveryToolError):
    """Raised when a target browser is currently running and must be closed."""

    def __init__(self, browser_name: str, process_names: list[str] | None = None) -> None:
        self.browser_name = browser_name
        self.process_names = process_names or []
        super().__init__(
            f"{browser_name} appears to be running. Please close {browser_name} completely and retry."
        )


class DatabaseLockedError(RecoveryToolError):
    """Raised when browser storage files are locked by another process."""


class CorruptedDatabaseError(RecoveryToolError):
    """Raised when browser storage files are corrupted or unreadable."""


class UnsupportedFormatError(RecoveryToolError):
    """Raised when a browser storage version or compression format is unsupported."""


class ExportError(RecoveryToolError):
    """Raised when validating or writing a JSON backup fails."""
