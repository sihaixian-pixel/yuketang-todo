from __future__ import annotations

from datetime import datetime

from yuketang_todo.models import (
    LOCAL_TZ,
    CourseMeta,
    TaskItem,
    compute_course_stats,
    compute_global_stats,
    compute_urgency,
    extract_deadline_from_text,
    make_custom_task_id,
    make_yuketang_task_id,
    normalize_title,
    parse_deadline,
    render_csv,
    render_todo_markdown,
    sort_tasks,
)


def test_parse_deadline_supports_epoch_iso_chinese_and_ranges():
    now = datetime(2026, 12, 24, 12, 0, tzinfo=LOCAL_TZ)
    ts_ms, txt_ms = parse_deadline(1798387140000, now=now)
    assert ts_ms == 1798387140
    assert txt_ms == "2026-12-27 23:59"

    ts_iso, txt_iso = parse_deadline("2026-12-26T18:30", now=now)
    assert ts_iso is not None
    assert txt_iso == "2026-12-26 18:30"

    ts_range, txt_range = parse_deadline("2026-12-20 08:00 ~ 2026-12-28 22:30", now=now)
    assert ts_range is not None
    assert txt_range == "2026-12-28 22:30"

    ts_md, txt_md = parse_deadline("12月30日 18:00", now=now)
    assert ts_md is not None
    assert txt_md == "2026-12-30 18:00"

    assert parse_deadline("不限", now=now) == (None, "无明确截止时间")
    assert parse_deadline("", now=now) == (None, "无明确截止时间")


def test_task_effective_deadline_respects_manual_override_clear_and_reset():
    t = TaskItem(
        id="ykt:1",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        title="作业1",
        category="作业",
        platform_deadline_ts=1798387140,
        platform_deadline_text="2026-12-27 23:59",
    )
    assert t.deadline_ts == 1798387140
    assert t.deadline_text == "2026-12-27 23:59"

    # Manual override to new timestamp
    t.custom_deadline_override = True
    t.custom_deadline_ts = 1798200000
    t.custom_deadline_text = "2026-12-25 20:00"
    assert t.deadline_ts == 1798200000
    assert t.deadline_text == "2026-12-25 20:00"

    # Manual clear (explicitly no deadline despite platform deadline existing)
    t.custom_deadline_ts = None
    t.custom_deadline_text = "无明确截止时间"
    assert t.deadline_ts is None
    assert t.deadline_text == "无明确截止时间"

    # Reset back to platform deadline
    t.custom_deadline_override = False
    assert t.deadline_ts == 1798387140
    assert t.deadline_text == "2026-12-27 23:59"


def test_task_effective_done_and_roundtrip_serialization():
    t = TaskItem(
        id="ykt:2",
        source="yuketang",
        course_id="c1",
        course_name="有机化学",
        title="测验1",
        category="测验",
        platform_done=True,
        platform_status="已提交",
    )
    assert t.is_done is True
    assert t.done_source == "platform"

    t.manual_done = False
    assert t.is_done is False
    assert t.done_source == ""

    raw = t.to_dict()
    restored = TaskItem.from_dict(raw)
    assert restored.id == "ykt:2"
    assert restored.platform_done is True
    assert restored.manual_done is False
    assert restored.is_done is False


def test_course_stats_preserve_archived_completed_and_count_custom_pending():
    courses = {
        "c1": CourseMeta(
            classroom_id="c1",
            course_name="有机化学",
            mooc_video_done=9,
            mooc_video_total=12,
        ),
        "c2": CourseMeta(classroom_id="c2", course_name="旧课", tracked=False),
    }
    tasks = [
        TaskItem(
            id="ykt:1",
            source="yuketang",
            course_id="c1",
            course_name="有机化学",
            title="作业1",
            category="作业",
            platform_done=True,
            archived=True,
        ),
        TaskItem(
            id="ykt:2",
            source="yuketang",
            course_id="c1",
            course_name="有机化学",
            title="作业2",
            category="作业",
            platform_done=False,
        ),
        TaskItem(
            id="ykt:3",
            source="yuketang",
            course_id="c1",
            course_name="有机化学",
            title="视频1",
            category="视频/课件",
            platform_done=False,
        ),
        TaskItem(
            id="custom:1",
            source="custom",
            course_id="c1",
            course_name="有机化学",
            title="线下实验报告",
            category="线下作业",
            manual_done=False,
        ),
        TaskItem(
            id="ykt:old",
            source="yuketang",
            course_id="c2",
            course_name="旧课",
            title="旧作业",
            category="作业",
            platform_done=False,
        ),
    ]
    stats = compute_course_stats(
        courses, tasks, ignored_ids=set(), include_video_tasks=False, now_ts=1798100000
    )
    c1 = next(s for s in stats if s["classroom_id"] == "c1")
    # Archived completed yuketang homework STILL counts: 1 done / 2 total = 50%
    assert c1["hw_done"] == 1
    assert c1["hw_total"] == 2
    assert c1["progress_pct"] == 50
    # Pending badge includes yuketang undone (1) + custom undone linked to c1 (1), excludes video when off
    assert c1["pending_count"] == 2
    assert c1["video_done"] == 9
    assert c1["video_total"] == 12

    # Untracked course excluded from global stats
    g = compute_global_stats(
        tasks, courses, ignored_ids=set(), include_video_tasks=False, now_ts=1798100000
    )
    assert g["pending"] == 2
    assert g["completed_total"] == 1
    assert g["auto_completed"] == 1


