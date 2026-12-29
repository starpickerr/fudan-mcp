"""Bell schedules backed by published semester and programme tables."""
import re
from unicodedata import normalize

from .academic_calendar import term_code


JWC = "https://jwc.fudan.edu.cn/_upload/article/files/05/6f/71ce85ec4ff09117c1a7a869de0e/e8936c95-a1c1-4aff-ad9a-500a2bd7f6a7.pdf#page=2"
MEDICINE = "https://gs-shmc.fudan.edu.cn/_upload/article/files/99/f6/cc007b7a4ac3bc6906cf685d49a2/23315467-4e64-4015-b98e-c50aa86dfd2c.pdf#page=1"
LIFE = {
    "2025-2026-2": "https://life.fudan.edu.cn/88/b2/c31019a690354/page.htm",
    "2026-2027-1": "https://life.fudan.edu.cn/0c/54/c28139a789588/page.htm",
}
HISTORY = {
    "2025-2026-1": "https://iahs.fudan.edu.cn/info/1152/7603.htm",
    "2025-2026-2": "https://iahs.fudan.edu.cn/info/1152/9563.htm",
    "2026-2027-1": "https://iahs.fudan.edu.cn/info/1152/10214.htm",
}
PERIODS = [
    ("08:00", "08:45"), ("08:55", "09:40"), ("09:55", "10:40"), ("10:50", "11:35"),
    ("11:45", "12:30"), ("13:30", "14:15"), ("14:25", "15:10"), ("15:25", "16:10"),
    ("16:20", "17:05"), ("17:15", "18:00"), ("18:30", "19:15"), ("19:25", "20:10"),
    ("20:20", "21:05"), ("21:15", "22:00"),
]
HISTORY_TIMES = {8: ("15:20", "16:05"), 9: ("16:15", "17:00"), 10: ("17:10", "17:55")}


def class_periods(term, campus, period=None, timetable="standard"):
    code = term_code(term)
    campus = campus.strip().removesuffix("校区")
    urls, notes = [], []
    maximum = 13
    if timetable == "life_sciences" and code in LIFE and campus in ("邯郸", "江湾", "张江"):
        urls, maximum = [LIFE[code]], 14
        notes.append("仅适用于生命科学学院该学期公布的课程。")
    elif timetable == "history" and code in HISTORY and campus == "邯郸":
        urls = [HISTORY[code]]
        notes.append("仅适用于文史研究院当期在邯郸开设的课程。")
    elif timetable == "graduate_medicine" and campus == "枫林" and code in LIFE:
        urls = [MEDICINE]
        notes.append("上海医学院研究生公开表未注明适用学期，仅供核对。临床、实习安排另行确认。")
    elif timetable == "standard" and code in LIFE and campus in ("邯郸", "江湾", "张江"):
        urls = [LIFE[code], HISTORY[code], JWC]
        notes.append("仅列该学期公开课表与教务处历史本科表一致的时刻。第 8 至 10 节须确认院系。")
    else:
        notes.append("该学期、校区及课程类型的节次时间尚未核实。")
    periods = []
    for n in ([period] if period is not None else range(1, maximum + 1)):
        start = end = None
        status = "unknown"
        if urls and 1 <= n <= maximum:
            if timetable == "standard" and n in HISTORY_TIMES:
                status = "conflict"
            else:
                start, end = PERIODS[n-1]
                if timetable == "history":
                    start, end = HISTORY_TIMES.get(n, (start, end))
                status = "reference" if timetable in ("graduate_medicine", "standard") else "published"
        periods.append(dict(period=n, start_time=start, end_time=end, status=status))
    return dict(source="复旦大学公开课程时间表", source_urls=urls, term=term, term_code=code, campus=campus,
                timetable=timetable, timezone="Asia/Shanghai", periods=periods, limitations=notes)


_EXCEPTION = re.compile(r"除外|暂停|停课|调课|补课|不上课|不开课|取消|隔周|改为|改至|改到|另\s*第|周次变更")


