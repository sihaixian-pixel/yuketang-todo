from __future__ import annotations

import inspect
import json
import mimetypes
import os
import socket
import sys
import threading
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .browser import open_for_login
from .collector_yuketang import collect_yuketang, fetch_yuketang_courses
from .models import (
    LOCAL_TZ,
    NO_DEADLINE_TEXT,
    TaskItem,
    compute_course_stats,
    compute_global_stats,
    compute_urgency,
    extract_deadline_from_text,
    is_task_visible_under_settings,
    make_custom_task_id,
    now_iso,
    parse_deadline,
    render_csv,
    render_todo_markdown,
    sanitize_http_url,
    sort_tasks,
)
from .storage import ALLOWED_CONFIG_KEYS, AppState, AppStorage
from .sync_engine import CollectedSyncBatch, merge_yuketang_courses_only, merge_yuketang_sync
from .updater import (
    CHANGELOG,
    RELEASES_PAGE_URL,
    check_latest_release,
    download_and_schedule_self_update,
    is_frozen_onefile,
    validate_release_asset_url,
)


def resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            bundled = Path(meipass) / "yuketang_todo" / "static"
            if bundled.exists():
                return bundled
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = resolve_static_dir()


class SyncJobState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = "idle"
        self.action: str = ""
        self.logs: list[str] = []
        self.last_error: str = ""
        self.started_at: str = ""
        self.finished_at: str = ""

    def try_start(self, action: str) -> bool:
        with self._lock:
            if self.status == "running":
                return False
            self.status = "running"
            self.action = action
            self.logs = []
            self.last_error = ""
            self.started_at = now_iso()
            self.finished_at = ""
            return True

    def log(self, message: str) -> None:
        ts = datetime.now(LOCAL_TZ).strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        with self._lock:
            self.logs.append(line)
            if len(self.logs) > 250:
                self.logs = self.logs[-250:]

    def finish(self, error: str = "") -> None:
        with self._lock:
            self.status = "idle"
            self.last_error = error
            self.finished_at = now_iso()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self.status,
                "action": self.action,
                "logs": list(self.logs),
                "last_error": self.last_error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }


class AutoSyncScheduler:
    """Background silent polling scheduler that pauses automatically when auth expires."""

    def __init__(
        self,
        storage: AppStorage,
        trigger_bg_sync: Callable[[], bool],
    ) -> None:
        self._storage = storage
        self._trigger = trigger_bg_sync
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="auto-sync-scheduler")
        self._thread.start()

    def notify_config_changed(self) -> None:
        self._wake_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def _run(self) -> None:
        cfg = self._storage.load_config()
        if cfg.get("auto_sync_on_startup"):
            if not self._stop_event.wait(2.0):
                state = self._storage.load_state()
                if not state.meta.get("auth_expired") and any(
                    c.tracked for c in state.courses.values()
                ):
                    self._trigger()

        while not self._stop_event.is_set():
            cfg = self._storage.load_config()
            interval_min = int(cfg.get("auto_sync_interval_minutes") or 0)
            wait_sec = interval_min * 60 if interval_min > 0 else 60
            self._wake_event.clear()
            woke = self._wake_event.wait(timeout=wait_sec)
            if self._stop_event.is_set():
                break
            if woke:
                continue
            if interval_min <= 0:
                continue
            state = self._storage.load_state()
            if state.meta.get("auth_expired"):
                continue
            if not any(c.tracked for c in state.courses.values()):
                continue
            self._trigger()


