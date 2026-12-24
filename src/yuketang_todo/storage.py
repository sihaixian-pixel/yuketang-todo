from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TypeVar

from .models import LOCAL_TZ, CourseMeta, TaskItem, render_todo_markdown

T = TypeVar("T")

DEFAULT_CONFIG: dict[str, Any] = {
    "yuketang_base_url": "https://changjiang.yuketang.cn",
    "browser_channel": "msedge",
    "login_timeout_seconds": 240,
    "headless_sync": True,
    "include_overdue": True,
    "include_exams": True,
    "include_video_tasks": False,
    "include_archived_courses": False,
    "auto_sync_on_startup": False,
    "auto_sync_interval_minutes": 0,
    "server_host": "127.0.0.1",
    "server_port": 8770,
}

ALLOWED_CONFIG_KEYS = set(DEFAULT_CONFIG.keys())

_SENSITIVE_KEY_RE = re.compile(
    r"cookie|token|password|passwd|secret|auth|session|csrf|jwt", re.IGNORECASE
)


def sanitize_debug_payload(obj: Any, _depth: int = 0) -> Any:
    """Recursively redact sensitive keys before writing debug snapshots."""
    if _depth > 8:
        return "<truncated>"
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                cleaned[ks] = "<redacted>"
            else:
                cleaned[ks] = sanitize_debug_payload(v, _depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_debug_payload(x, _depth + 1) for x in obj[:100]]
    if isinstance(obj, str) and len(obj) > 500:
        return obj[:500] + "...<truncated>"
    return obj


def _default_meta() -> dict[str, Any]:
    return {
        "auth_expired": False,
        "last_sync_ok": None,
        "last_sync_at": "",
        "last_sync_message": "",
        "warnings": [],
        "debug_file": "",
        "last_seen_version": "",
    }


@dataclass
class AppState:
    version: int = 1
    courses: dict[str, CourseMeta] = field(default_factory=dict)
    tasks: list[TaskItem] = field(default_factory=list)
    ignored_ids: set[str] = field(default_factory=set)
    meta: dict[str, Any] = field(default_factory=_default_meta)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "courses": {cid: c.to_dict() for cid, c in self.courses.items()},
            "tasks": [t.to_dict() for t in self.tasks],
            "ignored_ids": sorted(self.ignored_ids),
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppState":
        raw_courses = data.get("courses")
        courses: dict[str, CourseMeta] = {}
        if isinstance(raw_courses, dict):
            for cid, raw in raw_courses.items():
                if isinstance(raw, dict):
                    cm = CourseMeta.from_dict({"classroom_id": cid, **raw})
                    if cm.classroom_id:
                        courses[cm.classroom_id] = cm

        raw_tasks = data.get("tasks")
        tasks: list[TaskItem] = []
        if isinstance(raw_tasks, list):
            for raw in raw_tasks:
                if isinstance(raw, dict):
                    tasks.append(TaskItem.from_dict(raw))

        raw_ignored = data.get("ignored_ids")
        ignored_ids = (
            {str(x) for x in raw_ignored if str(x).strip()}
            if isinstance(raw_ignored, list)
            else set()
        )

        meta = _default_meta()
        if isinstance(data.get("meta"), dict):
            meta.update(data["meta"])

        return cls(
            version=int(data.get("version") or 1),
            courses=courses,
            tasks=tasks,
            ignored_ids=ignored_ids,
            meta=meta,
        )


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


