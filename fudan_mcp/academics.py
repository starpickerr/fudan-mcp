"""Read the signed-in student's Fudan teaching portal. No arbitrary URLs or student IDs."""
from collections import Counter
from decimal import Decimal
import re
from threading import Lock
import hmac
import secrets
from urllib.parse import urlsplit

from elearning_mcp.errors import LoginRequired, SyncCancelled, SyncError
from elearning_mcp.store import DEFAULTS, account_id
from .academic_exams import normalize_exams, resolve_exam_terms
from .academic_calendar import academic_calendar, term_code
from .academic_periods import class_periods, portal_weeks, slot_times

PORTAL = "https://fdjwgl.fudan.edu.cn"
SSO = "https://id.fudan.edu.cn"
PUBLIC = ("get_academic_calendar", "get_class_periods")
PAGES = {
    "list_exams": ("/student/for-std/exam-arrange", ".exam-table tr:visible"),
    "get_weekly_schedule": ("/student/for-std/course-table",
                            ".courseTable .td-content:not(:empty):visible, .courseTable .tr-empty:visible"),
    "get_pnp_status": ("/student/for-std/pnp-apply-list", ".subGradeTable tbody tr td:nth-child(9)"),
    "get_degree_progress": ("/student/for-std/program-completion-preview", ".std-plan-audit-result-table tr"),
    "get_academic_ranking": ("/student/for-std/grade/my-gpa", ".data-section .section-header"),
    "get_transcript": ("/student/for-std/grade/sheet", ".student-grade-table:visible tr:nth-child(2), .student-grade-table:visible tbody tr"),
    "list_enrollments": ("/student/for-std/course-table",
                         "table.table-two-bisection tr:nth-child(2):visible, table.table-two-bisection tbody tr:visible"),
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
    """Keep portal ranks distinct even when the displayed GPAs coincide."""
    match = re.fullmatch(r"共\s*(\d+)\s*人", count)
    require(match and 0 < int(match[1]) <= 5000)
    total = int(match[1])
    require(len(pairs) <= total)
    gpa = number(stats.get("平均绩点"), 4)
    credits = number(stats.get("总学分"))
    rank = stats.get("专业排名", "")
    require(rank.isdecimal() and 1 <= int(rank) <= total)
    rank = int(rank)
    counts = Counter()
    for pos, points in pairs:
        require(pos.isdecimal() and 1 <= int(pos) <= total)
        counts[int(pos), number(points, 4)] += 1

    groups = []
    nearby = []
    last = 0
    previous = Decimal(4)
    for (pos, points), n in sorted(counts.items()):
        require(last < pos and pos + n - 1 <= total and points <= previous)
        last = pos + n - 1
        previous = points
        if pos <= rank <= last:
            require((pos, points) == (rank, gpa))
        else:
            require(points >= gpa if pos < rank else points <= gpa)
        group = {"rank": pos, "gpa": float(points), "count": n}
        groups.append(group)
        if pos <= rank + 10 and last >= rank - 10:
            nearby.append(group)

    # Non-overlapping positions inside 1..total cover every position iff the counts sum to total.
    complete = len(pairs) == total
    tied = counts[rank, gpa] if complete else None
    return {"source": "我的绩点实时查询", "gpa": float(gpa), "credits": float(credits),
            "rank": rank, "total": total, "tied_including_self": tied,
            "last_tied_position": rank + tied - 1 if tied else None, "nearby_groups": nearby,
            "groups": groups, "distribution_complete": complete}


def simulate_ranking(result, target_gpa):
    """Compare against the current snapshot, without adding or removing any student."""
    if not result["distribution_complete"]:
        return None
    higher = sum(g["count"] for g in result["groups"] if g["gpa"] > target_gpa)
    equal = sum(g["count"] for g in result["groups"] if g["gpa"] == target_gpa)
    return {"target_gpa": target_gpa, "rank": higher + 1, "higher_count": higher, "equal_count": equal}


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


def enrollments(term, header, rows, *, available=None, empty=False):
    require(term and header[:4] == ["序号", "课程序号", "课程名称", "学分"] and (rows or empty))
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
    return {"source": "我的课表", "term": term, "term_code": term_code(term),
            "available_terms": available or [term], "credits": float(total), "courses": courses}


def exams(records):
    require(len(records) <= 500)
    for row in records:
        require(len(row) in (2, 3) and row[0] in ("finished", "unfinished") and len(row[1]) == 4
                and all(isinstance(cell, str) for cell in row[1]) and row[1][0].strip())
        if len(row) == 3:
            require(isinstance(row[2], dict) and all(isinstance(v, str) or v is None for v in row[2].values()))
    return normalize_exams(records)


def timetable(term, entries, *, available=None, empty=False):
    require(term and (entries or empty) and len(entries) <= 300)
    calendar = academic_calendar(term)
    urls = list(calendar["source_urls"])
    slots = []
    for entry in entries:
        require(len(entry) in (4, 5))
        weekday, start, length, detail = entry[:4]
        require(all(type(n) is int for n in (weekday, start, length)) and weekday in range(1, 8)
                and 1 <= start <= start + length - 1 <= 30 and isinstance(detail, str) and detail.strip())
        last = start + length - 1
        weeks, week_status = portal_weeks(detail, entry[4] if len(entry) == 5 else None)
        if week_status == "ambiguous":
            # An unparsed meeting may have a different campus and bell schedule.
            campus, begins, ends, status = None, None, None, "unknown"
        else:
            campus, begins, ends, status, references = slot_times(detail, term, start, last)
            urls.extend(references)
        dates = [row for row in calendar["dates"] if weeks and row["week"] in weeks and row["weekday"] == weekday]
        slots.append({"weekday": weekday, "first_period": start,
                      "last_period": last, "detail": detail, "weeks": weeks, "week_status": week_status,
                      "dates": dates, "date_status": "calendar" if dates else "week_unknown" if not weeks else "calendar_unknown",
                      "campus": campus, "start_time": begins, "end_time": ends, "time_status": status})
    return {"source": "我的课表", "term": term, "term_code": term_code(term), "available_terms": available or [term],
            "timezone": "Asia/Shanghai", "source_urls": list(dict.fromkeys(urls)),
            "limitations": [*calendar["limitations"], "课程周次、校区或节次有歧义时请核对原课表。时刻仅供参考。"],
            "slots": sorted(slots, key=lambda r: (r["weekday"], r["first_period"]))}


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


def _semesters(page):
    available = page.locator("#allSemesters").evaluate("""s => Array.from(s.options)
        .filter(o => !o.matches(':disabled') && o.value && o.text.trim())
        .map(o => ({term:o.text.trim(), value:o.value, selected:o.selected}))""")
    selected = [item for item in available if item["selected"]]
    require(len(selected) == 1)
    return selected[0], available


def _choose_term(page, tool, requested, cancel):
    current, choices = _semesters(page)
    normalized = term_code(requested)
    matches = [row for row in choices if row["term"] == requested
               or normalized and term_code(row["term"]) == normalized]
    if len(matches) != 1 or sum(row["value"] == matches[0]["value"] for row in choices) != 1:
        raise SyncError("目标学期不可用或无法唯一确定", code="academic_term")
    target = matches[0]
    if target != current:
        _check_cancel(cancel)
        marker = page.locator(PAGES[tool][1]).first
        document_time = marker.evaluate("() => performance.timeOrigin")
        previous = marker.element_handle()
        _check_cancel(cancel)
        page.locator("#allSemesters").select_option(value=target["value"])
        _check_cancel(cancel)
        # The select value changes before the network result arrives. An old
        # visible row cannot be used as proof that a different term loaded.
        previous.wait_for_element_state("hidden")
        marker.wait_for(state="visible")
        # A full navigation invalidates handles to the old document. Within
        # the same document require actual replacement, not a show/hide.
        if marker.evaluate("() => performance.timeOrigin") == document_time:
            require(marker.evaluate("(node, old) => !old.isConnected && node !== old", previous))
        _check_cancel(cancel)
        _check_page(page, PAGES[tool][0])
    return target["term"], target["value"]


def extract(page, tool, requested=None):
    if tool == "list_exams":
        records = page.locator(".exam-table tr.exam-row").evaluate_all(r"""rs => rs.map(r => {
            const first = r.cells[0];
            const tags = Array.from(first?.querySelectorAll('span') || []);
            const meta = {arrangement_id:r.dataset.examArrangeId, exam_id:r.dataset.examId,
                semester_id:r.dataset.semesterId || r.closest('.exam-table').dataset.semesterId,
                lesson_id:r.dataset.lessonId, exam_type:r.dataset.examType};
            if (first?.dataset.label?.normalize('NFKC').replace(/\s/g,'').replace(/:$/, '') === '课程信息' && tags.length === 4 &&
                tags.every(s => s.parentElement === tags[0].parentElement) &&
                tags[3].classList.contains('tag-span')) {
                const [name, section, method, stage] = tags.map(s => s.textContent.trim());
                const label = /^\(([^()]+)\)$/.exec(method.normalize('NFKC'));
                if (name && /^[A-Za-z0-9_-]+\.\d{1,3}$/.test(section) && label && stage)
                    Object.assign(meta, {course_name:name, section, assessment_type:label[1].trim(), assessment_stage:stage});
            }
            return [['finished','unfinished'].find(s => r.classList.contains(s)),
                    Array.from(r.cells,c => c.textContent.trim().replace(/\s+/g,' ')), meta];
        })""")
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
        from playwright.sync_api import TimeoutError

        # The header is attached before the portal fills in the population.
        population = re.compile(r"共\s*([1-9]\d*)\s*人")
        header = page.locator(".data-section .section-header").filter(has_text=population)
        match = population.search(header.inner_text())
        require(match and int(match[1]) <= 5000)
        stats = dict(page.locator(".profile-stats .stat-item").evaluate_all(
            "items => items.map(i => i.innerText.trim().split(/\\s+/))"))
        rows = page.locator(".data-table tbody tr:visible")
        try:
            rows.nth(int(match[1]) - 1).wait_for(state="attached")
        except TimeoutError:
            # A limited view can still supply anonymous groups. Never infer missing rows.
            pass
        pairs = rows.evaluate_all(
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
    current, choices = _semesters(page)
    term = current["term"]
    if requested and requested != (term, current["value"]):
        raise SyncError("教务学期已变化", code="academic_term")
    available = [row["term"] for row in choices]
    if tool == "get_weekly_schedule":
        entries = page.locator("table.courseTable:visible").evaluate(r"""t => Array.from(t.rows).flatMap(r =>
            Array.from(r.querySelectorAll('td.td-content')).filter(c => c.innerText.trim()).map(c => {
                const compact = s => s.replace(/\s+/g, '');
                const visible = compact(c.innerText) === compact(c.textContent);
                const blocks = c.querySelectorAll('.tdHtml, .td-html');
                // Only plain legacy cells can fall back to week-labelled prose.
                let weeks = visible && !c.querySelector(':not(br)') ? null : [];
                const block = blocks[0];
                if (visible && blocks.length === 1 && block.parentElement === c &&
                    compact(c.textContent) === compact(block.textContent) &&
                    block.querySelectorAll('.course-name').length === 1 &&
                    block.querySelector(':scope > .course-name')) {
                    const [teacher, field, ...extra] = block.querySelectorAll('span');
                    if (teacher?.matches('.mobile-hide:not(.append-str)') &&
                        field?.matches('.mobile-hide:not(.append-str)') && !field.childElementCount &&
                        field.parentElement.parentElement === block &&
                        field.previousSibling?.previousSibling === teacher &&
                        field.previousSibling.nodeType === Node.TEXT_NODE &&
                        /^\s*[(（]\s*$/.test(field.previousSibling.textContent) &&
                        field.nextSibling?.nodeType === Node.TEXT_NODE &&
                        /^\s*[^,、()\d\s]{1,8}校区(?:[^()]|\([^()]+\))+\)\s*$/.test(
                            field.nextSibling.textContent.normalize('NFKC')) &&
                        extra.every(n => n.matches('.mobile-hide.append-str') && !n.querySelector(':not(br)')) &&
                        (c.innerText.match(/校区/g) || []).length ===
                            1 + extra.reduce((n, el) => n + el.innerText.trim().split(/\r?\n/).length, 0)) {
                        weeks = [field.textContent, ...extra.map(n => n.innerText)];
                    }
                }
                return [Number([...c.classList].find(x => /^[1-7]$/.test(x))),
                    Number(r.querySelector('.dayPartUnit').innerText), c.rowSpan, c.innerText.trim(), weeks];
            }))""")
        empty = page.locator("table.courseTable .tr-empty:visible").count()
        require(not empty or requested and not entries and empty == 1)
        result = timetable(term, entries, available=available, empty=bool(empty))
    else:
        require(tool == "list_enrollments")
        rows = page.locator("table.table-two-bisection:visible").evaluate(
            "t => Array.from(t.rows, r => Array.from(r.cells).map(c => c.innerText.trim()))")
        empty = page.locator("table.table-two-bisection .tr-empty:visible").count()
        require(rows and (not empty or len(rows) == 2 and empty == 1))
        result = enrollments(term, rows[0], [] if empty else rows[1:], available=available, empty=bool(empty))
    require(_semesters(page)[0] == current)
    return result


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


def _check_page(page, path):
    require(page.url.startswith(PORTAL + "/") and (urlsplit(page.url).path + "/").startswith(path + "/"))


def _open_page(page, login, tool, cancel):
    path, selector = PAGES[tool]
    page.set_default_timeout(12000)
    _check_cancel(cancel)
    page.goto(PORTAL + path, wait_until="domcontentloaded")
    _check_cancel(cancel)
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
    _check_page(page, path)


def _read(page, login, tool, cancel, term=None):
    _open_page(page, login, tool, cancel)
    selected = _choose_term(page, tool, term, cancel) if term else None
    _check_cancel(cancel)
    result = extract(page, tool, selected)
    _check_page(page, PAGES[tool][0])
    return result


def _resolve_exams(page, result, cancel):
    from playwright.sync_api import Error

    # Reuse this page's signed-in session only. Never attempt a second login.
    available = None
    failed = False

    def lookup(code):
        nonlocal available, failed
        _check_cancel(cancel)
        if failed:
            return None
        try:
            if available is None:
                _open_page(page, ("", ""), "list_enrollments", cancel)
                available = {term_code(item["term"]) for item in _semesters(page)[1]}
                require(available - {None})
            if code not in available:
                # An old term outside the offered range isn't a failed request.
                return {"term_code": None, "courses": []}
            selected = _choose_term(page, "list_enrollments", code, cancel)
            _check_cancel(cancel)
            current = extract(page, "list_enrollments", selected)
            _check_page(page, PAGES["list_enrollments"][0])
            return current
        except SyncCancelled:
            raise
        except (Error, SyncError):
            failed = True
            return None

    return resolve_exam_terms(result, lookup)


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


def query(store, tool, cancel=None, session=None, **params):
    _check_cancel(cancel)
    if tool in PUBLIC:
        return (academic_calendar if tool == "get_academic_calendar" else class_periods)(**params)
    target = None
    if tool == "get_academic_ranking" and "target_gpa" in params:
        target = params.pop("target_gpa")
        if type(target) not in (int, float) or not 0 <= target <= 4:
            raise ValueError("模拟绩点应在 0 到 4 之间")
    resolve_term = params.pop("resolve_term", False) if tool == "list_exams" else False
    if type(resolve_term) is not bool:
        raise SyncError("请选择是否核对学期", code="academic_term")
    if params and (tool not in ("get_weekly_schedule", "list_enrollments") or set(params) != {"term"}
                   or not isinstance(params["term"], str) or not 1 <= len(params["term"].strip()) <= 80):
        raise SyncError("请选择有效学期", code="academic_term")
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

        def check_owner():
            _check_cancel(cancel)
            current = _credentials(store)
            if (current["username"], current["password"]) != login or current.get("session_id") != cfg.get("session_id"):
                raise PermissionError("账号已变化")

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
                    result = _read(page, login, tool, cancel, **params)
                    if target is not None:
                        result["simulation"] = simulate_ranking(result, target)
                    if resolve_term:
                        check_owner()
                        result = _resolve_exams(page, result, cancel)
                        result["account_id"] = account_id(cfg)
                    _check_cancel(cancel)
                    cookies = [c for c in page.context.cookies([PORTAL + "/student/"])
                               if c["domain"] == urlsplit(PORTAL).hostname]
                finally:
                    browser.close()
        except (PermissionError, LoginRequired, SyncCancelled):
            session.clear()
            raise
        except TimeoutError:
            session.clear()
            raise SyncError("教务登录或加载超时", code="academic_timeout") from None
        except Error:
            session.clear()
            raise SyncError("教务页面不可用", code="academic_unavailable") from None
        session.clear()
        check_owner()
        if cfg.get("session_id"):
            store.save_session(cfg, {"academic": cookies})
        else:
            session.owner, session.cookies = identity, cookies
        return result
