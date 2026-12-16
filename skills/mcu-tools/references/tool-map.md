# mcu tools 工具索引

本表列出随技能分发的项目工具。脚本源文件在本技能的 [scripts/](../scripts/)，测试在 [tests/](../tests/)。项目入口是 `.agents/skills/mcu-tools/`，安装与版本选择见[路径规则](integration.md)；Makefile、测试和脚本使用当前工作树中的这一份代码，不依赖个人技能目录。根目录不另设 `scripts/`、`tools/` 或 `tests/`，常用操作仍从 Makefile 进入。以下命令在项目根目录执行。`P` 表示 `config/product-profile.json` 的 `paths.project` 指向的 FStudio 项目目录，不是一个固定的新目录。

## 先分清 Makefile 入口

| 入口 | 实际范围 | 文件变化与边界 |
| --- | --- | --- |
| `WRITE_USB=0 dpctl package-app-arm .` | 编译韩国 O2-262、签名并校验，先用 `dpctl config resolve --app-repo . --probe` 核对环境 | 按项目内的 `docs/local-checks.md`准备资源、账号文件和驱动，保留已有升级包 |
| `make check` | 检查交叉编译器、LVGL 文件、libmodbus 文件 | 仅检查构建环境；不运行功能测试，不检查生成文件是否同步 |
| `make` / `make all` | 环境检查后编译设备程序 | 写入 `build/`；不自动执行 `generated-ui` 或 `ui-font`；SQLite 首次构建或重建前校验其源码摘要 |
| `make fstudio-model` | 提取 FStudio 页面模型 | 覆盖 `screens.json` 和 `screens.md` |
| `make ui-assets` | 生成车辆和 FStudio 图片资源 | 覆盖 `vehicle_assets.c/.h`、`fstudio_assets.c/.h` |
| `make modbus-points` | 读取当前受控点位表，生成 C | 覆盖 `modbus_points.c/.h`；不刷新点位 CSV、不生成审批 |
| `make modbus-map` | 从提取 CSV 重新建立点位表 | 调用 `--refresh-map --map-only`，会覆盖 `config/modbus-map.csv`；不是普通的 C 再生成步骤 |
| `make generated-ui` | 先完成模型、图片资源、点位 C，再生成页面 C | 会覆盖上述产物及 `generated_screens.c/.h`；不会重新提取 Modbus 绑定，不会生成字体 |
| `make ui-font` | 运行当前 Makefile 中的字体生成命令 | 覆盖相应字体 C；需要 Node/npm 或当前脚本支持的本地转换器 |
| `make check-generated` | 临时再生成模型、页面 C/H、点位 C/H并比较 | 不修改仓库生成产物；不等于所有图片资源、所有字体都已核验 |
| `make check-profile` | 当前事实与已审阅产品清单比较，并核对已登记替代实现的关键入口 | 不更新基线；分别报告用户管理、权限密码、本机 Wi-Fi 与旧控制板写入状态；通过不等于功能全部完成 |
| `make test-unit` / `make SANITIZE=address test-unit` / `make SANITIZE=thread test-unit` | 核心业务、存储、串口线程、认证与 Wi-Fi 测试；后两者开启内存或线程检测 | 只用于主机；模式切换自动重建，并行模式须使用独立工作副本 |
| `make compile-commands` / `make check-warnings` / `make check-static` | 导出编译参数；对手写 C 源码执行严格警告和 cppcheck | 写入 `build/compile_commands*.json`；完整入口和依赖见 项目内的 `docs/local-checks.md` |
| `make check-release-metadata` / `make release-materials` | 检查来源与许可证；从已记录、已完成的 ARM 构建汇集程序、源码和重新链接输入 | 生成材料前核对源码、链接输入与工具链；已有输出时停止。完整步骤见 项目内的 `docs/releasing.md` |
| `make parity-audit` / `make parity-strict` | 页面/动作/绑定覆盖检查；后者要求产品范围内完整覆盖，已排除页面不算缺口 | 输出检查结果，不修复差异或批准写点 |
| `make ui-contact-sheet` | 构建 mock 模拟器并批量截图 | 写 `outputs/ui-visual-audit/`；截图不验证真实设备通信或完整交互 |
| `make modbus-diag` / `make modbus-diag-host` | 编译真实 RTU / 主机 mock 诊断程序 | 只编译；主机 mock 结果不证明串口通信正常 |
| `make deploy` | 先 `all`，再调用 `.agents/skills/mcu-tools/scripts/deploy-stack-adb.sh` | 将程序和启动脚本推送设备；这是设备部署，与本地生成分开 |

