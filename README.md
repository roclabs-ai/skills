# Skills

本仓库统一维护和分发 Codex 技能。每个技能都可以独立安装。SDK、镜像、签名密钥和设备工具由各自项目管理。

| 技能 | 用途 |
| --- | --- |
| [debug-verify](skills/debug-verify/SKILL.md) | 定位并复验故障、评估性能与存储空间，包含[网络排查清单](skills/debug-verify/references/network-diagnostics.md)、[MQTT 消息核查](skills/debug-verify/references/mqtt-diagnostics.md)、[HTTP 接口联调](skills/debug-verify/references/http-api-diagnostics.md)和[异常恢复清单](skills/debug-verify/references/interruption-recovery.md)。 |
| [engineering-review](skills/engineering-review/SKILL.md) | 只读审查架构、过度设计、[公共组件与构建依赖](skills/engineering-review/references/boundaries.md)、异常恢复和测试，按影响排序。 |
| [ui-design](skills/ui-design/SKILL.md) | 设计多套新页面，或评审、比较和优化现有界面。 |
| [eli5](skills/eli5/SKILL.md) | 可选。用大图和少量文字制作面向初学者的 HTML 图解。 |
| [azure-speech](skills/azure-speech/SKILL.md) | 可选。英语示范朗读、录音转写、跟读评分与音素纠错。见[配置与费用](skills/azure-speech/references/operations.md) |
| [source-delivery](skills/source-delivery/SKILL.md) | 筛选客户交付源码、核查依赖与敏感信息，从交付副本验证构建并整理接管说明。 |
| [release-check](skills/release-check/SKILL.md) | 评估发布条件、核实上线后的实际版本与回退结果，分开记录离线测试、实机和人工验收。 |
| [database-check](skills/database-check/SKILL.md) | 核查数据库实例、事务、结构迁移、数据一致性和备份恢复。 |
| [i18n-check](skills/i18n-check/SKILL.md) | 验收多语言资源、切换、回退、动态内容与界面截断。 |
| [qt-development](skills/qt-development/SKILL.md) | 开发桌面和嵌入式 Qt Widgets、QML 页面，追踪触摸、界面阻塞和跨线程状态。 |
| [serial-device-check](skills/serial-device-check/SKILL.md) | 核对串口、RS232、RS485 与 Modbus RTU 的原始帧、回应和恢复。 |
| [simulator-integration](skills/simulator-integration/SKILL.md) | 选择项目已有模拟器，组织本机隔离联调、故障复现与恢复验证。专用脚本和协议测试随模拟器项目维护。 |
| [device-log-analysis](skills/device-log-analysis/SKILL.md) | 离线整理设备日志时间线、缺行和异常。见[判读与限制](skills/device-log-analysis/references/events.md)。 |
| [vending-payment-check](skills/vending-payment-check/SKILL.md) | 离线核对单笔收款、交付及凭证，查阅项目文档和测试，区分已确认结果和证据缺口。 |
| [mcu-tools](skills/mcu-tools/SKILL.md) | 微控制器固件构建、内存布局、任务时序、复位核查与上板准备 |
| [embedded-linux-sdk](skills/embedded-linux-sdk/SKILL.md) | T113 和 T507 的工程初始化、Qt 交叉编译、容器诊断、T113 升级包制作与验签，以及明确要求的 TinaLinux 脚本自启检查 |

原 `tinalinux-container-workflows` 已并入 `embedded-linux-sdk`。旧项目中显式调用的名称改为 `$embedded-linux-sdk`。先检查全局与项目内安装位置，避免保留两套可被同时触发的说明。安装脚本只管理同名链接。若旧名称的链接指向本仓库，更新后它可能失效，确认新技能可用后再单独清理旧链接。

## 工程审查、发布和交付怎么选

- 想知道工程哪里难维护、哪些抽象可简化、公共工具有没有绑定客户逻辑，用 `engineering-review` 做只读审查。
- 想判断这次构建能否上线，用 `release-check` 查最终产物、验收证据和回退方案。
- 想让客户拿到源码就能接手，用 `source-delivery` 从交付副本验证。两种材料都要交付时，分别报告结果。

## 按项目选择

用 `python3 scripts/install.py --list` 查看本地可用的常规和可选技能。下面是推荐组合，安装脚本一次只链接一个，不自动启用整组。

| 使用范围 | 推荐技能 |
| --- | --- |
| 跨项目常用 | debug-verify、engineering-review、ui-design、source-delivery、release-check |
| 使用数据库的项目 | 按项目安装 database-check，用于事务、结构迁移和备份恢复验证 |
| 多语言 | i18n-check 检查语言切换、翻译和界面截断 |
| 桌面与嵌入式应用 | Qt 开发用 qt-development，T113 和 T507 构建用 embedded-linux-sdk，日志用 device-log-analysis |
| 设备通信和联调 | 串口用 serial-device-check，网络、MQTT 和 HTTP 联调用 debug-verify，需要模拟时加 simulator-integration |
| 固件 | mcu-tools，串口排查按需加 serial-device-check |
| 专项任务 | 有收款流程才选 vending-payment-check。通过 ADB 核查 TinaLinux 脚本自启用 embedded-linux-sdk |
| 可选 | 制作图解用 eli5，英语训练用 azure-speech |

