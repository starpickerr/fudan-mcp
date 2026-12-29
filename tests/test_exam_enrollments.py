"""Enrollment-backed exam identities with synthetic portal and stdio responses."""
import os
from threading import Event
import unittest
from unittest.mock import Mock, patch

from elearning_mcp.errors import SyncCancelled, SyncError
from fudan_mcp import academics as ac
from fudan_mcp.academic_exams import resolve_exam_terms
from tests.test_academic_data import checked
from tests.test_tool_protocol import session, value

TERM = "2026-2027-1"
START = "2027-01-01 09:00-11:00"
MOVED = "2027-01-02 13:00-15:00"


def exam(stamp=START, room="模拟教室甲", **meta):
    fields = dict(course_name="合成课程", section="DEMO.01", assessment_stage="期末", assessment_type="开卷")
    fields.update(meta)
    return ["unfinished", ["合成课程（开卷）期末", stamp, room, ""], fields]


def course(stamp=START, **meta):
    return {**dict(name="合成课程", section="DEMO.01", assessment_time=stamp, assessment_type="开卷考试"), **meta}


def resolve(records, courses, term=TERM):
    result = resolve_exam_terms(ac.exams(records), lambda code: {"term_code": term, "courses": courses})
    return checked("list_exams", result)


# Exercise the real stdio SDK, query, scope, owner checks and result validators.
# Only the browser boundary is simulated.
BOOTSTRAP = """
from unittest.mock import patch
from fudan_mcp.server import cli
from tests.test_exam_enrollments import ac, exam, TERM, START, MOVED
with patch("playwright.sync_api.sync_playwright") as pw:
    page = pw.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value
    page.context.cookies.return_value = []
    page.goto.side_effect = lambda url, **kw: setattr(page, "url", url)
    def read(script):
        if "s.options" in script:
            return [dict(term=TERM, value="autumn", selected=True)]
        assert page.url.endswith("/course-table")
        return [["序号","课程序号","课程名称","学分","考试时间/论文提交截止时间","考试方式"],
                ["1","DEMO.01","合成课程","2",stamp,"开卷"]]
    def rows(script):
        global stamp
        stamp, room = next(samples)
        return [exam(stamp, room)]
    samples = iter([(START,"模拟教室甲"),(MOVED,"模拟教室乙"),(START,"模拟教室甲")])
    page.locator.return_value.evaluate.side_effect = read
    page.locator.return_value.evaluate_all.side_effect = rows
    page.locator.return_value.count.return_value = 0
    cli()
"""


class ExamProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_enrichment_reuses_account_and_preserves_legacy_read(self):
        async with session("--academic", "--read-only", "--cli-env", bootstrap=BOOTSTRAP) as (client, tools, _):
            descriptor = tools["list_exams"]
            self.assertTrue(descriptor.annotations.readOnlyHint)
            self.assertEqual(descriptor.inputSchema["properties"]["resolve_term"]["type"], "boolean")
            self.assertTrue((await client.call_tool("list_exams", {"resolve_term": "true"})).isError)
            denied = await client.call_tool("list_exams", {"resolve_term": True},
                                            meta={"resourceScope": {"userId": "local-default", "resources": []}})
            self.assertTrue(denied.isError)
            settings = await value(client, "get_settings")
            before = await value(client, "list_exams", resolve_term=True)
            after = await value(client, "list_exams", resolve_term=True)
            for result in (before, after):
                self.assertEqual(result["account_id"], settings["account_id"])
                self.assertFalse(result["partial"])
                self.assertEqual(result["exams"][0]["resolved_term"], TERM)
                self.assertEqual(result["events"][0]["assessment_stage"], "期末")
            self.assertEqual(before["events"][0]["source_id"], after["events"][0]["source_id"])
            self.assertNotEqual(before["events"][0]["location"], after["events"][0]["location"])
            legacy = await value(client, "list_exams")
            self.assertNotIn("partial", legacy)
            self.assertEqual(legacy["events"], [])