## 常用构建、部署和启动入口：14 个 Shell 脚本

这组脚本源文件统一保存在技能的 `scripts/`，其中 8 个在电脑上执行，6 个复制到设备运行。项目中的其他工具脚本也在同一目录。下列设备路径均为现有默认值，源码迁移不改变设备上的安装位置和启动方式。

### 在电脑上运行的 8 个脚本

| 脚本 | 入口与职责 |
| --- | --- |
| [`fetch-lvgl.sh`](../scripts/fetch-lvgl.sh) | `make fetch-lvgl`；按 `third_party/lvgl.commit` 的完整提交取得 LVGL，默认放入 `third_party/lvgl`；已有目录必须提交匹配且干净，失败时保留原文件。 |
| [`build-libmodbus.sh`](../scripts/build-libmodbus.sh) | 韩国版由 Make 在 dpctl 容器内用 `--in-container` 从源码编译，输出按环境隔离。原版 `make libmodbus` 使用固定镜像，默认安装到 `.deps/t113/libmodbus`。 |
| [`docker-build-device.sh`](../scripts/docker-build-device.sh) | `.agents/skills/mcu-tools/scripts/docker-build-device.sh all`；通过固定镜像入口编译原版程序，产物写入 `build/`，参数逐项传入 Make。 |
| [`run-simulator.sh`](../scripts/run-simulator.sh) | `make run-simulator`；检查依赖、编译并启动 macOS SDL2 模拟器。直接调用 `.agents/skills/mcu-tools/scripts/run-simulator.sh` 可传模拟器参数；只看界面可用 `make run-simulator-mock`。 |
| [`probe-device.sh`](../scripts/probe-device.sh) | `.agents/skills/mcu-tools/scripts/probe-device.sh`；通过 ADB 读取设备系统、内存、库和串口等信息，在电脑保存探测报告。 |
| [`deploy-adb.sh`](../scripts/deploy-adb.sh) | `.agents/skills/mcu-tools/scripts/deploy-adb.sh [产物路径]`；推送单个程序到 `/tmp/wash-panel`，随后立即在设备执行。 |
| [`deploy-stack-adb.sh`](../scripts/deploy-stack-adb.sh) | `make deploy`；推送 HMI 程序、`run-device.sh` 和 `run-stack.sh` 到 `/tmp/wash-panel`，不自动启动。 |
| [`install-persistent-adb.sh`](../scripts/install-persistent-adb.sh) | `.agents/skills/mcu-tools/scripts/install-persistent-adb.sh`；安装程序、配置和启动脚本到持久目录，设置开机入口并重启 HMI。密码按顺序取：`PASSWORD_FILE` 指定的文件 → 设备上已有的密码文件（含旧名 `tunnel-hmi` 的安装）→ 都没有时，读取芯片 ID（`sunxi_serial`），自动生成 4 个 8 位随机数字密码，先追加记录到 `PASSWORD_RECORD`（默认 `~/.wash-panel/device-passwords.csv`，权限 0600，每台一行，同一芯片 ID 以最后一行为准），再装到设备。密码处理在替换程序之前完成；芯片 ID 无效时整个安装中止，不改动设备上的程序。 |

部署和持久安装沿用项目已有的设备授权边界；授权覆盖该操作后，先核实 `adb devices` 中的目标设备，显式设置 `ADB_SERIAL`。持久开机集成仍在设备手工运行验证之后进行。

