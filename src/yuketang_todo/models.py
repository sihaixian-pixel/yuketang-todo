from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

LOCAL_TZ = timezone(timedelta(hours=8))

VIDEO_CATEGORY = "视频/课件"
DEFAULT_CATEGORIES = ["作业", "测验", "考试", "线下作业", VIDEO_CATEGORY, "自定义"]

URGENCY_ORDER = ["overdue", "urgent_24h", "soon_3d", "normal", "no_deadline"]
URGENCY_LABELS = {
    "overdue": "已逾期",
    "urgent_24h": "24小时内紧急",
    "soon_3d": "3天内截止",
    "normal": "后续待办",
    "no_deadline": "无明确截止时间",
}

NO_DEADLINE_TEXT = "无明确截止时间"


def now_iso() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def format_local_ts(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=LOCAL_TZ).strftime("%Y-%m-%d %H:%M")


def make_yuketang_task_id(classroom_id: str, raw_id: str, title: str) -> str:
    raw = f"yuketang|{classroom_id}|{raw_id}|{title.strip()}"
    return "ykt:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def make_custom_task_id() -> str:
    return "custom:" + uuid.uuid4().hex[:12]


_NORM_TITLE_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize_title(title: str) -> str:
    return _NORM_TITLE_RE.sub("", (title or "").strip()).lower()


def sanitize_http_url(raw: Any) -> str:
    """Return stripped URL only if scheme is http/https with non-empty host; else ''."""
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        parsed = urlparse(s)
    except ValueError:
        return ""
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return s
    return ""


def _collapse_md_line(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", (text or "").strip())


_FULL_DATE_RE = re.compile(
    r"(?P<y>20\d{2})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*(?P<d>\d{1,2})(?:\s*日)?"
    r"(?:[T\s]+(?P<H>\d{1,2})\s*:\s*(?P<M>\d{1,2})(?:\s*:\s*(?P<S>\d{1,2}))?)?"
)
_CN_MONTH_DAY_RE = re.compile(
    r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日"
    r"(?:\s+(?P<H>\d{1,2})\s*:\s*(?P<M>\d{1,2})(?:\s*:\s*(?P<S>\d{1,2}))?)?"
)
_RANGE_SEP_RE = re.compile(r"[~～至到—–]|\s-\s")


def _build_dt_ts(
    year: int, month: int, day: int, hour: int = 23, minute: int = 59, second: int = 0
) -> int | None:
    try:
        dt = datetime(year, month, day, hour, minute, second, tzinfo=LOCAL_TZ)
    except ValueError:
        return None
    return int(dt.timestamp())


def _parse_single_datetime_str(text: str, now_dt: datetime) -> int | None:
    s = text.strip()
    if not s:
        return None

    # ISO 8601 with explicit timezone (e.g. Z or +08:00)
    if re.search(r"(Z|[+-]\d{2}:\d{2})$", s):
        try:
            iso = s[:-1] + "+00:00" if s.endswith("Z") else s
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=LOCAL_TZ)
            return int(dt.timestamp())
        except ValueError:
            pass

    full_matches = list(_FULL_DATE_RE.finditer(s))
    if full_matches:
        m = full_matches[-1]
        y = int(m.group("y"))
        mo = int(m.group("m"))
        d = int(m.group("d"))
        H = int(m.group("H")) if m.group("H") is not None else 23
        M = int(m.group("M")) if m.group("M") is not None else 59
        S = int(m.group("S")) if m.group("S") is not None else 0
        return _build_dt_ts(y, mo, d, H, M, S)

    md_matches = list(_CN_MONTH_DAY_RE.finditer(s))
    if md_matches:
        m = md_matches[-1]
        mo = int(m.group("m"))
        d = int(m.group("d"))
        H = int(m.group("H")) if m.group("H") is not None else 23
        M = int(m.group("M")) if m.group("M") is not None else 59
        S = int(m.group("S")) if m.group("S") is not None else 0
        ts = _build_dt_ts(now_dt.year, mo, d, H, M, S)
        if ts is not None:
            if now_dt.timestamp() - ts > 180 * 86400:
                ts_next = _build_dt_ts(now_dt.year + 1, mo, d, H, M, S)
                if ts_next is not None:
                    return ts_next
            return ts

    return None


