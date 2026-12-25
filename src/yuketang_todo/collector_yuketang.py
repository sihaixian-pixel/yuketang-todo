from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Callable

from playwright.sync_api import BrowserContext, Page

from .browser import (
    get_primary_page,
    is_yuketang_logged_in,
    open_persistent_context,
    wait_for_yuketang_login,
)
from .models import (
    LOCAL_TZ,
    NO_DEADLINE_TEXT,
    VIDEO_CATEGORY,
    CourseMeta,
    TaskItem,
    make_yuketang_task_id,
    normalize_title,
    parse_deadline,
    sanitize_http_url,
)
from .storage import AppState, AppStorage
from .sync_engine import CollectedSyncBatch

LogFn = Callable[[str], None]

_DONE_STATUS_WORDS = {
    "finished",
    "completed",
    "submitted",
    "done",
    "graded",
    "passed",
    "已完成",
    "已提交",
    "已批改",
    "已交",
    "已交卷",
    "已阅",
    "已作答",
    "互评完成",
}
_UNDONE_STATUS_WORDS = {
    "unfinished",
    "uncompleted",
    "unsubmitted",
    "pending",
    "todo",
    "doing",
    "in_progress",
    "未完成",
    "未提交",
    "未作答",
    "进行中",
    "待提交",
    "待完成",
    "未开始",
    "未交",
    "补交",
}
_HOMEWORK_TITLE_RE = re.compile(
    r"作业|测验|测试|考试|练习|主观题|客观题|互评|试卷|随堂|习题|quiz|homework|exam",
    re.IGNORECASE,
)
_EXAM_TITLE_RE = re.compile(
    r"考试|期中|期末|试卷|测验|随堂测|测试|exam|quiz",
    re.IGNORECASE,
)
_DONE_TEXT_RE = re.compile(r"已完成|已提交|已批改|已交卷|已作答|已阅|完成率\s*100%")
_UNDONE_TEXT_RE = re.compile(
    r"未完成|未提交|未作答|待提交|待完成|未开始|进行中|未交|去完成|开始作答|继续作答"
)


