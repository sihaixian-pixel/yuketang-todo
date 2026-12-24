# 长江雨课堂学习待办看板（Yuketang To-Do）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Windows local standalone desktop/web To-Do application for 长江雨课堂 (`https://changjiang.yuketang.cn`) that syncs course assignments/quizzes/exams (and optional video/courseware tasks) into a unified checkable To-Do list, displays per-course completion progress, automatically checks off tasks once submitted on the platform, supports manual deadline overrides that survive re-syncs, supports custom non-platform tasks, and auto-generates `data/todo.md`.

**Architecture:** Python 3.13 local HTTP server (`ThreadingHTTPServer` bound to `127.0.0.1:8770`) backed by an atomic JSON state store (`data/state.json`) and an automatic one-way Markdown generator (`data/todo.md`). Playwright reuses the local Microsoft Edge persistent profile (`data/browser_profile/`) behind a process-wide mutex to run read-only multi-layer Yuketang queries (`courses/list` -> `logs/learn` -> optional `mooc-api` `chapter`/`schedule` -> selective detail fetch -> DOM fallback), merged non-destructively via a deterministic sync state machine into a clean vanilla HTML/CSS/ES-module UI launched in an Edge `--app` window.

**Tech Stack:** Python 3.13, `uv`, `playwright` (Microsoft Edge channel `msedge`), Python stdlib (`http.server`, `dataclasses`, `threading`, `json`, `csv`), vanilla HTML5/CSS3/ES6+, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-24-yuketang-todo-design.md`

## Global Constraints

- Target directory: `C:\Users\sinzhilin\.gemini\antigravity\scratch\yuketang-todo`, Windows 10/11 (64-bit), Python 3.13 + `uv` + Microsoft Edge.
- Default platform URL: `https://changjiang.yuketang.cn` (editable in Settings); Yuketang only in v1 (no Zhihuishu or other platforms).
- Bind strictly to `127.0.0.1` (default port `8770`); no cloud backend, no external telemetry, all runtime data under `data/` (gitignored).
- Strictly read-only toward Yuketang; never bypass login/CAPTCHA/anti-bot checks; never leak Cookie/Token/Session/Password/Secret into `todo.md`, exports, or `data/debug/yuketang_raw.json`.
- Re-syncing must never overwrite custom tasks, user notes, or manually edited deadlines on synced tasks.
- Submitted tasks must transition to checked-off (`is_done=True`, `done_source="platform"`) instead of being deleted.
- Manual deadline editing applies to both custom tasks and synced Yuketang tasks, with one-click restore to the platform's original deadline.

## Review Focus

1. **Manual deadline override persistence across re-syncs:** User edits or clears the deadline of a synced Yuketang task, then runs sync again while Yuketang returns an updated/original deadline -> effective `deadline_ts`/`deadline_text` stays on the user's manual value, `platform_deadline_*` updates silently, and `reset_deadline` restores the platform deadline. (Pinned in Task 1, Task 3, Task 5.)
2. **Auto-check state machine vs manual override:** A synced task transitions `platform_done: False -> True` after the user previously set `manual_done=False` or left it `None` -> sync clears `manual_done`, marks `is_done=True`, `done_source="platform"`, records `completed_at`, and preserves `note` and `custom_deadline_*`; conversely, if `platform_done` was already `True` and user deliberately unchecked (`manual_done=False`), a subsequent sync seeing `platform_done=True` unchanged keeps the user's deliberate uncheck. (Pinned in Task 3.)
3. **Corrupt `state.json` recovery and atomic writes:** A partial write or malformed `data/state.json` never crashes server startup — `AppStorage.load_state()` backs up the corrupt file to `state.json.corrupt.<ts>.bak` and returns a clean default state, and all writes use temp-file + `os.replace`. (Pinned in Task 2.)
4. **Non-destructive filtering for hidden courses, video toggle, and archiving:** Turning `include_video_tasks` off, archiving completed tasks, or marking an old course `tracked=False` never deletes user notes, never flags excluded items as `missing_on_platform=True`, and archiving completed tasks never reduces course completion percentage. (Pinned in Task 1, Task 3, Task 5.)
5. **Background sync session expiry & frontend XSS safety:** Background/startup sync with `interactive_fallback=False` sets `meta.auth_expired=True` and pauses periodic polling without popping an Edge window; malicious HTML in Yuketang course/task titles or notes renders strictly as escaped text in the UI. (Pinned in Task 4, Task 5, Task 6.)

---

## File Map

| File | Responsibility |
|---|---|
| `pyproject.toml`, `.gitignore`, `config.json` | Project metadata (`uv`, `playwright`, `pytest`), gitignore for `data/`, default config |
| `src/yuketang_todo/models.py` | `CourseMeta`, `TaskItem`, effective deadline/done logic, deadline parser, urgency/sorting, dynamic `compute_course_stats` & `compute_global_stats`, `render_todo_markdown`, `render_csv` |
| `src/yuketang_todo/storage.py` | Thread-safe atomic `AppStorage` for `config.json`, `state.json` (with corrupt backup), auto-generated `data/todo.md`, `sanitize_debug_payload`, `save_debug_snapshot` |
| `src/yuketang_todo/sync_engine.py` | Pure `merge_yuketang_sync` state machine (cross-layer dedup, auto-check, custom deadline & note preservation, ignored/hidden course handling, `missing_on_platform`) |
| `src/yuketang_todo/browser.py` | `BROWSER_LOCK`, Playwright persistent Edge context, Yuketang login detection, visible login flow, headless-first + `interactive_fallback` helper |
| `src/yuketang_todo/collector_yuketang.py` | Pure parsers for courses, `logs/learn`, `mooc-api` `chapter`/`schedule`, DOM fallback, cross-layer merge + live `collect_yuketang` with throttled selective detail enrichment |
| `src/yuketang_todo/server.py` | `SyncJobState`, `AutoSyncScheduler`, `ThreadingHTTPServer` REST API for state/login/sync/tasks/courses/config/export/shutdown |
| `src/yuketang_todo/cli.py` | CLI subcommands (`serve`, `sync`, `login`, `--check-browser`), single-instance detection, Edge `--app` window launcher |
| `src/yuketang_todo/static/{index.html,styles.css,app.js}` | Single-page desktop/web To-Do UI (course progress sidebar, quick-add bar, urgency groups, edit modal with manual deadline & reset, settings, sync log drawer) |
| `启动雨课堂待办.bat`, `启动雨课堂待办.vbs`, `创建桌面快捷方式.ps1`, `README.md` | Windows silent/convenient launchers, desktop shortcut creator, user quickstart docs |