def parse_deadline(
    value: Any, now: int | float | datetime | None = None
) -> tuple[int | None, str]:
    """Parse timestamps, ISO strings, or localized Chinese deadlines into (epoch_s, text)."""
    if value is None or isinstance(value, bool):
        return None, NO_DEADLINE_TEXT

    if now is None:
        now_dt = datetime.now(LOCAL_TZ)
    elif isinstance(now, datetime):
        now_dt = now if now.tzinfo else now.replace(tzinfo=LOCAL_TZ)
    else:
        now_dt = datetime.fromtimestamp(float(now), tz=LOCAL_TZ)

    if isinstance(value, (int, float)):
        num = float(value)
        if num <= 0:
            return None, NO_DEADLINE_TEXT
        if num >= 1e12:
            ts = int(num / 1000)
        elif num >= 1e9:
            ts = int(num)
        else:
            return None, NO_DEADLINE_TEXT
        return ts, format_local_ts(ts)

    text = str(value).strip()
    if not text or text in {"0", "无", "不限", "无截止时间", NO_DEADLINE_TEXT, "长期有效", "永久有效", "-", "--"}:
        return None, NO_DEADLINE_TEXT

    if re.fullmatch(r"\d+(\.\d+)?", text):
        return parse_deadline(float(text), now=now_dt)

    parts = _RANGE_SEP_RE.split(text)
    if len(parts) >= 2:
        right = parts[-1].strip()
        right_ts = _parse_single_datetime_str(right, now_dt)
        if right_ts is not None:
            return right_ts, format_local_ts(right_ts)

    ts = _parse_single_datetime_str(text, now_dt)
    if ts is not None:
        return ts, format_local_ts(ts)

    return None, text if len(text) <= 40 else NO_DEADLINE_TEXT


_CN_WEEKDAY_MAP = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

_CN_HOUR_MAP = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
}

_NAT_PERIOD_PAT = r"(?:凌晨|早上|早晨|上午|中午|下午|午后|傍晚|晚上|夜里|早|晚)"
_NAT_CLOCK_PAT = (
    r"(?:"
    r"(?P<period>" + _NAT_PERIOD_PAT + r")?\s*"
    r"(?:"
    r"(?P<ch>\d{1,2})\s*[:：]\s*(?P<cm>\d{1,2})"
    r"|(?P<zh>\d{1,2}|十二|十一|[一二两三四五六七八九十零])\s*[点時时]\s*(?P<zm>半|一刻|三刻|\d{1,2}\s*分?)?"
    r")"
    r")"
)
_NAT_FULL_DATE_RE = re.compile(
    r"(?P<y>20\d{2})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*(?P<d>\d{1,2})(?:\s*[日号])?"
    r"(?:\s*" + _NAT_CLOCK_PAT + r")?"
)
_NAT_CN_MD_RE = re.compile(
    r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]"
    r"(?:\s*" + _NAT_CLOCK_PAT + r")?"
)
_NAT_NUM_MD_RE = re.compile(
    r"(?<![\d.第vV])(?P<m>1[0-2]|0?[1-9])\s*[./-]\s*(?P<d>[0-3]?\d)(?![\d.章节点题分%元])"
    r"(?:\s*" + _NAT_CLOCK_PAT + r")?"
)
_NAT_REL_DAY_RE = re.compile(
    r"(?P<rel>大后天|后天|后晚|明天|明日|明晚|明早|今天|今日|今晚|今早)"
    r"(?:\s*" + _NAT_CLOCK_PAT + r")?"
)
_NAT_WEEKDAY_RE = re.compile(
    r"(?<!每)(?P<wprefix>下下|下|本|这)?(?:周|星期|礼拜)(?P<wd>[一二三四五六日天])"
    r"(?:\s*" + _NAT_CLOCK_PAT + r")?"
)
_NAT_STANDALONE_CLOCK_RE = re.compile(
    r"(?P<period>" + _NAT_PERIOD_PAT + r")\s*"
    r"(?:"
    r"(?P<ch>\d{1,2})\s*[:：]\s*(?P<cm>\d{1,2})"
    r"|(?P<zh>\d{1,2}|十二|十一|[一二两三四五六七八九十零])\s*[点時时]\s*(?P<zm>半|一刻|三刻|\d{1,2}\s*分?)?"
    r")"
)


