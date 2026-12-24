"""Student-facing fields shared by full-course queries and incremental briefings."""
import re
from urllib.parse import urljoin, urlsplit

from .utils import extract, parse_date, display_date


def is_quiz(row):
    return bool(row.get("is_quiz_assignment") or row.get("quiz_id") or
                "online_quiz" in (row.get("submission_types") or []))


def link_quizzes(assignments, quizzes):
    by_id = {str(q["id"]): q for q in quizzes}
    by_assignment = {str(q["assignment_id"]): q for q in quizzes if q.get("assignment_id")}
    merged, linked = [], set()
    for assignment in assignments:
        quiz = by_assignment.get(str(assignment["id"])) or by_id.get(str(assignment.get("quiz_id")))
        if quiz:
            linked.add(str(quiz["id"]))
            # Preserve the assignment ID, personalised dates and own submission.
            assignment = {**quiz, **assignment, "quiz_id": quiz["id"], "is_quiz_assignment": True,
                          "description": assignment.get("description") or quiz.get("description")}
        merged.append(assignment)
    return merged, [q for q in quizzes if str(q["id"]) not in linked]


def student_fields(raw, kind, now):
    sub = raw.get("submission") or {}
    state = sub.get("workflow_state")
    status = {"submitted": "已提交", "pending_review": "已提交", "unsubmitted": "未提交"}.get(state, "待确认")
    if sub.get("submitted_at"):
        status = "已提交"
    if sub.get("late"):
        status = "迟交"
    if sub.get("missing"):
        status = "缺失"
    if sub.get("excused"):
        status = "免交"
    fields = {"item_id": str(raw["id"]), "item_name": raw.get("name") or raw.get("title"),
              "item_type": "quiz" if kind == "quiz" or is_quiz(raw) else "assignment",
              "submitted_at": sub.get("submitted_at"), "submission_label": status,
              "late": bool(sub.get("late")), "missing": bool(sub.get("missing")),
              "unlock_at": raw.get("unlock_at"), "lock_at": raw.get("lock_at")}
    if kind == "grade":
        if sub.get("excused"):
            label = "免交"
        elif state == "pending_review":
            label = "待复核"
        elif raw.get("unposted") or (state == "graded" and
                (raw.get("muted") or ("posted_at" in sub and not sub["posted_at"]))):
            label = "教师未发布"
        elif state == "graded" and (sub.get("score") is not None or sub.get("grade")):
            label = "已评分"
        elif status in ("已提交", "迟交"):
            label = "已交，尚无可见分数"
        else:
            label = "暂无可见分数"
        return {**fields, "grading_status": label}
    due, opened, closed = (parse_date(raw.get(k)) for k in ("due_at", "unlock_at", "lock_at"))
    if sub.get("excused") or sub.get("submitted_at") or state in ("submitted","pending_review","graded","completed"):
        available = "已处理"
    elif closed and closed <= now:
        available = "已关闭"
    elif opened and opened > now:
        available = "尚未开放"
    elif raw.get("locked_for_user"):
        available = "当前受限"
    elif due and due <= now:
        modes = raw.get("submission_types") or []
        attempts = raw.get("allowed_attempts")
        can_submit = (raw.get("locked_for_user") is False and state == "unsubmitted"
                      and any(x.startswith("online_") for x in modes)
                      and (attempts in (None, -1) or (sub.get("attempt") or 0) < attempts))
        available = "可补交" if can_submit else "已逾期，补交待确认"
    elif raw.get("due_at") and not due:
        available = "截止时间待确认"
    else:
        available = ("待提交" if state == "unsubmitted" else "提交状态待确认") if due else "无截止日期"
    return {**fields, "availability": available}


def overview_rows(items, view, query, item_type, item_id):
    def selected(payload):
        return (payload.get("availability") != "已处理"
                and (not query or query.casefold() in (payload.get("item_name") or "").casefold())
                and (not item_type or payload["item_type"] == item_type)
                and (not item_id or payload["item_id"] == item_id))

    def order(item):
        p = item.payload
        due = parse_date(p.get("due_at"))
        date = due.timestamp() if due else float("inf")
        if view == "grades":
            return p["course_id"], date, item.source_id
        group = {"待提交": 0, "可补交": 1, "无截止日期": 2, "尚未开放": 3, "已关闭": 5}
        return group.get(p["availability"], 4), date, item.source_id
    return sorted((i for i in items if selected(i.payload)), key=order)


def notice_links(course, raw, assignments, base):
    """Associate only explicit same-school, same-course links, never title guesses."""
    cid = str(course["id"])
    lookup = {}
    for row in assignments:
        lookup["assignments", str(row["id"])] = row
        if row.get("quiz_id"):
            lookup["quizzes", str(row["quiz_id"])] = row
    found = {}
    for href in extract(raw.get("message") or "")[1]:
        try:
            link = urlsplit(urljoin(base, href))
        except ValueError:
            continue
        match = re.fullmatch(r"/courses/(\d+)/(assignments|quizzes)/(\d+)/?", link.path)
        if not match or link.scheme != "https" or link.netloc != urlsplit(base).netloc or match[1] != cid:
            continue
        row = lookup.get((match[2], match[3]))
        if row:
            found[f"{cid}:assignment:{row['id']}"] = (
                f"{row.get('name') or '关联项目'} · 作业页截止时间（北京时间）"
                + display_date(row.get("due_at")))
    return found
