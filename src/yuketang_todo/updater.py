from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .models import now_iso, sanitize_http_url

GITHUB_REPO = "sihaixian-pixel/yuketang-todo"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"

CHANGELOG: list[dict[str, Any]] = [
    {
        "version": "0.2.0",
        "date": "2026-12-24",
        "title": "测验状态修复、自然语言识别截止时间、更新日志与在线更新",
        "items": [
            "修复雨课堂随堂测试/试卷（type=5）已满分提交后仍误显示「未完成（待核实）」并被算作逾期的问题，直接读取平台数字状态与得分（如「已完成（100/100分）」、「已提交（待批改）」）。",
            "新增添加自定义任务时自动识别截止时间：输入如「明天下午5点交实验报告」「周五前交纸质作业」「下周三18:00交报告」「12.28晚10点前」「今晚11点」自动识别并回填，可实时预览、手动修改或一键清除。",
            "新增在线版本检查与更新提醒：打开软件自动检测 GitHub 新版；单文件版（.exe）支持一键自动下载替换并重启，完整保留本机 data/ 数据与登录态。",
            "升级使用说明弹窗：新增「更新日志」标签页；首次打开自动弹出一次使用说明，后续升级到新版本时自动弹出本次更新内容。",
        ],
    },
    {
        "version": "0.1.1",
        "date": "2026-12-24",
        "title": "内置功能说明与单文件绿色版发布",
        "items": [
            "新增单文件绿色版 YuketangTodo-Windows-x64.exe，下载即可双击运行，无需解压，避免在压缩包预览窗口中直接双击报错。",
            "顶部工具栏新增「使用说明」弹窗，内置三步上手教程、核心功能介绍与隐私分享提醒。",
        ],
    },
    {
        "version": "0.1.0",
        "date": "2026-12-24",
        "title": "首个公开版本发布",
        "items": [
            "支持长江雨课堂 Edge 扫码登录与持久会话、完整展开章节学习单元包并读取官方进度表。",
            "支持交完作业同步后自动打勾、自由多选统计科目、手动修改/恢复截止时间、添加雨课堂外任务与 Markdown / CSV / JSON 导出。",
        ],
    },
]

_VERSION_NUM_RE = re.compile(r"\d+")


def parse_version_tuple(version: str) -> tuple[int, ...]:
    s = str(version or "").strip()
    if s.lower().startswith("v"):
        s = s[1:]
    parts: list[int] = []
    for seg in s.split("."):
        m = _VERSION_NUM_RE.match(seg.strip())
        if not m:
            break
        parts.append(int(m.group(0)))
    return tuple(parts) if parts else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    a = parse_version_tuple(latest)
    b = parse_version_tuple(current)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def validate_release_asset_url(url: str) -> bool:
    s = str(url or "").strip()
    if not s:
        return False
    try:
        parsed = urlparse(s)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""
    if ".." in path.split("/"):
        return False
    expected_prefix = f"/{GITHUB_REPO}/releases/download/"
    return host == "github.com" and path.startswith(expected_prefix) and len(path) > len(expected_prefix)


