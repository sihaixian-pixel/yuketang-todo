from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from yuketang_todo import __version__
from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.server import create_server
from yuketang_todo.storage import AppStorage
from yuketang_todo.sync_engine import CollectedSyncBatch


def _req(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def _wait_idle(base: str) -> dict:
    for _ in range(50):
        _, raw = _req(f"{base}/api/state")
        payload = json.loads(raw)
        if payload["sync_job"]["status"] == "idle":
            return payload
        time.sleep(0.04)
    raise AssertionError("sync_job did not become idle in time")


def test_full_task_crud_manual_deadline_override_reset_and_exports(tmp_path):
    st = AppStorage(tmp_path)

    def fake_sync(storage, config, state, log_cb, interactive_fallback=True, force_visible=False):
        log_cb("模拟同步中...")
        return CollectedSyncBatch(
            ok=True,
            message="同步完成",
            courses=[
                CourseMeta(classroom_id="c1", course_name="有机化学", last_activity_ts=1798387140),
                CourseMeta(classroom_id="c_old", course_name="2024旧课", last_activity_ts=1700000000),
            ],
            scanned_course_ids={"c1", "c_old"},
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
                )
            ],
            warnings=[],
        )

    srv = create_server(st, host="127.0.0.1", port=0, sync_fn=fake_sync)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Create custom task
        code, raw = _req(
            f"{base}/api/tasks",
            "POST",
            {
                "title": "线下实验报告",
                "course_name": "有机化学",
                "deadline": "2026-12-26 18:00",
                "note": "带封面",
            },
        )
        assert code == 201
        cid = json.loads(raw)["task"]["id"]

        # Toggle custom task done
        code, _ = _req(f"{base}/api/tasks/{cid}/toggle", "POST", {"done": True})
        assert code == 200

        # Trigger sync
        code, _ = _req(f"{base}/api/sync", "POST", {})
        assert code == 200
        state_after_sync = _wait_idle(base)
        assert state_after_sync["meta"]["last_sync_ok"] is True

        # Manually edit deadline + note of synced Yuketang task
        code, raw = _req(
            f"{base}/api/tasks/ykt:1",
            "PATCH",
            {"deadline": "2026-12-25 20:00", "note": "提前写完"},
        )
        assert code == 200
        edited = json.loads(raw)["task"]
        assert edited["custom_deadline_override"] is True
        assert edited["deadline_text"] == "2026-12-25 20:00"
        assert edited["note"] == "提前写完"

        # Re-sync must NOT overwrite manual deadline
        code, _ = _req(f"{base}/api/sync", "POST", {})
        assert code == 200
        state_resync = _wait_idle(base)
        ykt_after = next(t for t in state_resync["tasks"] if t["id"] == "ykt:1")
        assert ykt_after["deadline_text"] == "2026-12-25 20:00"
        assert ykt_after["platform_deadline_text"] == "2026-12-27 23:59"

        # Reset deadline back to platform deadline
        code, raw = _req(f"{base}/api/tasks/ykt:1", "PATCH", {"reset_deadline": True})
        assert code == 200
        reset = json.loads(raw)["task"]
        assert reset["custom_deadline_override"] is False
        assert reset["deadline_text"] == "2026-12-27 23:59"

        # Archive completed custom task
        code, raw = _req(f"{base}/api/tasks/archive-completed", "POST", {})
        assert code == 200
        assert json.loads(raw)["archived_count"] == 1

        # Ignore & restore Yuketang task
        code, _ = _req(f"{base}/api/tasks/ykt:1?mode=ignore", "DELETE")
        assert code == 200
        _, sraw = _req(f"{base}/api/state")
        assert len(json.loads(sraw)["ignored_tasks"]) == 1

        code, _ = _req(f"{base}/api/ignored/ykt:1/restore", "POST", {})
        assert code == 200
        _, sraw = _req(f"{base}/api/state")
        assert len(json.loads(sraw)["ignored_tasks"]) == 0

        # Hide inactive courses (>180 days)
        code, raw = _req(f"{base}/api/courses/hide-inactive", "POST", {"days": 180})
        assert code == 200
        assert json.loads(raw)["hidden_count"] == 1

        # Toggle course tracking explicitly
        code, _ = _req(f"{base}/api/courses/c_old", "PATCH", {"tracked": True})
        assert code == 200

        # Exports (markdown, csv, json)
        code, md = _req(f"{base}/api/export?format=markdown&include_done=1")
        assert code == 200 and "# 学习待办清单" in md
        code, csv_text = _req(f"{base}/api/export?format=csv&include_done=1")
        assert code == 200 and "作业1" in csv_text
        code, json_text = _req(f"{base}/api/export?format=json&include_done=1")
        assert code == 200 and len(json.loads(json_text)) >= 1

        # Permanent delete custom task
        code, _ = _req(f"{base}/api/tasks/{cid}", "DELETE")
        assert code == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_background_sync_auth_expired_sets_flag_without_interactive_fallback(tmp_path):
    st = AppStorage(tmp_path)
    called_flags: list[bool] = []

    def expired_sync(storage, config, state, log_cb, interactive_fallback=True, force_visible=False):
        called_flags.append(interactive_fallback)
        return CollectedSyncBatch(
            ok=False,
            message="雨课堂登录已过期，请点击重新登录。",
            courses=[],
            scanned_course_ids=set(),
            tasks=[],
            warnings=[],
            auth_expired=True,
        )

    srv = create_server(st, host="127.0.0.1", port=0, sync_fn=expired_sync)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        code, _ = _req(f"{base}/api/sync", "POST", {"background": True})
        assert code == 200
        payload = _wait_idle(base)
        assert called_flags == [False]
        assert payload["meta"]["auth_expired"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_batch_select_tracked_courses_updates_stats_and_todo_md(tmp_path):
    st = AppStorage(tmp_path)
    from yuketang_todo.storage import AppState

    st.save_state(
        AppState(
            courses={
                "c1": CourseMeta(classroom_id="c1", course_name="有机化学", tracked=True),
                "c2": CourseMeta(classroom_id="c2", course_name="物理化学", tracked=True),
                "c3": CourseMeta(classroom_id="c3", course_name="毛概", tracked=True),
            },
            tasks=[
                TaskItem(
                    id="ykt:1",
                    source="yuketang",
                    course_id="c1",
                    course_name="有机化学",
                    title="有机作业1",
                    category="作业",
                    platform_done=False,
                ),
                TaskItem(
                    id="ykt:2",
                    source="yuketang",
                    course_id="c2",
                    course_name="物理化学",
                    title="物化作业1",
                    category="作业",
                    platform_done=True,
                ),
                TaskItem(
                    id="custom:c2",
                    source="custom",
                    course_id="c2",
                    course_name="物理化学",
                    title="物化纸质报告",
                    category="线下作业",
                    manual_done=False,
                ),
                TaskItem(
                    id="ykt:3",
                    source="yuketang",
                    course_id="c3",
                    course_name="毛概",
                    title="毛概测验",
                    category="测验",
                    platform_done=False,
                ),
            ],
        )
    )
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Select only c1 (exclude c2 & c3 from statistics and todo.md)
        code, raw = _req(f"{base}/api/courses/tracked", "POST", {"tracked_ids": ["c1"]})
        assert code == 200
        res = json.loads(raw)
        assert res["tracked_count"] == 1
        assert res["total_count"] == 3

        _, sraw = _req(f"{base}/api/state")
        state_payload = json.loads(sraw)
        assert state_payload["stats"]["tracked_courses"] == 1
        assert state_payload["stats"]["pending"] == 1
        assert state_payload["stats"]["overall_hw_total"] == 1
        assert state_payload["stats"]["overall_hw_done"] == 0

        md = st.todo_md_path.read_text(encoding="utf-8")
        assert "有机作业1" in md
        assert "物化作业1" not in md
        assert "物化纸质报告" not in md
        assert "毛概测验" not in md
    finally:
        srv.shutdown()
        srv.server_close()


def test_task_auto_deadline_extraction_and_version_ack_and_update_check(tmp_path):
    st = AppStorage(tmp_path)
    srv = create_server(st, host="127.0.0.1", port=0, enable_scheduler=False)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        # POST /api/tasks without explicit deadline auto-extracts date from title
        code, raw = _req(
            f"{base}/api/tasks",
            "POST",
            {"title": "2026-12-28 18:00 交实验报告"},
        )
        assert code == 201
        created = json.loads(raw)["task"]
        assert created["deadline_text"] == "2026-12-28 18:00"

        # State exposes app_version and changelog; ack-version persists last_seen_version
        _, sraw = _req(f"{base}/api/state")
        sp = json.loads(sraw)
        assert sp["app_version"] == __version__
        assert len(sp["changelog"]) >= 4
        assert sp["meta"].get("last_seen_version", "") == ""

        code, raw = _req(f"{base}/api/meta/ack-version", "POST", {})
        assert code == 200
        assert json.loads(raw)["last_seen_version"] == __version__
        assert st.load_state().meta["last_seen_version"] == __version__
    finally:
        srv.shutdown()
        srv.server_close()