def _extract_course_list(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("list", "courses", "classroom_list", "items"):
            val = data.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def parse_yuketang_courses(
    payload: dict[str, Any],
    base_url: str,
    include_archived: bool = False,
    default_tracked: bool = False,
) -> list[CourseMeta]:
    base = base_url.rstrip("/")
    raw_courses = _extract_course_list(payload)
    courses: list[CourseMeta] = []
    seen_ids: set[str] = set()
    for row in raw_courses:
        course_info = row.get("course") if isinstance(row.get("course"), dict) else {}
        teacher_info = row.get("teacher") if isinstance(row.get("teacher"), dict) else {}
        cid = row.get("classroom_id") or row.get("id") or course_info.get("classroom_id")
        if not cid:
            continue
        cid_str = str(cid)
        if cid_str in seen_ids:
            continue
        archived = bool(
            row.get("is_archive") or row.get("archived") or row.get("is_archived") or False
        )
        if archived and not include_archived:
            continue
        name = (
            course_info.get("name")
            or row.get("course_name")
            or row.get("name")
            or row.get("classroom_name")
            or f"课程 {cid_str}"
        )
        teacher = teacher_info.get("name") or row.get("teacher_name") or ""
        courses.append(
            CourseMeta(
                classroom_id=cid_str,
                course_name=str(name).strip(),
                teacher_name=str(teacher).strip(),
                url=f"{base}/v2/web/studentLog/{cid_str}",
                tracked=default_tracked,
                platform_archived=archived,
            )
        )
        seen_ids.add(cid_str)
    return courses


def classify_activity(act_type: int | None, title: str, raw: dict[str, Any]) -> str | None:
    """Classify Yuketang activity into task category or None to ignore."""
    # Known Yuketang learn-log activity types:
    # 9 = announcement/notice, 15 = chapter bundle (expanded via course/chapter or pub_news),
    # 14 = lesson, 2 = PPT/courseware, 16 = published doc/PPT leaf, 17 = video,
    # 4/5/6/18/19/20/21 = homework / exercise / exam / discussion / quiz variants
    if act_type in {9, 15}:
        return None
    if act_type == 17:
        return VIDEO_CATEGORY

    def _hw_or_exam_label() -> str:
        if _EXAM_TITLE_RE.search(title):
            if any(k in title.lower() for k in ("考试", "期中", "期末", "试卷", "exam")):
                return "考试"
            return "测验"
        return "作业"

    has_problem_meta = any(
        isinstance(raw.get(k), (int, float)) and raw.get(k) > 0
        for k in ("problem_count", "total_count", "question_count")
    ) or bool(raw.get("has_problem"))
    has_hw_fields = any(
        raw.get(k) not in (None, "", 0)
        for k in (
            "homework_id",
            "problem_set_id",
            "exam_id",
            "quiz_id",
            "deadline",
            "end_time",
            "submit_deadline",
        )
    )

    if act_type == 2:
        if has_problem_meta or _HOMEWORK_TITLE_RE.search(title):
            return _hw_or_exam_label()
        return VIDEO_CATEGORY

    if act_type == 16:
        if has_problem_meta or _HOMEWORK_TITLE_RE.search(title):
            return _hw_or_exam_label()
        return VIDEO_CATEGORY

    if act_type == 14:
        if has_problem_meta or _EXAM_TITLE_RE.search(title):
            return "测验"
        return None

    if act_type in {4, 5, 6, 18, 19, 20, 21}:
        return _hw_or_exam_label()

    if _HOMEWORK_TITLE_RE.search(title) or has_hw_fields or has_problem_meta:
        return _hw_or_exam_label()

    return None


def evaluate_completion(raw: dict[str, Any]) -> tuple[bool | None, str]:
    """Return (is_done_or_None_if_ambiguous, human_readable_status)."""
    for key in (
        "is_finished",
        "is_complete",
        "finished",
        "submitted",
        "has_submitted",
        "is_submit",
        "is_done",
    ):
        if key in raw and raw[key] is not None:
            val = raw[key]
            if isinstance(val, bool):
                return (True, "已完成") if val else (False, "未完成")
            if isinstance(val, (int, float)):
                return (True, "已完成") if int(val) == 1 else (False, "未完成")

    for key in (
        "user_status",
        "complete_status",
        "submit_status",
        "status_text",
        "status_label",
        "state_text",
    ):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            norm = val.strip().lower()
            if norm in _DONE_STATUS_WORDS or any(
                w in norm for w in ("已完成", "已提交", "已批改", "已交卷", "已作答")
            ):
                return True, val.strip()
            if norm in _UNDONE_STATUS_WORDS or any(
                w in norm for w in ("未完成", "未提交", "未作答", "进行中", "待提交", "未开始")
            ):
                return False, val.strip()

    for done_key, total_key in (
        ("completed_count", "total_count"),
        ("finish_count", "total_count"),
        ("done_count", "problem_count"),
        ("count", "total"),
    ):
        done_val = raw.get(done_key)
        total_val = raw.get(total_key)
        if (
            isinstance(done_val, (int, float))
            and isinstance(total_val, (int, float))
            and total_val > 0
        ):
            if done_val >= total_val:
                return True, f"已完成（{int(done_val)}/{int(total_val)}）"
            return False, f"进行中（{int(done_val)}/{int(total_val)}）"

    for key in ("completion", "progress", "rate"):
        val = raw.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fval = float(val)
            if fval >= 100 or (0 < fval <= 1.0 and fval >= 0.999):
                return True, "已完成"
            if fval > 0:
                pct = int(round(fval * 100)) if fval <= 1.0 else int(round(fval))
                return False, f"进行中（{pct}%）"

    status = raw.get("status")
    if isinstance(status, str) and status.strip():
        norm = status.strip().lower()
        if norm in _DONE_STATUS_WORDS:
            return True, status.strip()
        if norm in _UNDONE_STATUS_WORDS:
            return False, status.strip()

    # Yuketang type=5 quiz/exam/paper payloads expose integer status + score/total_score:
    # 0 = 未开始, 1 = 进行中, 2 = 已提交（待批改）, 3 = 已批改/已完成
    is_paper_like = (
        raw.get("type") in {4, 5, 20}
        or "is_single_paper" in raw
        or "total_score" in raw
        or "score" in raw
    )
    if is_paper_like:
        def _fmt_score(val: Any) -> str:
            f = float(val)
            return str(int(f)) if f.is_integer() else f"{f:g}"

        score_val = raw.get("score")
        total_score_val = raw.get("total_score")
        has_score = isinstance(score_val, (int, float)) and not isinstance(score_val, bool)
        has_total = (
            isinstance(total_score_val, (int, float))
            and not isinstance(total_score_val, bool)
            and total_score_val > 0
        )
        if isinstance(status, (int, float)) and not isinstance(status, bool):
            st_int = int(status)
            if st_int == 3:
                if has_score and has_total:
                    return True, f"已完成（{_fmt_score(score_val)}/{_fmt_score(total_score_val)}分）"
                if has_score:
                    return True, f"已完成（{_fmt_score(score_val)}分）"
                return True, "已完成"
            if st_int == 2:
                return True, "已提交（待批改）"
            if st_int == 1:
                return False, "进行中"
            if st_int == 0:
                return False, "未开始"
        if has_score:
            if has_total:
                return True, f"已完成（{_fmt_score(score_val)}/{_fmt_score(total_score_val)}分）"
            return True, f"已完成（{_fmt_score(score_val)}分）"

    return None, "未完成（待核实）"


def _extract_deadline_raw(raw: dict[str, Any]) -> Any:
    dl_keys = (
        "deadline",
        "score_deadline",
        "end_time",
        "submit_deadline",
        "finish_time",
        "limit_time",
        "due_time",
        "endTime",
        "score_d",
    )
    for key in dl_keys:
        val = raw.get(key)
        if val not in (None, "", 0, "0"):
            return val
    content = raw.get("content")
    if isinstance(content, dict):
        for key in dl_keys:
            val = content.get(key)
            if val not in (None, "", 0, "0"):
                return val
    return None


def parse_learn_activities(
    activities: list[dict[str, Any]],
    course: CourseMeta,
    base_url: str,
    include_exams: bool = True,
    now_ts: int | None = None,
) -> list[TaskItem]:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    base = base_url.rstrip("/")
    cid = course.classroom_id
    items: list[TaskItem] = []

    for raw in activities:
        if not isinstance(raw, dict):
            continue
        act_type_raw = raw.get("type") if raw.get("type") is not None else raw.get("actype")
        try:
            act_type = int(act_type_raw) if act_type_raw is not None else None
        except (TypeError, ValueError):
            act_type = None

        title = str(
            raw.get("title")
            or raw.get("name")
            or raw.get("courseware_name")
            or raw.get("homework_name")
            or ""
        ).strip()
        if not title:
            continue

        category = classify_activity(act_type, title, raw)
        if category is None:
            continue
        if category == "考试" and not include_exams:
            continue

        done_flag, status_text = evaluate_completion(raw)
        ambiguous = done_flag is None
        # Preserve tri-state bool | None so cached confirmed completions are never clobbered by ambiguous list items
        platform_done: bool | None = done_flag

        deadline_ts, deadline_text = parse_deadline(_extract_deadline_raw(raw), now=now_ts)

        content = raw.get("content") if isinstance(raw.get("content"), dict) else {}
        leaf_id = str(content.get("leaf_id") or raw.get("leaf_id") or "").strip()
        courseware_id = str(raw.get("courseware_id") or "").strip()
        raw_id = (
            leaf_id
            or courseware_id
            or str(
                raw.get("homework_id")
                or raw.get("problem_set_id")
                or raw.get("exam_id")
                or raw.get("id")
                or ""
            )
        )
        url = f"{base}/v2/web/studentLog/{cid}" if cid else f"{base}/v2/web/index"
        safe_raw_url = sanitize_http_url(raw.get("url"))
        if safe_raw_url:
            url = safe_raw_url

        items.append(
            TaskItem(
                id=make_yuketang_task_id(cid, raw_id, title),
                source="yuketang",
                course_id=cid,
                course_name=course.course_name,
                raw_id=raw_id,
                title=title,
                category=category,
                platform_deadline_ts=deadline_ts,
                platform_deadline_text=deadline_text,
                url=url,
                platform_done=platform_done,
                platform_status=status_text,
                extra={
                    "type": act_type,
                    "layer": "learn_log",
                    "leaf_id": leaf_id,
                    "courseware_id": courseware_id,
                    "needs_detail": bool(
                        not bool(platform_done)
                        and category != VIDEO_CATEGORY
                        and (ambiguous or deadline_ts is None)
                    ),
                },
            )
        )
    return items


def _is_schedule_entry_done(entry: Any, leaf_type: int | None = None) -> tuple[bool, str]:
    done_word = "已读" if leaf_type == 3 else "已完成"
    undone_word = "未读" if leaf_type == 3 else "未开始"

    if isinstance(entry, bool):
        return (True, done_word) if entry else (False, undone_word)
    if isinstance(entry, (int, float)):
        fval = float(entry)
        if fval >= 0.95:
            return True, done_word
        if fval > 0:
            pct = int(round(fval * 100)) if fval <= 1.0 else int(round(fval))
            return False, f"进行中（{pct}%）"
        return False, undone_word
    if isinstance(entry, dict):
        # Changjiang Yuketang homework format: {"total": N, "done": K}
        total_val = entry.get("total")
        done_val = entry.get("done")
        if (
            isinstance(total_val, (int, float))
            and not isinstance(total_val, bool)
            and isinstance(done_val, (int, float))
            and not isinstance(done_val, bool)
        ):
            t_i = int(total_val)
            d_i = int(done_val)
            if t_i > 0 and d_i >= t_i:
                return True, f"已完成（{d_i}/{t_i}）"
            if d_i > 0:
                return False, f"进行中（{d_i}/{t_i}）"
            if t_i > 0:
                return False, f"未完成（0/{t_i}）"
            return False, "未开始"

        if entry.get("done") is True or entry.get("is_finished") is True:
            return True, done_word
        st = entry.get("status")
        if isinstance(st, (int, float)) and not isinstance(st, bool):
            if int(st) == 1:
                return True, done_word
            if int(st) in {2, 3}:
                return False, "进行中"
            if int(st) == 0:
                return False, undone_word
        rate = entry.get("rate") or entry.get("progress") or entry.get("watch_ratio")
        if isinstance(rate, (int, float)) and not isinstance(rate, bool):
            fval = float(rate)
            if fval >= 100 or (0 < fval <= 1.0 and fval >= 0.95):
                return True, done_word
            if fval > 0:
                pct = int(round(fval * 100)) if fval <= 1.0 else int(round(fval))
                return False, f"进行中（{pct}%）"
    return False, "未完成"


def _iter_mooc_leaves(chapter_payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    data = chapter_payload.get("data")
    if not isinstance(data, dict):
        return []
    chapters = (
        data.get("course_chapter")
        or data.get("chapters")
        or data.get("content_info")
        or []
    )
    if not isinstance(chapters, list):
        return []
    leaves: list[tuple[str, dict[str, Any]]] = []
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        ch_name = str(ch.get("name") or "").strip()
        # pub_news format has chapter.leaf_list and chapter.section_list[].leaf_list
        for direct_leaf in ch.get("leaf_list") or []:
            if isinstance(direct_leaf, dict):
                leaves.append((ch_name, direct_leaf))
        for sec in ch.get("section_list") or []:
            if isinstance(sec, dict):
                for leaf in sec.get("leaf_list") or []:
                    if isinstance(leaf, dict):
                        leaves.append((ch_name, leaf))
        # mooc-api course/chapter format has chapter.section_leaf_list
        for sec in ch.get("section_leaf_list") or []:
            if not isinstance(sec, dict):
                continue
            nested = sec.get("leaf_list")
            if isinstance(nested, list) and nested:
                for leaf in nested:
                    if isinstance(leaf, dict):
                        leaves.append((ch_name, leaf))
            else:
                leaves.append((ch_name, sec))
    return leaves


_GENERIC_LEAF_TITLE_RE = re.compile(
    r"^(随堂作业|课后作业|作业|测验|随堂测|讨论|练习|练习题|作业\d+|测验\d+)$"
)


def _format_leaf_title(chapter_name: str, raw_title: str) -> str:
    if not chapter_name:
        return raw_title
    if chapter_name in raw_title or raw_title in chapter_name:
        return raw_title
    if _GENERIC_LEAF_TITLE_RE.match(raw_title) or len(raw_title) <= 6:
        return f"{chapter_name} · {raw_title}"
    return raw_title


def parse_mooc_chapters_and_schedule(
    chapter_payload: dict[str, Any],
    schedule_payload: dict[str, Any] | None,
    course: CourseMeta,
    base_url: str,
    include_exams: bool = True,
    fallback_deadline_raw: Any = None,
    now_ts: int | None = None,
) -> tuple[list[TaskItem], int, int]:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    base = base_url.rstrip("/")
    cid = course.classroom_id

    schedules: dict[str, Any] = {}
    if isinstance(schedule_payload, dict):
        sdata = schedule_payload.get("data")
        if isinstance(sdata, dict) and isinstance(sdata.get("leaf_schedules"), dict):
            schedules = {str(k): v for k, v in sdata["leaf_schedules"].items()}
        elif isinstance(schedule_payload.get("leaf_schedules"), dict):
            schedules = {str(k): v for k, v in schedule_payload["leaf_schedules"].items()}

    tasks: list[TaskItem] = []
    video_done = 0
    video_total = 0

    for ch_name, leaf in _iter_mooc_leaves(chapter_payload):
        leaf_id = str(leaf.get("id") or leaf.get("leaf_id") or "").strip()
        raw_title = str(leaf.get("name") or leaf.get("title") or "").strip()
        if not raw_title:
            continue
        lt_raw = leaf.get("leaf_type")
        try:
            leaf_type = int(lt_raw) if lt_raw is not None else None
        except (TypeError, ValueError):
            leaf_type = None

        sched = schedules.get(leaf_id)
        if sched is not None:
            is_done, status_text = _is_schedule_entry_done(sched, leaf_type=leaf_type)
        else:
            is_done = False
            status_text = "未读" if leaf_type == 3 else "未开始"

        if leaf_type in {0, 3, 7}:
            video_total += 1
            if is_done:
                video_done += 1
            category = VIDEO_CATEGORY
        elif leaf_type == 4:
            category = "作业" if _HOMEWORK_TITLE_RE.search(raw_title) else "讨论"
        elif leaf_type == 5:
            category = "考试"
        elif leaf_type == 6:
            category = (
                "考试"
                if _EXAM_TITLE_RE.search(raw_title)
                and any(k in raw_title.lower() for k in ("考试", "期中", "期末", "试卷", "exam"))
                else ("测验" if _EXAM_TITLE_RE.search(raw_title) else "作业")
            )
        else:
            continue

        if category == "考试" and not include_exams:
            continue

        title = _format_leaf_title(ch_name, raw_title)
        dl_raw = _extract_deadline_raw(leaf)
        if dl_raw is None:
            dl_raw = fallback_deadline_raw
        dl_ts, dl_text = parse_deadline(dl_raw, now=now_ts)

        leaf_url = sanitize_http_url(leaf.get("learningSpaceUrl")) or f"{base}/v2/web/studentLog/{cid}"

        tasks.append(
            TaskItem(
                id=make_yuketang_task_id(cid, leaf_id, raw_title),
                source="yuketang",
                course_id=cid,
                course_name=course.course_name,
                raw_id=leaf_id,
                title=title,
                category=category,
                platform_deadline_ts=dl_ts,
                platform_deadline_text=dl_text,
                url=leaf_url,
                platform_done=is_done,
                platform_status=status_text,
                extra={
                    "layer": "mooc",
                    "leaf_type": leaf_type,
                    "chapter_name": ch_name,
                    "leaf_id": leaf_id,
                },
            )
        )

    return tasks, video_done, video_total


def _merge_status_into(prev: TaskItem, other: TaskItem) -> None:
    if other.platform_done is True and prev.platform_done is not True:
        prev.platform_done = True
        prev.platform_status = other.platform_status or "已完成"
        prev.extra["needs_detail"] = False
    elif prev.platform_done is None and other.platform_done is not None:
        prev.platform_done = other.platform_done
        if other.platform_status:
            prev.platform_status = other.platform_status
    if prev.platform_deadline_ts is None and other.platform_deadline_ts is not None:
        prev.platform_deadline_ts = other.platform_deadline_ts
        prev.platform_deadline_text = other.platform_deadline_text


def merge_course_layers(
    learn_tasks: list[TaskItem],
    mooc_tasks: list[TaskItem],
) -> list[TaskItem]:
    """Merge learn-log items (primary) with MOOC chapter/schedule items without duplication."""
    merged: list[TaskItem] = []
    by_raw_id: dict[str, TaskItem] = {}
    by_cat_title: dict[tuple[bool, str], TaskItem] = {}

    for item in learn_tasks:
        is_video = item.category == VIDEO_CATEGORY
        key_title = (is_video, normalize_title(item.title))
        # Within learn_tasks, deduplicate by raw_id when present; only fall back to title if raw_id is empty
        if item.raw_id:
            prev = by_raw_id.get(item.raw_id)
        else:
            prev = by_cat_title.get(key_title) if key_title[1] else None

        if prev is None:
            merged.append(item)
            if item.raw_id:
                by_raw_id[item.raw_id] = item
            if key_title[1] and key_title not in by_cat_title:
                by_cat_title[key_title] = item
        else:
            _merge_status_into(prev, item)

    for mitem in mooc_tasks:
        is_video = mitem.category == VIDEO_CATEGORY
        key_title = (is_video, normalize_title(mitem.title))
        prev = by_raw_id.get(mitem.raw_id) if mitem.raw_id else None
        if prev is None and key_title[1]:
            prev = by_cat_title.get(key_title)
        if prev is not None and (prev.category == VIDEO_CATEGORY) == is_video:
            _merge_status_into(prev, mitem)
        else:
            merged.append(mitem)
            if mitem.raw_id:
                by_raw_id[mitem.raw_id] = mitem
            if key_title[1] and key_title not in by_cat_title:
                by_cat_title[key_title] = mitem

    return merged


def parse_dom_rows(
    rows: list[dict[str, Any]],
    course: CourseMeta,
    base_url: str,
    include_exams: bool = True,
    now_ts: int | None = None,
) -> list[TaskItem]:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    base = base_url.rstrip("/")
    cid = course.classroom_id
    items: list[TaskItem] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            continue

        if not _HOMEWORK_TITLE_RE.search(text) and "截止" not in text:
            continue

        has_done = bool(_DONE_TEXT_RE.search(text))
        has_undone = bool(_UNDONE_TEXT_RE.search(text))
        platform_done = bool(has_done and not has_undone)

        if any(k in text for k in ("考试", "期中", "期末", "试卷")):
            category = "考试"
        elif any(k in text for k in ("测验", "测试", "随堂")):
            category = "测验"
        else:
            category = "作业"
        if category == "考试" and not include_exams:
            continue

        title = lines[0][:80]
        if title in {"作业", "测验", "考试", "练习"} and len(lines) > 1:
            title = lines[1][:80]

        deadline_ts, deadline_text = parse_deadline(text, now=now_ts)
        if deadline_ts is None:
            deadline_text = NO_DEADLINE_TEXT

        href = str(row.get("href") or "").strip()
        if href.startswith("/"):
            url = f"{base}{href}"
        else:
            safe_href = sanitize_http_url(href)
            url = safe_href if safe_href else (f"{base}/v2/web/studentLog/{cid}" if cid else f"{base}/v2/web/index")

        if platform_done:
            m_done = _DONE_TEXT_RE.search(text)
            status = m_done.group(0) if m_done else "已完成"
        else:
            m_undone = _UNDONE_TEXT_RE.search(text)
            status = m_undone.group(0) if m_undone else "未完成"

        items.append(
            TaskItem(
                id=make_yuketang_task_id(cid, "dom", title),
                source="yuketang",
                course_id=cid,
                course_name=course.course_name,
                raw_id="dom",
                title=title,
                category=category,
                platform_deadline_ts=deadline_ts,
                platform_deadline_text=deadline_text,
                url=url,
                platform_done=platform_done,
                platform_status=status,
                extra={"layer": "dom"},
            )
        )
    return items


def _fetch_json_in_page(
    page: Page,
    path: str,
    classroom_id: str | None = None,
    university_id: str | None = None,
) -> dict[str, Any] | None:
    try:
        res = page.evaluate(
            """async ({ path, cid, uid }) => {
                for (const xtbz of ['ykt', 'cloud']) {
                    const headers = { 'xtbz': xtbz };
                    if (cid) headers['classroom-id'] = String(cid);
                    if (uid) headers['university-id'] = String(uid);
                    try {
                        const r = await fetch(path, { credentials: 'include', headers });
                        if (!r.ok) continue;
                        const data = await r.json();
                        if (data && (data.errcode === 0 || data.code === 0 || data.data)) {
                            return { ok: true, xtbz, data };
                        }
                    } catch (e) {}
                }
                return { ok: false, data: null };
            }""",
            {"path": path, "cid": classroom_id, "uid": university_id},
        )
        if isinstance(res, dict) and res.get("ok") and isinstance(res.get("data"), dict):
            return res["data"]
    except Exception:
        pass
    return None


def _extract_activities_from_payload(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], bool | None]:
    data = payload.get("data")
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)], None
    if isinstance(data, dict):
        has_more: bool | None = bool(data["has_more"]) if "has_more" in data else None
        for key in ("activities", "list", "items", "logs"):
            val = data.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)], has_more
    return [], None