def _resolve_natural_clock(
    m: re.Match[str],
    implicit_period: str = "",
) -> tuple[int, int] | None:
    period = (m.groupdict().get("period") or implicit_period or "").strip()
    ch = m.groupdict().get("ch")
    cm = m.groupdict().get("cm")
    zh = m.groupdict().get("zh")
    zm = m.groupdict().get("zm")

    if ch is not None and cm is not None:
        hour = int(ch)
        minute = int(cm)
    elif zh is not None:
        hour = int(zh) if zh.isdigit() else _CN_HOUR_MAP.get(zh, -1)
        if zm is None or not zm.strip():
            minute = 0
        else:
            zms = zm.strip().rstrip("分")
            if zms == "半":
                minute = 30
            elif zms == "一刻":
                minute = 15
            elif zms == "三刻":
                minute = 45
            elif zms.isdigit():
                minute = int(zms)
            else:
                return None
    else:
        return None

    if period in {"下午", "午后", "傍晚", "晚上", "夜里", "晚"}:
        if 1 <= hour <= 11:
            hour += 12
    elif period == "中午":
        if 1 <= hour <= 5:
            hour += 12
    elif period == "凌晨":
        if hour == 12:
            hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def extract_deadline_from_text(
    text: str,
    now: int | float | datetime | None = None,
) -> tuple[int | None, str, str]:
    """Extract natural-language Chinese/ISO deadline from free-form task title.

    Returns (epoch_seconds, formatted_text, matched_phrase).
    """
    s = str(text or "").strip()
    if not s:
        return None, NO_DEADLINE_TEXT, ""

    if now is None:
        now_dt = datetime.now(LOCAL_TZ)
    elif isinstance(now, datetime):
        now_dt = now if now.tzinfo else now.replace(tzinfo=LOCAL_TZ)
    else:
        now_dt = datetime.fromtimestamp(float(now), tz=LOCAL_TZ)

    def _finish(
        target_date: datetime, m: re.Match[str], implicit_period: str = ""
    ) -> tuple[int | None, str, str] | None:
        clock = _resolve_natural_clock(m, implicit_period=implicit_period)
        if clock is not None:
            hour, minute = clock
        elif implicit_period == "早":
            hour, minute = 9, 0
        else:
            hour, minute = 23, 59
        ts = _build_dt_ts(target_date.year, target_date.month, target_date.day, hour, minute, 0)
        if ts is None:
            return None
        return ts, format_local_ts(ts), m.group(0).strip()

    # 1. Full YYYY-MM-DD / YYYY年MM月DD日
    m = _NAT_FULL_DATE_RE.search(s)
    if m:
        try:
            d = datetime(int(m.group("y")), int(m.group("m")), int(m.group("d")), tzinfo=LOCAL_TZ)
            res = _finish(d, m)
            if res:
                return res
        except ValueError:
            pass

    # 2. Chinese M月D日 / M月D号
    m = _NAT_CN_MD_RE.search(s)
    if m:
        mo, dy = int(m.group("m")), int(m.group("d"))
        try:
            d = datetime(now_dt.year, mo, dy, tzinfo=LOCAL_TZ)
            if (now_dt.date() - d.date()).days > 180:
                d = datetime(now_dt.year + 1, mo, dy, tzinfo=LOCAL_TZ)
            res = _finish(d, m)
            if res:
                return res
        except ValueError:
            pass

    # 3. Relative day words (今天/今晚/明天/明晚/后天/大后天)
    m = _NAT_REL_DAY_RE.search(s)
    if m:
        rel = m.group("rel")
        day_offset = 0
        implicit = ""
        if rel in {"今天", "今日", "今晚", "今早"}:
            day_offset = 0
        elif rel in {"明天", "明日", "明晚", "明早"}:
            day_offset = 1
        elif rel in {"后天", "后晚"}:
            day_offset = 2
        elif rel == "大后天":
            day_offset = 3
        if rel.endswith("晚"):
            implicit = "晚"
        elif rel.endswith("早"):
            implicit = "早"
        target_d = now_dt + timedelta(days=day_offset)
        res = _finish(target_d, m, implicit_period=implicit)
        if res:
            return res

    # 4. Weekday words (周五 / 本周五 / 下周三 / 星期天)
    m = _NAT_WEEKDAY_RE.search(s)
    if m:
        prefix = m.group("wprefix") or ""
        target_wd = _CN_WEEKDAY_MAP[m.group("wd")]
        today_wd = now_dt.weekday()
        week_monday = now_dt - timedelta(days=today_wd)
        if prefix == "下下":
            target_d = week_monday + timedelta(days=14 + target_wd)
        elif prefix == "下":
            target_d = week_monday + timedelta(days=7 + target_wd)
        elif prefix in {"本", "这"}:
            target_d = week_monday + timedelta(days=target_wd)
        else:
            delta = (target_wd - today_wd) % 7
            target_d = now_dt + timedelta(days=delta)
        res = _finish(target_d, m)
        if res:
            return res

    # 5. Numeric M.D / M/D (e.g., 12.28晚10点前)
    for m in _NAT_NUM_MD_RE.finditer(s):
        mo, dy = int(m.group("m")), int(m.group("d"))
        try:
            d = datetime(now_dt.year, mo, dy, tzinfo=LOCAL_TZ)
            if (now_dt.date() - d.date()).days > 180:
                d = datetime(now_dt.year + 1, mo, dy, tzinfo=LOCAL_TZ)
            res = _finish(d, m)
            if res:
                return res
        except ValueError:
            continue

    # 6. Standalone clock with explicit period (e.g., 下午5点交报告 -> today)
    m = _NAT_STANDALONE_CLOCK_RE.search(s)
    if m:
        res = _finish(now_dt, m)
        if res:
            return res

    return None, NO_DEADLINE_TEXT, ""


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days > 0:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    if hours > 0:
        return f"{hours} 小时 {minutes} 分" if minutes else f"{hours} 小时"
    return f"{max(1, minutes)} 分钟"


