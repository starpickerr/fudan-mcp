"""Independent local MCP server. Run with --data-dir and optional --legacy-dir."""

import argparse
import asyncio
from base64 import b64encode
import json
import inspect
from importlib.resources import files
import logging
import sqlite3
import sys
from pathlib import Path
import threading

import anyio
from jsonschema import Draft202012Validator
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, Icon, TextContent, Tool, ToolAnnotations, Request, Result
from . import __version__, academics, academic_schemas
from .output_schemas import output_schemas
from elearning_mcp import reading_schemas
from elearning_mcp.client import bundled_browser_environment
from elearning_mcp.service import ElearningService
from elearning_mcp.errors import DownloadSizeMismatch, LoginRequired


class HostedRequest(Request):
    params: dict


def tool_error(code, message):
    payload = json.dumps({"error_code": code, "message": message}, ensure_ascii=False)
    return CallToolResult(isError=True, content=[TextContent(type="text", text=payload)])


DESCRIPTIONS = {
    **reading_schemas.DESCRIPTIONS,
    "get_settings": "读取当前账号的公开设置、课程范围和连接状态。不会返回密码或登录票据。",
    "get_cursors": "查询当前账号已确认的简报游标。",
    "set_cursors": "将已经处理的记录游标合并到当前账号，返回合并后的游标。",
    "save_settings": "保存课程选择和来源设置。独立教务服务的登录身份由本机账号页管理。",
    "delete_settings": "删除当前 eLearning 设置与会话。独立教务服务使用本机账号页退出。",
    "save_file_sync_settings": "设置本机课件保存目录，返回公开设置。",
    "test_connection": "测试 eLearning 连接并更新本机课程选项，返回可访问的课程清单。",
    "drain_audit_events": "读取并清空等待宿主接收的操作审计记录。",
    "fetch_source": "按简报时段读取来源记录和建议游标。处理成功后才可提交游标。",
    "open_account_settings": "在本机打开复旦账号管理页，用于登录、测试连接、切换或退出。仅在用户要求时打开。不要在对话中索要账号或密码。",
    "list_exams": "教务考试信息。本人考试和论文截止时间、地点、考核方式及提醒，按学校标注区分已结束和未结束。",
    "get_weekly_schedule": "本人默认学期全部周次的课表。星期一为 1，星期日为 7。核对 detail 中的周次、单双周、教师和教室。",
    "get_pnp_status": "只读查看本人本学期各课 P/NP 是否已选择，课程可选标记不代表现在可以修改。",
    "get_degree_progress": "本人培养方案审核中的各模块学分要求、已修学分、缺口与通过状态。父子模块有重叠，不能相加。",
    "get_academic_ranking": "教务系统「我的绩点实时查询」。本人绩点、学分、专业排名、总人数和附近分段。默认返回全部可见匿名排名分段 groups。仅 distribution_complete 为真时可按 target_gpa 模拟显示绩点名次。与推免综合排名不同。",
    "get_transcript": "教务系统「我的成绩」。本人各学期已公布的课程、成绩、学分、绩点和在校汇总。未发布的成绩不在此表中。",
    "list_enrollments": "教务系统「我的课表」。默认学期本人的课程序号、课程名、学分和合计，包含尚未出分的课。",
    "list_courses": "查询 eLearning 可访问课程的 ID 和名称。账号由设置管理，不接收凭证。",
    "fetch": "整课成绩用 view=grades，跨课待办用 view=todo。可用 course_ids、query（名称）、item_type、item_id 筛选，按 next_offset 翻页。省略 view 时按时间窗和 resource_types 查询公告、作业、测验、单项评分、课程总评或文件动态。",
    "read_file": "按课程与文件 ID 阅读 PDF、PPTX、DOCX、文本或图片，不保存原件。按 next_offset 续读，核对 sha256。",
    "list_files": "查询已选课程文件，by_module=true 按教学单元顺序列出；可按课程、文件 ID 和扩展名筛选，不下载文件。",
    "sync_files": "下载已选课程课件到配置目录。保留本地文件；支持 managed/courseware 布局、筛选和重复同步。",
    "download_file": "下载课程文件到 destination 指定的本地绝对路径，不覆盖已有文件。file_id 接受文件 ID 或该课程的 eLearning 文件网页链接；最大 512 MB。",
    "get_assignment": "读取课程作业的要求、截止时间、文件格式、允许提交次数及自己的当前提交状态和 attempt；未提交为 0。",
    "submit_assignment": "将 file_paths 中 1 至 20 个本地普通文件上传并正式提交作业，仅支持 online_upload。expected_attempt 必须等于 get_assignment 返回的当前次数；重交前取得用户授权。会影响真实作业，写请求不自动重试；结果未知先查询状态。",
    **academic_schemas.DESCRIPTIONS,
}

