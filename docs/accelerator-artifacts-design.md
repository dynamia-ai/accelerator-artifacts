# 加速卡组件产物分发设计

本仓库按厂商和组件管理 Kubernetes Device Plugin、硬件指标 Exporter 及其部署产物。优先搬运厂商成品，必要时复用上游打包配方。公开发布目标为 GitHub Container Registry（GHCR），公司内部的 ACR 同步由独立流程负责。

## 厂商与组件目录

`vendors/<vendor>/<component>/` 对应一个可独立更新和发布的上游组件。厂商与组件目录均使用小写短横线命名。厂商暂时只提供官方入口时，在厂商目录维护 `README.md`。接入分发时，组件目录只需增加自己的清单、构建入口和说明。

```text
vendors/
  ascend/
    npu-exporter/
      README.md
      LICENSE
      component.toml
      Makefile
      standalone.patch
  cambricon/
    README.md
  hygon/
    hcu-device-plugin/
      README.md
      LICENSE
      component.toml
      Makefile
    hcu-exporter/
      README.md
      LICENSE
      component.toml
      Makefile
```

`component.toml` 声明组件版本和任意数量的命名产物。组件版本使用 `vX.Y.Z`，仅含运行镜像的组件也可使用四段版本号。每个产物指定 `kind`，可用 `publish = true` 标记允许发布到 GHCR 的产物。`helm-chart` 对应 Helm OCI Chart，`app-image` 对应运行镜像，两种类型可以出现在同一个清单中。Chart 仅引用的外部镜像由集群直接拉取，从组件 README 查找其来源和安装条件。

```toml
version = "v1.2.3"

[artifacts.device-plugin]
kind = "helm-chart"
publish = true

[artifacts.plugin]
kind = "app-image"
publish = true

[artifacts.init]
kind = "app-image"
publish = true
```

组件 README 记录官方获取和安装方式，以及厂商明确列出的分发限制或随包要求。上游提供 `LICENSE` 文件时保留原文。组件发现和构建只依赖清单、Makefile 和 README。

## 构建约定

从组件目录运行 `make app` 准备清单中的全部运行镜像，运行 `make chart` 打包全部 Chart。组件只实现已声明类型的目标。工作流调用同一组目标。Makefile 从清单读取版本，固定上游输入并核对版本或校验和。默认输出到组件的 `dist/`，也可通过 `OUTPUT_DIR` 指定其他位置。每个产物写入以产物名命名的子目录。

| 产物类型 | 输出 |
| --- | --- |
| `helm-chart` | `<artifact>-<chart-version>.tgz`。Chart 名称等于产物名，Chart 版本是组件版本去掉前导 `v` 后的三段版本号。 |
| `app-image` | `image-source`。文件包含一行 Skopeo 源引用，例如构建目录中的 `oci:/…/image:artifact`，或者使用 digest 固定的厂商 `docker://…@sha256:…`。随镜像交付的协议副本放在同目录的 `LICENSE`。 |

厂商提供 Docker 镜像包时，先校验归档 SHA-256，再用 Skopeo 导入本地 OCI 布局。厂商提供镜像仓库时，按 digest 复制，保留多架构索引及所有平台。只有确需从源码构建时才复用上游配方，逐平台使用原生 runner，禁止使用 QEMU。Chart 脚本复用上游文件和工具，组件目录保留必要的打包补丁。

## 发布约定

合入 `main` 后，发布工作流自动检测所有标记 `publish = true` 且目标版本尚未存在于 GHCR 的产物，按组件并发矩阵构建并发布；也可从已合入 `main` 的提交推送 `release/<vendor>/<component>/<version>`（或加 `-artifact-<产物名>` 只发布单个产物）tag，或在 `main` 手动指定组件名或发布 tag 运行。同一组件的发布串行，不同组件可并行。

| 产物 | GHCR 引用 |
| --- | --- |
| 应用镜像 | `ghcr.io/dynamia-ai/<vendor>/<artifact>:<version>` |
| OCI Helm Chart | `oci://ghcr.io/dynamia-ai/<vendor>/charts/<artifact>`，以 Helm 的 `--version` 选择版本 |

路径末段使用 `component.toml` 中的产物名。单产物组件使用组件名作为产物名。公开 CI 和发布流程检查不同组件是否声明了相同的 GHCR 包路径。

