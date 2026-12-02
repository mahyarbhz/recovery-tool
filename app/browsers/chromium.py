"""Shared Chromium-family browser profile discovery."""

from __future__ import annotations

import json
import logging
import pathlib
from typing import Iterable

from app.browsers.base import BaseBrowserAdapter
from app.core.models import BrowserProfile
from app.storage.chromium_localstorage import ChromiumLocalStorageExtractor

log = logging.getLogger("recovery_tool.browsers.chromium")


def _safe_is_dir(path: pathlib.Path) -> bool:
    try:
        return path.is_dir()
    except OSError as exc:
        log.warning("Cannot access directory %s: %s", path, exc)
        return False


def _safe_is_file(path: pathlib.Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_iterdir(path: pathlib.Path) -> list[pathlib.Path]:
    try:
        return sorted(path.iterdir(), key=lambda c: c.name)
    except OSError as exc:
        log.warning("Cannot list directory %s: %s", path, exc)
        return []


class ChromiumBrowserAdapter(BaseBrowserAdapter):
    """Base adapter for Chromium-based browsers (Chrome, Brave, Edge, Chromium)."""

    engine = "chromium"

    def get_extractor(self) -> ChromiumLocalStorageExtractor:
        return ChromiumLocalStorageExtractor()

    @staticmethod
    def _load_info_cache(user_data_dir: pathlib.Path) -> dict[str, dict]:
        local_state = user_data_dir / "Local State"
        if not local_state.is_file():
            return {}
        try:
            data = json.loads(local_state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        info = data.get("profile", {}).get("info_cache", {})
        return info if isinstance(info, dict) else {}

    def discover_profiles(
        self,
        custom_roots: Iterable[pathlib.Path] | None = None,
        system: str | None = None,
    ) -> list[BrowserProfile]:
        roots = list(custom_roots) if custom_roots is not None else self.default_user_data_dirs(system)
        profiles: list[BrowserProfile] = []
        seen_paths: set[pathlib.Path] = set()

        for root in roots:
            if not _safe_is_dir(root):
                continue

            info_cache = self._load_info_cache(root)
            candidate_dirs: dict[str, pathlib.Path] = {}

            for dir_name in info_cache:
                p = root / dir_name
                if _safe_is_dir(p):
                    candidate_dirs[dir_name] = p

            for child in _safe_iterdir(root):
                if not _safe_is_dir(child) or child.name in candidate_dirs:
                    continue
                is_profile_dir = (
                    child.name == "Default"
                    or child.name.startswith("Profile ")
                    or _safe_is_dir(child / "Local Storage" / "leveldb")
                    or _safe_is_file(child / "Preferences")
                )
                if is_profile_dir:
                    candidate_dirs[child.name] = child

            for dir_name, profile_dir in sorted(candidate_dirs.items(), key=lambda kv: kv[0]):
                try:
                    resolved = profile_dir.resolve()
                except OSError:
                    resolved = profile_dir
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)

                meta = info_cache.get(dir_name, {})
                display_name = meta.get("name") if isinstance(meta, dict) else None
                if not isinstance(display_name, str) or not display_name.strip():
                    display_name = dir_name

                ls_dir = profile_dir / "Local Storage" / "leveldb"
                profiles.append(
                    BrowserProfile(
                        browser_id=self.browser_id,
                        browser_name=self.browser_name,
                        profile_id=dir_name,
                        display_name=display_name.strip(),
                        profile_path=profile_dir,
                        storage_path=ls_dir if _safe_is_dir(ls_dir) else None,
                        engine=self.engine,
                    )
                )

        return profiles
