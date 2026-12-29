"""Public Fudan calendar facts. Sources and scope are documented in ACADEMICS.md."""
from dataclasses import dataclass
from datetime import date, timedelta
import re
from unicodedata import normalize


CALENDAR_25 = "https://jwc.fudan.edu.cn/_upload/article/files/03/3e/b3b3cb87431397ef0f290179e0f9/0e5ba2f3-70f0-49eb-b6ff-5a1efece58d1.pdf#page=2"
CALENDAR_26 = "https://gs.fudan.edu.cn/f3/b0/c2892a783280/page.htm"
MAY_26 = "https://library.fudan.edu.cn/df/7e/c42895a778110/page.htm"
EVENING_26 = "https://cce.fudan.edu.cn/10/91/c14024a790673/page.htm"


@dataclass(frozen=True)
class Term:
    source: str
    start: str
    end: str
    first_class: str
    registration: tuple
    holidays: tuple
    limitations: tuple


TERMS = {
    "2025-2026-1": Term(CALENDAR_25, "2025-08-31", "2026-01-10", "2025-09-08", (
        ("本科新生", "报到", "2025-08-31"), ("研究生新生", "报到", "2025-09-01"),
        ("本科老生", "注册", "2025-09-07"), ("研究生老生", "注册", "2025-09-05"),
    ), (
        ("2025-10-01", "2025-10-08", "https://xxb.fudan.edu.cn/69/7c/c33383a747900/page.htm"),
        ("2026-01-01", "2026-01-03", "https://library.fudan.edu.cn/9f/3e/c42895a761662/page.htm"),
    ), ("国庆、中秋及元旦假期的全校补课日期尚未核实。",)),
    "2025-2026-2": Term(CALENDAR_25, "2026-02-22", "2026-07-04", "2026-03-02", (
        ("本科生", "注册", "2026-03-01"), ("研究生", "注册", "2026-02-27"),
    ), (
        ("2026-04-04", "2026-04-06", "https://library.fudan.edu.cn/d0/f6/c42895a774390/page.htm"),
        ("2026-05-01", "2026-05-05", MAY_26),
        ("2026-05-15", "2026-05-15", CALENDAR_25),
        ("2026-06-19", "2026-06-21", "https://ecampus.fudan.edu.cn/f1/dc/c33383a782812/page.htm"),
    ), ("5 月 5 日的教学活动移至 5 月 9 日。原周六课程安排需另行核对。",)),
    "2026-2027-1": Term(CALENDAR_26, "2026-08-30", "2027-01-09", "2026-09-07", (
        ("本科新生", "报到", "2026-08-30"), ("研究生新生", "报到", "2026-08-31"),
        ("本科老生", "注册", "2026-09-06"), ("研究生老生", "注册", "2026-09-04"),
    ), (
        ("2026-09-25", "2026-09-27", "https://ecampus.fudan.edu.cn/16/17/c31334a792087/page.htm"),
        ("2026-10-01", "2026-10-07", "https://ecampus.fudan.edu.cn/16/17/c31334a792087/page.htm"),
        ("2027-01-01", "2027-01-03", "https://library.fudan.edu.cn/5b/48/c42892a809800/page.htm"),
    ), ("国庆全校补课日期尚未核实。scoped_changes 仅适用于注明的夜大学校区和时段。",)),
    "2026-2027-2": Term(CALENDAR_26, "2027-02-14", "2027-06-26", "2027-02-22", (
        ("本科生", "注册", "2027-02-21"), ("研究生", "注册", "2027-02-19"),
    ), (("2027-05-14", "2027-05-14", CALENDAR_26),),
        ("本学期只核实了校历所列运动会停课日，其他节假日及调休须等待学校通知。",)),
}

