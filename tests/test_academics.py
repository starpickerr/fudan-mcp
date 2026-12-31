import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fudan_mcp import academics as ac
from elearning_mcp.errors import SyncError
from fudan_mcp.server import create_server

ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = {"username": "synthetic-user", "password": "test-only-value"}


class AcademicData(unittest.TestCase):
    stats = {"平均绩点": "3.81", "总学分": "92.5", "专业排名": "2"}

    def test_ties_are_rank_groups_not_rounded_gp_groups(self):
        rows = [("1", "3.95"), ("2", "3.81"), ("2", "3.81"), ("4", "3.81")]
        result = ac.ranking(self.stats, "共 4 人", rows)
        self.assertEqual(result["tied_including_self"], 2)
        self.assertEqual(result["last_tied_position"], 3)
        self.assertEqual(len(result["nearby_groups"]), 3)
        self.assertTrue(result["distribution_complete"])
        self.assertEqual(result["groups"], result["nearby_groups"])
        self.assertEqual(ac.simulate_ranking(result, 3.81), {"target_gpa": 3.81, "rank": 2,
                                                            "higher_count": 1, "equal_count": 3})
        for bad in (rows[:3] + [("3", "3.77")], rows[:3] + [("4", "NaN")],
                    rows[:3] + [("4", "3.90")], rows + [("5", "3.5")], [("2", "3.7")]):
            with self.assertRaises(SyncError):
                ac.ranking(self.stats, "共 4 人", bad)

    def test_full_distribution_and_displayed_gpa_simulation(self):
        rows = [("1", "3.97"), ("2", "3.90"), ("2", "3.900")] + [("4", "3.81")] * 11 + [("15", "0")]
        stats = {**self.stats, "专业排名": "4"}
        result = ac.ranking(stats, "共 15 人", rows[::-1])
        self.assertEqual(len(result["nearby_groups"]), 3)
        self.assertEqual(result["groups"][-1], {"rank": 15, "gpa": 0, "count": 1})
        self.assertEqual(sum(g["count"] for g in result["groups"]), 15)
        self.assertEqual(ac.simulate_ranking(result, 3.90), {"target_gpa": 3.90, "rank": 2,
                                                            "higher_count": 1, "equal_count": 2})
        for target, rank in [(4, 1), (3.91, 2), (3.89, 4), (0, 15)]:
            self.assertEqual(ac.simulate_ranking(result, target)["rank"], rank)

    def test_partial_groups_never_imply_a_complete_rank(self):
        for rows in ([], [("2", "3.81")], [("1", "4"), ("2", "3.81"), ("4", "3.6")]):
            result = ac.ranking(self.stats, "共 4 人", rows)
            self.assertFalse(result["distribution_complete"])
            self.assertEqual(result["total"], 4)
            self.assertIsNone(result["last_tied_position"])
            self.assertIsNone(result["tied_including_self"])
            self.assertIsNone(ac.simulate_ranking(result, 3.90))

    def test_invalid_target_rejected_before_login(self):
        store = Mock()
        for target in (True, None, "3.90", -1, 4.01, float("nan")):
            with self.assertRaises(ValueError):
                ac.query(store, "get_academic_ranking", target_gpa=target)
        self.assertEqual(store.mock_calls, [])

    def test_missing_points_not_zero_and_credits_not_rounded(self):
        header = "课程代码 课程序号 课程名称 学分 培养方案课程模块 成绩 绩点".split()
        rows = [["GE", "", "实践", "1", "", "P", "--"], ["CS", "", "测试", "1.5", "", "A-", "3.721"],
                ["M", "", "测试二", "1", "", "F", "0"]]
        summary = ["门数：", "3", "总学分：", "2.5", "平均绩点：", "2.23"]
        result = ac.transcript(summary, [("测试学期", header, rows)])
        self.assertEqual(result["graded_credits"], 2.5)
        self.assertEqual(result["weighted_points"], 5.5815)
        self.assertIsNone(result["courses"][0]["points"])
        self.assertEqual(result["courses"][2]["points"], 0)
        with self.assertRaises(SyncError):
            ac.transcript(summary, [("测试", header, rows[:-1])])

    def test_enrollments(self):
        header = ["序号", "课程序号", "课程名称", "学分"]
        self.assertEqual(ac.enrollments("第一学期", header, [["1", "SOFT", "测试", "0.5"]])["credits"], .5)
        with self.assertRaises(SyncError):
            ac.enrollments("第一学期", header[::-1], [])

    def test_exams_and_timetable(self):
        exams = ac.exams([["unfinished", ["课程（论文）", "2026-10-25 20:00", "-", "说明"]]])
        self.assertEqual(exams["exams"][0]["status"], "unfinished")
        self.assertEqual(ac.exams([])["exams"], [])
        with self.assertRaises(SyncError):
            ac.exams([["unknown", []]])
        week = ac.timetable("春", [[7, 2, 2, "案例课"], [1, 1, 3, "实验课"]])
        self.assertEqual(week["slots"][0]["last_period"], 3)
        with self.assertRaises(SyncError):
            ac.timetable("春", [[9, 2, 2, "案例课"]])

    def test_progress_and_pnp(self):
        groups = [["2+X方案整体修读情况", "150", "100.5", "否"], ["可选模块", "", "", ""]]
        self.assertEqual(ac.degree_progress(groups)["groups"][0]["completed"], 100.5)
        header = ["课程代码", "课程名称", "学分", "是否可以选择P/NP", "是否选择P/NP"]
        rows = [["TEST", "案例", "2", "可以选择", "未选择"]]
        self.assertFalse(ac.pnp_status("测试", header, rows)["courses"][0]["selected"])
        rows[0][-1] = "未知"
        with self.assertRaises(SyncError):
            ac.pnp_status("测试", header, rows)

    def test_session_reuse_and_password_rotation(self):
        store = Mock(cli_env=None)
        cfg = {**ac.DEFAULTS, **ACCOUNT, "enabled": True}
        store.load_settings.return_value = cfg
        session = ac.AcademicSession()
        with patch("playwright.sync_api.sync_playwright") as pw, patch.object(ac, "_read", return_value={}):
            context = pw.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value.context
            context.cookies.return_value = [{"domain": "fdjwgl.fudan.edu.cn"}, {"domain": "id.fudan.edu.cn"}]
            ac.query(store, "list_exams", session=session)
            self.assertNotIn(ACCOUNT["password"], str(session.owner))
            ac.query(store, "list_exams", session=session)
            context.add_cookies.assert_called_once_with([{"domain": "fdjwgl.fudan.edu.cn"}])
            cfg["password"] = "new"
            ac.query(store, "list_exams", session=session)
            self.assertEqual(context.add_cookies.call_count, 1)
            cfg["enabled"] = False
            with self.assertRaises(ac.LoginRequired):
                ac.query(store, "list_exams", session=session)
            self.assertFalse(session.cookies)

    def test_wrong_login_origin_never_receives_credentials(self):
        page = Mock(url="https://id.fudan.edu.cn.invalid/")
        with self.assertRaises(ac.LoginRequired):
            ac._read(page, ("student", "test"), "get_transcript", None)
        page.locator.return_value.fill.assert_not_called()

    def test_revoke_while_reading(self):
        store = Mock(cli_env=None)
        cfg = {**ac.DEFAULTS, **ACCOUNT, "enabled": True}
        store.load_settings.side_effect = [cfg, {**cfg, "enabled": False}]
        with patch("playwright.sync_api.sync_playwright"), patch.object(ac, "_read", return_value={"secret": 1}):
            with self.assertRaises(ac.LoginRequired):
                ac.query(store, "get_transcript")