### 复制到设备运行的 6 个脚本

| 脚本源码 | 设备默认位置与职责 |
| --- | --- |
| [`run-device.sh`](../scripts/run-device.sh) | 临时部署到 `/tmp/wash-panel/run-device.sh`，持久安装到 `/opt/wash-panel/run-device.sh`；检查运行配置与凭据，设置状态和日志路径后启动 HMI。 |
| [`run-stack.sh`](../scripts/run-stack.sh) | 与 `run-device.sh` 安装在同一目录；启动 HMI、等待进程结束并处理退出清理，没有崩溃自动重启循环。 |
| [`wash-panel-init.sh`](../scripts/wash-panel-init.sh) | 持久安装为 `/etc/init.d/wash-panel`；管理开机启动、停止、重启和状态查询，调用 `/opt/wash-panel/run-stack.sh`。 |
| [`wash-time-sync-init.sh`](../scripts/wash-time-sync-init.sh) | 部署目标为 `/etc/init.d/S96wash-time-sync`；利用设备现有启动流程在后台校准网络时间并写入硬件时钟，失败后重试，成功后每 6 小时再次校准。可用 `/etc/init.d/S96wash-time-sync status` 和 `/tmp/wash-time-sync.log` 检查；使用前应确认目标设备的启动流程和网络校时工具与该设备一致。该脚本需要单独安装，持久安装入口不会自动安装它。 |
| [`legacy-restart-wrapper.sh`](../scripts/legacy-restart-wrapper.sh) | 设备已有旧入口时，持久安装程序备份并替换 `/opt/lft-water-screen/bin/restart.sh`；将旧入口调用转交给 `/etc/init.d/wash-panel start`。 |
| [`risense-ap-init.sh`](../scripts/risense-ap-init.sh)＋[`risense_ap.py`](../scripts/risense_ap.py) | 部署目标分别为 `/etc/init.d/S99risense-ap` 和 `/opt/risense-ap/apctl.py`；为独立 RTL8811CU 网卡加载已验证驱动并开启热点，只管理 `wlan1`，不操作原 Wi-Fi 的 `wlan0`。配置位于 `/etc/risense-ap`，状态和地址租约在 `/tmp/risense-ap`；入口支持 `start`、`stop`、`status`、`check`。需要单独授权安装，现有业务程序部署入口不会自动安装它。 |

### 共用容器入口与发布检查

| 工具 | 入口与职责 |
|---|---|
| [`run-tina-container.sh`](../scripts/run-tina-container.sh) | 为原版发布和重新链接读取 `config/tina-toolchain.lock`，只接受完整镜像摘要。更新锁文件时由维护者核对 SDK 平台清单和项目发布清单。脚本检查镜像与容器实际架构，选择 ARMv7 musl 工具链并在关闭网络的容器中执行传入命令。`--print` 只显示选择结果。 |
| [`release_materials.py`](../scripts/release_materials.py) | `check` 核对来源、补丁和许可证；`record` 在 ARM 编译前保存已提交源码的摘要；`package` 复核后生成完整材料；`verify` 检查已生成包的文件摘要。 |
| [`verify-release-relink.sh`](../scripts/verify-release-relink.sh) | 作为 `verify-relink.sh` 随材料包提供；只用包内对象和库重链四个程序，随后修改随包 libmodbus 的临时源码副本、重编并再次链接。 |

## 测试：按改动选择入口

本机完整检查使用 [`local-checks.sh`](../scripts/local-checks.sh)，支持 `prepare-host`、`host`、`static`、`address`、`thread`、`prepare-arm`、`arm`。具体环境、日志位置与覆盖范围见 项目内的 `docs/local-checks.md`。`test_host_build_modes.py` 检查模式切换，`test_sanitizer_runtime.py` 和 `test_check_tools.py` 用故意出错的样本确认检测有效。