def _extract_dom_rows(page: Page) -> list[dict[str, Any]]:
    try:
        rows = page.evaluate(
            """() => {
                const selectors = [
                    '.activity-info',
                    '.lesson-item',
                    '.log-item',
                    '.el-card',
                    '[class*="activity"]',
                    '[class*="homework"]',
                    'li'
                ];
                const seen = new Set();
                const out = [];
                for (const sel of selectors) {
                    const els = document.querySelectorAll(sel);
                    for (const el of els) {
                        const text = (el.innerText || '').trim();
                        if (text.length < 6 || text.length > 400) continue;
                        if (!/(作业|测验|测试|考试|练习|截止|未完成|未提交|已完成|已提交)/.test(text)) continue;
                        if (seen.has(text)) continue;
                        seen.add(text);
                        const a = el.querySelector('a[href]');
                        out.push({ text, href: a ? a.getAttribute('href') : '' });
                    }
                    if (out.length >= 40) break;
                }
                return out.slice(0, 120);
            }"""
        )
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def _try_selective_detail_enrichment(
    page: Page,
    items: list[TaskItem],
    cached_done_keys: set[tuple[str, str]],
    max_requests: int = 30,
) -> int:
    fetched = 0
    for item in items:
        if fetched >= max_requests:
            break
        if not item.extra.get("needs_detail"):
            continue
        if not item.raw_id or item.raw_id == "dom":
            continue
        if (item.course_id, item.raw_id) in cached_done_keys:
            continue

        fetched += 1
        detail = _fetch_json_in_page(
            page,
            f"/v2/api/web/cards/detlist/{item.raw_id}?classroom_id={item.course_id}",
            classroom_id=item.course_id,
        )
        if not detail:
            detail = _fetch_json_in_page(
                page,
                f"/mooc-api/v1/lms/exercise/get_exercise_list/{item.raw_id}/",
                classroom_id=item.course_id,
            )
        if isinstance(detail, dict):
            node = detail.get("data") if isinstance(detail.get("data"), dict) else detail
            done_flag, status_text = evaluate_completion(node)
            if done_flag is not None:
                item.platform_done = bool(done_flag)
                item.platform_status = status_text
            if item.platform_deadline_ts is None:
                dl_ts, dl_text = parse_deadline(_extract_deadline_raw(node))
                if dl_ts is not None:
                    item.platform_deadline_ts = dl_ts
                    item.platform_deadline_text = dl_text
        item.extra["needs_detail"] = False
        time.sleep(0.2)
    return fetched


