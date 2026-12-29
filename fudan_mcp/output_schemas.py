"""Result declarations for the local service and legacy host bridge."""

from .schema import BOOLEAN, INTEGER, NUMBER, TEXT, array, nullable, obj


_COURSES = array(obj({"id": TEXT, "name": TEXT}))
_SETTINGS = {
    "account_id": TEXT, "enabled": BOOLEAN, "base_url": TEXT, "username": TEXT,
    "courses": array(TEXT), "course_options": _COURSES, "password_set": BOOLEAN,
    "password_masked": TEXT, "configured": BOOLEAN, "file_sync_root": TEXT,
}
_CURSORS = {"type": "object", "additionalProperties": TEXT}
_OUTPUTS = {
    "open_account_settings": TEXT,
    "get_cursors": _CURSORS,
    "set_cursors": _CURSORS,
    "test_connection": _COURSES,
    "drain_audit_events": array(obj({
        "ts": NUMBER, "tool": TEXT, "operation": TEXT, "resource": TEXT,
        "event": TEXT, "risk": TEXT, "decision": TEXT, "reason": TEXT,
    })),
    "sync_files": obj({
        "status": {"type": "string", "enum": ["completed", "partial"]},
        "total": INTEGER, "processed": INTEGER, "next_offset": nullable(INTEGER),
        "save_root": TEXT, "errors": array(TEXT),
    }),
    "download_file": obj({
        "status": {"type": "string", "const": "downloaded"},
        "course_id": TEXT, "file_id": TEXT, "path": TEXT, "size": INTEGER, "sha256": TEXT,
    }),
    "submit_assignment": obj({
        "status": {"type": "string", "const": "submitted"},
        "course_id": TEXT, "assignment_id": TEXT, "attempt": INTEGER,
        "submitted_at": TEXT, "late": nullable(BOOLEAN), "file_ids": array(TEXT), "page_url": TEXT,
    }),
}


def output_schemas(methods, *, managed=False, hosted=False):
    if hosted:
        # The legacy Core owns its result object, including the envelope.
        # Declaring a required local 'value' would invalidate old Core replies.
        return {name: {"type": "object", "description": "由旧版 Core 返回的结果对象。"} for name in methods}

    from elearning_mcp.reading_schemas import OUTPUTS as readings
    from .academic_schemas import OUTPUTS as academics

    settings = obj({**_SETTINGS, **({"session_saved": BOOLEAN} if managed else {})})
    values = {
        **_OUTPUTS,
        **dict.fromkeys(("get_settings", "save_settings", "save_file_sync_settings", "delete_settings"), settings),
        **readings,
        **academics,
    }
    # A missing declaration is a registration error, never an untyped success.
    return {name: obj({"value": values[name]}) for name in methods}