依赖来源的专项入口为 `python3 .agents/skills/mcu-tools/tests/test_dependency_sources.py`，也包含在 `make test-quality-gates` 中。使用隔离的本地 Git 历史和压缩包，验证固定提交、下载失败、摘要不符、缓存差异及各构建入口的拒绝行为。

`test_tina_container.py` 验证 dpctl 依赖隔离、源码校验、受控文件保护，以及原版的固定镜像、架构检查、拉取失败与参数传递；`test_release_materials.py` 验证来源和许可原文、归档路径、发布清单、静态 ARM 产物及独立目录中的重新链接参数。两者也在 `make test-quality-gates` 中；真实编译和替换静态库的验证由本机 ARM 构建步骤执行。

所有测试都在本技能的 `tests/`，Makefile 从当前工作树调用它们；Python 测试通过共用路径模块定位项目。命令从项目根目录执行，现有 `make test-*` 名称保留。编译结果、页面测试截图和失败日志继续使用 `build/`，测试用临时文件仍按原有方式隔离。

| 检查对象 | 入口与范围 |
| --- | --- |
| 主要界面交互与三语页面 | `make test-ui-smoke test-ui-all`；后者按产品配置检查全部页面及语言的实际显示 UUID 和完整截图。截图还需按改动查看视觉效果。 |
| 界面状态与连续操作 | `make test-ui-state-parity` 核对界面状态；`make test-ui-stress` 检查反复切页等压力场景。 |
| 通信与指令结果 | `make test-modbus` 只运行核心通信及串口线程检查；RTU 健康与写入结果用 `make test-rtu-health test-rtu-write-results`；界面层用 `make test-ui-communication test-ui-request-results test-ui-write-results`。 |
| 松开与读取重试的顺序 | `make test-modbus` 包含确定性的 mock 调度测试；`make test-rtu-write-results` 同时运行真实 libmodbus 与本机虚拟串口测试，检查读取让路、按下先于松开、剩余重试次数和故障计数。逐帧证据写入 `build/architecture-round2/retry-release-after/`，不访问设备。 |
| 界面基础规则 | `make test-ui-logic` 检查密码校验、页面权限、条件、输入转换和本地状态；与串口测试分开，仍由 `test-unit` 和 `test-host` 覆盖。 |
| 设置、密码和报警 | `make test-storage test-ui-storage` 检查存储与界面接入；`make test-password` 检查密码行为和故障；`make test-alarm` 检查报警逻辑。 |
| 应用保存与等待预算 | `make test-app-save test-storage-start test-monotonic-wait` 检查单保存槽、128 槽预留、提交后生效、初始化及失败清理超时、晚到结果清理和单调条件等待；已纳入 `test-host`。测试故障注入不修改宿主机时间。 |
| 退出时的松开结果 | `make test-ui-request-results` 同时运行模拟器退出的虚拟串口检查：按住退出、松手后立即退出、ON 失败/OFF 成功、拒绝、超时和晚到回执。检查预算与进程退出总耗时分别记录。 |
| 同一通信场景的修改前后对照 | `make test-ui-result-comparison BEFORE_SIMULATOR=/旧模拟器绝对路径`；可选审阅入口，要求调用者提供封存的旧产物。真实 PTY 记录写入已接收但 OFF 回执丢失时，两版的帧序列、提示与退出码；每次写入新的 `build/architecture-round3/before-after/run-*` 目录。普通回归不依赖历史二进制。 |
| 日志写入与查询 | `make test-operation-log test-storage-operation-log` 检查记录器和存储操作记录；`python3 .agents/skills/mcu-tools/tests/test_wash_log_query.py` 检查电脑端解析、分组、筛选及模拟 API 返回，无需密钥。 |
| 生成器、配置和构建依赖 | `make test-tools` 汇总点位/页面生成、密码生成及启动/安装脚本的既有检查，由 `test-host` 覆盖；单项例子：`python3 .agents/skills/mcu-tools/tests/test_generate_modbus_map.py`；生成一致性用 `make check-generated`；配置用 `make test-profile check-profile`；检查器和构建依赖用 `make test-quality-gates`。 |
| 完整主机检查 | `make -k test-host`，包含上述功能检查、日志查询、语法与覆盖检查。独立检查继续执行，各项退出结果仍需核对；通过不代表设备验证完成。 |