TOOL_TITLES = {**reading_schemas.TITLES, 'get_settings': '查看公开设置', 'get_cursors': '查看简报游标',
               'set_cursors': '保存简报游标', 'fetch_source': '获取简报来源记录', 'save_settings': '保存设置',
               'delete_settings': '删除设置', 'save_file_sync_settings': '设置课件保存目录',
               'test_connection': '测试连接', 'drain_audit_events': '接收操作审计记录',
               'open_account_settings': '打开复旦账号管理', 'list_exams': '查询考试安排', 'get_weekly_schedule': '查询周课表',
               'get_pnp_status': '核对 P/NP 记录', 'get_degree_progress': '查询培养方案完成情况',
               'get_academic_ranking': '查询专业绩点排名', 'get_transcript': '查询教务成绩单',
               'list_enrollments': '查询本学期课程和学分', 'fetch': '获取课程数据', 'list_courses': '查询课程',
               'list_files': '查询文件', 'read_file': '阅读课程文件', 'sync_files': '同步课件', 'download_file': '下载课程文件',
               'get_assignment': '查看作业提交要求', 'submit_assignment': '上传并提交作业', **academic_schemas.TITLES}


def parameter_schema(name, tool=None):
    if tool in {"list_assignments", "list_my_submissions", "list_discussions", "list_conversations"}:
        identifier = {"type": "string", "pattern": "^[1-9][0-9]{0,19}$"}
        if name in {"assignment_id", "topic_id", "conversation_id"}:
            return identifier
        if name == "course_ids":
            return {"type": "array", "items": identifier, "minItems": 1, "maxItems": 100, "uniqueItems": True}
        if name == "query":
            return {"type": "string", "minLength": 1, "maxLength": 200}
    if name == "view":
        return {"type": "string", "enum": ["grades", "todo"], "description": "整课查询，不传 since、until、resource_types、cursors"}
    if name == "item_type":
        return {"type": "string", "enum": ["assignment", "quiz"]}
    if name == "by_module":
        return {"type": "boolean"}
    if name == 'expected_attempt':
        return {'type': 'integer', 'minimum': 0}
    if name == 'file_paths':
        return {'type': 'array', 'items': {'type': 'string', 'minLength': 1}, 'minItems': 1, 'maxItems': 20, 'uniqueItems': True}
    if name in {"payload", "cursors"}:
        return {"type": "object"}
    if name in {"course_ids", "file_ids", "file_extensions"}:
        return {"type": ["array", "null"], "items": {"type": "string"}}
    if name == "resource_types":
        return {"type": ["array", "null"], "items": {"type": "string", "enum":
                ["announcement", "assignment", "quiz", "grade", "course_grade", "file"]},
                "minItems": 1, "maxItems": 6, "uniqueItems": True}
    if name == "offset":
        return {"type": "integer", "minimum": 0}
    if name == "limit":
        return {"type": "integer", "minimum": 1, "maximum": 200 if tool == "list_files" else 50}
    if name in {"refresh_existing_content", "catalog"}:
        return {"type": "boolean"}
    if name == "layout":
        return {"type": "string", "enum": ["managed", "courseware"]}
    return (
        {"type": ["string", "null"]}
        if name in {"since", "until"}
        else {"type": "string"}
    )