class AppStorage:
    def __init__(self, root_dir: Path | str):
        self.root_dir = Path(root_dir).resolve()
        self.config_path = self.root_dir / "config.json"
        self.data_dir = self.root_dir / "data"
        self.state_path = self.data_dir / "state.json"
        self.todo_md_path = self.data_dir / "todo.md"
        self.profile_dir = self.data_dir / "browser_profile"
        self.debug_dir = self.data_dir / "debug"
        self._lock = threading.RLock()

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.debug_dir.mkdir(parents=True, exist_ok=True)

    def load_config(self) -> dict[str, Any]:
        with self._lock:
            cfg = dict(DEFAULT_CONFIG)
            if self.config_path.exists():
                try:
                    loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        for k, v in loaded.items():
                            if k in ALLOWED_CONFIG_KEYS:
                                cfg[k] = v
                except (OSError, json.JSONDecodeError, ValueError, TypeError):
                    pass
            return cfg

    def save_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.load_config()
            prev_video = bool(cfg.get("include_video_tasks", False))
            for k, v in updates.items():
                if k not in ALLOWED_CONFIG_KEYS:
                    continue
                if k == "yuketang_base_url":
                    val = str(v).strip().rstrip("/")
                    if val and not re.match(r"^https?://", val, re.IGNORECASE):
                        val = "https://" + val
                    cfg[k] = val or DEFAULT_CONFIG["yuketang_base_url"]
                elif k == "browser_channel":
                    cfg[k] = str(v).strip()
                elif k == "server_host":
                    host_val = str(v).strip()
                    if host_val not in {"127.0.0.1", "localhost", "::1"}:
                        raise ValueError("本地服务仅允许绑定本机回环地址（127.0.0.1 / localhost）")
                    cfg[k] = host_val
                elif k in {"login_timeout_seconds", "server_port", "auto_sync_interval_minutes"}:
                    iv = int(v)
                    if k == "auto_sync_interval_minutes":
                        iv = max(0, min(iv, 1440))
                    elif k == "login_timeout_seconds":
                        iv = max(30, min(iv, 900))
                    elif k == "server_port":
                        if not (1 <= iv <= 65535):
                            raise ValueError("端口号必须在 1–65535 之间")
                    cfg[k] = iv
                elif k in {
                    "headless_sync",
                    "include_overdue",
                    "include_exams",
                    "include_video_tasks",
                    "include_archived_courses",
                    "auto_sync_on_startup",
                }:
                    cfg[k] = bool(v)

            _atomic_write_text(
                self.config_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
            )
            if bool(cfg.get("include_video_tasks", False)) != prev_video and self.state_path.exists():
                state = self.load_state()
                self._write_todo_md_unlocked(state, cfg)
            return cfg

    def _backup_corrupt_state(self) -> None:
        if not self.state_path.exists():
            return
        stamp = datetime.now(LOCAL_TZ).strftime("%Y%m%d_%H%M%S")
        backup = self.data_dir / f"state.json.corrupt.{stamp}.bak"
        idx = 1
        while backup.exists():
            backup = self.data_dir / f"state.json.corrupt.{stamp}_{idx}.bak"
            idx += 1
        try:
            os.replace(self.state_path, backup)
        except OSError:
            pass

    def load_state(self) -> AppState:
        with self._lock:
            if not self.state_path.exists():
                return AppState()
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("state.json root must be an object")
                return AppState.from_dict(raw)
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                self._backup_corrupt_state()
                return AppState()

    def _write_todo_md_unlocked(self, state: AppState, config: dict[str, Any]) -> None:
        md = render_todo_markdown(
            state.tasks,
            state.courses,
            state.ignored_ids,
            include_video_tasks=bool(config.get("include_video_tasks", False)),
            include_done=True,
        )
        _atomic_write_text(self.todo_md_path, md)

    def save_state(self, state: AppState, regenerate_todo_md: bool = True) -> None:
        with self._lock:
            self.ensure_dirs()
            payload = json.dumps(state.to_dict(), ensure_ascii=False, indent=2) + "\n"
            _atomic_write_text(self.state_path, payload)
            if regenerate_todo_md:
                cfg = self.load_config()
                self._write_todo_md_unlocked(state, cfg)

    def mutate_state(
        self, fn: Callable[[AppState], T], regenerate_todo_md: bool = True
    ) -> tuple[AppState, T]:
        with self._lock:
            state = self.load_state()
            result = fn(state)
            self.save_state(state, regenerate_todo_md=regenerate_todo_md)
            return state, result

    def save_debug_snapshot(self, name: str, payload: Any) -> str:
        with self._lock:
            self.ensure_dirs()
            safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", name).strip("_") or "snapshot"
            path = self.debug_dir / f"{safe_name}.json"
            sanitized = sanitize_debug_payload(payload)
            _atomic_write_text(
                path, json.dumps(sanitized, ensure_ascii=False, indent=2) + "\n"
            )
            return str(path)