整套迁移先保留改动前的检查结果，再与迁移后逐项比较；用无旧编译结果的临时副本验证路径和构建依赖。既有失败单独报告，不能删减用例、改松断言或刷新产品基线来使结果变绿。

## 生成：页面模型、LVGL 页面和点位

| 工具源文件 | 什么时候用、命令 | 输入 → 产物；容易误用的地方 |
| --- | --- | --- |
| [`extract_fstudio_screens.py`](../scripts/extract_fstudio_screens.py) | FStudio 页面、控件、文案或布局变化后；`make fstudio-model` | 项目 `HMI/Frame/**/*.wcfg`、相关图库/文字库 → 默认 `outputs/fstudio-screen-model/screens.json`、`screens.md`。可用 `--output`、`--markdown` 改路径，两份都会写。页面 JSON 是生成物。 |
| [`extract_fstudio_modbus.py`](../scripts/extract_fstudio_modbus.py) | 源项目绑定、地址或动作变化时；`python3 .agents/skills/mcu-tools/scripts/extract_fstudio_modbus.py --project "P" --output-csv /输出/points.csv --output-json /输出/bindings.json` | `ConnectInfo.cfg` 与源项目 XML → 唯一点位 CSV、详细绑定 JSON；必填两个输出路径，会覆盖同名文件。没有独立 Makefile 入口；目标路径应按 profile 的 `extract_csv`、`bindings` 核对。它不自动更新受控点位表。 |
| [`generate_modbus_map.py`](../scripts/generate_modbus_map.py) | 点位表已修改后用 `make modbus-points`；仅明确重建表时才用 `make modbus-map` | 普通模式：受控 map＋审批 CSV＋写控件语义摘要 → `src/protocol/modbus_points.c/.h`。`--refresh-map` 从提取 CSV 重新转换整张表，覆盖已有表内调整；`--map-only` 仅省略 C 输出，并不取消刷新。缺表会报错，不自动初始化。 |
| [`generate_modbus_write_review.py`](../scripts/generate_modbus_write_review.py) | 写入控件、动作或点位改变后；`make modbus-write-review` | 页面模型＋绑定 JSON＋map → `outputs/modbus-write-review/controls.csv`、`points.csv`、`summary.md`，包含当前控件语义摘要。生成审阅清单不会生成或批准 `config/modbus-write-approvals.csv`；旧批准能否继续用取决于摘要匹配。可用 `--model`、`--bindings`、`--map-csv` 和三个输出参数覆盖路径。 |
| [`generate_lvgl_screens.py`](../scripts/generate_lvgl_screens.py) | 已有最新模型/绑定时单独生成页面；`python3 .agents/skills/mcu-tools/scripts/generate_lvgl_screens.py --profile config/product-profile.json`；需要连带素材时用 `make generated-ui` | 模型 JSON＋源项目报警信息＋绑定 JSON → `src/ui/generated_screens.c/.h`，可用 `--header`、`--source` 指定输出。不要把要长期保留的改动只写进这两份 C/H；下次运行会覆盖。局部 LVGL 绘制可能由 `src/ui/ui.c` 定制，需先追踪实际显示代码。 |

## 检查：只核对，不更新基线

