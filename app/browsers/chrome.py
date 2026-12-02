"""Google Chrome browser adapter."""

from __future__ import annotations

import os
import pathlib
import platform

from app.browsers.chromium import ChromiumBrowserAdapter
from app.core.models import BrowserId


class ChromeAdapter(ChromiumBrowserAdapter):
    browser_id = BrowserId.CHROME
    browser_name = "Google Chrome"

    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        os_name = system or platform.system()
        if os_name == "Windows":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                return [pathlib.Path(local_app_data) / "Google" / "Chrome" / "User Data"]
            return [pathlib.Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data"]
        if os_name == "Darwin":
            return [pathlib.Path.home() / "Library" / "Application Support" / "Google" / "Chrome"]
        return [pathlib.Path.home() / ".config" / "google-chrome"]

    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        os_name = system or platform.system()
        if os_name == "Windows":
            return ("chrome.exe",)
        if os_name == "Darwin":
            return ("Google Chrome", "Google Chrome Helper")
        return ("chrome", "google-chrome")
