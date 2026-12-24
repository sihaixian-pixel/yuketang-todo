from __future__ import annotations

import threading

from playwright.sync_api import sync_playwright

from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppState, AppStorage


def test_frontend_renders_todos_escapes_xss_quick_adds_and_edits_deadline(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(
        AppState(
            courses={
                "c1": CourseMeta(
                    classroom_id="c1",
                    course_name="<img src=x onerror=window.__xss=1>有机化学",
                    mooc_video_done=6,
                    mooc_video_total=10,
                )
            },
            tasks=[
                TaskItem(
                    id="ykt:1",
                    source="yuketang",
                    course_id="c1",
                    course_name="<img src=x onerror=window.__xss=1>有机化学",
                    raw_id="r1",
                    title="<b>第一章作业</b>",
                    category="作业",
                    platform_deadline_ts=1798387140,
                    platform_deadline_text="2026-12-27 23:59",
                    platform_done=False,
                    platform_status="未提交",
                ),
                TaskItem(
                    id="ykt:2",
                    source="yuketang",
                    course_id="c1",
                    course_name="<img src=x onerror=window.__xss=1>有机化学",
                    raw_id="r2",
                    title="绪论小测",
                    category="测验",
                    platform_done=True,
                    platform_status="已提交",
                ),
            ],
        )
    )
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector(".task-card")

            # XSS payload must NOT execute and literal tags render escaped
            assert page.evaluate("() => Boolean(window.__xss)") is False
            assert "<b>第一章作业</b>" in page.locator(".task-title").first.inner_text()

            # Quick-add custom task via UI
            page.fill("#quick-title", "纸质实验报告")
            page.click("#quick-add-btn")
            page.wait_for_selector("text=纸质实验报告")

            # Open edit modal for synced task, edit deadline, and verify custom-time badge appears
            page.locator('.task-card[data-id="ykt:1"] .btn-edit').click()
            page.wait_for_selector("#edit-modal.open")
            page.fill("#edit-deadline", "2026-12-25T20:00")
            page.fill("#edit-note", "提前一晚写完")
            page.click("#edit-save-btn")
            page.wait_for_selector('.task-card[data-id="ykt:1"] .badge-custom-time')

            # Reset deadline via edit modal and confirm badge disappears
            page.locator('.task-card[data-id="ykt:1"] .btn-edit').click()
            page.wait_for_selector("#edit-reset-deadline-btn")
            page.click("#edit-reset-deadline-btn")
            page.wait_for_selector("#edit-modal.open", state="hidden")
            assert page.locator('.task-card[data-id="ykt:1"] .badge-custom-time').count() == 0

            # Set manual deadline again so we verify persisted state below
            page.locator('.task-card[data-id="ykt:1"] .btn-edit').click()
            page.fill("#edit-deadline", "2026-12-25T20:00")
            page.click("#edit-save-btn")
            page.wait_for_selector('.task-card[data-id="ykt:1"] .badge-custom-time')

            browser.close()

        reloaded = st.load_state()
        ykt = next(t for t in reloaded.tasks if t.id == "ykt:1")
        assert ykt.custom_deadline_override is True
        assert ykt.deadline_text == "2026-12-25 20:00"
        assert ykt.note == "提前一晚写完"
        assert any(t.source == "custom" and t.title == "纸质实验报告" for t in reloaded.tasks)
    finally:
        srv.shutdown()
        srv.server_close()


def test_frontend_subject_selector_modal_filters_stats_and_tasks(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(
        AppState(
            courses={
                "c1": CourseMeta(classroom_id="c1", course_name="有机化学", tracked=True),
                "c2": CourseMeta(classroom_id="c2", course_name="大学物理", tracked=True),
            },
            tasks=[
                TaskItem(
                    id="ykt:1",
                    source="yuketang",
                    course_id="c1",
                    course_name="有机化学",
                    raw_id="1",
                    title="有机作业",
                    category="作业",
                    platform_done=False,
                ),
                TaskItem(
                    id="ykt:2",
                    source="yuketang",
                    course_id="c2",
                    course_name="大学物理",
                    raw_id="2",
                    title="大物作业",
                    category="作业",
                    platform_done=False,
                ),
            ],
        )
    )
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector('.task-card[data-id="ykt:2"]')
            assert page.locator("#stat-pending").inner_text() == "2"

            # Open subject selector, uncheck 大学物理, save
            page.click("#btn-manage-courses")
            page.wait_for_selector("#courses-modal.open")
            page.locator('.course-pick-row[data-cid="c2"] input[type="checkbox"]').uncheck()
            page.click("#btn-save-courses")
            page.wait_for_selector("#courses-modal.open", state="hidden")

            assert page.locator("#stat-pending").inner_text() == "1"
            assert page.locator('.task-card[data-id="ykt:1"]').count() == 1
            assert page.locator('.task-card[data-id="ykt:2"]').count() == 0
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_frontend_help_modal_opens_shows_guide_and_closes(tmp_path):
    st = AppStorage(tmp_path)
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.click("#btn-help")
            page.wait_for_selector("#help-modal.open")
            text = page.locator("#help-modal").inner_text()
            assert "快速上手" in text
            assert "自动打勾" in text
            assert "选择科目" in text
            assert "手动修改" in text
            assert "data/" in text
            page.keyboard.press("Escape")
            page.wait_for_selector("#help-modal.open", state="hidden")
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