def _is_allowed_download_host(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return (
        host == "github.com"
        or host.endswith(".github.com")
        or host.endswith(".githubusercontent.com")
    )


class _SafeGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_allowed_download_host(newurl):
            raise urllib.error.URLError(f"拒绝重定向到不受信任的地址：{newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_json_fetcher(url: str, timeout: float = 5.0, user_agent: str = "yuketang-todo") -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else {}


def check_latest_release(
    current_version: str,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    cur_clean = str(current_version or "").strip().lstrip("vV")
    base_result: dict[str, Any] = {
        "ok": False,
        "checked_at": now_iso(),
        "current_version": cur_clean,
        "latest_version": "",
        "has_update": False,
        "release_name": "",
        "release_notes": "",
        "release_url": RELEASES_PAGE_URL,
        "published_at": "",
        "exe_url": "",
        "exe_size": 0,
        "zip_url": "",
        "zip_size": 0,
        "error": "",
    }
    try:
        if fetcher is not None:
            payload = fetcher(RELEASES_API_URL)
        else:
            payload = _default_json_fetcher(
                RELEASES_API_URL,
                timeout=timeout,
                user_agent=f"yuketang-todo/{cur_clean or '0.0.0'}",
            )
    except Exception as exc:
        base_result["error"] = f"检查更新失败（可稍后重试）：{exc}"
        return base_result

    if not isinstance(payload, dict) or not payload.get("tag_name"):
        base_result["error"] = "未获取到有效版本信息"
        return base_result

    tag_name = str(payload.get("tag_name") or "").strip()
    latest_clean = tag_name.lstrip("vV")
    html_url = sanitize_http_url(payload.get("html_url")) or RELEASES_PAGE_URL

    exe_url = ""
    exe_size = 0
    zip_url = ""
    zip_size = 0
    assets = payload.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "").strip()
            dl_url = str(asset.get("browser_download_url") or "").strip()
            if not validate_release_asset_url(dl_url):
                continue
            size = int(asset.get("size") or 0)
            lower_name = name.lower()
            if lower_name == "yuketangtodo-windows-x64.exe" or (lower_name.endswith(".exe") and not exe_url):
                exe_url = dl_url
                exe_size = size
            elif lower_name == "yuketangtodo-windows-x64.zip" or (lower_name.endswith(".zip") and not zip_url):
                zip_url = dl_url
                zip_size = size

    base_result.update(
        {
            "ok": True,
            "latest_version": latest_clean,
            "has_update": is_newer_version(latest_clean, cur_clean),
            "release_name": str(payload.get("name") or tag_name).strip(),
            "release_notes": str(payload.get("body") or "").strip(),
            "release_url": html_url,
            "published_at": str(payload.get("published_at") or "").strip(),
            "exe_url": exe_url,
            "exe_size": exe_size,
            "zip_url": zip_url,
            "zip_size": zip_size,
            "error": "",
        }
    )
    return base_result


def is_frozen_onefile() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    exe_path = Path(sys.executable)
    return exe_path.suffix.lower() == ".exe" and not (exe_path.parent / "_internal").exists()


def download_and_schedule_self_update(
    exe_url: str,
    log_cb: Callable[[str], None] | None = None,
    on_ready_to_exit: Callable[[], None] | None = None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    def _log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    if not is_frozen_onefile():
        return False, "当前不是单文件 .exe 版，请前往发布页手动下载新版覆盖。"
    if not validate_release_asset_url(exe_url):
        return False, "更新包下载地址校验未通过，已取消下载。"

    exe_path = Path(sys.executable).resolve()
    tmp_new = exe_path.with_name(f"{exe_path.name}.new")
    _log(f"开始从 GitHub 下载新版本：{exe_url}")

    opener = urllib.request.build_opener(_SafeGitHubRedirectHandler())
    req = urllib.request.Request(
        exe_url,
        headers={"User-Agent": "yuketang-todo-updater"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_pct = -10
            with tmp_new.open("wb") as fp:
                while True:
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    fp.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 10 or pct == 100:
                            last_pct = pct
                            _log(f"正在下载新版：{pct}%（{downloaded / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB）")
    except Exception as exc:
        if tmp_new.exists():
            try:
                tmp_new.unlink()
            except OSError:
                pass
        return False, f"下载新版本失败（网络较慢或被拦截时，可点击「前往下载新版」用浏览器下载）：{exc}"

    try:
        size = tmp_new.stat().st_size
        with tmp_new.open("rb") as fp:
            magic = fp.read(2)
        if magic != b"MZ" or size < 1_000_000:
            tmp_new.unlink(missing_ok=True)
            return False, "下载的文件不是有效的 Windows 程序，已自动取消更新。"
    except OSError as exc:
        return False, f"校验更新包失败：{exc}"

    cmd_path = Path(tempfile.gettempdir()) / f"yuketang_todo_update_{os.getpid()}.cmd"
    script = (
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"TRIES=0\"\r\n"
        ":retry\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "move /Y \"%YKT_UPD_SRC%\" \"%YKT_UPD_DST%\" >nul 2>&1\r\n"
        "if errorlevel 1 (\r\n"
        "  set /a TRIES+=1\r\n"
        "  if %TRIES% LSS 25 goto retry\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "start \"\" \"%YKT_UPD_DST%\"\r\n"
        "del \"%~f0\" >nul 2>&1\r\n"
    )
    try:
        cmd_path.write_bytes(script.encode("ascii"))
        env = dict(os.environ)
        env["YKT_UPD_SRC"] = str(tmp_new)
        env["YKT_UPD_DST"] = str(exe_path)
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
            )
        subprocess.Popen(
            ["cmd.exe", "/c", str(cmd_path)],
            env=env,
            cwd=str(exe_path.parent),
            creationflags=creationflags,
            close_fds=True,
        )
    except Exception as exc:
        return False, f"启动更新替换程序失败：{exc}"

    _log("新版下载并校验通过！程序将在 1 秒内自动替换并重启（data/ 数据与登录态完整保留）。")
    if on_ready_to_exit:
        on_ready_to_exit()
    return True, "新版本已就绪，正在自动替换并重启..."
