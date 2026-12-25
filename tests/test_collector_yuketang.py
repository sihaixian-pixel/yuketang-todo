from __future__ import annotations

from yuketang_todo.collector_yuketang import (
    classify_activity,
    evaluate_completion,
    merge_course_layers,
    parse_dom_rows,
    parse_learn_activities,
    parse_mooc_chapters_and_schedule,
    parse_yuketang_courses,
)
from yuketang_todo.models import CourseMeta


def test_parse_courses_and_activity_classification():
    payload = {
        "data": {
            "list": [
                {
                    "classroom_id": 101,
                    "course": {"name": "有机化学"},
                    "teacher": {"name": "王老师"},
                    "is_archive": False,
                },
                {"classroom_id": 102, "course": {"name": "旧课"}, "is_archive": True},
            ]
        }
    }
    courses = parse_yuketang_courses(
        payload, "https://changjiang.yuketang.cn", include_archived=False
    )
    assert len(courses) == 1
    assert courses[0].classroom_id == "101"
    assert courses[0].course_name == "有机化学"
    assert courses[0].teacher_name == "王老师"
    assert courses[0].tracked is False

    all_courses = parse_yuketang_courses(
        payload, "https://changjiang.yuketang.cn", include_archived=True, default_tracked=True
    )
    assert len(all_courses) == 2
    assert all(c.tracked for c in all_courses)

    assert classify_activity(9, "课前通知", {}) is None
    assert classify_activity(15, "放假通知", {}) is None
    assert classify_activity(17, "第一章视频", {}) == "视频/课件"
    assert classify_activity(19, "第一章作业", {}) == "作业"
    assert classify_activity(19, "期中考试试卷", {}) == "考试"
    assert classify_activity(2, "第一章PPT", {"problem_count": 5}) == "作业"
    assert classify_activity(2, "第一章纯PPT", {}) == "视频/课件"


def test_parse_learn_activities_keeps_both_done_and_undone():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    acts = [
        {
            "type": 19,
            "title": "作业1",
            "courseware_id": "w1",
            "is_finished": True,
            "deadline": 1798387140000,
        },
        {
            "type": 19,
            "title": "作业2",
            "courseware_id": "w2",
            "completed_count": 2,
            "total_count": 5,
            "deadline": 1798473540000,
        },
        {
            "type": 17,
            "title": "视频1",
            "courseware_id": "v1",
            "completion": 1.0,
        },
        {
            "type": 15,
            "title": "调课公告",
            "id": "ann1",
        },
    ]
    tasks = parse_learn_activities(acts, course, "https://changjiang.yuketang.cn")
    assert len(tasks) == 3
    by_raw = {t.raw_id: t for t in tasks}
    assert by_raw["w1"].platform_done is True
    assert by_raw["w1"].platform_status == "已完成"
    assert by_raw["w2"].platform_done is False
    assert "2/5" in by_raw["w2"].platform_status
    assert by_raw["v1"].category == "视频/课件"
    assert by_raw["v1"].platform_done is True


def test_evaluate_completion_handles_ambiguous_and_ratio_fields():
    assert evaluate_completion({"is_finished": 1}) == (True, "已完成")
    assert evaluate_completion({"submit_status": "已批改"}) == (True, "已批改")
    assert evaluate_completion({"progress": 0.6}) == (False, "进行中（60%）")
    assert evaluate_completion({"progress": 100}) == (True, "已完成")
    assert evaluate_completion({}) == (None, "未完成（待核实）")


def test_mooc_chapters_schedule_and_cross_layer_dedup():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    chapters = {
        "data": {
            "course_chapter": [
                {
                    "section_leaf_list": [
                        {"id": 1001, "name": "1.1 绪论视频", "leaf_type": 0},
                        {"id": 1002, "name": "1.2 反应机理视频", "leaf_type": 0},
                        {"id": 2001, "name": "作业1", "leaf_type": 6},
                    ]
                }
            ]
        }
    }
    schedule = {
        "data": {
            "leaf_schedules": {
                "1001": {"status": 1, "score": 1},
                "1002": {"status": 0},
                "2001": {"status": 1},
            }
        }
    }
    mooc_tasks, v_done, v_total = parse_mooc_chapters_and_schedule(
        chapters, schedule, course, "https://changjiang.yuketang.cn"
    )
    assert v_done == 1
    assert v_total == 2

    learn_tasks = parse_learn_activities(
        [{"type": 19, "title": "作业1", "courseware_id": "w1", "is_finished": False}],
        course,
        "https://changjiang.yuketang.cn",
    )
    merged = merge_course_layers(learn_tasks, mooc_tasks)
    hw_items = [t for t in merged if t.category == "作业"]
    assert len(hw_items) == 1
    assert hw_items[0].platform_done is True


def test_parse_dom_rows_captures_both_done_and_undone():
    course = CourseMeta(classroom_id="101", course_name="有机化学")
    rows = [
        {"text": "第一章测验\n截止时间：2026-12-28 23:59\n未提交", "href": "/v2/web/studentLog/101"},
        {"text": "绪论作业\n已完成", "href": "/v2/web/studentLog/101"},
        {"text": "停课通知\n请同学们注意", "href": "/v2/web/studentLog/101"},
    ]
    tasks = parse_dom_rows(rows, course, "https://changjiang.yuketang.cn")
    assert len(tasks) == 2
    assert any(t.title == "绪论作业" and t.platform_done is True for t in tasks)
    assert any(t.title == "第一章测验" and t.platform_done is False for t in tasks)


