"""Offline MCP contracts. Neither a browser nor a live Canvas session is used."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = {
    "get_settings", "get_cursors", "list_courses", "fetch", "fetch_source", "list_files",
    "save_settings", "delete_settings", "save_file_sync_settings", "test_connection", "set_cursors",
    "drain_audit_events", "sync_files", "download_file", "get_assignment", "submit_assignment", "read_file",
}
COURSE_READS = {"list_assignments", "list_my_submissions", "list_discussions"}
EXTENDED = ORIGINAL | COURSE_READS | {"list_conversations"}
ACADEMIC = {
    "list_exams", "get_weekly_schedule", "get_pnp_status", "get_degree_progress",
    "get_academic_ranking", "get_transcript", "list_enrollments", "get_academic_calendar", "get_class_periods",
}
MANAGED = (EXTENDED - {"delete_settings"}) | ACADEMIC | {"open_account_settings"}
DSH = {"list_courses", "fetch", "list_files", "read_file", "download_file", "get_assignment",
       "submit_assignment"} | COURSE_READS
WRITES = {"save_settings", "delete_settings", "save_file_sync_settings", "test_connection", "set_cursors",
          "drain_audit_events", "sync_files", "download_file", "submit_assignment", "open_account_settings"}

SYNTHETIC_SCHOOL = """
from unittest.mock import patch
from elearning_mcp.models import FetchResult, FetchedItem
from fudan_mcp.server import cli
from tests.test_assignment_transfers import Canvas
from tests.test_course_readings import Fixture, COURSE, INBOX, DATE

class School(Canvas):
    def __init__(self):
        super().__init__()
        self.file["filename"] = "lesson.txt"
        self.fixture = Fixture()
        self.fixture.routes.update({
            COURSE + "/files": [self.file, {"id": 11, "filename": "other.pdf"}],
            COURSE + "/assignments": [{"course_id": 42, "id": i, "name": "作业"} for i in (1, 2)],
            COURSE + "/students/submissions": [{"assignment_id": 1, "user_id": 7, "attempt": 1,
                "submitted_at": DATE, "assignment": {"course_id": 42, "id": 1, "name": "作业"}}],
            COURSE + "/discussion_topics": [{"id": 3, "title": "讨论", "posted_at": DATE}],
            INBOX: [{"id": 4, "subject": "通知", "workflow_state": "unread", "participants": [{"id": 7}]}],
        })

    def get(self, path, params=None):
        if path in (COURSE + "/files/10", COURSE + "/assignments/20"):
            return super().get(path, params)
        return self.fixture.get(path, params)

    def list(self, path, params=None):
        return self.fixture.get(path, params)[0]

def fetch(source, *args, **kwargs):
    row = FetchedItem("elearning", "entry-1", account_id=source.account_id, occurred_at=DATE,
                      payload={"course_id": "42", "course_name": "课程 A", "resource_type": "assignment",
                               "availability": "无截止日期", "due_at": None, "submission_status": None})
    return FetchResult([row], cursors={"last": "1"})

with patch("elearning_mcp.service.ensure_login", return_value=School()), patch("elearning_mcp.source.ElearningSource.fetch", fetch):
    cli()
"""


@asynccontextmanager
async def session(*flags, bootstrap=None):
    with TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        args = ["-B", "-c", bootstrap] if bootstrap else ["-B", "-m", "fudan_mcp"]
        env = {"HOME": tmp, "CODEX_HOME": str(home / "codex"), "PYTHONDONTWRITEBYTECODE": "1"}
        if "--dsh-credentials" in flags:
            env["ALCOR_ELEARNING_CREDENTIAL"] = json.dumps({"username": "synthetic", "password": "fixture-secret"})
        if "--cli-env" in flags:
            credentials = home / "synthetic-account"
            credentials.write_text("ELEARNING_USERNAME=synthetic\nELEARNING_PASSWORD=fixture-secret\n")
            flags = [*flags, str(credentials)]
        params = StdioServerParameters(command=sys.executable, cwd=str(ROOT), env=env,
                                       args=[*args, "--data-dir", str(home / "state"), *flags])
        async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            yield client, {tool.name: tool for tool in tools}, home


async def value(client, name, **args):
    # ClientSession validates structuredContent with the advertised outputSchema.
    result = await client.call_tool(name, args)
    if result.isError:
        raise AssertionError((name, result.content))
    (message,) = result.content
    if message.type != "text" or json.loads(message.text) != result.structuredContent:
        raise AssertionError(f"{name} lost its legacy JSON text response")
    return result.structuredContent["value"]


class ToolProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_upstream_output_is_a_safe_error_not_an_sdk_exception_or_write_replay(self):
        bootstrap = """