---

### Task 1: Project Scaffolding, Data Models, Deadline & Course Stats Engine

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `config.json`
- Create: `src/yuketang_todo/__init__.py`
- Create: `src/yuketang_todo/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Consumes: Python stdlib only (`dataclasses`, `datetime`, `hashlib`, `re`, `csv`, `io`, `uuid`).
- Produces in `yuketang_todo.models`:
  - Constants: `LOCAL_TZ`, `URGENCY_ORDER`, `URGENCY_LABELS`, `DEFAULT_CATEGORIES`, `VIDEO_CATEGORY = "视频/课件"`
  - `CourseMeta` dataclass (`classroom_id`, `course_name`, `teacher_name`, `url`, `tracked: bool = True`, `platform_archived: bool = False`, `mooc_video_done: int = 0`, `mooc_video_total: int = 0`, `last_activity_ts: int | None = None`, `last_synced_at: str = ""`) with `to_dict()` / `from_dict()`
  - `TaskItem` dataclass (`id`, `source: Literal["yuketang", "custom"]`, `course_id`, `course_name`, `raw_id`, `title`, `category`, `platform_deadline_ts`, `platform_deadline_text`, `custom_deadline_ts`, `custom_deadline_text`, `custom_deadline_override: bool`, `url`, `platform_done: bool | None`, `platform_status`, `manual_done: bool | None`, `missing_on_platform: bool`, `note`, `archived: bool`, `created_at`, `updated_at`, `completed_at`, `last_synced_at`, `extra`) with computed/synchronized properties `deadline_ts`, `deadline_text`, `is_done`, `done_source` and `to_dict()` / `from_dict()`
  - `make_yuketang_task_id(classroom_id: str, raw_id: str, title: str) -> str` (returns `"ykt:<16-hex>"`)
  - `make_custom_task_id() -> str` (returns `"custom:<12-hex>"`)
  - `normalize_title(title: str) -> str`
  - `parse_deadline(value: Any, now: int | float | datetime | None = None) -> tuple[int | None, str]`
  - `compute_urgency(deadline_ts: int | None, now_ts: int | None = None) -> tuple[str, str]`
  - `sort_tasks(tasks: list[TaskItem]) -> list[TaskItem]`
  - `compute_course_stats(courses: dict[str, CourseMeta], tasks: list[TaskItem], ignored_ids: set[str], include_video_tasks: bool, now_ts: int | None = None) -> list[dict[str, Any]]`
  - `compute_global_stats(tasks: list[TaskItem], courses: dict[str, CourseMeta], ignored_ids: set[str], include_video_tasks: bool, now_ts: int | None = None) -> dict[str, Any]`
  - `render_todo_markdown(tasks: list[TaskItem], courses: dict[str, CourseMeta], ignored_ids: set[str], include_video_tasks: bool = False, include_done: bool = True, now_ts: int | None = None) -> str`
  - `render_csv(tasks: list[TaskItem], now_ts: int | None = None) -> str`

- [ ] **Step 1: Create project scaffolding (`pyproject.toml`, `.gitignore`, `config.json`, `src/yuketang_todo/__init__.py`) and sync `uv` environment**

  - `pyproject.toml`: `name = "yuketang-todo"`, `version = "0.1.0"`, `requires-python = ">=3.10,<3.14"`, `dependencies = ["playwright>=1.45.0"]`, `[dependency-groups] dev = ["pytest>=8.0.0"]`, `[project.scripts] yuketang-todo = "yuketang_todo.cli:main"`, hatchling wheel targeting `src/yuketang_todo`.
  - `.gitignore`: ignore `data/`, `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `dist/`, `build/`.
  - `config.json`: exact defaults from spec:
    `yuketang_base_url: "https://changjiang.yuketang.cn"`, `browser_channel: "msedge"`, `login_timeout_seconds: 240`, `headless_sync: true`, `include_overdue: true`, `include_exams: true`, `include_video_tasks: false`, `include_archived_courses: false`, `auto_sync_on_startup: false`, `auto_sync_interval_minutes: 0`, `server_host: "127.0.0.1"`, `server_port: 8770`.
  - Run `uv sync` to initialize `.venv` with `playwright` and `pytest`.

- [ ] **Step 2: Write failing tests in `tests/test_models.py`**