# Date swaps are scoped to the particular term and programme of the notice.
# A staff make-up workday alone does not establish a teaching date.
MAKEUPS = {"2025-2026-2": {"2026-05-05": ("2026-05-09", MAY_26)}}
EVENING_CHANGES = {
    "邯郸": {
        "2026-10-06": ("2026-09-20", "晚上"), "2026-09-20": ("2026-10-06", "全天"),
        "2026-10-07": ("2026-10-10", "晚上"), "2026-10-10": ("2026-10-07", "全天"),
        "2026-09-25": (None, "晚上"), "2026-10-01": (None, "晚上"),
        "2026-10-02": (None, "晚上"), "2026-10-03": (None, "全天"),
        "2026-09-26": ("2026-09-26", "全天"), "2026-09-27": ("2026-09-27", "全天"),
        "2026-10-04": ("2026-10-04", "全天"), "2026-10-05": ("2026-10-05", "晚上"),
    },
    "枫林": {
        "2026-09-25": (None, "晚上"), "2026-09-26": ("2026-09-26", "全天"),
        **{f"2026-10-0{day}": (None, "全天") for day in range(1, 7)},
        "2026-10-10": ("2026-10-07", "全天"),
    },
}


def term_code(term):
    text = re.sub(r"\s+", "", normalize("NFKC", term)).replace("—", "-").replace("–", "-")
    match = re.fullmatch(r"(\d{4})-(\d{4})(?:-|学年(?:度)?第?)([一二12])(?:学期)?", text)
    if match and int(match[1]) + 1 == int(match[2]):
        index = match[3].translate(str.maketrans("一二", "12"))
        return f"{match[1]}-{match[2]}-{index}"
    season = re.fullmatch(r"(\d{4})年([春秋])季?学期", text)
    if season:
        first = int(season[1]) - (season[2] == "春")
        return f"{first}-{first+1}-" + ("1" if season[2] == "秋" else "2")
    return None


def _calendar_day(code, term, day, week):
    stamp = day.isoformat()
    status, scheduled, url, makeup_for = "calendar", stamp, term.source, None
    if stamp < term.first_class:
        status, scheduled = "pre_class", None
    elif week >= 17:
        status, scheduled = "exam_week", None
    for start, end, notice in term.holidays:
        if start <= stamp <= end:
            status, scheduled, url = ("suspended" if notice == term.source else "holiday"), None, notice
            break
    for original, (actual, notice) in MAKEUPS.get(code, {}).items():
        if stamp == original:
            status, scheduled, url = "rescheduled", actual, notice
        elif stamp == actual:
            status, scheduled, url, makeup_for = "makeup_day", None, notice, original
    return dict(week=week, weekday=day.isoweekday(), date=stamp, teaching_date=scheduled,
                makeup_for=makeup_for, status=status, source_url=url)


def academic_calendar(term, week=None, weekday=None):
    code = term_code(term)
    calendar = TERMS.get(code)
    result = dict(source="复旦大学校历", source_urls=[], term=term, term_code=code, timezone="Asia/Shanghai",
                  term_start=None, term_end=None, week_one_start=None, first_class_day=None, registration=[],
                  dates=[], scoped_changes=[], status="unknown", limitations=["该学期尚无核实的校历。"])
    if not calendar:
        return result
    start = date.fromisoformat(calendar.start)
    dates, changes = [], []
    for i in range((date.fromisoformat(calendar.end) - start).days + 1):
        day = start + timedelta(days=i)
        if week is not None and i // 7 != week or weekday is not None and day.isoweekday() != weekday:
            continue
        dates.append(_calendar_day(code, calendar, day, i // 7))
        stamp = day.isoformat()
        if code == "2026-2027-1":
            for campus, notices in EVENING_CHANGES.items():
                if stamp in notices:
                    actual, part = notices[stamp]
                    status = "suspended" if actual is None else "unchanged" if actual == stamp else "rescheduled"
                    changes.append(dict(scope="夜大学", campus=campus, date=stamp, teaching_date=actual,
                                        day_part=part, status=status, source_url=EVENING_26))
    urls = [calendar.source, *(row["source_url"] for row in dates + changes)]
    result.update(status="published", term_start=calendar.start, term_end=calendar.end,
                  week_one_start=(start + timedelta(days=7)).isoformat(), first_class_day=calendar.first_class,
                  registration=[dict(group=group, event=event, date=d) for group, event, d in calendar.registration],
                  dates=dates, scoped_changes=changes, source_urls=list(dict.fromkeys(urls)),
                  limitations=["校历按周日至周六排列。常规教学日期仍须结合本人课表及临时通知。",
                               "第 16 周有通识课程考试，第 17、18 周停课考试。", *calendar.limitations])
    return result
