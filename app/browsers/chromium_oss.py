"""Open-source Chromium browser adapter."""

from __future__ import annotations

import os
import pathlib
import platform

from app.browsers.chromium import ChromiumBrowserAdapter
from app.core.models import BrowserId


class ChromiumOssAdapter(ChromiumBrowserAdapter):
    browser_id = BrowserId.CHROMIUM
    browser_name = "Chromium"

    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        os_name = system or platform.system()
        if os_name == "Windows":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                return [pathlib.Path(local_app_data) / "Chromium" / "User Data"]
            return [pathlib.Path.home() / "AppData" / "Local" / "Chromium" / "User Data"]
        if os_name == "Darwin":
            return [pathlib.Path.home() / "Library" / "Application Support" / "Chromium"]
        return [pathlib.Path.home() / ".config" / "chromium"]

    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        os_name = system or platform.system()
        if os_name == "Windows":
            return ("chromium.exe", "chrome.exe")
        if os_name == "Darwin":
            return ("Chromium", "Chromium Helper")
        return ("chromium", "chromium-browser")