def test_real_changjiang_chapter_schedule_dict_done_total_and_leaf_types():
    course = CourseMeta(classroom_id="25240709", course_name="有机化学 I1")
    chapters = {
        "data": {
            "course_chapter": [
                {
                    "name": "第一章 绪论",
                    "section_leaf_list": [
                        {
                            "id": 48966316,
                            "name": "第一周学习任务",
                            "leaf_type": 3,
                            "score_deadline": 1801411199000,
                        },
                        {
                            "id": 48966318,
                            "name": "绪论随堂作业1",
                            "leaf_type": 6,
                            "score_deadline": 1801411199000,
                        },
                        {
                            "id": 48966353,
                            "name": "第四章课后作业",
                            "leaf_type": 6,
                            "score_deadline": 1801411199000,
                        },
                        {
                            "id": 48966321,
                            "name": "第一章 作业4",
                            "leaf_type": 4,
                            "score_deadline": 1801411199000,
                        },
                    ],
                },
                {
                    "name": "第二章 有机化合物的命名",
                    "section_leaf_list": [
                        {
                            "id": 48966324,
                            "name": "随堂作业",
                            "leaf_type": 6,
                            "score_deadline": 1801411199000,
                        },
                    ],
                },
            ]
        }
    }
    schedule = {
        "data": {
            "leaf_schedules": {
                "48966316": 1,
                "48966318": {"total": 1, "done": 1},
                "48966353": {"total": 4, "done": 0},
                "48966321": 0,
                "48966324": {"total": 2, "done": 2},
            }
        }
    }
    tasks, v_done, v_total = parse_mooc_chapters_and_schedule(
        chapters, schedule, course, "https://changjiang.yuketang.cn"
    )
    assert len(tasks) == 5
    # 图文 (leaf_type 3) counted in courseware/video progress too
    assert v_done == 1 and v_total == 1

    by_raw = {t.raw_id: t for t in tasks}
    assert by_raw["48966316"].category == "视频/课件"
    assert by_raw["48966316"].platform_done is True
    assert by_raw["48966316"].platform_status == "已读"
    assert by_raw["48966316"].deadline_text == "2027-01-31 23:59"

    assert by_raw["48966318"].category == "作业"
    assert by_raw["48966318"].platform_done is True
    assert by_raw["48966318"].platform_status == "已完成（1/1）"

    assert by_raw["48966353"].category == "作业"
    assert by_raw["48966353"].platform_done is False
    assert by_raw["48966353"].platform_status == "未完成（0/4）"

    assert by_raw["48966321"].category == "作业"
    assert by_raw["48966321"].platform_done is False

    # Generic title like "随堂作业" gets chapter prefix for clarity
    assert "第二章" in by_raw["48966324"].title and "随堂作业" in by_raw["48966324"].title
    assert by_raw["48966324"].platform_done is True
    assert by_raw["48966324"].platform_status == "已完成（2/2）"


def test_learn_activities_extracts_nested_content_score_d_and_leaf_id():
    course = CourseMeta(classroom_id="25242512", course_name="大学物理Ⅲ2")
    acts = [
        {
            "classroom_id": 25242512,
            "title": "第13次课作业-第13章",
            "content": {
                "sku_id": 12451041,
                "score_d": 1801411199000,
                "leaf_id": 52981059,
            },
            "create_time": 1797912685000,
            "courseware_id": "2574264",
            "type": 19,
            "id": 36728015,
        }
    ]
    tasks = parse_learn_activities(acts, course, "https://changjiang.yuketang.cn")
    assert len(tasks) == 1
    assert tasks[0].raw_id == "52981059"
    assert tasks[0].deadline_text == "2027-01-31 23:59"
    assert tasks[0].extra["courseware_id"] == "2574264"


def test_type5_exam_paper_numeric_status_and_score_never_ambiguous():
    course = CourseMeta(classroom_id="999", course_name="概率统计")
    acts = [
        {
            "type": 5,
            "courseware_id": "p1",
            "title": "第二章测试(5)",
            "status": 3,
            "score": 100,
            "total_score": 100,
            "problem_count": 11,
            "progress": 0,
            "unfinished": 0,
            "is_single_paper": True,
            "deadline": 1793931480000,
        },
        {
            "type": 5,
            "courseware_id": "p2",
            "title": "第三次作业",
            "status": 2,
            "score": None,
            "total_score": 10,
            "problem_count": 1,
            "progress": 0,
            "is_single_paper": True,
        },
        {
            "type": 5,
            "courseware_id": "p3",
            "title": "未开始测验",
            "status": 0,
            "score": None,
            "total_score": 60,
            "progress": 0,
            "is_single_paper": True,
        },
        {
            "type": 5,
            "courseware_id": "p4",
            "title": "答题中测验",
            "status": 1,
            "score": None,
            "total_score": 60,
            "progress": 0,
            "is_single_paper": True,
        },
    ]
    tasks = parse_learn_activities(acts, course, "https://changjiang.yuketang.cn")
    by_id = {t.raw_id: t for t in tasks}
    assert by_id["p1"].platform_done is True
    assert "100/100" in by_id["p1"].platform_status
    assert by_id["p2"].platform_done is True
    assert "已提交" in by_id["p2"].platform_status
    assert by_id["p3"].platform_done is False
    assert by_id["p3"].platform_status == "未开始"
    assert by_id["p4"].platform_done is False
    assert by_id["p4"].platform_status == "进行中"
