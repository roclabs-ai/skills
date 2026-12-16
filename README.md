# Skills

本仓库统一维护和分发 Codex 技能。每个技能都可以独立安装。SDK、镜像、签名密钥和设备工具由各自项目管理。

| 技能 | 用途 |
| --- | --- |
| [create-plan](skills/create-plan/SKILL.md) | 编写可执行的 Markdown 任务清单，按验收结果更新进度。 |
| [debug-verify](skills/debug-verify/SKILL.md) | 从故障复现到修复复验，检查同类问题。 |
| [engineering-review](skills/engineering-review/SKILL.md) | 只读审查整个工程的架构、可维护性和测试，按影响排序。 |
| [frontend-design-directions](skills/frontend-design-directions/SKILL.md) | 为新页面提供多套可独立预览的响应式设计方案。 |
| [ui-review](skills/ui-review/SKILL.md) | 核查现有界面的显示、交互与尺寸适配，按授权优化并复验。 |
| [agents](skills/agents/SKILL.md) | 按需检查项目协作约定、方案依据和表达方式。 |
| [eli5](skills/eli5/SKILL.md) | 用大图和少量文字制作面向初学者的 HTML 图解。 |
| [model-knowledge-check](skills/model-knowledge-check/SKILL.md) | 按固定题目记录模型离线回答与不确定项，不能据此认证型号或知识截止日期。 |
| [azure-speech](skills/azure-speech/SKILL.md) | 英语示范朗读、录音转写、跟读评分与音素纠错。见[配置与费用](skills/azure-speech/references/operations.md) |
| [source-delivery](skills/source-delivery/SKILL.md) | 筛选客户交付源码、核查依赖与敏感信息，从交付副本验证构建并整理接管说明。 |
| [release-check](skills/release-check/SKILL.md) | 发布前比对实际基线、候选产物、兼容条件和可执行的回退方案。 |
| [database-check](skills/database-check/SKILL.md) | 核查数据库实例、事务、结构迁移、数据一致性和备份恢复。 |
| [api-integration-check](skills/api-integration-check/SKILL.md) | 追踪 HTTP 请求、响应、异步结果、超时重试与重复执行。 |
| [i18n-check](skills/i18n-check/SKILL.md) | 验收多语言资源、切换、回退、动态内容与界面截断。 |
| [device-storage-check](skills/device-storage-check/SKILL.md) | 定位设备卷空间、文件节点、只读挂载、日志增长与落盘问题。 |
| [device-recovery-check](skills/device-recovery-check/SKILL.md) | 重建断电或崩溃前后的任务状态，核对重复、遗漏和后续可用性。 |
| [risense](skills/risense/SKILL.md) | 日森官网与后台的双语内容追踪、媒体核查、环境对比和发布前验收。命令、环境配置和测试由官网项目维护。 |
| [embedded-qt](skills/embedded-qt/SKILL.md) | 开发嵌入式 Widgets、QML 页面，追踪触摸、界面阻塞和跨线程状态。 |
| [serial-device-check](skills/serial-device-check/SKILL.md) | 核对串口、RS232、RS485 与 Modbus RTU 的原始帧、回应和恢复。 |
| [mqtt-check](skills/mqtt-check/SKILL.md) | 追踪 MQTT 订阅、投递、业务回执、离线队列和重连补发。 |
| [device-performance-check](skills/device-performance-check/SKILL.md) | 对照启动与操作耗时、CPU、内存和长期运行趋势，验证优化效果。 |
| [device-network-check](skills/device-network-check/SKILL.md) | 分层定位 Wi-Fi、以太网、地址获取、路由、解析及断线恢复问题。 |
| [roc-simulator](skills/roc-simulator/SKILL.md) | 选择项目已有模拟器，组织本机隔离联调、故障复现与恢复验证。专用脚本和协议测试随模拟器项目维护。 |
| [device-log-analysis](skills/device-log-analysis/SKILL.md) | 离线排查商务机触摸与界面延迟、凌飞特收款与打印、平台升级异常。见[证据判读](skills/device-log-analysis/references/events.md) |
| [device-upgrade-check](skills/device-upgrade-check/SKILL.md) | 对照应用包、安装回执、激活状态与运行进程，核查升级是否生效。见[验收清单](skills/device-upgrade-check/tests/验收清单.md) |
| [vending-payment-check](skills/vending-payment-check/SKILL.md) | 离线核对单笔收款、交付及凭证，查阅项目文档和测试，区分已确认结果和证据缺口。 |
| [mcu-tools](skills/mcu-tools/SKILL.md) | 嵌入式工程的目标识别、构建排查、离线验证与实机验收准备 |
| [embedded-linux-sdk](skills/embedded-linux-sdk/SKILL.md) | T113 和 T507 的工程初始化、Qt 交叉编译、容器诊断、T113 升级包制作与验签 |
| [device-autostart](skills/device-autostart/SKILL.md) | 通过 ADB 部署应用并修改 TinaLinux 开机自启。只在需要变更设备时使用 |