from pathlib import Path
from unittest.mock import patch
from elearning_mcp.service import ElearningService
from fudan_mcp.server import cli
def courses(self, catalog=False):
    return [{"id": "42", "name": ["private-fixture"]}]
def save(self, payload):
    with (self.store.root.parent / "attempts").open("a") as attempts:
        attempts.write("1")
    return {"account_id": "private-fixture"}
with patch.object(ElearningService, "list_courses", courses), patch.object(ElearningService, "save_settings", save):
    cli()
"""
        async with session(bootstrap=bootstrap) as (client, _, home):
            for name, params, code in (("list_courses", {}, "invalid_result"),
                                       ("save_settings", {"payload": {}}, "write_unknown")):
                result = await client.call_tool(name, params)
                self.assertTrue(result.isError)
                self.assertIsNone(result.structuredContent)
                self.assertNotIn("private-fixture", result.model_dump_json())
                self.assertEqual(json.loads(result.content[0].text)["error_code"], code)
            self.assertEqual((home / "attempts").read_text(), "1")

    async def test_all_academic_outputs_from_parsed_records(self):
        bootstrap = """
from fudan_mcp import academics as ac
from fudan_mcp.server import cli
from unittest.mock import patch
original = ac.query
def read(store, name, cancel, session, **params):
    term = params.get("term", "2026-2027-1")
    if name in ac.PUBLIC:
        return original(store, name, cancel, session, **params)
    if name == "get_weekly_schedule":
        return ac.timetable(term, [[1, 1, 2, "合成课程"]])
    if name == "list_enrollments":
        return ac.enrollments(term, ["序号", "课程序号", "课程名称", "学分"], [["1", "DEMO", "示例", "0.5"]])
    if name == "list_exams":
        return ac.exams([["unfinished", ["示例（论文）", "时间待定", "-", "说明"]]])
    if name == "get_transcript":
        summary = ["门数：", "2", "总学分：", "2", "平均绩点：", "3.5"]
        header = "课程代码 课程序号 课程名称 学分 培养方案课程模块 成绩 绩点".split()
        rows = [["A", "", "实践", "1", "", "P", "--"], ["B", "", "案例", "1", "", "B+", "3.5"]]
        return ac.transcript(summary, [(term, header, rows)])
    if name == "get_academic_ranking":
        stats = {"平均绩点": "3.5", "总学分": "2", "专业排名": "1"}
        result = ac.ranking(stats, "共 1 人", [("1", "3.5")])
        with patch("playwright.sync_api.sync_playwright"), patch.object(ac, "_read", return_value=result), \
             patch.object(ac, "_credentials", return_value={"username": "fixture", "password": "fixture"}):
            return original(store, name, cancel, session, **params)
    if name == "get_degree_progress":
        return ac.degree_progress([["整体修读情况", "100", "2", "否"], ["选修", "", "", ""]])
    if name == "get_pnp_status":
        header = ["课程代码", "课程名称", "学分", "是否可以选择P/NP", "是否选择P/NP"]
        return ac.pnp_status(term, header, [["TEST", "示例", "1", "可以选择", "未选择"]])
    raise AssertionError(name)
with patch("fudan_mcp.academics.query", read):
    cli()
