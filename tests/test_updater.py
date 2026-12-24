from __future__ import annotations

import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

from yuketang_todo import __version__
from yuketang_todo.cli import _handle_existing_server, _inspect_running_server
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppStorage
from yuketang_todo.updater import (
    CHANGELOG,
    check_latest_release,
    is_newer_version,
    parse_version_tuple,
    validate_release_asset_url,
)


def test_semver_parsing_and_comparison():
    assert parse_version_tuple("v0.2.0") == (0, 2, 0)
    assert is_newer_version("v0.2.1", "0.2.0") is True
    assert is_newer_version("v0.10.0", "0.2.0") is True
    assert is_newer_version("v0.2.0", "0.2.0") is False
    assert is_newer_version("v0.1.9", "0.2.0") is False


def test_check_latest_release_extracts_assets_and_validates_urls():
    fake_payload = {
        "tag_name": "v0.3.0",
        "name": "v0.3.0 新功能发布",
        "body": "- 修复问题\n- 新增特性",
        "html_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/tag/v0.3.0",
        "published_at": "2026-12-25T10:00:00Z",
        "assets": [
            {
                "name": "YuketangTodo-Windows-x64.exe",
                "size": 52_000_000,
                "browser_download_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/download/v0.3.0/YuketangTodo-Windows-x64.exe",
            },
            {
                "name": "YuketangTodo-Windows-x64.zip",
                "size": 53_000_000,
                "browser_download_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/download/v0.3.0/YuketangTodo-Windows-x64.zip",
            },
        ],
    }
    info = check_latest_release(current_version="0.2.0", fetcher=lambda _u: fake_payload)
    assert info["ok"] is True
    assert info["has_update"] is True
    assert info["latest_version"] == "0.3.0"
    assert info["exe_url"].endswith("YuketangTodo-Windows-x64.exe")
    assert info["zip_url"].endswith("YuketangTodo-Windows-x64.zip")

    assert validate_release_asset_url(info["exe_url"]) is True
    assert validate_release_asset_url("https://evil.example/a.exe") is False
    assert len(CHANGELOG) >= 4
    assert CHANGELOG[0]["version"] == __version__


def test_check_latest_release_falls_back_on_api_rate_limit_and_formats_chinese_errors():
    def rate_limited(_url: str):
        raise urllib.error.HTTPError(_url, 403, "Forbidden", {}, None)

    def fake_web_fallback():
        return {
            "tag_name": "v0.3.0",
            "name": "v0.3.0",
            "body": "",
            "html_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/tag/v0.3.0",
            "published_at": "",
            "assets": [
                {
                    "name": "YuketangTodo-Windows-x64.exe",
                    "size": 0,
                    "browser_download_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/download/v0.3.0/YuketangTodo-Windows-x64.exe",
                }
            ],
        }

    ok_info = check_latest_release(
        current_version="0.2.1",
        fetcher=rate_limited,
        web_fallback=fake_web_fallback,
    )
    assert ok_info["ok"] is True
    assert ok_info["has_update"] is True
    assert ok_info["latest_version"] == "0.3.0"
    assert ok_info["exe_url"].endswith("YuketangTodo-Windows-x64.exe")

    err_403 = check_latest_release(current_version="0.2.1", fetcher=rate_limited)
    assert err_403["ok"] is False
    assert "频率受限" in err_403["error"]

    def not_found(_url: str):
        raise urllib.error.HTTPError(_url, 404, "Not Found", {}, None)

    err_404 = check_latest_release(current_version="0.2.1", fetcher=not_found)
    assert err_404["ok"] is False
    assert "暂未找到" in err_404["error"]
    assert "Not Found" not in err_404["error"]


def test_cli_reuses_same_version_server_and_replaces_stale_legacy_server(tmp_path):
    st = AppStorage(tmp_path)
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    try:
        alive, ver = _inspect_running_server(url)
        assert alive is True
        assert ver == __version__
        # Same version -> reuse without shutting down
        assert _handle_existing_server(url, target_version=__version__) == "reuse"
        assert _inspect_running_server(url)[0] is True
    finally:
        srv.shutdown()
        srv.server_close()

    # Simulate a legacy v0.1.1 server that omits app_version in /api/state
    class LegacyHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            raw = json.dumps({"tasks": [], "courses": []}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            raw = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            if self.path == "/api/shutdown":
                threading.Thread(target=self.server.shutdown, daemon=True).start()

    legacy_srv = HTTPServer(("127.0.0.1", 0), LegacyHandler)
    legacy_port = legacy_srv.server_address[1]
    t = threading.Thread(target=legacy_srv.serve_forever, daemon=True)
    t.start()
    legacy_url = f"http://127.0.0.1:{legacy_port}"
    try:
        alive, ver = _inspect_running_server(legacy_url)
        assert alive is True
        assert ver == ""
        assert _handle_existing_server(legacy_url, target_version=__version__) == "replaced"
        t.join(timeout=3)
        assert not t.is_alive()
    finally:
        legacy_srv.server_close()

