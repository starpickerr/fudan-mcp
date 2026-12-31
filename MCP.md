# fudan-mcp

[返回首页](README.md) · [本机安装](#安装与启动) · [CLI](CLI.md) · [贡献指南](CONTRIBUTING.md)

当前源码中的独立 stdio 服务与 Python 包版本均为 `1.1.0`。使用本机账号或 CLI 账号并启用教务时，共有 30 项工具，增加 `--read-only` 后保留 21 项只读工具。客户端可通过 `initialize` 的 `serverInfo.version` 核对实际服务版本，通过 `tools/list` 确认当前可用工具。原 DSH 插件与对应凭据模式只保留历史协议说明，不作为开发、安装或验收入口。

服务使用 Python SDK `mcp==1.30.0`，需要 Python 3.11 或更新版本。本机登录使用 Playwright，需要可用的浏览器。CLI 与 MCP 默认各自管理账号和数据。可通过启动参数复用 CLI 账号。

## 工具、权限和结果

| 启动方式 | 工具数量 | 边界 |
| --- | ---: | --- |
| 普通 eLearning | 21 | 课程数据、文件、传输、设置和游标 |
| `--academic` 配合 `--local-account` 或 `--cli-env` | 30 | 另有 9 项教务工具，用本机账号页管理登录和退出 |
| 上一行再加 `--read-only` | 21 | 只读查询，隐藏并拒绝账号管理、下载、提交、设置及游标写入 |
| 历史 `--dsh-credentials` | 10 | 按 DSH 授予的课程范围读取和传输，另加 `--academic` 时共 19 项 |
| 旧 `--hosted-connector` | 17 | 参数和结果对象仍由 Core 管理，保留既有工具和调用方式 |

独立服务的 `tools/list` 对每个工具提供 `inputSchema`、`outputSchema` 和读写提示。成功结果位于 `structuredContent.value`。旧客户端可继续解析 `content[0].text` 的 JSON，两个路径给出同一对象。旧托管连接透传 Core 结果对象，按其原有结构读取。失败时先检查 `isError`，查看文本错误。受管账号、CLI 账号和 DSH 的业务错误会返回包含 `error_code` 与 `message` 的 JSON 文本。参数或权限错误也可能由协议层直接报告。

- `get_settings` 的 `value.account_id` 是当前账号的服务内标识。工具列表和声明不授予访问权限。
- `list_courses` 的 `value` 是数组。按页读取的工具分别使用 `value.rows`、`value.files` 或 `value.source_items`。`fetch_source` 返回 `value.items` 与建议游标。
- `next_offset` 为整数时，沿用相同查询条件传给下一次 `offset`，为 `null` 时已到末页。若 `status` 为 `partial`，还需核对 `errors`。空页、缺失状态和失败分别处理。
- 日期、提交状态和成绩等字段可为 `null`。保留未知值，避免根据空值推算截止时间、完成状态或分数。
- 若服务结果与声明不符，只读操作返回 `invalid_result`。写入回执无法核实时会返回 `write_unknown`，请先核对原记录，避免重复提交。

## 本机账号管理

已使用 `--cli-env … --academic` 的用户可继续使用原配置，无需打开页面或重新输入密码。首次安装时可省去凭证文件，在可信的本机客户端注册以下独立服务。

```sh
codex mcp add fudan-mcp -- fudan-mcp --data-dir "$HOME/.local/share/fudan-mcp/account" --local-account --academic
```

在 Codex 中说「打开复旦账号管理」，调用无参数的 `open_account_settings`。也可用 `fudan-mcp --data-dir 同一数据目录 --account` 打开独立窗口。窗口由本机浏览器在隔离环境中显示，地址仅在该窗口有效，无需网络端口。安装完整的 Playwright Chromium 以使用有界面登录。只读连接、托管连接和 DSH 不提供此工具。

- **账号密码登录**验证 eLearning 和教务后才切换账号。勾选「记住密码」会保存到 macOS 钥匙串或 Windows 凭据管理器。下次查询先复用会话，过期时可自动登录。密码库访问失败会报错，不回退到明文保存。
- **浏览器登录**在学校统一身份认证页完成。此方式和未勾选「记住密码」的方式都只保存账号标识与业务会话，失效后需要重新登录。额外认证可能需要手动完成。
- **测试连接**会分别查询 eLearning 个人资料和教务课表。仅显示「已保存会话」时尚未核验当前连接。后台查询不会自动弹出页面。
- **退出登录**清除本机当前会话和本页保存的密码。换号后不沿用其他账号的课程、授权或文件目录。切换和退出都不会修改原 CLI 凭证文件，也不会在重启后自动重新绑定。退出前已建立的其他客户端会话需单独管理。

业务 Cookie 是敏感数据，保存在数据目录下的私有会话文件中。请限制目录和备份的访问权限。页面不提供读取密码、Cookie 或导入其他浏览器会话的入口。账号管理与查询分开，简报只使用查询工具。

## 服务图标

初始化响应的 `serverInfo.icons` 提供一个 128 × 128 的 PNG 数据 URI，客户端无需联网取图。图标随 Python 包和独立可执行程序分发；不支持图标的客户端可继续使用原有工具。

[校徽](fudan_mcp/emblem.png)取自复旦大学[标识下载页](https://www.fudan.edu.cn/fdbsxz/list.htm)的[校徽、校名及其组合](https://www.fudan.edu.cn/_upload/article/files/bf/08/728cadcb4c309a684ce1ea34a913/15ef31ee-d680-4ca7-908f-62d2fbc55559.rar)。选用 `01校徽原稿.png` 左上角的蓝色圆形校徽，等比缩小，徽内以白色衬底，外角透明。校徽权利归复旦大学所有，仅用于识别本服务所连接的学校。使用校徽不代表校方对本项目的背书。

## 安装与启动

在仓库目录执行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python mcp_server.py --data-dir /absolute/private/elearning --user-id local-default
```

在 MCP 客户端中以 stdio 方式配置最后一行，将 Python、脚本和数据目录换成本机绝对路径。Windows 的 Python 路径为 `.venv\Scripts\python.exe`。`--data-dir` 必填，每个身份使用独立的数据目录和进程。启动路径由本机配置，工具调用不能覆盖它。可选 `--legacy-dir` 指向原设置目录进行非破坏性读取，保留原文件。请先备份已有数据并确认来源。

## 在 Codex 等本地客户端复用 CLI 账号

已在 CLI 的私有 `.env` 中配置学工号与密码时，可在独立服务启动参数中加入 `--cli-env /absolute/path/to/.env`。源码安装的 `requirements.txt` 已包含 python-dotenv。通过 Python 包安装时可选用 `cli-account` 依赖组。请先安装 Playwright 的 Chromium 浏览器。以 macOS 上的 Codex 为例，在仓库根目录运行以下命令，用你自己的空目录替换示例数据目录。

```sh
.venv/bin/python -m playwright install chromium
codex mcp add fudan-mcp -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py" \
  --data-dir "$HOME/.local/share/fudan-mcp/data" --cli-env "$PWD/.env" --academic
codex mcp get fudan-mcp
```

此配置保留独立服务的全部工具，包括作业提交和账号管理。启动命令只包含路径。其他 stdio 客户端可以复用 `--` 后面的命令与参数。移除 Codex 注册可用 `codex mcp remove fudan-mcp`，本地数据会保留。

- 新数据目录首次绑定 `ELEARNING_USERNAME`，仅对默认复旦站点和同一学工号读取 `ELEARNING_PASSWORD`。CLI 的 Token 不参与绑定。MCP 单独保存账号标识、课程范围、会话 Cookie 和同步状态，请保护数据目录。
- 修改 CLI 密码时无需改客户端配置。账号变化、文件缺失时读取失败。切换身份使用新目录。此选项不能与宿主凭据、托管模式或旧数据导入混用。
- 保存课程和同步目录不会复制 CLI 密码。通过 `save_settings` 显式设置新凭据会切回普通模式，按下文规则保存。使用 `delete_settings` 解除本地绑定后，重启不会自动恢复，也不会改写 CLI 原文件。
- `list_files` 同时返回学校网页标题 `display_name` 和原始文件名 `filename`。按网页标题查找，按课程和文件 ID 下载。保存前检查目标文件名，避免把网页标题直接当成本地路径。

## Claude Code 等其他 Agent 的只读接入

从仓库安装 `python -m pip install ".[cli-account]"` 后使用同一份标准 stdio 配置。按客户端替换路径，已有账号绑定请沿用原数据目录。

```json
{
  "mcpServers": {
    "fudan-mcp": {
      "command": "/absolute/venv/bin/fudan-mcp",
      "args": ["--data-dir", "/absolute/private/client-name", "--cli-env", "/absolute/private/.env", "--academic", "--read-only"]
    }
  }
}
```

只读模式仅在服务端注册并放行读取工具。移除 `--academic` 可停用教务，移除 `--read-only` 会恢复 eLearning 的账号管理、下载和提交工具。不要向远程 Agent 上传登录文件。

MCP 握手名固定为 `fudan-mcp`。旧工具前缀 `mcp__elearning__` 仅用于辨识历史连接。

## 复旦教务查询

使用同一个复旦统一身份认证账号。独立客户端在启动时加 `--academic`，配合 `--cli-env` 或 `--local-account` 使用。只读教务工具不接受学号、地址或密码，无法代办选课、退课或修改 P/NP。独立服务默认保留原有 eLearning 工具，包括文件提交等写操作。仅把它接给受信任的本机客户端。安装 Python 包后可用 `fudan-mcp`，兼容原命令 `elearning-mcp`。

| 工具 | 来源与结果 |
| --- | --- |
| get_academic_calendar | 传入 `term`，可选 `week` 和 `weekday`。按公开校历查询教学周、假期和已核实的调课 |
| get_class_periods | 传入 `term` 和 `campus`，可选 `period` 和 `timetable`。按公开资料核对节次和时刻 |
| list_enrollments | 课号、学分、教师和课程考核安排。可选 `term`，省略时使用教务默认学期 |
| get_weekly_schedule | 可选 `term`，省略时沿用默认学期。含星期、节次、周次地点和能核实的教学日期，周一为 1，周日为 7 |
| list_exams | 默认只读考试页。显式传 `resolve_term=true` 可用本人选课核实缺失的学期，`partial=true` 时不得当作完整快照。`exams` 保留原始记录和 `identity_reason`。`events` 仅列有可靠标识及起止时间的考试，`deadlines` 仅列有可靠标识及明确截止时间的论文 |
| get_transcript | 已公布的成绩、课程学分、绩点、学校汇总和有数字绩点的学分加权和 |
| get_academic_ranking | 默认返回本人专业绩点排名及全部可见匿名分段。可选传入 `target_gpa` 模拟名次 |
| get_pnp_status | P/NP 选择页的状态，是否允许与是否选中分开显示 |
| get_degree_progress | 培养方案模块审核结果，父子模块学分不能重复累加 |

调用 `get_academic_ranking({})` 读取本人教务页面「我的绩点实时查询」。`source` 是页面名称，`total` 是页面公布的总人数，`groups` 按名次升序列出匿名分段。每组仅含校方名次 `rank`、显示绩点 `gpa` 和可见人数 `count`。显示绩点相同但校方名次不同的组分别保留。`nearby_groups` 仍按本人名次前后各 10 个位置筛选，包含与该范围相交的并列组。

只有分段无重叠、连续覆盖第 1 名至第 `total` 个位置且与本人信息一致时，`distribution_complete` 才为 `true`。若页面仅显示部分行，该标志为 `false`，人数只计可见行，`tied_including_self` 和 `last_tied_position` 为 `null`。页面数据相互矛盾时返回错误。

例如 `get_academic_ranking({"target_gpa": 3.90})` 另返回 `simulation`。目标绩点范围为 0 至 4。按当前全体的显示绩点比较，`higher_count` 为严格高于目标的人数，`equal_count` 为等于目标的人数，模拟并列名次 `rank = higher_count + 1`。计算保留当前样本，不替换本人成绩。分布不完整时 `simulation` 为 `null`。模拟结果仅供参考，无法推断校方未显示的精度或推免综合排名。

学期可使用 `2026-2027-1` 这样的代码或学校页面完整学期名。公开校历和节次在本机查询。来源、适用范围和未能核实的情况见[教务数据说明](ACADEMICS.md)。个人教务查询只访问本人菜单。登录仅在复旦统一身份认证页进行。通过本机账号页登录后，教务会话随账号隔离保存。CLI 原凭证和 DSH 模式的教务 Cookie 仅在当前进程内复用。eLearning 继续使用原有会话管理。额外认证、超时或页面变化时返回错误，不能据此认定为没有考试或没有成绩。课程成绩以教务公布为准，eLearning 作业分数单独用 fetch 查询。

本机教务和 eLearning 课程权限分别生效。连接 Alcor 时通过 Codex 注册的独立 MCP 查询，使用原有账号范围，避免重复注册。

## 配置与使用

独立教务服务使用本机页面管理账号，`save_settings` 只接受课程、目录和启用状态。仅 eLearning 普通模式可使用 `get_settings` 查看公开设置、`save_settings` 配置账号和课程范围。密码等秘密应通过受信任的配置界面输入，不要写入仓库或聊天。普通模式会把密码或 Token 保存在数据目录的本地 JSON 中，文件权限不是加密；请保护该目录及其备份。再使用 `list_courses`、`fetch` 和 `list_files` 查询。`sync_files` 会将所选课程文件下载到已配置且存在的目录，保留已有文件并按记录去重；执行前确认课程和输出目录。客户端应控制哪些调用者可以使用设置及写入工具，MCP 的只读提示本身不是权限控制。

## DSH 凭据模式

以下为历史协议记录，独立服务开发与验收不进入此模式。

`--dsh-credentials` 由兼容宿主提供凭据，开放 `list_courses`、`fetch`、`list_assignments`、`list_my_submissions`、`list_discussions`、`list_files`、`read_file`、`download_file`、`get_assignment`、`submit_assignment`。该模式与 `--legacy-dir` 和 `--hosted-connector` 互斥。启动时宿主提供 `ALCOR_ELEARNING_CREDENTIAL`，旧的 `STELLA_ELEARNING_CREDENTIAL` 仅作迁移回退。同时设置时内容必须完全一致，否则启动失败。两项都会在解析前从环境中移除。登录 Cookie 留在进程内存中，账号替换或移除后由宿主重建连接。不要手工把密码写进启动命令。正式版插件的功能以[发布说明](https://github.com/starpickerr/fudan-mcp/releases/tag/plugin-v0.3.0)为准。

DSH 凭据模式不开放站内信、账号设置、游标写入或批量 `sync_files` 管理工具。

当前离线检查见[贡献指南](CONTRIBUTING.md#离线测试)。真实登录需要学校服务、可用浏览器和用户授权。离线测试不证明真实账号可用。原 CLI 仍通过 `python main.py` 使用，见 [README.md](README.md)。

## 文件操作

`download_file(course_id, file_id, destination)` 接受文件 ID 或课程文件的 eLearning 网页链接，保存到明确指定的本地绝对文件路径，不覆盖已有文件，最大 512 MB。父目录须已存在。

`get_assignment(course_id, assignment_id)` 查询作业提交方式、允许格式、截止时间、锁定状态和自己的提交次数。`submit_assignment(course_id, assignment_id, file_paths, expected_attempt)` 将 1 至 20 个本地普通文件（每个最大 512 MB）上传并正式提交；只支持 Canvas 原生 online_upload。expected_attempt 必须为刚查询的当前次数，未提交为 0；重交须由用户明确要求，新提交可能替换上一轮附件。文件由学校返回的 HTTPS 上传目标接收，不向目标转发 Canvas 密码、Token 或 Cookie。

POST 不自动重试。只有正式回执返回 submitted 才算交作业成功；网络超时或 submission_unknown 时先查询当前次数和附件，避免重复提交。失败可能保留已上传但未提交的文件，不会自动删除远端数据。宿主负责工具调用及本地文件的用户授权，MCP 注解不构成权限控制。

## 整课查询与课件阅读

以下四项只读查询都支持 `offset` 和 `limit`，默认从 0 开始，每页 20 项，最多 50 项。结果含 `rows`、`total`、`next_offset`、`account_id`、`status` 和 `errors`。课程查询可通过 `course_ids` 选择已授权的课程。ID 使用十进制字符串。

| 工具 | 查询范围 |
| --- | --- |
| `list_assignments` | 全部可见作业，含已提交、已关闭和无截止的项目。可用 `query` 按标题筛选 |
| `list_my_submissions` | 本人可核验的历史提交及附件名称，可选 `assignment_id` |
| `list_discussions` | 讨论主题列表。指定单个课程和 `topic_id` 可读取可见回复 |
| `list_conversations` | 本人账号的未归档会话。指定 `conversation_id` 可读取会话消息。限独立本机账号范围 |

明确传入课程 ID 后，如在当前学期未找到，会继续核对该门已结束的课程是否仍可读取。省略 ID 时不会展开全部已结束课程。作业的 `completed`、`missing` 和 `redo_request` 均可为 `null`。只有评分、缺少提交依据时，完成状态保留未知。

查询本人历史时，若[批量提交](https://developerdocs.instructure.com/services/canvas/resources/submissions#method.submissions_api.for_students)的可见性标记与当前作业清单冲突，工具会舍弃该批量记录。只有作业清单另行确认本人可见且有提交时间与次数时，才核验[本人单份记录](https://developerdocs.instructure.com/services/canvas/resources/submissions#method.submissions_api.show)。单份查询须明确允许查看，且本人、课程、作业和提交信息一致。每次调用最多核验 20 份，计入整次查询的 200 次上游请求预算。

关联作业当前不可见、历史缺页或超过预算时，`status` 为 `partial`，原因见 `errors`。此时 `total` 和 `next_offset` 仅覆盖已核实的记录，空列表不能证明本人未提交。可用 `list_my_submissions(course_ids=["课程ID"], assignment_id="作业ID")` 缩小范围，两个 ID 均取自可见作业清单。

讨论和站内信查询不会标为已读或发送消息。正文按长度裁剪，检查 `text_truncated` 判断是否完整。

下面的整课视图、按教学单元列出文件和直接阅读课件属于开发分支，DSH 插件 0.3.0 尚未提供。

`fetch(view="grades")` 返回按课程排列的学生可见单项成绩，`fetch(view="todo")` 返回待处理和需核实的项目，含无日期与关闭状态。两者支持 course_ids、query、item_type、item_id、offset、limit。不要与时间窗、资源类型或增量游标混用。简报仍使用原有 fetch 协议，只在保存后确认游标。作业期限变化保留前值，通知只通过同一课程的学校链接关联项目。

`list_files(by_module=true)` 按教学单元顺序列出文件及所有归属，再附未分组文件。`read_file(course_id, file_id, offset=0)` 仅访问已授权课程的文件，原件临时保存并在调用结束后清除。每次最多返回 20,000 字符，按 next_offset 续读并核对 sha256。PDF 文本层、PPTX、DOCX、TXT、Markdown、CSV 上限 32 MiB。PNG、JPEG 上限 8 MiB。macOS 使用 Vision，Windows 使用系统 OCR 和已安装的识别语言。生成简报时每条新增或变更的公告最多识别 4 张同课程内嵌图片，保留原始链接，外站图片不自动读取。

## 下载诊断

DSH 凭据模式的失败回执保留 `error_code` 和安全的 `message`，区分网络 DNS/TLS/超时、代理 Fake-IP、非公网下载地址、本地路径、学校 HTTP 拒绝、不可用文件及实际资源权限。只输出固定提示，不回传原始异常、认证 URL 或凭据。下载地址与路径安全检查仍生效，下载不增加审批步骤；插件错误不能据此解释为宿主审批被拒绝。

`proxy_dns_fake_ip` 表示文件域名解析到 `198.18.0.0/15`；应修复代理 DNS 使该域名返回真实公网地址，而不是放行私网地址或更改审批策略。已有文件不覆盖，写入结果不确定时先核对回执，不能先删旧文件或盲目重复提交。

### OBS 分块内容兼容

部分学校 OBS 下载响应在 HTTP 传输解码后仍含 AWS 上传分块标记和 `x-amz-checksum-crc32` 尾部。文件大小不符时，下载器仅在分块结构完整、CRC32 匹配、解码后大小严格等于学校标注，且没有额外尾随数据时恢复文件内容。否则仍拒绝保存并返回 `download_integrity_error` 或 `download_size_mismatch`。正常大小的文件不转换。512 MB 上限、取消、目录安全、不覆盖已有文件与 HTTPS/公网地址检查保持有效；单文件下载与配置目录同步共用此逻辑。

格式依据：[AWS S3 trailing checksums](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity-upload.html)。当前兼容已复现的无扩展分块和 CRC32 尾部，不将其泛化为自动修改任意大小不符文件。