def compute_urgency(deadline_ts: int | None, now_ts: int | None = None) -> tuple[str, str]:
    if deadline_ts is None:
        return "no_deadline", NO_DEADLINE_TEXT
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    diff = int(deadline_ts) - int(now_ts)
    if diff < 0:
        return "overdue", f"已逾期 {_format_duration(-diff)}"
    if diff <= 86400:
        return "urgent_24h", f"剩余 {_format_duration(diff)}"
    if diff <= 3 * 86400:
        return "soon_3d", f"剩余 {_format_duration(diff)}"
    return "normal", f"剩余 {_format_duration(diff)}"


@dataclass
class CourseMeta:
    classroom_id: str
    course_name: str
    teacher_name: str = ""
    url: str = ""
    tracked: bool = True
    platform_archived: bool = False
    mooc_video_done: int = 0
    mooc_video_total: int = 0
    last_activity_ts: int | None = None
    last_synced_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CourseMeta":
        cid = str(data.get("classroom_id") or "").strip()
        lat = data.get("last_activity_ts")
        return cls(
            classroom_id=cid,
            course_name=str(data.get("course_name") or f"课程 {cid}").strip(),
            teacher_name=str(data.get("teacher_name") or "").strip(),
            url=str(data.get("url") or "").strip(),
            tracked=bool(data.get("tracked", True)),
            platform_archived=bool(data.get("platform_archived", False)),
            mooc_video_done=int(data.get("mooc_video_done") or 0),
            mooc_video_total=int(data.get("mooc_video_total") or 0),
            last_activity_ts=int(lat) if isinstance(lat, (int, float)) else None,
            last_synced_at=str(data.get("last_synced_at") or ""),
        )


