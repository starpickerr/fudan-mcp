"""Read the signed-in student's Fudan teaching portal. No arbitrary URLs or student IDs."""
from collections import Counter
from decimal import Decimal
import re
from threading import Lock
import hmac
import secrets
from urllib.parse import urlsplit

from elearning_mcp.errors import LoginRequired, SyncCancelled, SyncError
from elearning_mcp.store import DEFAULTS

PORTAL = "https://fdjwgl.fudan.edu.cn"
SSO = "https://id.fudan.edu.cn"
PAGES = {
    "list_exams": ("/student/for-std/exam-arrange", ".exam-table tr:visible"),
    "get_weekly_schedule": ("/student/for-std/course-table", ".courseTable .td-content:not(:empty)"),
    "get_pnp_status": ("/student/for-std/pnp-apply-list", ".subGradeTable tbody tr td:nth-child(9)"),
    "get_degree_progress": ("/student/for-std/program-completion-preview", ".std-plan-audit-result-table tr"),
    "get_academic_ranking": ("/student/for-std/grade/my-gpa", ".data-table tbody tr"),
    "get_transcript": ("/student/for-std/grade/sheet", ".student-grade-table:visible tr:nth-child(2), .student-grade-table:visible tbody tr"),
    "list_enrollments": ("/student/for-std/course-table", "table.table-two-bisection tr:nth-child(2), table.table-two-bisection tbody tr"),
}


def require(condition):
    if not condition:
        raise SyncError("教务页面数据不完整", code="academic_layout")


def number(value, maximum=None):
    require(isinstance(value, str) and re.fullmatch(r"\d{1,4}(?:\.\d{1,6})?", value))
    result = Decimal(value)
    require(maximum is None or result <= maximum)
    return result


def ranking(stats, count, pairs):
    """Require a complete distribution. Never return the individual ranking list."""
    match = re.fullmatch(r"共\s*(\d+)\s*人", count)
    require(match and len(pairs) == int(match[1]) and 0 < len(pairs) <= 5000)
    gpa = number(stats.get("平均绩点"), 4)
    credits = number(stats.get("总学分"))
    rank = stats.get("专业排名", "")
    require(rank.isdecimal())
    groups = Counter()
    for pos, points in pairs:
        require(pos.isdecimal() and 1 <= int(pos) <= len(pairs))
        groups[int(pos), number(points, 4)] += 1
    require((int(rank), gpa) in groups)
    nearby = []
    higher = 0
    for (pos, points), n in sorted(groups.items()):
        require(pos == higher + 1)
        if pos <= int(rank) + 10 and pos + n > int(rank) - 10:
            nearby.append({"rank": pos, "gpa": float(points), "count": n})
        higher += n
    tied = groups[int(rank), gpa]
    return {"source": "我的绩点实时查询", "gpa": float(gpa), "credits": float(credits),
            "rank": int(rank), "total": len(pairs), "tied_including_self": tied,
            "last_tied_position": int(rank) + tied - 1, "nearby_groups": nearby}


def transcript(summary, tables):
    require(len(summary) >= 6 and summary[:6:2] == ["门数：", "总学分：", "平均绩点："])
    rows = []
    credits = weighted = Decimal(0)
    for term, header, records in tables:
        require(term and header == ["课程代码", "课程序号", "课程名称", "学分", "培养方案课程模块", "成绩", "绩点"])
        for row in records:
            require(len(row) == 7)
            code, section, name, units, module, grade, points = row
            units = number(units)
            value = None if points in ("", "--", "—", "-") else number(points, 4)
            if value is not None:
                credits += units
                weighted += units * value
            rows.append({"term": term, "code": code, "section": section, "name": name, "credits": float(units),
                         "module": module, "grade": grade, "points": float(value) if value is not None else None})
    require(rows and str(len(rows)) == summary[1])
    return {"source": "学生成绩单", "official_credits": float(number(summary[3])),
            "official_gpa": float(number(summary[5], 4)), "graded_credits": float(credits),
            "weighted_points": float(weighted), "courses": rows}


def enrollments(term, header, rows):
    require(term and header[:4] == ["序号", "课程序号", "课程名称", "学分"] and rows)
    courses = []
    total = Decimal(0)
    for row in rows:
        require(len(row) == len(header) and row[0].isdecimal() and row[1] and row[2])
        units = number(row[3])
        total += units
        course = {"section": row[1], "name": row[2], "credits": float(units)}
        fields = {"教师": "teachers", "选课状态": "status", "考试时间/论文提交截止时间": "assessment_time",
                  "考试方式": "assessment_type", "是否含A+成绩": "offers_a_plus"}
        for label, value in zip(header[4:], row[4:]):
            key = fields.get("".join(label.split()))
            if key:
                course[key] = value or None
        courses.append(course)
    return {"source": "我的课表", "term": term, "credits": float(total), "courses": courses}


