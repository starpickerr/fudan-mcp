# fudan-mcp

独立的本地 stdio MCP 服务，使用官方 Python SDK `mcp==1.30.0`。需要 Python 3.11 或更新版本；登录使用 Playwright，还需要可用的浏览器。CLI 与 MCP 默认使用独立配置。可通过启动参数复用 CLI 账号。

## 安装与启动

在仓库目录执行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python mcp_server.py --data-dir /absolute/private/elearning --user-id local-default
```

将最后一行的 Python 路径、脚本路径和数据目录换成当前机器上的绝对路径，在 MCP 客户端中以 stdio 方式启动。`--data-dir` 是必填项；每个身份使用独立数据目录和进程。启动路径属于可信本地配置，工具调用不能覆盖它。可选 `--legacy-dir` 指向原设置目录以进行一次非破坏性读取，不删除原文件；先备份已有数据并确认来源。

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

MCP 握手名固定为 `fudan-mcp`。DSH 原生插件自行管理工具前缀，沿用 `mcp__elearning__`。详见[包名迁移计划](ROADMAP.md#下一次正式发布计划)。

## 复旦教务查询

使用同一个复旦统一身份认证账号。独立客户端在启动时加 `--academic`，配合 `--cli-env` 使用。只读教务工具不接受学号、地址或密码，无法代办选课、退课或修改 P/NP。独立服务保留原有 eLearning 工具，包括文件提交等写操作。仅把它接给受信任的本机客户端。多个客户端分别启动进程，使用各自的数据目录，指向同一个受保护的 CLI 配置。安装 Python 包后可用 `fudan-mcp`，兼容原命令 `elearning-mcp`。

| 工具 | 来源与结果 |
| --- | --- |
| list_enrollments | 默认学期的课号、学分、教师和课程考核安排 |
| get_weekly_schedule | 全周次课表，含星期、节次及原始周次地点。周一为 1，周日为 7 |
| list_exams | 考试信息页列出的考试及论文，含时间、地点、说明和学校标注的状态，使用北京时间 |
| get_transcript | 已公布的成绩、课程学分、绩点、学校汇总和有数字绩点的学分加权和 |
| get_academic_ranking | 当前专业排名、同名次人数和附近名次的分组统计，不返回同学身份 |
| get_pnp_status | P/NP 选择页的状态，是否允许与是否选中分开显示 |
| get_degree_progress | 培养方案模块审核结果，父子模块学分不能重复累加 |

教务只访问本人菜单。登录仅在复旦统一身份认证页进行。教务 Cookie 限当前进程在内存中复用，按凭据区分，进程退出后清除。eLearning 继续使用原有会话管理。额外认证、超时或页面变化时返回错误，不能据此认定为没有考试或没有成绩。课程成绩以教务公布为准，eLearning 作业分数单独用 fetch 查询。

DSH 原生插件「复旦校园助手」使用 DSH 凭据，保留 mcp__elearning__ 前缀兼容课程范围及简报。新版插件在学校连接设置中点击「本次连接允许教务查询」，只对当前账号和本次连接有效，关闭后禁用，重启或更换账号后重新授权。开发版使用模拟数据。不要在 DSH 中同时加载相同服务的独立副本。

## 配置与使用

在可信的本地 MCP 客户端中使用 `get_settings` 查看公开设置、`save_settings` 配置账号和课程范围；密码等秘密应通过受信任的配置界面输入，不要写入仓库或聊天。普通模式会把密码或 Token 保存在数据目录的本地 JSON 中，文件权限不是加密；请保护该目录及其备份。再使用 `list_courses`、`fetch` 和 `list_files` 查询。`sync_files` 会将所选课程文件下载到已配置且存在的目录，保留已有文件并按记录去重；执行前确认课程和输出目录。客户端应控制哪些调用者可以使用设置及写入工具，MCP 的只读提示本身不是权限控制。

`--dsh-credentials` 是兼容宿主提供凭据的另一种运行模式，开放 `list_courses`、`fetch`、`list_files`、`read_file`、`download_file`、`get_assignment`、`submit_assignment`，不与 `--legacy-dir` 或 `--hosted-connector` 混用。启动时由宿主提供 `ALCOR_ELEARNING_CREDENTIAL`，旧的 `STELLA_ELEARNING_CREDENTIAL` 仅作迁移回退；同时设置时内容必须完全一致，否则启动失败。两项都会在解析前从环境中移除。不要手工把真实密码写进启动命令。宿主插件的分发和兼容性需另行确认。

文件下载与提交的参数、大小限制、重交和结果未知时的处理见 [README](README.md#文件下载与作业提交)。DSH 模式仍不开放账号设置、游标写入或批量 sync_files 管理工具。

可使用 `.venv/bin/python -m unittest tests.test_dsh_credentials -v` 运行对应离线测试。真实登录需学校服务、可用浏览器和用户授权；离线测试不证明真实账号可用。原 CLI 仍通过 `python main.py` 使用，见 [README.md](README.md)。

## 整课查询与课件阅读

`fetch(view="grades")` 返回按课程排列的学生可见单项成绩，`fetch(view="todo")` 返回待处理和需核实的项目，含无日期与关闭状态。两者支持 course_ids、query、item_type、item_id、offset、limit。不要与时间窗、资源类型或增量游标混用。简报仍使用原有 fetch 协议，只在保存后确认游标。作业期限变化保留前值，通知只通过同一课程的学校链接关联项目。

`list_files(by_module=true)` 按教学单元顺序列出文件及所有归属，再附未分组文件。`read_file(course_id, file_id, offset=0)` 仅访问已授权课程的文件，原件临时保存并在调用结束后清除。每次最多返回 20,000 字符，按 next_offset 续读并核对 sha256。PDF 文本层、PPTX、DOCX、TXT、Markdown、CSV 上限 32 MiB。PNG、JPEG 上限 8 MiB。macOS 使用 Vision，Windows 使用系统 OCR 和已安装的识别语言。生成简报时每条新增或变更的公告最多识别 4 张同课程内嵌图片，保留原始链接，外站图片不自动读取。
