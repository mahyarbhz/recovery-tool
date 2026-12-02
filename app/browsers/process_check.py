"""Cross-platform running-browser detection using psutil (read-only, never terminates processes)."""

from __future__ import annotations

from typing import Iterable

import psutil


def find_running_processes(target_names: Iterable[str]) -> list[str]:
    """Return sorted list of matching running process names (case-insensitive)."""
    targets = {name.lower() for name in target_names if name}
    if not targets:
        return []

    found: set[str] = set()
    for proc in psutil.process_iter(attrs=["name"]):
        try:
            name = proc.info.get("name")
            if name and name.lower() in targets:
                found.add(name)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return sorted(found)
