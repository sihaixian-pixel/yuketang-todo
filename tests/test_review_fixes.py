from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from yuketang_todo import __version__
from yuketang_todo.cli import _is_server_alive
from yuketang_todo.collector_yuketang import (
    collect_yuketang,
    merge_course_layers,
    parse_dom_rows,
    parse_learn_activities,
    _extract_activities_from_payload,
)
from yuketang_todo.models import CourseMeta, TaskItem, render_todo_markdown
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppState, AppStorage
from yuketang_todo.sync_engine import CollectedSyncBatch, merge_yuketang_sync


def _http_req(
    url: str,
    method: str = "GET",
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


# C1: Windows single-instance exclusivity & proxy-bypass liveness probe
def test_c1_second_server_cannot_double_bind_same_port_and_liveness_bypasses_proxy(tmp_path, monkeypatch):
    st = AppStorage(tmp_path)
    srv1 = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv1.server_address[1]
    threading.Thread(target=srv1.serve_forever, daemon=True).start()
    try:
        # On Windows (and Unix), a second server on the same host:port must fail with OSError
        with pytest.raises(OSError):
            srv2 = create_server(st, host="127.0.0.1", port=port, enable_scheduler=False)
            srv2.server_close()

        # Liveness probe must ignore HTTP_PROXY env vars
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
        assert _is_server_alive(f"http://127.0.0.1:{port}") is True
    finally:
        srv1.shutdown()
        srv1.server_close()


# C2: Ambiguous completion stays None so cached completed tasks never revert to False
def test_c2_ambiguous_learn_activity_preserves_platform_done_across_resync():
    course = CourseMeta(classroom_id="c1", course_name="有机化学")
    # Activity lacks explicit completion fields -> evaluate_completion returns None
    parsed = parse_learn_activities(
        [{"type": 19, "title": "试卷1", "courseware_id": "ex1", "deadline": 1798387140000}],
        course,
        "https://changjiang.yuketang.cn",
    )
    assert len(parsed) == 1
    assert parsed[0].platform_done is None

    # Existing state already confirmed platform_done=True from prior detail enrichment
    existing = TaskItem(
        id=parsed[0].id,
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="ex1",
        title="试卷1",
        category="考试",
        platform_done=True,
        platform_status="已交卷",
    )
    state = AppState(courses={"c1": course}, tasks=[existing])
    merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[course],
            scanned_course_ids={"c1"},
            tasks=parsed,
            warnings=[],
        ),
    )
    assert state.tasks[0].platform_done is True
    assert state.tasks[0].is_done is True
    assert state.tasks[0].platform_status == "已交卷"


# C3: Duplicate-title quizzes with distinct raw_ids are preserved; watched video never marks homework done
def test_c3_distinct_raw_ids_not_collapsed_and_video_cannot_merge_into_homework():
    course = CourseMeta(classroom_id="c1", course_name="有机化学")
    learn = parse_learn_activities(
        [
            {"type": 19, "title": "随堂测验", "courseware_id": "q1", "is_finished": True},
            {"type": 19, "title": "随堂测验", "courseware_id": "q2", "is_finished": False},
            {"type": 19, "title": "第一章 烷烃", "courseware_id": "hw1", "is_finished": False},
        ],
        course,
        "https://changjiang.yuketang.cn",
    )
    mooc_video = TaskItem(
        id="ykt:mv1",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="mv1",
        title="第一章 烷烃",
        category="视频/课件",
        platform_done=True,
        platform_status="已完成",
        extra={"layer": "mooc"},
    )
    merged = merge_course_layers(learn, [mooc_video])
    quizzes = [t for t in merged if t.title == "随堂测验"]
    assert len(quizzes) == 2

    hw = next(t for t in merged if t.raw_id == "hw1")
    assert hw.platform_done is False  # watched video must NOT mark homework done!

    # Across separate syncs: Week 1 synced q1; Week 2 publishes q2 with same title "随堂测验"
    state = AppState(courses={"c1": course}, tasks=[quizzes[0]])
    merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[course],
            scanned_course_ids={"c1"},
            tasks=quizzes,
            warnings=[],
        ),
    )
    assert len([t for t in state.tasks if t.title == "随堂测验"]) == 2


# C4: URL scheme validation rejects javascript:/data: in API and sanitizes markdown
def test_c4_api_rejects_non_http_urls_and_markdown_strips_unsafe_links(tmp_path):
    st = AppStorage(tmp_path)
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            _http_req(f"{base}/api/tasks", "POST", {"title": "坏链接", "url": "javascript:alert(1)"})
        assert exc.value.code == 400
    finally:
        srv.shutdown()
        srv.server_close()

    md = render_todo_markdown(
        [TaskItem(id="custom:bad", source="custom", title="测试", url="javascript:alert(1)")],
        {},
        set(),
    )
    assert "javascript:" not in md