def exams(records):
    result = []
    for status, cells in records:
        require(status in ("finished", "unfinished") and len(cells) == 4 and cells[0])
        result.append(dict(zip(("course_and_type", "time", "location", "instructions"), cells),
                           status=status))
    return {"source": "考试信息", "timezone": "Asia/Shanghai", "exams": result}


def timetable(term, entries):
    require(term and entries)
    slots = []
    for weekday, start, length, detail in entries:
        require(weekday in range(1, 8) and start in range(1, 31) and 1 <= length <= 30 and detail)
        slots.append({"weekday": weekday, "first_period": start,
                      "last_period": start + length - 1, "detail": detail})
    return {"source": "我的课表", "term": term, "slots": sorted(slots, key=lambda r: (r["weekday"], r["first_period"]))}


def pnp_status(term, header, rows):
    require(term and header == ["课程代码", "课程名称", "学分", "是否可以选择P/NP", "是否选择P/NP"] and rows)
    result = []
    for code, name, units, eligible, selected in rows:
        require(selected in ("已选择", "未选择") and eligible in ("可以选择", "不可以选择"))
        result.append({"code": code, "name": name, "credits": float(number(units)),
                       "eligibility_label": eligible, "selected": selected == "已选择"})
    return {"term": term, "source": "P/NP选择", "courses": result}


def degree_progress(groups):
    require(groups and "整体修读情况" in groups[0][0])
    return {"source": "培养方案完成情况", "groups": [
        {"module": name, "required": float(number(req)) if req else None,
         "completed": float(number(done)) if done else None, "status": status}
        for name, req, done, status in groups]}


def extract(page, tool):
    if tool == "list_exams":
        records = page.locator(".exam-table tr.exam-row").evaluate_all("""rs => rs.map(r => [
            ['finished','unfinished'].find(s => r.classList.contains(s)),
            Array.from(r.cells,c => c.textContent.trim().replace(/\\s+/g,' '))])""")
        require(records or page.locator(".exam-table .tr-empty:visible").count())
        return exams(records)
    if tool == "get_pnp_status":
        term = page.locator("#semester").evaluate("s => s.selectedOptions[0].text.trim()")
        rows = page.locator(".subGradeTable").evaluate(
            "t => Array.from(t.rows, r => [1,2,4,7,8].map(i => r.cells[i].innerText.trim()))")
        return pnp_status(term, rows[0], rows[1:])
    if tool == "get_degree_progress":
        groups = page.locator(".std-plan-audit-result-table").evaluate("""t => Array.from(t.rows)
            .filter(r => r.cells.length === 7).map(r => [0,1,2,4].map(i => r.cells[i].textContent.trim()))""")
        return degree_progress(groups)
    if tool == "get_academic_ranking":
        stats = dict(page.locator(".profile-stats .stat-item").evaluate_all(
            "items => items.map(i => i.innerText.trim().split(/\\s+/))"))
        text = page.locator(".data-section .section-header").inner_text()
        match = re.search(r"共\s*(\d+)\s*人", text)
        require(match and 0 < int(match[1]) <= 5000)
        page.wait_for_function("n => document.querySelectorAll('.data-table tbody tr').length === n",
                               arg=int(match[1]))
        pairs = page.locator(".data-table tbody tr").evaluate_all(
            "rows => rows.map(r => [r.cells[0].innerText.trim(),r.cells[3].innerText.trim()])")
        return ranking(stats, match[0], pairs)
    if tool == "get_transcript":
        summary = page.locator(".statistic-grade-table:visible").first.evaluate(
            "t => Array.from(t.rows[0].cells, c => c.innerText.trim())")
        tables = page.locator(".student-grade-table:visible").evaluate_all("""ts => ts.map(t => {
            const rows = Array.from(t.rows, r => Array.from(r.cells, c => c.innerText.trim()));
            return [t.previousElementSibling.querySelector('h3.semesterName').innerText.trim(), rows[0], rows.slice(1)];
        })""")
        return transcript(summary, tables)
    term = page.locator("#allSemesters").evaluate("s => s.selectedOptions[0].text.trim()")
    if tool == "get_weekly_schedule":
        entries = page.locator("table.courseTable").evaluate("""t => Array.from(t.rows).flatMap(r =>
            Array.from(r.querySelectorAll('td.td-content')).filter(c => c.innerText.trim()).map(c =>
                [Number([...c.classList].find(x => /^[1-7]$/.test(x))),
                 Number(r.querySelector('.dayPartUnit').innerText), c.rowSpan, c.innerText.trim()]))""")
        return timetable(term, entries)
    require(tool == "list_enrollments")
    rows = page.locator("table.table-two-bisection").evaluate(
        "t => Array.from(t.rows, r => Array.from(r.cells).map(c => c.innerText.trim()))")
    return enrollments(term, rows[0], rows[1:])


