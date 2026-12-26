# dsh-fudan-elearning MCP

[返回首页](README.md) · [DSH 安装](README.md#安装插件) · [CLI](CLI.md) · [贡献指南](CONTRIBUTING.md)

本文描述当前检出源码的本地 stdio MCP 服务。它使用 Python SDK `mcp==1.30.0`，需要 Python 3.11 或更新版本。登录使用 Playwright，需要可用的浏览器。CLI 与 MCP 各自管理账号和数据。只使用 DSH 插件时无需执行以下步骤。

## 安装与启动

在仓库目录执行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python mcp_server.py --data-dir /absolute/private/elearning --user-id local-default
```

在 MCP 客户端中以 stdio 方式配置最后一行，将 Python、脚本和数据目录换成本机绝对路径。Windows 的 Python 路径为 `.venv\Scripts\python.exe`。`--data-dir` 必填，每个身份使用独立的数据目录和进程。启动路径由本机配置，工具调用不能覆盖它。可选 `--legacy-dir` 指向原设置目录进行非破坏性读取，保留原文件。请先备份已有数据并确认来源。

## 配置与使用

在可信的本地 MCP 客户端中使用 `get_settings` 查看公开设置、`save_settings` 配置账号和课程范围；密码等秘密应通过受信任的配置界面输入，不要写入仓库或聊天。普通模式会把密码或 Token 保存在数据目录的本地 JSON 中，文件权限不是加密；请保护该目录及其备份。再使用 `list_courses`、`fetch` 和 `list_files` 查询。`sync_files` 会将所选课程文件下载到已配置且存在的目录，保留已有文件并按记录去重；执行前确认课程和输出目录。客户端应控制哪些调用者可以使用设置及写入工具，MCP 的只读提示本身不是权限控制。

## DSH 凭据模式

`--dsh-credentials` 由兼容宿主提供凭据，开放 `list_courses`、`fetch`、`list_files`、`read_file`、`download_file`、`get_assignment`、`submit_assignment`。该模式与 `--legacy-dir` 和 `--hosted-connector` 互斥。启动时宿主提供 `ALCOR_ELEARNING_CREDENTIAL`，旧的 `STELLA_ELEARNING_CREDENTIAL` 仅作迁移回退。同时设置时内容必须完全一致，否则启动失败。两项都会在解析前从环境中移除。登录 Cookie 留在进程内存中，账号替换或移除后由宿主重建连接。不要手工把密码写进启动命令。正式版插件的功能以[发布说明](https://github.com/starpickerr/dsh-fudan-elearning/releases/tag/plugin-v0.3.0)为准。

DSH 凭据模式不开放账号设置、游标写入或批量 `sync_files` 管理工具。

可使用 `.venv/bin/python -m unittest tests.test_dsh_credentials -v` 运行对应离线测试。真实登录需学校服务、可用浏览器和用户授权；离线测试不证明真实账号可用。原 CLI 仍通过 `python main.py` 使用，见 [README.md](README.md)。

## 文件操作

`download_file(course_id, file_id, destination)` 接受文件 ID 或课程文件的 eLearning 网页链接，保存到明确指定的本地绝对文件路径，不覆盖已有文件，最大 512 MB。父目录须已存在。

`get_assignment(course_id, assignment_id)` 查询作业提交方式、允许格式、截止时间、锁定状态和自己的提交次数。`submit_assignment(course_id, assignment_id, file_paths, expected_attempt)` 将 1 至 20 个本地普通文件（每个最大 512 MB）上传并正式提交；只支持 Canvas 原生 online_upload。expected_attempt 必须为刚查询的当前次数，未提交为 0；重交须由用户明确要求，新提交可能替换上一轮附件。文件由学校返回的 HTTPS 上传目标接收，不向目标转发 Canvas 密码、Token 或 Cookie。

POST 不自动重试。只有正式回执返回 submitted 才算交作业成功；网络超时或 submission_unknown 时先查询当前次数和附件，避免重复提交。失败可能保留已上传但未提交的文件，不会自动删除远端数据。宿主负责工具调用及本地文件的用户授权，MCP 注解不构成权限控制。

## 整课查询与课件阅读

下面的整课视图、按教学单元列出文件和直接阅读课件属于开发分支，DSH 插件 0.3.0 尚未提供。

`fetch(view="grades")` 返回按课程排列的学生可见单项成绩，`fetch(view="todo")` 返回待处理和需核实的项目，含无日期与关闭状态。两者支持 course_ids、query、item_type、item_id、offset、limit。不要与时间窗、资源类型或增量游标混用。简报仍使用原有 fetch 协议，只在保存后确认游标。作业期限变化保留前值，通知只通过同一课程的学校链接关联项目。

`list_files(by_module=true)` 按教学单元顺序列出文件及所有归属，再附未分组文件。`read_file(course_id, file_id, offset=0)` 仅访问已授权课程的文件，原件临时保存并在调用结束后清除。每次最多返回 20,000 字符，按 next_offset 续读并核对 sha256。PDF 文本层、PPTX、DOCX、TXT、Markdown、CSV 上限 32 MiB。PNG、JPEG 上限 8 MiB。macOS 使用 Vision，Windows 使用系统 OCR 和已安装的识别语言。生成简报时每条新增或变更的公告最多识别 4 张同课程内嵌图片，保留原始链接，外站图片不自动读取。

## 下载诊断

DSH 凭据模式的失败回执保留 `error_code` 和安全的 `message`，区分网络 DNS/TLS/超时、代理 Fake-IP、非公网下载地址、本地路径、学校 HTTP 拒绝、不可用文件及实际资源权限。只输出固定提示，不回传原始异常、认证 URL 或凭据。下载地址与路径安全检查仍生效，下载不增加审批步骤；插件错误不能据此解释为宿主审批被拒绝。

`proxy_dns_fake_ip` 表示文件域名解析到 `198.18.0.0/15`；应修复代理 DNS 使该域名返回真实公网地址，而不是放行私网地址或更改审批策略。已有文件不覆盖，写入结果不确定时先核对回执，不能先删旧文件或盲目重复提交。

### OBS 分块内容兼容

部分学校 OBS 下载响应在 HTTP 传输解码后仍含 AWS 上传分块标记和 `x-amz-checksum-crc32` 尾部。文件大小不符时，下载器仅在分块结构完整、CRC32 匹配、解码后大小严格等于学校标注，且没有额外尾随数据时恢复文件内容。否则仍拒绝保存并返回 `download_integrity_error` 或 `download_size_mismatch`。正常大小的文件不转换。512 MB 上限、取消、目录安全、不覆盖已有文件与 HTTPS/公网地址检查保持有效；单文件下载与配置目录同步共用此逻辑。

格式依据：[AWS S3 trailing checksums](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity-upload.html)。当前兼容已复现的无扩展分块和 CRC32 尾部，不将其泛化为自动修改任意大小不符文件。