```python
from datetime import datetime
from yuketang_todo.models import (
    LOCAL_TZ, CourseMeta, TaskItem, compute_course_stats, compute_global_stats,
    compute_urgency, make_yuketang_task_id, parse_deadline, render_csv, render_todo_markdown,
)

def test_parse_deadline_supports_epoch_iso_chinese_and_ranges():
    now = datetime(2026, 12, 24, 12, 0, tzinfo=LOCAL_TZ)
    ts_ms, txt_ms = parse_deadline(1798387140000, now=now)
    assert ts_ms == 1798387140 and txt_ms == "2026-12-27 23:59"
    ts_range, txt_range = parse_deadline("2026-12-20 08:00 ~ 2026-12-28 22:30", now=now)
    assert ts_range is not None and txt_range == "2026-12-28 22:30"
    ts_md, txt_md = parse_deadline("12月30日 18:00", now=now)
    assert ts_md is not None and txt_md == "2026-12-30 18:00"
    assert parse_deadline("不限", now=now) == (None, "无明确截止时间")

def test_task_effective_deadline_respects_manual_override_and_clear():
    t = TaskItem(
        id="ykt:1", source="yuketang", course_id="c1", course_name="有机化学",
        title="作业1", category="作业",
        platform_deadline_ts=1798387140, platform_deadline_text="2026-12-27 23:59",
    )
    assert t.deadline_ts == 1798387140
    # Manual override to new timestamp
    t.custom_deadline_override = True
    t.custom_deadline_ts = 1798200000
    t.custom_deadline_text = "2026-12-25 20:00"
    assert t.deadline_ts == 1798200000 and t.deadline_text == "2026-12-25 20:00"
    # Manual clear (explicitly no deadline despite platform deadline existing)
    t.custom_deadline_ts = None
    t.custom_deadline_text = "无明确截止时间"
    assert t.deadline_ts is None and t.deadline_text == "无明确截止时间"
    # Reset back to platform deadline
    t.custom_deadline_override = False
    assert t.deadline_ts == 1798387140 and t.deadline_text == "2026-12-27 23:59"

def test_course_stats_preserve_archived_completed_and_count_custom_pending():
    courses = {
        "c1": CourseMeta(classroom_id="c1", course_name="有机化学", mooc_video_done=9, mooc_video_total=12),
        "c2": CourseMeta(classroom_id="c2", course_name="旧课", tracked=False),
    }
    tasks = [
        TaskItem(id="ykt:1", source="yuketang", course_id="c1", course_name="有机化学", title="作业1", category="作业", platform_done=True, archived=True),
        TaskItem(id="ykt:2", source="yuketang", course_id="c1", course_name="有机化学", title="作业2", category="作业", platform_done=False),
        TaskItem(id="ykt:3", source="yuketang", course_id="c1", course_name="有机化学", title="视频1", category="视频/课件", platform_done=False),
        TaskItem(id="custom:1", source="custom", course_id="c1", course_name="有机化学", title="线下实验报告", category="线下作业", manual_done=False),
        TaskItem(id="ykt:old", source="yuketang", course_id="c2", course_name="旧课", title="旧作业", category="作业", platform_done=False),
    ]
    stats = compute_course_stats(courses, tasks, ignored_ids=set(), include_video_tasks=False, now_ts=1798100000)
    c1 = next(s for s in stats if s["classroom_id"] == "c1")
    # Archived completed yuketang homework STILL counts: 1 done / 2 total = 50%
    assert c1["hw_done"] == 1 and c1["hw_total"] == 2 and c1["progress_pct"] == 50
    # Pending badge includes yuketang undone (1) + custom undone linked to c1 (1), excludes video when off
    assert c1["pending_count"] == 2
    assert c1["video_done"] == 9 and c1["video_total"] == 12
    # Untracked course excluded from global stats
    g = compute_global_stats(tasks, courses, ignored_ids=set(), include_video_tasks=False, now_ts=1798100000)
    assert g["pending"] == 2 and g["completed_total"] == 1

def test_render_todo_markdown_and_csv_format():
    now_ts = int(datetime(2026, 12, 24, 12, 0, tzinfo=LOCAL_TZ).timestamp())
    courses = {"c1": CourseMeta(classroom_id="c1", course_name="有机化学")}
    tasks = [
        TaskItem(id="ykt:1", source="yuketang", course_id="c1", course_name="有机化学", title="作业1", category="作业", platform_deadline_ts=now_ts + 3600, platform_deadline_text="2026-12-24 13:00", platform_done=False, platform_status="未提交"),
        TaskItem(id="ykt:2", source="yuketang", course_id="c1", course_name="有机化学", title="作业0", category="作业", platform_done=True, platform_status="已提交"),
        TaskItem(id="custom:1", source="custom", course_id="", course_name="线下任务", title="交纸质报告", category="线下作业", custom_deadline_override=True, custom_deadline_ts=now_ts + 7200, custom_deadline_text="2026-12-24 14:00", manual_done=False),
    ]
    md = render_todo_markdown(tasks, courses, ignored_ids=set(), include_video_tasks=False, include_done=True, now_ts=now_ts)
    assert "- [ ] **[雨课堂]** 有机化学 · 作业：作业1" in md
    assert "- [ ] **[自定义]** 线下任务 · 线下作业：交纸质报告" in md
    assert "- [x] **[雨课堂]** 有机化学 · 作业：作业0" in md and "雨课堂已提交" in md
    csv_out = render_csv(tasks, now_ts=now_ts)
    assert csv_out.startswith("\ufeff") and "作业1" in csv_out and "交纸质报告" in csv_out
```

- [ ] **Step 3: Run test to verify it fails**

  Run: `uv run pytest tests/test_models.py -v`
  Expected: FAIL (`ModuleNotFoundError: No module named 'yuketang_todo.models'`)

- [ ] **Step 4: Implement `src/yuketang_todo/models.py`**

  Implement `CourseMeta`, `TaskItem` (computing `deadline_ts`/`deadline_text`/`is_done`/`done_source` cleanly via properties AND emitting them in `to_dict()`), `parse_deadline`, `compute_urgency`, `sort_tasks`, `compute_course_stats`, `compute_global_stats`, `render_todo_markdown`, and `render_csv`. Exclude tasks in `ignored_ids`, tasks belonging to `tracked=False` courses, and (when `include_video_tasks=False`) tasks with `category == VIDEO_CATEGORY` from active counts and `todo.md`, while keeping `archived=True` completed Yuketang homework inside `hw_done`/`hw_total`/`progress_pct` so archiving never lowers course progress.

- [ ] **Step 5: Run tests and verify pass**

  Run: `uv run pytest tests/test_models.py -v`
  Expected: PASS (all tests green)

- [ ] **Step 6: Commit**

```powershell
git add pyproject.toml .gitignore config.json docs/ src/yuketang_todo/__init__.py src/yuketang_todo/models.py tests/test_models.py uv.lock
git commit -m "feat: scaffold project and implement core todo and course-progress models"
```

---

### Task 2: Atomic Storage, Config, Auto-`todo.md` & Debug Sanitization

**Files:**
- Create: `src/yuketang_todo/storage.py`
- Test: `tests/test_storage.py`

**Interfaces:**
- Consumes from Task 1 (`yuketang_todo.models`): `CourseMeta`, `TaskItem`, `render_todo_markdown`.
- Produces in `yuketang_todo.storage`:
  - `DEFAULT_CONFIG: dict[str, Any]`, `ALLOWED_CONFIG_KEYS: set[str]`
  - `sanitize_debug_payload(obj: Any, _depth: int = 0) -> Any`
  - `AppState` dataclass (`version: int`, `courses: dict[str, CourseMeta]`, `tasks: list[TaskItem]`, `ignored_ids: set[str]`, `meta: dict[str, Any]`)
  - `AppStorage(root_dir: Path | str)`:
    - Properties/paths: `config_path`, `data_dir`, `state_path`, `todo_md_path`, `profile_dir`, `debug_dir`
    - `ensure_dirs() -> None`
    - `load_config() -> dict[str, Any]`
    - `save_config(updates: dict[str, Any]) -> dict[str, Any]`
    - `load_state() -> AppState` (backs up corrupt `state.json` to `state.json.corrupt.<stamp>.bak` and returns fresh `AppState`)
    - `save_state(state: AppState, regenerate_todo_md: bool = True) -> None` (atomic temp-file + `os.replace` under internal `threading.RLock`, automatically rewrites `data/todo.md`)
    - `mutate_state(fn: Callable[[AppState], T]) -> tuple[AppState, T]` (serialized read-modify-write under `RLock`)
    - `save_debug_snapshot(name: str, payload: Any) -> str`

