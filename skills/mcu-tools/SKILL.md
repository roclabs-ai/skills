---
name: mcu-tools
description: 维护 MCU / wash-panel 洗车屏项目的 LVGL 界面、FStudio 页面、Modbus 点位、资源、截图、操作日志和自动化测试。用于定位工程、检查生成结果、运行模拟器、构建韩国 O2-262 或原版程序，以及经授权的部署和启动。普通 SDK 配置和镜像问题可配合 embedded-linux-sdk。
---

# MCU 项目工具

## 先定位项目

用本技能的 [mcu_project.py](scripts/mcu_project.py) 检查用户选定的 MCU 工作树。不要从技能安装目录猜业务仓库。下面的 SKILL 指向本技能目录，MCU_REPO 指向目标工程根目录。

~~~sh
python3 "$SKILL/scripts/mcu_project.py" --repo "$MCU_REPO"
~~~

先看 ready、root、tools 和 missing_inputs。project-copy 表示项目有独立版本，继续用它并说明来源。linked 或 embedded 表示共享链接或项目内副本。缺少入口时按[安装与路径规则](references/integration.md)处理。检查项目 AGENTS.md、docs/feature-verification.md、Makefile 和本地差异。以下命令从确认过的项目根目录运行，使用 `.agents/skills/mcu-tools/scripts/` 与 `.agents/skills/mcu-tools/tests/`，不要从个人技能目录直接运行部署脚本。

按任务阅读[工具清单](references/tool-map.md)、[代码分工](references/architecture.md)或[日志查询](references/wash-log-query.md)。查询本地操作日志优先按操作类型筛选。使用 TypeSafe 自然语言查询前先确认允许发送查询内容。实机验证留在[验收清单](tests/验收清单.md)。本分发版的设备命令要求显式指定已核对的 ADB_SERIAL。

`config/product-profile.json` 的 `paths` 指定当前 FStudio 工程、页面模型、点位表、绑定资料及生成的 C/H 文件。按这个配置取路径，不凭文件夹名称选择旧工程。当前产品为 1024×600、中英西三语；具体功能范围仍以该配置和用户要求为准。

先区分用户是在了解/审查工具，还是要求实施修改。审查只读。实施时先查相关未提交差异，避免重新生成时覆盖已有工作；有无法合并的同处修改才说明冲突。工具的完整输入、输出与入口见 [工具清单](references/tool-map.md)，只读当前任务需要的分组。

## 编译韩国 O2-262 升级包

先核对项目内 `docs/local-checks.md` 中的韩国 O2-262 升级包说明，尤其是账号校验文件和 Wi-Fi 驱动。执行 `dpctl config resolve --app-repo . --probe` 查看环境与来源。用 `WRITE_USB=0 dpctl package-app-arm .` 编译、签名和校验。镜像和架构由公共工具选择，Apple Silicon 默认原生 ARM64，设备程序仍为 ARMv7 musl。构建会在同一容器内从源码编译 libmodbus，不用预先填充 `.deps`。

保留 `build/` 中的账号文件、驱动和页面资源。升级镜像后由工具按环境重新构建。更新同名 T113 ARM64 镜像时，按 SDK 平台清单同步 `config/tina-toolchain.lock` 和 `third_party/release-manifest.json` 的 `toolchain.image_archive`，验证文件校验值、容器架构与重新链接结果。只有原版四个程序的源码交付和重新链接检查需要按项目内 `docs/releasing.md` 使用固定镜像。授权编译不包括写 U 盘或部署。

## 按实际改动选择工具

| 用户要做什么 | 处理位置和入口 |
| --- | --- |
| 改手写界面的外观或行为 | 先查 `src/ui/ui.c` 等实际实现。可以直接改的内容无需重新生成页面或点位。 |
| 改由旧工程转换的页面 | 查模型来源和 [`generate_lvgl_screens.py`](scripts/generate_lvgl_screens.py) 的布局/翻译/动作转换规则；修改真正来源，再生成所需结果。整套入口是 `make generated-ui`。 |
| 改现有通信点位定义 | 改配置指定的点位表，然后 `make modbus-points` 更新 C/H。按钮与点位的对应关系也变化时，同步相关页面来源和生成结果。 |
| 增加文字或调整字体资源 | [`generate_ui_font.py`](scripts/generate_ui_font.py)；生成入口是 `make ui-font`；字体参数和检查模式先看当前脚本的 `--help`。 |
| 换图片、截图、生成点位资料或排查串口 | 按工具清单选单项入口，不顺带重新生成整个界面。 |
| 检查源数据与生成结果是否一致 | `make check-generated`。检查产品配置用 `make check-profile`；迁移覆盖情况用 `make parity-audit`。 |
| 编译原版设备程序、启动电脑模拟器或维护部署流程 | 按工具清单选择已有 Makefile 入口或技能内的 Shell 脚本，核对是在电脑执行还是部署到设备执行。 |