| 工具源文件 | 什么时候用、命令 | 输入 → 结果；检查范围 |
| --- | --- | --- |
| [`product_profile.py`](../scripts/product_profile.py) | 查询本版本采用哪个项目、模型、绑定或产物；`python3 .agents/skills/mcu-tools/scripts/product_profile.py --path project` | `config/product-profile.json` → 标准输出中的仓库相对路径；`--path` 也支持 `model`、`bindings`、`map_csv` 等。验证版本、语言、分辨率和路径格式，不写配置。Makefile 的相关变量在被引用时读取它，不能据此认定每次普通 `make` 都执行此脚本。 |
| [`check_product_profile.py`](../scripts/check_product_profile.py) | 版本范围、清单或生成规则变化后；`make check-profile` | profile＋当前源码/模型/绑定等 → 基线与替代入口检查；`--print-report` 检查通过后打印报告，对应 `docs/product-scope.md`。不会把当前变化自动登记为新基线。 |
| [`check_generated.py`](../scripts/check_generated.py) | 检查提交中的模型、页面和点位是否与输入一致；`make check-generated`，或单独 `python3 .agents/skills/mcu-tools/scripts/check_generated.py` | 使用临时目录重建并比较模型、页面 C/H、点位 C/H；差异输出到 stderr，非零退出。`--root` 可用于隔离副本，`--profile` 选择配置。不负责刷新源文件或重生成图片资源。 |
| [`audit_fstudio_parity.py`](../scripts/audit_fstudio_parity.py) | 页面、动作、条件、绑定或写入门禁变化后；`make parity-audit`；要求完整覆盖时 `make parity-strict` | 模型、源项目、绑定、map、审批和语义摘要 → 覆盖报告/退出码。`--strict` 会重新提取并去掉已排除页面，再因产品范围内未覆盖项失败；普通检查通过不能表述为全部迁移完成。 |
| [`verify-sqlite.sh`](../scripts/verify-sqlite.sh) | SQLite 来源或构建依赖变化时；`sh .agents/skills/mcu-tools/scripts/verify-sqlite.sh` | `third_party/sqlite/SHA256SUMS` 和对应源码 → 校验结果。Makefile 在构建 SQLite 静态库时调用；脚本不下载或替换 SQLite。 |
| [`prepare-libmodbus-sources.sh`](../scripts/prepare-libmodbus-sources.sh) | libmodbus 下载、缓存或来源变化时；主机和 ARM 构建共用，也可用 `sh .agents/skills/mcu-tools/scripts/prepare-libmodbus-sources.sh` 单独准备 | 官方归档＋`third_party/download/SHA256SUMS` → 校验后的源码。默认缓存位于 `build/libmodbus-3.1.12`；临时下载校验后才发布，旧源码逐文件比较，有差异则停止并保留。不编译或部署。 |

## 素材：图片、字体和截图