def service_input(name, spec):
    required = []
    if name != "open_account_settings":
        parameters = inspect.signature(getattr(ElearningService, name)).parameters
        required = [key for key, value in parameters.items()
                    if key != "self" and value.default is inspect.Parameter.empty]
    schema = {
        "type": "object",
        "properties": {key: parameter_schema(key, name) for key in spec["params"]},
        "required": required,
        "additionalProperties": False,
    }
    if name == "list_discussions":
        schema.update({"if": {"required": ["topic_id"]},
                       "then": {"required": ["course_ids"], "properties": {"course_ids": {"maxItems": 1}}}})
    return schema


def create_server(data_dir, legacy_dir=None, user_id="local-default", *, hosted_connector=False, dsh_credentials=False,
                  cli_env=None, academic=False, read_only=False, local_account=False):
    if local_account and (cli_env or dsh_credentials or hosted_connector or legacy_dir or not academic):
        raise ValueError("--local-account 只能与独立教务服务一起使用")
    if academic and (hosted_connector or legacy_dir or not (dsh_credentials or cli_env or local_account)):
        raise ValueError("教务只读查询需要本机账号、CLI 账号或 DSH 凭据")
    if cli_env is not None and (dsh_credentials or hosted_connector or legacy_dir):
        raise ValueError("独立 CLI 账号不能与宿主凭据、托管模式或数据导入混用")
    if dsh_credentials:
        from elearning_mcp.dsh_credentials import take_environment
        raw_credentials = take_environment()
    if dsh_credentials and (hosted_connector or legacy_dir):
        raise ValueError('DSH 凭据连接不能与旧托管模式或数据导入混用')
    data_dir = Path(data_dir).expanduser().resolve()
    if not hosted_connector:
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    methods = json.loads(files("elearning_mcp").joinpath("methods.json").read_text(encoding="utf-8"))
    if hosted_connector:
        methods = {name: spec for name, spec in methods.items() if spec.get("hosted", True)}
    if dsh_credentials:
        methods = {name: spec for name, spec in methods.items() if name in (
            'list_courses', 'fetch', 'list_files', 'read_file', 'download_file', 'get_assignment', 'submit_assignment',
            'list_assignments', 'list_my_submissions', 'list_discussions')}
        methods['list_courses']['params'] = ['catalog']
    store = None
    managed = academic and not dsh_credentials
    window = None
    if managed:
        from .accounts import CampusStore
        # Only the local account window can forget saved credentials in this mode.
        methods.pop("delete_settings")
        store = CampusStore(data_dir, cli_env=cli_env)
        methods["open_account_settings"] = {"params": [], "read_only": False, "destructive": False}
    elif cli_env is not None:
        from elearning_mcp.store import ElearningStore
        store = ElearningStore(data_dir, cli_env=cli_env)
    if dsh_credentials:
        from elearning_mcp.dsh_credentials import DshCredentialStore
        store = DshCredentialStore.from_raw(data_dir, raw_credentials)
    academic_tools = {}
    if academic:
        academic_session = academics.AcademicSession()
        no_args = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        academic_tools = {key: academic_schemas.INPUTS.get(key, no_args)
                          for key in [*academics.PAGES, *academics.PUBLIC]}
        methods.update({key: {"params": list(schema["properties"]), "read_only": True}
                        for key, schema in academic_tools.items()})
    if read_only:
        methods = {name: spec for name, spec in methods.items() if spec["read_only"]}
    inputs = {name: academic_tools.get(name) or service_input(name, spec) for name, spec in methods.items()}
    outputs = output_schemas(methods, managed=managed, hosted=hosted_connector)
    validators = {name: Draft202012Validator(schema) for name, schema in outputs.items()}
    # DSH owns its tool prefix separately. Consent must not change our MCP identity.
    emblem = files("fudan_mcp").joinpath("emblem.png").read_bytes()
    icon = Icon(src="data:image/png;base64," + b64encode(emblem).decode("ascii"),
                mimeType="image/png", sizes=["128x128"])
    server = Server("fudan-mcp", version=__version__, icons=[icon])

    @server.list_tools()
    async def list_tools():
        return [
            Tool(
                name=name,
                title=TOOL_TITLES[name],
                description=DESCRIPTIONS[name],
                inputSchema=inputs[name],
                outputSchema=outputs[name],
                annotations=ToolAnnotations(
                    readOnlyHint=spec["read_only"],
                    destructiveHint=spec.get('destructive', not spec['read_only']),
                ),
            )
            for name, spec in methods.items()
        ]

    @server.call_tool(validate_input=not hosted_connector)
    async def call_tool(name, arguments):
        if name not in methods or (read_only and not methods[name]["read_only"]):
            raise ValueError("Unknown tool")
        if not isinstance(arguments, dict) or set(arguments) - set(
            methods[name]["params"]
        ):
            raise ValueError("Unknown tool parameters")
        if hosted_connector:
            if arguments:
                raise PermissionError('Hosted eLearning arguments are owned by Core')
            result = await server.request_context.session.send_request(
                HostedRequest(method='stella/elearning/invoke', params={'requestId': server.request_context.request_id}),
                Result,
            )
            value = result.model_dump(mode='json', exclude_none=True)
            return CallToolResult(content=[TextContent(type='text', text=json.dumps(value, ensure_ascii=False))],
                                  structuredContent=value)
        meta = server.request_context.meta
        scope = getattr(meta, "resourceScope", None) if meta else None
        resources = None
        if scope is not None:
            if (
                not isinstance(scope, dict)
                or scope.get("userId") != user_id
                or not isinstance(scope.get("resources"), list)
                or any(
                    not isinstance(row, dict)
                    or set(row) != {"kind", "id"}
                    or not all(
                        isinstance(value, str) and value for value in row.values()
                    )
                    for row in scope["resources"]
                )
            ):
                raise PermissionError("Invalid request resource scope")
            resources = scope["resources"]
        if name == "open_account_settings":
            nonlocal window
            if resources is not None and {"kind": "user", "id": user_id} not in resources:
                raise PermissionError("账号管理需要本人权限")
            if window and not window.done():
                return {"value": "复旦账号页面已打开。"}
            from .portal import run
            ready = asyncio.get_running_loop().create_future()
            window = asyncio.create_task(run(store, ready))
            if not await ready:
                raise RuntimeError("无法打开账号页面，请检查浏览器安装。")
            return {"value": "已打开复旦账号页面，请在本机窗口操作。"}
        cancel = threading.Event()

        def invoke():
            previous = store._stored_settings() if managed and name not in academic_tools else None
            if name in academic_tools:
                if resources is not None and {"kind": "user", "id": user_id} not in resources:
                    raise PermissionError("教务查询需要本人权限")
                value = academics.query(store, name, cancel, academic_session, **arguments)
            else:
                service = ElearningService(
                    data_dir,
                    legacy_dir=legacy_dir,
                    cancel_event=cancel,
                    user_id=user_id,
                    authorized_resources=resources,
                    store=store,
                )
                if managed and not previous.get("username") and name not in ("get_settings", "get_cursors"):
                    raise LoginRequired("尚未登录。")
                value = getattr(service, name)(**arguments)
            if previous is not None and name not in ("save_settings", "delete_settings"):
                store.check_current(previous)
            if academic and name in ("save_settings", "delete_settings"):
                with academic_session.lock:
                    academic_session.clear()
            # The low-level SDK passes explicit CallToolResult objects through.
            # Validate here to avoid client errors containing private data.
            result = {"value": value}
            try:
                text = json.dumps(result, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError):
                text = None
            if text is None or not validators[name].is_valid(result):
                if methods[name]["read_only"]:
                    return tool_error("invalid_result", "返回的数据与工具声明不一致，无法可靠读取。")
                return tool_error("write_unknown", "无法核实写入回执，请先核对原记录，避免重复提交。")
            return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=result)

        try:
            return await anyio.to_thread.run_sync(invoke, abandon_on_cancel=True)
        except Exception as error:
            cancel.set()
            if not dsh_credentials and cli_env is None and not managed:
                raise
            # Only fixed categories cross the process boundary, never raw browser errors or SSO URLs.
            messages = {
                'academic_layout': '教务返回的数据不完整或页面格式有变化，无法可靠读取。',
                'academic_term': '无法核实所选学期，请检查学期名称或学校公布范围。',
                'academic_timeout': '教务登录或页面加载超时，请在学校网站检查是否需要额外认证。',
                'academic_unavailable': '无法打开教务页面，请检查网络、学校服务及 Chromium。',
                'read_failed': '无法解析文件或识别图片，请打开原件查看。',
                'unsupported_read': '只支持 32 MB 以内的 PDF、PPTX、DOCX、文本或 8 MB 以内的 PNG、JPEG。',
                'vault_error': '请检查系统密码库访问权限。',
                'login_required': '学校登录状态无效，请重新登录。',
                'browser_unavailable': '无法启动登录浏览器，请检查系统的浏览器运行权限后重试。',
                'browser_missing': '插件缺少内置登录浏览器，请重新安装复旦校园助手。',
                'network_error': '无法连接学校服务，请检查网络或校园网连接。',
                'network_dns_error': '学校或文件服务器的网络 DNS 解析失败。请检查实际访问域名的 DNS、代理及校园网连接，不要修改审批策略。',
                'network_tls_error': '连接学校或下载服务器时 TLS 验证失败。请检查系统时间、证书及代理，不要关闭证书验证或修改审批策略。',
                'network_timeout': '连接学校或下载服务器超时。请检查网络、校园网或代理后再试，不要将超时解释为审批拒绝。',
                'network_permission_denied': '操作系统拒绝了学校网络连接，请检查防火墙或系统网络权限；这不是 DSH 审批回执。',
                'proxy_dns_fake_ip': '下载域名解析到了代理的 IPv4 或 IPv6 Fake-IP，未能取得可用的公网地址。请检查代理和公网 DNS 是否可达；这不是 DSH 审批拒绝。',
                'file_server_blocked': '下载地址解析到了本机、私网或其他非公网地址，被下载地址安全检查拦下。请检查下载域名与 DNS；不要修改 DSH 审批策略或绕过地址检查。',
                'local_file_error': '本地目标目录不可访问或文件写入失败。请检查绝对路径、父目录是否存在、目录是否为符号链接、系统目录权限及剩余空间；已有文件不会被覆盖，不要仅凭此错误认定需要开启 DSH 审批。',
                'school_access_denied': '学校或文件服务器返回 HTTP 403，拒绝访问。请检查学校账号及文件访问权限；这是服务器拒绝，不是 DSH 审批拒绝。',
                'school_file_unavailable': '学校端文件不存在、被隐藏、锁定或当前账号不可访问。请重新查询该课程的文件列表，不要修改 DSH 审批策略。',
                'school_http_error': '学校或文件服务器返回 HTTP 错误。请检查学校服务状态及该文件是否可访问；不要将其解释为本地写入审批拒绝。',
                'login_form_error': '学校登录表单未能提交，请检查认证页面是否变化。',
                'login_timeout': '学校登录未完成，可能需要验证码或额外认证；尚不能判断密码是否错误。',
                'permission_denied': 'eLearning 资源访问被拒绝，请核对账号及有效资源范围。此回执不能证明 DSH 审批被拒绝，不要仅凭此错误更改审批策略。',
                'query_failed': 'eLearning 查询未成功，请稍后重试。',
                'storage_error': 'fudan-mcp 本地数据库操作失败，请检查数据目录权限、磁盘空间及其他实例占用；保留数据库与备份，不要将此错误当作学校登录或审批拒绝。',
                'invalid_arguments': '文件路径、课程、文件或作业参数无效，请核对后重试。',
                'destination_exists': '目标文件已存在，请选择新的文件名；已有文件未被覆盖。',
                'invalid_file': '文件不可读取、格式或大小不符要求，或在上传期间发生变化。请检查普通文件、作业格式和 512 MB 大小限制。',
                'download_failed': '下载未完成或文件大小校验失败，未保存目标文件。',
                'download_incomplete': '接收文件内容时连接中断、超时或长度不足，内部重试已用完，未保存目标文件。请检查网络和代理后再试；此错误不能证明服务器文件损坏。',
                'download_size_mismatch': '完整接收后的文件大小与学校元数据不符，未保存目标文件。请核对学校标注大小、下载地址及代理响应，不要绕过校验，也不能仅凭此错误认定服务器文件损坏。',
                'download_integrity_error': '下载内容包含额外分块编码，但结构、CRC32 或解码后的大小验证失败，未保存目标文件。请检查源文件或学校下载服务，不要绕过校验。',
                'assignment_unavailable': '作业尚未开放、已经锁定或允许的提交次数已用完。',
                'unsupported_submission': '此作业不支持 Canvas 文件上传，请使用其指定的提交方式。',
                'attempt_conflict': '作业提交次数已经变化；请重新查询状态并决定是否重交，本次未提交。',
                'upload_failed': '文件上传未完成或结果无法确认，本次未提交作业；部分文件可能已上传。',
                'submission_rejected': '学校拒绝了写入请求，请检查作业状态和提交要求；部分文件可能已上传。',
                'submission_unknown': '写入请求已发送，但结果无法确认；请先查询作业状态，勿直接重试；部分文件可能已上传。',
            }
            code = ('permission_denied' if isinstance(error, PermissionError) else
                    'storage_error' if isinstance(error, sqlite3.Error) else
                    'invalid_arguments' if isinstance(error, ValueError) else getattr(error, 'code', 'query_failed'))
            if code not in messages:
                code = 'query_failed'
            message = messages[code]
            if managed and not read_only and code == "login_required":
                message = "请打开复旦账号管理完成登录。"
            if isinstance(error, DownloadSizeMismatch):
                message += f' 学校标注 {error.expected_size} 字节，实际接收 {error.actual_size} 字节。'
            return tool_error(code, message)
        except BaseException:
            cancel.set()
            raise

    return server