"""
        async with session("--academic", "--local-account", "--read-only", bootstrap=bootstrap) as (client, _, _home):
            term = "2026-2027-1"
            inputs = {
                "get_academic_calendar": {"term": term, "week": 1, "weekday": 1},
                "get_class_periods": {"term": term, "campus": "邯郸", "period": 1},
                "list_enrollments": {"term": term}, "get_weekly_schedule": {"term": term},
            }
            results = {name: await value(client, name, **inputs.get(name, {})) for name in sorted(ACADEMIC)}
            ranking = results["get_academic_ranking"]
            self.assertTrue(ranking["distribution_complete"])
            self.assertEqual(ranking["groups"], ranking["nearby_groups"])
            self.assertNotIn("simulation", ranking)
            simulated = await value(client, "get_academic_ranking", target_gpa=3.90)
            self.assertEqual(simulated["simulation"]["rank"], 1)
            for bad in ({"student_id": "other"}, {"target_gpa": 4.01}, {"target_gpa": "3.90"}):
                self.assertTrue((await client.call_tool("get_academic_ranking", bad)).isError)
            self.assertEqual(results["get_weekly_schedule"]["term"], term)
            self.assertIsNone(results["get_transcript"]["courses"][0]["points"])
            self.assertIsNone(results["get_degree_progress"]["groups"][1]["required"])
            self.assertEqual(results["list_exams"]["deadlines"], [])
            self.assertEqual(results["list_exams"]["events"], [])
            self.assertEqual(len(results["list_exams"]["exams"]), 1)
            for name, params in (("get_class_periods", {"term": term}), ("get_academic_calendar", {}),
                                 ("get_weekly_schedule", {"student_id": "forbidden"})):
                self.assertTrue((await client.call_tool(name, params)).isError)

    async def test_synthetic_self_history_and_restriction_keep_both_response_formats(self):
        bootstrap = """
from unittest.mock import patch
from tests.test_course_readings import Fixture, COURSE, DATE
from fudan_mcp.server import cli
client = Fixture()
task = dict(id=5, course_id=42, name='可见作业')
mine = dict(assignment_id=5, user_id=7, attempt=1, submitted_at=DATE)
client.routes[COURSE+'/assignments'] = [dict(task, submission=mine)]
client.routes[COURSE+'/students/submissions'] = [
    dict(mine, assignment_visible=False, assignment=dict(task, name='HIDDEN'))]
client.routes[COURSE+'/assignments/5/submissions/self'] = iter([
    dict(mine, assignment_visible=True, submission_history=[mine]),
    dict(mine, assignment_visible=False, attachments=[dict(filename='HIDDEN')])]).__next__
with patch('elearning_mcp.service.ensure_login', return_value=client):
    cli()