class UpdateCache:
    """Thread-safe cache for GitHub Release update status."""

    def __init__(self, current_version: str) -> None:
        self._lock = threading.Lock()
        self._info: dict[str, Any] = {
            "ok": False,
            "checked_at": "",
            "current_version": current_version,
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
            "updating": False,
            "progress_pct": 0,
            "progress_text": "",
            "update_error": "",
            "restarting": False,
        }

    def update(self, info: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._info.update(info)
            return dict(self._info)

    def start_updating(self) -> None:
        with self._lock:
            self._info["updating"] = True
            self._info["progress_pct"] = 0
            self._info["progress_text"] = "正在准备下载新版本..."
            self._info["update_error"] = ""
            self._info["restarting"] = False

    def set_progress(self, pct: int, text: str) -> None:
        with self._lock:
            self._info["progress_pct"] = max(0, min(100, int(pct)))
            self._info["progress_text"] = str(text or "")

    def mark_update_failed(self, err: str) -> None:
        with self._lock:
            self._info["updating"] = False
            self._info["restarting"] = False
            self._info["update_error"] = str(err or "")

    def mark_restarting(self) -> None:
        with self._lock:
            self._info["updating"] = True
            self._info["progress_pct"] = 100
            self._info["progress_text"] = "下载完成，正在自动替换并重启，请稍候..."
            self._info["restarting"] = True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._info)


def build_state_payload(
    storage: AppStorage,
    sync_job: SyncJobState,
    update_cache: UpdateCache | None = None,
) -> dict[str, Any]:
    now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    config = storage.load_config()
    state = storage.load_state()
    include_video = bool(config.get("include_video_tasks", False))

    courses = compute_course_stats(
        state.courses,
        state.tasks,
        state.ignored_ids,
        include_video_tasks=include_video,
        now_ts=now_ts,
    )
    stats = compute_global_stats(
        state.tasks,
        state.courses,
        state.ignored_ids,
        include_video_tasks=include_video,
        now_ts=now_ts,
    )

    active_tasks: list[dict[str, Any]] = []
    ignored_tasks: list[dict[str, Any]] = []
    for t in sort_tasks(state.tasks):
        code, countdown = compute_urgency(t.deadline_ts, now_ts=now_ts)
        d = t.to_dict()
        d["urgency"] = code
        d["countdown"] = countdown
        if t.id in state.ignored_ids:
            ignored_tasks.append(d)
        else:
            active_tasks.append(d)

    return {
        "app_version": __version__,
        "changelog": CHANGELOG,
        "can_self_update": is_frozen_onefile(),
        "update_info": update_cache.snapshot() if update_cache is not None else {},
        "config": config,
        "courses": courses,
        "tasks": active_tasks,
        "ignored_tasks": ignored_tasks,
        "stats": stats,
        "meta": dict(state.meta),
        "sync_job": sync_job.snapshot(),
        "todo_md_path": str(storage.todo_md_path),
    }


def _accepts_kwarg(fn: Callable[..., Any], kwarg: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == kwarg:
            return True
    return False


def run_sync_once(
    storage: AppStorage,
    log_cb: Callable[[str], None],
    sync_fn: Callable[..., CollectedSyncBatch] = collect_yuketang,
    interactive_fallback: bool = True,
    force_visible: bool = False,
    selected_course_ids: set[str] | None = None,
) -> tuple[CollectedSyncBatch, str]:
    config = storage.load_config()
    existing_state = storage.load_state()
    kwargs: dict[str, Any] = {
        "interactive_fallback": interactive_fallback,
        "force_visible": force_visible,
    }
    if selected_course_ids is not None and _accepts_kwarg(sync_fn, "selected_course_ids"):
        kwargs["selected_course_ids"] = selected_course_ids
    batch = sync_fn(
        storage,
        config,
        existing_state,
        log_cb,
        **kwargs,
    )
    _, report = storage.mutate_state(lambda s: merge_yuketang_sync(s, batch))
    if not batch.ok:
        summary = batch.message
    elif report.courses_scanned == 0 and not batch.tasks and batch.message:
        summary = batch.message
    else:
        summary = report.summary_text()
    return batch, summary


class YuketangHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        scheduler: AutoSyncScheduler,
    ) -> None:
        self.scheduler = scheduler
        self.client_connected_event = threading.Event()
        super().__init__(server_address, handler_cls)

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()

    def server_close(self) -> None:
        if hasattr(self, "scheduler") and self.scheduler is not None:
            self.scheduler.stop()
        if hasattr(self, "_update_timer") and self._update_timer is not None:
            self._update_timer.cancel()
        super().server_close()