async def main():
    parser = argparse.ArgumentParser(description="fudan-mcp · Fudan eLearning and academic records")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--legacy-dir", type=Path)
    parser.add_argument("--user-id", default="local-default")
    parser.add_argument('--hosted-connector', action='store_true')
    parser.add_argument('--dsh-credentials', action='store_true', help='由 DSH 提供凭据，仅在内存中保存登录状态，提供查询、下载与作业文件提交')
    parser.add_argument('--cli-env', type=Path, help='独立服务复用本机 CLI .env 账号，首次使用请指定空数据目录')
    parser.add_argument('--academic', action='store_true', help='同时启用复旦教务只读工具，仅查询本人')
    parser.add_argument('--read-only', action='store_true', help='仅注册并执行只读查询，禁用管理、文件写入及作业提交')
    parser.add_argument('--local-account', action='store_true', help='使用本机账号管理页配置复旦账号')
    parser.add_argument('--account', action='store_true', help='直接打开本机账号管理页')
    args = parser.parse_args()
    if args.account:
        if args.hosted_connector or args.dsh_credentials or args.legacy_dir or args.read_only:
            parser.error("账号页面仅支持独立可管理模式")
        from .accounts import CampusStore
        from .portal import run
        await run(CampusStore(args.data_dir.expanduser().resolve(), cli_env=args.cli_env))
        return
    server = create_server(args.data_dir, args.legacy_dir, args.user_id, hosted_connector=args.hosted_connector,
                           dsh_credentials=args.dsh_credentials, cli_env=args.cli_env, academic=args.academic,
                           read_only=args.read_only, local_account=args.local_account)
    with bundled_browser_environment():
        # Reuse the process streams. A second TextIOWrapper closes their buffers
        # before the frozen bootloader performs its final flush.
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8")
        async with stdio_server(anyio.wrap_file(sys.stdin), anyio.wrap_file(sys.stdout)) as (read, write):
            await server.run(read, write, server.create_initialization_options())


def cli():
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())


if __name__ == "__main__":
    cli()
