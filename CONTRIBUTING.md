# 参与开发

[用户首页](README.md) · [命令行助手](CLI.md) · [独立 MCP 服务](MCP.md) · [插件构建](plugin/GUIDE.md) · [持续集成](.github/workflows/dsh-plugin.yml)

## 选择改动位置

| 目标 | 源码与测试入口 |
| --- | --- |
| 命令行菜单和同步 | [main.py](main.py)、[src](src)、[CLI 测试](tests/test_main.py) |
| 本地 stdio、教务查询 | [服务](fudan_mcp/server.py)、[教务](fudan_mcp/academics.py)、[教务测试](tests/test_academics.py) |
| eLearning 数据和文件传输 | [elearning_mcp](elearning_mcp)、[工具声明](elearning_mcp/methods.json)、[传输测试](tests/test_assignment_transfers.py) |
| DSH 插件、凭据连接与 Alcor 来源 | [插件入口](plugin/src/index.ts)、[简报来源](plugin/src/briefing-provider.js)、[来源测试](tests/briefing-provider.test.mjs) |

请基于 `develop` 创建独立分支。只修改必要的模块，并提供能够在本地复现问题的合成样例。提交前检查差异，避免带入账号、学校原文、个人目录、日志、缓存和生成的包。请在拉取请求中列明验证过的平台、宿主版本、执行命令和未覆盖范围。

## 离线测试

以下命令从仓库根目录执行。准备依赖时需要网络。测试使用隔离的模拟输入，无需配置学校账号。请保留现有配置，不要在日常账户中试验提交或重交。

建议使用 Python 3.12 和 Node.js 26，与插件构建工作流一致。Python 依赖可安装在专用虚拟环境。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest tests.test_transfer_client tests.test_assignment_transfers tests.test_dsh_credentials tests.test_aws_chunked_downloads tests.test_academics tests.test_cli_account tests.test_server_version
```

Windows 将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。以上七组是插件构建流程使用的专项测试。需要运行 CLI 与 MCP 的全部 Python 用例时，在该环境中额外安装 pytest，执行 `python -m pytest -q tests`。详细步骤见 [CLI 日志与测试](CLI.md#日志与测试)。

```sh
npm ci --prefix plugin --ignore-scripts
node --test tests/campus-identity.test.mjs tests/dev-school.test.mjs tests/briefing-provider.test.mjs tests/runtime-cache.test.mjs
```

独立测试不依赖 Alcor 工作区。编译 DSH 插件需要额外的共享源码及锁定依赖，参见 [构建指南](plugin/GUIDE.md#构建插件)。如果修改了冻结服务，核对 [服务清单](plugin/source-lock.json) 的源码摘要、版本和依赖。请保留构建校验。

## 验证与发布

插件兼容性分别在 Apple 芯片的 Mac 和 Windows x64 验证。测试插件设置时使用独立的开发 Profile。离线测试只能覆盖模拟行为，真实登录、文件传输与作业提交需要单独确认条件和授权。

发布由维护者按 [仓库发布要求](AGENTS.md) 和 [构建工作流](.github/workflows/dsh-plugin.yml) 执行。主包和平台包版本必须一致。开发分支、测试包和 GitHub 合并记录均不代表已公开发布。

## English

Branch from `develop` and include minimal synthetic reproduction steps. Use the Python and Node commands above for offline tests. Do not include credentials, school content or generated packages. Report the platforms and DSH versions tested, together with any unverified behavior. Building the plugin requires the shared Alcor sources described in the [build guide](plugin/GUIDE.md).
