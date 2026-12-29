"""Live Canvas reads. No files, submission mutations, local result cache or briefing cursors."""
from __future__ import annotations

import re
from datetime import datetime

from .client import fixed_next_link, verified_viewer
from .courses import course_label, select_courses
from .errors import LoginRequired, SyncCancelled, SyncError
from .overview import is_quiz
from .store import account_id
from .utils import extract

_PROFILE = "/api/v1/users/self/profile"
_COURSES = "/api/v1/courses"
_INBOX = "/api/v1/conversations"
_NUMBER = re.compile(r"[1-9][0-9]{0,19}")
_PRIVATE = re.compile(
    r"https?://\S+|(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|(?<!\d)\d{8,}(?!\d)|"
    r"(?:bearer\s+|(?:token|password|cookie|ticket|密钥|密码|验证码|令牌)\s*[:=：]\s*)\S+", re.I)
_DENIED = "请核对本人账号、课程和读取范围。"
_INVALID = "来源返回不完整，无法确认读取结果。"
_HIDDEN = "关联作业当前不可见，无法核验部分提交记录。"
_UNVERIFIED = "部分提交记录无法核实，请指定 course_ids 和 assignment_id 单独查询。"
_MAX_SINGLE_READS = 20


def _id(raw):
    if not isinstance(raw, (int, str)) or not _NUMBER.fullmatch(str(raw)):
        raise SyncError(_INVALID)
    return str(raw)


def check_selector(value):
    if value is not None and (not isinstance(value, str) or not _NUMBER.fullmatch(value)):
        raise ValueError("请选择有效的正整数 ID。")


def _require(ok):
    if not ok:
        raise PermissionError(_DENIED)


def _plain(raw):
    if not isinstance(raw, str):
        raise SyncError(_INVALID)
    text, _ = extract(raw)
    return _PRIVATE.sub("[已隐藏]", text).strip()