发布任务先一次性准备所选产物，将 Chart 归档的成员顺序和时间戳规范化，再登录 GHCR 检查并推送目标版本。已经存在且内容一致的产物直接复用；内容不同时立即中止，不予重试。Skopeo 按 digest 保真复制镜像，Helm 推送 Chart，应用镜像输出中有 `LICENSE` 时，用 ORAS 将协议副本作为 OCI 附件关联到已发布的镜像 digest。每个产物的推送与附件关联独立自动重试，外层推送步骤同样带自动重试，无需重新构建产物。Actions 摘要在全部产物成功后记录引用、OCI digest 和协议附件引用。仅原仓库 `main` 与发布 tag 上的发布任务有 GHCR 写权限，PR 检查只准备本地产物。 [Helm OCI 规范](https://helm.sh/docs/topics/registries/) · [Skopeo 复制选项](https://github.com/containers/skopeo/blob/main/docs/skopeo-copy.1.md)

## 首版分发与厂商接入计划

| 厂商 | 规划组件与产物 | 接入条件 |
| --- | --- | --- |
| 海光 HCU | `hygon/hcu-device-plugin`、`hygon/hcu-exporter`，各 1 个应用镜像 | 使用各自的官方 `v3.0.2` Docker 镜像包。 [Device Plugin Release](https://github.com/HYGON-AI/k8s-hcu-device-plugin/releases/tag/v3.0.2) · [Exporter Release](https://github.com/HYGON-AI/hcu-exporter/releases/tag/v3.0.2) |
| 华为昇腾 | `ascend/npu-exporter`，1 个 OCI Helm Chart | 首版单独打包 MindCluster `v26.2.0` 子 Chart。集群从 AscendHub 获取应用镜像。昇腾 Device Plugin 沿用现有 Dynamia 安装入口。 |
| 天数智芯 | `iluvatar/ix-exporter`、`iluvatar/vgpu-manager`、`iluvatar/ix-device-plugin` | 优先核对 `ix-exporter` 的官方 Chart 与双架构镜像，两类产物各自审核。再评估 HAMi 路径的 vGPU Manager 与独立 Device Plugin。 [IX Exporter Release](https://github.com/Deep-Spark/ix-exporter/releases/tag/v4.3.0) |
| AMD | `amd/device-metrics-exporter`，官方应用镜像和 Chart 候选 | 核对 ROCm Exporter 成品依赖与分发条款。AMD Device Plugin 沿用 HAMi 社区版本。 [ROCm Exporter Helm 安装](https://instinct.docs.amd.com/projects/device-metrics-exporter/en/latest/installation/kubernetes-helm.html) |
| 昆仑芯 | `kunlunxin/dcxm-exporter`，官方镜像包候选 | 核对 DCXM 包格式和分发条款。TKE 的插件和 Exporter 沿用云服务安装入口。 |
| 燧原、沐曦 | `enflame/gcu-exporter`、`metax/mx-exporter` | 核对固定版本、获取方式和厂商明示的分发条件。Device Plugin 沿用厂商安装入口。 |
| 摩尔线程 | `mthreads/mtgpu-exporter`，1 个应用镜像 | 使用 KUAE v2.1.0 的官方双架构镜像索引。Device Plugin 通过 MT GPU Operator 安装。 |
| 寒武纪 | Device Plugin、MLU Exporter 的官方安装入口 | 构建需要配套驱动包，厂商目录仅提供获取与安装说明。 |
| NVIDIA、AWS Neuron、平头哥 PPU、Intel | 沿用官方镜像、Chart 或云服务安装入口 | 首版通过现有渠道获取。按明确的分发需求评估具体成品。 |
| 瀚博、壁仞、太初元碁 | 沿用 HAMi 或厂商安装入口 | 接入前先确认可获取的组件、交付方式与公开分发条件。 |

计划中的厂商在确认首个产物后创建组件目录，由清单自动加入 CI。海光的正式 GitHub Release 由 Renovate 提出版本更新，维护者同时更新归档校验和。昇腾按 GitCode 正式发布手动更新源码 commit 与打包补丁。Dependabot 只管理本仓库的工具与 GitHub Actions。
