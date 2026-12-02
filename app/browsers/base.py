"""Base classes for browser detection and profile discovery."""

from __future__ import annotations

import abc
import pathlib
import platform
from typing import Iterable

from app.browsers.process_check import find_running_processes
from app.core.models import BrowserId, BrowserProfile
from app.storage.base import BaseStorageExtractor


class BaseBrowserAdapter(abc.ABC):
    """Abstract browser adapter encapsulating OS paths, process names, and profile discovery."""

    browser_id: BrowserId
    browser_name: str
    engine: str

    @abc.abstractmethod
    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        """Return candidate user-data / profile-root directories for the given OS."""

    @abc.abstractmethod
    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        """Return executable/process names indicating this browser is running."""

    @abc.abstractmethod
    def discover_profiles(
        self,
        custom_roots: Iterable[pathlib.Path] | None = None,
        system: str | None = None,
    ) -> list[BrowserProfile]:
        """Locate all profiles on disk for this browser."""

    @abc.abstractmethod
    def get_extractor(self) -> BaseStorageExtractor:
        """Return the storage extractor for this browser's localStorage format."""

    def running_processes(self, system: str | None = None) -> list[str]:
        """Return matching running process names for this browser."""
        os_name = system or platform.system()
        return find_running_processes(self.process_names(os_name))
