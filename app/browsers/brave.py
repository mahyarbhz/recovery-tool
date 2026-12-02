"""Brave Browser adapter."""

from __future__ import annotations

import os
import pathlib
import platform

from app.browsers.chromium import ChromiumBrowserAdapter
from app.core.models import BrowserId


class BraveAdapter(ChromiumBrowserAdapter):
    browser_id = BrowserId.BRAVE
    browser_name = "Brave"

    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        os_name = system or platform.system()
        if os_name == "Windows":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                return [pathlib.Path(local_app_data) / "BraveSoftware" / "Brave-Browser" / "User Data"]
            return [pathlib.Path.home() / "AppData" / "Local" / "BraveSoftware" / "Brave-Browser" / "User Data"]
        if os_name == "Darwin":
            return [pathlib.Path.home() / "Library" / "Application Support" / "BraveSoftware" / "Brave-Browser"]
        return [pathlib.Path.home() / ".config" / "BraveSoftware" / "Brave-Browser"]

    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        os_name = system or platform.system()
        if os_name == "Windows":
            return ("brave.exe",)
        if os_name == "Darwin":
            return ("Brave Browser", "Brave Browser Helper")
        return ("brave", "brave-browser")
