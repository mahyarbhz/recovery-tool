"""Cross-platform PyInstaller build script for recovery-tool.

Run on Windows to produce:
  dist/recovery-tool.exe

Run on macOS to produce:
  dist/recovery-tool.app
  dist/recovery-tool-macos.dmg (with --dmg)
"""

from __future__ import annotations

import argparse
import pathlib
import platform
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_NAME = "recovery-tool"
ENTRYPOINT = ROOT / "app" / "main.py"

# Unused Qt modules to exclude so bundles stay fast and lightweight
EXCLUDED_QT_MODULES = (
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtNetwork",
    "PySide6.QtSql",
)


def build_pyinstaller_command(
    *,
    system: str,
    dist_dir: pathlib.Path,
    work_dir: pathlib.Path,
    spec_dir: pathlib.Path,
    console: bool = False,
    target_arch: str | None = None,
) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        APP_NAME,
        "--paths",
        str(ROOT),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--collect-all",
        "cramjam",
        "--hidden-import",
        "psutil",
    ]

    if not console:
        cmd.append("--windowed")

    if system == "Windows":
        cmd.append("--onefile")
    elif system == "Darwin":
        cmd.extend(["--osx-bundle-identifier", "blog.mahyarbhz.recoverytool"])
        if target_arch:
            cmd.extend(["--target-arch", target_arch])

    for mod in EXCLUDED_QT_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(ENTRYPOINT))
    return cmd


def create_macos_dmg(dist_dir: pathlib.Path, *, target_arch: str | None = None) -> pathlib.Path:
    app_path = dist_dir / f"{APP_NAME}.app"
    if not app_path.exists():
        raise FileNotFoundError(f"Expected macOS app bundle at {app_path}")

    staging = dist_dir / "_dmg_staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    shutil.copytree(app_path, staging / app_path.name, symlinks=True)
    applications_link = staging / "Applications"
    applications_link.symlink_to("/Applications")

    dmg_suffix = "-universal" if target_arch == "universal2" else ""
    dmg_path = dist_dir / f"{APP_NAME}-macos{dmg_suffix}.dmg"
    if dmg_path.exists():
        dmg_path.unlink()

    subprocess.run(
        [
            "hdiutil",
            "create",
            "-volname",
            APP_NAME,
            "-srcfolder",
            str(staging),
            "-ov",
            "-format",
            "UDZO",
            str(dmg_path),
        ],
        check=True,
    )
    shutil.rmtree(staging, ignore_errors=True)
    return dmg_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone recovery-tool executable.")
    parser.add_argument("--dist-dir", type=pathlib.Path, default=ROOT / "dist")
    parser.add_argument("--work-dir", type=pathlib.Path, default=ROOT / "build" / "pyinstaller")
    parser.add_argument("--spec-dir", type=pathlib.Path, default=ROOT / "build")
    parser.add_argument("--console", action="store_true", help="Keep console window (debug builds).")
    parser.add_argument("--dmg", action="store_true", help="macOS only: create .dmg around .app bundle.")
    parser.add_argument(
        "--target-arch",
        choices=("universal2", "arm64", "x86_64"),
        default=None,
        help="macOS only: PyInstaller target architecture (e.g. universal2).",
    )
    args = parser.parse_args(argv)

    system = platform.system()
    if system not in ("Windows", "Darwin", "Linux"):
        print(f"Unsupported build host OS: {system}", file=sys.stderr)
        return 2

    args.dist_dir.mkdir(parents=True, exist_ok=True)
    args.work_dir.mkdir(parents=True, exist_ok=True)
    args.spec_dir.mkdir(parents=True, exist_ok=True)

    cmd = build_pyinstaller_command(
        system=system,
        dist_dir=args.dist_dir,
        work_dir=args.work_dir,
        spec_dir=args.spec_dir,
        console=args.console,
        target_arch=args.target_arch,
    )
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)

    if system == "Windows":
        artifact = args.dist_dir / f"{APP_NAME}.exe"
        print(f"\nBuilt Windows executable: {artifact}")
    elif system == "Darwin":
        artifact = args.dist_dir / f"{APP_NAME}.app"
        print(f"\nBuilt macOS app bundle: {artifact}")
        if args.dmg:
            dmg = create_macos_dmg(args.dist_dir, target_arch=args.target_arch)
            print(f"Created macOS DMG: {dmg}")
    else:
        print(f"\nBuilt Linux bundle in: {args.dist_dir / APP_NAME}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
