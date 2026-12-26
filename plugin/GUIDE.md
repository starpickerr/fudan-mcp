# 复旦校园助手 · DSH 开发与安装

当前安装渠道为 `@starpickerr/dsh-fudan-elearning`。支持范围和配置见[安装说明](README.md)。下一大版本的新包 `@starpickerr/dsh-fudan` 尚未发布，迁移条件见[正式发布计划](../ROADMAP.md#下一次正式发布计划)。

DSH 管理本机复旦统一身份认证账号。插件使用原凭据键与业务目录，沿用已选课程范围和简报来源。教务查询需要本人在当前连接中开启。同一个 Profile 不同时启用新旧包。

独立 MCP 服务的用法见本仓根 README。构建插件时将 Alcor 产品仓克隆到相邻的 `dsh-alcor-secretary/` 目录，或将 `ALCOR_SOURCE` 指向 Alcor 检出目录。使用 Python 3.12 的 Conda 环境或本仓 `.venv`，从本仓根目录运行：

```text
python -m pip install --require-hashes -r requirements.lock
python -m pip install PyInstaller==6.22.3
cd plugin
npm ci
npm run pack:public
npm run pack:platform
```

仓库中的构建清单设为 private；只发布上述命令输出的归档，不从源码目录直接发布。维护者在 Apple Silicon 与 Windows x64 分别构建平台包，在 npm 公开发布两个精确版本的平台包后，再发布一份通用插件包。离线测试可用 `npm run pack:local -- /absolute/output` 生成带服务的单平台归档（不可发布）。

从 0.2.6 起，平台包把冻结服务和配套的 Chromium 一起放在 `server.tar.gz` 中，构建按 npm 的实际解包大小限制在 240 MiB 以内。首次启用时插件在当前 Profile 缓存中校验并展开这份归档，重启复用同一版本。无需安装脚本、联网下载浏览器或更改更新源；缓存与账号数据分开存放。

下载跨域课件时，正常使用系统 DNS；检测到 Fake-IP 或复旦文件域名的非公网解析时，仅将文件域名交给阿里公共 HTTPS DNS，不发送完整链接或凭据。回退连接使用校验过的公网 IP，保留系统 HTTP 代理和原域名 TLS 验证。查不到可用地址时停止下载，不修改系统 DNS 或 hosts。

## 开发环境

日常账号和凭证由正式版管理。配套 Alcor 的「设置 → 开发授权」可生成 eLearning 一次性授权码。在开发版「设置 → 开发环境」连接后，可在插件设置读取已授权课程。作业查询和申请提交在开发环境中操作，提交前须在正式版确认并选择文件。开发版不再使用旧的本地凭证配置，也不会删除已有记录。未授权时仅提供模拟操作。

## Windows 图片识别验证

Windows x64 构建使用系统 .NET Framework 4 的 C# 编译器和 WinMetadata 编译 `course-ocr.exe`，安装后直接调用系统 OCR。无需运行 PowerShell 脚本或更改执行策略。识别语言依赖已安装的系统语言包。用合成公告验证有字、无文字与失败状态，核对原图链接，日期和数字以校方原文为准。真实课程和本机离线样本分开记录。