原 `tinalinux-container-workflows` 已并入 `embedded-linux-sdk`。旧项目中显式调用的名称改为 `$embedded-linux-sdk`。先检查全局与项目内安装位置，避免保留两套可被同时触发的说明。安装脚本只管理同名链接。若旧名称的链接指向本仓库，更新后它可能失效，确认新技能可用后再单独清理旧链接。

## 安装与更新

在克隆或解压后的仓库根目录执行。需要 Python 3 和支持符号链接的文件系统。符号链接让多个项目共用一份文件，保留仓库目录即可。

```sh
# 当前用户的所有项目
python3 scripts/install.py embedded-linux-sdk

# 或者，仅给一个项目安装。将 APP_REPO 设为项目的绝对路径
python3 scripts/install.py embedded-linux-sdk --dest "${APP_REPO:?}/.agents/skills"
```

安装其他技能时替换命令中的技能名。mcu-tools 按目标工程已有的文档和构建入口选择检查步骤。板型、协议、生成器、部署脚本和测试数据由各自工程维护。重复安装同一来源不会改动文件。遇到已有目录或其他来源的链接时，脚本会停止并显示原位置。

如果当前链接指向 SDK 仓库内的同名技能，先确认旧路径并把 `SDK_ROOT` 设为 SDK 仓库绝对路径，再执行下列迁移命令。它只切换指向指定位置的链接，保留 SDK 原文件。回退时用旧版本仓库中的安装脚本指定当前链接来源，或将链接重新指向记录的原目录。

```sh
python3 scripts/install.py embedded-linux-sdk \
  --replace-link-from "${SDK_ROOT:?}/.agents/skills/embedded-linux-sdk"
```

链接会跟随本仓库的工作区变化。多人共用时，建议链接到固定版本的独立目录。升级时先验证新版本，再用 `--replace-link-from` 指明旧技能目录切换。打开新会话检查技能名和来源。项目里的同名副本需要单独核对。

## 维护与发布

技能正文和参考资料在本仓库维护。实际命令、工具版本和镜像由对应 SDK 和 dpctl 决定。新增技能时将入口放入 `skills/<名称>/SKILL.md`，按需提供 `agents/openai.yaml`、`references/` 和 `scripts/`，并更新上表。技能专用的脚本和校验清单跟随技能一起分发。仓库根目录的 `scripts/` 只放公共工具。

工程初始化需要提供 `sdk init` 的 embedded-linux-sdk，兼容版本由下方文件摘要清单标识。旧的 `tinalinux-project-init` 调用改用 `$embedded-linux-sdk`。先验证新入口，再备份并移出旧技能目录。dpctl 是 device-platform 提供的命令行工具。SDK 或 dpctl 更新时，以及发布前，运行离线检查。

```sh
sh skills/embedded-linux-sdk/scripts/check-sdk.sh "${SDK_ROOT:?}"
```

