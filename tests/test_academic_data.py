"""Synthetic portal pages and published civil calendar boundaries only."""
from datetime import date, timedelta
import os
from threading import Event
import unittest
from unittest.mock import Mock, patch

from jsonschema import Draft202012Validator, FormatChecker

from elearning_mcp.errors import SyncCancelled, SyncError
from fudan_mcp import academics as ac
from fudan_mcp.academic_calendar import TERMS
from fudan_mcp.academic_schemas import INPUTS, OUTPUTS


def checked(name, result):
    Draft202012Validator(OUTPUTS[name], format_checker=FormatChecker()).validate(result)
    return result


class PublicCalendar(unittest.TestCase):
    def test_public_queries_do_not_read_accounts_or_launch_playwright(self):
        store = Mock()
        with patch("playwright.sync_api.sync_playwright") as launch:
            for name, args in [("get_academic_calendar", {"term": "2026-2027-1"}),
                               ("get_class_periods", {"term": "2026-2027-1", "campus": "邯郸"})]:
                checked(name, ac.query(store, name, **args))
                stopped = Event()
                stopped.set()
                with self.assertRaises(SyncCancelled):
                    ac.query(store, name, cancel=stopped, **args)
            launch.assert_not_called()
        self.assertEqual(store.mock_calls, [])

    def test_term_dates_use_sunday_rows_not_the_registration_or_first_class_date(self):
        for code, term in TERMS.items():
            result = checked("get_academic_calendar", ac.academic_calendar(code))
            rows = result["dates"]
            self.assertEqual(len(rows), 133)
            self.assertEqual(rows[0]["weekday"], 7)
            self.assertEqual(rows[0]["date"], term.start)
            self.assertEqual(rows[7]["date"], result["week_one_start"])
            self.assertEqual(rows[8]["date"], result["first_class_day"])
            self.assertEqual(rows[-1]["date"], term.end)
            self.assertEqual(rows[-1]["status"], "exam_week")
            for i, row in enumerate(rows):
                self.assertEqual(row["week"], i // 7)
                self.assertEqual(row["date"], str(date.fromisoformat(term.start) + timedelta(days=i)))
        public = ac.academic_calendar("2026—2027 学年第一学期", 1, 7)
        self.assertEqual(public["term_start"], "2026-08-30")
        self.assertEqual(public["dates"][0]["date"], "2026-09-06")
        self.assertIsNone(public["dates"][0]["teaching_date"])
        self.assertEqual(public["first_class_day"], "2026-09-07")
        self.assertEqual(public["registration"][1]["date"], "2026-08-31")
        self.assertEqual(ac.academic_calendar("2027年春季学期", 1, 1)["dates"][0]["date"], "2027-02-22")
        self.assertEqual(ac.academic_calendar("2025-2026-1", 0, 7)["dates"][0]["date"], "2025-08-31")

    def test_shifts_do_not_transfer_across_terms_or_programmes(self):
        spring = {d["date"]: d for d in ac.academic_calendar("2025-2026-2")["dates"]}
        self.assertEqual(spring["2026-05-05"]["teaching_date"], "2026-05-09")
        self.assertEqual(spring["2026-05-09"]["makeup_for"], "2026-05-05")
        self.assertIsNone(spring["2026-05-09"]["teaching_date"])
        for day in ["2026-04-04", "2026-05-02", "2026-05-15", "2026-06-19"]:
            self.assertIsNone(spring[day]["teaching_date"])
        autumn = ac.academic_calendar("2026-2027-1", 5, 2)
        self.assertEqual(autumn["dates"][0]["date"], "2026-10-06")
        self.assertIsNone(autumn["dates"][0]["teaching_date"])
        by_campus = {row["campus"]: row for row in autumn["scoped_changes"]}
        self.assertEqual(by_campus["邯郸"]["teaching_date"], "2026-09-20")
        self.assertEqual(by_campus["邯郸"]["day_part"], "晚上")
        self.assertEqual(by_campus["枫林"]["status"], "suspended")
        self.assertEqual(ac.academic_calendar("2026-2027-1", 5, 6)["scoped_changes"][1]["teaching_date"], "2026-10-07")
        self.assertEqual(ac.academic_calendar("2026-2027-2")["scoped_changes"], [])
        self.assertNotIn("rescheduled", [d["status"] for d in ac.academic_calendar("2026-2027-2")["dates"]])

    def test_unknown_calendar_and_invalid_parameters(self):
        for term in ("2026-2028-1", "2025-2026-3", "2030-2031-1", "不明学期"):
            result = checked("get_academic_calendar", ac.academic_calendar(term))
            self.assertEqual(result["dates"], [])
            self.assertIsNone(result["term_start"])
            self.assertEqual(result["status"], "unknown")
        schema = Draft202012Validator(INPUTS["get_academic_calendar"])
        for bad in ({"week": -1}, {"week": 19}, {"weekday": 0}, {"weekday": 8}, {"student_id": "x"}):
            self.assertFalse(schema.is_valid({"term": "2026-2027-2", **bad}))

    def test_periods_use_applicable_semester_campus_and_table(self):
        def row(n, campus="邯郸校区", calendar="standard", term="2026-2027-1"):
            return checked("get_class_periods", ac.class_periods(term, campus, n, calendar))["periods"][0]
        self.assertEqual(row(1)["start_time"], "08:00")
        self.assertEqual(row(8)["status"], "conflict")
        self.assertIsNone(row(8)["start_time"])
        self.assertEqual(row(8, "江湾", "life_sciences")["start_time"], "15:25")
        self.assertEqual(row(8, "邯郸", "history")["start_time"], "15:20")
        self.assertIsNone(row(8, "枫林", "history")["start_time"])
        self.assertEqual(row(8, "枫林", "graduate_medicine")["status"], "reference")
        self.assertIsNone(row(8, "枫林", "life_sciences")["start_time"])
        self.assertEqual(row(14, "张江", "life_sciences")["end_time"], "22:00")
        for args in [(15,), (1, "校外"), (2, "江湾", "life_sciences", "2026-2027-2")]:
            self.assertIsNone(row(*args)["start_time"])


class ExamTimes(unittest.TestCase):
    @staticmethod
    def sample(raw, title="合成（期末考试）", identifier="one", status="unfinished", **meta):
        return [status, [title, raw, "虚构教室", "合成说明"], {"exam_id": identifier, **meta}]

    def test_id_does_not_depend_on_order_time_location_or_finished_flag(self):
        a = self.sample("2027年1月1日12:30-13:30")
        b = self.sample("2027-01-02 13:00-15:00", identifier="two")
        result = checked("list_exams", ac.exams([a, b]))
        first = result["events"][0]
        self.assertEqual(first["start_at"], "2027-01-01T12:30:00+08:00")
        self.assertEqual(first["end_at"], "2027-01-01T13:30:00+08:00")
        updated = self.sample("2027/1/4（周一）09:00–11:00", status="finished")
        updated[1][2] = "新教室"
        after = ac.exams([b, updated])["events"][1]
        self.assertEqual(first["source_id"], after["source_id"])
        self.assertNotEqual(first["start_at"], after["start_at"])
        self.assertEqual(after["status"], "finished")
        other_term = self.sample("2027-01-02 12:30-14:30", semester_id="new")
        self.assertNotEqual(first["source_id"], ac.exams([other_term])["events"][0]["source_id"])
        for row in ac.exams([a, updated])["exams"]:
            self.assertIsNone(row["source_id"])
            self.assertEqual(row["identity_status"], "ambiguous")

    def test_paper_unknown_and_incomplete_values_are_separate(self):
        paper = self.sample("截止时间：2027年1月1日12:30", "课程（论文）")
        no_time = self.sample("待定", identifier="two")
        unnamed = self.sample("2027-01-02 13:00", "毕业论文", identifier="three")
        incomplete = self.sample("2027-01-03 10:00", identifier="four")
        no_id = self.sample("2027-01-05 15:00-16:00")[:2]
        value = checked("list_exams", ac.exams([paper, no_time, unnamed, incomplete, no_id]))
        self.assertEqual(len(value["deadlines"]), 1)
        self.assertEqual(value["deadlines"][0]["due_at"], "2027-01-01T12:30:00+08:00")
        self.assertEqual(value["unresolved_count"], 4)
        self.assertEqual(value["events"], [])
        self.assertEqual(value["exams"][1]["time_status"], "undetermined")
        self.assertEqual(value["exams"][2]["kind"], "unknown")
        self.assertIsNone(value["exams"][3]["end_at"])
        self.assertIsNone(value["exams"][4]["source_id"])
        self.assertNotIn("completed", value["deadlines"][0])

    def test_invalid_dates_and_cross_midnight(self):
        for raw in ("周一前", "2027-01-01", "2027-01-112:30-13:30", "2027年1/1 12:30-13:30",
                    "2027-02-29 09:00-10:00", "2027-01-01 星期一 08:00-10:00", "2027-01-01 23:00-01:00",
                    "2027-01-01 12:00-12:00", "2027-01-01 24:00-25:00"):
            row = ac.exams([self.sample(raw)])["exams"][0]
            self.assertIsNone(row["start_at"], raw)
            self.assertEqual(row["time"], raw)
        night = self.sample("2027-01-01 23:00 至 2027-01-02 01:00", identifier=None,
                            semester_id="one", lesson_id="sectionA", exam_type="期末考试")
        output = ac.exams([night])
        self.assertEqual(output["events"][0]["end_at"], "2027-01-02T01:00:00+08:00")
        self.assertEqual(output["exams"][0]["identity_status"], "composite")

    def test_official_tuple_requires_all_members_and_is_stable(self):
        row = self.sample("2027-01-01 10:00-11:00", identifier=None, semester_id="2026-1",
                          lesson_id="a", exam_type="期末考试")
        first = ac.exams([row])["events"][0]["source_id"]
        row[1][0] = "改名（期末考试）"
        self.assertEqual(first, ac.exams([row])["events"][0]["source_id"])
        row[2]["semester_id"] = None
        self.assertIsNone(ac.exams([row])["exams"][0]["source_id"])

    def test_separate_method_and_stage_are_not_a_semester_or_a_submission(self):
        def row(method, stamp, **fields):
            return self.sample(stamp, f"合成课程DEMO.01（{method}）期末", identifier=None,
                               section="DEMO.01", course_name="合成课程", assessment_type=method,
                               assessment_stage="期末", status="finished", **fields)
        interval = "2027-01-01 09:00-10:00"
        point = "2027-01-01 09:00"
        parsed = checked("list_exams", ac.exams([
            row("闭卷", interval), row("开卷", interval), row("论文", point),
            row("其它", interval), row("其它", point), row("其它", ""),
        ]))
        tests = parsed["exams"]
        self.assertEqual([t["kind"] for t in tests], ["exam", "exam", "paper", "unknown", "unknown", "unknown"])
        self.assertEqual([t["assessment_stage"] for t in tests], ["期末"] * 6)
        self.assertEqual(tests[1]["section"], "DEMO.01")
        self.assertEqual(tests[0]["course_name"], "合成课程")
        self.assertEqual(tests[2]["due_at"], "2027-01-01T09:00:00+08:00")
        self.assertEqual(tests[3]["end_at"], "2027-01-01T10:00:00+08:00")
        self.assertIsNone(tests[4]["due_at"])
        self.assertIsNone(tests[4]["start_at"])
        self.assertEqual(tests[4]["reported_at"], "2027-01-01T09:00:00+08:00")
        self.assertEqual(tests[5]["time_status"], "undetermined")
        self.assertFalse(any(t["source_id"] or t["identity_reason"] != "missing_semester" for t in tests))
        self.assertTrue(all("completed" not in t and "submitted" not in t for t in tests))
        self.assertEqual((parsed["events"], parsed["deadlines"], parsed["unresolved_count"]), ([], [], 6))
        supplied = ac.exams([row("闭卷", interval, semester_id="official")])
        self.assertEqual(len(supplied["events"]), 1)
        self.assertEqual(supplied["exams"][0]["identity_status"], "composite")
        unknown = row("其它", interval, arrangement_id="official")
        self.assertEqual(ac.exams([unknown])["events"], [])

    def test_conflicting_method_or_multiple_assessments_do_not_enable_sync(self):
        first = self.sample("2027-01-01 09:00-10:00", "某课（闭卷）期末", identifier=None,
                            assessment_type="闭卷", assessment_stage="期末", section="DEMO.01", semester_id="fall")
        second = [first[0], ["更名", "2027-01-01 11:30-13:30", "-", ""], dict(first[2])]
        duplicated = ac.exams([first, second])
        self.assertFalse(duplicated["events"])
        self.assertEqual([x["identity_status"] for x in duplicated["exams"]], ["ambiguous", "ambiguous"])
        for stage in ("", "--", "待定", "未知", "阶段说明"):
            unidentified = [first[0], first[1], dict(first[2], assessment_stage=stage)]
            row = ac.exams([unidentified])["exams"][0]
            self.assertIsNone(row["source_id"])
            self.assertEqual(row["identity_reason"], "unknown_assessment")
        first[2]["exam_type"] = "论文"
        conflict = ac.exams([first])
        self.assertEqual(conflict["exams"][0]["kind"], "unknown")
        self.assertFalse(conflict["events"])
        for stored in ("开卷", "期中考试"):
            first[2]["exam_type"] = stored
            self.assertFalse(ac.exams([first])["events"])
        first[2]["exam_type"] = "期末考试"
        self.assertEqual(len(ac.exams([first])["events"]), 1)


class TermSelection(unittest.TestCase):
    def portal(self, choices, entries=None):
        page = Mock(url=ac.PORTAL + ac.PAGES["get_weekly_schedule"][0])
        parts = {}
        page.locator.side_effect = lambda key: parts.setdefault(key, Mock())
        menu = page.locator("#allSemesters")
        menu.evaluate.side_effect = lambda _: [dict(c) for c in choices]

        def choose(value):
            for row in choices:
                row["selected"] = value == row["value"]

        menu.select_option.side_effect = choose
        page.locator("table.courseTable:visible").evaluate.return_value = entries or []
        page.locator("table.courseTable .tr-empty:visible").count.return_value = 0
        page.locator("table.table-two-bisection .tr-empty:visible").count.return_value = 0
        page.locator("table.table-two-bisection:visible").evaluate.return_value = [
            ["序号", "课程序号", "课程名称", "学分"], ["1", "ABC.02", "合成课程", "1"]]
        return page

    def setUp(self):
        self.options = [dict(term="2026-2027学年第一学期", value="A", selected=True),
                        dict(term="2025-2026学年第二学期", value="B", selected=False)]
        self.page = self.portal(self.options, [(2, 1, 2, "合成课 第1-16周 双周 邯郸校区")])

    def read(self, term=None, name="get_weekly_schedule"):
        return checked(name, ac._read(self.page, ("synthetic", ""), name, None, term))

    def test_default_then_explicit_term_and_dates_including_adjustments(self):
        first = self.read()
        self.assertEqual(first["term"], self.options[0]["term"])
        self.assertEqual(first["available_terms"], [row["term"] for row in self.options])
        self.page.locator("#allSemesters").select_option.assert_not_called()
        previous = self.read("2025-2026-2")
        self.page.locator("#allSemesters").select_option.assert_called_once_with(value="B")
        self.assertEqual(previous["term"], self.options[1]["term"])
        slot = previous["slots"][0]
        self.assertEqual(slot["weeks"], list(range(2, 17, 2)))
        self.assertEqual(slot["dates"][4]["teaching_date"], "2026-05-09")
        self.assertEqual(slot["end_time"], "09:40")
        enrollments = self.read("2026-2027学年第一学期", "list_enrollments")
        self.assertEqual(enrollments["term_code"], "2026-2027-1")
        self.assertEqual(enrollments["credits"], 1)

    def test_reject_unavailable_or_ambiguous_terms_and_stale_result(self):
        with self.assertRaisesRegex(SyncError, "目标学期"):
            self.read("not an option")
        self.options.append(dict(self.options[1], value="C"))
        with self.assertRaisesRegex(SyncError, "目标学期"):
            self.read("2025-2026-2")
        self.options.pop()
        self.page.locator("#allSemesters").select_option.side_effect = None
        with self.assertRaisesRegex(SyncError, "学期已变化"):
            self.read("2025-2026-2")

    def test_only_confirmed_empty_table_counts_as_no_slots(self):
        self.page = self.portal(self.options)
        with self.assertRaises(SyncError):
            self.read("2025-2026-2")
        self.page.locator("table.courseTable .tr-empty:visible").count.return_value = 1
        self.assertEqual(self.read("2025-2026-2")["slots"], [])
        with self.assertRaises(SyncError):
            self.read()

    def test_unreplaced_table_is_never_assigned_to_the_requested_term(self):
        marker = self.page.locator(ac.PAGES["get_weekly_schedule"][1]).first
        marker.evaluate.side_effect = [1, 1, False]
        with self.assertRaises(SyncError):
            self.read("2025-2026-2")
        marker.evaluate.side_effect = [1, 2]
        self.assertEqual(self.read("2026-2027-1")["term_code"], "2026-2027-1")

    def test_cancelled_local_read_does_not_navigate_or_switch_terms(self):
        for phase in ("loaded", "visited"):
            page = self.portal(self.options)
            cancel = Event()
            if phase == "loaded":
                cancel.set()
            else:
                page.goto.side_effect = lambda *args, **kwargs: cancel.set()
            with self.assertRaises(SyncCancelled):
                ac._read(page, ("synthetic", ""), "get_weekly_schedule", cancel, "2025-2026-2")
            self.assertEqual(page.goto.call_count, int(phase == "visited"))
            page.locator("#allSemesters").select_option.assert_not_called()

    def test_unknown_and_complex_meeting_patterns_stay_readable(self):
        values = ["未明确周次", "第1~5周 A 7~9周 B", "第1-4周 除第3周", "第3~1周", "1~19周", "第1/3/5周",
                  "1-4 7-8周", "1-16周 四周一次", "1-16周只上单周", "第 2 周不上课",
                  "另第 7 周上课", "第3周改为线上", "第 1 周不开课", "第2周取消"]
        for raw in values:
            row = ac.timetable("2026-2027-1", [(1, 3, 1, raw)])["slots"][0]
            self.assertEqual(row["detail"], raw)
            self.assertIsNone(row["weeks"])
            self.assertIsNone(row["start_time"])
            self.assertEqual(row["dates"], [])
        for detail in ("合成 1~4,7~10周 单周 邯郸校区", "合成 第1至4,7-10周，单周 邯郸校区",
                       "第1至第4,7-10周（奇数周）邯郸校区"):
            slot = ac.timetable("2026-2027-1", [(1, 8, 1, detail)])["slots"][0]
            self.assertEqual(slot["weeks"], [1, 3, 7, 9])
            self.assertEqual(slot["time_status"], "conflict")
            self.assertIsNone(slot["start_time"])

    def test_portal_week_fields_must_be_bounded_and_unambiguous(self):
        def slot(parts, detail="合成课程（1-4,邯郸校区 教室 12-13）"):
            return checked("get_weekly_schedule", ac.timetable("2026-2027-1", [(2, 1, 2, detail, parts)]))["slots"][0]
        record = slot(["1-4,"])
        self.assertEqual(record["weeks"], [1, 2, 3, 4])
        self.assertEqual(len(record["dates"]), 4)
        self.assertEqual(record["week_status"], "portal")
        self.assertEqual(slot(["1-6（双周）,"])["weeks"], [2, 4, 6])
        self.assertEqual(slot(["1-3,6,8-9,"])["weeks"], [1, 2, 3, 6, 8, 9])
        self.assertEqual(slot(["1-3,", "教师（5-6,邯郸校区 合成教室）"])["weeks"], [1, 2, 3, 5, 6])
        for parts in (["1-19,"], ["0-3,"], ["1-3,", "不明确"], ["3-1,"], ["3/5,"], ["1,2,3-5,A,"]):
            self.assertIsNone(slot(parts)["weeks"])
            self.assertEqual(slot(parts)["dates"], [])
        for note in ("调课至次周", "第 2 周除外", "第 2 周不上课", "另第 7 周上课", "另第五周上课", "3周暂停"):
            self.assertIsNone(slot(["1-4,"], "合成课 1-4,邯郸校区 " + note)["weeks"])
        self.assertIsNone(slot(None, "合成课堂（1-4,邯郸校区 教室 12-13）")["weeks"])
        extra = "教师（5-6,邯郸校区 第 6 周停课）"
        self.assertIsNone(slot(["1-3,", extra], "合成课 1-3, 邯郸校区 " + extra)["weeks"])


@unittest.skipUnless(os.environ.get("FUDAN_TEST_UI") == "1", "requires installed Chromium")
class PortalMarkup(unittest.TestCase):
    def test_ranking_partial_table_returns_only_visible_groups(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True)
            try:
                page = browser.new_page()
                page.set_content("""<div class="profile-stats">
                  <div class="stat-item">平均绩点 3.80</div><div class="stat-item">总学分 30</div>
                  <div class="stat-item">专业排名 2</div></div>
                  <div class="data-section"><div class="section-header">共 0 人</div></div>
                  <script>setTimeout(() => document.querySelector(".section-header").innerText = "共 3 人", 60)</script>
                  <table class="data-table"><tr hidden><td>1</td><td></td><td></td><td>4.0</td></tr>
                  <tr><td>2</td><td>excluded</td><td>excluded</td><td>3.8</td></tr></table>""")
                page.set_default_timeout(500)
                name = "get_academic_ranking"
                result = checked(name, ac.extract(page, name))
                self.assertFalse(result["distribution_complete"])
                self.assertEqual(result["groups"], [{"rank": 2, "gpa": 3.8, "count": 1}])
                self.assertNotIn("excluded", str(result))
            finally:
                browser.close()

    def test_portal_schedule_cell_with_multiple_teachers_and_exceptions(self):
        from playwright.sync_api import sync_playwright

        template = """<div class="tdHtml"><div class="course-name">合成课程<sup>甲</sup></div>
          <div class="mobile-hide">合成信息</div>
          <div><span class="mobile-hide">教师（甲）</span>（<span class="mobile-hide">1-6(单),</span>邯郸校区 教室 12-13）</div>
        </div>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True)
            try:
                page = browser.new_page(accept_downloads=False, service_workers="block")
                page.route("**/*", lambda route: route.abort())

                def read(html):
                    page.set_content(f"""<!doctype html><select id="allSemesters">
                    <option value="A" selected>2026-2027-1</option></select><table class="courseTable">
                    <tr><td class="dayPartUnit">1</td><td class="1 td-content">{html}</td></tr></table>""")
                    value = checked("get_weekly_schedule", ac.extract(page, "get_weekly_schedule"))
                    return value["slots"][0]

                def extra(text):
                    return template.replace("</div>\n        </div>",
                                            f'<br><span class="mobile-hide append-str">{text}</span></div>\n        </div>')

                self.assertEqual(read(template)["weeks"], [1, 3, 5])
                rooms = "（乙）（7-8,邯郸校区 教室A）<br>（丙）（10,邯郸校区 教室B（机房））"
                row = read(extra(rooms))
                self.assertEqual(row["weeks"], [1, 3, 5, 7, 8, 10])
                self.assertEqual([d["week"] for d in row["dates"]], row["weeks"])
                self.assertEqual(row["campus"], "邯郸")
                self.assertIn("教室B", row["detail"])
                mixed = read(extra(rooms.replace("邯郸", "江湾")))
                self.assertEqual(mixed["weeks"], row["weeks"])
                self.assertIsNone(mixed["campus"])
                self.assertIsNone(mixed["start_time"])
                incomplete = read(extra(rooms + "<br>（丁）（11-12, 未说明地点）"))
                self.assertEqual(incomplete["week_status"], "ambiguous")
                self.assertEqual(incomplete["time_status"], "unknown")
                self.assertIsNone(incomplete["campus"])
                self.assertIsNone(incomplete["start_time"])
                self.assertIsNone(incomplete["end_time"])
                for invalid in (
                    template + template, template + '<div hidden>第2周停课</div>',
                    template.replace("教师", "<span>甲（7-9,邯郸校区 另间）</span>教师"),
                    template.replace("1-6(单),", "<b>1-6(单),</b>"),
                    template.replace("（<span", "其他（<span"),
                    template.replace("1-6(单),", "1-6,").replace("邯郸校区", "课程编号"),
                    template.replace("教室 12-13", "教室（7-8,江湾校区 教室）"),
                    template.replace("教室 12-13", "教室，7-8,江湾校区 教室"),
                    template.replace("</div>\n        </div>", "</div>（乙）（7-9,江湾校区 教室）</div>"),
                    template.replace("tdHtml", "other").replace("1-6(单),", "1-6周,"),
                    extra(rooms + "未确认"), extra(rooms + "<br>第 4 周停课"),
                    extra(rooms.replace("<br>", "未确认")), extra(rooms + "（试验）（99,江湾校区 教室）"),
                    extra(rooms + "<br>（丁）（11-12, 未说明地点）"),
                    extra(rooms + "<br>（乙）（9-16,地点不明）"), extra(rooms.replace("<br>", "<em></em>")),
                ):
                    with self.subTest(markup=invalid):
                        self.assertEqual(read(invalid)["dates"], [])
            finally:
                browser.close()

    def test_separate_fields_and_week_column_in_an_offline_document(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True)
            page = browser.new_page(accept_downloads=False)
            page.route("**/*", lambda route: route.abort())
            try:
                page.set_content("""
                <table class="exam-table"><tbody>
                  <tr class="exam-row finished hide" data-finished="true">
                    <td data-label="课程信息："><div><span>试验课程</span>
                      <span>ABC001.01</span><span>（闭卷）</span><span class="tag-span">期末</span>
                    </div></td><td><div class="time">2027-01-01 09:00-11:00</div></td>
                    <td><span id="seat-12">虚构教室</span></td><td></td>
                  </tr>
                  <tr class="exam-row unfinished" data-semester-id="test">
                    <td data-label="课程信息"><div><span>另一门课程</span>
                      <span>ABC002.01</span><span>(论文)</span><span class="tag-span">期末</span>
                    </div></td><td>2027-01-01 12:30</td><td></td><td></td>
                  </tr>
                  <tr class="exam-row unfinished"><td>旧格式（考试）</td><td>待定</td><td></td><td></td></tr>
                </tbody></table>
                <select id="allSemesters"><option value="A" selected>2026-2027-1</option></select>
                <select id="weeks"><option value="1">第一周</option></select>
                <table class="courseTable">
                  <tr><td class="dayPartUnit">1</td><td class="1 td-content">
                    <div class="td-html"><div class="course-name">合成课</div>
                      <div><span class="mobile-hide">合成教师</span>（<span class="mobile-hide">2-4,7,</span>邯郸校区 教室 12-13）</div>
                    </div>
                  </td><td class="2 td-content">
                    <div class="td-html"><div class="course-name">合成课</div>
                      <div><span class="mobile-hide">教师</span>(<span class="mobile-hide">1-2,</span>江湾校区 教室 A)
                        <span class="mobile-hide append-str">另一安排待定</span></div>
                    </div>
                  </td><td class="3 td-content">
                    <div class="td-html"><div class="course-name">教室 3-7</div>
                      <div><span class="mobile-hide">教师</span>(<span class="mobile-hide">1-2,</span>其他字段)</div>
                    </div>
                  </td><td class="4 td-content">旧样式 1-3周 邯郸校区</td></tr>
                </table>
                """)
                value = checked("list_exams", ac.extract(page, "list_exams"))
                first, paper, legacy = value["exams"]
                self.assertEqual((first["section"], first["kind"], first["assessment_stage"]),
                                 ("ABC001.01", "exam", "期末"))
                self.assertEqual(first["end_at"], "2027-01-01T11:00:00+08:00")
                self.assertIsNone(first["source_id"])
                self.assertEqual(paper["identity_status"], "composite")
                self.assertEqual(legacy["kind"], "exam")
                self.assertEqual((len(value["events"]), len(value["deadlines"])), (0, 1))
                table = checked("get_weekly_schedule", ac.extract(page, "get_weekly_schedule"))
                self.assertEqual(table["available_terms"], ["2026-2027-1"])
                self.assertEqual([s["weeks"] for s in table["slots"]], [[2, 3, 4, 7], None, None, [1, 2, 3]])
                self.assertEqual(len(table["slots"][0]["dates"]), 4)
                for method, stage in (("闭卷", "期末"), ("期中考试", "期末"), ("考试", "待定")):
                    page.set_content(f"""
                    <table class="exam-table"><tr class="exam-row unfinished" data-semester-id="fall"
                      data-exam-type="{method}"><td data-label="课程信息"><div><span>课程</span>
                      <span>DEMO.01</span><span>(开卷)</span><span class="tag-span">{stage}</span>
                    </div></td><td>2027-01-01 11:00-12:00</td><td></td><td></td></tr></table>""")
                    self.assertEqual(ac.extract(page, "list_exams")["events"], [])
                for message in ("第 2 周除外", "第 3 周不上课", "另第 7 周上课"):
                    page.set_content(f"""
                    <select id="allSemesters"><option value="A" selected>2026-2027-1</option></select>
                    <table class="courseTable"><tr><td class="dayPartUnit">1</td><td class="1 td-content">
                      <div class="td-html"><div class="course-name">合成课</div>
                        <div><span class="mobile-hide">教师</span>（<span class="mobile-hide">1-6,</span>邯郸校区 教室）</div>
                        <div>{message}</div>
                      </div>
                    </td></tr></table>""")
                    row, = ac.extract(page, "get_weekly_schedule")["slots"]
                    self.assertEqual(row["dates"], [])
                    self.assertEqual(row["week_status"], "ambiguous")
            finally:
                browser.close()
