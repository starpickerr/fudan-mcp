# 参与开发

[用户首页](README.md) · [命令行助手](CLI.md) · [独立 MCP 服务](MCP.md) · [仓库开发边界](AGENTS.md)

## 选择改动位置

| 目标 | 源码与测试入口 |
| --- | --- |
| 命令行菜单和同步 | [main.py](main.py)、[src](src)、[CLI 测试](tests/test_main.py) |
| 本地 stdio、教务查询 | [服务](fudan_mcp/server.py)、[教务](fudan_mcp/academics.py)、[教务测试](tests/test_academics.py) |
| MCP 工具协议 | [输出声明](fudan_mcp/output_schemas.py)、[协议测试](tests/test_tool_protocol.py) |
| eLearning 数据和文件传输 | [elearning_mcp](elearning_mcp)、[工具声明](elearning_mcp/methods.json)、[传输测试](tests/test_assignment_transfers.py) |
| 课程清单、本人历史、讨论和站内信 | [课程查询](elearning_mcp/course_readings.py)、[隔离测试](tests/test_course_readings.py) |

请基于 `develop` 创建独立分支。只修改必要的模块，并提供能够在本地复现问题的合成样例。提交前检查差异，避免带入账号、学校原文、个人目录、日志、缓存和生成的包。请在拉取请求中列明验证过的平台、服务与客户端版本、执行命令和未覆盖范围。

## 离线测试

以下命令从仓库根目录执行。准备依赖时需要网络。测试使用隔离的模拟输入，无需配置学校账号。请保留现有配置，不要在日常账户中试验提交或重交。

使用 Python 3.11 或更高版本的独立虚拟环境，按改动选择现有用例。以下示例覆盖本机教务和课程读取。文档修改只需检查相关事实和链接。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest tests.test_academic_data tests.test_exam_enrollments tests.test_course_readings
.venv/bin/python -m unittest tests.test_tool_protocol.ToolProtocol.test_synthetic_self_history_and_restriction_keep_both_response_formats
```

Windows 将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。通过独立 stdio 入口核对受影响的工具列表、读写边界、SDK 输出与旧客户端 JSON 文本。真实账号和数据不得用作自动化夹具。测试模块同时覆盖多个旧模式时，选择独立服务对应的用例。旧插件、依赖和脚本保留，不运行其构建或验收流程。

## 验证与发布

[独立服务 CI](.github/workflows/standalone-mcp.yml) 在推送到 `main`、`develop` 或 `ci/**`、向两个长期分支提交拉取请求及手动运行时触发。macOS arm64 与 Windows x64 各自使用 Python 3.12 和 [锁定依赖](requirements.lock)，用合成数据检查教务、课程读取、文件传输、账号权限和 stdio 响应。需要 Chromium 的页面用例默认跳过。工作流不打包或发布。

独立服务在 Apple 芯片的 Mac 和 Windows x64 上分开验证。交付时核对目标平台、候选摘要、安装入口、服务版本、关键权限与回退。合成验证不能代表真实登录。文件传输、作业提交及账号操作各自需要授权。

按[仓库发布要求](AGENTS.md)核对分支、服务版本和对应归档。保留已发布版本、历史标签和原有回退材料。开发分支、测试包和 GitHub 合并记录均不代表已公开发布。

## English

Branch from `develop` and include a minimal synthetic reproduction. Run focused offline checks for the standalone MCP service or CLI. Keep credentials, course content and generated packages private. Report the service version, platforms tested and any gaps. The retired desktop integration has no role in current development or delivery.