def create_server(
    storage: AppStorage,
    host: str | None = None,
    port: int | None = None,
    sync_fn: Callable[..., CollectedSyncBatch] | None = None,
    fetch_courses_fn: Callable[..., CollectedSyncBatch] | None = None,
    login_fn: Callable[..., tuple[bool, str]] | None = None,
    update_check_fn: Callable[[str], dict[str, Any]] | None = None,
    enable_scheduler: bool = True,
) -> YuketangHTTPServer:
    cfg = storage.load_config()
    bind_host = host if host is not None else str(cfg.get("server_host") or "127.0.0.1")
    bind_port = port if port is not None else int(cfg.get("server_port") or 8770)
    sync_job = SyncJobState()
    update_cache = UpdateCache(__version__)
    effective_sync = sync_fn or collect_yuketang
    effective_fetch_courses = fetch_courses_fn or fetch_yuketang_courses
    effective_login = login_fn or open_for_login
    effective_update_check = update_check_fn or check_latest_release

    def _start_sync_thread(
        background: bool = False,
        force_visible: bool = False,
        selected_course_ids: set[str] | None = None,
    ) -> bool:
        action = "sync:background" if background else "sync:manual"
        if not sync_job.try_start(action):
            return False

        def _worker() -> None:
            err = ""
            try:
                if background:
                    sync_job.log("后台定时同步长江雨课堂...")
                elif selected_course_ids is not None:
                    sync_job.log(
                        f"开始同步所选的 {len(selected_course_ids)} 门长江雨课堂科目..."
                    )
                else:
                    sync_job.log("开始同步长江雨课堂...")
                batch, summary = run_sync_once(
                    storage,
                    log_cb=sync_job.log,
                    sync_fn=effective_sync,
                    interactive_fallback=not background,
                    force_visible=force_visible and not background,
                    selected_course_ids=selected_course_ids,
                )
                sync_job.log(summary)
                if not batch.ok:
                    err = batch.message
            except Exception as exc:
                err = str(exc)
                sync_job.log(f"同步出错：{exc}")
            finally:
                sync_job.finish(error=err)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    scheduler = AutoSyncScheduler(storage, lambda: _start_sync_thread(background=True))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length)
            data = json.loads(body.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _check_local_origin(self) -> bool:
            """Prevent cross-site CSRF calls against the localhost API."""
            actual_port = self.server.server_address[1]
            allowed_hosts = {
                f"127.0.0.1:{actual_port}",
                f"localhost:{actual_port}",
                f"[::1]:{actual_port}",
                "127.0.0.1",
                "localhost",
            }
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            if host_hdr and host_hdr not in allowed_hosts:
                self._send_json({"error": "Forbidden host"}, status=403)
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed_origin = urlparse(origin)
                origin_host = (parsed_origin.hostname or "").lower()
                origin_port = parsed_origin.port
                if (
                    parsed_origin.scheme.lower() != "http"
                    or origin_host not in {"127.0.0.1", "localhost", "::1"}
                    or (origin_port is not None and origin_port != actual_port)
                ):
                    self._send_json({"error": "Forbidden origin"}, status=403)
                    return False
            return True

        def _serve_static(self, rel_path: str) -> None:
            static_root = STATIC_DIR.resolve()
            target = (static_root / rel_path.lstrip("/")).resolve()
            if static_root not in target.parents and target != static_root:
                self._send_json({"error": "Forbidden"}, status=403)
                return
            if not target.exists() or not target.is_file():
                self._send_json({"error": "Not found"}, status=404)
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            if ctype.startswith("text/") or ctype in {"application/javascript", "image/svg+xml"}:
                ctype += "; charset=utf-8"
            raw = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in {"/", "/index.html"}:
                self._serve_static("index.html")
                return
            if path == "/favicon.ico":
                self._serve_static("favicon.ico")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return

            if path == "/api/state":
                if hasattr(self.server, "client_connected_event"):
                    self.server.client_connected_event.set()
                self._send_json(build_state_payload(storage, sync_job, update_cache=update_cache))
                return

            if path == "/api/update-check":
                info = effective_update_check(__version__)
                snap = update_cache.update(info)
                self._send_json({**snap, "can_self_update": is_frozen_onefile()})
                return

            if path == "/api/export":
                fmt = (qs.get("format", ["markdown"])[0] or "markdown").lower()
                include_done = qs.get("include_done", ["1"])[0] in {"1", "true", "yes"}
                config = storage.load_config()
                include_video = bool(config.get("include_video_tasks", False))
                state = storage.load_state()
                stamp = datetime.now(LOCAL_TZ).strftime("%Y%m%d_%H%M")

                if fmt in {"md", "markdown"}:
                    content = render_todo_markdown(
                        state.tasks,
                        state.courses,
                        state.ignored_ids,
                        include_video_tasks=include_video,
                        include_done=include_done,
                    ).encode("utf-8")
                    ctype = "text/markdown; charset=utf-8"
                    fname = f"yuketang_todo_{stamp}.md"
                elif fmt == "csv":
                    visible = [
                        t
                        for t in state.tasks
                        if not t.archived
                        and is_task_visible_under_settings(
                            t, state.courses, state.ignored_ids, include_video
                        )
                        and (include_done or not t.is_done)
                    ]
                    content = render_csv(visible).encode("utf-8")
                    ctype = "text/csv; charset=utf-8"
                    fname = f"yuketang_todo_{stamp}.csv"
                elif fmt == "json":
                    visible = [
                        t.to_dict()
                        for t in sort_tasks(state.tasks)
                        if not t.archived
                        and is_task_visible_under_settings(
                            t, state.courses, state.ignored_ids, include_video
                        )
                        and (include_done or not t.is_done)
                    ]
                    content = json.dumps(visible, ensure_ascii=False, indent=2).encode("utf-8")
                    ctype = "application/json; charset=utf-8"
                    fname = f"yuketang_todo_{stamp}.json"
                else:
                    self._send_json({"error": f"不支持的导出格式：{fmt}"}, status=400)
                    return

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:
            if not self._check_local_origin():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except Exception:
                self._send_json({"error": "JSON 请求体无效"}, status=400)
                return

            if path == "/api/login":
                if not sync_job.try_start("login:yuketang"):
                    self._send_json({"error": "当前已有登录或同步任务正在运行，请稍候。"}, status=409)
                    return

                def _login_worker() -> None:
                    err = ""
                    try:
                        cfg_now = storage.load_config()
                        ok, msg = effective_login(cfg_now, storage, log_cb=sync_job.log)
                        sync_job.log(msg)
                        if ok:
                            storage.mutate_state(
                                lambda s: s.meta.__setitem__("auth_expired", False),
                                regenerate_todo_md=False,
                            )
                        else:
                            err = msg
                    except Exception as exc:
                        err = str(exc)
                        sync_job.log(f"登录流程异常：{exc}")
                    finally:
                        sync_job.finish(error=err)

                threading.Thread(target=_login_worker, daemon=True).start()
                self._send_json({"ok": True, "started": True})
                return

            if path == "/api/courses/fetch":
                force_visible = bool(body.get("visible", False))
                if not sync_job.try_start("fetch:courses"):
                    self._send_json({"error": "当前已有同步或登录任务正在运行，请稍候。"}, status=409)
                    return

                def _fetch_courses_worker() -> None:
                    err = ""
                    try:
                        sync_job.log("正在拉取长江雨课堂课程列表（仅获取名录，不扫描作业）...")
                        cfg_now = storage.load_config()
                        existing_now = storage.load_state()
                        batch = effective_fetch_courses(
                            storage,
                            cfg_now,
                            existing_now,
                            sync_job.log,
                            interactive_fallback=True,
                            force_visible=force_visible,
                        )
                        storage.mutate_state(
                            lambda s: merge_yuketang_courses_only(s, batch),
                            regenerate_todo_md=False,
                        )
                        if not batch.ok:
                            err = batch.message
                            sync_job.log(batch.message)
                    except Exception as exc:
                        err = str(exc)
                        sync_job.log(f"获取课程列表失败：{exc}")
                    finally:
                        sync_job.finish(error=err)

                threading.Thread(target=_fetch_courses_worker, daemon=True).start()
                self._send_json({"ok": True, "started": True})
                return

            if path == "/api/sync":
                background = bool(body.get("background", False))
                force_visible = bool(body.get("visible", False))
                selected_ids: set[str] | None = None
                update_tracked = bool(body.get("update_tracked", True))
                if "course_ids" in body and body["course_ids"] is not None:
                    raw_cids = body["course_ids"]
                    if not isinstance(raw_cids, list):
                        self._send_json({"error": "course_ids 必须为数组"}, status=400)
                        return
                    selected_ids = {str(x).strip() for x in raw_cids if str(x).strip()}
                    if not selected_ids:
                        self._send_json({"error": "请至少选择一门要同步的科目"}, status=400)
                        return

                if not _start_sync_thread(
                    background=background,
                    force_visible=force_visible,
                    selected_course_ids=selected_ids,
                ):
                    self._send_json({"error": "当前已有同步或登录任务正在运行，请稍候。"}, status=409)
                    return

                if selected_ids is not None:
                    def _apply_sync_selection(state: AppState) -> None:
                        for c in state.courses.values():
                            if update_tracked:
                                c.tracked = c.classroom_id in selected_ids
                            elif c.classroom_id in selected_ids:
                                c.tracked = True

                    storage.mutate_state(_apply_sync_selection)

                self._send_json({"ok": True, "started": True})
                return

            if path == "/api/tasks":
                title = str(body.get("title") or "").strip()
                if not title:
                    self._send_json({"error": "任务标题不能为空"}, status=400)
                    return
                course_id = str(body.get("course_id") or "").strip()
                course_name = str(body.get("course_name") or "").strip()
                category = str(body.get("category") or "线下作业").strip() or "线下作业"
                raw_url = str(body.get("url") or "").strip()
                url = sanitize_http_url(raw_url)
                if raw_url and not url:
                    self._send_json({"error": "链接仅支持 http:// 或 https:// 网址"}, status=400)
                    return
                note = str(body.get("note") or "").strip()
                raw_dl = body.get("deadline")
                auto_parse = bool(body.get("auto_parse_deadline", True))
                if raw_dl is not None and str(raw_dl).strip() != "":
                    dl_ts, dl_text = parse_deadline(raw_dl)
                elif auto_parse:
                    dl_ts, dl_text, _ = extract_deadline_from_text(title)
                else:
                    dl_ts, dl_text = None, NO_DEADLINE_TEXT

                def _create(state: AppState) -> TaskItem:
                    resolved_cid = course_id
                    resolved_cname = course_name
                    if resolved_cid and resolved_cid in state.courses:
                        resolved_cname = state.courses[resolved_cid].course_name
                    elif not resolved_cid and resolved_cname:
                        for c in state.courses.values():
                            if c.course_name == resolved_cname:
                                resolved_cid = c.classroom_id
                                break
                    if not resolved_cname:
                        resolved_cname = "其他任务"
                    ts_now = now_iso()
                    task = TaskItem(
                        id=make_custom_task_id(),
                        source="custom",
                        course_id=resolved_cid,
                        course_name=resolved_cname,
                        title=title,
                        category=category,
                        custom_deadline_ts=dl_ts,
                        custom_deadline_text=dl_text,
                        custom_deadline_override=True,
                        url=url,
                        manual_done=False,
                        note=note,
                        created_at=ts_now,
                        updated_at=ts_now,
                    )
                    state.tasks.append(task)
                    return task

                _, created = storage.mutate_state(_create)
                self._send_json({"ok": True, "task": created.to_dict()}, status=201)
                return

            if path == "/api/tasks/archive-completed":
                cfg_now = storage.load_config()
                include_video = bool(cfg_now.get("include_video_tasks", False))

                def _archive_all(state: AppState) -> int:
                    cnt = 0
                    ts_now = now_iso()
                    for t in state.tasks:
                        if (
                            not t.archived
                            and t.is_done
                            and is_task_visible_under_settings(
                                t, state.courses, state.ignored_ids, include_video
                            )
                        ):
                            t.archived = True
                            t.updated_at = ts_now
                            cnt += 1
                    return cnt

                _, archived_count = storage.mutate_state(_archive_all)
                self._send_json({"ok": True, "archived_count": archived_count})
                return

            if path.startswith("/api/tasks/") and path.endswith("/toggle"):
                task_id = unquote(path[len("/api/tasks/") : -len("/toggle")])

                def _toggle(state: AppState) -> TaskItem | None:
                    for t in state.tasks:
                        if t.id == task_id:
                            target_done = (
                                bool(body["done"]) if "done" in body else (not t.is_done)
                            )
                            ts_now = now_iso()
                            if t.source == "yuketang":
                                # Follow platform cleanly when checking a platform-completed item
                                if target_done and t.platform_done is True:
                                    t.manual_done = None
                                else:
                                    t.manual_done = target_done
                            else:
                                t.manual_done = target_done
                            t.completed_at = ts_now if target_done else ""
                            t.updated_at = ts_now
                            return t
                    return None

                _, updated = storage.mutate_state(_toggle)
                if updated is None:
                    self._send_json({"error": "未找到对应任务"}, status=404)
                    return
                self._send_json({"ok": True, "task": updated.to_dict()})
                return

            if path.startswith("/api/ignored/") and path.endswith("/restore"):
                task_id = unquote(path[len("/api/ignored/") : -len("/restore")])

                def _restore(state: AppState) -> bool:
                    if task_id in state.ignored_ids:
                        state.ignored_ids.discard(task_id)
                        return True
                    return False

                _, restored = storage.mutate_state(_restore)
                self._send_json({"ok": True, "restored": restored})
                return

            if path == "/api/courses/tracked":
                raw_ids = body.get("tracked_ids")
                if not isinstance(raw_ids, list):
                    self._send_json({"error": "tracked_ids 必须为数组"}, status=400)
                    return
                selected = {str(x).strip() for x in raw_ids if str(x).strip()}

                def _set_tracked(state: AppState) -> tuple[list[str], int]:
                    tracked_ids: list[str] = []
                    for c in state.courses.values():
                        c.tracked = c.classroom_id in selected
                        if c.tracked:
                            tracked_ids.append(c.classroom_id)
                    return tracked_ids, len(state.courses)

                _, (tracked_ids, total_count) = storage.mutate_state(_set_tracked)
                self._send_json(
                    {
                        "ok": True,
                        "tracked_ids": tracked_ids,
                        "tracked_count": len(tracked_ids),
                        "total_count": total_count,
                    }
                )
                return

            if path == "/api/courses/hide-inactive":
                days = max(1, int(body.get("days") or 180))
                cutoff_ts = int(datetime.now(LOCAL_TZ).timestamp()) - days * 86400

                def _hide_inactive(state: AppState) -> list[str]:
                    hidden_ids: list[str] = []
                    for c in state.courses.values():
                        if not c.tracked:
                            continue
                        if c.last_activity_ts is not None and c.last_activity_ts < cutoff_ts:
                            c.tracked = False
                            hidden_ids.append(c.classroom_id)
                    return hidden_ids

                _, hidden_ids = storage.mutate_state(_hide_inactive)
                self._send_json(
                    {"ok": True, "hidden_count": len(hidden_ids), "hidden_ids": hidden_ids}
                )
                return

            if path == "/api/config":
                writable_keys = ALLOWED_CONFIG_KEYS - {"server_host"}
                updates = {k: v for k, v in body.items() if k in writable_keys}
                try:
                    new_cfg = storage.save_config(updates)
                    scheduler.notify_config_changed()
                except Exception as exc:
                    self._send_json({"error": f"保存配置失败：{exc}"}, status=400)
                    return
                self._send_json({"ok": True, "config": new_cfg})
                return

            if path == "/api/meta/ack-version":
                def _ack(state: AppState) -> str:
                    state.meta["last_seen_version"] = __version__
                    return __version__

                _, ver = storage.mutate_state(_ack, regenerate_todo_md=False)
                self._send_json({"ok": True, "last_seen_version": ver})
                return

            if path == "/api/update/apply":
                if not is_frozen_onefile():
                    self._send_json(
                        {"error": "当前不是单文件 .exe 版，请点击「前往下载新版」手动下载更新。"},
                        status=400,
                    )
                    return
                exe_url = str(body.get("exe_url") or update_cache.snapshot().get("exe_url") or "").strip()
                if not validate_release_asset_url(exe_url):
                    self._send_json({"error": "未找到有效的更新包下载地址，请重新检查更新。"}, status=400)
                    return
                if not sync_job.try_start("update:apply"):
                    self._send_json({"error": "当前已有同步或更新任务正在运行，请稍候。"}, status=409)
                    return

                srv_ref = self.server
                update_cache.start_updating()

                def _update_worker() -> None:
                    err = ""
                    try:
                        def _schedule_shutdown() -> None:
                            update_cache.mark_restarting()
                            scheduler.stop()
                            threading.Timer(0.6, srv_ref.shutdown).start()

                        ok, msg = download_and_schedule_self_update(
                            exe_url,
                            log_cb=sync_job.log,
                            progress_cb=update_cache.set_progress,
                            on_ready_to_exit=_schedule_shutdown,
                        )
                        if not ok:
                            err = msg
                            update_cache.mark_update_failed(msg)
                            sync_job.log(msg)
                    except Exception as exc:
                        err = str(exc)
                        update_cache.mark_update_failed(err)
                        sync_job.log(f"自动更新异常：{exc}")
                    finally:
                        sync_job.finish(error=err)

                threading.Thread(target=_update_worker, daemon=True).start()
                self._send_json({"ok": True, "started": True})
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True})
                scheduler.stop()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_PATCH(self) -> None:
            if not self._check_local_origin():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except Exception:
                self._send_json({"error": "JSON 请求体无效"}, status=400)
                return

            if path.startswith("/api/tasks/"):
                task_id = unquote(path[len("/api/tasks/") :])

                if "url" in body:
                    raw_patch_url = str(body["url"] or "").strip()
                    if raw_patch_url and not sanitize_http_url(raw_patch_url):
                        self._send_json({"error": "链接仅支持 http:// 或 https:// 网址"}, status=400)
                        return

                def _patch_task(state: AppState) -> TaskItem | None:
                    for t in state.tasks:
                        if t.id != task_id:
                            continue
                        ts_now = now_iso()
                        if t.source == "custom":
                            if "title" in body and str(body["title"]).strip():
                                t.title = str(body["title"]).strip()
                            if "course_id" in body:
                                cid = str(body["course_id"] or "").strip()
                                t.course_id = cid
                                if cid in state.courses:
                                    t.course_name = state.courses[cid].course_name
                            if "course_name" in body:
                                cname = str(body["course_name"] or "").strip()
                                if cname:
                                    t.course_name = cname
                                    if "course_id" not in body:
                                        matched_cid = ""
                                        for c in state.courses.values():
                                            if c.course_name == cname:
                                                matched_cid = c.classroom_id
                                                break
                                        t.course_id = matched_cid
                            if "category" in body and str(body["category"]).strip():
                                t.category = str(body["category"]).strip()
                            if "url" in body:
                                t.url = sanitize_http_url(body["url"])
                            if "deadline" in body:
                                dl_ts, dl_text = parse_deadline(body["deadline"])
                                t.custom_deadline_ts = dl_ts
                                t.custom_deadline_text = dl_text
                                t.custom_deadline_override = True
                        else:
                            # Yuketang synced task: allow manual deadline override / reset
                            if body.get("reset_deadline") is True:
                                t.custom_deadline_override = False
                                t.custom_deadline_ts = None
                                t.custom_deadline_text = ""
                            elif "deadline" in body:
                                raw_dl = body["deadline"]
                                if raw_dl is None or str(raw_dl).strip() == "":
                                    t.custom_deadline_override = True
                                    t.custom_deadline_ts = None
                                    t.custom_deadline_text = NO_DEADLINE_TEXT
                                else:
                                    dl_ts, dl_text = parse_deadline(raw_dl)
                                    t.custom_deadline_override = True
                                    t.custom_deadline_ts = dl_ts
                                    t.custom_deadline_text = dl_text

                        if "note" in body:
                            t.note = str(body["note"] or "")
                        if "archived" in body:
                            t.archived = bool(body["archived"])
                        if "manual_done" in body:
                            val = body["manual_done"]
                            t.manual_done = None if val is None else bool(val)
                            t.completed_at = ts_now if t.is_done else ""
                        t.updated_at = ts_now
                        return t
                    return None

                _, patched = storage.mutate_state(_patch_task)
                if patched is None:
                    self._send_json({"error": "未找到对应任务"}, status=404)
                    return
                self._send_json({"ok": True, "task": patched.to_dict()})
                return

            if path.startswith("/api/courses/"):
                cid = unquote(path[len("/api/courses/") :])

                def _patch_course(state: AppState) -> dict[str, Any] | None:
                    c = state.courses.get(cid)
                    if c is None:
                        return None
                    if "tracked" in body:
                        c.tracked = bool(body["tracked"])
                    return c.to_dict()

                _, updated_c = storage.mutate_state(_patch_course)
                if updated_c is None:
                    self._send_json({"error": "未找到对应课程"}, status=404)
                    return
                self._send_json({"ok": True, "course": updated_c})
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_DELETE(self) -> None:
            if not self._check_local_origin():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            mode = (qs.get("mode", ["ignore"])[0] or "ignore").lower()

            if path.startswith("/api/tasks/"):
                task_id = unquote(path[len("/api/tasks/") :])

                def _delete(state: AppState) -> str | None:
                    for idx, t in enumerate(state.tasks):
                        if t.id != task_id:
                            continue
                        if t.source == "custom":
                            state.tasks.pop(idx)
                            return "deleted"
                        if mode == "archive":
                            t.archived = True
                            t.updated_at = now_iso()
                            return "archived"
                        state.ignored_ids.add(t.id)
                        return "ignored"
                    return None

                _, action_taken = storage.mutate_state(_delete)
                if action_taken is None:
                    self._send_json({"error": "未找到对应任务"}, status=404)
                    return
                self._send_json({"ok": True, "action": action_taken})
                return

            self._send_json({"error": "Not found"}, status=404)

    server = YuketangHTTPServer((bind_host, bind_port), Handler, scheduler=scheduler)
    server._update_timer = None
    if enable_scheduler:
        scheduler.start()

        def _bg_update_check() -> None:
            try:
                info = effective_update_check(__version__)
                update_cache.update(info)
            except Exception:
                pass

        timer = threading.Timer(1.5, _bg_update_check)
        timer.daemon = True
        timer.start()
        server._update_timer = timer
    return server