@dataclass
class TaskItem:
    id: str
    source: str  # "yuketang" | "custom"
    course_id: str = ""
    course_name: str = "其他任务"
    raw_id: str = ""
    title: str = "未命名任务"
    category: str = "作业"
    platform_deadline_ts: int | None = None
    platform_deadline_text: str = NO_DEADLINE_TEXT
    custom_deadline_ts: int | None = None
    custom_deadline_text: str = ""
    custom_deadline_override: bool = False
    url: str = ""
    platform_done: bool | None = None
    platform_status: str = ""
    manual_done: bool | None = None
    missing_on_platform: bool = False
    note: str = ""
    archived: bool = False
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    completed_at: str = ""
    last_synced_at: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def deadline_ts(self) -> int | None:
        if self.source == "custom" or self.custom_deadline_override:
            return self.custom_deadline_ts
        return self.platform_deadline_ts

    @property
    def deadline_text(self) -> str:
        if self.source == "custom" or self.custom_deadline_override:
            if self.custom_deadline_ts is None:
                return self.custom_deadline_text or NO_DEADLINE_TEXT
            return self.custom_deadline_text or format_local_ts(self.custom_deadline_ts)
        if self.platform_deadline_ts is None:
            return self.platform_deadline_text or NO_DEADLINE_TEXT
        return self.platform_deadline_text or format_local_ts(self.platform_deadline_ts)

    @property
    def is_done(self) -> bool:
        if self.source == "custom":
            return bool(self.manual_done)
        if self.manual_done is not None:
            return bool(self.manual_done)
        return bool(self.platform_done)

    @property
    def done_source(self) -> str:
        if not self.is_done:
            return ""
        if self.source == "custom" or self.manual_done is True:
            return "manual"
        if self.platform_done is True:
            return "platform"
        return ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["deadline_ts"] = self.deadline_ts
        d["deadline_text"] = self.deadline_text
        d["is_done"] = self.is_done
        d["done_source"] = self.done_source
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskItem":
        source = str(data.get("source") or "custom")
        if source not in {"yuketang", "custom"}:
            source = "custom"

        def _opt_int(val: Any) -> int | None:
            if isinstance(val, bool) or val is None:
                return None
            if isinstance(val, (int, float)):
                return int(val)
            return None

        def _opt_bool(val: Any) -> bool | None:
            if val is None:
                return None
            return bool(val)

        p_ts = _opt_int(data.get("platform_deadline_ts"))
        p_txt = str(data.get("platform_deadline_text") or (format_local_ts(p_ts) if p_ts is not None else NO_DEADLINE_TEXT))
        c_ts = _opt_int(data.get("custom_deadline_ts"))
        c_override = bool(data.get("custom_deadline_override", source == "custom"))
        c_txt = str(
            data.get("custom_deadline_text")
            or (format_local_ts(c_ts) if c_ts is not None else (NO_DEADLINE_TEXT if c_override else ""))
        )

        # Graceful fallback for dicts with only top-level deadline_ts
        if p_ts is None and c_ts is None and data.get("deadline_ts") is not None:
            fallback_ts = _opt_int(data.get("deadline_ts"))
            fallback_txt = str(data.get("deadline_text") or (format_local_ts(fallback_ts) if fallback_ts else NO_DEADLINE_TEXT))
            if source == "custom":
                c_ts, c_txt, c_override = fallback_ts, fallback_txt, True
            else:
                p_ts, p_txt = fallback_ts, fallback_txt

        return cls(
            id=str(data.get("id") or make_custom_task_id()),
            source=source,
            course_id=str(data.get("course_id") or ""),
            course_name=str(data.get("course_name") or "其他任务").strip() or "其他任务",
            raw_id=str(data.get("raw_id") or ""),
            title=str(data.get("title") or "未命名任务").strip() or "未命名任务",
            category=str(data.get("category") or ("作业" if source == "yuketang" else "自定义")).strip(),
            platform_deadline_ts=p_ts,
            platform_deadline_text=p_txt,
            custom_deadline_ts=c_ts,
            custom_deadline_text=c_txt,
            custom_deadline_override=c_override,
            url=str(data.get("url") or "").strip(),
            platform_done=_opt_bool(data.get("platform_done")),
            platform_status=str(data.get("platform_status") or ""),
            manual_done=_opt_bool(data.get("manual_done")),
            missing_on_platform=bool(data.get("missing_on_platform", False)),
            note=str(data.get("note") or ""),
            archived=bool(data.get("archived", False)),
            created_at=str(data.get("created_at") or now_iso()),
            updated_at=str(data.get("updated_at") or now_iso()),
            completed_at=str(data.get("completed_at") or ""),
            last_synced_at=str(data.get("last_synced_at") or ""),
            extra=dict(data["extra"]) if isinstance(data.get("extra"), dict) else {},
        )


