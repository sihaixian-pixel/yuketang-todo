from __future__ import annotations

from yuketang_todo.models import CourseMeta, TaskItem
from yuketang_todo.storage import AppState
from yuketang_todo.sync_engine import CollectedSyncBatch, merge_yuketang_sync


def test_auto_check_on_platform_transition_preserves_note_and_custom_deadline():
    existing = TaskItem(
        id="ykt:abc",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="hw1",
        title="第1章作业",
        category="作业",
        platform_deadline_ts=1798387140,
        platform_deadline_text="2026-12-27 23:59",
        custom_deadline_override=True,
        custom_deadline_ts=1798200000,
        custom_deadline_text="2026-12-25 20:00",
        platform_done=False,
        platform_status="未提交",
        manual_done=False,
        note="记得拍照上传",
    )
    custom = TaskItem(
        id="custom:1",
        source="custom",
        course_id="c1",
        course_name="有机化学",
        title="线下实验",
        category="线下作业",
        manual_done=False,
    )
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")},
        tasks=[existing, custom],
    )

    incoming = TaskItem(
        id="ykt:abc",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="hw1",
        title="第1章作业",
        category="作业",
        platform_deadline_ts=1798473540,
        platform_deadline_text="2026-12-28 23:59",
        platform_done=True,
        platform_status="已提交",
    )
    report = merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
            scanned_course_ids={"c1"},
            tasks=[incoming],
            warnings=[],
        ),
    )
    assert report.auto_completed == 1
    assert report.added == 0
    merged = next(t for t in state.tasks if t.id == "ykt:abc")
    assert merged.is_done is True
    assert merged.done_source == "platform"
    assert merged.manual_done is None
    assert merged.completed_at != ""
    assert merged.note == "记得拍照上传"
    # Manual deadline preserved while platform_deadline updates silently
    assert merged.deadline_ts == 1798200000
    assert merged.platform_deadline_ts == 1798473540
    # Custom task untouched
    assert any(t.id == "custom:1" for t in state.tasks)


def test_deliberate_manual_uncheck_on_already_done_platform_item_is_respected():
    existing = TaskItem(
        id="ykt:abc",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="hw1",
        title="作业1",
        category="作业",
        platform_done=True,
        platform_status="已提交",
        manual_done=False,
    )
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学")},
        tasks=[existing],
    )
    incoming = TaskItem(
        id="ykt:abc",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="hw1",
        title="作业1",
        category="作业",
        platform_done=True,
        platform_status="已提交",
    )
    report = merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
            scanned_course_ids={"c1"},
            tasks=[incoming],
            warnings=[],
        ),
    )
    assert report.auto_completed == 0
    assert state.tasks[0].is_done is False
    assert state.tasks[0].manual_done is False


def test_dom_fallback_title_matching_avoids_duplicate_and_hidden_course_not_marked_missing():
    t_api = TaskItem(
        id="ykt:api1",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="99",
        title="第2章 测验",
        category="测验",
        platform_done=False,
    )
    t_hidden = TaskItem(
        id="ykt:old1",
        source="yuketang",
        course_id="c2",
        course_name="旧课",
        raw_id="1",
        title="旧作业",
        category="作业",
        platform_done=False,
    )
    state = AppState(
        courses={
            "c1": CourseMeta(classroom_id="c1", course_name="有机化学", tracked=True),
            "c2": CourseMeta(classroom_id="c2", course_name="旧课", tracked=False),
        },
        tasks=[t_api, t_hidden],
        ignored_ids={"ykt:ign"},
    )
    t_dom = TaskItem(
        id="ykt:dom1",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="dom",
        title="第2章测验",
        category="测验",
        platform_done=True,
        platform_status="已完成",
    )
    t_ign = TaskItem(
        id="ykt:ign",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="ign",
        title="不要的任务",
        category="作业",
        platform_done=False,
    )
    report = merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[
                CourseMeta(classroom_id="c1", course_name="有机化学"),
                CourseMeta(classroom_id="c2", course_name="旧课"),
            ],
            scanned_course_ids={"c1"},
            tasks=[t_dom, t_ign],
            warnings=[],
        ),
    )
    assert len(state.tasks) == 2
    assert report.skipped_ignored == 1
    assert report.auto_completed == 1
    assert state.tasks[0].id == "ykt:api1"
    assert state.tasks[0].is_done is True
    # Untracked course c2 preserved tracked=False and its task NOT marked missing_on_platform
    assert state.courses["c2"].tracked is False
    assert state.tasks[1].missing_on_platform is False


def test_missing_on_platform_marks_absent_unfinished_task_in_scanned_course_only():
    t_gone = TaskItem(
        id="ykt:gone",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="g1",
        title="撤回的作业",
        category="作业",
        platform_done=False,
    )
    t_done = TaskItem(
        id="ykt:old_done",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        raw_id="d1",
        title="很久以前已完成",
        category="作业",
        platform_done=True,
    )
    state = AppState(
        courses={"c1": CourseMeta(classroom_id="c1", course_name="有机化学", tracked=True)},
        tasks=[t_gone, t_done],
    )
    report = merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=True,
            message="ok",
            courses=[CourseMeta(classroom_id="c1", course_name="有机化学")],
            scanned_course_ids={"c1"},
            tasks=[],
            warnings=[],
        ),
    )
    assert report.missing_marked == 1
    assert t_gone.missing_on_platform is True
    assert t_done.missing_on_platform is False  # already done old items are not flagged missing


def test_failed_batch_with_auth_expired_keeps_tasks_intact_and_sets_meta():
    t1 = TaskItem(id="ykt:1", source="yuketang", course_id="c1", title="作业1", platform_done=False)
    state = AppState(tasks=[t1])
    report = merge_yuketang_sync(
        state,
        CollectedSyncBatch(
            ok=False,
            message="雨课堂登录已过期，请点击重新登录",
            courses=[],
            scanned_course_ids=set(),
            tasks=[],
            warnings=[],
            auth_expired=True,
        ),
    )
    assert report.courses_scanned == 0
    assert state.meta["auth_expired"] is True
    assert state.meta["last_sync_ok"] is False
    assert len(state.tasks) == 1
    assert state.tasks[0].missing_on_platform is False
