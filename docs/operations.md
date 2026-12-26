# 检查和发布组件产物

## 检查组件

在 `vendors/<vendor>/<component>/` 添加 `component.toml`、`Makefile` 和 `README.md`。上游提供 `LICENSE` 文件时保留原文。清单声明组件版本、产物名和各产物类型。Makefile 为 `app-image` 实现 `app`，为 `helm-chart` 实现 `chart`。同一目标准备该类型的全部产物。 [产物输出约定](accelerator-artifacts-design.md#构建约定)

使用 `uv run --locked python scripts/components.py build <vendor>/<component>` 按 CI 的方式准备并检查组件产物。公开 CI 自动发现组件，每个组件运行独立任务。将 `Public checks passed` 设为合入所需的检查。

## 更新上游版本

更新组件时，设置 `component.toml` 的 `version`，更新构建输入。上游提供 `LICENSE` 文件时，同步为对应版本。允许通过 GHCR 公开分发的产物在清单中设置 `publish = true`；仅保留在厂商仓库的产物省略该字段，升级版本时无需再次修改。

海光组件由 Renovate 跟踪 GitHub 正式 Release。Renovate 只更新清单的 `version`，合入更新 PR 前还需更新 Makefile 中的归档 SHA-256 与上游提交。昇腾组件按 GitCode 的正式版本手动更新清单、源码 commit 和打包补丁。Dependabot 管理本仓库的 uv 依赖与 GitHub Actions。 [Renovate GitHub Releases 数据源](https://docs.renovatebot.com/modules/datasource/github-releases/)

## 发布到 GHCR

1. 合入 `main` 后，`Publish accelerator artifacts` 工作流自动检查所有声明 `publish = true` 的产物，仅构建并推送 GHCR 中尚不存在的版本；全部产物均已存在时直接跳过。将仓库变量 `GHCR_PUBLISH_ENABLED` 设为 `false` 可临时暂停发布。已有 GHCR 包需给本仓库的 Actions 授予写权限。 [GHCR 权限配置](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
2. 如需按标签或单组件触发，也可从已合入 `main` 的提交推送 `release/<厂商>/<组件>/<版本>`（或单独指定产物的 `release/<厂商>/<组件>/<版本>-artifact-<产物名>`），或在 `main` 手动运行该工作流并填入 `<厂商>/<组件>` 或发布 tag。
3. 打开运行摘要，核对每个产物的引用和 OCI digest。首次创建 GHCR 包后确认包可见性为公开，并用未登录 GHCR 的客户端拉取核对 digest，再将引用交给文档或下游同步流程。 [包可见性设置](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)

## 重试发布

工作流先一次性构建所选产物，再对每个产物的推送、校验和许可证关联独立重试，并在步骤层配合 `nick-fields/retry` 自动重试，已存在且内容一致的产物会直接复用。若远端长时间故障导致自动重试全部耗尽，从 `main` 手动运行同一工作流（`ref` 留空以补发所有未发布产物，或填入 `<厂商>/<组件>` / 原发布 tag）即可幂等续推。目标 tag 内容冲突时立即中止，核对仓库与配方后用新的组件版本发布。 [发布约定](accelerator-artifacts-design.md#发布约定)