def sort_tasks(tasks: list[TaskItem]) -> list[TaskItem]:
    return sorted(
        tasks,
        key=lambda t: (
            0 if t.deadline_ts is not None else 1,
            t.deadline_ts if t.deadline_ts is not None else 0,
            t.course_name,
            t.title,
            t.id,
        ),
    )


def is_task_visible_under_settings(
    task: TaskItem,
    courses: dict[str, CourseMeta],
    ignored_ids: set[str],
    include_video_tasks: bool,
) -> bool:
    if task.id in ignored_ids:
        return False
    if task.course_id:
        course = courses.get(task.course_id)
        if course is not None and not course.tracked:
            return False
    if task.source == "yuketang":
        if task.category == VIDEO_CATEGORY and not include_video_tasks:
            return False
    return True


def _task_belongs_to_course(task: TaskItem, course: CourseMeta) -> bool:
    if task.course_id and task.course_id == course.classroom_id:
        return True
    if not task.course_id and task.source == "custom" and task.course_name == course.course_name:
        return True
    return False


def compute_course_stats(
    courses: dict[str, CourseMeta],
    tasks: list[TaskItem],
    ignored_ids: set[str],
    include_video_tasks: bool,
    now_ts: int | None = None,
) -> list[dict[str, Any]]:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())

    results: list[dict[str, Any]] = []
    for course in courses.values():
        ykt_course_tasks = [
            t
            for t in tasks
            if t.source == "yuketang"
            and t.course_id == course.classroom_id
            and t.id not in ignored_ids
        ]
        # Archived completed Yuketang homework still counts so archiving never drops progress
        hw_tasks = [t for t in ykt_course_tasks if t.category != VIDEO_CATEGORY]
        hw_total = len(hw_tasks)
        hw_done = sum(1 for t in hw_tasks if t.is_done)

        vid_tasks = [t for t in ykt_course_tasks if t.category == VIDEO_CATEGORY]
        if course.mooc_video_total >= len(vid_tasks) and course.mooc_video_total > 0:
            video_done = min(course.mooc_video_done, course.mooc_video_total)
            video_total = course.mooc_video_total
        else:
            video_total = len(vid_tasks)
            video_done = sum(1 for t in vid_tasks if t.is_done)

        if hw_total > 0:
            progress_pct = round(hw_done * 100 / hw_total)
            progress_basis = "homework"
        elif video_total > 0:
            progress_pct = round(video_done * 100 / video_total)
            progress_basis = "video"
        else:
            progress_pct = 0
            progress_basis = "none"

        video_pct = round(video_done * 100 / video_total) if video_total > 0 else 0

        pending_tasks = [
            t
            for t in tasks
            if t.id not in ignored_ids
            and not t.archived
            and not t.is_done
            and _task_belongs_to_course(t, course)
            and (include_video_tasks or t.category != VIDEO_CATEGORY)
        ]
        overdue_count = sum(
            1 for t in pending_tasks if t.deadline_ts is not None and t.deadline_ts < now_ts
        )

        entry = course.to_dict()
        entry.update(
            {
                "hw_done": hw_done,
                "hw_total": hw_total,
                "video_done": video_done,
                "video_total": video_total,
                "video_pct": video_pct,
                "progress_pct": progress_pct,
                "progress_basis": progress_basis,
                "pending_count": len(pending_tasks),
                "overdue_count": overdue_count,
            }
        )
        results.append(entry)

    results.sort(
        key=lambda c: (
            0 if c["tracked"] else 1,
            -c["pending_count"],
            c["course_name"],
        )
    )
    return results