def teaching_weeks(detail):
    """Only expand a single, bounded week expression. Multiple meeting patterns need disambiguation."""
    text = normalize("NFKC", detail)
    if len(text) > 8000 or _EXCEPTION.search(text) or re.search(r"除|[\d]周至|\d\s*/\s*\d.*周", text):
        return None
    span = r"\d{1,2}(?:\s*[-~—–至]\s*第?\d{1,2})?"
    pattern = (rf"(?<![\d/.:~至—–、\-])第?({span}(?:\s*[,、]\s*{span})*)\s*周"
               r"(?:\s*,?\s*\(?\s*(单|双|奇数|偶数)(?:周|\)|(?=\s|$))\s*\)?)?")
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        return None
    match = matches[0]
    raw, parity = match.groups()
    before, after = text[:match.start()], text[match.end():]
    if (len(raw) > 120 or re.search(r"\d\s*[-~—–至、,]\s*\d+\s*$", before)
            or re.search(r"周(?![一二三四五六日天](?!次))", before + after)):
        return None
    return _expand_weeks(raw, parity)


def _expand_weeks(raw, parity):
    weeks = set()
    for part in re.split("[、,]", raw):
        pair = re.fullmatch(r"\s*(\d{1,2})(?:\s*[-~—–至]\s*第?(\d{1,2}))?\s*", part)
        if not pair:
            return None
        first, last = int(pair[1]), int(pair[2] or pair[1])
        if not 1 <= first <= last <= 18:
            return None
        weeks.update(range(first, last + 1))
    return sorted(n for n in weeks if not parity or n % 2 == int(parity in ("单", "奇数"))) or None


# Extra teachers appear as "教师(周次,校区 教室)" or "(教师)(周次,校区 教室)".
_EXTRA_MEETING = re.compile(r"(?:[^()\d]+|\([^()\d]+\))\s*\(([^()]{1,120}),\s*"
                            r"[^,、()\d\s]{1,8}校区(?:[^()]|\([^()]+\))+\)")


def portal_weeks(detail, fields):
    """The portal's week span precedes the named campus. Do not search a whole cell for bare digits."""
    if fields is None:
        weeks = teaching_weeks(detail)
        return weeks, "text" if weeks else "unknown"
    if not isinstance(fields, list) or not 1 <= len(fields) <= 18 or len(detail) > 8000:
        return None, "ambiguous"
    other = normalize("NFKC", detail)
    # An appended teacher/room can have a distinct schedule. A partial union
    # could omit actual meetings, so require every segment to be understood.
    if _EXCEPTION.search(other):
        return None, "ambiguous"
    expressions = []
    for index, field in enumerate(fields):
        if not isinstance(field, str) or not field.strip() or len(field) > 2000:
            return None, "ambiguous"
        text = normalize("NFKC", field).strip()
        if index:
            for line in text.splitlines():
                match = _EXTRA_MEETING.fullmatch(line.strip())
                if not match or line.count("校区") != 1:
                    return None, "ambiguous"
                expressions.append(match[1])
        elif text.endswith(","):
            other = other.replace(text, "", 1)
            expressions.append(text[:-1].strip())
        else:
            return None, "ambiguous"
    weeks = set()
    for text in expressions:
        part = re.fullmatch(r"([\d\s,、~—–至-]{1,120}?)周?(?:\(?(单|双|奇数|偶数)周?\)?)?", text)
        values = _expand_weeks(*part.groups()) if part and text.count("(") == text.count(")") else None
        if not values:
            return None, "ambiguous"
        weeks.update(values)
    if re.search(r"除\s*第|周次|[\d一二三四五六七八九十]\s*周", other):
        return None, "ambiguous"
    return sorted(weeks), "portal"


def slot_times(detail, term, first, last):
    campuses = set(re.findall(r"(邯郸|江湾|张江|枫林)校区", detail))
    campus = next(iter(campuses)) if len(campuses) == 1 else None
    table = class_periods(term, campus or "")
    lookup = {entry["period"]: entry for entry in table["periods"]}
    times = [lookup.get(n, {"status": "unknown"}) for n in range(first, last + 1)]
    if all(t["status"] == "reference" for t in times):
        return campus, times[0]["start_time"], times[-1]["end_time"], "reference", table["source_urls"]
    status = "conflict" if any(t["status"] == "conflict" for t in times) else "unknown"
    return campus, None, None, status, table["source_urls"]