| 工具源文件 | 什么时候用、命令 | 输入 → 产物；覆盖与依赖 |
| --- | --- | --- |
| [`generate_vehicle_assets.py`](../scripts/generate_vehicle_assets.py) | 原始车型 PNG 变化；`make ui-assets` 或 `python3 .agents/skills/mcu-tools/scripts/generate_vehicle_assets.py "P"` | 项目 `HMI/Lib/Graphics` 的车型 PNG → `src/ui/vehicle_assets.c/.h`。`--header`、`--source` 可另指定；会覆盖输出。 |
| [`generate_fstudio_assets.py`](../scripts/generate_fstudio_assets.py) | 页面或图库中的 PNG 变化；同一 `make ui-assets`，或 `python3 .agents/skills/mcu-tools/scripts/generate_fstudio_assets.py "P"` | FStudio 页面 XML 中使用的 PNG → 去重后的 `src/ui/fstudio_assets.c/.h`。生成后的图片 ID 与摘要关联，需与页面描述符同步。 |
| [`generate_ui_font.py`](../scripts/generate_ui_font.py) | 新增字符、语言文案或首页状态字形后；`make ui-font` | 页面模型＋UI/生成器文案＋字体文件 → LVGL 字体 C，默认输出 `src/ui/ui_font_cjk_16.c`。先用 `--help` 确认当前版本支持的参数，再查 Makefile 具体生成哪些字体；不要假定所有版本都支持字体预设、覆盖检查或离线模式。生成会覆盖输出，并可能通过 npx 获取字体转换器。 |
| [`prepare-home-screen.py`](../scripts/prepare-home-screen.py) | 准备整张首页参考图资产；`python3 .agents/skills/mcu-tools/scripts/prepare-home-screen.py /输入/参考图.png` | 图片经 Pillow 缩放为 1024×600 → `assets/home-screen.rgb565`、`assets/home-screen-preview.png`；可用 `--output`、`--preview` 改路径。会覆盖默认资源；不是修改独立按钮位置的入口。 |
| [`generate-home-car-asset.py`](../scripts/generate-home-car-asset.py) | 更换手工首页车辆 PNG；`python3 .agents/skills/mcu-tools/scripts/generate-home-car-asset.py /输入/车辆.png` | PNG 原始字节 → `src/ui/home_car_asset.c/.h`，供 `home_car_asset_image()` 使用。只嵌入，不自动抠图或改尺寸；默认覆盖现有 C/H。 |
| [`framebuffer-to-png.py`](../scripts/framebuffer-to-png.py) | 已取得屏幕原始抓取文件后转换；`python3 .agents/skills/mcu-tools/scripts/framebuffer-to-png.py /输入/fb.raw /输出/screen.png` | 严格要求 1024×600×4 字节、XRGB8888/BGRX 布局 → PNG；需要 Pillow。不会抓屏或访问 `/dev/fb0`；不同实际帧缓冲格式不能直接套用。 |
| [`render_ui_contact_sheet.py`](../scripts/render_ui_contact_sheet.py) | 多页视觉回归；`make ui-contact-sheet`；其他语言可直接加 `--language en|es` | 模型＋mock 模拟器 → `outputs/ui-visual-audit/` 下总览、索引、逐页截图；存在 ffmpeg 时还生成 PNG/HTML 审阅页，否则保留 PPM。启动模拟器时禁用触摸和 Modbus。输出目录内同名文件会覆盖；用 `--output-dir` 保留不同批次/语言。 |

## 通信与访问凭据

| 工具源文件 | 什么时候用、命令 | 输入 → 结果；具体边界 |
| --- | --- | --- |
| 项目内的 `cmd/cli/` | 从终端调用已运行的业务程序；`make washctl-host` 后运行 `./build/washctl-host --help`；设备版本只构建用 `make washctl` | WSS 连接、登录和命令 → 中文或 JSON 最终结果、退出码；支持状态、目录、报警、提交、成对按住／松开与原结果查询。不会自行打开串口或启动业务程序。证书、超时和退出约定见 项目内的 `docs/washctl.md`；检查用 `make test-washctl test-washctl-ui`，不部署设备。 |
| [`modbus_diag.c`](../scripts/modbus_diag.c) | 排查点位换算或 RTU 读取；`make modbus-diag-host` 后 `./build/modbus-diag-host --list-points`；设备版本用 `make modbus-diag` 编译 | 主机 mock 产物 `build/modbus-diag-host`，真实 RTU 产物 `build/modbus-diag`。`--list-points` 只打印表；读命令需连接所选后端。`--read-coil PDU`/`--read-reg PDU` 接收协议偏移，`--read-coil-main MAIN`/`--read-reg-main MAIN` 根据地址基准换算；不得混用。只提供读诊断，没有写线圈/寄存器命令。设备构建与设备拷贝/执行是分开的步骤。 |
| [`hash_wash_passwords.py`](../scripts/hash_wash_passwords.py) | 准备明确指定的 HMI 权限密码文件；`python3 .agents/skills/mcu-tools/scripts/hash_wash_passwords.py /目标/passwords.thp` | 终端交互输入并确认 4 个等级的 4～16 位数字密码 → THP1、PBKDF2-HMAC-SHA256 文件。会以原子替换覆盖所给路径，权限 0600；不会部署文件。目标应使用明确的仓库外路径，密码不要放进命令参数或报告。`--generate --device-id <芯片ID> --record <CSV>` 改为生成随机密码并先写入记录，供安装脚本使用。 |

## 资料：功能点位表和打印版