def _fetch_courses_with_context(
    context: BrowserContext,
    base_url: str,
    config: dict[str, Any],
    log_cb: LogFn,
    wait_login: bool,
) -> CollectedSyncBatch:
    timeout = int(config.get("login_timeout_seconds") or 240)
    include_archived_courses = bool(config.get("include_archived_courses", False))

    page = get_primary_page(context)
    index_url = f"{base_url}/v2/web/index"
    log_cb(f"[长江雨课堂] 正在获取课程列表 ({index_url}) ...")
    try:
        page.goto(index_url, wait_until="domcontentloaded", timeout=45000)
        time.sleep(1.2)
    except Exception as exc:
        return CollectedSyncBatch(
            ok=False,
            message=f"打开长江雨课堂失败：{exc}",
            warnings=[str(exc)],
        )

    if not is_yuketang_logged_in(page):
        if not wait_login:
            return CollectedSyncBatch(
                ok=False,
                message="雨课堂登录已过期，请点击重新登录。",
                auth_expired=True,
            )
        if not wait_for_yuketang_login(page, timeout, log_cb):
            return CollectedSyncBatch(
                ok=False,
                message="长江雨课堂未完成登录，已取消获取课程列表。",
                auth_expired=True,
            )

    courses_payload = _fetch_json_in_page(page, "/v2/api/web/courses/list?identity=2")
    if not courses_payload:
        return CollectedSyncBatch(
            ok=False,
            message="无法获取长江雨课堂课程列表，请检查学校域名配置或稍后重试。",
        )

    courses = parse_yuketang_courses(
        courses_payload,
        base_url=base_url,
        include_archived=include_archived_courses,
        default_tracked=False,
    )
    msg = f"已获取 {len(courses)} 门课程，请勾选需要同步的科目。"
    log_cb(f"[长江雨课堂] {msg}")
    return CollectedSyncBatch(
        ok=True,
        message=msg,
        courses=courses,
        scanned_course_ids=set(),
        tasks=[],
        warnings=[],
    )