def compute_global_stats(
    tasks: list[TaskItem],
    courses: dict[str, CourseMeta],
    ignored_ids: set[str],
    include_video_tasks: bool,
    now_ts: int | None = None,
) -> dict[str, Any]:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())

    visible = [
        t
        for t in tasks
        if is_task_visible_under_settings(t, courses, ignored_ids, include_video_tasks)
    ]
    pending = [t for t in visible if not t.archived and not t.is_done]
    completed_active = [t for t in visible if not t.archived and t.is_done]
    completed_total = [t for t in visible if t.is_done]
    archived_count = sum(1 for t in visible if t.archived)

    overdue = 0
    urgent_24h = 0
    soon_3d = 0
    for t in pending:
        code, _ = compute_urgency(t.deadline_ts, now_ts)
        if code == "overdue":
            overdue += 1
        elif code == "urgent_24h":
            urgent_24h += 1
        elif code == "soon_3d":
            soon_3d += 1

    course_stats = compute_course_stats(
        courses, tasks, ignored_ids, include_video_tasks, now_ts=now_ts
    )
    tracked_courses = [c for c in course_stats if c["tracked"]]
    overall_hw_done = sum(c["hw_done"] for c in tracked_courses)
    overall_hw_total = sum(c["hw_total"] for c in tracked_courses)
    overall_progress_pct = (
        round(overall_hw_done * 100 / overall_hw_total) if overall_hw_total > 0 else 0
    )

    return {
        "pending": len(pending),
        "overdue": overdue,
        "urgent_24h": urgent_24h,
        "soon_3d": soon_3d,
        "custom_pending": sum(1 for t in pending if t.source == "custom"),
        "yuketang_pending": sum(1 for t in pending if t.source == "yuketang"),
        "completed_active": len(completed_active),
        "completed_total": len(completed_total),
        "auto_completed": sum(1 for t in completed_total if t.done_source == "platform"),
        "archived_count": archived_count,
        "tracked_courses": len(tracked_courses),
        "total_courses": len(courses),
        "overall_hw_done": overall_hw_done,
        "overall_hw_total": overall_hw_total,
        "overall_progress_pct": overall_progress_pct,
    }


def _done_badge_text(task: TaskItem) -> str:
    if not task.is_done:
        if task.missing_on_platform:
            return "平台未再出现"
        return task.platform_status or "待完成"
    if task.done_source == "platform":
        return "雨课堂已提交"
    return "手动勾选"


