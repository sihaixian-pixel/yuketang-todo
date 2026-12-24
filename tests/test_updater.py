from __future__ import annotations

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
    assert len(CHANGELOG) >= 3