class ExamIdentity(unittest.TestCase):
    def test_enrollment_evidence_is_required_and_not_part_of_identifier(self):
        original = exam()
        explicit = exam(semester_id=TERM)
        before = resolve([original], [course("2027/1/1 09:00")])
        updated = exam(MOVED, "模拟教室乙")
        updated[0] = "finished"
        other = exam(assessment_stage="期中", section="OTHER.01")
        after = resolve([other, updated], [course(MOVED), course(section="OTHER.01")])
        expected = ac.exams([explicit])["events"][0]
        self.assertNotIn("assessment_stage", expected)
        self.assertEqual(before["events"][0]["source_id"], expected["source_id"])
        self.assertEqual(after["events"][1]["source_id"], expected["source_id"])
        self.assertEqual(after["events"][1]["status"], "finished")
        self.assertEqual(after["events"][1]["location"], "模拟教室乙")
        self.assertEqual(after["events"][1]["start_at"], "2027-01-02T13:00:00+08:00")
        self.assertNotEqual(after["events"][0]["source_id"], expected["source_id"])
        paper = exam("2027-01-01 23:59", assessment_type="论文")
        due = resolve([paper], [course("截止时间：2027年1月1日23:59", assessment_type="论文")])
        self.assertEqual(due["deadlines"][0]["due_at"], "2027-01-01T23:59:00+08:00")

    def test_course_term_and_time_conflicts_do_not_create_events(self):
        for conflict in (course(name="同号异名"), course(section="DEMO.02"), course(assessment_type="闭卷")):
            with self.subTest(course=conflict):
                result = resolve([exam()], [conflict])
                self.assertEqual(result["events"], [])
                self.assertFalse(result["partial"])
                self.assertEqual(result["exams"][0]["identity_reason"], "enrollment_mismatch")
        other = resolve([exam()], [course()], term="2025-2026-1")
        self.assertEqual(other["exams"][0]["identity_reason"], "term_unavailable")
        self.assertEqual(other["events"], [])
        # Term codes are verified against the local academic calendar, not the wall clock.
        unsupported = exam("2031-01-01 09:00-11:00")
        self.assertEqual(resolve([unsupported], [course(unsupported[1][1])])["events"], [])

    def test_only_unfinished_final_with_same_course_can_block_partial_snapshot(self):
        for conflict in (course(assessment_type=None), course(None), course("待定"), course(MOVED),
                         course("2027-01-01 09:00-11:30"), course("2026-01-01 09:00-11:00"),
                         {"section": "DEMO.01", "name": "合成课程"}):
            with self.subTest(course=conflict):
                result = resolve([exam()], [conflict])
                self.assertEqual(result["events"], [])
                self.assertTrue(result["partial"])
                self.assertIn(result["exams"][0]["identity_reason"],
                              {"assessment_unavailable", "assessment_time_mismatch"})
        midterm = exam("2026-11-01 09:00-11:00", assessment_stage="期中")
        past = exam("2026-01-01 09:00-11:00")
        past[0] = "finished"
        mixed = resolve([midterm, exam(), past], [course()])
        self.assertFalse(mixed["partial"])
        self.assertEqual([e["assessment_stage"] for e in mixed["events"]], ["期末"])
        self.assertEqual(mixed["unresolved_count"], 2)
        finished = exam(MOVED)
        finished[0] = "finished"
        self.assertFalse(resolve([finished], [course()])["partial"])

    def test_duplicates_do_not_overwrite_authoritative_identifiers(self):
        duplicate = resolve([exam(), exam(MOVED)], [course()])
        self.assertEqual(duplicate["unresolved_count"], 2)
        self.assertEqual(duplicate["events"], [])
        enrollment = resolve([exam()], [course(), course(MOVED)])
        self.assertEqual(enrollment["exams"][0]["identity_reason"], "duplicate_enrollment")
        for explicit in (exam("待定", semester_id=TERM), exam(exam_id="official")):
            original = ac.exams([explicit])["exams"][0]
            result = resolve([exam(), explicit], [course()])
            self.assertEqual(result["exams"][1], original)
            self.assertEqual(result["exams"][0]["identity_reason"], "duplicate_identifier")

    def test_opt_in_only_and_failure_does_not_discard_original_rows(self):
        original = ac.exams([exam(), exam(section="OTHER.01", exam_id="official")])
        for error in [SyncError("layout"), ac.LoginRequired("expired")]:
            with patch.object(ac, "_open_page", side_effect=error):
                failed = checked("list_exams", ac._resolve_exams(Mock(), original, None))
            self.assertEqual(failed["events"][0]["source_id"], original["events"][0]["source_id"])
            self.assertEqual(failed["exams"][0]["identity_reason"], "enrollment_unavailable")
            self.assertEqual(failed["exams"][0]["time"], START)
            self.assertTrue(failed["partial"])
        with patch.object(ac, "_open_page") as read:
            ac._resolve_exams(Mock(), ac.exams([exam("待定"), exam(exam_id="one", section="OTHER.01")]), None)
            read.assert_not_called()
        stop = Event()
        stop.set()
        with self.assertRaises(SyncCancelled):
            ac._resolve_exams(Mock(), ac.exams([exam()]), stop)

    def test_owner_switch_blocks_secondary_read_or_result(self):
        cfg = {**ac.DEFAULTS, "username": "owner", "password": "synthetic", "enabled": True}
        changed = {**cfg, "username": "other"}
        for calls, reads in (([cfg, changed], 0), ([cfg, cfg, changed], 1)):
            store = Mock(cli_env=None)
            store.load_settings.side_effect = calls
            with patch("playwright.sync_api.sync_playwright"), patch.object(ac, "_read", return_value=ac.exams([exam()])), \
                    patch.object(ac, "_resolve_exams", return_value={}) as lookup, self.assertRaises(PermissionError):
                ac.query(store, "list_exams", resolve_term=True)
            self.assertEqual(lookup.call_count, reads)


