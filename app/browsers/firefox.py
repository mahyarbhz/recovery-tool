"""Mozilla Firefox browser adapter and profiles.ini discovery."""

from __future__ import annotations

import configparser
import os
import pathlib
import platform
from typing import Iterable

from app.browsers.base import BaseBrowserAdapter
from app.core.models import BrowserId, BrowserProfile
from app.storage.firefox_localstorage import FirefoxLocalStorageExtractor


class FirefoxAdapter(BaseBrowserAdapter):
    browser_id = BrowserId.FIREFOX
    browser_name = "Mozilla Firefox"
    engine = "firefox"

    def get_extractor(self) -> FirefoxLocalStorageExtractor:
        return FirefoxLocalStorageExtractor()

    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        os_name = system or platform.system()
        if os_name == "Windows":
            app_data = os.environ.get("APPDATA")
            if app_data:
                return [pathlib.Path(app_data) / "Mozilla" / "Firefox"]
            return [pathlib.Path.home() / "AppData" / "Roaming" / "Mozilla" / "Firefox"]
        if os_name == "Darwin":
            return [pathlib.Path.home() / "Library" / "Application Support" / "Firefox"]
        return [pathlib.Path.home() / ".mozilla" / "firefox"]

    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        os_name = system or platform.system()
        if os_name == "Windows":
            return ("firefox.exe",)
        if os_name == "Darwin":
            return ("firefox", "firefox-bin")
        return ("firefox", "firefox-bin")

    @staticmethod
    def _safe_is_dir(path: pathlib.Path) -> bool:
        try:
            return path.is_dir()
        except OSError:
            return False

    @staticmethod
    def _safe_is_file(path: pathlib.Path) -> bool:
        try:
            return path.is_file()
        except OSError:
            return False

    @staticmethod
    def _has_localstorage(profile_dir: pathlib.Path) -> bool:
        return FirefoxAdapter._safe_is_dir(profile_dir / "storage" / "default") or FirefoxAdapter._safe_is_file(
            profile_dir / "webappsstore.sqlite"
        )

    def discover_profiles(
        self,
        custom_roots: Iterable[pathlib.Path] | None = None,
        system: str | None = None,
    ) -> list[BrowserProfile]:
        roots = list(custom_roots) if custom_roots is not None else self.default_user_data_dirs(system)
        profiles: list[BrowserProfile] = []
        seen_paths: set[pathlib.Path] = set()

        for root in roots:
            if not self._safe_is_dir(root):
                continue

            profiles_ini = root / "profiles.ini"
            if self._safe_is_file(profiles_ini):
                parser = configparser.RawConfigParser()
                try:
                    parser.read(profiles_ini, encoding="utf-8")
                except (OSError, configparser.Error):
                    parser = None

                if parser is not None:
                    for section in parser.sections():
                        if not section.startswith("Profile"):
                            continue
                        raw_path = parser.get(section, "Path", fallback="").strip()
                        if not raw_path:
                            continue
                        is_relative = parser.get(section, "IsRelative", fallback="1").strip() == "1"
                        profile_dir = (root / raw_path) if is_relative else pathlib.Path(raw_path)
                        if not self._safe_is_dir(profile_dir):
                            continue
                        try:
                            resolved = profile_dir.resolve()
                        except OSError:
                            resolved = profile_dir
                        if resolved in seen_paths:
                            continue
                        seen_paths.add(resolved)
                        name = parser.get(section, "Name", fallback=profile_dir.name).strip() or profile_dir.name
                        profiles.append(
                            BrowserProfile(
                                browser_id=self.browser_id,
                                browser_name=self.browser_name,
                                profile_id=profile_dir.name,
                                display_name=name,
                                profile_path=profile_dir,
                                storage_path=profile_dir if self._has_localstorage(profile_dir) else None,
                                engine=self.engine,
                            )
                        )

            # Fallback scan for Profiles/ or direct profile subdirectories if profiles.ini is missing/incomplete
            scan_roots = [root / "Profiles"] if self._safe_is_dir(root / "Profiles") else [root]
            for scan_root in scan_roots:
                try:
                    children = sorted(scan_root.iterdir(), key=lambda c: c.name)
                except OSError:
                    continue
                for child in children:
                    if not self._safe_is_dir(child):
                        continue
                    try:
                        resolved = child.resolve()
                    except OSError:
                        resolved = child
                    if resolved in seen_paths:
                        continue
                    if not (
                        self._has_localstorage(child)
                        or self._safe_is_file(child / "prefs.js")
                        or ".default" in child.name
                    ):
                        continue
                    seen_paths.add(resolved)
                    profiles.append(
                        BrowserProfile(
                            browser_id=self.browser_id,
                            browser_name=self.browser_name,
                            profile_id=child.name,
                            display_name=child.name,
                            profile_path=child,
                            storage_path=child if self._has_localstorage(child) else None,
                            engine=self.engine,
                        )
                    )

        return profiles
