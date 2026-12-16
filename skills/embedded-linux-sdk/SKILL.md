---
name: embedded-linux-sdk
description: 为 T113（Tina Linux / TinaLinux）或 T507（Longan / Buildroot）选择和验证嵌入式 Linux 开发环境。用于初始化 C、C++、Python、Shell、Qt 工程或开发说明、Qt 交叉编译、排查 Docker、OrbStack 或 Apple Container 中的交叉工具链与 tina-qt、t507-qt 镜像问题，以及用全局 dpctl 整理、签名和检查 T113 升级包。可检查完整固件构建的前置条件。仅在明确要求时检查或调整经 ADB 连接的 TinaLinux 脚本自启。普通桌面 Qt 和无关容器任务无需使用。
---

# 嵌入式 Linux 开发环境

先确定要为哪块板做什么。保留当前应用的构建入口、依赖、版本和发布约定。只读分析时只看配置、代码和已有产物。`--probe` 会运行容器并编译探测程序，`verify` 会实际构建示例。

## 开机自启单独处理

仅在明确要求检查、设置、切换、恢复或禁用 TinaLinux 开机自启时读[启动检查](references/tinalinux-autostart.md)。此项仅适用于 ADB 连接和启动脚本。只查现状时不改配置，不要求先安装 SDK。普通构建、部署或升级不触发自启变更。未授权重启时保留开机验证待测。

## 定位应用和 SDK

1. 读取应用目录适用的 `AGENTS.md`、构建说明和发布配置。把应用目录的绝对路径记为 `APP_REPO`。优先采用用户指定的目标，遇到与配置不一致的情况先排查多目标配置，避免改写原目标。
2. `build_profile=t113`、`runtime_expect_abi=t113-musl` 或 Tina 的 ARMv7 musl 工具链指向 T113。T507 板级说明、Longan 工具链和对应的 Qt 工程可确认 T507。单凭 `.pro`、ARM64、Buildroot 或当前 Mac 不能确定板卡。查完仍有歧义时再询问。
3. 本技能可安装在任意位置。优先使用用户或项目指定的 SDK 根目录，其次检查已有的 `SDK_ROOT`、当前 SDK 工作区和应用同级的 `embedded-linux-sdk`。核对根目录下可执行的 `sdk` 和 `platforms/<板卡>/platform.json`。不要从技能安装目录推算 SDK 位置。多个候选冲突时核对项目记录，仍无法确定时再询问。使用已安装的 dpctl 编译已有 T113 应用无需另找 SDK 仓库。
4. 将确认的仓库绝对路径记为 `SDK_ROOT`，设 `SDK="$SDK_ROOT/sdk"`。读取所选平台的 `platform.json`，按 `target`、`loader`、`qt`、`prefix`、`images` 核对 SDK 的默认版本与产物。项目指定的 T113 覆盖值按 dpctl 实际解析结果处理。T113 的 ARM64 和 AMD64 镜像升级时都可能沿用原名。用清单中的 `manifest` 或 `config` 核对本机镜像编号，用 `images/SHA256SUMS` 核对离线归档。不要把本机路径、镜像标签或主机架构写死在新项目中。

## 初始化工程

从已确认的 SDK 运行 `"$SDK" init --help`，核实当前版本支持的类型。将 `BOARD` 设为已确认的 `t113` 或 `t507`，`KIND` 选 `c`、`cpp`、`python`、`sh`、`qt` 或 `docs-only`。

~~~sh
"$SDK" init "$BOARD" "$APP_REPO" --kind "$KIND" --dry-run
~~~

预览不落盘。用户要求创建时核实目录和冲突后去掉 `--dry-run`。已有文件默认跳过，先核对平台和构建入口是否相容。仅按明确要求覆盖或初始化 Git。旧版 SDK 缺少入口时先查平台示例，不调用已退役的初始化 Skill。

C/C++ 在匹配目标的平台环境运行 `make -n` 核对工具链，再执行 `make check && make` 并检查实际产物。Python 和 Shell 用 `make check` 检查语法，另查设备解释器。Qt 使用下表对应入口。设备参数以目标工程为准，生成脚本不授权连接或部署。

## 按任务选择入口

| 任务 | 操作 |
| --- | --- |
| T113 Qt 新建工程、编译、整理依赖、制包、验签或构建平台运行时 | 读 [T113 应用与发布](references/t113.md)。在应用目录使用全局 `dpctl`。从 SDK 调用 `"$SDK" build t113 "$APP_REPO"` 也交给它编译。 |
| T507 新建或编译 Qt 应用、检查运行库 | 读 [T507 工程](references/t507.md)。使用 `"$SDK" build t507 "$PRO"`，其中 `PRO` 是工程文件绝对路径。按该项目约定处理发布。 |
| 检查、导入或重建镜像，进入容器，排查工具异常，验证 SDK 或准备固件 | 读 [容器与固件](references/containers.md)。查看安装状态用 `"$SDK" list`，按需验证指定板卡。 |

`--arch` 选择运行编译工具的架构。Apple Silicon 默认用 ARM64，Intel 和 AMD 默认用 AMD64。两种容器生成的目标程序都由板卡决定。保留有明确用途的跨架构配置及旧版本锁定。

## 离线检查技能与 SDK 的兼容性

更新 SDK、dpctl 或发布技能时，在本技能目录运行 `sh scripts/check-sdk.sh "${SDK_ROOT:?}"`。默认检查全部。第二个参数可选 `common`、`t113`、`t507` 或 `all`。平台检查包含公共文件，只有 T113 和全量检查需要 dpctl。用同目录的 `sdk.sha256` 核对文件，并按 `images.sha256` 只比对目标板的镜像清单记录。全量检查还校验整份清单。校验失败时先复核变动。通过只说明文件与记录一致且命令入口可用，实际编译仍需单独验证。

## 核对结果

- 检查实际生成的主程序与随附库。用 `file` 和工具链里的 `readelf -hAlWdV` 核对位数、指令集、动态加载器、依赖和符号版本。静态程序没有动态加载器，结合构建记录和目标工具链核实。检查输出时避开旧产物。
- 说明目标板、选中的环境及来源、应用路径、执行入口、产物路径和实测结果。区分示例、业务程序、签名验包和实机运行。只报告实际完成的部分。
- 本地编译和制包保持 `GIT_SYNC=0`、`WRITE_USB=0`。只有用户要求对应操作时才写盘、弹盘或通过 ADB 部署，先核对目标。USB 操作留在主机。保护已有密钥、配置和同版本交付件，输出中省略敏感参数。
