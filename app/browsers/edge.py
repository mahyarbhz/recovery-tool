"""Microsoft Edge browser adapter."""

from __future__ import annotations

import os
import pathlib
import platform

from app.browsers.chromium import ChromiumBrowserAdapter
from app.core.models import BrowserId


class EdgeAdapter(ChromiumBrowserAdapter):
    browser_id = BrowserId.EDGE
    browser_name = "Microsoft Edge"

    def default_user_data_dirs(self, system: str | None = None) -> list[pathlib.Path]:
        os_name = system or platform.system()
        if os_name == "Windows":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                return [pathlib.Path(local_app_data) / "Microsoft" / "Edge" / "User Data"]
            return [pathlib.Path.home() / "AppData" / "Local" / "Microsoft" / "Edge" / "User Data"]
        if os_name == "Darwin":
            return [pathlib.Path.home() / "Library" / "Application Support" / "Microsoft Edge"]
        return [pathlib.Path.home() / ".config" / "microsoft-edge"]

    def process_names(self, system: str | None = None) -> tuple[str, ...]:
        os_name = system or platform.system()
        if os_name == "Windows":
            return ("msedge.exe",)
        if os_name == "Darwin":
            return ("Microsoft Edge", "Microsoft Edge Helper")
        return ("msedge", "microsoft-edge")
