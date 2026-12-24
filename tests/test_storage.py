from __future__ import annotations

import json

from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.storage import AppState, AppStorage, sanitize_debug_payload


def test_storage_atomic_save_and_auto_todo_md(tmp_path):
    st = AppStorage(tmp_path)
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")},
        tasks=[
            TaskItem(
                id="custom:1",
                source="custom",
                course_id="c1",
                course_name="有机化学",
                title="纸质作业",
                category="线下作业",
                manual_done=False,
            )
        ],
    )
    st.save_state(state)
    assert st.state_path.exists()
    assert st.todo_md_path.exists()
    md = st.todo_md_path.read_text(encoding="utf-8")
    assert "- [ ] **[自定义]** 有机化学 · 线下作业：纸质作业" in md

    reloaded = st.load_state()
    assert len(reloaded.tasks) == 1
    assert reloaded.tasks[0].title == "纸质作业"
    assert "c1" in reloaded.courses


def test_storage_recovers_from_corrupt_state_json(tmp_path):
    st = AppStorage(tmp_path)
    st.ensure_dirs()
    st.state_path.write_text("{broken json", encoding="utf-8")

    loaded = st.load_state()
    assert loaded.tasks == []
    assert loaded.courses == {}
    backups = list(st.data_dir.glob("state.json.corrupt.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{broken json"


def test_sanitize_debug_payload_redacts_secrets():
    raw = {
        "cookie": "sid=abc",
        "nested": {
            "access_token": "xyz",
            "csrftoken": "123",
            "session_id": "s99",
            "title": "作业1",
            "Authorization": "Bearer 9",
        },
    }
    clean = sanitize_debug_payload(raw)
    assert clean["cookie"] == "<redacted>"
    assert clean["nested"]["access_token"] == "<redacted>"
    assert clean["nested"]["csrftoken"] == "<redacted>"
    assert clean["nested"]["session_id"] == "<redacted>"
    assert clean["nested"]["Authorization"] == "<redacted>"
    assert clean["nested"]["title"] == "作业1"


def test_save_config_validates_types_and_regenerates_todo_on_video_toggle(tmp_path):
    st = AppStorage(tmp_path)
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")},
        tasks=[
            TaskItem(
                id="ykt:v1",
                source="yuketang",
                course_id="c1",
                course_name="有机化学",
                title="第1章视频",
                category="视频/课件",
                platform_done=False,
            )
        ],
    )
    st.save_state(state)
    assert "第1章视频" not in st.todo_md_path.read_text(encoding="utf-8")

    cfg = st.save_config(
        {
            "yuketang_base_url": "https://changjiang.yuketang.cn/",
            "server_port": "8775",
            "include_video_tasks": True,
            "auto_sync_interval_minutes": "30",
        }
    )
    assert cfg["yuketang_base_url"] == "https://changjiang.yuketang.cn"
    assert cfg["server_port"] == 8775
    assert cfg["include_video_tasks"] is True
    assert cfg["auto_sync_interval_minutes"] == 30
    assert "第1章视频" in st.todo_md_path.read_text(encoding="utf-8")


def test_mutate_state_persists_changes_and_debug_snapshot_sanitizes(tmp_path):
    st = AppStorage(tmp_path)
    _, count = st.mutate_state(
        lambda s: (
            s.tasks.append(
                TaskItem(id="custom:2", source="custom", title="复习提纲", manual_done=False)
            ),
            len(s.tasks),
        )[1]
    )
    assert count == 1
    assert len(st.load_state().tasks) == 1

    snap_path = st.save_debug_snapshot("yuketang_raw", {"token": "secret", "ok": True})
    snap_data = json.loads(open(snap_path, encoding="utf-8").read())
    assert snap_data == {"token": "<redacted>", "ok": True}
