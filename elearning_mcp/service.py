"""eLearning domain service: courses, fetch, file sync and MCP-owned settings.

No Stella ``agent.*`` / ``common.*`` imports. Authentication material, saved
sessions, course selection, download manifests and sync cursors all live in the
host-provided ``dataDir`` (see :mod:`domain.store`).
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .client import ensure_login
from .course_readings import Reading, check_selector
from .courses import course_label, course_list, list_files, select_courses, module_files
from .errors import LoginRequired, SyncCancelled, SyncError
from .file_sync import sync_files as _sync_files
from .source import ElearningSource
from .overview import overview_rows
from .store import ElearningStore, account_id
from .utils import parse_date
from . import transfers


class ElearningService:
    def __init__(self, data_dir, *, legacy_dir=None, client_factory=None, clock=None,
                 cancel_event: threading.Event | None = None, authorized_resources=None, user_id=None, store=None):
        self.authorized_resources, self.user_id = authorized_resources, user_id
        self.store = store if store is not None else ElearningStore(Path(data_dir))
        self.client_factory = client_factory
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.cancel_event = cancel_event
        self.file_sync_guard = None
        if legacy_dir:
            self.store.import_legacy(legacy_dir)

    def _authorize_courses(self, cfg, courses):
        scope = cfg.get('model_course_ids')
        if scope is not None and any(str(course) not in scope for course in courses):
            raise PermissionError('请求的课程不在 eLearning 允许访问的范围内。')
        granted = self._host_courses(cfg)
        if granted is not None and not set(courses).issubset(granted):
            raise PermissionError('actual courses are outside the approved resource scope')

    def _host_courses(self, cfg):
        if self.authorized_resources is None:
            return None
        allowed = {(ref['kind'], ref['id']) for ref in self.authorized_resources}
        if self.user_id and ('user', self.user_id) in allowed:
            return None
        prefix = account_id(cfg) + ":"
        return {cid[len(prefix):] for kind, cid in allowed if kind == "course" and cid.startswith(prefix)
                and re.fullmatch(r"[1-9][0-9]{0,19}", cid[len(prefix):])}

    # ----- plumbing ----------------------------------------------------
    def _check_cancelled(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise SyncCancelled("eLearning 读取已取消")

    def _client(self, cfg):
        self._check_cancelled()
        if self.client_factory is None:
            return ensure_login(cfg, self.store, cancel_event=self.cancel_event)
        client = self.client_factory(cfg)
        if hasattr(client, "cancel_event"):
            client.cancel_event = self.cancel_event
        self._check_cancelled()
        return client

    def _credentialed_settings(self):
        cfg = self.store.load_settings()
        if not cfg.get("username") or not self.store.has_credentials(cfg):
            raise ValueError("请先在 eLearning 设置中配置账号和登录凭据")
        return cfg

    # ----- settings ----------------------------------------------------
    def get_settings(self):
        return self.store.public_settings()

    def save_settings(self, payload):
        return self.store.save_settings(payload)

    def delete_settings(self):
        self.store.delete_settings()
        return self.store.public_settings()

    def save_file_sync_settings(self, root):
        return self.store.save_file_sync_settings(root)

    def get_cursors(self):
        return self.store.get_cursors()

    def set_cursors(self, cursors):
        return self.store.set_cursors(cursors)

    def drain_audit_events(self):
        return self.store.drain_audit()

    # ----- discovery ---------------------------------------------------
    def list_courses(self, catalog=False):
        cfg = self._credentialed_settings()
        host = self._host_courses(cfg)
        granted = host
        if granted is not None:
            if cfg.get("model_course_ids") is not None:
                granted = host.intersection(cfg["model_course_ids"])
            if not granted:
                raise PermissionError("当前没有已授权课程。")
        client = self._client(cfg)
        client.fixed_read = True
        rows = course_list(client)
        self._check_cancelled()
        if self._host_courses(cfg) != host:
            raise PermissionError("当前授权范围已变化，请重新查询。")
        if granted is not None:
            rows = [r for r in rows if str(r["id"]) in granted]
        elif not catalog:
            rows = self._visible_courses(cfg, rows)
        return [{"id": str(row["id"]), "name": course_label(row)} for row in rows]

    @staticmethod
    def _visible_courses(cfg, courses):
        scope = cfg.get('model_course_ids')
        return courses if scope is None else [course for course in courses if str(course['id']) in scope]

    def test_connection(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("eLearning 设置必须是对象")
        # Testing credentials does not validate or change the download destination.
        cfg = self.store.resolve_settings({**payload, "file_sync_root": ""})
        client = self._client(cfg)
        options = [{"id": str(row["id"]), "name": course_label(row)}
                   for row in course_list(client)]
        self.store.save_course_options(cfg, options)
        return options

    # ----- reading -----------------------------------------------------
    @staticmethod
    def _page(params, maximum=50):
        offset, limit = params.get("offset", 0), params.get("limit", 20)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset 必须是非负整数")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
            raise ValueError(f"limit 必须为 1 至 {maximum} 的整数")
        return offset, limit

    def _read_scope(self, course_ids=None, *, inbox=False):
        """Resolve caller grants before opening a session or touching a course."""
        if course_ids is not None:
            if not isinstance(course_ids, list) or not course_ids or len(course_ids) > 100:
                raise ValueError("请选择 1 到 100 个课程 ID。")
            for cid in course_ids:
                if cid is None:
                    raise ValueError("课程 ID 不能为空。")
                check_selector(cid)
            if len(set(course_ids)) != len(course_ids):
                raise ValueError("课程 ID 不能重复。")
        cfg = self._credentialed_settings()
        if cfg.get("enabled") is False:
            raise PermissionError("请先启用当前账号。")
        restricted = cfg.get("model_course_ids")
        granted = self._host_courses(cfg)
        if inbox:
            if granted is not None or restricted is not None:
                raise PermissionError("站内信需要本人账号范围的读取授权。")
            return cfg, None
        selected = course_ids
        if selected is None:
            selected = restricted if restricted is not None else (cfg.get("courses") or None)
            if granted is not None:
                selected = granted if selected is None else granted.intersection(selected)
        if selected is not None:
            if not selected:
                raise PermissionError("当前没有已授权课程。")
            self._authorize_courses(cfg, selected)
        return cfg, selected

    def _course_rows(self, operation, course_ids, selector, offset, limit):
        window = self._page({"offset": offset, "limit": limit})
        cfg, ids = self._read_scope(course_ids)
        reader = Reading(self, cfg)
        rows = []
        for cid, name in reader.courses(ids):
            try:
                for row in operation(reader, cid, selector):
                    rows.append({**row, "course_id": cid, "course_name": name})
            except SyncError as error:
                reader.issue(error)
        if operation is Reading.assignments:
            rows.sort(key=lambda r: (int(r["course_id"]), int(r["assignment_id"])))
        elif operation is Reading.submissions:
            rows.sort(key=lambda r: (int(r["course_id"]), int(r["assignment_id"]), -r["attempt"]))
        return reader.result(rows, *window)

    def list_assignments(self, course_ids=None, offset=0, limit=20, query=None):
        if query is not None and (not isinstance(query, str) or not query.strip() or len(query) > 200):
            raise ValueError("标题筛选请填写 1 到 200 个字符。")
        return self._course_rows(Reading.assignments, course_ids, query.strip() if query else None, offset, limit)

    def list_my_submissions(self, course_ids=None, assignment_id=None, offset=0, limit=20):
        check_selector(assignment_id)
        return self._course_rows(Reading.submissions, course_ids, assignment_id, offset, limit)

    def list_discussions(self, course_ids=None, topic_id=None, offset=0, limit=20):
        check_selector(topic_id)
        if topic_id and (not isinstance(course_ids, list) or len(course_ids) != 1):
            raise ValueError("查看讨论内容时请指定一门课程和一个主题。")
        return self._course_rows(Reading.discussions, course_ids, topic_id, offset, limit)

    def list_conversations(self, conversation_id=None, offset=0, limit=20):
        window = self._page({"offset": offset, "limit": limit})
        check_selector(conversation_id)
        cfg, _ = self._read_scope(inbox=True)
        reader = Reading(self, cfg)
        rows = []
        try:
            rows.extend(reader.conversations(conversation_id))
        except SyncError as error:
            reader.issue(error)
        return reader.result(rows, *window)

    @staticmethod
    def _extensions(params):
        values = params.get("file_extensions") or []
        if not isinstance(values, list) or len(values) > 20 or any(
            not isinstance(value, str) or not re.fullmatch(r"\.?[A-Za-z0-9]{1,12}", value)
            for value in values
        ):
            raise ValueError("file_extensions 必须是扩展名列表，例如 pdf、ppt、pptx")
        return {value.lstrip(".").lower() for value in values}

    def fetch(self, since=None, until=None, course_ids=None, offset=0, limit=20, cursors=None, resource_types=None,
              view=None, query=None, item_type=None, item_id=None):
        """Time-independent course views or a windowed read with optional Host cursors."""
        if cursors is not None and (not isinstance(cursors, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in cursors.items())):
            raise ValueError("cursors 必须是字符串游标对象")
        if view is not None:
            if view not in ("grades", "todo") or any(x is not None for x in (cursors, since, until, resource_types)):
                raise ValueError("整课查询使用 grades 或 todo，不与时间窗、游标或资源类型混用")
            if item_type not in (None, "assignment", "quiz") or (query is not None and not isinstance(query, str)):
                raise ValueError("请核对项目类型和名称")
            if item_id is not None:
                transfers.numeric_id(item_id)
            resource_types = ["grade"] if view == "grades" else ["assignment", "quiz"]
        elif any(x is not None for x in (item_type, query, item_id)):
            raise ValueError("按项目筛选时请指定 view")
        valid_types = {'announcement', 'assignment', 'quiz', 'grade', 'course_grade', 'file'}
        if resource_types is not None and (not isinstance(resource_types, list) or not resource_types
                or any(not isinstance(kind, str) or kind not in valid_types for kind in resource_types)):
            raise ValueError("resource_types 必须是公告、作业、测验、单项成绩、课程总评或文件的类型列表")
        cfg = self._credentialed_settings()
        offset, limit = self._page({"offset": offset, "limit": limit})
        now = self.clock()
        start = (now - timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
        end = now
        if since is not None:
            start = parse_date(since)
        if until is not None:
            end = parse_date(until)
        if not start or not end or start >= end:
            raise ValueError("请提供有效的 since/until 时间窗口，起点须早于终点")
        selected = course_ids if course_ids is not None else ([] if cursors is not None or 'model_course_ids' in cfg else cfg.get("courses") or [])
        if not isinstance(selected, list) or any(not isinstance(value, str) or not value.strip() for value in selected):
            raise ValueError("course_ids 必须是课程 ID 列表")
        if cfg.get('model_course_ids') is not None and selected:
            self._authorize_courses(cfg, selected)
        window = {"start": start.astimezone(timezone.utc).isoformat(),
                  "end": end.astimezone(timezone.utc).isoformat()}
        if view:
            window["start"] = None
        client_factory = self._client
        if course_ids is not None or not selected:
            client = self._client(cfg)
            courses = self._visible_courses(cfg, course_list(client))
            self._check_cancelled()
            selected = ([str(course["id"]) for course in select_courses(courses, selected)]
                        if selected else [str(course["id"]) for course in courses])

            def client_factory(_account):
                return client
        if not selected:
            return {"source_items": [], "total": 0, "next_offset": None, "window": window,
                    "status": "completed", "errors": [], **({"cursors": {}} if cursors is not None else {})}
        self._authorize_courses(cfg, selected)
        source = ElearningSource({**cfg, "courses": selected}, self.store, client_factory=client_factory,
                                 cancel_event=self.cancel_event, briefing_only=cursors is not None,
                                 include_existing_actionable=cursors is None)
        fetch_window = {**(cursors or {}), "since": window["start"], "until": window["end"]}
        fetched = source.fetch(fetch_window, resource_types, overview=bool(view))
        if view:
            rows = overview_rows(fetched.items, view, query, item_type, item_id)
        else:
            rows = sorted((item for item in fetched.items if start < parse_date(item.occurred_at) <= end
                           and (resource_types is None or item.payload.get('resource_type') in resource_types)),
                          key=lambda item: (item.occurred_at, item.source_id))
        page = rows[offset:offset + limit]
        return {"source_items": [asdict(item) for item in page], "total": len(rows),
                "next_offset": offset + len(page) if offset + len(page) < len(rows) else None,
                "window": window, "status": "partial" if fetched.errors else "completed",
                "errors": fetched.errors, **({"cursors": dict(fetched.cursors)} if cursors is not None else {})}

    def fetch_source(self, cursors=None, since=None, until=None):
        """Briefing/background fetch. Returns items plus *proposed* cursors.

        Cursors are never advanced here; the caller commits them with
        ``set_cursors`` only after the items were consumed successfully.
        """
        cfg = self.store.load_settings()
        if not cfg["enabled"]:
            raise ValueError("eLearning 来源未启用")
        self._authorize_courses(cfg, cfg.get("courses") or [])
        source = ElearningSource(cfg, self.store, client_factory=self.client_factory,
                                 cancel_event=self.cancel_event, briefing_only=True)
        merged = dict(self.store.get_cursors(cfg) if cursors is None else cursors)
        if since is not None:
            merged["since"] = since
        if until is not None:
            merged["until"] = until
        result = source.fetch(merged)
        return {"source": source.name, "account_id": source.account_id,
                "display_name": source.display_name,
                "items": [item.to_catalog_payload() for item in result.items],
                "cursors": dict(result.cursors), "errors": list(result.errors)}

    # ----- files -------------------------------------------------------
    def _transfer_context(self, course_id):
        transfers.numeric_id(course_id)
        cfg = self._credentialed_settings()
        self._authorize_courses(cfg, [course_id])
        return cfg, self._client(cfg)

    def download_file(self, course_id, file_id, destination):
        transfers.numeric_id(course_id)
        cfg = self._credentialed_settings()
        fid = transfers.file_id_from_link(file_id, cfg['base_url'], course_id)
        self._authorize_courses(cfg, [course_id])
        return transfers.download_file(self._client(cfg), course_id, fid, destination, self._check_cancelled)

    def read_file(self, course_id, file_id, offset=0):
        from .reading import read_file
        cfg, client = self._transfer_context(course_id)
        fid = transfers.file_id_from_link(file_id, cfg["base_url"], course_id)
        return read_file(client, course_id, fid, self._check_cancelled, offset)

    def get_assignment(self, course_id, assignment_id):
        transfers.numeric_id(assignment_id)
        _, client = self._transfer_context(course_id)
        return transfers.read_assignment(client, course_id, assignment_id)

    def submit_assignment(self, course_id, assignment_id, file_paths, expected_attempt):
        transfers.numeric_id(assignment_id)
        _, client = self._transfer_context(course_id)
        return transfers.submit_assignment(client, self.store, course_id, assignment_id, file_paths,
                                           expected_attempt, self._check_cancelled)

    def _file_rows(self, cfg, params, *, authorized):
        for key in ("course_ids", "file_ids"):
            values = params.get(key) or []
            if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError(f"{key} 必须是文件或课程 ID 列表")
        requested_courses = set(params.get("course_ids") or [])
        if cfg.get('model_course_ids') is not None and requested_courses:
            self._authorize_courses(cfg, requested_courses)
        requested_files = set(params.get("file_ids") or [])
        extensions = self._extensions(params)
        client = self._client(cfg)
        available = self._visible_courses(cfg, course_list(client))
        self._check_cancelled()
        selectors = [] if 'model_course_ids' in cfg else cfg.get("courses") or []
        courses = select_courses(available, selectors) if selectors else available
        selected_ids = {str(course["id"]) for course in courses}
        if authorized and requested_courses - selected_ids:
            raise ValueError("只能同步 eLearning 设置中已授权保存文件的课程")
        if not authorized and requested_courses:
            courses = select_courses(available, list(requested_courses))
        self._authorize_courses(cfg, [str(course['id']) for course in courses
                                     if not authorized or not requested_courses or str(course['id']) in requested_courses])
        rows, errors = [], []
        for course in courses:
            self._check_cancelled()
            if authorized and requested_courses and str(course["id"]) not in requested_courses:
                continue
            try:
                files, warnings = list_files(client, course["id"])
                if params.get("by_module"):
                    files, issues = module_files(client, course["id"], files)
                    warnings.extend(issues)
                self._check_cancelled()
                errors.extend(f"{course['name']}：{warning}" for warning in warnings)
                rows.extend((course, raw) for raw in files
                            if not raw.get("hidden_for_user")
                            and (not requested_files or str(raw.get("id")) in requested_files)
                            and (not extensions or os.path.splitext(str(raw.get("filename") or raw.get("display_name") or ""))[1].lstrip(".").lower() in extensions))
            except (LoginRequired, SyncCancelled):
                raise
            except SyncError as exc:
                errors.append(f"{course['name']} / files：{exc}")
        if not params.get("by_module"):
            rows.sort(key=lambda pair: (str(pair[0]["id"]), str(pair[1]["id"])))
        missing = requested_files - {str(raw["id"]) for _, raw in rows}
        if missing:
            errors.append("以下课程文件未在筛选结果中找到：" + "、".join(sorted(missing)))
        return client, rows, errors

    def list_files(self, course_ids=None, file_ids=None, file_extensions=None, offset=0, limit=20, by_module=False):
        cfg = self._credentialed_settings()
        params = {"course_ids": course_ids, "file_ids": file_ids, "file_extensions": file_extensions}
        offset, limit = self._page({"offset": offset, "limit": limit}, maximum=200)
        if not isinstance(by_module, bool):
            raise ValueError("by_module 必须是布尔值")
        params["by_module"] = by_module
        _, rows, errors = self._file_rows(cfg, params, authorized=False)
        page = rows[offset:offset + limit]
        return {"status": "partial" if errors else "completed", "total": len(rows),
                "next_offset": offset + len(page) if offset + len(page) < len(rows) else None,
                "files": [{**({"modules": raw["modules"]} if by_module else {}), "course_id": str(course["id"]), "course_name": course_label(course),
                           "file_id": str(raw["id"]), "filename": raw.get("filename") or raw.get("display_name") or "",
                           "display_name": raw.get("display_name") or raw.get("filename") or "",
                           "size": raw.get("size"), "updated_at": raw.get("updated_at") or raw.get("modified_at"),
                           "page_url": f"{cfg['base_url'].rstrip('/')}/courses/{course['id']}/files/{raw['id']}"}
                          for course, raw in page], "errors": errors}

    def sync_files(self, course_ids=None, file_ids=None, file_extensions=None, layout="managed",
                   offset=0, limit=20):
        cfg = self._credentialed_settings()
        if not cfg.get("file_sync_root"):
            raise ValueError("请先在 eLearning 设置中选择课件保存目录")
        if not cfg.get("courses"):
            raise ValueError("请先在 eLearning 设置中选择允许保存文件的课程")
        if layout not in ("managed", "courseware"):
            raise ValueError("layout 必须是 managed 或 courseware")
        offset, limit = self._page({"offset": offset, "limit": limit})
        params = {"course_ids": course_ids, "file_ids": file_ids, "file_extensions": file_extensions}
        client, rows, errors = self._file_rows(cfg, params, authorized=True)
        page = rows[offset:offset + limit]
        self._check_cancelled()
        errors.extend(_sync_files(client, cfg, page, self.store, cancel_event=self.cancel_event, layout=layout,
                                 check_output=self.file_sync_guard))
        return {"status": "partial" if errors else "completed", "total": len(rows),
                "processed": len(page),
                "next_offset": offset + len(page) if offset + len(page) < len(rows) else None,
                "save_root": cfg["file_sync_root"], "errors": errors}