def _title(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise SyncError(_INVALID)
    return " ".join(_plain(raw).split())[:500]


def _body(raw):
    text = _plain(raw or "")
    return {"text": text[:4000], "text_truncated": len(text) > 4000}


def _time(raw):
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.isoformat()
    except (ValueError, TypeError, AttributeError):
        raise SyncError(_INVALID) from None


def _number(value):
    if value is not None and (type(value) is not int or value < 0):
        raise SyncError(_INVALID)
    return value


def _flag(value):
    if value is not None and not isinstance(value, bool):
        raise SyncError(_INVALID)
    return value


def _hidden(row):
    return (_flag(row.get("published")) is False or _flag(row.get("hidden_for_user")) is True or
            _flag(row.get("assignment_visible")) is False)


def _submission_hidden(row, viewer, cid, aid, *, embedded=False):
    _require(isinstance(row, dict) and str(row.get("user_id")) == viewer and
             str(row.get("assignment_id", aid if embedded else None)) == aid and str(row.get("course_id", cid)) == cid)
    work = row.get("assignment")
    if work is not None:
        _require(isinstance(work, dict) and str(work.get("id")) == aid and str(work.get("course_id")) == cid)
    return _hidden(row) or _hidden(work or {})


def _state(value, allowed):
    return value if value in allowed else None


class Reading:
    """One bounded invocation, bound to a verified viewer and account configuration."""

    def __init__(self, service, cfg):
        self.service = service
        self.cfg = cfg
        self.account = account_id(cfg)
        self.granted = service._host_courses(cfg)
        self.client = service._client(cfg)
        self.client.fixed_read = True
        # If this login expires, abort instead of continuing as another user.
        self.client.auto_login = False
        self.requests = 0
        self.received = 0
        self.single_reads = 0
        self.errors = []
        self.viewer = getattr(self.client, "verified_user_id", None) or self.profile()
        if not _NUMBER.fullmatch(str(self.viewer)):
            raise LoginRequired("无法核验当前登录用户。")

    def get(self, path, params=None):
        self.service._check_cancelled()
        _require(self.service._host_courses(self.cfg) == self.granted)
        self.requests += 1
        if self.requests > 200 and path != _PROFILE:
            raise SyncError("达到只读查询上限，请缩小范围。")
        data, following = self.client.get(path, params)
        self.service._check_cancelled()
        _require(self.service._host_courses(self.cfg) == self.granted)
        return data, following

    def object(self, path, params=None):
        data, following = self.get(path, params)
        if following or not isinstance(data, dict):
            raise SyncError(_INVALID)
        return data

    def profile(self):
        return verified_viewer(self.cfg, self.object(_PROFILE))

    def pages(self, path, params=None):
        params = {**(params or {}), "per_page": 100}
        url, seen = path, set()
        while url:
            if url in seen:
                raise SyncError("分页重复，未完成查询。")
            seen.add(url)
            data, following = self.get(url, params if url == path else None)
            if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                raise SyncError(_INVALID)
            self.received += len(data)
            if self.received > 10000:
                raise SyncError("达到记录上限，请缩小查询范围。")
            yield from data
            url = fixed_next_link(following, self.client.base, path, params) if following else None

    def courses(self, ids):
        selectors = ids if ids and any(not _NUMBER.fullmatch(cid) for cid in ids) else None
        allowed = set(ids) if ids and not selectors else None
        result = {}

        def load(state, targets):
            for course in self.pages(_COURSES, {"enrollment_type": "student", "enrollment_state": state}):
                cid = _id(course.get("id"))
                if targets is not None and cid not in targets:
                    continue
                _require(cid not in result)
                name = course.get("name")
                result[cid] = name if isinstance(name, str) and name.strip() else None

        load("active", allowed)
        # An explicitly selected course can remain readable after the term.
        # Do not enumerate past terms for unscoped queries or name matches.
        if allowed and (missing := allowed.difference(result)):
            try:
                load("completed", missing)
            except SyncError as error:
                self.issue(error)
            else:
                _require(set(result) == allowed)
        if selectors:
            try:
                selected = select_courses([{"id": cid, "name": title} for cid, title in result.items()], selectors)
            except SyncError:
                raise PermissionError(_DENIED) from None
            result = {course["id"]: course["name"] for course in selected}
        self.service._authorize_courses(self.cfg, result)
        return [(cid, _title(course_label({"id": cid, "name": result[cid]}))) for cid in sorted(result, key=int)]

    def _check_current(self):
        current = self.service._credentialed_settings()
        _require(account_id(current) == self.account and all(current.get(key) == self.cfg.get(key)
                 for key in ("enabled", "courses", "model_course_ids", "session_id")))
        self.service._check_cancelled()

    def result(self, rows, offset, limit):
        # No records leave the service if the owner or authorization changed
        # while reading a later course or page.
        if self.profile() != self.viewer:
            raise LoginRequired("查询期间账号已变化，请重新登录。")
        self._check_current()
        if len({row["id"] for row in rows}) != len(rows):
            raise SyncError("分页返回了重复记录，无法确认完整性。")
        end = offset + limit
        return {"account_id": self.account, "status": "partial" if self.errors else "completed",
                "rows": [{**row, "account_id": self.account} for row in rows[offset:end]],
                "total": len(rows), "next_offset": end if end < len(rows) else None,
                "errors": self.errors}

    def issue(self, error):
        if isinstance(error, (LoginRequired, SyncCancelled)):
            raise error
        message = ("当前账号无权读取部分内容。" if error.code == "school_access_denied"
                   else "部分内容未完整读取，请核对授权并重试。")
        self._incomplete(message)

    def _incomplete(self, message):
        if message not in self.errors:
            self.errors.append(message)

    def _listed(self, cid, candidates=None):
        for raw in self.pages(f"{_COURSES}/{cid}/assignments", {"include[]": "submission"}):
            _require(str(raw.get("course_id")) == cid)
            aid = _id(raw.get("id"))
            if candidates is not None and aid not in candidates:
                continue
            sub = raw.get("submission")
            if _hidden(raw) or (sub is not None and _submission_hidden(sub, self.viewer, cid, aid, embedded=True)):
                self._incomplete(_HIDDEN if candidates is not None else "部分作业当前不可见，未返回受限的作业。")
                continue
            yield aid, raw, sub or {}

    def assignments(self, cid, query):
        for aid, raw, sub in self._listed(cid):
            title = _title(raw.get("name"))
            if query and query.casefold() not in title.casefold():
                continue
            state = _submission_status(sub)
            submitted = _time(sub.get("submitted_at"))
            missing = _flag(sub.get("missing"))
            redo = _flag(sub.get("redo_request"))
            if missing or redo or state == "unsubmitted":
                completed = False
            elif submitted or state in ("submitted", "pending_review", "completed"):
                completed = True
            else:
                # A manually entered grade is not evidence of submission.
                completed = None
            locked = _time(raw.get("lock_at"))
            yield {"id": f"{cid}:assignment:{aid}", "assignment_id": aid, "title": title,
                   "item_type": "quiz" if is_quiz(raw) else "assignment",
                   "due_at": _time(raw.get("due_at")), "unlock_at": _time(raw.get("unlock_at")), "lock_at": locked,
                   "locked_for_user": _flag(raw.get("locked_for_user")),
                   "closed": datetime.fromisoformat(locked) <= self.service.clock() if locked else None,
                   "completed": completed, "missing": missing, "redo_request": redo,
                   "submission_status": state, "submitted_at": submitted,
                   "attempt": _number(sub.get("attempt")), "updated_at": _time(raw.get("updated_at")),
                   "url": f"{self.client.base}/courses/{cid}/assignments/{aid}"}

    def submissions(self, cid, assignment_id):
        # Canvas defaults to the caller when student_ids[] is omitted. Also
        # check the owner of every result, including every historical attempt.
        params = {"include[]": ["submission_history", "assignment", "visibility"]}
        if assignment_id:
            params["assignment_ids[]"] = [assignment_id]
        conflicts = set()
        seen = set()
        for current in self.pages(f"{_COURSES}/{cid}/students/submissions", params):
            _require(str(current.get("user_id")) == self.viewer)
            aid = _id(current.get("assignment_id"))
            _require((not assignment_id or assignment_id == aid) and aid not in seen)
            seen.add(aid)
            assignment = current.get("assignment")
            if assignment is None and current.get("assignment_visible") is False:
                self._incomplete(_HIDDEN)
                continue
            _require(isinstance(assignment, dict) and str(assignment.get("id")) == aid and
                     str(assignment.get("course_id")) == cid and str(current.get("course_id", cid)) == cid)
            if (_hidden(assignment) or _flag(current.get("published")) is False or
                    _flag(current.get("hidden_for_user")) is True):
                self._incomplete(_HIDDEN)
            elif _flag(current.get("assignment_visible")) is False:
                # Keep only the identifier to intersect with the student's own
                # assignment list. No data from this submission can be shown.
                conflicts.add(aid)
            else:
                yield from self._attempts(cid, aid, assignment, current)
        if conflicts:
            yield from self._verify_submissions(cid, conflicts)

    def _verify_submissions(self, cid, conflicts):
        # The bulk and individual Canvas endpoints can disagree on visibility.
        # Require an independently listed, submitted task and a positive grant
        # from the single-submission endpoint. Never request another student.
        listed = {}
        for aid, work, mine in self._listed(cid, conflicts):
            _require(aid not in listed)
            listed[aid] = work, mine
        if conflicts.difference(listed):
            self._incomplete(_HIDDEN)
        for aid in sorted(listed, key=int):
            work, mine = listed[aid]
            attempt, submitted = _number(mine.get("attempt")), _time(mine.get("submitted_at"))
            if (str(mine.get("assignment_id")) == aid and not attempt and not submitted and
                    _submission_status(mine) == "unsubmitted"):
                continue
            if not attempt or not submitted or str(mine.get("assignment_id")) != aid:
                self._incomplete(_UNVERIFIED)
                continue
            if self.single_reads >= _MAX_SINGLE_READS or self.requests >= 200:
                self._incomplete("已达到本人提交查询上限，请指定 course_ids 和 assignment_id 单独查询。")
                break
            self._check_current()
            self.service._authorize_courses(self.cfg, [cid])
            self.single_reads += 1
            try:
                current = self.object(f"{_COURSES}/{cid}/assignments/{aid}/submissions/self",
                                      {"include[]": ["submission_history", "visibility"]})
            except SyncError as error:
                if error.code in ("school_access_denied", "school_file_unavailable"):
                    self._incomplete(_HIDDEN)
                    continue
                raise
            if _submission_hidden(current, self.viewer, cid, aid):
                self._incomplete(_HIDDEN)
                continue
            if (current.get("assignment_visible") is not True or _number(current.get("attempt")) != attempt or
                    _time(current.get("submitted_at")) != submitted):
                self._incomplete(_UNVERIFIED)
                continue
            yield from self._attempts(cid, aid, work, current)

    def _attempts(self, cid, aid, work, current):
        history = current.get("submission_history", [])
        if not isinstance(history, list):
            raise SyncError(_INVALID)
        # Validate all owners and any withheld attempts before yielding the
        # current record, which may also occur in the history.
        seen = set()
        for sub in history:
            if _submission_hidden(sub, self.viewer, cid, aid):
                self._incomplete(_HIDDEN)
                if not (attempt := _number(sub.get("attempt"))):
                    return
                seen.add(attempt)
        title = _title(work.get("name"))
        for sub in [current, *history]:
            attempt = _number(sub.get("attempt"))
            if not attempt:
                if sub.get("submitted_at"):
                    self._incomplete(_UNVERIFIED)
                continue
            if attempt in seen:
                continue
            seen.add(attempt)
            files = sub.get("attachments") or []
            if not isinstance(files, list) or any(not isinstance(f, dict) for f in files):
                raise SyncError(_INVALID)
            yield {"id": f"{cid}:assignment:{aid}:attempt:{attempt}", "assignment_id": aid, "title": title,
                   "attempt": attempt, "submitted_at": _time(sub.get("submitted_at")),
                   "submission_status": _submission_status(sub), "late": _flag(sub.get("late")),
                   "missing": _flag(sub.get("missing")),
                   "submission_type": _state(sub.get("submission_type"), _MODES),
                   "attachments": [_title(name.replace("\\", "/").rsplit("/", 1)[-1]) for f in files
                                   if (name := f.get("display_name") or f.get("filename")) and isinstance(name, str)]}
        if seen and len(seen) < max(seen):
            self._incomplete(_UNVERIFIED)

    def discussions(self, cid, topic_id):
        path = f"{_COURSES}/{cid}/discussion_topics"
        found = False
        for topic in self.pages(path):
            tid = _id(topic.get("id"))
            if topic.get("is_announcement") or topic.get("published") is False or topic.get("hidden_for_user"):
                continue
            if topic_id and tid != topic_id:
                continue
            _require(str(topic.get("course_id", cid)) == cid)
            found = True
            root = {"id": f"{cid}:topic:{tid}", "title": _title(topic.get("title")),
                    "topic_id": tid, "entry_id": None, "parent_id": None, "kind": "topic",
                    "read_state": _read_state(topic), "created_at": _time(topic.get("posted_at")),
                    "updated_at": _time(topic.get("last_reply_at") or topic.get("updated_at")),
                    "reply_count": _number(topic.get("discussion_subentry_count"))}
            if not topic_id:
                yield root
                continue
            yield {**root, **_body(topic.get("message"))}
            if topic.get("user_can_see_posts") is False:
                raise SyncError(_INVALID, code="school_access_denied")
            entries = f"{path}/{tid}/entries"
            for entry in self.pages(entries):
                eid = _id(entry.get("id"))
                if not entry.get("deleted"):
                    yield _discussion_entry(root, entry, eid, None)
                replies = entry.get("recent_replies") or []
                if not isinstance(replies, list):
                    raise SyncError(_INVALID)
                if entry.get("has_more_replies") or len(replies) >= 10 and "has_more_replies" not in entry:
                    replies = self.pages(f"{entries}/{eid}/replies")
                for reply in replies:
                    if not isinstance(reply, dict):
                        raise SyncError(_INVALID)
                    if not reply.get("deleted"):
                        yield _discussion_entry(root, reply, _id(reply.get("id")), eid)
        if topic_id and not found:
            raise PermissionError(_DENIED)

    def conversations(self, conversation_id):
        path = f"{_INBOX}/{conversation_id}" if conversation_id else _INBOX
        # A single-conversation GET defaults to marking it read on Canvas.
        conversations = ([self.object(path, {"auto_mark_as_read": "false"})]
                         if conversation_id else self.pages(path))
        for row in conversations:
            cid = _id(row.get("id"))
            participants = row.get("participants")
            _require((not conversation_id or conversation_id == cid) and isinstance(participants, list) and
                     any(isinstance(person, dict) and str(person.get("id")) == self.viewer for person in participants))
            header = {"id": "conversation:" + cid, "conversation_id": cid, "kind": "conversation",
                      "title": _title(row["subject"]) if row.get("subject") else "无主题",
                      "read_state": _read_state(row), "message_count": _number(row.get("message_count")),
                      "created_at": _time(row.get("created_at")), "updated_at": _time(row.get("last_message_at")),
                      "from_me": None}
            if not conversation_id:
                yield header
                continue
            messages = row.get("messages")
            if not isinstance(messages, list) or len(messages) > 10000:
                raise SyncError(_INVALID)
            for message in messages:
                if not isinstance(message, dict):
                    raise SyncError(_INVALID)
                mid = _id(message.get("id"))
                _require(str(message.get("conversation_id", cid)) == cid)
                yield {**header, "id": f"conversation:{cid}:message:{mid}", "kind": "message",
                       "from_me": str(message["author_id"]) == self.viewer if message.get("author_id") else None,
                       "created_at": _time(message.get("created_at")), "updated_at": _time(message.get("updated_at")),
                       **_body(message.get("body"))}
            if header["message_count"] is not None and header["message_count"] > len(messages):
                raise SyncError(_INVALID)


_MODES = ("online_upload", "online_text_entry", "online_url", "online_quiz", "discussion_topic",
          "on_paper", "none", "media_recording", "external_tool", "basic_lti_launch", "student_annotation")


def _submission_status(sub):
    return _state(sub.get("workflow_state"), ("submitted", "unsubmitted", "pending_review", "graded", "completed"))


def _read_state(row):
    return _state(row.get("read_state", row.get("workflow_state")), ("read", "unread", "archived"))


def _discussion_entry(root, entry, eid, parent):
    _require(str(entry.get("discussion_topic_id", root["topic_id"])) == root["topic_id"])
    if parent and entry.get("parent_id") is not None:
        _require(str(entry["parent_id"]) == parent)
    return {**root, "id": f"{root['id']}:entry:{eid}", "kind": "reply" if parent else "entry",
            "entry_id": eid, "parent_id": parent, "reply_count": None, "read_state": _read_state(entry),
            "created_at": _time(entry.get("created_at")), "updated_at": _time(entry.get("updated_at")),
            **_body(entry.get("message"))}