def render_todo_markdown(
    tasks: list[TaskItem],
    courses: dict[str, CourseMeta],
    ignored_ids: set[str],
    include_video_tasks: bool = False,
    include_done: bool = True,
    now_ts: int | None = None,
) -> str:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    now_str = datetime.fromtimestamp(now_ts, tz=LOCAL_TZ).strftime("%Y-%m-%d %H:%M")

    visible = [
        t
        for t in sort_tasks(tasks)
        if not t.archived
        and is_task_visible_under_settings(t, courses, ignored_ids, include_video_tasks)
    ]
    pending = [t for t in visible if not t.is_done]
    done = [t for t in visible if t.is_done]

    stats = compute_global_stats(
        tasks, courses, ignored_ids, include_video_tasks, now_ts=now_ts
    )

    lines = [
        "# 学习待办清单（长江雨课堂 + 自定义任务）",
        "",
        f"> 更新时间：{now_str}",
        f"> 待完成：**{len(pending)}** 项（雨课堂 {stats['yuketang_pending']} / 自定义 {stats['custom_pending']}） · 已完成：{len(done)} 项 · 课程作业总进度：{stats['overall_hw_done']}/{stats['overall_hw_total']}（{stats['overall_progress_pct']}%）",
        "",
    ]

    if not pending:
        lines.append("当前没有未完成的待办任务。")
        lines.append("")
    else:
        buckets: dict[str, list[tuple[TaskItem, str]]] = {k: [] for k in URGENCY_ORDER}
        for t in pending:
            code, countdown = compute_urgency(t.deadline_ts, now_ts)
            buckets[code].append((t, countdown))

        for code in URGENCY_ORDER:
            entries = buckets[code]
            if not entries:
                continue
            lines.append(f"## {URGENCY_LABELS[code]}（{len(entries)}）")
            lines.append("")
            for t, countdown in entries:
                src_label = "雨课堂" if t.source == "yuketang" else "自定义"
                safe_url = sanitize_http_url(t.url)
                clean_title = _collapse_md_line(t.title)
                clean_course = _collapse_md_line(t.course_name)
                clean_dl = _collapse_md_line(t.deadline_text)
                title_part = f"[{clean_title}]({safe_url})" if safe_url else clean_title
                dl_part = (
                    f"{clean_dl}（{countdown}）"
                    if t.deadline_ts is not None
                    else clean_dl
                )
                if t.source == "yuketang" and t.custom_deadline_override:
                    dl_part += " [已改时间]"
                clean_note = _collapse_md_line(t.note)
                note_part = f" · 备注：{clean_note}" if clean_note else ""
                lines.append(
                    f"- [ ] **[{src_label}]** {clean_course} · {t.category}：{title_part}"
                    f" — 截止：{dl_part} · 状态：{_done_badge_text(t)}{note_part}"
                )
            lines.append("")

    if include_done and done:
        lines.append(f"## 已完成（{len(done)}）")
        lines.append("")
        for t in done:
            src_label = "雨课堂" if t.source == "yuketang" else "自定义"
            safe_url = sanitize_http_url(t.url)
            clean_title = _collapse_md_line(t.title)
            clean_course = _collapse_md_line(t.course_name)
            clean_dl = _collapse_md_line(t.deadline_text)
            title_part = f"[{clean_title}]({safe_url})" if safe_url else clean_title
            clean_note = _collapse_md_line(t.note)
            note_part = f" · 备注：{clean_note}" if clean_note else ""
            lines.append(
                f"- [x] **[{src_label}]** {clean_course} · {t.category}：{title_part}"
                f" — 截止：{clean_dl} · {_done_badge_text(t)}{note_part}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_csv(tasks: list[TaskItem], now_ts: int | None = None) -> str:
    if now_ts is None:
        now_ts = int(datetime.now(LOCAL_TZ).timestamp())
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "紧急程度",
            "来源",
            "课程名称",
            "类型",
            "任务标题",
            "完成状态",
            "截止时间",
            "已手动改时间",
            "倒计时",
            "备注",
            "链接",
        ]
    )
    for t in sort_tasks(tasks):
        code, countdown = compute_urgency(t.deadline_ts, now_ts)
        writer.writerow(
            [
                "已完成" if t.is_done else URGENCY_LABELS[code],
                "长江雨课堂" if t.source == "yuketang" else "自定义任务",
                t.course_name,
                t.category,
                t.title,
                _done_badge_text(t),
                t.deadline_text,
                "是" if (t.source == "yuketang" and t.custom_deadline_override) else "否",
                "—" if t.is_done else countdown,
                t.note,
                t.url,
            ]
        )
    return buf.getvalue()
