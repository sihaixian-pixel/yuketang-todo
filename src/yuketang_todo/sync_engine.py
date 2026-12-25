from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import VIDEO_CATEGORY, CourseMeta, TaskItem, normalize_title, now_iso
from .storage import AppState


@dataclass
class CollectedSyncBatch:
    ok: bool
    message: str
    courses: list[CourseMeta] = field(default_factory=list)
    scanned_course_ids: set[str] = field(default_factory=set)
    tasks: list[TaskItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    debug_file: str = ""
    auth_expired: bool = False
    synced_at: str = field(default_factory=now_iso)


@dataclass
class MergeReport:
    courses_scanned: int = 0
    added: int = 0
    updated: int = 0
    auto_completed: int = 0
    missing_marked: int = 0
    skipped_ignored: int = 0

    def summary_text(self) -> str:
        parts = [f"扫描 {self.courses_scanned} 门课程"]
        if self.added:
            parts.append(f"新增 {self.added} 项")
        if self.auto_completed:
            parts.append(f"自动打勾完成 {self.auto_completed} 项")
        if not self.added and not self.auto_completed:
            parts.append(f"已更新 {self.updated} 项")
        if self.missing_marked:
            parts.append(f"{self.missing_marked} 项平台未再出现")
        return "同步完成：" + "，".join(parts) + "。"


def _merge_courses(state: AppState, batch: CollectedSyncBatch) -> None:
    for inc in batch.courses:
        cid = inc.classroom_id
        if not cid:
            continue
        prev = state.courses.get(cid)
        if prev is None:
            if cid in batch.scanned_course_ids:
                inc.last_synced_at = batch.synced_at
            state.courses[cid] = inc
        else:
            prev.course_name = inc.course_name or prev.course_name
            if inc.teacher_name:
                prev.teacher_name = inc.teacher_name
            if inc.url:
                prev.url = inc.url
            prev.platform_archived = inc.platform_archived
            if cid in batch.scanned_course_ids:
                if inc.mooc_video_total > 0 or prev.mooc_video_total == 0:
                    prev.mooc_video_done = inc.mooc_video_done
                    prev.mooc_video_total = inc.mooc_video_total
                if inc.last_activity_ts is not None and (
                    prev.last_activity_ts is None or inc.last_activity_ts > prev.last_activity_ts
                ):
                    prev.last_activity_ts = inc.last_activity_ts
                prev.last_synced_at = batch.synced_at


def _find_matching_task(
    inc: TaskItem,
    by_id: dict[str, TaskItem],
    by_raw_id: dict[tuple[str, str], TaskItem],
    by_title: dict[tuple[str, bool, str], list[TaskItem]],
    seen_ids: set[str],
) -> TaskItem | None:
    if inc.id in by_id:
        return by_id[inc.id]
    inc_has_stable_id = bool(inc.raw_id) and inc.raw_id != "dom"
    if inc_has_stable_id:
        found = by_raw_id.get((inc.course_id, inc.raw_id))
        if found is not None:
            return found
    # Smooth migration: match items previously indexed by courseware_id before leaf_id extraction
    cw_id = str(inc.extra.get("courseware_id") or "").strip()
    if cw_id:
        found_cw = by_raw_id.get((inc.course_id, cw_id))
        if found_cw is not None and found_cw.id not in seen_ids:
            return found_cw

    inc_is_video = inc.category == VIDEO_CATEGORY
    inc_is_cross_layer = (not inc_has_stable_id) or (inc.extra.get("layer") == "mooc")
    norm_key = (inc.course_id, inc_is_video, normalize_title(inc.title))
    candidates = by_title.get(norm_key) or []
    if not candidates:
        return None

    # Only fall back to title match for unkeyed/DOM/MOOC items or candidates lacking a stable raw_id;
    # distinct learn_log items with different non-empty raw_ids (e.g. multiple "随堂测验") must NOT collapse.
    eligible = [
        cand
        for cand in candidates
        if cand.id not in seen_ids
        and (
            inc_is_cross_layer
            or not cand.raw_id
            or cand.raw_id == "dom"
            or cand.extra.get("layer") == "mooc"
        )
    ]
    for cand in eligible:
        if cand.category == inc.category:
            return cand
    if eligible:
        return eligible[0]
    return None


def merge_yuketang_courses_only(state: AppState, batch: CollectedSyncBatch) -> int:
    """Merge freshly fetched course directory without scanning or altering task states."""
    if not batch.ok:
        if batch.auth_expired:
            state.meta["auth_expired"] = True
        return 0
    state.meta["auth_expired"] = False
    _merge_courses(state, batch)
    state.meta["courses_fetched_at"] = batch.synced_at
    return len(batch.courses)


def merge_yuketang_sync(state: AppState, batch: CollectedSyncBatch) -> MergeReport:
    report = MergeReport(courses_scanned=len(batch.scanned_course_ids))

    if not batch.ok:
        state.meta["last_sync_ok"] = False
        state.meta["last_sync_at"] = batch.synced_at
        state.meta["last_sync_message"] = batch.message
        state.meta["warnings"] = list(batch.warnings)
        if batch.debug_file:
            state.meta["debug_file"] = batch.debug_file
        if batch.auth_expired:
            state.meta["auth_expired"] = True
        return report

    state.meta["auth_expired"] = False
    _merge_courses(state, batch)

    by_id: dict[str, TaskItem] = {}
    by_raw_id: dict[tuple[str, str], TaskItem] = {}
    by_title: dict[tuple[str, bool, str], list[TaskItem]] = {}

    for t in state.tasks:
        if t.source != "yuketang":
            continue
        by_id[t.id] = t
        if t.raw_id and t.raw_id != "dom":
            by_raw_id[(t.course_id, t.raw_id)] = t
        by_title.setdefault(
            (t.course_id, t.category == VIDEO_CATEGORY, normalize_title(t.title)), []
        ).append(t)

    seen_existing_ids: set[str] = set()

    for inc in batch.tasks:
        if inc.source != "yuketang":
            continue
        if inc.id in state.ignored_ids:
            report.skipped_ignored += 1
            continue

        prev = _find_matching_task(inc, by_id, by_raw_id, by_title, seen_existing_ids)
        if prev is not None:
            if prev.id in state.ignored_ids:
                report.skipped_ignored += 1
                continue
            seen_existing_ids.add(prev.id)

            prev.course_name = inc.course_name or prev.course_name
            prev.title = inc.title or prev.title
            if inc.raw_id and inc.raw_id != "dom":
                prev.raw_id = inc.raw_id
                by_raw_id[(prev.course_id, prev.raw_id)] = prev
            if inc.category:
                prev.category = inc.category
            if inc.url:
                prev.url = inc.url

            # Update platform deadline silently; NEVER overwrite manual deadline override
            if inc.platform_deadline_ts is not None or prev.platform_deadline_ts is None:
                prev.platform_deadline_ts = inc.platform_deadline_ts
                prev.platform_deadline_text = inc.platform_deadline_text

            prev.missing_on_platform = False

            # Auto-check state machine: preserve prior confirmed completion when incoming is ambiguous (None)
            was_platform_done = bool(prev.platform_done)
            if inc.platform_done is not None:
                now_platform_done = bool(inc.platform_done)
                if inc.platform_status:
                    prev.platform_status = inc.platform_status
            else:
                now_platform_done = was_platform_done
                if not was_platform_done and inc.platform_status:
                    prev.platform_status = inc.platform_status
            prev.platform_done = now_platform_done

            if not was_platform_done and now_platform_done:
                prev.manual_done = None
                if not prev.completed_at:
                    prev.completed_at = batch.synced_at
                report.auto_completed += 1
            elif now_platform_done and prev.manual_done is None and not prev.completed_at:
                prev.completed_at = batch.synced_at

            if inc.extra:
                prev.extra = {**prev.extra, **inc.extra}
            prev.last_synced_at = batch.synced_at
            prev.updated_at = batch.synced_at
            report.updated += 1
        else:
            new_task = TaskItem.from_dict(inc.to_dict())
            new_task.source = "yuketang"
            new_task.created_at = batch.synced_at
            new_task.updated_at = batch.synced_at
            new_task.last_synced_at = batch.synced_at
            new_task.missing_on_platform = False
            if new_task.platform_done is True and not new_task.completed_at:
                new_task.completed_at = batch.synced_at
            state.tasks.append(new_task)

            by_id[new_task.id] = new_task
            if new_task.raw_id and new_task.raw_id != "dom":
                by_raw_id[(new_task.course_id, new_task.raw_id)] = new_task
            by_title.setdefault(
                (new_task.course_id, new_task.category == VIDEO_CATEGORY, normalize_title(new_task.title)),
                [],
            ).append(new_task)
            seen_existing_ids.add(new_task.id)
            report.added += 1

    # Flag previously unfinished synced items absent from a cleanly scanned tracked course
    for t in state.tasks:
        if t.source != "yuketang":
            continue
        if t.id in state.ignored_ids or t.id in seen_existing_ids:
            continue
        if t.course_id not in batch.scanned_course_ids:
            continue
        course = state.courses.get(t.course_id)
        if course is not None and not course.tracked:
            continue
        if t.is_done or t.archived or t.missing_on_platform:
            continue
        t.missing_on_platform = True
        t.updated_at = batch.synced_at
        report.missing_marked += 1

    # Refresh course last_activity_ts from synced tasks when available
    for t in state.tasks:
        if t.source != "yuketang" or t.course_id not in state.courses:
            continue
        c = state.courses[t.course_id]
        if t.platform_deadline_ts is not None:
            if c.last_activity_ts is None or t.platform_deadline_ts > c.last_activity_ts:
                c.last_activity_ts = t.platform_deadline_ts

    state.meta["last_sync_ok"] = True
    state.meta["last_sync_at"] = batch.synced_at
    state.meta["last_sync_message"] = (
        batch.message
        if (report.courses_scanned == 0 and not batch.tasks and batch.message)
        else report.summary_text()
    )
    state.meta["warnings"] = list(batch.warnings)
    if batch.debug_file:
        state.meta["debug_file"] = batch.debug_file
    return report
