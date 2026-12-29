> **历史归档。** 原桌面插件已停止维护。当前入口见[独立 MCP](../MCP.md)和[贡献指南](../CONTRIBUTING.md)。下文仅供历史追溯，不再执行旧版安装、测试、构建或发布流程。

<details>
<summary>旧插件原始说明</summary>

# 复旦校园助手

在 DSH 对话中查看复旦课程、作业、公告、测验、成绩和文件。支持下载课件和经授权提交文件型作业。可以独立安装，也可以配合 [Alcor](https://github.com/starpickerr/dsh-alcor-secretary) 按课程和资源类型生成简报。

复旦校园助手是 [fudan-mcp](https://github.com/starpickerr/fudan-mcp) 的 DSH 原生客户端。开发版在学校连接设置提供「本次连接允许教务查询」，复用已保存的复旦统一身份认证账号。教务可查本人课表、课程、考试、成绩、专业排名、P/NP 和培养方案进度。关闭后即撤销，重启或切换账号需重新开启。

下一大版本计划采用 `@starpickerr/dsh-fudan`。当前继续使用原安装渠道，保留已有配置和凭据。同一 Profile 只能启用一个版本。正式迁移步骤以对应版本的发行说明为准。

## 首次使用

1. 在 DSH「添加插件」输入 `@starpickerr/dsh-fudan-elearning`。保留可选依赖，系统会为 Apple 芯片的 Mac 或 Windows x64 匹配运行组件。插件自带浏览器。
2. 在插件设置里填写学工号和 eLearning 密码，点击「保存账号」和「测试连接」。凭据由 DSH 管理，请勿发送到对话。
3. 在允许该来源的主对话中问「列出我可以访问的课程」，再选一门课程查询近期作业或公告。

已有 `@alcor/elearning` 的用户请在原 Profile 中先停用旧包，再添加新包。更新同名包时直接使用 DSH 插件管理。提交作业前请核对课程、文件和当前提交次数。若结果不明，先到学校网页核实，避免重复提交。

## 版本与帮助

[0.3.0 正式版](https://github.com/starpickerr/fudan-mcp/releases/tag/plugin-v0.3.0) 适配 DSH Desktop `0.2.2-rc.5`、`0.3.0-rc.1`、`0.3.0-rc.2`。整课成绩和跨课待办、教学单元目录、临时阅读课件及公告图片识别是该版本之后的新增功能。请按所用版本核对[发布记录](https://github.com/starpickerr/fudan-mcp/releases)。

[使用与排障](https://github.com/starpickerr/dsh-fudan-elearning) · [源码和构建说明](https://github.com/starpickerr/fudan-mcp/blob/develop/plugin/GUIDE.md)

**English** — Add `@starpickerr/dsh-fudan-elearning` in DSH Desktop on an Apple Silicon Mac or Windows x64. Save your Fudan credentials in the plugin settings, test the connection and ask for your course list. Check the release notes for compatible DSH versions.

</details>
