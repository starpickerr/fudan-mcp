"""Read the student's rendered Canvas totals. Never recalculate from raw submissions."""
from contextlib import contextmanager
import re
from urllib.parse import urlsplit

from .errors import SyncError

# Canvas also includes hidden original and hypothetical scores in the DOM.
# Read rendered cells only, omitting tooltips and screen-reader instructions.
_ROWS = """() => {
 const visible = node => node && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden'
 const text = node => visible(node) ? node.innerText.trim() : ''
 const rows = [...document.querySelectorAll('tr.student_assignment')].filter(visible)
 return {
   graded: document.querySelector('#only_consider_graded_assignments')?.checked ?? null,
   next: document.querySelector('.pagination a[rel=next],.pagination .next:not(.disabled) a')?.href,
   rows: rows.map(row => ({
     id:row.id, title:text(row.querySelector('.title a,.title th')) || text(row.querySelector('.title')),
     score:text(row.querySelector('.grade')), points:text(row.querySelector('.points_possible')),
     cell:text(row.querySelector('.assignment_score')), graded:row.classList.contains('assignment_graded')
   }))
 }
}"""
_NUMBER = r'-?\d[\d,]*(?:\.\d+)?'


def number(text):
    value = float(text.replace(",", ""))
    return int(value) if value.is_integer() else value


def parse_page(data):
    items, groups, total = {}, {}, None
    for row in data["rows"]:
        key = row["id"].removeprefix("submission_")
        if key == "final-grade" or key.startswith("group-"):
            pair = re.fullmatch(rf"({_NUMBER})\s*/\s*({_NUMBER})", row["points"])
            percent = re.fullmatch(rf"({_NUMBER})\s*%", row["score"])
            value = {"name": row["title"], "score": number(pair[1]) if pair else None,
                     "points_possible": number(pair[2]) if pair else None,
                     "percent": number(percent[1]) if percent else None}
            if not pair and not percent and row["score"].strip().lower() not in ("n/a", "不适用", "-", "–"):
                raise SyncError("无法核实计分小计，保留上次成绩。")
            if key == "final-grade":
                total = value
            else:
                groups[key[6:]] = value
        elif key.isdecimal():
            cell = row["cell"]
            hidden = re.search("未发布|未公布|未评分|not posted|not published|muted|hidden|excused|免交", cell, re.I)
            pair = re.search(rf"({_NUMBER})\s*/\s*({_NUMBER})\s*$", cell)
            possible = re.search(rf"/\s*({_NUMBER})\s*$", cell)
            items[key] = {"title": row["title"].splitlines()[0] if row["title"] else "评分项目",
                          "score": number(pair[1]) if pair and row["graded"] and not hidden else None,
                          "points_possible": number(possible[1]) if possible else None}
            if row["graded"] and not hidden and not pair:
                label = re.search(r"(?:^|\s)(未完成|完成|不及格|及格|合格|不合格|[A-F][+-]?|complete|incomplete)\s*$", row["score"], re.I)
                if label:
                    items[key]["grade"] = label[1]
                    continue
                raise SyncError("存在无法确认的评分行，保留上次成绩。")
    return {"items": items, "groups": groups, "total": total, "graded_only": data["graded"]}


def read_page(page, base, course_id, check):
    if not str(course_id).isascii() or not str(course_id).isdigit():
        raise SyncError("课程标识无效。")
    path = f"/courses/{course_id}/grades"
    url = base + path
    seen, book = set(), None
    while url:
        check()
        if url in seen or len(seen) >= 100 or not url.startswith(base + "/") or urlsplit(url).path != path:
            raise SyncError("成绩分页未核实。")
        seen.add(url)
        page.goto(url, wait_until="domcontentloaded", timeout=18000)
        page.wait_for_function("""() => {
          const t = document.querySelector('tr.final_grade')
          return t && t.getClientRects().length &&
            (t.querySelector('.points_possible')?.innerText.trim() || t.querySelector('.grade')?.innerText.trim())
        }""", timeout=9000)
        if not page.url.startswith(base + "/") or urlsplit(page.url).path != path:
            raise SyncError("无法核实学生成绩页。")
        data = page.evaluate(_ROWS)
        current = parse_page(data)
        if not current["total"] or current["graded_only"] is None:
            raise SyncError("未能核实成绩范围。")
        if book is None:
            book = current
        else:
            if current["graded_only"] != book["graded_only"] or current["total"] != book["total"]:
                raise SyncError("成绩分页范围不一致。")
            for key in ("items", "groups"):
                book[key].update(current[key])
        url = data.get("next")
    return book


@contextmanager
def grade_reader(client):
    """Reuse the plugin's authenticated in-memory browser cookies for this fetch."""
    if not hasattr(client, "session_data"):
        # API-only adapters have no browser session.
        yield lambda course_id: None
        return
    from playwright.sync_api import sync_playwright, Error
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(chromium_sandbox=True, timeout=10000)
        except Error:
            raise SyncError("无法启动学生成绩页，保留上次成绩。") from None
        try:
            context = browser.new_context(service_workers="block")
            context.add_cookies(client.session_data()["cookies"])

            def route(request):
                req = request.request
                asset = (req.url.startswith("https://elearning-assets.fudan.edu.cn/")
                         and req.resource_type in ("script", "stylesheet"))
                if req.method == "GET" and (req.url.startswith(client.base + "/") or asset):
                    request.continue_()
                else:
                    request.abort()

            context.route("**/*", route)
            page = context.new_page()

            def read(course_id):
                try:
                    return read_page(page, client.base, course_id, client.check_cancelled)
                except Error:
                    raise SyncError("学生成绩页加载失败，保留上次成绩。") from None
            yield read
        finally:
            browser.close()


def student_grades(assignments, book):
    if book is None:
        yield from (row for row in assignments if row.get("submission"))
        return
    by_id = {str(row["id"]): row for row in assignments}
    for key, entry in book["items"].items():
        raw = by_id.get(key, {"id": key, "name": entry["title"]})
        published = entry["score"] is not None or entry.get("grade")
        submission = {**(raw.get("submission") or {}), "score": entry["score"], "grade": entry.get("grade")}
        if published:
            submission["workflow_state"] = "graded"
            submission.pop("posted_at", None)
        else:
            submission.update(posted_at=None, submission_comments=[])
        yield {**raw, "muted": not published, "points_possible": entry["points_possible"], "submission": submission}


def totals(book, course):
    return {"source": "学生成绩页", "graded_only": book["graded_only"], "groups": book["groups"],
            "total": book["total"], "weighted": course.get("apply_assignment_group_weights")}