这组工具默认读取相邻资料库 `../memory/mcu`，可用 `WASH_DOCS_DIR` 指定；它们的部分输入路径在脚本中固定，不保证跟随自定义 product profile。先读源码确认参数：PDF 工具忽略命令行参数，运行 `--help` 也会实际生成 PDF；点位表工具没有通用 `--help`，未知参数会报错。

| 工具源文件 | 什么时候用、命令 | 输入 → 产物；资料库边界 |
| --- | --- | --- |
| [`generate_page_point_matrix.py`](../scripts/generate_page_point_matrix.py) | 更新给审阅人员看的页面/动作/读回点对照；`python3 .agents/skills/mcu-tools/scripts/generate_page_point_matrix.py` | 资料库 `project-function-review/功能与点位总表.md`＋map＋页面模型＋绑定明细＋写控件清单 → `outputs/page-point-matrix/页面功能点位对照表.csv`。加 `--overwrite-markdown` 才生成/覆盖同目录的对照表、故障点位表 Markdown 副本；不会写回资料库。 |
| [`generate_page_point_pdfs.py`](../scripts/generate_page_point_pdfs.py) | 打印已审阅表格；`python3 .agents/skills/mcu-tools/scripts/generate_page_point_pdfs.py` | 资料库 `project-function-review/页面功能点位对照表.md`、`故障点位表.md` → `output/pdf/340-页面功能点位表-打印版.pdf`、`340-故障点位表-打印版.pdf`。需要 ReportLab 和脚本指定的 macOS 字体。它读资料库原表，不自动读上一工具刚生成的本地 Markdown 副本；同名 PDF 会覆盖。 |

## 日志：可选的电脑端查询

TypeSafe API 仅用于这组工具的自然语言查询模式，不是本 skill 或其他工具的依赖。

| 文件 | 什么时候用、命令 | 输入 → 结果；边界 |
| --- | --- | --- |
| [`wash_log_query.py`](../scripts/wash_log_query.py) | 找启动/暂停/复位/出厂恢复/语言切换记录；`python3 .agents/skills/mcu-tools/scripts/wash_log_query.py --operation start --log /日志/operations.jsonl` | 指定 JSONL 及默认包含的 `.1/.2` → 终端或 `--json` 报告，不改日志。`--operation` 完全离线；查询句子模式调用 TypeSafe，仅发送句子和分类说明；`--dry-run` 只打印请求。`--since`/`--until` 必须带时区。没有匹配不证明操作未发生；写入应答不证明机械动作。 |
| [`wash_log_records.py`](../scripts/wash_log_records.py) | 日志目标地址或解析/分组行为改变时维护；由上一 CLI 导入，无独立命令 | 精确目标映射、轮转日志读取、按 session＋operation_id 分组、逐阶段显示；损坏行报告后跳过，不修复原文。页面地址改变时也核对本模块映射；保留完整操作及 `operation_error`，不让单步成功掩盖其他阶段失败。 |
| [日志查询用法](wash-log-query.md) | 查看日志工具使用、参数、离线与真实服务验证区别 | 文档，不是可执行源文件；完整路径为 `.agents/skills/mcu-tools/references/wash-log-query.md`。 |

## 输出位置速查

- `src/ui/generated_screens.*`、`src/protocol/modbus_points.*`：生成的运行时描述符，改上游输入或生成逻辑后重建。
- `src/ui/*_assets.*`、`src/ui/home_car_asset.*`、`src/ui/ui_font_*.c`：图片/字体转换产物，确认真正源素材再替换。
- `outputs/` 与 `output/pdf/`：不同工具各自使用的真实输出目录，两种拼写都存在，不应凭命名相似擅自合并。
- `config/modbus-map.csv`：受控业务点位表，不是可随意丢弃的缓存；普通 `modbus-points` 读取它，`modbus-map` 刷新它。
- `config/modbus-write-approvals.csv`：独立的写入批准记录；生成器不会替你创建批准证据。
