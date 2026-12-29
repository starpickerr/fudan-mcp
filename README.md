# fudan-mcp

[发展计划](ROADMAP.md) · [接入指南](MCP.md) · [GitHub](https://github.com/starpickerr/fudan-mcp)

`fudan-mcp` 是独立的复旦校园服务核心。Codex、Claude Code 等客户端可以分别接入本机独立 MCP，各自管理登录和授权。教务提供个人课程、周课表、考试、成绩、专业排名、P/NP 和培养方案进度。eLearning 提供作业、公告、评分和课件。访问范围由学校账号和客户端授权共同决定。

[English](#english) · [安装与启动](MCP.md#安装与启动) · [常见问题](#常见问题) · [CLI](CLI.md) · [参与开发](CONTRIBUTING.md)

| 选择入口 | 适合的使用方式 | 账号与环境 |
| --- | --- | --- |
| [命令行助手](CLI.md) | 交互菜单、筛选课程、批量整理文件和定时同步 | Python 3.11 环境，本机 `.env` 或环境变量 |
| [独立 MCP 服务](MCP.md) | 使用 `fudan-mcp` 命令，通过 `--academic` 开启教务查询，`--read-only` 仅开放只读工具 | Python 3.11 及以上，每个身份使用单独的数据目录 |

在 Codex 中说「打开复旦账号管理」即可使用[本机登录页](MCP.md#本机账号管理)，支持记住密码或仅保存会话。已有独立教务配置无需重新登录。

保留 `elearning-mcp` 兼容命令。MCP 默认独立运行，传入 `--cli-env` 后才会读取 CLI 账号。

## 安装插件

当前使用[独立 MCP 服务](MCP.md#安装与启动)。旧版 DSH 插件已停止维护，以下历史信息仅供追溯。

<details>
<summary>历史发布与旧安装方式，已停止执行</summary>

[正式版 0.3.0](https://github.com/starpickerr/fudan-mcp/releases/tag/plugin-v0.3.0) 支持 **Apple 芯片的 Mac** 和 **Windows x64**。已验证的 DSH Desktop 版本为 `0.2.2-rc.5`、`0.3.0-rc.1`、`0.3.0-rc.2`。其他版本的兼容性尚未确认。

1. 在 DSH「添加插件」中输入主包名 `@starpickerr/dsh-fudan-elearning`。保留 npm 可选依赖，DSH 会匹配当前系统的运行组件。无需另外安装 Python 或浏览器。
2. 在插件设置中填写学工号和复旦统一身份认证密码，点击「保存账号」，再点「测试连接」。成功后会显示可访问的课程数量。请在设置里填写凭据，避免发到聊天中。
3. 在允许该插件的 DSH 主对话中问「列出我可以访问的课程」，再指定一门课程，例如「这门课最近七天发布了哪些作业和公告？请标出截止时间和原文链接」。请根据 DSH 提示核对工具和访问范围。

同名包可在插件管理中更新。若仍使用旧包 `@alcor/elearning`，请保留原 Profile，先停用旧包，再添加上面的主包。新包沿用原有业务目录和凭据键，同时启用两者可能产生重复连接。移除账号会停止后续访问，已生成的记录会保留。

</details>

### 配合 Alcor 使用

将独立 MCP 注册到本机 Codex。Alcor 各业务模块在来源管理中按已启用的工具与账号范围读取。Alcor 和 FudanMCP 分开安装与授权。关闭简报收录不影响已授权的课程查询。

<details>
<summary>历史插件连接方式，已停止执行</summary>

课程工具可以独立运行。在 Apple 芯片的 Mac 上，安装支持简报来源扩展的 [Alcor](https://github.com/starpickerr/dsh-alcor-secretary)（`@starpickerr/dsh-alcor-secretary`）后，可在简报的信息来源中选择 eLearning。可按授权课程筛选公告、作业、测验、单项成绩、课程总评和文件更新。关闭简报收录仍可在对话中查询课程。

[QQ 与微信消息通道](https://github.com/starpickerr/dsh-message-channels)（`@starpickerr/dsh-message-channels`）为独立插件，仓库需要访问权限。Alcor 和消息通道目前均面向 Apple 芯片的 Mac。eLearning 不依赖消息通道。

</details>

## 文件下载与作业提交

- 下载前指定课程、文件和完整的本地目标路径。父目录必须存在，已有文件不会被覆盖，单个文件最大 512 MB。
- 提交前核对课程、作业、截止时间、允许格式、当前提交次数和文件清单。仅支持 Canvas 原生文件上传型作业，一次 1 至 20 个本地普通文件，每个最大 512 MB。提交会改变学校记录，重交可能替换上一轮附件。
- 只有收到 `submitted` 回执才算确认提交。遇到超时或 `submission_unknown` 时，先到学校页面核对提交次数和附件，再决定是否重交。已上传但未成功提交的文件可能仍在服务器上。详见 [MCP 工具约定](MCP.md#文件操作)。

## 常见问题

| 现象 | 建议检查 |
| --- | --- |
| 添加后找不到服务 | 核对独立服务的运行路径、Python 环境、启动参数和本机客户端的注册状态 |
| 登录失败 | 在本机核对服务的账号模式、校园网页登录和网络。请勿提交含密码或登录地址的截图 |
| 连接有效，但对话里没有工具 | 核对 MCP 服务是否启用，以及当前会话是否允许使用该来源。简报和普通对话分别按各自范围读取 |
| 课程、成绩或公告不全 | 比对学校网页、账号、课程范围、资源类型和时间窗。未公布的成绩与零分含义不同。遇到部分失败，先看失败资源，再重查相应范围 |
| 下载失败 | 检查文件权限、目标目录和同名文件。域名解析或校验报错见 [下载诊断](MCP.md#下载诊断) |
| 在开发分支看到更多功能 | 核对当前连接的 `serverInfo.version` 和 `tools/list`，新会话才能反映服务的最新声明 |

## 开发进度

独立 MCP 支持下列查询。各客户端实际可用范围以 [MCP 接入指南](MCP.md) 和本次连接的工具列表为准。

- 教务可指定学期查看课表，按[校历与节次](ACADEMICS.md)核对教学日期与时间。考试、论文截止与时间未定的记录分开处理。未核实的日期、时刻和标识会保留未知状态。
- eLearning 可以查看完整可见作业清单、本人历史提交、课程讨论和站内信。查所有作业用 `list_assignments`，包括已提交、已关闭和没有截止时间的作业。查询站内信不自动标为已读。

在现有账号授权范围内，用 `--academic` 开启教务工具，按需用 `--read-only` 限制写入。整课查询、文件与公告提取说明见 [MCP 源码接口](MCP.md#整课查询与课件阅读)。教务和课程各自授权，切换账号后重新确认范围。

反馈时请提供系统架构、服务与客户端版本、脱敏错误码及复现步骤。[贡献指南](CONTRIBUTING.md)包含离线测试与提交检查。旧插件的[迁移计划](ROADMAP.md#下一次正式发布计划)仅保留历史记录。

## English

The standalone development build supports term selection, teaching calendars, class times, exam dates, assignment lists, submission history, discussions and inbox reads. See the [MCP guide](MCP.md) for the tools available to each client.

Register [the standalone local service](MCP.md#安装与启动) with Codex or another MCP client. Each client uses its own permissions. Verify each target platform independently. The [former desktop integration](https://github.com/starpickerr/fudan-mcp/releases/tag/plugin-v0.3.0) is archived.

You can query recent coursework and grades, download files and submit eligible file assignments. Check the assignment and files before approving any submission. If the status is unclear, verify the attempt on the school website before retrying. [Alcor](https://github.com/starpickerr/dsh-alcor-secretary) is optional and targets Apple Silicon Macs. Course-wide grade and to-do views, in-place material reading and announcement OCR are development features beyond the 0.3.0 release.

[CLI guide](CLI.md) · [Standalone MCP](MCP.md) · [Troubleshooting](#常见问题) · [Contributing](CONTRIBUTING.md)
