"""Normalize the crawler's Canvas resources into briefing source_items."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import logging

from .client import ensure_login
from .courses import course_list, select_courses, list_files, list_recent_files
from .documents import announcement, assignment_document, quiz, grade, course_grade, visible_grade
from .errors import LoginRequired, SyncCancelled, SyncError
from .models import FetchResult, FetchedItem
from .store import account_id
from .gradebook import grade_reader, student_grades, totals
from .utils import parse_date, display_date
from .reading import notice_images
from .overview import is_quiz, link_quizzes, notice_links, student_fields

logger = logging.getLogger("stella.elearning.source")


class ElearningSource:
    name = "elearning"

    def __init__(self, config, store, client_factory=None, cancel_event=None,
                 on_items_ready=None, briefing_only=False, include_existing_actionable=True):
        self.config = dict(config)
        self.store = store
        self.account_id = account_id(config)
        self.display_name = "eLearning · " + config["username"]
        self.client_factory = client_factory
        # Briefings never sync course folders. Only referenced notice images are read temporarily.
        self.cancel_event = cancel_event
        self.on_items_ready = on_items_ready
        self.briefing_only = briefing_only
        self.include_existing_actionable = include_existing_actionable

    def _check_cancelled(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise SyncCancelled("eLearning 读取已取消")

    def fetch(self, cursors, resource_types=None, *, overview=False):
        enabled = set(resource_types or ("assignment", "grade", "announcement", "quiz", "file", "course_grade"))
        self._check_cancelled()
        if not self.config["courses"]:
            raise SyncError("尚未选择课程，请在 eLearning 设置中选择课程。")
        client = (self.client_factory(self.config) if self.client_factory is not None
                  else ensure_login(self.config, self.store, cancel_event=self.cancel_event))
        courses = select_courses(course_list(client), self.config["courses"])
        self._check_cancelled()
        if "course_grade" in enabled:
            profile, _ = client.get("/api/v1/users/self/profile")
        self._check_cancelled()
        old = json.loads(cursors.get("elearning_state") or "{}")
        state = dict(old)
        start, end = parse_date(cursors.get("since")), parse_date(cursors.get("until"))
        observed = end or datetime.now(timezone.utc)
        items, errors, quiz_not_found = [], [], []
        assignments_by_course, quizzes_by_course, notices = {}, {}, {}
        reads = 0

        def add(course, kind, raw, title, body, url, sender="", actionable=False, summary=""):
            self._check_cancelled()
            key = "{}:{}:{}".format(course["id"], kind, raw["id"])
            scoring = kind in ("grade", "course_grade")
            facts = raw
            if kind == "grade":
                facts = visible_grade(raw, raw.get("submission") or {})
                if facts["score"] is not None:
                    facts["grade"] = None
            elif kind == "course_grade":
                facts = raw.get("gradebook") or raw.get("grades") or {}
            fingerprint = hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            previous = old.get(key, {})
            timestamps = [parse_date(raw.get(field)) for field in ("updated_at", "modified_at", "posted_at", "created_at")]
            submission = raw.get("submission") or {}
            timestamps += [parse_date(submission.get(field)) for field in ("graded_at", "submitted_at", "posted_at")]
            occurred = max((value for value in timestamps if value), default=None)
            if previous.get("fingerprint") == fingerprint:
                occurred = parse_date(previous.get("occurred_at")) or occurred
            elif not occurred or (previous and start and occurred <= start) or (not previous and actionable and self.include_existing_actionable and start and occurred <= start):
                # A changed resource without a useful server timestamp, or an
                # outstanding task discovered on first connection, is observed
                # now. due_at is a deadline, never the event timestamp.
                occurred = observed
            state[key] = {"fingerprint": fingerprint, "occurred_at": occurred.isoformat()}
            extra = {}
            if kind in ("grade", "assignment", "quiz"):
                extra.update(student_fields(raw, kind, observed))
            if kind in ("assignment", "quiz"):
                due = raw.get("due_at")
                state[key]["due_at"] = due
                if self.briefing_only and "due_at" in previous and previous["due_at"] != due:
                    extra["previous_due_at"] = previous["due_at"]
                    summary = "截止时间变更（北京时间）" + display_date(previous["due_at"]) + " → " + display_date(due)
                    body = summary + "\n\n" + body
                    occurred = observed
                    state[key]["occurred_at"] = occurred.isoformat()
            if scoring:
                state[key]["facts"] = facts
                if kind == "course_grade":
                    extra["gradebook"] = facts
                if self.briefing_only:
                    prior = previous.get("facts")
                    published = kind == "course_grade" or facts["score"] is not None or bool(facts["grade"])
                    if not published or prior == facts:
                        return
                    if prior is None and not old.get(f"{course['id']}:{kind}:baseline"):
                        return
                    if prior is not None and kind == "grade" and (prior.get("score") is not None or prior.get("grade")):
                        extra["previous_grade"] = prior
                        old_score = prior["score"] if prior["score"] is not None else prior["grade"]
                        body = "改分前：" + str(old_score) + " / " + str(prior["points_possible"] if prior["points_possible"] is not None else "—") + "\n\n" + body
                    occurred = observed
                    state[key]["occurred_at"] = occurred.isoformat()
            # Keep records arriving during the fetch (and future-dated records)
            # in the catalog. The pipeline applies the final (start, end]
            # window after fetching, just as it does for IMAP.
            if (self.briefing_only and not scoring and previous.get("fingerprint") == fingerprint
                    and not previous.get("deferred")):
                return
            if self.briefing_only and end and occurred > end:
                state[key]["deferred"] = True
                return
            if start and occurred <= start:
                return
            if kind == "announcement":
                related = notice_links(course, raw, assignments_by_course[str(course["id"])], client.base)
                if related:
                    extra["related_entities"] = list(related)
                    body += "\n\n" + "\n".join(related.values())
                if self.briefing_only:
                    image_text = notice_images(client, str(course["id"]), raw.get("message"), self._check_cancelled)
                    if image_text:
                        body += "\n\n" + image_text
            items.append(FetchedItem(source=self.name, account_id=self.account_id, source_id=key, thread_id=key,
                sender=sender or course["name"], title=course["name"] + " · " + title,
                snippet=summary, occurred_at=occurred.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                url=url, payload={"body": body, "resource_type": kind, "course_id": str(course["id"]),
                                  "course_name": course["name"], "due_at": raw.get("due_at"), "fingerprint": fingerprint,
                                  "entity_id": "{}:assignment:{}".format(course["id"], raw["id"]) if kind in {"assignment", "grade"} else key,
                                  "submission_status": submission.get("workflow_state"), **extra,
                                  **(visible_grade(raw, submission) if kind == "grade" else {})}))

        def read(course, resource, params=None):
            nonlocal reads
            self._check_cancelled()
            try:
                rows = client.list("/api/v1/courses/{}/{}".format(course["id"], resource), params)
                reads += 1
                return [row for row in rows if row.get("published") is not False and not row.get("hidden_for_user")]
            except (LoginRequired, SyncCancelled):
                raise
            except SyncError as exc:
                if resource == "quizzes" and str(exc) == "网站返回 HTTP 404。":
                    quiz_not_found.append(course["name"])
                    return []
                errors.append("{} / {}：{}".format(course["name"], resource, exc))
                return []

        def files(course):
            nonlocal reads
            self._check_cancelled()
            try:
                rows, warnings = (list_recent_files(client, course["id"], start) if self.briefing_only
                                  else list_files(client, course["id"]))
                reads += 1
                errors.extend("{}：{}".format(course["name"], warning) for warning in warnings)
                return [row for row in rows if not row.get("hidden_for_user")]
            except (LoginRequired, SyncCancelled):
                raise
            except SyncError as exc:
                errors.append("{} / files：{}".format(course["name"], exc))
                return []

        books = {}
        if enabled & {"grade", "course_grade"}:
            try:
                with grade_reader(client, include_totals="course_grade" in enabled) as reader:
                    for course in courses:
                        try:
                            books[course["id"]] = reader(course["id"])
                            reads += 1
                        except (LoginRequired, SyncCancelled):
                            raise
                        except SyncError as exc:
                            errors.append(f"{course['name']} / 成绩：{exc}")
            except (LoginRequired, SyncCancelled):
                raise
            except SyncError as exc:
                errors.append(str(exc))

        # Link the course lists before emitting items. Defer file and image
        # downloads until after listeners have received the assignments.
        for course in courses:
            self._check_cancelled()
            need_assignments = enabled & {"assignment", "grade"}
            assignments = (read(course, "assignments", {"include[]": ["submission", "submission_comments"]})
                           if need_assignments else [])
            notices[course["id"]] = (read(course, "discussion_topics", {"only_announcements": "true"})
                                     if "announcement" in enabled else [])
            self._check_cancelled()
            # Some graded quizzes expose only the reverse assignment_id link.
            quizzes = read(course, "quizzes") if "quiz" in enabled or overview else []
            assignments, remaining = link_quizzes(assignments, quizzes)
            assignments_by_course[str(course["id"])] = assignments
            if "quiz" in enabled:
                quizzes_by_course[str(course["id"])] = remaining if "assignment" in enabled else quizzes
            for raw in assignments if "assignment" in enabled else []:
                self._check_cancelled()
                page = raw.get("html_url") or "{}/courses/{}/assignments/{}".format(client.base, course["id"], raw["id"])
                if is_quiz(raw):
                    document = quiz(client, course, raw, from_assignment=True)
                    add(course, "assignment", raw, document.title, document.text, page, actionable=True, summary=document.summary)
                else:
                    document = assignment_document(client, course, raw, observed)
                    add(course, "assignment", raw, raw.get("name") or "作业", document["text"], page,
                        actionable=not document["submitted"], summary=document["status"])
            if "grade" in enabled and course["id"] in books:
                book = books[course["id"]]
                if book is not None:
                    prefix = f"{course['id']}:grade:"
                    known = {key[len(prefix):] for key, value in old.items()
                             if key.startswith(prefix) and isinstance(value, dict) and "facts" in value}
                    if known.difference(book["items"]):
                        errors.append(f"{course['name']} / 部分评分行缺失，保留上次成绩。")
                for raw in student_grades(assignments, book):
                    document = grade(client, course, raw)
                    add(course, "grade", raw, document.title + " · 评分", document.text, document.url, summary=document.summary)
                state[f"{course['id']}:grade:baseline"] = True
            logger.info("[eLearning] assignments read course=%s count=%d", course["id"], len(assignments))
            if self.on_items_ready is not None:
                self.on_items_ready(list(items))

        for course in courses:
            self._check_cancelled()
            for raw in notices[course["id"]]:
                self._check_cancelled()
                document = announcement(client, course, raw)
                add(course, "announcement", raw, document.title, document.text, document.url,
                    (raw.get("author") or {}).get("display_name", ""), summary=document.summary)
            for raw in quizzes_by_course.get(str(course["id"]), []):
                self._check_cancelled()
                document = quiz(client, course, raw)
                add(course, "quiz", raw, document.title, document.text, document.url, actionable=True, summary=document.summary)
            for raw in files(course) if "file" in enabled else []:
                self._check_cancelled()
                title = raw.get("display_name") or raw.get("filename") or "课程文件"
                page = "{}/courses/{}/files/{}".format(client.base, course["id"], raw["id"])
                body = "课程：{}\n文件：{}\n大小：{} 字节\n更新时间：{}\n原页面：{}".format(
                    course["name"], title, raw.get("size", "未提供"), raw.get("updated_at") or raw.get("modified_at") or "未提供", page)
                add(course, "file", raw, title, body, page, summary="{} 字节".format(raw["size"]) if raw.get("size") is not None else "")
            if "course_grade" in enabled and course["id"] in books:
                book = books[course["id"]]
                if book and (not book["total"] or book["graded_only"] is None):
                    # A course may publish individual grades without any totals.
                    continue
                entries = read(course, "enrollments", {"user_id": str(profile["id"]), "type[]": "StudentEnrollment"})
                if books[course["id"]] and not entries:
                    errors.append(f"{course['name']} / 未找到本人的课程计分记录。")
                for raw in entries:
                    self._check_cancelled()
                    if book:
                        raw = {**raw, "gradebook": totals(book, course)}
                    document = course_grade(client, course, raw)
                    add(course, "course_grade", raw, document.title, document.text, document.url, summary=document.summary)
                state[f"{course['id']}:course_grade:baseline"] = True
            logger.info("[eLearning] metadata read course=%s candidates=%d", course["id"], len(items))
            if self.on_items_ready is not None:
                self.on_items_ready(list(items))
        if quiz_not_found:
            # Some courses do not expose a standalone quizzes endpoint. The
            # assignments endpoint can still contain quiz assignments, and
            # all other successful reads are usable for this briefing.
            logger.info("[eLearning] quizzes endpoint unavailable for %s courses", len(quiz_not_found))
        if not reads and errors and not items:
            raise SyncError("；".join(errors))
        # Partial reads do not advance source state, so inaccessible resources
        # remain eligible when permissions/network recover.
        return FetchResult(items, {} if errors else {"elearning_state": json.dumps(state, ensure_ascii=False)}, errors)