检查覆盖 SDK 入口、初始化程序、模板、Qt 示例、两块板的平台清单、镜像校验清单、T113 镜像重建与编译脚本和本机 dpctl 的命令帮助。文件摘要变化表示需要复核。检查具体差异，更新相关参考资料，在对应环境验证受影响的命令。确认兼容后从本仓库根目录刷新校验清单。

```sh
manifest=skills/embedded-linux-sdk/scripts/sdk.sha256
(cd "${SDK_ROOT:?}" && export LC_ALL=C && shasum -a 256 sdk scripts/init_project.py templates/app/*.tpl platforms/t113/examples/demo.pro platforms/t113/examples/main.cpp platforms/t113/examples/device-platform-release.json platforms/t507/examples/demo.pro platforms/t507/examples/main.cpp platforms/t113/platform.json platforms/t507/platform.json images/SHA256SUMS scripts/build-tina-qt-arm64-oci.sh scripts/t113-docker-build.sh platforms/t113/scripts/t113-docker-build.sh) > "$manifest.new" && mv "$manifest.new" "$manifest"
```

离线检查无法验证镜像内容、编译结果或签名。按改动范围验证 T113 和 T507 示例、项目构建和验包，记录实际验证的版本与范围。制包保持 `GIT_SYNC=0 WRITE_USB=0`。

发布时在已审核的提交上生成分发包。下列命令只包含 Git 已提交的文件，文件名中的提交号可用于回退。解压到独立目录后按上面的方式安装。

```sh
git archive --format=zip --prefix=skills-release/ -o "skills-$(git rev-parse --short HEAD).zip" HEAD README.md scripts skills tests
```

运行 `python3 -m unittest discover -s tests` 可在临时目录验证安装、重复执行、覆盖保护和链接迁移，检查技能文档的相对链接，并用模拟环境验证单独复制技能后能检查 SDK 文件、识别文件变化。

## 设备技能的离线联合验证

在仓库根目录使用 Python 3.10 或更高版本运行。联合测试使用合成数据，对照日志与升级快照中的激活、回滚和实际运行状态。

~~~sh
for suite in tests skills/device-log-analysis/tests skills/device-upgrade-check/tests; do
  python3 -m unittest discover -v -s "$suite" || exit 1
done
~~~

通用模拟联调流程可独立安装。此前的 `scripts/simulator.py` 已迁到 roc-simulator 项目的 `iot-client/tools/simulator/simulator.py`。虚拟设备和协议测试见该项目的 `iot-client/tools/simulator/README.md`，本仓库的测试无需启动模拟器。

收款核查只提供通用流程。具体字段、离线复测步骤和现场验收清单见对应项目的 `docs/payment.md`。项目的自动化测试在各自的 `tests/` 中运行，无需安装此 Skill。

设备技能的[离线场景与实机验收清单](tests/device-skill-scenarios.md)用于核对技能选择和判断依据。项目的协议、设备配置和自动化测试由各自工程维护。

## 发布和运行故障如何选技能

- 发版前用 `release-check` 判断能否放行。设备安装后查版本与回滚用 `device-upgrade-check`。异常重启后查业务任务是否重复或丢失用 `device-recovery-check`。
- 文件无法创建或重启后路径变化先查 `device-storage-check`。数据库连接、事务提交、迁移和还原查 `database-check`。
- 目标服务无法连通先查 `device-network-check`。收到 HTTP 响应但业务结果异常查 `api-integration-check`。消息订阅和投递查 `mqtt-check`。
- 跨项目的语言切换和缺失文案查 `i18n-check`。日森网站内容追踪使用 `risense` 的项目入口。

见[发布与运行核查验收清单](tests/release-runtime-scenarios.md)。离线测试使用合成数据，现场验收单独记录。语音技能的模拟测试另需 Python 3.11 以上及已缓存的依赖，可运行 `uv run --offline --script skills/azure-speech/tests/test_speech.py`。
