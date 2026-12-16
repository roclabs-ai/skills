# 容器与固件

## Docker 和 OrbStack

`SDK` 指向 `$SDK_ROOT/sdk`。先确认 `docker context show` 和 `docker info` 能访问预期的服务。只启动所选的运行环境。`"$SDK" list` 逐项检查本地镜像，读取每一行的状态，退出码为零也可能显示 Docker 不可用或镜像不匹配。

| 任务 | 命令 |
| --- | --- |
| 进入所选板卡的临时容器 | `"$SDK" shell "$BOARD"` |
| 在临时工程中验证当前主机对应的工具链 | `"$SDK" verify "$BOARD"` |
| 明确要求检查两个平台的全部编译环境 | `"$SDK" verify --all` |

`BOARD` 取 `t113` 或 `t507`。单板操作可用 `--arch arm64` 或 `--arch amd64`。`--all` 单独使用。SDK 的 shell 用于诊断，默认断网。常规构建不需要特权容器、Docker 套接字或主机设备挂载。

- **镜像缺失**。查 `platforms/<板卡>/platform.json` 中 `images.<架构>.file` 对应的 `images/<板卡>/<架构>/` 归档，按 `docs/images.md` 只获取需要的 Git LFS 大文件。确认需要导入后运行 `"$SDK" load "$BOARD" --arch "$ARCH"`。脚本校验归档和镜像身份。仅当清单声明 `archive_tag` 时才按该别名处理。导入完成再查安装状态。
- **同名镜像不匹配**。比对 `docker image inspect "$IMAGE" --format '{{.Os}}/{{.Architecture}} {{.Id}}'` 与所选架构的 `manifest` 或 `config`。`sdk load` 会停止并保留现有镜像。用户要求升级时，先核对环境、归档内部标签和文件校验值，再按对应平台的维护说明操作。T113 的同名升级步骤见 `$SDK_ROOT/docs/images.md`。核对依赖旧编号的工程，保留项目已有的版本锁定。
- **维护镜像**。从 `platforms/<板卡>/docker/`、该平台 README 和 `docs/images.md` 开始。核对 `images/SHA256SUMS` 和平台清单。

## T113 镜像升级与重建

**AMD64 导入与回退**。精简后的 AMD64 镜像已是标准版。首次导入用 `"$SDK" load t113 --arch amd64`。`--compact` 仅用于 T507。当前归档只带 `tina-qt:5.12.9`，已有的 `tina-qt:latest` 和带仓库地址的标签保持原样。

同名升级时按 `docs/images.md` 的「T113 AMD64 同名升级」核对旧版编号和备份标签，先备份再导入。用 `"$SDK" verify t113 --arch amd64` 编译示例。需要回退时，核对备份编号后恢复原标签，切回匹配的旧版 SDK 再验证。

**ARM64 重建**。`scripts/build-tina-qt-arm64-oci.sh` 默认直接读取当前 AMD64 正式归档，无需找旧包或先导入 AMD64 镜像。按 `platforms/t113/docker/amd64/README.md` 准备 ARM64 编译器、Qt 主机工具包及基础环境。

- 一起提取 `arm-qt` 和 `staging_dir/target`。两个目录间的硬链接让不同路径共享同一份文件数据。若在可写容器中只需修改其中一个路径的内容，先复制出独立文件，修改后再替换该路径，避免原地写入影响其他路径。
- 使用完整工具包的 `arm-qt/bin` 和 `arm-qt/lib` 下的 `libQt5Bootstrap.a`、`libQt5QmlDevTools.a`。构建前过滤旧工具。ARM64 模板在临时阶段运行 `slim-sdk.sh`，只对 qmake 和三个 GCC 主机程序去除调试信息。保留 ARMv7 库和插件。
- 交付前备齐归档，在 SDK 根目录运行 `make check-sdk` 检查镜像各层和重建所需的硬链接。`"$SDK" verify t113 --arch arm64` 会检查 12 个 Qt 工具、两份 ARM64 静态库和旧目录，直接运行 qmake，并验证带调试信息的 C/C++ 程序和链接时优化。

**应用排查**。`sdk shell` 和 `verify` 使用 SDK 清单中的 Docker 镜像。另按 [T113 应用与发布](t113.md) 核对 dpctl 实际选用的镜像。旧入口 `scripts/t113-docker-build.sh` 保留编译诊断用途。

若 T113 应用锁定了其他 Docker 镜像，先按 dpctl 的探测结果核对 `IMAGE` 与 `PLATFORM`。需要交互排错时，用下列命令进入该镜像，检查 `uname -m`、编译器和 Qt 工具。退出后回到应用构建入口。

```sh
docker run --rm --pull=never --network none --platform "$PLATFORM" -it "$IMAGE" /bin/sh
```

## T507 精简版的制作和导入

`"$SDK" list` 和 `"$SDK" verify --all` 只覆盖四个标准环境。精简版单独检查。先确定编译主机架构 `ARCH`，再查看 `"$SDK" list --compact` 对应行。

- **未生成**。如果有同版本 SDK 制作的可信精简包，核对 `$SDK_ROOT/out/t507-compact/$ARCH/` 下的 `.tar` 和 `image.json` 是否齐全。需要制作时，先准备这个架构的标准归档，再运行 `"$SDK" compact t507 --arch "$ARCH"`。已有目录会被保留，遇到缺项先查明原因。
- **未安装**。运行 `"$SDK" load t507 --arch "$ARCH" --compact`。记录无效或镜像不匹配时，先核对来源、标签和镜像编号，保留现有文件。
- **已安装**。运行 `"$SDK" verify t507 --arch "$ARCH" --compact`，按[T507 工程](t507.md)编译。诊断时可用 `"$SDK" shell t507 --arch "$ARCH" --compact`。部分相同文件共用底层数据，避免在可写容器中原地修改 SDK 文件。

## T113 使用 Apple Container

Docker 和 Apple Container 分别管理本地镜像。用户指定 Apple Container，或 Docker 不适用且该环境可用时，检查 `container system status`、`container image list` 和实际镜像名。缺少镜像并已核实兼容的 OCI 归档时才运行 `container image load --input "$OCI"`。`sdk load` 只导入 Docker。

在应用目录探测 Apple Container。将 `APPLE_IMAGE` 设为该运行环境中确认的本地镜像引用。

```sh
CONTAINER_BACKEND=apple-container BUILD_CONTAINER_IMAGE="$APPLE_IMAGE" dpctl config resolve --app-repo . --probe
```

实际编译或制包要带上相同的后端和镜像设置。核实目录挂载、输入传输和产物回传。旧版 Apple Container 曾遇到挂载与标准输入问题。原生镜像的导入和验证步骤见 `platforms/t113/docs/22-Docker镜像与分发/Tina-Qt-Apple-container-arm64镜像制作.md`。T507 的 SDK 入口使用 Docker。

## 完整固件

应用镜像仅提供应用工具链和库。完整固件需要对应厂商的完整 SDK。T113 先核对 Tina 源码根目录中的 `build/envsetup.sh`、`target/allwinner/`、`device/config/chips/t113/`、`lichee/linux-5.4/` 及目标板配置。需要把应用包编入固件时，先按平台流程导出所需包。

仅在用户要求构建固件且源码齐全时，用 Bash 从真实 Tina 根目录加载 `source build/envsetup.sh`，按 `target/allwinner/*/vendorsetup.sh` 和 `lunch` 列出的选项选择已确认的板型，再按该板说明执行 `make V=s`、`pack`。保护原有 `.config`、板级配置和输出，使用持久化工作目录。T507 按匹配的 Longan SDK 板级说明操作。