# I1: Background sync forces headless even when config headless_sync=False
def test_i1_background_sync_forces_headless_when_config_headless_sync_is_false(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import yuketang_todo.collector_yuketang as cy

    seen_headless: list[bool] = []

    @contextmanager
    def fake_ctx(storage, config, log_cb=None, headless=False):
        seen_headless.append(headless)
        yield None

    def fake_scan(
        context,
        base_url,
        config,
        existing_state,
        storage,
        log_cb,
        wait_login,
        selected_course_ids=None,
    ):
        return CollectedSyncBatch(ok=False, message="expired", auth_expired=True)

    monkeypatch.setattr(cy, "open_persistent_context", fake_ctx)
    monkeypatch.setattr(cy, "_scan_with_context", fake_scan)

    st = AppStorage(tmp_path)
    cfg = st.save_config({"headless_sync": False})
    batch = collect_yuketang(st, cfg, AppState(), lambda _m: None, interactive_fallback=False)
    assert batch.auth_expired is True
    assert seen_headless == [True]  # must NEVER launch visible Edge in background!


# I3: Editing custom task course_name updates/clears course_id cleanly
def test_i3_patch_custom_task_course_name_updates_course_id(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(
        AppState(
            courses={
                "c1": CourseMeta(classroom_id="c1", course_name="有机化学"),
                "c2": CourseMeta(classroom_id="c2", course_name="物理化学"),
            },
            tasks=[
                TaskItem(
                    id="custom:1",
                    source="custom",
                    course_id="c1",
                    course_name="有机化学",
                    title="纸质作业",
                )
            ],
        )
    )
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        code, raw = _http_req(f"{base}/api/tasks/custom:1", "PATCH", {"course_name": "物理化学"})
        assert code == 200
        assert json.loads(raw)["task"]["course_id"] == "c2"

        code, raw = _http_req(f"{base}/api/tasks/custom:1", "PATCH", {"course_name": "其他任务"})
        assert code == 200
        assert json.loads(raw)["task"]["course_id"] == ""
    finally:
        srv.shutdown()
        srv.server_close()


# I4: CSRF Origin/Host check & server_host locked to loopback
def test_i4_csrf_origin_blocked_and_server_host_locked_to_loopback(tmp_path):
    st = AppStorage(tmp_path)
    with pytest.raises(ValueError):
        st.save_config({"server_host": "0.0.0.0"})

    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            _http_req(
                f"{base}/api/tasks",
                "POST",
                {"title": "csrf"},
                extra_headers={"Origin": "https://evil.example"},
            )
        assert exc.value.code == 403
    finally:
        srv.shutdown()
        srv.server_close()


# I5: Explicit has_more=False stops pagination; failed/truncated course scan must not mark missing
def test_i5_explicit_has_more_false_signal():
    batch, has_more = _extract_activities_from_payload(
        {"data": {"list": [{"id": i} for i in range(20)], "has_more": False}}
    )
    assert len(batch) == 20
    assert has_more is False
    batch2, has_more2 = _extract_activities_from_payload({"data": {"list": [{"id": 1}]}})
    assert len(batch2) == 1
    assert has_more2 is None


# I6: DOM row without date uses NO_DEADLINE_TEXT and multi-line notes stay single-line in todo.md
def test_i6_dom_no_date_and_multiline_notes_in_markdown():
    course = CourseMeta(classroom_id="c1", course_name="有机化学")
    tasks = parse_dom_rows([{"text": "绪论作业\n已完成", "href": ""}], course, "https://changjiang.yuketang.cn")
    assert tasks[0].deadline_ts is None
    assert tasks[0].deadline_text == "无明确截止时间"

    t = TaskItem(id="custom:n1", source="custom", title="作业\n一", note="第一行\n第二行")
    md = render_todo_markdown([t], {}, set())
    bullet_lines = [ln for ln in md.splitlines() if ln.startswith("- [")]
    assert len(bullet_lines) == 1
    assert "第一行" in bullet_lines[0] and "第二行" in bullet_lines[0]


# I7: Corrupt JSON types (TypeError) in state.json & bad UTF-8 in config.json recover cleanly
def test_i7_corrupt_state_type_error_and_corrupt_config_bytes_recover(tmp_path):
    st = AppStorage(tmp_path)
    st.ensure_dirs()
    st.state_path.write_text('{"version": [1, 2], "courses": {"c1": {"mooc_video_done": []}}}', encoding="utf-8")
    loaded = st.load_state()
    assert loaded.tasks == [] and loaded.courses == {}
    assert len(list(st.data_dir.glob("state.json.corrupt.*.bak"))) == 1

    st.config_path.write_bytes(b"\xff\xfe\x00broken")
    cfg = st.load_config()
    assert cfg["server_port"] == 8770


# I8: Windows launcher files use CRLF and shortcut targets wscript.exe
def test_i8_windows_launchers_use_crlf_and_wscript_target():
    root = Path(__file__).resolve().parents[1]
    for fname in ("启动雨课堂待办.bat", "启动雨课堂待办.vbs", "创建桌面快捷方式.ps1"):
        raw = (root / fname).read_bytes()
        assert b"\r\n" in raw, f"{fname} must use CRLF line endings"
        assert b"\n" not in raw.replace(b"\r\n", b""), f"{fname} contains bare LF"
    ps1 = (root / "创建桌面快捷方式.ps1").read_text(encoding="utf-8-sig")
    assert "wscript.exe" in ps1


# I2, C4(UI), M2, M3: Frontend behavior tests via Playwright
def test_frontend_note_only_edit_does_not_override_deadline_and_safe_href_and_course_reset_and_login_toast(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(
        AppState(
            courses={
                "c1": CourseMeta(classroom_id="c1", course_name="有机化学"),
                "c2": CourseMeta(classroom_id="c2", course_name="往期课"),
            },
            tasks=[
                TaskItem(
                    id="ykt:1",
                    source="yuketang",
                    course_id="c1",
                    course_name="有机化学",
                    raw_id="r1",
                    title="作业1",
                    category="作业",
                    platform_deadline_ts=1798387140,
                    platform_deadline_text="2026-12-27 23:59",
                    platform_done=False,
                    platform_status="未提交",
                ),
                TaskItem(
                    id="custom:badhref",
                    source="custom",
                    course_id="c1",
                    course_name="有机化学",
                    title="带坏链接任务",
                    url="javascript:alert(1)",
                ),
            ],
            meta={
                "auth_expired": True,
                "last_sync_ok": False,
                "last_sync_at": "2026-12-24T20:00:00+08:00",
                "last_sync_message": "雨课堂登录已过期，请点击重新登录。",
                "warnings": [],
                "last_seen_version": __version__,
            },
        )
    )

    def ok_login(cfg, storage, log_cb=None):
        if log_cb:
            log_cb("模拟登录成功")
        return True, "长江雨课堂已登录，会话已持久保存。"

    srv = create_server(st, host="127.0.0.1", port=0, login_fn=ok_login, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = None
            for ch in ("msedge", "chrome", None):
                try:
                    browser = p.chromium.launch(headless=True, **({"channel": ch} if ch else {}))
                    break
                except Exception:
                    continue
            assert browser is not None
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector(".task-card")

            # C4 (UI): javascript: URL must NOT render an <a href="javascript:...">
            assert page.locator('a[href^="javascript:"]').count() == 0

            # I2: Editing ONLY note on synced Yuketang task must NOT set custom_deadline_override
            page.locator('.task-card[data-id="ykt:1"] .btn-edit').click()
            page.wait_for_selector("#edit-modal.open")
            page.fill("#edit-note", "只改备注不改时间")
            page.click("#edit-save-btn")
            page.wait_for_selector("#edit-modal.open", state="hidden")
            assert page.locator('.task-card[data-id="ykt:1"] .badge-custom-time').count() == 0

            # M3: Select c2 in sidebar, then uncheck c2 in subject picker -> filter must auto-reset to "all" so ykt:1 shows
            page.locator(".course-item", has_text="往期课").click()
            assert page.locator('.task-card[data-id="ykt:1"]').count() == 0
            page.click("#btn-manage-courses")
            page.wait_for_selector("#courses-modal.open")
            page.locator('.course-pick-row[data-cid="c2"] input[type="checkbox"]').uncheck()
            page.click("#btn-save-courses")
            page.wait_for_selector("#courses-modal.open", state="hidden")
            page.wait_for_selector('.task-card[data-id="ykt:1"]')

            # M2: Re-login toast must NOT show stale "雨课堂登录已过期"
            page.click("#btn-banner-relogin")
            page.wait_for_selector("#toast:not(.hidden)")
            toast_text = page.locator("#toast").inner_text()
            assert "过期" not in toast_text

            browser.close()

        reloaded = st.load_state()
        ykt = next(t for t in reloaded.tasks if t.id == "ykt:1")
        assert ykt.custom_deadline_override is False
        assert ykt.note == "只改备注不改时间"
    finally:
        srv.shutdown()
        srv.server_close()