@unittest.skipUnless(os.environ.get("FUDAN_TEST_UI") == "1", "requires installed Chromium")
class OfflineEnrollmentPage(unittest.TestCase):
    def test_non_default_term_and_unavailable_history(self):
        from playwright.sync_api import sync_playwright

        def row(stamp):
            return f"""<tr class="exam-row unfinished">
                <td data-label="课程信息"><div><span>合成课程</span><span>DEMO.01</span>
                  <span>（开卷）</span><span class="tag-span">期末</span></div></td>
                <td>{stamp}</td><td>模拟教室</td><td></td></tr>"""

        pages = {
            ac.PORTAL + ac.PAGES["list_exams"][0]: f"""
                <table class="exam-table">{row(START)}{row("2026-01-01 09:00-11:00")}</table>""",
            ac.PORTAL + ac.PAGES["list_enrollments"][0]: """
                <select id="allSemesters">
                  <option value="A" selected>2025-2026-2</option><option value="B">2026-2027学年第一学期</option>
                </select>
                <table class="table-two-bisection">
                  <tr><th>序号</th><th>课程序号</th><th>课程名称</th><th>学分</th>
                    <th>考试时间/论文提交截止时间</th><th>考试方式</th></tr>
                  <tr><td>1</td><td>DEMO.01</td><td>其他课程</td><td>2</td><td>待定</td><td>闭卷</td></tr>
                </table>
                <script>
                  document.querySelector('select').onchange = () => {
                    const table = document.querySelector('table'), updated = table.cloneNode(true);
                    updated.rows[1].cells[2].textContent = '合成课程';
                    updated.rows[1].cells[4].textContent = '2027-01-01 09:00-11:00';
                    updated.rows[1].cells[5].textContent = '开卷';
                    table.replaceWith(updated);
                  };
                </script>""",
        }
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True)
            try:
                page = browser.new_page(accept_downloads=False)
                page.route("**/*", lambda r: r.fulfill(body=pages[r.request.url], content_type="text/html; charset=utf-8")
                           if r.request.url in pages else r.abort())
                raw = ac._read(page, ("", ""), "list_exams", None)
                result = ac._resolve_exams(page, raw, None)
                self.assertFalse(result["partial"])
                self.assertEqual(len(result["events"]), 1)
                self.assertEqual(result["exams"][0]["resolved_term"], TERM)
                self.assertEqual(result["exams"][1]["identity_reason"], "term_unavailable")
            finally:
                browser.close()
