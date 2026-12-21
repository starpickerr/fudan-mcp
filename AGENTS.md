# eLearning 开发与发布

多仓检出时按需读取上级工作区的 `../AGENTS.md`（若存在且未加载）。常规开发从 develop 创建任务分支；仅适配 DSH 时从上次正式发布标签开隔离补丁分支，仍执行下述双分支核验。只更新明确授权的目标；合并或推送不代表授权发布。

**本仓特例（含预发布）：** 要发布的同一验收提交（含版本及锁文件）须已进入远端 develop 和 main。刷新后分别执行 `git merge-base --is-ancestor <发布SHA> origin/develop` 与 `git merge-base --is-ancestor <发布SHA> origin/main`。任一未通过，不推标签、不公开 GitHub Release、不发布 npm。通过后按授权用同一 SHA 打标签、构建与发布。