def fetch_yuketang_courses(
    storage: AppStorage,
    config: dict[str, Any],
    existing_state: AppState,
    log_cb: LogFn,
    interactive_fallback: bool = True,
    force_visible: bool = False,
) -> CollectedSyncBatch:
    base_url = str(config.get("yuketang_base_url") or "https://changjiang.yuketang.cn").rstrip("/")
    use_headless = (not interactive_fallback) or (
        bool(config.get("headless_sync", True)) and not force_visible
    )

    if use_headless:
        with open_persistent_context(storage, config, log_cb=log_cb, headless=True) as context:
            batch = _fetch_courses_with_context(
                context,
                base_url=base_url,
                config=config,
                log_cb=log_cb,
                wait_login=False,
            )
        if not batch.auth_expired or not interactive_fallback:
            return batch
        log_cb("[长江雨课堂] 静默检测登录态已过期，正在打开可见 Edge 窗口以便微信扫码登录...")

    with open_persistent_context(storage, config, log_cb=log_cb, headless=False) as context:
        return _fetch_courses_with_context(
            context,
            base_url=base_url,
            config=config,
            log_cb=log_cb,
            wait_login=interactive_fallback,
        )


def _scan_with_context(
    context: BrowserContext,
    base_url: str,
    config: dict[str, Any],
    existing_state: AppState,
    storage: AppStorage,
    log_cb: LogFn,
    wait_login: bool,
    selected_course_ids: set[str] | None = None,
) -> CollectedSyncBatch:
    timeout = int(config.get("login_timeout_seconds") or 240)
    include_exams = bool(config.get("include_exams", True))
    include_archived_courses = bool(config.get("include_archived_courses", False))
    warnings: list[str] = []

    page = get_primary_page(context)
    index_url = f"{base_url}/v2/web/index"
    log_cb(f"[长江雨课堂] 正在打开 {index_url} ...")
    try:
        page.goto(index_url, wait_until="domcontentloaded", timeout=45000)
        time.sleep(1.5)
    except Exception as exc:
        return CollectedSyncBatch(
            ok=False,
            message=f"打开长江雨课堂失败：{exc}",
            warnings=[str(exc)],
        )

    if not is_yuketang_logged_in(page):
        if not wait_login:
            return CollectedSyncBatch(
                ok=False,
                message="雨课堂登录已过期，请点击重新登录。",
                auth_expired=True,
            )
        if not wait_for_yuketang_login(page, timeout, log_cb):
            return CollectedSyncBatch(
                ok=False,
                message="长江雨课堂未完成登录，已取消同步。",
                auth_expired=True,
            )

    courses_payload = _fetch_json_in_page(page, "/v2/api/web/courses/list?identity=2")
    if not courses_payload:
        return CollectedSyncBatch(
            ok=False,
            message="无法获取长江雨课堂课程列表，请检查学校域名配置或稍后重试。",
        )

    courses = parse_yuketang_courses(
        courses_payload,
        base_url=base_url,
        include_archived=include_archived_courses,
        default_tracked=False,
    )
    tracked_courses: list[CourseMeta] = []
    skipped_untracked = 0
    for c in courses:
        if selected_course_ids is not None:
            if c.classroom_id in selected_course_ids:
                c.tracked = True
                tracked_courses.append(c)
            else:
                c.tracked = False
                skipped_untracked += 1
        else:
            prev = existing_state.courses.get(c.classroom_id)
            if prev is not None and prev.tracked:
                c.tracked = True
                tracked_courses.append(c)
            else:
                c.tracked = False
                skipped_untracked += 1

    if not tracked_courses:
        msg = (
            f"已获取 {len(courses)} 门课程，但当前未勾选任何要同步的科目，已跳过扫描。"
            if courses
            else "未在长江雨课堂找到任何课程。"
        )
        log_cb(f"[长江雨课堂] {msg}")
        return CollectedSyncBatch(
            ok=True,
            message=msg,
            courses=courses,
            scanned_course_ids=set(),
            tasks=[],
            warnings=warnings,
        )

    log_cb(
        f"[长江雨课堂] 共发现 {len(courses)} 门课程，本次仅扫描已选的 {len(tracked_courses)} 门"
        + (f"（跳过 {skipped_untracked} 门未选课程）" if skipped_untracked else "")
        + "。"
    )

    cached_done_keys = {
        (t.course_id, t.raw_id)
        for t in existing_state.tasks
        if t.source == "yuketang" and t.platform_done is True and t.raw_id
    }

    all_tasks: list[TaskItem] = []
    scanned_course_ids: set[str] = set()
    debug_snapshot: dict[str, Any] = {
        "base_url": base_url,
        "courses_count": len(courses),
        "tracked_courses_count": len(tracked_courses),
        "courses": [c.to_dict() for c in courses],
        "sample_activities": [],
        "mooc_hits": 0,
        "detail_fetches": 0,
        "dom_fallback_courses": [],
    }

    for idx, course in enumerate(tracked_courses, start=1):
        cid = course.classroom_id
        cname = course.course_name
        log_cb(f"[长江雨课堂] ({idx}/{len(tracked_courses)}) 正在扫描：{cname}")

        course_activities: list[dict[str, Any]] = []
        api_first_page_ok = False
        pagination_truncated = False
        for page_no in range(30):
            api_path = (
                f"/v2/api/web/logs/learn/{cid}?actype=-1&page={page_no}&offset=20&sort=-1"
            )
            payload = _fetch_json_in_page(page, api_path, classroom_id=cid)
            if not payload:
                break
            if page_no == 0:
                api_first_page_ok = True
            batch, has_more = _extract_activities_from_payload(payload)
            if not batch:
                break
            course_activities.extend(batch)
            if len(debug_snapshot["sample_activities"]) < 12:
                debug_snapshot["sample_activities"].extend(batch[:3])
            if has_more is False or (has_more is None and len(batch) < 20):
                break
            if page_no == 29:
                pagination_truncated = True
            time.sleep(0.2)

        learn_tasks = parse_learn_activities(
            course_activities, course, base_url=base_url, include_exams=include_exams
        )
        # Track course recent activity from create_time so "近180天活跃" works even without deadlines
        for act in course_activities:
            ct_ts, _ = parse_deadline(act.get("create_time"))
            if ct_ts is not None and (course.last_activity_ts is None or ct_ts > course.last_activity_ts):
                course.last_activity_ts = ct_ts

        # Layer 3: MOOC / LMS chapter tree & official leaf_schedules (expands 50+ unit bundles & gives exact done/total!)
        mooc_tasks: list[TaskItem] = []
        leaf_schedules_map: dict[str, Any] = {}
        try:
            meta_payload = _fetch_json_in_page(
                page, f"/v2/api/web/classrooms/{cid}?role=5", classroom_id=cid
            )
            mdata = meta_payload.get("data") if isinstance(meta_payload, dict) else None
            if isinstance(mdata, dict):
                sign = mdata.get("course_sign") or mdata.get("sign")
                uv_id = mdata.get("uv_id") or mdata.get("university_id")
                class_end = mdata.get("class_end")
                ce_ts, _ = parse_deadline(mdata.get("class_start") or class_end)
                if ce_ts is not None and (course.last_activity_ts is None or ce_ts > course.last_activity_ts):
                    course.last_activity_ts = ce_ts

                if sign and uv_id:
                    # Changjiang Yuketang uses classroom_id as `cid` in mooc-api chapter & schedule
                    chap = _fetch_json_in_page(
                        page,
                        f"/mooc-api/v1/lms/learn/course/chapter?cid={cid}&sign={sign}&term=latest&uv_id={uv_id}&classroom_id={cid}",
                        classroom_id=cid,
                        university_id=str(uv_id),
                    )
                    if not chap and mdata.get("course_id"):
                        alt_cid = mdata["course_id"]
                        chap = _fetch_json_in_page(
                            page,
                            f"/mooc-api/v1/lms/learn/course/chapter?cid={alt_cid}&sign={sign}&term=latest&uv_id={uv_id}&classroom_id={cid}",
                            classroom_id=cid,
                            university_id=str(uv_id),
                        )
                    sched = _fetch_json_in_page(
                        page,
                        f"/mooc-api/v1/lms/learn/course/schedule?cid={cid}&sign={sign}&term=latest&uv_id={uv_id}&classroom_id={cid}",
                        classroom_id=cid,
                        university_id=str(uv_id),
                    )
                    if isinstance(sched, dict):
                        sdata = sched.get("data")
                        if isinstance(sdata, dict) and isinstance(sdata.get("leaf_schedules"), dict):
                            leaf_schedules_map = {str(k): v for k, v in sdata["leaf_schedules"].items()}
                    if chap:
                        mooc_tasks, v_done, v_total = parse_mooc_chapters_and_schedule(
                            chap,
                            sched,
                            course,
                            base_url=base_url,
                            include_exams=include_exams,
                            fallback_deadline_raw=class_end,
                        )
                        course.mooc_video_done = v_done
                        course.mooc_video_total = v_total
                        if mooc_tasks or v_total > 0:
                            debug_snapshot["mooc_hits"] += 1

                # Fallback expansion for type=15 bundles via pub_news if chapter endpoint returned nothing
                if not mooc_tasks:
                    bundle_ids = [
                        (str(a.get("courseware_id") or ""), _extract_deadline_raw(a))
                        for a in course_activities
                        if a.get("type") == 15 and a.get("courseware_id")
                    ]
                    for b_id, b_dl in bundle_ids[:5]:
                        pub = _fetch_json_in_page(
                            page,
                            f"/c27/online_courseware/xty/kls/pub_news/{b_id}/",
                            classroom_id=cid,
                        )
                        if pub:
                            b_tasks, bv_done, bv_total = parse_mooc_chapters_and_schedule(
                                pub,
                                {"data": {"leaf_schedules": leaf_schedules_map}},
                                course,
                                base_url=base_url,
                                include_exams=include_exams,
                                fallback_deadline_raw=b_dl,
                            )
                            mooc_tasks.extend(b_tasks)
                            course.mooc_video_done += bv_done
                            course.mooc_video_total += bv_total
                            time.sleep(0.15)
        except Exception:
            pass

        # Enrich standalone learn_log items directly from official leaf_schedules by leaf_id
        if leaf_schedules_map:
            for lt_item in learn_tasks:
                lid = str(lt_item.extra.get("leaf_id") or lt_item.raw_id or "")
                if lid and lid in leaf_schedules_map:
                    done_val, st_text = _is_schedule_entry_done(leaf_schedules_map[lid])
                    lt_item.platform_done = done_val
                    lt_item.platform_status = st_text
                    lt_item.extra["needs_detail"] = False

        course_tasks = merge_course_layers(learn_tasks, mooc_tasks)

        # Layer 4: per-course DOM fallback ONLY when API yielded zero tasks
        dom_failed = False
        if not course_tasks:
            debug_snapshot["dom_fallback_courses"].append(cname)
            captured: list[dict[str, Any]] = []

            def _on_resp(resp: Any) -> None:
                try:
                    if cid in (resp.url or "") and "json" in (
                        resp.headers.get("content-type") or ""
                    ).lower():
                        data = resp.json()
                        if isinstance(data, dict):
                            captured.append(data)
                except Exception:
                    pass

            page.on("response", _on_resp)
            try:
                page.goto(
                    f"{base_url}/v2/web/studentLog/{cid}",
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                time.sleep(2.2)
                for label in ("作业", "测验", "考试"):
                    try:
                        tab = page.get_by_text(label, exact=True).first
                        if tab.is_visible(timeout=400):
                            tab.click(timeout=1200)
                            time.sleep(1.0)
                    except Exception:
                        pass
                cap_tasks: list[TaskItem] = []
                for cap in captured:
                    acts, _ = _extract_activities_from_payload(cap)
                    if acts:
                        cap_tasks.extend(
                            parse_learn_activities(
                                acts, course, base_url=base_url, include_exams=include_exams
                            )
                        )
                dom_rows = _extract_dom_rows(page)
                dom_tasks = parse_dom_rows(
                    dom_rows, course, base_url=base_url, include_exams=include_exams
                )
                course_tasks = merge_course_layers(cap_tasks, dom_tasks)
            except Exception as exc:
                dom_failed = True
                warnings.append(f"{cname} 页面兜底读取失败：{exc}")
            finally:
                try:
                    page.remove_listener("response", _on_resp)
                except Exception:
                    pass

        scan_clean = (api_first_page_ok or not dom_failed) and not pagination_truncated
        if scan_clean:
            scanned_course_ids.add(cid)
        all_tasks.extend(course_tasks)
        time.sleep(0.2)

    # Selective detail enrichment (bounded & throttled, skipping already-completed cache)
    debug_snapshot["detail_fetches"] = _try_selective_detail_enrichment(
        page, all_tasks, cached_done_keys=cached_done_keys, max_requests=30
    )

    debug_file = storage.save_debug_snapshot("yuketang_raw", debug_snapshot)
    msg = f"同步完成：扫描 {len(scanned_course_ids)} 门课程，读取 {len(all_tasks)} 项任务。"
    log_cb(f"[长江雨课堂] {msg}")
    return CollectedSyncBatch(
        ok=True,
        message=msg,
        courses=courses,
        scanned_course_ids=scanned_course_ids,
        tasks=all_tasks,
        warnings=warnings,
        debug_file=debug_file,
    )


def collect_yuketang(
    storage: AppStorage,
    config: dict[str, Any],
    existing_state: AppState,
    log_cb: LogFn,
    interactive_fallback: bool = True,
    force_visible: bool = False,
    selected_course_ids: set[str] | None = None,
) -> CollectedSyncBatch:
    base_url = str(config.get("yuketang_base_url") or "https://changjiang.yuketang.cn").rstrip("/")
    # Background/non-interactive sync MUST always stay headless so it never pops up surprise Edge windows
    use_headless = (not interactive_fallback) or (
        bool(config.get("headless_sync", True)) and not force_visible
    )

    if use_headless:
        with open_persistent_context(storage, config, log_cb=log_cb, headless=True) as context:
            batch = _scan_with_context(
                context,
                base_url=base_url,
                config=config,
                existing_state=existing_state,
                storage=storage,
                log_cb=log_cb,
                wait_login=False,
                selected_course_ids=selected_course_ids,
            )
        if not batch.auth_expired or not interactive_fallback:
            return batch
        log_cb("[长江雨课堂] 静默检测登录态已过期，正在打开可见 Edge 窗口以便微信扫码登录...")

    with open_persistent_context(storage, config, log_cb=log_cb, headless=False) as context:
        return _scan_with_context(
            context,
            base_url=base_url,
            config=config,
            existing_state=existing_state,
            storage=storage,
            log_cb=log_cb,
            wait_login=interactive_fallback,
            selected_course_ids=selected_course_ids,
        )
