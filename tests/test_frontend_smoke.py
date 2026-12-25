from __future__ import annotations

import threading

from playwright.sync_api import sync_playwright

from yuketang_todo import __version__
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppState, AppStorage
from yuketang_todo.sync_engine import CollectedSyncBatch


def _launch_browser(p):
    for ch in ("msedge", "chrome", None):
        try:
            return p.chromium.launch(headless=True, **({"channel": ch} if ch else {}))
        except Exception:
            continue
    raise RuntimeError("No Chromium/Edge/Chrome browser available for Playwright tests")


def test_frontend_renders_todos_escapes_xss_quick_adds_and_edits_deadline(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(
        AppState(
            meta={"last_seen_version": __version__},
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
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector(".task-card")

            # Zero horizontal overflow on desktop viewport
            overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 0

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
            meta={"last_seen_version": __version__},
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
            browser = _launch_browser(p)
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


def test_frontend_help_modal_first_open_upgrade_and_natural_date_and_update_banner(tmp_path):
    st = AppStorage(tmp_path)

    def fake_update_check(_cur: str) -> dict:
        return {
            "ok": True,
            "checked_at": "2026-12-24T22:00:00+08:00",
            "current_version": __version__,
            "latest_version": "0.3.0",
            "has_update": True,
            "release_name": "v0.3.0 测试新版",
            "release_notes": "- 测试更新说明",
            "release_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/tag/v0.3.0",
            "published_at": "2026-12-25T10:00:00Z",
            "exe_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/download/v0.3.0/YuketangTodo-Windows-x64.exe",
            "exe_size": 52_000_000,
            "zip_url": "",
            "zip_size": 0,
            "error": "",
        }

    srv = create_server(
        st,
        host="127.0.0.1",
        port=0,
        update_check_fn=fake_update_check,
        enable_scheduler=False,
    )
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 840})

            # 1. First-ever open: auto-pops help modal on "使用说明" tab
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#help-modal.open")
            assert not page.locator("#help-panel-guide").is_hidden()
            assert page.locator("#help-panel-changelog").is_hidden()
            text = page.locator("#help-modal").inner_text()
            assert "快速上手" in text and "自然语言" in text and "data/" in text

            # Verify inline <strong> inside .help-card p stays inline (not display: block)
            strong_display = page.evaluate(
                "() => getComputedStyle(document.querySelector('.help-card p strong')).display"
            )
            assert strong_display == "inline"

            # Check update button inside modal pulls fake v0.3.0 and switches to changelog + shows update banner
            page.click("#btn-check-update")
            page.wait_for_selector("#update-banner:not(.hidden)")
            assert "v0.3.0" in page.locator("#update-banner").inner_text()
            assert not page.locator("#help-panel-changelog").is_hidden()

            # Close help modal -> acks version; reload must NOT auto-pop again
            page.keyboard.press("Escape")
            page.wait_for_selector("#help-modal.open", state="hidden")
            page.wait_for_timeout(150)
            assert st.load_state().meta["last_seen_version"] == __version__

            page.reload(wait_until="networkidle")
            page.wait_for_timeout(200)
            assert page.locator("#help-modal.open").count() == 0
            # Since v0.3.0 update is cached, startup auto-pops the update modal -> dismiss it to continue
            page.wait_for_selector("#update-modal.open")
            page.click("#btn-update-modal-later")
            page.wait_for_selector("#update-modal.open", state="hidden")

            # 2. Natural-language deadline preview in quick-add bar
            page.fill("#quick-title", "明天下午5点交有机化学实验报告")
            page.wait_for_selector("#quick-auto-deadline-hint:not(.hidden)")
            dl_val = page.locator("#quick-deadline").input_value()
            assert dl_val.endswith("T17:00")
            page.click("#quick-add-btn")
            page.wait_for_selector("text=明天下午5点交有机化学实验报告")

            # Verify clearing auto-detected deadline prevents backend auto-fill
            page.fill("#quick-title", "明天上午10点去图书馆")
            page.wait_for_selector("#quick-auto-deadline-hint:not(.hidden)")
            page.click("#btn-clear-auto-deadline")
            assert page.locator("#quick-deadline").input_value() == ""
            page.click("#quick-add-btn")
            page.wait_for_selector("text=明天上午10点去图书馆")

            # 3. Simulate version upgrade (0.1.1 -> current): reload auto-pops directly on "更新日志" tab
            st.mutate_state(
                lambda s: s.meta.__setitem__("last_seen_version", "0.1.1"),
                regenerate_todo_md=False,
            )
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#help-modal.open")
            assert not page.locator("#help-panel-changelog").is_hidden()
            assert not page.locator("#help-upgrade-notice").is_hidden()
            assert f"v{__version__}" in page.locator("#help-upgrade-notice").inner_text()
            page.keyboard.press("Escape")
            page.wait_for_selector("#help-modal.open", state="hidden")

            # 4. Simulate legacy pre-0.2.0 user upgrade (last_seen_version == "" with existing tasks)
            st.mutate_state(
                lambda s: s.meta.__setitem__("last_seen_version", ""),
                regenerate_todo_md=False,
            )
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#help-modal.open")
            assert not page.locator("#help-panel-changelog").is_hidden()
            assert not page.locator("#help-upgrade-notice").is_hidden()
            assert f"v{__version__}" in page.locator("#help-upgrade-notice").inner_text()

            # 5. If /api/update-check returns 404 (stale backend), show clear Chinese guidance instead of "Not found"
            page.route(
                "**/api/update-check",
                lambda route: route.fulfill(
                    status=404,
                    content_type="application/json",
                    body='{"error":"Not found"}',
                ),
            )
            page.click("#btn-check-update")
            page.wait_for_selector("#update-check-status.is-error")
            status_text = page.locator("#update-check-status").inner_text()
            assert "Not found" not in status_text
            assert "旧版本服务" in status_text

            browser.close()

        reloaded = st.load_state()
        t_with_dl = next(t for t in reloaded.tasks if t.title == "明天下午5点交有机化学实验报告")
        assert t_with_dl.deadline_ts is not None and t_with_dl.deadline_text.endswith("17:00")
        t_cleared = next(t for t in reloaded.tasks if t.title == "明天上午10点去图书馆")
        assert t_cleared.deadline_ts is None
    finally:
        srv.shutdown()
        srv.server_close()


def test_frontend_one_click_sync_fetches_courses_unselected_and_syncs_only_checked(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(AppState(meta={"last_seen_version": __version__}))
    synced_sets: list[set[str]] = []

    def fake_fetch(storage, config, state, log_cb, interactive_fallback=True, force_visible=False):
        return CollectedSyncBatch(
            ok=True,
            message="已获取 3 门课程，请勾选需要同步的科目。",
            courses=[
                CourseMeta(classroom_id="c1", course_name="有机化学", teacher_name="张老师", tracked=False),
                CourseMeta(classroom_id="c2", course_name="大学物理", teacher_name="李老师", tracked=False),
                CourseMeta(classroom_id="c3", course_name="形势与政策", teacher_name="王老师", tracked=False),
            ],
            scanned_course_ids=set(),
            tasks=[],
        )

    def fake_sync(
        storage,
        config,
        state,
        log_cb,
        interactive_fallback=True,
        force_visible=False,
        selected_course_ids=None,
    ):
        chosen = set(selected_course_ids or set())
        synced_sets.append(chosen)
        tasks = [
            TaskItem(
                id=f"ykt:{cid}",
                source="yuketang",
                course_id=cid,
                course_name=state.courses[cid].course_name,
                raw_id=f"r_{cid}",
                title=f"{state.courses[cid].course_name}随堂作业",
                category="作业",
                platform_done=False,
            )
            for cid in sorted(chosen)
        ]
        return CollectedSyncBatch(
            ok=True,
            message="同步完成",
            courses=[],
            scanned_course_ids=chosen,
            tasks=tasks,
        )

    srv = create_server(
        st,
        host="127.0.0.1",
        port=0,
        sync_fn=fake_sync,
        fetch_courses_fn=fake_fetch,
        enable_scheduler=False,
    )
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

            # Click "一键同步" when local course list is empty -> opens modal & fetches course list ONLY (no sync yet)
            page.click("#btn-sync")
            page.wait_for_selector("#courses-modal.open")
            page.wait_for_selector('.course-pick-row[data-cid="c2"]')
            assert synced_sets == []
            assert page.locator("#courses-modal-title").inner_text() == "选择要同步的科目"

            # All fetched courses must default to UNCHECKED, and confirm button disabled
            assert page.locator('.course-pick-row input[type="checkbox"]:checked').count() == 0
            assert page.locator("#course-pick-summary").inner_text() == "已选 0 / 3 门科目"
            assert page.locator("#btn-confirm-sync").is_disabled() is True

            # Check ONLY 大学物理 (c2), confirm sync
            page.locator('.course-pick-row[data-cid="c2"] input[type="checkbox"]').check()
            assert page.locator("#btn-confirm-sync").is_disabled() is False
            assert "1 门" in page.locator("#btn-confirm-sync").inner_text()
            page.click("#btn-confirm-sync")
            page.wait_for_selector("#courses-modal.open", state="hidden")
            page.wait_for_selector('.task-card[data-id="ykt:c2"]')

            assert synced_sets == [{"c2"}]
            assert page.locator('.task-card[data-id="ykt:c1"]').count() == 0
            assert page.locator('.task-card[data-id="ykt:c3"]').count() == 0
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_frontend_topbar_check_update_and_startup_auto_update_modal(tmp_path):
    st = AppStorage(tmp_path)
    st.save_state(AppState(meta={"last_seen_version": __version__}))

    def fake_update_check(_cur: str) -> dict:
        return {
            "ok": True,
            "checked_at": "2026-12-25T16:30:00+08:00",
            "current_version": __version__,
            "latest_version": "0.9.9",
            "has_update": True,
            "release_name": "v0.9.9 重大更新",
            "release_notes": "- 支持启动弹窗提醒\n- 支持无黑框静默更新",
            "release_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/tag/v0.9.9",
            "published_at": "2026-12-25T08:00:00Z",
            "exe_url": "https://github.com/sihaixian-pixel/yuketang-todo/releases/download/v0.9.9/YuketangTodo-Windows-x64.exe",
            "exe_size": 52_000_000,
            "zip_url": "",
            "zip_size": 0,
            "error": "",
        }

    srv = create_server(
        st,
        host="127.0.0.1",
        port=0,
        update_check_fn=fake_update_check,
        enable_scheduler=False,
    )
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

            # 1. Topbar has explicit "检查更新" button; clicking finds v0.9.9 and opens dedicated #update-modal
            assert page.locator("#btn-topbar-update").is_visible()
            page.click("#btn-topbar-update")
            page.wait_for_selector("#update-modal.open")
            assert "v0.9.9" in page.locator("#update-modal-title").inner_text()
            assert "支持无黑框静默更新" in page.locator("#update-modal-notes").inner_text()
            assert "btn-has-update" in (page.locator("#btn-topbar-update").get_attribute("class") or "")

            # Dismiss update modal
            page.click("#btn-update-modal-later")
            page.wait_for_selector("#update-modal.open", state="hidden")

            # 2. Reload when server update_cache already holds v0.9.9 -> auto-pops #update-modal on startup!
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#update-modal.open")
            assert "v0.9.9" in page.locator("#update-modal-title").inner_text()
            # Log drawer (black terminal box) must stay hidden
            assert page.locator("#log-drawer").is_hidden()

            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
