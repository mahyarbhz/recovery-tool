"""Tests for cross-platform PyInstaller build command generation."""

from __future__ import annotations

import pathlib

from scripts.build import build_pyinstaller_command


def test_build_command_windows(tmp_path: pathlib.Path):
    cmd = build_pyinstaller_command(
        system="Windows",
        dist_dir=tmp_path / "dist",
        work_dir=tmp_path / "work",
        spec_dir=tmp_path / "spec",
    )
    assert "--onefile" in cmd
    assert "--windowed" in cmd
    assert "--collect-all" in cmd
    assert "cramjam" in cmd
    assert "recovery-tool" in cmd


def test_build_command_macos(tmp_path: pathlib.Path):
    cmd = build_pyinstaller_command(
        system="Darwin",
        dist_dir=tmp_path / "dist",
        work_dir=tmp_path / "work",
        spec_dir=tmp_path / "spec",
        target_arch="universal2",
    )
    assert "--onefile" not in cmd
    assert "--windowed" in cmd
    assert "--osx-bundle-identifier" in cmd
    assert "--target-arch" in cmd
    assert "universal2" in cmd