原 embedded-qt 改用 qt-development，roc-simulator 改用 simulator-integration。device-autostart、device-upgrade-check、device-resource-check 分别并入 embedded-linux-sdk、release-check、debug-verify。

原 device-network-check、device-recovery-check、mqtt-check 和 api-integration-check 已并入 debug-verify。原 ui-review 和 frontend-design-directions 改用 ui-design。原 device-performance-check 和 device-storage-check 改用 debug-verify。旧链接需按来源单独核查，安装脚本不会自动改名。协作规则由 AGENTS.md 管理。原 create-plan 和模型题组分别保存在源码仓库的 `archive/create-plan.md` 和 `archive/model-knowledge-check.md`，不参与安装。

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

默认全量检查（`all`）。命令末尾可加 `common` 仅检查公共入口、初始化程序及模板，或加 `t113`、`t507` 检查公共文件、所选平台文件和对应的镜像清单记录。只有 `all` 和 `t113` 要求 dpctl。单板检查不要求另一块板的平台目录，也不校验另一块板的镜像记录。全量检查还核对整份镜像清单。

全量检查覆盖 SDK 入口、初始化程序、模板、Qt 示例、两块板的平台清单、镜像校验清单、T113 镜像重建与编译脚本和本机 dpctl 的命令帮助。文件摘要变化表示需要复核。检查具体差异，更新相关参考资料，在对应环境验证受影响的命令。确认兼容后从本仓库根目录刷新校验清单。

```sh
manifest=skills/embedded-linux-sdk/scripts/sdk.sha256
(cd "${SDK_ROOT:?}" && export LC_ALL=C && shasum -a 256 sdk scripts/init_project.py templates/app/*.tpl platforms/t113/examples/demo.pro platforms/t113/examples/main.cpp platforms/t113/examples/device-platform-release.json platforms/t507/examples/demo.pro platforms/t507/examples/main.cpp platforms/t113/platform.json platforms/t507/platform.json images/SHA256SUMS scripts/build-tina-qt-arm64-oci.sh scripts/t113-docker-build.sh platforms/t113/scripts/t113-docker-build.sh) > "$manifest.new" && mv "$manifest.new" "$manifest" &&
cp "$SDK_ROOT/images/SHA256SUMS" skills/embedded-linux-sdk/scripts/images.sha256
```

离线检查无法验证镜像内容、编译结果或签名。按改动范围验证 T113 和 T507 示例、项目构建和验包，记录实际验证的版本与范围。制包保持 `GIT_SYNC=0 WRITE_USB=0`。

发布时在已审核的提交上生成分发包。下列命令只包含 Git 已提交的文件，文件名中的提交号可用于回退。解压到独立目录后按上面的方式安装。

```sh
git archive --format=zip --prefix=skills-release/ -o "skills-$(git rev-parse --short HEAD).zip" HEAD README.md scripts skills tests
```

运行 `python3 -m unittest discover -s tests` 可在临时目录验证安装、重复执行、覆盖保护和链接迁移，检查技能文档的相对链接，并用模拟环境验证单独复制技能后能检查 SDK 文件、识别文件变化。

## 设备技能的离线联合验证

在仓库根目录使用 Python 3.10 或更高版本运行。

~~~sh
python3 -m unittest discover -s tests
python3 -m unittest discover -s skills/device-log-analysis/tests
~~~

凌飞特、商务售水机和设备平台各自在 `tests/` 维护日志规则。按各项目的 `docs/log-evidence.md` 可独立运行规则测试，无需安装 Skill。要联测通用读取器或分析本地日志，先在可信的统一仓库根目录运行 `export SKILLS_ROOT="$PWD"`，再按项目说明操作。设备平台的升级包、快照及运行进程联合验证见该项目的 `docs/testing/upgrade-check.md`。

通用模拟联调流程可独立安装。此前的 `scripts/simulator.py` 已迁到 roc-simulator 项目的 `iot-client/tools/simulator/simulator.py`。虚拟设备和协议测试见该项目的 `iot-client/tools/simulator/README.md`，本仓库的测试无需启动模拟器。

收款核查只提供通用流程。具体字段、离线复测步骤和现场验收清单见对应项目的 `docs/payment.md`。项目的自动化测试在各自的 `tests/` 中运行，无需安装此 Skill。

设备技能的[离线场景与实机验收清单](tests/device-skill-scenarios.md)用于核对技能选择和判断依据。项目的协议、设备配置和自动化测试由各自工程维护。

## 发布和运行故障如何选技能

- 发版前用 `release-check` 判断能否放行。安装后通过同一技能核实实际版本与回滚结果。异常重启后查业务任务是否重复或丢失用 `debug-verify`。
- 文件无法创建或重启后路径变化先查 `debug-verify` 的存储清单。数据库连接、事务提交、迁移和还原查 `database-check`。
- 目标服务无法连通先用 `debug-verify` 排查网络。连接成功后，根据通信方式选读同一技能里的 HTTP 接口联调或 MQTT 消息核查清单。
- 跨项目的语言切换和缺失文案查 `i18n-check`。

见[发布与运行核查验收清单](tests/release-runtime-scenarios.md)。离线测试使用合成数据，现场验收单独记录。语音技能的模拟测试另需 Python 3.11 以上及已缓存的依赖，可运行 `uv run --offline --script skills/azure-speech/tests/test_speech.py`。