"""
        async with session("--academic", "--read-only", "--cli-env", bootstrap=bootstrap) as (client, _, _):
            visible = await value(client, "list_my_submissions", course_ids=["42"])
            self.assertEqual(visible["status"], "completed")
            self.assertEqual(visible["rows"][0]["title"], "可见作业")
            restricted = await value(client, "list_my_submissions", course_ids=["42"], assignment_id="5")
            self.assertEqual((restricted["status"], restricted["rows"]), ("partial", []))
            self.assertIn("关联作业当前不可见", restricted["errors"][0])
            self.assertNotIn("HIDDEN", str((visible, restricted)))

    async def test_read_pages_and_transfers_over_stdio_with_synthetic_canvas(self):
        async with session(bootstrap=SYNTHETIC_SCHOOL) as (client, tools, home):
            payload = {"username": "synthetic", "password": "fixture-secret", "courses": ["42"],
                       "file_sync_root": str(home), "enabled": True}
            settings = await value(client, "save_settings", payload=payload)
            courses = await value(client, "test_connection", payload=payload)
            self.assertEqual(await value(client, "list_courses"), courses)
            first = await value(client, "list_assignments", limit=1)
            self.assertIsNone(first["rows"][0]["completed"])
            self.assertIsNone(first["rows"][0]["due_at"])
            self.assertEqual(first["next_offset"], 1)
            last = await value(client, "list_assignments", limit=1, offset=first["next_offset"])
            self.assertIsNone(last["next_offset"])
            self.assertNotEqual(first["rows"][0]["id"], last["rows"][0]["id"])
            empty = await value(client, "list_assignments", query="不存在的课程")
            self.assertEqual((empty["rows"], empty["next_offset"], empty["total"]), ([], None, 0))
            validator = Draft202012Validator(tools["list_assignments"].outputSchema)
            self.assertFalse(validator.is_valid({"value": {**first, "next_offset": "2"}}))
            self.assertFalse(validator.is_valid({"value": {**first, "rows": [{"title": "缺少标识"}]}}))
            for name in ("list_my_submissions", "list_discussions", "list_conversations"):
                page = await value(client, name)
                self.assertEqual(page["account_id"], settings["account_id"])
                self.assertEqual(len(page["rows"]), 1)
            self.assertTrue((await client.call_tool("list_discussions", {"topic_id": "3"})).isError)
            self.assertTrue((await client.call_tool("list_assignments", {"limit": 51})).isError)
            self.assertTrue((await client.call_tool("list_conversations", {}, meta={"resourceScope": {
                "userId": "local-default", "resources": [{"kind": "course", "id": "42"}]}})).isError)
            overview = await value(client, "fetch", view="todo")
            self.assertIsNone(overview["window"]["start"])
            window = await value(client, "fetch", since="2026-12-19T00:00:00Z", until="2026-12-21T00:00:00Z", cursors={})
            source = await value(client, "fetch_source")
            self.assertEqual(source["items"], window["source_items"])
            self.assertEqual(source["cursors"], window["cursors"])
            self.assertEqual(await value(client, "get_cursors"), {})
            page = await value(client, "list_files", limit=1)
            self.assertEqual(page["next_offset"], 1)
            self.assertIsNone((await value(client, "list_files", offset=1))["next_offset"])
            item = await value(client, "read_file", course_id="42", file_id="10")
            self.assertIsNone(item["next_offset"])
            file = await value(client, "download_file", course_id="42", file_id="10", destination=str(home / "lesson.txt"))
            self.assertEqual(item["sha256"], file["sha256"])
            sync = await value(client, "sync_files", file_ids=["404"])
            self.assertEqual((sync["status"], sync["processed"], sync["next_offset"]), ("partial", 0, None))
            details = await value(client, "get_assignment", course_id="42", assignment_id="20")
            self.assertIsNone(details["due_at"])
            draft = home / "answer.pdf"
            draft.write_bytes(b"%PDF-fixture")
            receipt = await value(client, "submit_assignment", course_id="42", assignment_id="20",
                                  expected_attempt=0, file_paths=[str(draft)])
            self.assertIsNone(receipt["late"])
            self.assertEqual(receipt["status"], "submitted")

    async def test_text_only_legacy_client_and_hosted_core_envelopes(self):
        # Pre-structured-output clients only know the first text block.
        for hosted in (False, True):
            with TemporaryDirectory() as home:
                data = Path(home) / "state"
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-B", "-m", "elearning_mcp.server", "--data-dir", str(data),
                    *(["--hosted-connector"] if hosted else []),
                    cwd=str(ROOT), env={**{k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
                                           if k in os.environ}, "HOME": home, "CODEX_HOME": str(Path(home) / "codex")},
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                )

                async def send(**message):
                    process.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())
                    await process.stdin.drain()

                async def read():
                    return json.loads(await asyncio.wait_for(process.stdout.readline(), 10))

                try:
                    await send(id=1, method="initialize", params={
                        "protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "synthetic-legacy", "version": "1"},
                    })
                    self.assertEqual((await read())["result"]["serverInfo"]["name"], "fudan-mcp")
                    await send(method="notifications/initialized")
                    await send(id=2, method="tools/call", params={"name": "get_settings", "arguments": {}})
                    result = await read()
                    if hosted:
                        self.assertEqual(result["method"], "stella/elearning/invoke")
                        self.assertEqual(result["params"], {"requestId": 2})
                        await send(id=result["id"], result={"hosted": True, "rows": []})
                        result = await read()
                    block = result["result"]
                    legacy = json.loads(block["content"][0]["text"])
                    self.assertEqual(legacy, block["structuredContent"])
                    if hosted:
                        self.assertEqual(legacy, {"hosted": True, "rows": []})
                        await send(id=3, method="tools/call", params={"name": "set_cursors", "arguments": {"cursors": {}}})
                        self.assertTrue((await read())["result"]["isError"])
                        self.assertFalse(data.exists())
                    else:
                        self.assertFalse(legacy["value"]["configured"])
                finally:
                    process.stdin.close()
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except asyncio.TimeoutError:
                        process.terminate()
                        await process.wait()

    async def test_registration_matches_identity_and_result_envelope(self):
        for flags, expected in [
            ([], EXTENDED), (["--hosted-connector"], ORIGINAL),
            (["--dsh-credentials"], DSH), (["--dsh-credentials", "--academic"], DSH | ACADEMIC),
            (["--academic", "--local-account"], MANAGED), (["--academic", "--cli-env"], MANAGED),
        ]:
            with self.subTest(flags=flags):
                async with session(*flags) as (client, tools, _):
                    self.assertEqual(set(tools), expected)
                    for name, tool in tools.items():
                        self.assertIs(tool.annotations.readOnlyHint, name not in WRITES)
                        self.assertIsNotNone(tool.outputSchema, name)
                        self.assertEqual(tool.outputSchema["type"], "object")
                        self.assertNotIn("fixture-secret", tool.model_dump_json())
                        Draft202012Validator.check_schema(tool.inputSchema)
                        Draft202012Validator.check_schema(tool.outputSchema)
                        if "--hosted-connector" not in flags:
                            self.assertEqual(tool.outputSchema["required"], ["value"])
                            self.assertIn("value", tool.outputSchema["properties"])
                    if "get_settings" in tools and "--hosted-connector" not in flags:
                        settings = await value(client, "get_settings")
                        self.assertEqual("session_saved" in settings, expected == MANAGED)
                        self.assertNotIn("fixture-secret", json.dumps(settings))

    async def test_read_only_denies_every_unlisted_write_at_dispatch(self):
        for flags, expected in [
            ([], EXTENDED), (["--academic", "--local-account"], MANAGED),
            (["--dsh-credentials", "--academic"], DSH | ACADEMIC),
            (["--hosted-connector"], ORIGINAL),
        ]:
            with self.subTest(flags=flags):
                async with session("--read-only", *flags) as (client, tools, _):
                    self.assertEqual(set(tools), expected - WRITES)
                    self.assertTrue(all(tool.annotations.readOnlyHint for tool in tools.values()))
                    for name in sorted(WRITES):
                        result = await client.call_tool(name, {})
                        self.assertTrue(result.isError, name)
                        self.assertIsNone(result.structuredContent)
                        self.assertIn("Unknown tool", result.content[0].text)

    async def test_public_settings_cursors_and_audit_use_actual_store_results(self):
        async with session() as (client, tools, home):
            payload = {"username": "synthetic", "password": "fixture-secret", "courses": ["42"], "enabled": True}
            settings = await value(client, "save_settings", payload=payload)
            self.assertTrue(settings["password_set"])
            self.assertEqual(await value(client, "get_settings"), settings)
            self.assertEqual(await value(client, "get_cursors"), {})
            self.assertEqual(await value(client, "set_cursors", cursors={"last": "2"}), {"last": "2"})
            self.assertEqual(await value(client, "get_cursors"), {"last": "2"})
            folder = await value(client, "save_file_sync_settings", root=str(home))
            self.assertEqual(folder["file_sync_root"], str(home))
            audit = await value(client, "drain_audit_events")
            self.assertEqual([event["operation"] for event in audit], ["configure"])
            self.assertEqual(await value(client, "drain_audit_events"), [])
            self.assertFalse((await value(client, "delete_settings"))["configured"])
            self.assertFalse(Draft202012Validator(tools["get_settings"].outputSchema).is_valid({"value": {}}))
            self.assertFalse(Draft202012Validator(tools["get_cursors"].outputSchema).is_valid({"value": {"last": 3}}))

    async def test_local_account_previous_client_and_failure_shape(self):
        bootstrap = """
import asyncio
from unittest.mock import patch
from fudan_mcp.server import cli
async def open_page(store, ready):
    ready.set_result(True)
    await asyncio.Event().wait()
with patch('fudan_mcp.portal.run', open_page):
    cli()
"""
        async with session("--academic", "--local-account", bootstrap=bootstrap) as (client, _, home):
            self.assertIn("打开", await value(client, "open_account_settings"))
            self.assertIn("已打开", await value(client, "open_account_settings"))
            result = await client.call_tool("list_courses", {})
            self.assertTrue(result.isError)
            self.assertIsNone(result.structuredContent)
            self.assertEqual(json.loads(result.content[0].text)["error_code"], "login_required")
            self.assertNotIn(str(home), result.model_dump_json())