一个实际例子：首页启动按钮下方文字的位置由 `src/ui/ui.c` 的 `create_home_run_button()` 控制；整体按钮坐标、读写绑定则来自页面数据。先追到用户要改的具体属性，不把所有按钮改动都当成点位表改动。

生成前查看对应 Makefile 目标和脚本参数，确认输出路径；不是每次改动都运行表中的所有命令。需要直接调用生成器时，沿用当前产品配置和模型路径，不让脚本默认路径意外切回另一份资料。

## 几个会改变结果的区别

- `make modbus-points` 读取现有点位表生成代码；**`make modbus-map` 会从提取资料重新生成并覆盖点位表**。后者只用于任务确实要求的点位表重建，不能当成普通检查或编译前置步骤。
- `make generated-ui` 会重提取页面模型、生成图片、生成点位 C/H，再生成页面 C/H。已有手工修改须先追溯并合并到正确来源；只改生成后的 C 文件，后续生成可能覆盖它。
- `make check-generated` 在临时目录重建并比对，不更新仓库里的基线。检查失败时定位真实差异，不能直接改基线或配置清单来消除报错。
- 当前 `make check` 检查交叉编译器、LVGL 和 libmodbus 环境，**不是功能测试**。普通 `make` 也不会自动重新生成整套页面。SQLite 构建会调用 [`verify-sqlite.sh`](scripts/verify-sqlite.sh)。
- `make parity-strict` 会重新提取源工程，去掉产品配置已排除的页面，再和当前基线比较。它仍不等于当前产品版本的验收条件。按已确认的产品范围处理缺口，不因范围外旧功能缺失就擅自扩展产品。
- 生成资料、按钮绑定或写入审核清单，不证明真实控制板协议已经验证，也不自动赋予点位写入许可。地址、按下/松开语义、读反馈与机械完成须有对应依据。

## 验证与交付

按改动选择相关测试，现有 `make test-*` 命令继续从项目根目录运行：

| 改动 | 检查入口 |
| --- | --- |
| 页面显示、翻译或导航 | `make test-ui-smoke test-ui-all` 检查主要交互和产品配置内的中英西页面；文字绑定用 `make test-ui-label-binding`，页面状态变化加 `make test-ui-state-parity`，长时间切换相关问题用 `make test-ui-stress`。 |
| 通信、按钮指令或成功/失败反馈 | 按涉及层选择 `make test-modbus`、`make test-rtu-health test-rtu-write-results`、`make test-ui-communication test-ui-request-results test-ui-write-results`。这些模拟或主机测试不证明设备串口已验收。 |
| 设置保存、密码或报警 | 设置用 `make test-storage test-ui-storage`；密码用 `make test-password`；报警用 `make test-alarm`。 |
| 应用保存归属、启动限时、时钟等待 | `make test-app-save test-storage-start test-monotonic-wait`；检查提交成功才生效、结果只领取一次、超时线程自行清理，以及校时与虚假唤醒不延长预算。 |
| 终端业务客户端、结果输出或中断收尾 | `make test-washctl test-washctl-ui`；分别连接隔离的无界面程序和触屏模拟器，使用真实 WSS、业务代码和虚拟串口核对结果、权限、一次写入及松开。用法见仓库 `docs/washctl.md`。 |
| 操作日志写入或查询 | 写入用 `make test-operation-log test-storage-operation-log`；电脑端查询用 `python3 .agents/skills/mcu-tools/tests/test_wash_log_query.py`，后者使用临时日志和模拟返回，不要求 TypeSafe 密钥。 |
| 页面/点位生成器及项目工具 | 直接运行相关 `.agents/skills/mcu-tools/tests/test_generate_*.py` 等单项测试；生成规则变化加 `make check-generated`，配置变化用 `make test-profile check-profile`，检查器或构建依赖变化用 `make test-quality-gates`。 |

可见 UI 还要查看实际模拟器或相关页面截图，检查受影响的中英西文字和布局。`make ui-contact-sheet` 适合全页面审查，小改动优先单页；仅编译通过不能证明显示正确。资源或文档则检查实际图片、字体字符覆盖、CSV 内容或 PDF 渲染。

迁移整套工具/测试或修改共享约定时，运行 `make -k test-host` 收集各项结果；其中包含日志查询测试，`-k` 让独立检查继续执行，不把失败当成通过。迁移前后核对已有失败，并在无旧编译产物的临时副本中确认可重新构建。产品配置或页面清单已有差异时单独报告，不修改检查条件或基线来掩盖。普通局部修改不默认跑全套。

需要编译设备版本时在主机进行，保持 ARMv7/musl 和项目的 POSIX sh/Python 3.5 约束。部署是另一项操作，只有已有授权覆盖时才核实 ADB 设备并部署；不从一次本地生成推导出设备已通过验收。

向用户用简短中文说明改了什么、实际检查了什么、还缺什么证据。只有用户需要追查时再展开脚本名、参数和中间文件；不要让用户代为维护本应随代码一起修改的点位表或生成结果。
