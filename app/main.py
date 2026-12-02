"""Entrypoint for recovery-tool (PySide6 desktop GUI by default; optional --cli mode)."""

from __future__ import annotations

import argparse
import logging
import pathlib
import sys

from app import __app_name__, __version__
from app.core.exceptions import InvalidUrlError
from app.core.exporter import export_backup_to_file
from app.core.scanner import RecoveryScanner
from app.core.security import PRIVACY_NOTICE, mask_value
from app.core.url_parser import DEFAULT_TARGET_URL, default_backup_filename, parse_origin


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=__app_name__,
        description="Offline browser localStorage recovery tool (Chromium-based browsers).",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Run in headless CLI mode instead of launching the desktop GUI.",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_TARGET_URL,
        help=f"Original website URL/origin to recover (default: {DEFAULT_TARGET_URL}).",
    )
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=None,
        help="Destination JSON backup path (defaults to website-backup-<domain>.json).",
    )
    parser.add_argument(
        "--include-related",
        action="store_true",
        help="Also scan related origins (subdomains, http/https, ports) separately.",
    )
    parser.add_argument(
        "--port-to",
        default=None,
        help="Optional: directly port extracted non-sensitive entries to another domain URL in a closed Chromium profile.",
    )
    parser.add_argument(
        "--target-profile",
        default="Default",
        help="Target profile folder ID for --port-to (default: Default).",
    )
    parser.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="When using --port-to, overwrite keys that already exist on the destination domain.",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List detected browser profiles and exit without scanning (implies --cli).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable technical diagnostic logging (never logs localStorage values).",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser


def run_cli(args: argparse.Namespace) -> int:
    try:
        parsed = parse_origin(args.url)
    except InvalidUrlError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    scanner = RecoveryScanner()
    profiles = scanner.discover_profiles()

    if args.list_profiles:
        if not profiles:
            print("No supported browser profiles detected.")
            return 0
        for p in profiles:
            has_db = "storage found" if p.storage_path else "no localStorage db"
            print(f"- {p.browser_name} | {p.display_name} ({p.profile_id}) [{has_db}]")
        return 0

    print(PRIVACY_NOTICE)
    print(f"\nScanning {len(profiles)} profile(s) for exact origin: {parsed.origin}")

    report = scanner.scan_profiles(
        parsed.origin,
        profiles,
        include_related_origins=args.include_related,
    )

    for diag in report.all_diagnostics:
        prefix = "ERROR" if diag.level == "error" else "WARNING"
        loc = f" [{diag.browser_name} - {diag.profile_name}]" if diag.browser_name else ""
        print(f"{prefix}{loc}: {diag.message}", file=sys.stderr)

    entries = report.all_entries
    print(f"Found {len(entries)} exact-origin entry/entries ({report.total_size_bytes} bytes).")
    for e in entries:
        preview = mask_value(e.value, reveal=not e.is_sensitive)
        flag = " [EXCLUDED/SENSITIVE]" if e.excluded_by_default else ""
        print(f"  - {e.browser_name} ({e.profile_name}) | {e.key} = {preview}{flag}")

    if args.include_related and report.all_related_entries:
        print(f"\nFound {len(report.all_related_entries)} related-origin entry/entries (not merged):")
        for e in report.all_related_entries:
            preview = mask_value(e.value, reveal=not e.is_sensitive)
            print(f"  - [{e.origin}] {e.key} = {preview}")

    out_path = args.output or pathlib.Path(default_backup_filename(parsed))
    meta = export_backup_to_file(out_path, parsed.origin, entries)
    print(
        f"\nExported {meta.exported_count} entry/entries to {meta.output_path.resolve()} "
        f"(skipped {meta.skipped_excluded_count} sensitive/excluded)."
    )

    if args.port_to:
        from app.core.exceptions import RecoveryToolError

        target_prof = next(
            (p for p in profiles if p.profile_id == args.target_profile or p.display_name == args.target_profile),
            profiles[0] if profiles else None,
        )
        if target_prof is None:
            print("Error: No target Chromium profile available for --port-to.", file=sys.stderr)
            return 1
        try:
            port_res = scanner.port_entries(
                entries,
                args.port_to,
                target_prof,
                overwrite_existing=args.overwrite_existing,
            )
        except RecoveryToolError as exc:
            print(f"Direct port error: {exc}", file=sys.stderr)
            return 1
        print(
            f"Ported {port_res.ported_count} entry/entries to {port_res.target_origin} "
            f"in {port_res.target_browser_name} ({port_res.target_profile_name}). "
            f"Skipped conflicts: {port_res.skipped_conflicts}. Backup: {port_res.backup_dir}"
        )

    return 1 if report.has_errors else 0


def run_gui() -> int:
    from PySide6.QtWidgets import QApplication

    from app.gui.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication(sys.argv)
    qt_app.setApplicationName(__app_name__)
    qt_app.setApplicationVersion(__version__)
    window = MainWindow()
    window.show()
    return qt_app.exec()


def run_smoke_test() -> int:
    """Verify frozen/packaged GUI + extraction dependencies initialize cleanly."""
    import os
    import tempfile

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.core.exporter import export_backup_to_file
    from app.core.models import BrowserId, LocalStorageEntry
    from app.gui.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication(sys.argv)
    win = MainWindow(check_running_browsers=False)
    win.close()
    QApplication.processEvents()

    with tempfile.TemporaryDirectory(prefix="rt_smoke_") as tmp:
        out = pathlib.Path(tmp) / "smoke.json"
        entry = LocalStorageEntry(
            key="smoke_key",
            value="smoke_val",
            origin="https://clerk.mahyarbhz.blog",
            browser_id=BrowserId.CHROME,
            browser_name="Google Chrome",
            profile_name="Default",
        )
        export_backup_to_file(out, "https://clerk.mahyarbhz.blog", [entry])
        if not out.is_file():
            return 1
    _ = qt_app
    print("SMOKE_TEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if args.smoke_test:
        return run_smoke_test()
    if (
        args.cli
        or args.list_profiles
        or args.output is not None
        or args.url != DEFAULT_TARGET_URL
        or args.include_related
        or args.port_to is not None
    ):
        return run_cli(args)
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