def test_render_todo_markdown_and_csv_format():
    now_ts = int(datetime(2026, 12, 24, 12, 0, tzinfo=LOCAL_TZ).timestamp())
    courses = {"c1": CourseMeta(classroom_id="c1", course_name="有机化学")}
    tasks = [
        TaskItem(
            id="ykt:1",
            source="yuketang",
            course_id="c1",
            course_name="有机化学",
            title="作业1",
            category="作业",
            platform_deadline_ts=now_ts + 3600,
            platform_deadline_text="2026-12-24 13:00",
            platform_done=False,
            platform_status="未提交",
        ),
        TaskItem(
            id="ykt:2",
            source="yuketang",
            course_id="c1",
            course_name="有机化学",
            title="作业0",
            category="作业",
            platform_done=True,
            platform_status="已提交",
        ),
        TaskItem(
            id="custom:1",
            source="custom",
            course_id="",
            course_name="线下任务",
            title="交纸质报告",
            category="线下作业",
            custom_deadline_override=True,
            custom_deadline_ts=now_ts + 7200,
            custom_deadline_text="2026-12-24 14:00",
            manual_done=False,
        ),
    ]
    md = render_todo_markdown(
        tasks,
        courses,
        ignored_ids=set(),
        include_video_tasks=False,
        include_done=True,
        now_ts=now_ts,
    )
    assert "# 学习待办清单" in md
    assert "- [ ] **[雨课堂]** 有机化学 · 作业：作业1" in md
    assert "- [ ] **[自定义]** 线下任务 · 线下作业：交纸质报告" in md
    assert "- [x] **[雨课堂]** 有机化学 · 作业：作业0" in md
    assert "雨课堂已提交" in md

    csv_out = render_csv(tasks, now_ts=now_ts)
    assert csv_out.startswith("\ufeff")
    assert "作业1" in csv_out
    assert "交纸质报告" in csv_out


def test_id_helpers_and_urgency_sorting():
    assert make_yuketang_task_id("101", "99", "作业1").startswith("ykt:")
    assert make_custom_task_id().startswith("custom:")
    assert normalize_title("  第 1 章： 作业！ ") == "第1章作业"
    now_ts = 1798100000
    assert compute_urgency(now_ts - 120, now_ts)[0] == "overdue"
    assert compute_urgency(now_ts + 3600, now_ts)[0] == "urgent_24h"
    assert compute_urgency(now_ts + 2 * 86400, now_ts)[0] == "soon_3d"
    assert compute_urgency(now_ts + 10 * 86400, now_ts)[0] == "normal"
    assert compute_urgency(None, now_ts)[0] == "no_deadline"
    ordered = sort_tasks(
        [
            TaskItem(id="b", source="custom", course_id="", course_name="", title="无截止"),
            TaskItem(
                id="a",
                source="custom",
                course_id="",
                course_name="",
                title="明天",
                custom_deadline_override=True,
                custom_deadline_ts=now_ts + 86400,
                custom_deadline_text="2026-12-25",
            ),
        ]
    )
    assert [x.id for x in ordered] == ["a", "b"]


def test_extract_deadline_from_natural_chinese_text():
    # 2026-12-24 is Thursday (weekday=3)
    now = datetime(2026, 12, 24, 14, 0, tzinfo=LOCAL_TZ)

    ts1, txt1, m1 = extract_deadline_from_text("明天下午5点交有机化学实验报告", now=now)
    assert ts1 is not None and txt1 == "2026-12-25 17:00" and "明天" in m1

    ts2, txt2, _ = extract_deadline_from_text("后天晚上8点半开组会", now=now)
    assert ts2 is not None and txt2 == "2026-12-26 20:30"

    ts3, txt3, _ = extract_deadline_from_text("周五前交数理统计纸质作业", now=now)
    assert ts3 is not None and txt3 == "2026-12-25 23:59"

    ts4, txt4, _ = extract_deadline_from_text("下周三18:00交实习报告", now=now)
    assert ts4 is not None and txt4 == "2026-12-30 18:00"

    ts5, txt5, _ = extract_deadline_from_text("12.28晚10点前交物理作业", now=now)
    assert ts5 is not None and txt5 == "2026-12-28 22:00"

    ts6, txt6, _ = extract_deadline_from_text("今晚11点提交预习报告", now=now)
    assert ts6 is not None and txt6 == "2026-12-24 23:00"

    assert extract_deadline_from_text("买一本有机化学参考书", now=now) == (None, "无明确截止时间", "")