- [ ] **Step 1: Write failing tests in `tests/test_storage.py`**

```python
import json
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.storage import AppState, AppStorage, sanitize_debug_payload

def test_storage_atomic_save_and_auto_todo_md(tmp_path):
    st = AppStorage(tmp_path)
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")},
        tasks=[TaskItem(id="custom:1", source="custom", course_id="c1", course_name="有机化学", title="纸质作业", category="线下作业", manual_done=False)],
    )
    st.save_state(state)
    assert st.state_path.exists() and st.todo_md_path.exists()
    assert "- [ ] **[自定义]** 有机化学 · 线下作业：纸质作业" in st.todo_md_path.read_text(encoding="utf-8")
    reloaded = st.load_state()
    assert len(reloaded.tasks) == 1 and reloaded.tasks[0].title == "纸质作业"

def test_storage_recovers_from_corrupt_state_json(tmp_path):
    st = AppStorage(tmp_path)
    st.ensure_dirs()
    st.state_path.write_text("{broken json", encoding="utf-8")
    loaded = st.load_state()
    assert loaded.tasks == [] and loaded.courses == {}
    backups = list(st.data_dir.glob("state.json.corrupt.*.bak"))
    assert len(backups) == 1

def test_sanitize_debug_payload_redacts_secrets():
    raw = {"cookie": "sid=abc", "nested": {"access_token": "xyz", "csrftoken": "123", "title": "作业1", "Authorization": "Bearer 9"}}
    clean = sanitize_debug_payload(raw)
    assert clean["cookie"] == "<redacted>"
    assert clean["nested"]["access_token"] == "<redacted>"
    assert clean["nested"]["csrftoken"] == "<redacted>"
    assert clean["nested"]["Authorization"] == "<redacted>"
    assert clean["nested"]["title"] == "作业1"

def test_save_config_validates_types_and_regenerates_todo_on_video_toggle(tmp_path):
    st = AppStorage(tmp_path)
    cfg = st.save_config({"yuketang_base_url": "https://changjiang.yuketang.cn/", "server_port": "8775", "include_video_tasks": True, "auto_sync_interval_minutes": 30})
    assert cfg["yuketang_base_url"] == "https://changjiang.yuketang.cn"
    assert cfg["server_port"] == 8775 and cfg["include_video_tasks"] is True and cfg["auto_sync_interval_minutes"] == 30
```

- [ ] **Step 2: Run test to verify it fails**

  Run: `uv run pytest tests/test_storage.py -v`
  Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `src/yuketang_todo/storage.py`**

  Use an internal `threading.RLock`, write temp files in the same directory (`state.json.tmp`) before `os.replace()` for Windows-safe atomic replacement, regenerate `data/todo.md` on `save_state()` and when `save_config()` changes `include_video_tasks`, and redact keys matching `cookie|token|password|secret|auth|session` (case-insensitive).

- [ ] **Step 4: Run tests and verify pass**

  Run: `uv run pytest tests/test_storage.py -v`
  Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/yuketang_todo/storage.py tests/test_storage.py
git commit -m "feat: add atomic state storage, auto todo.md generation, and debug redaction"
```

---

### Task 3: Incremental Sync Merge Engine (Auto-Check, Deadline Preservation, Missing/Hidden Semantics)

**Files:**
- Create: `src/yuketang_todo/sync_engine.py`
- Test: `tests/test_sync_engine.py`

**Interfaces:**
- Consumes from Task 1 & 2: `CourseMeta`, `TaskItem`, `AppState`, `normalize_title`, `LOCAL_TZ`.
- Produces in `yuketang_todo.sync_engine`:
  - `CollectedSyncBatch` dataclass (`ok: bool`, `message: str`, `courses: list[CourseMeta]`, `scanned_course_ids: set[str]`, `tasks: list[TaskItem]`, `warnings: list[str]`, `debug_file: str = ""`, `auth_expired: bool = False`, `synced_at: str`)
  - `MergeReport` dataclass (`courses_scanned: int`, `added: int`, `updated: int`, `auto_completed: int`, `missing_marked: int`, `skipped_ignored: int`)
  - `merge_yuketang_sync(state: AppState, batch: CollectedSyncBatch) -> MergeReport`

- [ ] **Step 1: Write failing tests in `tests/test_sync_engine.py`**

```python
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.storage import AppState
from yuketang_todo.sync_engine import CollectedSyncBatch, merge_yuketang_sync

