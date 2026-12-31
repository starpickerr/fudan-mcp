"""Public academic tool contracts. The server supplies the outer value envelope."""
from .schema import BOOLEAN, INTEGER, NUMBER, TEXT, array, nullable, obj


def _inputs(fields, *required):
    return {"type": "object", "properties": fields, "required": list(required), "additionalProperties": False}


def _bounded(item, count):
    return {**array(item), "maxItems": count}


TERM = {**TEXT, "minLength": 1, "maxLength": 80,
        "description": "学期代码如 2026-2027-1、2026-2027-2，或教务页面显示的完整学期名。"}
INPUTS = {
    "get_academic_ranking": _inputs({"target_gpa": {**NUMBER, "minimum": 0, "maximum": 4,
        "description": "可选模拟绩点，如 3.90。按当前分布中显示绩点严格更高的人数加一计算名次。"}}),
    "list_exams": _inputs({"resolve_term": {**BOOLEAN, "description":
        "设为 true 时，缺少学期的考试会在同一教务会话核对本人选课、时间和方式。默认只读考试页。"}}),
    "get_weekly_schedule": _inputs({"term": TERM}),
    "list_enrollments": _inputs({"term": TERM}),
    "get_academic_calendar": _inputs({
        "term": TERM,
        "week": {**INTEGER, "minimum": 0, "maximum": 18, "description": "校历周次。第 0 周为报到、注册等安排。"},
        "weekday": {**INTEGER, "minimum": 1, "maximum": 7, "description": "周一为 1，周日为 7。校历每行从周日开始。"},
    }, "term"),
    "get_class_periods": _inputs({
        "term": TERM,
        "campus": {**TEXT, "minLength": 1, "maxLength": 40, "description": "校区，如邯郸、江湾、张江、枫林。"},
        "period": {**INTEGER, "minimum": 1, "maximum": 30},
        "timetable": {**TEXT, "enum": ["standard", "life_sciences", "history", "graduate_medicine"],
                      "description": "默认 standard 仅给出公开资料一致的常规时刻。院系专用表须明确选择。"},
    }, "term", "campus"),
}
TITLES = {"get_academic_calendar": "查询复旦校历与调课", "get_class_periods": "查询复旦上课节次"}
DESCRIPTIONS = {
    "get_weekly_schedule": "本人教务周课表。不传 term 时使用当前默认学期。返回可选学期、原周次、节次及有依据的日期和时刻。校历日期不保证课程实际开课。",
    "list_enrollments": "本人已选课程与学分。不传 term 时使用教务默认学期。可用返回的完整学期名指定另一学期。",
    "list_exams": "本人教务考试与论文安排。exams 保留原时间和校方标注，events 和 deadlines 仅含身份和时间均可核实的考试和论文截止。缺学期时可明确传 resolve_term=true 核对选课。partial=true 表示核对失败，不得用作完整快照。缺时刻或未定项须查看 exams。校方结束标记不表示已提交。",
    "get_academic_calendar": "按学期查询复旦公开校历。可限定周次和星期，区分报到注册、上课首日、停课考试、放假和已核实的调课。未收录的安排需另行核对。",
    "get_class_periods": "按学期、校区和可选院系时间表查询复旦节次。无依据或资料冲突的时刻留空。时间为北京时间。",
}

MAYBE = nullable(TEXT)
STAMP = {"type": ["string", "null"], "format": "date-time"}
INSTANT = {**TEXT, "format": "date-time"}
DAY = obj({"week": INTEGER, "weekday": INTEGER, "date": TEXT, "teaching_date": MAYBE, "makeup_for": MAYBE,
           "status": TEXT, "source_url": TEXT})
PERIOD = obj({"period": INTEGER, "start_time": MAYBE, "end_time": MAYBE, "status": TEXT})
TERM_INFO = {"source": TEXT, "term": TEXT, "term_code": MAYBE, "available_terms": array(TEXT)}
COURSE_OPTIONAL = ("teachers", "status", "assessment_time", "assessment_type", "offers_a_plus")
SLOT = obj({"weekday": INTEGER, "first_period": INTEGER, "last_period": INTEGER, "detail": TEXT,
            "weeks": nullable(array(INTEGER)), "dates": array(DAY), "campus": MAYBE,
            "week_status": {"type": "string", "enum": ["portal", "text", "ambiguous", "unknown"]},
            "date_status": {"type": "string", "enum": ["calendar", "week_unknown", "calendar_unknown"]},
            "start_time": MAYBE, "end_time": MAYBE, "time_status": TEXT})