def _credentials(store):
    cfg = store.load_settings()
    if store.cli_env is not None and not (cfg.get("cli_account") or cfg.get("session_id")):
        raise LoginRequired("请重新绑定 CLI 账号")
    if not (cfg.get("enabled") and cfg.get("base_url") == DEFAULTS["base_url"]
            and cfg.get("username") and (cfg.get("password") or cfg.get("session_id"))):
        raise LoginRequired("需先绑定复旦账号")
    return cfg


def _check_cancel(event):
    if event and event.is_set():
        raise SyncCancelled("教务查询已取消")


def submit_login(page, login, cancel=None):
    page.locator("#login-username").wait_for()
    page.wait_for_load_state("load")
    if not page.url.startswith(SSO + "/"):
        raise LoginRequired("未进入复旦统一认证")
    _check_cancel(cancel)
    page.locator("#login-username").fill(login[0])
    if not page.url.startswith(SSO + "/"):
        raise LoginRequired("复旦登录页已变化")
    page.locator("#login-password").fill(login[1])
    _check_cancel(cancel)
    if not page.url.startswith(SSO + "/"):
        raise LoginRequired("复旦登录页已变化")
    page.get_by_role("button", name=re.compile(r"^\s*(登录|Sign in|Log in|Login)\s*$", re.I)).click()


def _read(page, login, tool, cancel):
    path, selector = PAGES[tool]
    page.set_default_timeout(12000)
    page.goto(PORTAL + path, wait_until="domcontentloaded")
    if not page.url.startswith(PORTAL + "/"):
        if not login[1]:
            raise LoginRequired("教务登录已过期。")
        submit_login(page, login, cancel)
        page.wait_for_url(PORTAL + "/**", wait_until="domcontentloaded", timeout=18000)
        _check_cancel(cancel)
        # The SSO landing page is normally /student/home. Only follow the student's own menu path.
        page.goto(PORTAL + path, wait_until="domcontentloaded")
    page.locator(selector).first.wait_for(state="attached")
    _check_cancel(cancel)
    require(page.url.startswith(PORTAL + "/") and
            (urlsplit(page.url).path + "/").startswith(path + "/"))
    return extract(page, tool)


class AcademicSession:
    """A single MCP connection may reuse only its own in-memory portal cookies."""
    def __init__(self):
        self.lock = Lock()
        self.key = secrets.token_bytes(32)
        self.owner = None
        self.cookies = []

    def clear(self):
        self.owner = None
        self.cookies = []


def query(store, tool, cancel=None, session=None):
    from playwright.sync_api import Error, TimeoutError, sync_playwright

    session = session or AcademicSession()
    with session.lock:
        _check_cancel(cancel)
        try:
            cfg = _credentials(store)
            login = cfg["username"], cfg["password"]
        except Exception:
            session.clear()
            raise
        # No second retained copy of a CLI password. A rotation also invalidates the session.
        identity = login[0], cfg.get("session_id"), hmac.digest(session.key, login[1].encode(), "sha256")
        if session.owner != identity:
            session.clear()
        options = {"headless": True, "chromium_sandbox": True}
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(**options)
                try:
                    page = browser.new_page(accept_downloads=False)
                    saved = session.cookies
                    if cfg.get("session_id"):
                        saved = store.load_session(cfg).get("academic", [])
                    if saved:
                        page.context.add_cookies(saved)
                    result = _read(page, login, tool, cancel)
                    cookies = [c for c in page.context.cookies([PORTAL + "/student/"])
                               if c["domain"] == urlsplit(PORTAL).hostname]
                finally:
                    browser.close()
        except TimeoutError:
            session.clear()
            raise SyncError("教务登录或加载超时", code="academic_timeout") from None
        except Error:
            session.clear()
            raise SyncError("教务页面不可用", code="academic_unavailable") from None
        session.clear()
        _check_cancel(cancel)
        current = _credentials(store)
        if (current["username"], current["password"]) != login or current.get("session_id") != cfg.get("session_id"):
            raise PermissionError("账号已变化")
        if cfg.get("session_id"):
            store.save_session(cfg, {"academic": cookies})
        else:
            session.owner, session.cookies = identity, cookies
        return result