def test_auto_check_on_platform_transition_preserves_note_and_custom_deadline():
    existing = TaskItem(
        id="ykt:abc", source="yuketang", course_id="c1", course_name="有机化学",
        raw_id="hw1", title="第1章作业", category="作业",
        platform_deadline_ts=1798387140, platform_deadline_text="2026-12-27 23:59",
        custom_deadline_override=True, custom_deadline_ts=1798200000, custom_deadline_text="2026-12-25 20:00",
        platform_done=False, platform_status="未提交", manual_done=False, note="记得拍照上传",
    )
    custom = TaskItem(id="custom:1", source="custom", course_id="c1", course_name="有机化学", title="线下实验", category="线下作业", manual_done=False)
    state = AppState(courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")}, tasks=[existing, custom])

    incoming = TaskItem(
        id="ykt:abc", source="yuketang", course_id="c1", course_name="有机化学",
        raw_id="hw1", title="第1章作业", category="作业",
        platform_deadline_ts=1798473540, platform_deadline_text="2026-12-28 23:59",
        platform_done=True, platform_status="已提交",
    )
    report = merge_yuketang_sync(state, CollectedSyncBatch(
        ok=True, message="ok", courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
        scanned_course_ids={"c1"}, tasks=[incoming], warnings=[],
    ))
    assert report.auto_completed == 1
    merged = next(t for t in state.tasks if t.id == "ykt:abc")
    assert merged.is_done is True and merged.done_source == "platform" and merged.manual_done is None and merged.completed_at != ""
    assert merged.note == "记得拍照上传"
    # Manual deadline preserved while platform_deadline updates silently
    assert merged.deadline_ts == 1798200000 and merged.platform_deadline_ts == 1798473540
    # Custom task untouched
    assert any(t.id == "custom:1" for t in state.tasks)

def test_deliberate_manual_uncheck_on_already_done_platform_item_is_respected():
    existing = TaskItem(
        id="ykt:abc", source="yuketang", course_id="c1", course_name="有机化学",
        raw_id="hw1", title="作业1", category="作业",
        platform_done=True, platform_status="已提交", manual_done=False,
    )
    state = AppState(courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")}, tasks=[existing])
    incoming = TaskItem(
        id="ykt:abc", source="yuketang", course_id="c1", course_name="有机化学",
        raw_id="hw1", title="作业1", category="作业", platform_done=True, platform_status="已提交",
    )
    report = merge_yuketang_sync(state, CollectedSyncBatch(
        ok=True, message="ok", courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
        scanned_course_ids={"c1"}, tasks=[incoming], warnings=[],
    ))
    assert report.auto_completed == 0
    assert state.tasks[0].is_done is False and state.tasks[0].manual_done is False

def test_dom_fallback_title_matching_avoids_duplicate_and_hidden_course_not_marked_missing():
    t_api = TaskItem(id="ykt:api1", source="yuketang", course_id="c1", course_name="有机化学", raw_id="99", title="第2章 测验", category="测验", platform_done=False)
    t_hidden = TaskItem(id="ykt:old1", source="yuketang", course_id="c2", course_name="旧课", raw_id="1", title="旧作业", category="作业", platform_done=False)
    state = AppState(
        courses={
            "c1": CourseMeta(classroom_id="c1", course_name="有机化学", tracked=True),
            "c2": CourseMeta(classroom_id="c2", course_name="旧课", tracked=False),
        },
        tasks=[t_api, t_hidden],
        ignored_ids={"ykt:ign"},
    )
    t_dom = TaskItem(id="ykt:dom1", source="yuketang", course_id="c1", course_name="有机化学", raw_id="dom", title="第2章测验", category="测验", platform_done=True, platform_status="已完成")
    t_ign = TaskItem(id="ykt:ign", source="yuketang", course_id="c1", course_name="有机化学", raw_id="ign", title="不要的任务", category="作业", platform_done=False)
    report = merge_yuketang_sync(state, CollectedSyncBatch(
        ok=True, message="ok",
        courses=[CourseMeta(classroom_id="c1", course_name="有机化学"), CourseMeta(classroom_id="c2", course_name="旧课")],
        scanned_course_ids={"c1"},
        tasks=[t_dom, t_ign],
        warnings=[],
    ))
    assert len(state.tasks) == 2  # matched existing t_api by normalized title, skipped t_ign
    assert report.skipped_ignored == 1 and report.auto_completed == 1
    assert state.tasks[0].id == "ykt:api1" and state.tasks[0].is_done is True
    # Untracked course c2 preserved tracked=False and its task NOT marked missing_on_platform
    assert state.courses["c2"].tracked is False
    assert state.tasks[1].missing_on_platform is False
```

- [ ] **Step 2: Run test to verify it fails**

  Run: `uv run pytest tests/test_sync_engine.py -v`
  Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `src/yuketang_todo/sync_engine.py`**

  Match incoming Yuketang items against existing Yuketang items by: (1) exact `id`, (2) `(course_id, raw_id)` when `raw_id` is non-empty and not `"dom"`, (3) `(course_id, normalize_title(title))`. Preserve `tracked` flag on existing courses, skip `ignored_ids`, transition `platform_done: False -> True` cleanly by resetting `manual_done = None` and setting `completed_at`, preserve `note` / `archived` / `custom_deadline_*`, mark `missing_on_platform = True` ONLY for previously non-missing, unfinished Yuketang tasks whose `course_id` is in `batch.scanned_course_ids` and whose matched key was absent from `batch.tasks`, and update `state.meta`.

- [ ] **Step 4: Run tests and verify pass**

  Run: `uv run pytest tests/test_sync_engine.py -v`
  Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/yuketang_todo/sync_engine.py tests/test_sync_engine.py
git commit -m "feat: implement incremental sync merge engine with auto-check and deadline preservation"
```

---

### Task 4: Persistent Edge Session & Multi-Layer Yuketang Collector

**Files:**
- Create: `src/yuketang_todo/browser.py`
- Create: `src/yuketang_todo/collector_yuketang.py`
- Test: `tests/test_collector_yuketang.py`

**Interfaces:**
- Consumes from Task 1, 2, 3: `CourseMeta`, `TaskItem`, `make_yuketang_task_id`, `normalize_title`, `parse_deadline`, `VIDEO_CATEGORY`, `AppStorage`, `CollectedSyncBatch`.
- Produces in `yuketang_todo.browser`:
  - `BROWSER_LOCK: threading.Lock`
  - `open_persistent_context(storage: AppStorage, config: dict[str, Any], log_cb: LogFn | None = None, headless: bool = False) -> Iterator[BrowserContext]`
  - `get_primary_page(context: BrowserContext) -> Page`
  - `is_yuketang_logged_in(page: Page) -> bool`
  - `wait_for_yuketang_login(page: Page, timeout_seconds: int, log_cb: LogFn) -> bool`
  - `open_for_login(config: dict[str, Any], storage: AppStorage, log_cb: LogFn | None = None) -> tuple[bool, str]`
- Produces in `yuketang_todo.collector_yuketang`:
  - Pure parsers (unit-tested without network):
    - `parse_yuketang_courses(payload: dict[str, Any], base_url: str, include_archived: bool = False) -> list[CourseMeta]`
    - `classify_activity(act_type: int | None, title: str, raw: dict[str, Any]) -> str | None`
    - `evaluate_completion(raw: dict[str, Any]) -> tuple[bool | None, str]`
    - `parse_learn_activities(activities: list[dict[str, Any]], course: CourseMeta, base_url: str, include_exams: bool = True, now_ts: int | None = None) -> list[TaskItem]`
    - `parse_mooc_chapters_and_schedule(chapter_payload: dict[str, Any], schedule_payload: dict[str, Any], course: CourseMeta, base_url: str, now_ts: int | None = None) -> tuple[list[TaskItem], int, int]` (returns `(leaf_tasks, video_done, video_total)`)
    - `merge_course_layers(learn_tasks: list[TaskItem], mooc_tasks: list[TaskItem]) -> list[TaskItem]`
    - `parse_dom_rows(rows: list[dict[str, Any]], course: CourseMeta, base_url: str, include_exams: bool = True, now_ts: int | None = None) -> list[TaskItem]`
  - Live orchestrator:
    - `collect_yuketang(storage: AppStorage, config: dict[str, Any], existing_state: AppState, log_cb: LogFn, interactive_fallback: bool = True, force_visible: bool = False) -> CollectedSyncBatch`

- [ ] **Step 1: Write failing unit tests in `tests/test_collector_yuketang.py`**

```python
from yuketang_todo.collector_yuketang import (
    classify_activity, evaluate_completion, merge_course_layers,
    parse_dom_rows, parse_learn_activities, parse_mooc_chapters_and_schedule,
    parse_yuketang_courses,
)
from yuketang_todo.models import CourseMeta

def test_parse_courses_and_activity_classification():
    payload = {"data": {"list": [
        {"classroom_id": 101, "course": {"name": "有机化学"}, "teacher": {"name": "王老师"}, "is_archive": False},
        {"classroom_id": 102, "course": {"name": "旧课"}, "is_archive": True},
    ]}}
    courses = parse_yuketang_courses(payload, "https://changjiang.yuketang.cn", include_archived=False)
    assert len(courses) == 1 and courses[0].classroom_id == "101" and courses[0].course_name == "有机化学"
    assert classify_activity(15, "放假通知", {}) is None  # announcement ignored
    assert classify_activity(17, "第一章视频", {}) == "视频/课件"
    assert classify_activity(19, "第一章作业", {}) == "作业"
    assert classify_activity(2, "第一章PPT", {"problem_count": 5}) == "作业"  # PPT with embedded quiz

def test_parse_learn_activities_keeps_both_done_and_undone():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    acts = [
        {"type": 19, "title": "作业1", "courseware_id": "w1", "is_finished": True, "deadline": 1798387140000},
        {"type": 19, "title": "作业2", "courseware_id": "w2", "completed_count": 2, "total_count": 5, "deadline": 1798473540000},
        {"type": 17, "title": "视频1", "courseware_id": "v1", "completion": 1.0},
    ]
    tasks = parse_learn_activities(acts, course, "https://changjiang.yuketang.cn")
    assert len(tasks) == 3  # done items AND videos are preserved (not discarded!)
    by_raw = {t.raw_id: t for t in tasks}
    assert by_raw["w1"].platform_done is True and by_raw["w1"].platform_status == "已完成"
    assert by_raw["w2"].platform_done is False and "2/5" in by_raw["w2"].platform_status
    assert by_raw["v1"].category == "视频/课件" and by_raw["v1"].platform_done is True

def test_mooc_chapters_schedule_and_cross_layer_dedup():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    chapters = {"data": {"course_chapter": [{"section_leaf_list": [
        {"id": 1001, "name": "1.1 绪论视频", "leaf_type": 0},
        {"id": 1002, "name": "1.2 反应机理视频", "leaf_type": 0},
        {"id": 2001, "name": "作业1", "leaf_type": 6},
    ]}]}}
    schedule = {"data": {"leaf_schedules": {
        "1001": {"status": 1, "score": 1},
        "1002": {"status": 0},
        "2001": {"status": 1},
    }}}
    mooc_tasks, v_done, v_total = parse_mooc_chapters_and_schedule(chapters, schedule, course, "https://changjiang.yuketang.cn")
    assert v_done == 1 and v_total == 2
    learn_tasks = parse_learn_activities(
        [{"type": 19, "title": "作业1", "courseware_id": "w1", "is_finished": False}],
        course, "https://changjiang.yuketang.cn",
    )
    merged = merge_course_layers(learn_tasks, mooc_tasks)
    hw_items = [t for t in merged if t.category == "作业"]
    # Deduplicated: single "作业1" card, enriched with platform_done=True from schedule!
    assert len(hw_items) == 1 and hw_items[0].platform_done is True

def test_parse_dom_rows_captures_both_done_and_undone():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    rows = [
        {"text": "第一章测验\n截止时间：2026-12-28 23:59\n未提交", "href": "/v2/web/studentLog/101"},
        {"text": "绪论作业\n已完成", "href": "/v2/web/studentLog/101"},
    ]
    tasks = parse_dom_rows(rows, course, "https://changjiang.yuketang.cn")
    assert len(tasks) == 2
    assert any(t.title == "绪论作业" and t.platform_done is True for t in tasks)
    assert any(t.title == "第一章测验" and t.platform_done is False for t in tasks)
```

- [ ] **Step 2: Run test to verify it fails**

  Run: `uv run pytest tests/test_collector_yuketang.py -v`
  Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `src/yuketang_todo/browser.py` and `src/yuketang_todo/collector_yuketang.py`**

  - `browser.py`: `BROWSER_LOCK`, persistent Edge launch with fallback `["msedge", "chrome", None]`, `is_yuketang_logged_in` probing `/v2/api/web/courses/list?identity=2` with `xtbz` in `['ykt', 'cloud']`, `wait_for_yuketang_login`, `open_for_login`.
  - `collector_yuketang.py`:
    - Pure parsers passing all tests above (retaining completed items and videos!).
    - Live `collect_yuketang`:
      1. If `config["headless_sync"]` and not `force_visible`, try headless Edge first. If `is_yuketang_logged_in` returns `False`:
         - When `interactive_fallback=False` (background/startup sync): return `CollectedSyncBatch(ok=False, auth_expired=True, message="雨课堂登录已过期，请点击重新登录")` immediately without popping any browser window!
         - When `interactive_fallback=True` (manual sync): close headless context, reopen visible Edge (`headless=False`), call `wait_for_yuketang_login`, and continue scanning.
      2. Fetch `/v2/api/web/courses/list?identity=2`, skip courses marked `tracked=False` in `existing_state.courses`.
      3. For each tracked course: paginate `/v2/api/web/logs/learn/{cid}?actype=-1&page={p}&offset=20&sort=-1` (respecting `has_more`, max 30 pages), probe `/v2/api/web/classrooms/{cid}?role=5` + MOOC `chapter`/`schedule` (gracefully catching non-MOOC courses), selectively enrich up to 30 ambiguous/missing-deadline items that are NOT already `platform_done=True` in `existing_state` (0.2s throttle), and run DOM fallback on `/v2/web/studentLog/{cid}` ONLY when API returned 0 tasks for that course.
      4. Save sanitized debug snapshot via `storage.save_debug_snapshot("yuketang_raw", ...)`.

- [ ] **Step 4: Run tests and verify pass**

  Run: `uv run pytest tests/test_collector_yuketang.py -v`
  Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/yuketang_todo/browser.py src/yuketang_todo/collector_yuketang.py tests/test_collector_yuketang.py
git commit -m "feat: implement persistent Edge session manager and multi-layer Yuketang collector"
```

---

### Task 5: Local HTTP Server, REST API, Auto-Sync Scheduler & CLI

**Files:**
- Create: `src/yuketang_todo/server.py`
- Create: `src/yuketang_todo/cli.py`
- Test: `tests/test_server_api.py`

**Interfaces:**
- Consumes from Task 1–4: `models.*`, `storage.AppStorage`, `sync_engine.merge_yuketang_sync`, `browser.open_for_login`, `collector_yuketang.collect_yuketang`.
- Produces in `yuketang_todo.server`:
  - `SyncJobState` (thread-safe status/action/logs/last_error snapshot)
  - `AutoSyncScheduler` (background daemon timer polling `config["auto_sync_interval_minutes"]`, strictly calling sync with `interactive_fallback=False`, auto-pausing whenever `state.meta["auth_expired"]` is `True` and resuming once login succeeds)
  - `create_server(storage: AppStorage, host: str | None = None, port: int | None = None, sync_fn: Callable | None = None, login_fn: Callable | None = None) -> ThreadingHTTPServer` (injectable `sync_fn`/`login_fn` for fast deterministic API testing)
- Produces in `yuketang_todo.cli`:
  - `main(argv: list[str] | None = None) -> int` (`serve`, `sync`, `login`, `--check-browser`), single-instance check against `/api/state`, Edge `--app=<url>` window launcher.

- [ ] **Step 1: Write failing integration tests in `tests/test_server_api.py`**

```python
import json, threading, urllib.request, urllib.error
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppStorage
from yuketang_todo.sync_engine import CollectedSyncBatch

def _req(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")

def test_full_task_crud_manual_deadline_override_and_reset(tmp_path):
    st = AppStorage(tmp_path)
    def fake_sync(storage, config, state, log_cb, interactive_fallback=True, force_visible=False):
        return CollectedSyncBatch(
            ok=True, message="同步完成",
            courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
            scanned_course_ids={"c1"},
            tasks=[TaskItem(
                id="ykt:1", source="yuketang", course_id="c1", course_name="有机化学",
                raw_id="r1", title="作业1", category="作业",
                platform_deadline_ts=1798387140, platform_deadline_text="2026-12-27 23:59",
                platform_done=False, platform_status="未提交",
            )],
            warnings=[],
        )
    srv = create_server(st, host="127.0.0.1", port=0, sync_fn=fake_sync)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Create custom task
        code, raw = _req(f"{base}/api/tasks", "POST", {"title": "线下实验报告", "course_name": "有机化学", "deadline": "2026-12-26 18:00", "note": "带封面"})
        assert code == 201
        cid = json.loads(raw)["task"]["id"]
        # Toggle custom task
        code, _ = _req(f"{base}/api/tasks/{cid}/toggle", "POST", {"done": True})
        assert code == 200
        # Trigger sync (wait briefly for bg thread)
        code, _ = _req(f"{base}/api/sync", "POST", {})
        assert code == 200
        import time
        for _ in range(30):
            _, sraw = _req(f"{base}/api/state")
            if json.loads(sraw)["sync_job"]["status"] == "idle":
                break
            time.sleep(0.05)
        # Manually edit deadline of synced Yuketang task
        code, raw = _req(f"{base}/api/tasks/ykt:1", "PATCH", {"deadline": "2026-12-25 20:00", "note": "提前写完"})
        assert code == 200
        edited = json.loads(raw)["task"]
        assert edited["custom_deadline_override"] is True and edited["deadline_text"] == "2026-12-25 20:00" and edited["note"] == "提前写完"
        # Reset deadline back to platform deadline
        code, raw = _req(f"{base}/api/tasks/ykt:1", "PATCH", {"reset_deadline": True})
        assert code == 200
        reset = json.loads(raw)["task"]
        assert reset["custom_deadline_override"] is False and reset["deadline_text"] == "2026-12-27 23:59"
        # Archive completed + ignore & restore + course hide + export
        code, _ = _req(f"{base}/api/tasks/archive-completed", "POST", {})
        assert code == 200
        code, _ = _req(f"{base}/api/tasks/ykt:1?mode=ignore", "DELETE")
        assert code == 200
        code, _ = _req(f"{base}/api/ignored/ykt:1/restore", "POST", {})
        assert code == 200
        code, _ = _req(f"{base}/api/courses/c1", "PATCH", {"tracked": False})
        assert code == 200
        code, md = _req(f"{base}/api/export?format=markdown&include_done=1")
        assert code == 200 and "# 学习待办清单" in md
        # Delete custom task permanently
        code, _ = _req(f"{base}/api/tasks/{cid}", "DELETE")
        assert code == 200
    finally:
        srv.shutdown(); srv.server_close()

def test_background_sync_auth_expired_sets_flag_without_interactive_fallback(tmp_path):
    st = AppStorage(tmp_path)
    called_flags = []
    def expired_sync(storage, config, state, log_cb, interactive_fallback=True, force_visible=False):
        called_flags.append(interactive_fallback)
        return CollectedSyncBatch(ok=False, message="雨课堂登录已过期，请点击重新登录", courses=[], scanned_course_ids=set(), tasks=[], warnings=[], auth_expired=True)
    srv = create_server(st, host="127.0.0.1", port=0, sync_fn=expired_sync)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    try:
        code, _ = _req(f"http://127.0.0.1:{port}/api/sync", "POST", {"background": True})
        assert code == 200
        import time
        for _ in range(30):
            _, sraw = _req(f"http://127.0.0.1:{port}/api/state")
            payload = json.loads(sraw)
            if payload["sync_job"]["status"] == "idle":
                assert called_flags == [False]
                assert payload["meta"]["auth_expired"] is True
                break
            time.sleep(0.05)
    finally:
        srv.shutdown(); srv.server_close()
```

- [ ] **Step 2: Run test to verify it fails**

  Run: `uv run pytest tests/test_server_api.py -v`
  Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `src/yuketang_todo/server.py` and `src/yuketang_todo/cli.py`**

  Implement all endpoints listed in Spec Section 6.4 (including `PATCH /api/tasks/{id}` handling `deadline` / `reset_deadline`, `POST /api/courses/hide-inactive`, `POST /api/tasks/archive-completed`, `POST /api/ignored/{id}/restore`, `GET /api/export`), plus `AutoSyncScheduler` that sleeps cleanly on an `Event` and skips/pauses when `meta.auth_expired` is `True`. Implement `cli.py` with single-instance detection and Edge `--app` launch.

- [ ] **Step 4: Run tests and verify pass**

  Run: `uv run pytest tests/test_server_api.py -v`
  Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/yuketang_todo/server.py src/yuketang_todo/cli.py tests/test_server_api.py
git commit -m "feat: add local HTTP REST API, background sync scheduler, and CLI entry"
```

---

### Task 6: Frontend Web UI, Windows Silent Launchers & End-to-End Verification

**Files:**
- Create: `src/yuketang_todo/static/index.html`
- Create: `src/yuketang_todo/static/styles.css`
- Create: `src/yuketang_todo/static/app.js`
- Create: `启动雨课堂待办.bat`
- Create: `启动雨课堂待办.vbs`
- Create: `创建桌面快捷方式.ps1`
- Create: `README.md`
- Test: `tests/test_frontend_smoke.py`

**Interfaces:**
- Consumes Task 5 HTTP endpoints (`/api/state`, `/api/login`, `/api/sync`, `/api/tasks*`, `/api/courses*`, `/api/ignored/*`, `/api/config`, `/api/export`, `/api/shutdown`).
- Produces complete interactive desktop/web UI:
  - Header bar: brand title, last sync time, `[登录雨课堂]`, `[一键同步]`, `[设置]`, `[退出]`.
  - Auth-expired banner (shown automatically when `meta.auth_expired === true`).
  - Top metric strip: pending, due in 24h, overdue, completed (with auto-checked count), overall course completion %.
  - Left sidebar (Course Progress):「全部待办」「仅看自定义任务」+ per-course cards with progress bar (`hw_done/hw_total · pct%`), secondary video progress line (`视频 X/Y`), pending badge, quick link `↗`, and「管理课程」modal (toggle `tracked` per course +「一键隐藏 180 天无活动旧课」).
  - Main workspace:
    - Inline quick-add bar: title input + course selector (existing courses +「自定义/其他」) + `datetime-local` deadline + Enter/`添加`.
    - Filter toolbar: view tabs (`待办` / `已完成` / `已归档` / `全部`), source filter (`全部` / `雨课堂` / `自定义`), category filter, search input, toggle「显示已逾期」, one-click「归档已完成」,「复制 Markdown」, export menu (`.md` / `.csv` / `.json`).
    - Urgency-grouped To-Do cards: accessible checkbox, distinct status pills (`雨课堂已提交` / `手动勾选` / `已改时间` / `平台未再出现`), course & category tags, live countdown, note preview, direct link `去雨课堂 ↗`, Edit button (`✎`), Archive/Ignore/Delete actions.
    - Edit modal: for synced tasks allows editing **deadline** (`datetime-local`, clear button, and one-click「恢复平台原时间」showing original `platform_deadline_text`) + **note** + archive/ignore; for custom tasks allows editing all fields + permanent delete.
    - Settings modal: Yuketang domain (default `https://changjiang.yuketang.cn`), `headless_sync`, `include_video_tasks`, `include_exams`, `include_archived_courses`, `auto_sync_on_startup`, `auto_sync_interval_minutes`, plus「已忽略任务」list with one-click「恢复」.
    - Collapsible live sync log drawer while login/sync is running.
  - Strict XSS safety: construct dynamic cards/options with `textContent` / safe escape helper (never inject raw platform strings into unescaped HTML).

- [ ] **Step 1: Write failing smoke test in `tests/test_frontend_smoke.py`**

```python
import threading, urllib.request
from playwright.sync_api import sync_playwright
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppState, AppStorage

def test_frontend_renders_todos_escapes_xss_and_edits_deadline(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="<img src=x onerror=window.__xss=1>有机化学")},
        tasks=[
            TaskItem(
                id="ykt:1", source="yuketang", course_id="c1",
                course_name="<img src=x onerror=window.__xss=1>有机化学",
                raw_id="r1", title="<b>第一章作业</b>", category="作业",
                platform_deadline_ts=1798387140, platform_deadline_text="2026-12-27 23:59",
                platform_done=False, platform_status="未提交",
            ),
        ],
    ))
    srv = create_server(st, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector(".task-card")
            # XSS must NOT execute
            assert page.evaluate("() => Boolean(window.__xss)") is False
            assert "<b>第一章作业</b>" in page.locator(".task-title").first.inner_text()
            # Quick-add custom task via UI
            page.fill("#quick-title", "纸质实验报告")
            page.click("#quick-add-btn")
            page.wait_for_selector("text=纸质实验报告")
            # Open edit modal for synced task and edit deadline
            page.locator('.task-card[data-id="ykt:1"] .btn-edit').click()
            page.fill("#edit-deadline", "2026-12-25T20:00")
            page.click("#edit-save-btn")
            page.wait_for_selector('.task-card[data-id="ykt:1"] .badge-custom-time')
            browser.close()
        reloaded = st.load_state()
        ykt = next(t for t in reloaded.tasks if t.id == "ykt:1")
        assert ykt.custom_deadline_override is True and ykt.deadline_text == "2026-12-25 20:00"
        assert any(t.source == "custom" and t.title == "纸质实验报告" for t in reloaded.tasks)
    finally:
        srv.shutdown(); srv.server_close()
```

- [ ] **Step 2: Run smoke test to verify it fails**

  Run: `uv run pytest tests/test_frontend_smoke.py -v`
  Expected: FAIL (missing `static/index.html`)

- [ ] **Step 3: Implement `index.html`, `styles.css`, `app.js`, Windows launchers (`启动雨课堂待办.bat`, `启动雨课堂待办.vbs`, `创建桌面快捷方式.ps1`), and `README.md`**

  Design a clean, crisp editorial light-theme workspace (warm-white surface, ink typography, subtle indigo/emerald/amber/coral semantic badges for platform-done/urgent/overdue/custom-time, smooth checkbox transitions, clean sidebar course progress bars, responsive layout). Ensure every external/user text value is inserted via `textContent` or `escapeHtml`.

- [ ] **Step 4: Run full test suite & browser self-check**

  Run:
  ```powershell
  uv run pytest -v
  uv run yuketang-todo --check-browser
  ```
  Expected: All pytest unit/API/Playwright UI smoke tests PASS; `--check-browser` prints `BROWSER_OK`.

- [ ] **Step 5: Commit**

```powershell
git add src/yuketang_todo/static/ 启动雨课堂待办.bat 启动雨课堂待办.vbs 创建桌面快捷方式.ps1 README.md tests/test_frontend_smoke.py
git commit -m "feat: build todo dashboard UI, manual deadline editor, and Windows launchers"
```