EXAM = obj({"course_and_type": TEXT, "time": TEXT, "location": TEXT, "instructions": TEXT,
            "status": {**TEXT, "enum": ["finished", "unfinished"]},
            "kind": {**TEXT, "enum": ["exam", "paper", "unknown"]}, "time_status": TEXT,
            "course_name": MAYBE, "section": MAYBE, "assessment_type": MAYBE,
            "assessment_stage": MAYBE, "identity_reason": MAYBE, "reported_at": STAMP,
            "source_id": MAYBE, "identity_status": TEXT, "timezone": TEXT,
            "start_at": STAMP, "end_at": STAMP, "due_at": STAMP, "resolved_term": TEXT}, optional=("resolved_term",))
DETAILS = ("assessment_stage", "assessment_type")
IDENTIFIED = {"source_id": TEXT, "title": TEXT, "location": TEXT, "timezone": TEXT, "status": TEXT,
              **dict.fromkeys(DETAILS, MAYBE)}
RANK_GROUPS = _bounded(obj({"rank": INTEGER, "gpa": NUMBER, "count": INTEGER}), 5000)
OUTPUTS = {
    "get_academic_calendar": obj({
        "source": TEXT, "source_urls": array(TEXT), "timezone": TEXT, "term": TEXT, "term_code": MAYBE,
        "status": TEXT, "term_start": MAYBE, "term_end": MAYBE, "week_one_start": MAYBE,
        "first_class_day": MAYBE, "registration": array(obj({"group": TEXT, "event": TEXT, "date": TEXT})),
        "dates": _bounded(DAY, 133), "limitations": array(TEXT),
        "scoped_changes": array(obj({"scope": TEXT, "campus": TEXT, "day_part": TEXT,
                                    "date": TEXT, "teaching_date": MAYBE, "status": TEXT, "source_url": TEXT})),
    }),
    "get_class_periods": obj({
        "source": TEXT, "source_urls": array(TEXT), "timezone": TEXT, "term": TEXT, "term_code": MAYBE,
        "campus": TEXT, "timetable": TEXT, "periods": _bounded(PERIOD, 30), "limitations": array(TEXT),
    }),
    "get_weekly_schedule": obj({**TERM_INFO, "timezone": TEXT, "slots": array(SLOT),
                                "source_urls": array(TEXT), "limitations": array(TEXT)}),
    "list_enrollments": obj({**TERM_INFO, "credits": NUMBER, "courses": array(obj({
        "section": TEXT, "name": TEXT, "credits": NUMBER, **dict.fromkeys(COURSE_OPTIONAL, MAYBE)
    }, optional=COURSE_OPTIONAL))}),
    "list_exams": obj({
        "source": TEXT, "timezone": TEXT, "exams": _bounded(EXAM, 500),
        "events": _bounded(obj({**IDENTIFIED, "start_at": INSTANT, "end_at": INSTANT}, optional=DETAILS), 500),
        "deadlines": _bounded(obj({**IDENTIFIED, "due_at": INSTANT}, optional=DETAILS), 500),
        "unresolved_count": INTEGER, "partial": BOOLEAN, "account_id": TEXT,
    }, optional=("partial", "account_id")),
    "get_transcript": obj({
        "source": TEXT, "official_credits": NUMBER, "official_gpa": NUMBER, "graded_credits": NUMBER,
        "weighted_points": NUMBER, "courses": array(obj({
            "term": TEXT, "code": TEXT, "section": TEXT, "name": TEXT, "credits": NUMBER,
            "module": TEXT, "grade": TEXT, "points": nullable(NUMBER),
        })),
    }),
    "get_academic_ranking": obj({
        "source": TEXT, "gpa": NUMBER, "credits": NUMBER, "rank": INTEGER, "total": INTEGER,
        "tied_including_self": nullable(INTEGER), "last_tied_position": nullable(INTEGER),
        "nearby_groups": RANK_GROUPS, "groups": RANK_GROUPS, "distribution_complete": BOOLEAN,
        "simulation": nullable(obj({"target_gpa": NUMBER, "rank": INTEGER,
                                    "higher_count": INTEGER, "equal_count": INTEGER})),
    }, optional=("simulation",)),
    "get_pnp_status": obj({"source": TEXT, "term": TEXT, "courses": array(obj({
        "code": TEXT, "name": TEXT, "credits": NUMBER, "eligibility_label": TEXT, "selected": BOOLEAN,
    }))}),
    "get_degree_progress": obj({"source": TEXT, "groups": array(obj({
        "module": TEXT, "required": nullable(NUMBER), "completed": nullable(NUMBER), "status": TEXT,
    }))}),
}
