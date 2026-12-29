"""Structured views of the portal's exam rows, retaining its unparsed text separately."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import NamedTuple
import json
import re
import unicodedata

from .academic_calendar import TERMS


ZONE = "Asia/Shanghai"
BEIJING = timezone(timedelta(hours=8))
DATE = r"(\d{4})-(\d{1,2})-(\d{1,2})"
CLOCK = r"(\d{1,2}):(\d{2})(?::(\d{2}))?"
WHEN = re.compile(
    DATE + r"(?:\s*\(?(?:周|星期)([一二三四五六日天])\)?\s*|\s+)" + CLOCK
    + r"(?:\s*(?:-|–|—|~|至)\s*(?:" + DATE + r"\s+)?" + CLOCK + r")?"
)
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,149}")


def _normalize(value):
    return unicodedata.normalize("NFKC", value).strip()


def _classification(label):
    if re.fullmatch(r"(?:课程|期末|期中)?论文(?:提交)?(?:截止(?:时间)?)?", label):
        return "paper"
    if re.fullmatch(r"(?:期中|期末|正式|开卷|闭卷)?(?:考试|补考|缓考|笔试|口试|机考|开卷|闭卷)", label):
        return "exam"
    return "unknown"


def _conflicts(method, stage, explicit):
    if _classification(method) != _classification(explicit):
        return True
    if (("开卷" in method and "闭卷" in explicit) or
            ("闭卷" in method and "开卷" in explicit)):
        return True
    phase = re.match(r"期中|期末|缓考|补考", explicit)
    return bool(phase and stage and phase[0] != stage)


def _kind(name, meta):
    # A title itself may discuss examinations or papers. The current portal
    # renders method and phase separately, after the course and section.
    explicit = meta.get("exam_type")
    method = meta.get("assessment_type")
    if method:
        kind = _classification(_normalize(method))
        if explicit and _conflicts(_normalize(method), _normalize(meta.get("assessment_stage") or ""), _normalize(explicit)):
            return "unknown"
        return kind
    suffix = re.search(r"\(([^()]+)\)$", _normalize(name))
    return _classification(_normalize(explicit or (suffix[1] if suffix else "")))


def _identity(meta, kind):
    def identifier(key):
        value = meta.get(key)
        if (isinstance(value, str) and IDENTIFIER.fullmatch(value)
                and value.lower() not in {"0", "none", "null", "undefined", "unknown", "tbd", "na"}):
            return value
        return None

    semester = identifier("semester_id")
    for field in ("arrangement_id", "exam_id"):
        if identifier(field):
            return (field, semester, identifier(field)), "provided", None
    # Section and semester IDs must both come from the portal. Avoid changing
    # identities when the exam is moved, renamed or marked as finished.
    section = identifier("lesson_id")
    assessment = meta.get("exam_type")
    if semester and section and assessment and kind != "unknown":
        return ("section", semester, section, _normalize(assessment)), "composite", None
    section_code = identifier("section")
    stage = _normalize(meta.get("assessment_stage") or "")
    if semester and section_code and stage in {"期中", "期末", "补考", "缓考"} and kind != "unknown":
        return ("section_code", semester, section_code, stage), "composite", None
    if not semester:
        return None, "unknown", "missing_semester"
    if not (section or section_code):
        return None, "unknown", "missing_section"
    return None, "unknown", "unknown_assessment"


class _Time(NamedTuple):
    status: str
    start: str | None = None
    end: str | None = None
    due: str | None = None
    reported: str | None = None


def _times(kind, raw):
    value = _normalize(raw)
    if kind == "paper":
        value = re.sub(r"^(?:论文)?(?:提交)?截止(?:时间)?\s*:?\s*", "", value)
    if not value or value in ("待定", "未定", "时间待定", "另行通知", "--", "—", "-"):
        return _Time("undetermined")
    value = re.sub(r"(\d{4})年(\d{1,2})月(\d{1,2})日", r"\1-\2-\3 ", value)
    value = re.sub(r"(\d{4})([./])(\d{1,2})\2(\d{1,2})", r"\1-\3-\4", value)
    match = WHEN.fullmatch(value)
    if not match:
        return _Time("unparsed")
    y, m, d, weekday, h, minute, sec, ey, em, ed, eh, emin, esec = match.groups()
    try:
        start = datetime(*map(int, (y, m, d, h, minute, sec or 0)), tzinfo=BEIJING)
        if weekday and start.weekday() != "一二三四五六日".index(weekday.replace("天", "日")):
            return _Time("unparsed")
        if kind == "paper":
            if eh is None:
                return _Time("confirmed", due=start.isoformat())
            return _Time("unparsed")
        if eh is None:
            if kind == "unknown":
                return _Time("point_only", reported=start.isoformat())
            return _Time("start_only", start=start.isoformat())
        end = datetime(*map(int, (ey or y, em or m, ed or d, eh, emin, esec or 0)), tzinfo=BEIJING)
        if end > start:
            return _Time("confirmed", start.isoformat(), end.isoformat())
    except ValueError:
        pass
    return _Time("unparsed")


def normalize_exams(records):
    rows, identifiers = [], []
    for record in records:
        status, cells = record[:2]
        meta = record[2] if len(record) == 3 else {}
        name, raw, location, instructions = cells
        kind = _kind(name, meta)
        stamp = _times(kind, raw)
        key, identity_status, reason = _identity(meta, kind)
        identifiers.append(key)
        rows.append(dict(course_and_type=name, time=raw, location=location, instructions=instructions,
                         course_name=meta.get("course_name"), section=meta.get("section"),
                         assessment_type=meta.get("assessment_type") or meta.get("exam_type"),
                         assessment_stage=meta.get("assessment_stage"),
                         status=status, kind=kind, timezone=ZONE, time_status=stamp.status,
                         start_at=stamp.start, end_at=stamp.end, due_at=stamp.due, reported_at=stamp.reported,
                         source_id=None, identity_status=identity_status, identity_reason=reason))
    counts = Counter(identifiers)
    for row, key in zip(rows, identifiers):
        if not key:
            continue
        if counts[key] != 1:
            row["identity_status"] = "ambiguous"
            row["identity_reason"] = "duplicate_identifier"
            continue
        row["source_id"] = _source_id(key)
    return _project(rows)


def _source_id(key):
    return "exam:" + sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


def _project(rows, *, details=False):
    events, deadlines = [], []
    for row in rows:
        if not row["source_id"]:
            continue
        item = dict(source_id=row["source_id"], title=row["course_and_type"], location=row["location"],
                    timezone=ZONE, status=row["status"])
        if details:
            item.update(assessment_stage=row["assessment_stage"], assessment_type=row["assessment_type"])
        if row["kind"] == "exam" and row["start_at"] and row["end_at"]:
            events.append(dict(item, start_at=row["start_at"], end_at=row["end_at"]))
        if row["kind"] == "paper" and row["due_at"]:
            deadlines.append(dict(item, due_at=row["due_at"]))
    return {"source": "考试信息", "timezone": ZONE, "exams": rows, "events": events, "deadlines": deadlines,
            "unresolved_count": len(rows) - len(events) - len(deadlines)}


def _candidate(row):
    # Dates only bound the search. They never establish an identity.
    when = row["start_at"] or row["due_at"]
    if not when or not row["section"] or not row["assessment_stage"]:
        return None
    end = row["end_at"] or when
    terms = [code for code, term in TERMS.items() if term.start <= when[:10] <= end[:10] <= term.end]
    if len(terms) == 1:
        return terms[0], row["section"], _normalize(row["assessment_stage"])


def _mismatch(row, course):
    def method(label):
        return re.sub(r"^(开卷|闭卷)考试$", r"\1", _normalize(label or ""))

    if _normalize(course["name"]) != _normalize(row["course_name"]):
        return "enrollment_mismatch"
    if not course.get("assessment_type") or not course.get("assessment_time"):
        return "assessment_unavailable"
    if method(course["assessment_type"]) != method(row["assessment_type"]):
        return "enrollment_mismatch"
    stamp = _times(row["kind"], course["assessment_time"])
    if row["kind"] == "paper":
        matches = stamp.due == row["due_at"]
    else:
        matches = stamp.start == row["start_at"] and (stamp.end is None or stamp.end == row["end_at"])
    return None if matches else "assessment_time_mismatch"


def resolve_exam_terms(result, lookup):
    """Cross-check exam rows against the signed-in student's enrollment, never the default term."""
    rows = [row.copy() for row in result["exams"]]
    candidates = [_candidate(row) for row in rows]
    counts = Counter(candidates)
    existing = {row["source_id"] for row in rows if row["source_id"]}
    by_term = {}
    for row, candidate in zip(rows, candidates):
        if row["identity_reason"] != "missing_semester" or row["time_status"] != "confirmed":
            continue
        if not candidate or not row["course_name"] or row["kind"] == "unknown":
            continue
        code, section, stage = candidate
        key, _, reason = _identity(dict(semester_id=code, section=section, assessment_stage=stage), row["kind"])
        if not key:
            row["identity_reason"] = reason
        elif counts[candidate] > 1 or _source_id(key) in existing:
            row.update(identity_status="ambiguous", identity_reason="duplicate_identifier")
        else:
            by_term.setdefault(code, []).append((row, _source_id(key)))

    partial = False
    for code, pending in by_term.items():
        enrollment = lookup(code)
        if enrollment is None:
            partial = True
        for row, identifier in pending:
            if enrollment is None:
                row["identity_reason"] = "enrollment_unavailable"
                continue
            if enrollment["term_code"] != code:
                row["identity_reason"] = "term_unavailable"
                continue
            courses = [course for course in enrollment["courses"] if course["section"] == row["section"]]
            if len(courses) > 1:
                row.update(identity_status="ambiguous", identity_reason="duplicate_enrollment")
                continue
            reason = _mismatch(row, courses[0]) if courses else "enrollment_mismatch"
            if reason:
                row["identity_reason"] = reason
                # A selected course generally lists its final assessment only.
                # A midterm mismatch must not invalidate a verified final.
                if (row["status"] == "unfinished" and row["assessment_stage"] == "期末"
                        and reason in {"assessment_unavailable", "assessment_time_mismatch"}):
                    partial = True
                continue
            row.update(identity_status="enrollment", identity_reason=None, resolved_term=code, source_id=identifier)
    return dict(_project(rows, details=True), partial=partial)
