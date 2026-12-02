"""End-to-end Phase 1 validation against real Chrome, real Edge, and Firefox SQLite fixtures."""

from __future__ import annotations

import hashlib
import http.server
import json
import pathlib
import shutil
import socketserver
import sqlite3
import subprocess
import tempfile
import threading

import cramjam

from phase1_extract_poc import (
    extract_chromium_localstorage,
    extract_firefox_localstorage,
    parse_origin,
)


def dir_hashes(directory: pathlib.Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for p in sorted(directory.rglob("*")):
        if p.is_file():
            result[str(p.relative_to(directory))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def start_server(port_iframe_ref: list[int]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path.startswith("/step1"):
                html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body><script>
                    for (let i = 0; i < 350; i++) {{
                        localStorage.setItem("bulk_" + i, ("Z" + i + "_").repeat(500));
                    }}
                    localStorage.setItem("ascii_key", "hello");
                    localStorage.setItem("latin1_key", "café résumé");
                    localStorage.setItem("نام_کاربر", "مهیار بهزادی");
                    localStorage.setItem("empty_val", "");
                    localStorage.setItem("numeric_str", "0042");
                    localStorage.setItem("json_str", JSON.stringify({{a: 1, b: "متن"}}));
                    localStorage.setItem("special_chars", "a\\nb\\tc\\"d\\\\e 🚀");
                    localStorage.setItem("overwrite_me", "old_val");
                    localStorage.setItem("delete_me", "gone");
                </script>
                <iframe src="http://localhost:{port_iframe_ref[0]}/iframe"></iframe>
                </body></html>"""
            elif self.path.startswith("/step2"):
                html = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body><script>
                    localStorage.setItem("overwrite_me", "new_val");
                    localStorage.removeItem("delete_me");
                </script></body></html>"""
            elif self.path.startswith("/other_port"):
                html = """<!DOCTYPE html><html><body><script>
                    localStorage.setItem("other_port_key", "secret_other_port");
                </script></body></html>"""
            elif self.path.startswith("/iframe"):
                html = """<!DOCTYPE html><html><body><script>
                    localStorage.setItem("iframe_key", "partitioned_only");
                </script></body></html>"""
            else:
                html = "<html><body>ok</body></html>"
            self.wfile.write(html.encode("utf-8"))

        def log_message(self, format, *args):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def run_browser(exe: str, user_data_dir: pathlib.Path, url: str) -> None:
    res = subprocess.run(
        [
            exe,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={user_data_dir}",
            "--dump-dom",
            "--virtual-time-budget=4000",
            url,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, f"{exe} failed: {res.stderr}"


def verify_chromium_browser(name: str, exe_path: str) -> None:
    assert pathlib.Path(exe_path).exists(), f"{name} missing at {exe_path}"
    port_iframe_ref = [0]
    srv1, port1 = start_server(port_iframe_ref)
    srv2, port2 = start_server(port_iframe_ref)
    srv_iframe, port_iframe = start_server(port_iframe_ref)
    port_iframe_ref[0] = port_iframe

    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix=f"verify_{name}_"))
    try:
        run_browser(exe_path, tmp_dir, f"http://127.0.0.1:{port1}/step1")
        run_browser(exe_path, tmp_dir, f"http://127.0.0.1:{port1}/step2")
        run_browser(exe_path, tmp_dir, f"http://127.0.0.1:{port2}/other_port")

        ls_dir = tmp_dir / "Default" / "Local Storage" / "leveldb"
        assert ls_dir.is_dir(), f"{name}: missing leveldb dir"
        files = [p.name for p in ls_dir.iterdir()]
        assert any(f.endswith(".ldb") for f in files), f"{name}: expected .ldb compaction file, got {files}"

        before_hashes = dir_hashes(ls_dir)
        target_origin = parse_origin(f"http://127.0.0.1:{port1}/any/path").origin
        entries, found_origins, warnings = extract_chromium_localstorage(ls_dir, target_origin)
        after_hashes = dir_hashes(ls_dir)

        assert before_hashes == after_hashes, f"{name}: source database was modified!"
        assert not warnings, f"{name}: unexpected warnings: {warnings}"
        assert f"http://127.0.0.1:{port1}" in found_origins
        assert f"http://127.0.0.1:{port2}" in found_origins
        assert entries["ascii_key"] == "hello"
        assert entries["latin1_key"] == "café résumé"
        assert entries["نام_کاربر"] == "مهیار بهزادی"
        assert entries["empty_val"] == ""
        assert entries["numeric_str"] == "0042"
        assert json.loads(entries["json_str"]) == {"a": 1, "b": "متن"}
        assert entries["special_chars"] == 'a\nb\tc"d\\e 🚀'
        assert entries["overwrite_me"] == "new_val"
        assert "delete_me" not in entries
        assert "other_port_key" not in entries
        assert "iframe_key" not in entries
        assert len(entries) == 350 + 8
        print(f"[PASS] {name}: extracted {len(entries)} live entries from .ldb + .log without modifying source.")
    finally:
        srv1.shutdown()
        srv2.shutdown()
        srv_iframe.shutdown()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def verify_firefox_lsng_and_legacy() -> None:
    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="verify_fx_"))
    try:
        target = parse_origin("https://clerk.mahyarbhz.blog")
        # LSNG profile with target origin + unrelated origins (subdomain, protocol, port, partitioned)
        profile_lsng = tmp_dir / "fx_lsng"
        for dirname, kv in [
            ("https+++clerk.mahyarbhz.blog", [
                ("ascii_key", "hello", 1, 0),
                ("نام_کاربر", "\ufeffمهیار بهزادی", 0, 0),
                ("compressed_utf8", '{"items":[1,2,3]}' * 20, 1, 1),
                ("compressed_utf16", "تست فارسی 🚀 " * 20, 0, 1),
                ("empty_val", "", 1, 0),
            ]),
            ("http+++clerk.mahyarbhz.blog", [("wrong_proto", "no", 1, 0)]),
            ("https+++www.clerk.mahyarbhz.blog", [("wrong_sub", "no", 1, 0)]),
            ("https+++clerk.mahyarbhz.blog+8443", [("wrong_port", "no", 1, 0)]),
            ("https+++clerk.mahyarbhz.blog^partitionKey=(https,other.com)", [("partitioned", "no", 1, 0)]),
        ]:
            ls_dir = profile_lsng / "storage" / "default" / dirname / "ls"
            ls_dir.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(ls_dir / "data.sqlite")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("CREATE TABLE database(origin TEXT NOT NULL, usage INTEGER NOT NULL DEFAULT 0)")
            conn.execute(
                "CREATE TABLE data(key TEXT PRIMARY KEY, utf16_length INTEGER NOT NULL, "
                "conversion_type INTEGER NOT NULL, compression_type INTEGER NOT NULL, "
                "last_access_time INTEGER NOT NULL DEFAULT 0, value BLOB NOT NULL)"
            )
            for k, v, conv, comp in kv:
                raw = v.encode("utf-8") if conv == 1 else v.encode("utf-16-le")
                blob = bytes(cramjam.snappy.compress_raw(raw)) if comp == 1 else raw
                u16_len = len(v.encode("utf-16-le")) // 2
                conn.execute("INSERT INTO data VALUES (?, ?, ?, ?, 0, ?)", (k, u16_len, conv, comp, blob))
            conn.commit()
            conn.close()

        before = dir_hashes(profile_lsng)
        entries, found, warnings = extract_firefox_localstorage(profile_lsng, target)
        after = dir_hashes(profile_lsng)

        assert before == after, "Firefox LSNG source modified!"
        assert not warnings, f"Unexpected Firefox warnings: {warnings}"
        assert len(found) == 5
        assert entries == {
            "ascii_key": "hello",
            "نام_کاربر": "\ufeffمهیار بهزادی",
            "compressed_utf8": '{"items":[1,2,3]}' * 20,
            "compressed_utf16": "تست فارسی 🚀 " * 20,
            "empty_val": "",
        }
        print(f"[PASS] Firefox LSNG: extracted {len(entries)} entries (incl. Snappy + UTF-16-LE + WAL) with strict origin isolation.")

        # Legacy webappsstore.sqlite
        profile_legacy = tmp_dir / "fx_legacy"
        profile_legacy.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(profile_legacy / "webappsstore.sqlite")
        conn.execute("CREATE TABLE webappsstore2 (scope TEXT, key TEXT, value TEXT, secure INTEGER, owner TEXT)")
        conn.execute("INSERT INTO webappsstore2 VALUES (?, ?, ?, 1, '')", ("golb.zhbrayham.krelc.:https:443", "legacy_k", "مقدار قدیمی"))
        conn.execute("INSERT INTO webappsstore2 VALUES (?, ?, ?, 0, '')", ("golb.zhbrayham.krelc.:http:80", "wrong_proto", "no"))
        conn.commit()
        conn.close()

        legacy_entries, _, legacy_warnings = extract_firefox_localstorage(profile_legacy, target)
        assert not legacy_warnings
        assert legacy_entries == {"legacy_k": "مقدار قدیمی"}
        print("[PASS] Firefox legacy webappsstore.sqlite: extracted 1 entry with strict origin isolation.")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    verify_chromium_browser("Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    verify_chromium_browser("Edge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    verify_firefox_lsng_and_legacy()
    print("\nALL PHASE 1 VALIDATIONS PASSED.")
