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
RELEASES_LATEST_WEB_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
_TAG_PATH_RE = re.compile(rf"/{re.escape(GITHUB_REPO)}/releases/tag/([^/?#]+)")
_ASSET_HREF_RE = re.compile(
    rf"https?://github\.com/{re.escape(GITHUB_REPO)}/releases/download/[^\"'\s<>]+|/{re.escape(GITHUB_REPO)}/releases/download/[^\"'\s<>]+"
)

CHANGELOG: list[dict[str, Any]] = [
    {
        "version": "0.2.3",
        "date": "2026-12-25",
        "title": "修复自动更新重启卡死与黑框、顶部新增检查更新、启动弹窗提醒与洁净数据目录",
        "items": [
            "单文件绿色版（.exe）数据目录改为存放在 Windows 标准应用目录（%LOCALAPPDATA%\\YuketangTodo），直接放到桌面或下载目录双击运行不再在桌面生成 data 文件夹；首次启动自动无缝迁移旧版同级已有数据与登录态。",
            "彻底修复一键自动更新时弹黑框及下载完成后卡在「正在重启更新...」不动的问题：改用原生无窗口脚本在清理 PyInstaller 内部环境变量后替换并重启，更新进度直接在更新弹窗内展示，重启完成后自动刷新页面接管。",
            "顶部工具栏新增「检查更新」按钮（有新版本时带红点提醒）；打开应用检测到有新版本时自动弹出「发现新版本」提醒弹窗，查看更新内容并一键升级更省心。",
        ],
    },
    {
        "version": "0.2.2",
        "date": "2026-12-25",
        "title": "点击一键同步先选科目（默认全不选，仅同步所选课程）",
        "items": [
            "点击右上角「一键同步」改为先弹出「选择要同步的科目」窗口，不再自动全量扫描全部课程。",
            "首次拉取雨课堂课程名录仅需 1~2 秒（不扫描任何作业），新拉取的课程默认全部未勾选，由你自由勾选本次要同步的科目。",
            "弹窗内新增「刷新课程列表」按钮与「同时更新为看板统计科目」选项：可按需临时单刷某门课程，或同步更新本学期跟踪列表。",
            "后台定时同步与自动刷新同样严格只扫描已勾选科目，未勾选任何科目时绝不自动全量同步。",
        ],
    },
    {
        "version": "0.2.1",
        "date": "2026-12-24",
        "title": "全面重构界面视觉、修复检查更新 Not found 与升级弹窗触发",
        "items": [
            "全面重构主看板、侧边栏、任务卡片、设置开关与「使用说明与更新日志」弹窗 UI：优化视觉层级与自定义细滚动条，修复「不会被平台覆盖」异常换行、顶栏状态过早截断与底部横向滚动条问题。",
            "修复升级后点击「检查更新」显示 Not found 的问题：启动新版时自动检测并平滑替换后台残留的旧版本服务进程，前端检测到旧后端时也给出明确的中文操作提示。",
            "升级更新检查容错能力：GitHub API 触发频率限制（403）或异常时自动回退至发布页直连解析，并将网络错误统一转为清晰中文提示。",
            "修复老版本（如 v0.1.x）升级到新版后首次打开未弹出更新日志的问题：自动识别已有课程/任务数据的老用户并在升级后直接展示「更新日志」页，同时为静态资源添加版本防缓存参数。",
        ],
    },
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


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_latest_release_via_web(timeout: float = 5.0, user_agent: str = "yuketang-todo") -> dict[str, Any]:
    """Fallback when GitHub REST API is rate-limited (403) or unavailable.

    Resolves the public /releases/latest redirect to discover the latest tag without
    consuming API quota, then reads /releases/expanded_assets/<tag> to locate download assets.
    """
    no_redirect_opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(
        RELEASES_LATEST_WEB_URL,
        method="HEAD",
        headers={"User-Agent": user_agent},
    )
    location = ""
    try:
        with no_redirect_opener.open(req, timeout=timeout) as resp:
            location = str(resp.headers.get("Location") or resp.geturl() or "")
    except urllib.error.HTTPError as exc:
        if exc.code in {301, 302, 303, 307, 308}:
            location = str(exc.headers.get("Location") or "")
        else:
            raise

    m = _TAG_PATH_RE.search(location)
    if not m:
        return {}
    tag_name = m.group(1).strip()
    html_url = f"https://github.com/{GITHUB_REPO}/releases/tag/{tag_name}"

    assets: list[dict[str, Any]] = []
    expanded_url = f"https://github.com/{GITHUB_REPO}/releases/expanded_assets/{tag_name}"
    try:
        asset_req = urllib.request.Request(expanded_url, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(asset_req, timeout=timeout) as resp:
            html_fragment = resp.read().decode("utf-8", errors="ignore")
        seen_urls: set[str] = set()
        for raw_href in _ASSET_HREF_RE.findall(html_fragment):
            full_url = (
                f"https://github.com{raw_href}" if raw_href.startswith("/") else raw_href
            )
            if full_url in seen_urls or not validate_release_asset_url(full_url):
                continue
            seen_urls.add(full_url)
            name = full_url.rsplit("/", 1)[-1]
            assets.append({"name": name, "size": 0, "browser_download_url": full_url})
    except Exception:
        pass

    return {
        "tag_name": tag_name,
        "name": tag_name,
        "body": "",
        "html_url": html_url,
        "published_at": "",
        "assets": assets,
    }


def _format_update_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 403:
            return "GitHub 访问频率受限，请稍后重试或前往发布页查看"
        if exc.code == 404:
            return "暂未找到已发布的版本，请前往 GitHub 发布页查看"
        return f"检查更新失败（GitHub 返回 {exc.code}），请稍后重试"
    if isinstance(exc, (urllib.error.URLError, TimeoutError)):
        return "连接 GitHub 超时或网络不可达，请检查网络后重试"
    return f"检查更新失败，请稍后重试（{exc}）"


def check_latest_release(
    current_version: str,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
    timeout: float = 5.0,
    web_fallback: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cur_clean = str(current_version or "").strip().lstrip("vV")
    ua = f"yuketang-todo/{cur_clean or '0.0.0'}"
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
    payload: dict[str, Any] | None = None
    first_exc: Exception | None = None
    try:
        if fetcher is not None:
            payload = fetcher(RELEASES_API_URL)
        else:
            payload = _default_json_fetcher(
                RELEASES_API_URL,
                timeout=timeout,
                user_agent=ua,
            )
    except Exception as exc:
        first_exc = exc

    if not isinstance(payload, dict) or not payload.get("tag_name"):
        fallback_fn = web_fallback
        if fallback_fn is None and fetcher is None:
            fallback_fn = lambda: _fetch_latest_release_via_web(timeout=timeout, user_agent=ua)
        if fallback_fn is not None:
            try:
                fb_payload = fallback_fn()
                if isinstance(fb_payload, dict) and fb_payload.get("tag_name"):
                    payload = fb_payload
                    first_exc = None
            except Exception as fb_exc:
                if first_exc is None:
                    first_exc = fb_exc

    if first_exc is not None and (not isinstance(payload, dict) or not payload.get("tag_name")):
        base_result["error"] = _format_update_error(first_exc)
        return base_result

    if not isinstance(payload, dict) or not payload.get("tag_name"):
        base_result["error"] = "暂未获取到有效版本信息，请前往 GitHub 发布页查看"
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


_PYI_ENV_STRIP_KEYS = {
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONNOUSERSITE",
    "TCL_LIBRARY",
    "TK_LIBRARY",
    "_TCL_LIBRARY",
    "_TK_LIBRARY",
}


def build_clean_relaunch_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip PyInstaller onefile internal env vars so a relaunched .exe unpacks cleanly."""
    src = os.environ if base_env is None else base_env
    cleaned: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if ku.startswith("_PYI_") or ku.startswith("_MEIPASS") or ku in _PYI_ENV_STRIP_KEYS:
            continue
        cleaned[k] = v
    return cleaned


def _build_silent_vbs_updater_script() -> str:
    """Return pure-ASCII VBScript that waits for exit, replaces the exe, and relaunches silently."""
    return (
        "On Error Resume Next\r\n"
        "Set shell = CreateObject(\"WScript.Shell\")\r\n"
        "Set fso = CreateObject(\"Scripting.FileSystemObject\")\r\n"
        "src = shell.ExpandEnvironmentStrings(\"%YKT_UPD_SRC%\")\r\n"
        "dst = shell.ExpandEnvironmentStrings(\"%YKT_UPD_DST%\")\r\n"
        "replaced = False\r\n"
        "WScript.Sleep 700\r\n"
        "For i = 1 To 60\r\n"
        "  If fso.FileExists(src) Then\r\n"
        "    Err.Clear\r\n"
        "    fso.CopyFile src, dst, True\r\n"
        "    If Err.Number = 0 Then\r\n"
        "      replaced = True\r\n"
        "      Exit For\r\n"
        "    End If\r\n"
        "  End If\r\n"
        "  WScript.Sleep 350\r\n"
        "Next\r\n"
        "If replaced Then\r\n"
        "  Err.Clear\r\n"
        "  fso.DeleteFile src, True\r\n"
        "  WScript.Sleep 250\r\n"
        "  shell.Run \"\"\"\" & dst & \"\"\" serve --after-update\", 0, False\r\n"
        "End If\r\n"
        "Err.Clear\r\n"
        "fso.DeleteFile WScript.ScriptFullName, True\r\n"
    )


def download_and_schedule_self_update(
    exe_url: str,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    on_ready_to_exit: Callable[[], None] | None = None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    def _log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    def _progress(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    if not is_frozen_onefile():
        return False, "当前不是单文件 .exe 版，请前往发布页手动下载新版覆盖。"
    if not validate_release_asset_url(exe_url):
        return False, "更新包下载地址校验未通过，已取消下载。"

    exe_path = Path(sys.executable).resolve()
    temp_dir = Path(tempfile.gettempdir())
    tmp_new = temp_dir / f"yuketang_todo_new_{os.getpid()}.exe"
    _log(f"开始从 GitHub 下载新版本：{exe_url}")
    _progress(0, "正在连接 GitHub 下载新版本...")

    opener = urllib.request.build_opener(_SafeGitHubRedirectHandler())
    req = urllib.request.Request(
        exe_url,
        headers={"User-Agent": "yuketang-todo-updater"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_log_pct = -10
            last_ui_pct = -2
            with tmp_new.open("wb") as fp:
                while True:
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    fp.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = min(100, int(downloaded * 100 / total))
                        msg = f"正在下载新版：{pct}%（{downloaded / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB）"
                        if pct >= last_ui_pct + 2 or pct == 100:
                            last_ui_pct = pct
                            _progress(pct, msg)
                        if pct >= last_log_pct + 10 or pct == 100:
                            last_log_pct = pct
                            _log(msg)
                    else:
                        mb = downloaded / (1024 * 1024)
                        _progress(0, f"正在下载新版：已下载 {mb:.1f} MB...")
    except Exception as exc:
        if tmp_new.exists():
            try:
                tmp_new.unlink()
            except OSError:
                pass
        return False, f"下载新版本失败（网络较慢或被拦截时，可点击「前往下载新版」用浏览器下载）：{exc}"

    _progress(100, "下载完成，正在校验安装包...")
    try:
        size = tmp_new.stat().st_size
        with tmp_new.open("rb") as fp:
            magic = fp.read(2)
        if magic != b"MZ" or size < 1_000_000:
            tmp_new.unlink(missing_ok=True)
            return False, "下载的文件不是有效的 Windows 程序，已自动取消更新。"
    except OSError as exc:
        return False, f"校验更新包失败：{exc}"

    vbs_path = temp_dir / f"yuketang_todo_update_{os.getpid()}.vbs"
    script = _build_silent_vbs_updater_script()
    try:
        vbs_path.write_bytes(script.encode("ascii"))
        env = build_clean_relaunch_env()
        env["YKT_UPD_SRC"] = str(tmp_new)
        env["YKT_UPD_DST"] = str(exe_path)
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        wscript_exe = (
            str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe")
            if os.name == "nt"
            else "wscript.exe"
        )
        subprocess.Popen(
            [wscript_exe, "//B", "//Nologo", str(vbs_path)],
            env=env,
            cwd=str(temp_dir),
            creationflags=creationflags,
            close_fds=True,
        )
    except Exception as exc:
        return False, f"启动更新替换程序失败：{exc}"

    _progress(100, "下载完成，正在自动替换并重启，请稍候...")
    _log("新版下载并校验通过！程序将在 1 秒内静默替换并重启（数据与登录态完整保留）。")
    if on_ready_to_exit:
        on_ready_to_exit()
    return True, "新版本已就绪，正在自动替换并重启..."