class AcademicMCP(unittest.IsolatedAsyncioTestCase):
    def test_no_implicit_grant(self):
        with tempfile.TemporaryDirectory() as folder:
            for opts in ({}, {"hosted_connector": True}, {"cli_env": "unused", "legacy_dir": folder}):
                with self.assertRaises(ValueError):
                    create_server(folder, academic=True, **opts)

    async def test_dsh_and_cli_stdio(self):
        bootstrap = """
from unittest.mock import patch
from fudan_mcp.server import cli
from fudan_mcp import academics as ac
def read(store, name, cancel, session, **kwargs):
    assert store.load_settings()['username'] == 'synthetic-user'
    if name == 'get_transcript':
        raise RuntimeError('test-only-value')
    if name == 'get_academic_ranking':
        return ac.ranking({'平均绩点':'3.1','总学分':'3','专业排名':'1'}, '共 1 人', [('1','3.1')])
    if name == 'get_weekly_schedule':
        return ac.timetable(kwargs.get('term', '2026-2027-1'), [[1,1,2,'示例 1~16周 邯郸校区']])
    if name == 'list_exams':
        return ac.exams([['unfinished',['合成课程（考试）','2026-12-20 13:30-15:10','模拟教室',''],{'exam_id':'a'}]])
    if name == 'get_academic_calendar':
        return ac.academic_calendar(**kwargs)
    if name == 'get_class_periods':
        return ac.class_periods(**kwargs)
    raise AssertionError(name)
with patch('fudan_mcp.academics.query', read):
    cli()
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "cli.env"
            env.write_text("ELEARNING_USERNAME=synthetic-user\nELEARNING_PASSWORD=test-only-value\n")
            for mode in ("dsh", "cli"):
                args = ["--dsh-credentials"] if mode == "dsh" else ["--cli-env", str(env)]
                params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
                    args=["-B", "-c", bootstrap, "--data-dir", str(Path(tmp) / mode), "--academic", *args],
                    env={"ALCOR_ELEARNING_CREDENTIAL": json.dumps(ACCOUNT)} if mode == "dsh" else {})
                async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
                    self.assertEqual((await client.initialize()).serverInfo.name, "fudan-mcp")
                    tools = {t.name:t for t in (await client.list_tools()).tools}
                    self.assertIn("list_courses", tools)
                    for name in (*ac.PAGES, *ac.PUBLIC):
                        self.assertTrue(tools[name].annotations.readOnlyHint)
                        self.assertFalse(tools[name].inputSchema["additionalProperties"])
                        self.assertIn("value", tools[name].outputSchema["properties"])
                    async def read(name, **args):
                        result = await client.call_tool(name, args)
                        self.assertFalse(result.isError, name)
                        return result.structuredContent["value"]
                    self.assertEqual((await read("get_weekly_schedule"))["term"], "2026-2027-1")
                    self.assertEqual((await read("get_weekly_schedule",term="2025-2026-2"))["term"], "2025-2026-2")
                    self.assertEqual(len((await read("list_exams"))["events"]), 1)
                    days = await read("get_academic_calendar", term="2025-2026-2", week=10, weekday=2)
                    self.assertEqual(days["dates"][0]["teaching_date"], "2026-05-09")
                    times = await read("get_class_periods", term="2026-2027-1", campus="江湾", period=1)
                    self.assertEqual(times["periods"][0]["start_time"], "08:00")
                    self.assertTrue((await client.call_tool("get_academic_calendar", {"week":0})).isError)
                    self.assertTrue((await client.call_tool("get_weekly_schedule", {"term":4})).isError)
                    tool = "get_academic_ranking"
                    self.assertFalse((await client.call_tool(tool, {})).isError)
                    self.assertTrue((await client.call_tool(tool, {"student_id": "other"})).isError)
                    denied = await client.call_tool(tool, {}, meta={"resourceScope": {
                        "userId": "local-default", "resources": [{"kind": "course", "id": "123"}]}})
                    self.assertTrue(denied.isError)
                    failure = await client.call_tool("get_transcript", {})
                    self.assertTrue(failure.isError)
                    self.assertNotIn("test-only-value", str(failure))

    async def test_agent_read_only_profile_denies_unlisted_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "private.env"
            env.write_text("ELEARNING_USERNAME=demo\nELEARNING_PASSWORD=example\n")
            params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
                args=["-B", "-m", "fudan_mcp", "--cli-env", str(env), "--data-dir", tmp,
                      "--read-only", "--academic"])
            async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
                self.assertTrue(set(ac.PAGES).issubset({t.name for t in tools}))
                self.assertTrue((await client.call_tool("delete_settings", {})).isError)
                self.assertTrue((await client.call_tool("get_settings", {})).structuredContent["value"]["password_set"])
