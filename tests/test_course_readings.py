"""Offline Canvas transport fixtures. Every permitted call is an explicit GET."""
import copy
import io
import json
import unittest
import urllib.parse
from datetime import datetime, timezone
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from elearning_mcp.client import Canvas, SafeRedirect
from elearning_mcp.errors import LoginRequired, SyncError
from elearning_mcp.service import ElearningService
from elearning_mcp.store import account_id


SELF = "/api/v1/users/self/profile"
COURSES = "/api/v1/courses"
COURSE = COURSES + "/42"
INBOX = "/api/v1/conversations"
DATE = "2026-12-20T01:00:00Z"


class Fixture:
    base = "https://school.example.invalid"

    def __init__(self):
        self.calls = []
        self.routes = {
            SELF: {"id": 7, "name": "PRIVATE"},
            COURSES: [{"id": 42, "name": "课程 A"}, {"id": 64, "name": "课程 B"}],
        }

    def get(self, path, params=None):
        self.calls.append((path, params))
        result = self.routes[path]
        if isinstance(result, Exception):
            raise result
        if callable(result):
            result = result()
        return copy.deepcopy(result) if isinstance(result, tuple) else (copy.deepcopy(result), None)


class CourseReadings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.canvas = Fixture()
        self.routes = self.canvas.routes
        self.service = ElearningService(tmp.name, client_factory=lambda _: self.canvas,
                                        clock=lambda: datetime(2026, 12, 29, tzinfo=timezone.utc))
        self.service.save_settings({"enabled": True, "username": "student", "password": "fake",
                                    "courses": ["42"], "base_url": self.canvas.base})
        self.account = account_id(self.service.store.load_settings())

    def check_page(self, name, result):
        from elearning_mcp.reading_schemas import OUTPUTS
        from jsonschema import Draft7Validator
        Draft7Validator(OUTPUTS[name]).validate(result)
        self.assertEqual(result["account_id"], self.account)
        self.assertTrue(all(x["account_id"] == self.account for x in result["rows"]))
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_full_assignments_are_not_todos_or_updates(self):
        path = COURSE + "/assignments"
        nxt = self.canvas.base + path + "?page=2&include%5B%5D=submission"
        row = {"course_id": 42, "name": "活动", "description": "PRIVATE", "due_at": None}
        self.routes[path] = ([dict(row, id=1, submission={"user_id": 7, "workflow_state": "submitted",
                             "submitted_at": DATE, "score": "PRIVATE", "attempt": 1})], nxt)
        self.routes[nxt] = [dict(row, id=2, lock_at=DATE, submission={"user_id": 7,
                            "workflow_state": "unsubmitted"}), dict(row, id=3)]
        self.routes[COURSES + "/64/assignments"] = [dict(row, course_id=64, id=1)]
        first = self.service.list_assignments(course_ids=["64", "42"], limit=2)
        self.check_page("list_assignments", first)
        self.assertEqual((first["status"], first["total"], first["next_offset"]), ("completed", 4, 2))
        self.assertEqual([r["completed"] for r in first["rows"]], [True, False])
        self.assertTrue(first["rows"][1]["closed"])
        self.assertIsNone(first["rows"][0]["due_at"])
        second = self.service.list_assignments(course_ids=["42", "64"], offset=2)
        self.assertIsNone(second["rows"][0]["completed"])
        self.assertNotEqual(second["rows"][1]["id"], first["rows"][0]["id"])
        args = dict(self.canvas.calls)[path]
        self.assertEqual(args["include[]"], "submission")
        self.assertNotIn("bucket", args)
        self.assertEqual(self.service.list_assignments(query="不存在")["total"], 0)

    def test_history_is_mine_including_earlier_attempts_without_grades_or_body(self):
        path = COURSE + "/students/submissions"
        first = {"user_id": 7, "assignment_id": 12, "attempt": 1, "submitted_at": DATE,
                 "body": "PRIVATE", "score": "PRIVATE", "attachments": [{"url": "PRIVATE", "filename": "x.pdf"}]}
        current = dict(first, attempt=2, assignment={"id": 12, "course_id": 42, "name": "论文"})
        self.routes[path] = [dict(current, submission_history=[current, first])]
        result = self.service.list_my_submissions(course_ids=["42"], assignment_id="12")
        self.check_page("list_my_submissions", result)
        self.assertEqual([r["attempt"] for r in result["rows"]], [2, 1])
        self.assertEqual(result["rows"][0]["attachments"], ["x.pdf"])
        params = dict(self.canvas.calls)[path]
        self.assertNotIn("student_ids[]", params)
        self.assertNotIn("read_status", params["include[]"])
        self.assertIn("submission_history", params["include[]"])
        self.assertEqual(params["assignment_ids[]"], ["12"])
        for bad in [dict(current, user_id=9), dict(current, user_id=None),
                    dict(current, submission_history=[dict(first, user_id=9)])]:
            self.routes[path] = [bad]
            with self.assertRaises(PermissionError):
                self.service.list_my_submissions()

    def test_discussions_only_fetch_body_on_explicit_selection_and_paginate_replies(self):
        path = COURSE + "/discussion_topics"
        topic = {"id": 31, "title": "讨论试题", "message": "<b>问题</b><script>PRIVATE</script>",
                 "posted_at": DATE, "user_name": "PRIVATE", "read_state": "unread"}
        self.routes[path] = [topic, dict(topic, id=32, is_announcement=True)]
        topics = self.service.list_discussions()
        self.check_page("list_discussions", topics)
        self.assertEqual(len(topics["rows"]), 1)
        self.assertNotIn("text", topics["rows"][0])
        entries = path + "/31/entries"
        self.routes[entries] = [dict(id=99, message="答案", has_more_replies=True, user_id=11)]
        self.routes[entries + "/99/replies"] = [dict(id=101, parent_id=99, message="回复")]
        result = self.service.list_discussions(course_ids=["42"], topic_id="31")
        self.check_page("list_discussions", result)
        self.assertEqual([r["text"] for r in result["rows"]], ["问题", "答案", "回复"])
        self.assertFalse(any("read" in p for p, _ in self.canvas.calls))
        self.routes[entries] = SyncError("PRIVATE", code="school_access_denied")
        denied = self.service.list_discussions(course_ids=["42"], topic_id="31")
        self.assertEqual(denied["status"], "partial")
        self.assertNotIn("PRIVATE", str(denied))

    def test_personal_conversations_do_not_mark_as_read_or_return_other_participant_metadata(self):
        info = {"id": 21, "subject": "通知", "workflow_state": "unread", "last_message": "PRIVATE",
                "participants": [{"id": 7, "name": "PRIVATE"}, {"id": 14, "name": "PRIVATE"}]}
        self.routes[INBOX] = [info]
        self.routes[INBOX + "/21"] = dict(info, messages=[{"id": 37, "author_id": 14,
            "created_at": DATE, "body": "请查收", "attachments": [{"url": "PRIVATE"}]}])
        result = self.service.list_conversations()
        self.check_page("list_conversations", result)
        self.assertNotIn("text", result["rows"][0])
        result = self.service.list_conversations(conversation_id="21")
        self.check_page("list_conversations", result)
        self.assertEqual(result["rows"][0]["text"], "请查收")
        self.assertEqual(dict(self.canvas.calls)[INBOX + "/21"]["auto_mark_as_read"], "false")
        self.routes[INBOX + "/21"]["participants"] = [{"id": 11}]
        with self.assertRaises(PermissionError):
            self.service.list_conversations(conversation_id="21")

    def test_unauthorized_or_malformed_inputs_are_rejected_before_reading(self):
        self.service.authorized_resources = [{"kind": "course", "id": self.account + ":42"}]
        with self.assertRaises(PermissionError):
            self.service.list_conversations()
        with self.assertRaises(PermissionError):
            self.service.list_assignments(course_ids=["64"])
        for params in [{"offset": -1}, {"limit": 51}, {"course_ids": []}, {"course_ids": ["a"]}, {"query": 11}]:
            with self.assertRaises(ValueError):
                self.service.list_assignments(**params)
        with self.assertRaises(ValueError):
            self.service.list_discussions(topic_id="31", course_ids=["42", "64"])
        self.assertEqual(self.canvas.calls, [])

    def test_partial_empty_and_account_switch(self):
        self.routes[COURSE + "/assignments"] = []
        self.routes[COURSES + "/64/assignments"] = SyncError("PRIVATE")
        result = self.service.list_assignments(course_ids=["42", "64"])
        self.check_page("list_assignments", result)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["errors"])
        self.assertEqual(self.service.list_assignments()["status"], "completed")
        self.routes[SELF] = iter([{"id": 7}, {"id": 8}]).__next__
        with self.assertRaises(LoginRequired):
            self.service.list_assignments()

    def test_untrusted_pagination_cannot_change_scope_or_request_read_status(self):
        path = COURSE + "/assignments"
        for bad in ["/api/v1/conversations/7", COURSES + "/64/assignments?page=2",
                    path + "?page=2&as_user_id=1", path + "?include[]=read_status", path + "?student_ids[]=all"]:
            self.routes[path] = ([], self.canvas.base + bad)
            with self.assertRaises(PermissionError):
                self.service.list_assignments()
        self.assertTrue(all(p in (SELF, COURSES, path) for p, _ in self.canvas.calls))

    def test_visible_work_and_completion_need_positive_evidence(self):
        assignment = {"course_id": 42, "name": "作业"}
        states = [{"workflow_state": "graded"}, {"workflow_state": "graded", "missing": True},
                  {"workflow_state": "graded", "submitted_at": DATE, "redo_request": True},
                  {"workflow_state": "graded", "submitted_at": DATE},
                  {"workflow_state": "graded", "assignment_visible": False}]
        self.routes[COURSE + "/assignments"] = [
            dict(assignment, id=i, submission={"user_id": 7, **sub}) for i, sub in enumerate(states, start=1)]
        result = self.service.list_assignments()
        self.check_page("list_assignments", result)
        self.assertEqual([r["completed"] for r in result["rows"]], [None, False, False, True])
        path = COURSE + "/students/submissions"
        for hidden in [{"published": False}, {"hidden_for_user": True}, {"assignment_visible": False}]:
            self.routes[path] = [{"assignment_id": 9, "user_id": 7, "attempt": 1, "submitted_at": DATE,
                                  "assignment": dict(assignment, id=9, **hidden), **hidden}]
            self.assertEqual(self.service.list_my_submissions()["rows"], [])
        self.assertIn("visibility", dict(self.canvas.calls)[path]["include[]"])

    def test_invisible_history_is_restricted_even_when_the_assignment_list_reports_a_submission(self):
        work = {"id": 9, "name": "作业", "course_id": 42}
        mine = {"assignment_id": 9, "user_id": 7, "attempt": 1, "submitted_at": DATE}
        self.routes[COURSE + "/assignments"] = [dict(work, submission=mine)]
        listing = self.service.list_assignments()
        self.assertTrue(listing["rows"][0]["completed"])
        path = COURSE + "/students/submissions"
        single = COURSE + "/assignments/9/submissions/self"
        self.routes[single] = dict(mine, assignment_visible=False, attachments=[{"filename": "PRIVATE"}])
        self.routes[path] = [dict(mine, assignment_visible=False, assignment=dict(work, name="PRIVATE"),
                                  submission_history=[dict(mine, attachments=[{"filename": "PRIVATE"}])])]
        for selector in (None, "9"):
            self.canvas.calls.clear()
            result = self.service.list_my_submissions(assignment_id=selector)
            self.check_page("list_my_submissions", result)
            self.assertEqual((result["rows"], result["status"], result["total"]), ([], "partial", 0))
            self.assertIn("关联作业当前不可见", result["errors"][0])
            self.assertEqual([p for p, _ in self.canvas.calls], [SELF, COURSES, path, COURSE + "/assignments",
                                                               single, SELF])
        self.routes[path] = []
        empty = self.service.list_my_submissions()
        self.assertEqual((empty["rows"], empty["status"], empty["errors"]), ([], "completed", []))

    def test_assignment_visibility_applies_to_parent_nested_and_historical_rows(self):
        work = {"id": 9, "name": "PRIVATE", "course_id": 42}
        mine = {"assignment_id": 9, "user_id": 7, "attempt": 1, "submitted_at": DATE}
        good = {"id": 10, "course_id": 42, "name": "仍可见", "due_at": DATE}
        visible = dict(mine, assignment_id=10, assignment=good, assignment_visible=True)
        for flag in ({"assignment_visible": False}, {"hidden_for_user": True}, {"published": False}):
            for assignment in (dict(work, **flag), dict(work, submission=dict(mine, **flag))):
                self.routes[COURSE + "/assignments"] = [assignment, good]
                result = self.service.list_assignments()
                self.check_page("list_assignments", result)
                self.assertEqual((result["status"], len(result["rows"])), ("partial", 1))
                self.assertEqual(result["rows"][0]["assignment_id"], "10")
                self.assertIsNotNone(result["rows"][0]["due_at"])
            for hidden in (dict(mine, assignment=work, **flag), dict(mine, assignment=dict(work, **flag)),
                           dict(mine, assignment=work, submission_history=[dict(mine, **flag)])):
                self.routes[COURSE + "/students/submissions"] = [hidden, visible]
                result = self.service.list_my_submissions()
                self.check_page("list_my_submissions", result)
                self.assertEqual(result["status"], "partial")
                self.assertEqual([r["assignment_id"] for r in result["rows"]], ["10"])

    def conflict(self, n=9):
        mine = {"assignment_id": n, "user_id": 7, "attempt": 1, "submitted_at": DATE}
        work = {"id": n, "course_id": 42, "name": "可见作业"}
        self.routes.setdefault(COURSE + "/assignments", []).append(dict(work, submission=mine))
        self.routes.setdefault(COURSE + "/students/submissions", []).append(
            dict(mine, assignment_visible=False, assignment=dict(work, name="PRIVATE"),
                 attachments=[{"filename": "PRIVATE"}]))
        single = COURSE + f"/assignments/{n}/submissions/self"
        self.routes[single] = dict(mine, assignment_visible=True, submission_history=[mine],
                                   attachments=[{"filename": "本人附件.pdf"}])
        return single

    def test_self_visibility_with_and_without_selector_only_returns_independent_fields(self):
        single = self.conflict()
        for selector in (None, "9"):
            self.canvas.calls.clear()
            result = self.service.list_my_submissions(assignment_id=selector)
            self.check_page("list_my_submissions", result)
            self.assertEqual(result["status"], "completed")
            self.assertEqual([(r["title"], r["attachments"]) for r in result["rows"]],
                             [("可见作业", ["本人附件.pdf"])])
            self.assertEqual(dict(self.canvas.calls)[single]["include[]"], ["submission_history", "visibility"])
            self.assertEqual([p for p, _ in self.canvas.calls].count(single), 1)

    def test_no_single_request_for_hidden_missing_or_unsubmitted_work(self):
        single = self.conflict()
        listing = COURSE + "/assignments"
        item = self.routes[listing][0]
        for hidden in [{"assignment_visible": False}, {"published": False}, {"hidden_for_user": True}]:
            self.routes[listing] = [dict(item, **hidden)]
            self.assertEqual(self.service.list_my_submissions()["status"], "partial")
        self.routes[listing] = []
        self.assertEqual(self.service.list_my_submissions()["status"], "partial")
        self.routes[listing] = [dict(item, submission={"user_id": 7, "assignment_id": 9,
                                                     "workflow_state": "unsubmitted", "attempt": 0})]
        empty = self.service.list_my_submissions()
        self.assertEqual((empty["status"], empty["rows"]), ("completed", []))
        self.assertNotIn(single, dict(self.canvas.calls))

    def test_single_history_denials_missing_visibility_owner_and_scope_changes(self):
        single = self.conflict()
        base = self.routes[single]
        for bad in (SyncError("PRIVATE", code="school_access_denied"),
                    SyncError("PRIVATE", code="school_file_unavailable"),
                    {k: v for k, v in base.items() if k != "assignment_visible"},
                    dict(base, attempt=2), dict(base, submission_history=[], attempt=3),
                    dict(base, assignment={"id": 9, "course_id": 42, "published": False})):
            self.routes[single] = bad
            self.canvas.calls.clear()
            page = self.service.list_my_submissions()
            self.check_page("list_my_submissions", page)
            self.assertEqual((page["status"], page["rows"]), ("partial", []))
            self.assertEqual([p for p, _ in self.canvas.calls].count(single), 1)
        for bad in (dict(base, user_id=8), dict(base, assignment_id=2), dict(base, course_id=64),
                    dict(base, assignment={"id": 9, "course_id": 64}),
                    dict(base, submission_history=[dict(base, assignment={"id": 11, "course_id": 42})]),
                    dict(base, submission_history=[dict(base, user_id=8)])):
            self.routes[single] = bad
            with self.assertRaises(PermissionError):
                self.service.list_my_submissions()
        self.service.authorized_resources = [{"kind": "course", "id": self.account + ":42"}]
        listed = self.routes[COURSE + "/assignments"]
        def revoke():
            self.service.authorized_resources.clear()
            return listed
        self.routes[COURSE + "/assignments"] = revoke
        self.canvas.calls.clear()
        with self.assertRaises(PermissionError):
            self.service.list_my_submissions()
        self.assertNotIn(single, dict(self.canvas.calls))

    def test_conflicting_course_or_nested_assignment_never_triggers_self_read(self):
        single = self.conflict()
        listing = COURSE + "/assignments"
        visible = self.routes[listing][0]
        for fields in ({"course_id": 64}, {"assignment": {"id": 8, "course_id": 42}},
                       {"assignment": {"id": 9, "course_id": 64}}):
            self.routes[listing] = [dict(visible, submission=dict(visible["submission"], **fields))]
            with self.assertRaises(PermissionError):
                self.service.list_my_submissions()
        self.assertNotIn(single, dict(self.canvas.calls))

    def test_one_history_budget_per_request_and_reachable_verified_pages(self):
        for aid in range(1, 23):
            self.conflict(aid)
        first = self.service.list_my_submissions(limit=10)
        self.check_page("list_my_submissions", first)
        self.assertEqual((first["status"], first["total"], first["next_offset"]), ("partial", 20, 10))
        self.assertIn("assignment_id", first["errors"][0])
        self.assertEqual(sum(p.endswith("/submissions/self") for p, _ in self.canvas.calls), 20)
        second = self.service.list_my_submissions(limit=10, offset=10)
        self.assertEqual([x["attempt"] for x in second["rows"]], [1] * 10)
        self.assertEqual(second["rows"][-1]["assignment_id"], "20")
        self.assertIsNone(second["next_offset"])
        self.routes[COURSE + "/students/submissions"] = [self.routes[COURSE + "/students/submissions"][-1]]
        result = self.service.list_my_submissions(assignment_id="22")
        self.assertEqual((result["rows"][0]["assignment_id"], result["status"]), ("22", "completed"))

    def test_restricted_read_does_not_follow_course_links_to_other_resources_or_users(self):
        transport = Canvas({"base_url": self.canvas.base, "token": "fixture"}, self.service.store)
        self.service.client_factory = lambda _: transport
        for target in [INBOX + "/21", COURSES + "?as_user_id=9", COURSES + "?enrollment_type=teacher",
                       COURSES + "?page=2", COURSES + "?page=1&page=2"]:
            with patch.object(transport, "get", side_effect=[([], self.canvas.base + target), ([], None)]) as get:
                with self.assertRaises(PermissionError):
                    self.service.list_courses()
                self.assertEqual(get.call_count, 1)

    def test_strict_transport_sends_only_get_and_explicitly_preserves_unread(self):
        outcomes = []
        transport = Canvas({"base_url": self.canvas.base, "token": "fixture", "request_interval": 0},
                           self.service.store)

        def respond(request, timeout):
            parsed = urllib.parse.urlsplit(request.full_url)
            self.assertEqual(request.get_method(), "GET")
            self.assertTrue(request._fixed_read)
            if parsed.path == SELF:
                data = {"id": 7}
            elif parsed.path == INBOX + "/13":
                self.assertEqual(urllib.parse.parse_qs(parsed.query), {"auto_mark_as_read": ["false"]})
                data = {"id": 13, "participants": [{"id": 7}], "messages": [
                    {"id": 8, "body": "联系我 a@example.org 123456789 https://example.invalid/?token=PRIVATE"}]}
            else:
                self.fail("unexpected request")
            outcomes.append(request)
            response = io.BytesIO(json.dumps(data).encode())
            response.headers = {"Content-Type": "application/json"}
            response.geturl = lambda: request.full_url
            return response

        transport.opener.open = respond
        self.service.client_factory = lambda _: transport
        result = self.service.list_conversations(conversation_id="13")
        self.check_page("list_conversations", result)
        self.assertNotIn("@example", str(result))
        self.assertNotIn("123456789", str(result))
        self.assertEqual(len(outcomes), 3)
        with self.assertRaises(SyncError):
            SafeRedirect().redirect_request(outcomes[1], Mock(), 302, "", {}, self.canvas.base + INBOX + "/13")

    def test_profile_required_before_business_reads_and_after_changes(self):
        path = COURSE + "/assignments"
        self.routes[path] = []
        for profile in [{"id": 7, "login_id": "other"}, {"id": 7, "status": "denied"}, {"id": "unknown"}, {}]:
            self.canvas.calls.clear()
            self.routes[SELF] = profile
            with self.assertRaises(LoginRequired):
                self.service.list_assignments()
            self.assertEqual([p for p, _ in self.canvas.calls], [SELF])
        self.routes[SELF] = {"id": 7, "login_id": "student"}
        self.routes[path] = lambda: (self.service.save_settings({"enabled": False}) and [])
        with self.assertRaises(PermissionError):
            self.service.list_assignments()

    def test_initial_real_client_verifies_the_first_profile_before_any_business_read(self):
        self.service.client_factory = None
        self.service.save_settings({"token": "fixture-token"})
        for raw in [{"id": 7, "login_id": "other"}, {"id": 7, "errors": ["denied"]},
                    {"id": 7, "status": "denied"}, {"id": "unknown"}]:
            paths = []

            def profile(client, path, params=None):
                self.assertTrue(client.fixed_read)
                paths.append(path)
                return raw, None

            with patch.object(Canvas, "get", profile), self.assertRaises(LoginRequired):
                self.service.list_assignments()
            self.assertEqual(paths, [SELF])

    def test_permission_subset_and_stable_legacy_course_selection(self):
        path = COURSE + "/assignments"
        self.routes[path] = []
        self.service.save_settings({"courses": ["课程 A"]})
        self.assertEqual(self.service.list_assignments()["status"], "completed")
        self.service.save_settings({"courses": ["42", "64"]})
        self.service.authorized_resources = [{"kind": "course", "id": self.account + ":42"}]
        self.assertEqual(self.service.list_assignments()["status"], "completed")
        self.assertFalse(any("/64" in path for path, _ in self.canvas.calls))
        self.service.authorized_resources = [{"kind": "course", "id": "other:42"}]
        self.canvas.calls.clear()
        with self.assertRaises(PermissionError):
            self.service.list_assignments()
        self.assertEqual(self.canvas.calls, [])

    def test_explicit_completed_courses_remain_available_without_expanding_default_scope(self):
        path = COURSE + "/assignments"
        self.routes[path] = [{"id": 9, "course_id": 42, "name": "选课作业"}]
        self.routes[COURSES + "/64/assignments"] = [{"id": 9, "course_id": 64, "name": "旧学期作业"}]

        def catalog():
            params = self.canvas.calls[-1][1]
            self.assertEqual(params["enrollment_type"], "student")
            if params["enrollment_state"] == "active":
                return [{"id": 42, "name": "本学期"}]
            self.assertEqual(params["enrollment_state"], "completed")
            return [{"id": 64, "name": "旧学期"}, {"id": 77, "name": "PRIVATE"}]

        self.routes[COURSES] = catalog
        current = self.service.list_assignments()
        self.assertEqual([row["course_id"] for row in current["rows"]], ["42"])
        self.assertEqual(sum(p == COURSES for p, _ in self.canvas.calls), 1)
        both = self.service.list_assignments(course_ids=["64", "42"])
        self.check_page("list_assignments", both)
        self.assertEqual([row["course_id"] for row in both["rows"]], ["42", "64"])
        self.assertFalse(any("/77/" in p for p, _ in self.canvas.calls))
        with self.assertRaises(PermissionError):
            self.service.list_assignments(course_ids=["95"])

    def test_host_revocation_aborts_before_the_next_course_page(self):
        self.service.authorized_resources = [{"kind": "course", "id": self.account + ":42"}]
        path = COURSE + "/assignments"
        def revoke():
            self.service.authorized_resources.clear()
            return ([{"id": 41, "name": "作业", "course_id": 42}],
                    self.canvas.base + path + "?page=2&include%5B%5D=submission")
        self.routes[path] = revoke
        with self.assertRaises(PermissionError):
            self.service.list_assignments()
        self.assertEqual([p for p, _ in self.canvas.calls], [SELF, COURSES, path])

    def test_partial_history_paging_and_missing_attempts_cannot_look_complete(self):
        path = COURSE + "/students/submissions"
        raw = {"user_id": 7, "assignment_id": 9, "attempt": 2, "submitted_at": DATE,
               "assignment": {"id": 9, "course_id": 42, "name": "作业"}}
        self.routes[path] = [raw]
        self.assertEqual(self.service.list_my_submissions()["status"], "partial")
        self.routes[path] = ([], self.canvas.base + path + "?page=2")
        with self.assertRaises(PermissionError):
            self.service.list_my_submissions(assignment_id="9")
        next_page = self.canvas.base + path + "?" + urllib.parse.urlencode(
            {"page": "2", "include[]": ["assignment", "submission_history", "visibility"],
             "assignment_ids[]": "9"}, doseq=True)
        self.routes[path] = ([], next_page)
        self.routes[next_page] = ([dict(raw, attempt=1)], next_page)
        result = self.service.list_my_submissions(assignment_id="9")
        self.assertEqual((result["status"], len(result["rows"])), ("partial", 1))

    def test_missing_course_name_is_only_a_display_label_and_never_a_selector(self):
        from jsonschema import Draft202012Validator
        from elearning_mcp.reading_schemas import OUTPUTS
        self.routes[COURSES] = [{"id": 42, "name": None}]
        self.canvas.list = lambda path, params=None: self.canvas.get(path, params)[0]
        self.routes[COURSE + "/assignments"] = [{"id": 5, "course_id": 42, "name": "作业", "updated_at": DATE}]
        self.routes[COURSE + "/files"] = [{"id": 17, "filename": "lecture.txt", "size": 2}]
        for kind in ["quizzes", "discussion_topics", "enrollments"]:
            self.routes[COURSE + "/" + kind] = []
        label = self.service.list_courses()[0]["name"]
        self.assertIn("42", label)
        self.assertIn("名称未提供", label)
        with patch("elearning_mcp.source.grade_reader", return_value=nullcontext(lambda _: None)):
            for name, args in [("list_courses", {}), ("list_files", {}),
                               ("fetch", {}), ("fetch", {"view": "todo"}), ("fetch", {"view": "grades"}),
                               ("fetch_source", {"since": "2026-12-19T12:00:00Z", "until": "2026-12-21T00:00:00Z"})]:
                result = getattr(self.service, name)(**args)
                Draft202012Validator(OUTPUTS[name]).validate(result)
        self.assertEqual(self.service.list_assignments()["rows"][0]["course_name"], label)
        with self.assertRaises(SyncError):
            self.service.fetch(course_ids=[label])
        for cid in [None, True, "unknown", "1/2", -7]:
            self.routes[COURSES] = [{"id": cid, "name": "课程"}]
            with self.assertRaises(SyncError):
                self.service.list_courses()

    def test_host_grants_intersect_course_settings_before_listing(self):
        self.canvas.list = lambda path, params=None: self.canvas.get(path, params)[0]
        cfg = dict(self.service.store.load_settings(), model_course_ids=["42", "64"])
        with patch.object(self.service.store, "load_settings", return_value=cfg):
            self.service.authorized_resources = []
            with self.assertRaises(PermissionError):
                self.service.list_courses()
            self.assertEqual(self.canvas.calls, [])
            self.service.authorized_resources = [{"kind": "course", "id": self.account + ":42"}]
            self.assertEqual([r["id"] for r in self.service.list_courses()], ["42"])
            cfg["model_course_ids"] = ["64"]
            with self.assertRaises(PermissionError):
                self.service.list_courses()
            self.service.authorized_resources = None
            self.assertEqual([r["id"] for r in self.service.list_courses()], ["64"])
            self.assertEqual([r["id"] for r in self.service.list_courses(catalog=True)], ["42", "64"])

    def test_discussions_and_conversations_follow_authenticated_pages_and_obey_local_offsets(self):
        path = COURSE + "/discussion_topics"
        next_page = self.canvas.base + path + "?page=2"
        self.routes[path] = ([{"id": 6, "title": "第一条"}], next_page)
        self.routes[next_page] = [{"id": 7, "title": "第二条"}]
        page = self.service.list_discussions(limit=1)
        self.assertEqual(page["next_offset"], 1)
        self.assertEqual(self.service.list_discussions(offset=1)["rows"][0]["topic_id"], "7")
        self.routes[path + "/7/entries"] = [{"id": 9, "message": "提问", "has_more_replies": True}]
        replies = path + "/7/entries/9/replies"
        next_reply = self.canvas.base + replies + "?page=2"
        self.routes[replies] = ([{"id": 10, "parent_id": 9, "message": "第一条回复"}], next_reply)
        self.routes[next_reply] = [{"id": 11, "parent_id": 9, "message": "后续回复"}]
        discussion = self.service.list_discussions(course_ids=["42"], topic_id="7", offset=3)
        self.check_page("list_discussions", discussion)
        self.assertEqual(discussion["rows"][0]["text"], "后续回复")
        self.routes[next_reply] = [{"id": 12, "parent_id": 88, "message": "PRIVATE"}]
        with self.assertRaises(PermissionError):
            self.service.list_discussions(course_ids=["42"], topic_id="7")
        inbox_next = self.canvas.base + INBOX + "?page=2"
        conversation = {"subject": "通知", "participants": [{"id": 7}], "workflow_state": "unread"}
        self.routes[INBOX] = ([dict(conversation, id=1)], inbox_next)
        self.routes[inbox_next] = [dict(conversation, id=2)]
        result = self.service.list_conversations(offset=1)
        self.assertEqual(result["rows"][0]["conversation_id"], "2")
        self.routes[inbox_next] = [dict(conversation, id=2, participants=[{"id": 8}])]
        with self.assertRaises(PermissionError):
            self.service.list_conversations(limit=1)


if __name__ == "__main__":
    unittest.main()
