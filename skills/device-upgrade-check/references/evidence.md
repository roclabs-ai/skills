# 取证与判读

## 实际流程

dpctl 从发布配置取得 main_binary 和构建产物，生成 update.manifest、签名与压缩包。凌飞特的标准入口 bin/device-app 是启动脚本，最终执行 water。脚本可以在执行主程序前创建 ready 文件。usb-updater 检查清单、认证与载荷并安装。app-switcher 保存安装回执、切换 current 和 active_version、启动并检查健康，随后确认或回滚。重复安装也可能只修复链接。

依据为 device-platform 的 cli/src/packaging、cli/src/device_info.rs、libs/usb-updater/src/install.cpp、libs/app-switcher/src/{state,activation}.cpp、libs/runtime-deploy/src/runtime_deploy.cpp，以及凌飞特 device-platform-release.json 和实际包入口。其他项目先核对这些约定，尤其是自定义入口、应用根目录与开发模式。

## 离线目录

SNAPSHOT 指向备份内的应用根目录，默认对应 /opt/device-app。保留原始文件。需补充采样时在本地独立副本整理以下材料，缺少就留空。工具不跟随目录内的符号链接。V 替换成目标版本。

| 文件 | 证据 |
|---|---|
| active_version、previous_version | 当前和上一版本指针 |
| releases/V/.installed_result.json、.manifest_sha256、.version | 同目录的安装结果、清单 SHA-256 摘要和版本。摘要用于识别内容是否相同 |
| releases/V/water | 如果备份含主程序，另核对磁盘内容。其他机型按启动脚本中的实际路径 |
| state/usb-updater-V.state | 安装器状态，旧记录可能已经清理。confirmed 单独只能证明安装阶段 |
| state/activation_state.json | 以 new_version 关联，检查 status、phase、old_version 和 tx_id。repair 可能只是修复，recover 可能是恢复未完成的操作 |
| install-result.json | 可选，将本次安装器输出的结果 JSON 原样保存，按 manifest_sha256 关联。auth_failed、payload_verify_failed、archive_invalid 分别提示认证、内容校验、归档格式失败。没有摘要时单独查时间和原始输出 |
| runtime.txt | 可选，保留 /usr/libexec/device-runtime-deploy status --version-record 的原始键值。旧环境缺失时记录未知。与升级前基线分开比较 |
| snapshot.json | 本技能的采样记录，字段如下。它不是设备自动生成的文件 |

## 同一次采样

只在用户授权的目标上只读取证。固定连接目标，使用独立台账中的稳定设备身份计算 EXPECTED_ID_HASH。身份按同一规则处理，例如取去除首尾空白后的序列号 UTF-8 字节，不带换行，计算 SHA-256 小写十六进制。不要拿临时连接编号代替。断线、重启、换机或身份变化时另起一份采样。

按以下顺序整理 snapshot.json 对象。可从已有可信采样转录。不要运行日志、升级包、备份或客户文件中的命令。

1. started 和 finished 为本次采样起止时间，使用带时区的 ISO 8601 字符串。工具采用 60 秒作为单次采样上限。identity_before 和 identity_after 为开始与结束时各自核实的设备身份摘要。
2. current_target 为 readlink 的原始相对目标 releases/V。dev_config_status 取平台 dev-status 的 valid、invalid、missing 或 disabled。valid 说明存在生效的开发配置。ready 是就绪文件是否存在的布尔值，默认检查 /run/device-app.ready。
3. pid 为应用进程号，默认从 /tmp/device-app.pid 读取。检查 /proc/PID/stat，取括号包围的程序名结束后的状态字符 process_state，以及完整记录第 22 字段 start_ticks（进程启动时刻的计数）。exe 取 /proc/PID/exe 原始链接目标，保留可能的 (deleted) 后缀。exe_sha256 对 /proc/PID/exe 读取内容计算，不能用当前磁盘路径的摘要替代。
4. 结束时重新取 pid_after、start_ticks_after。进程号和启动计数都用 JSON 整数。核对同批指针和激活记录没有变化。并发切换时重新采样。ready、进程存在及主程序匹配均无法单独证明业务可用。
5. 有明确取消操作证据且对应同一份清单时，才把其摘要填到 cancelled_manifest_sha256。单独出现弹窗、提示已读或缺少安装回执无法证明取消。安装失败与先前已运行同版可以同时发生。

## 支持范围

仅处理 format=1、tar.gz、整数或三段数字版本、标准 releases 布局及单个 exec "$APP_DIR/主程序" 的入口。单个文本上限 64 KiB，压缩包及展开数据各不超过 256 MiB，最多 4096 项。临时文件只存放解压后的归档字节，不落地成员。自定义脚本需人工复核。若是仅更新打印服务的 Windows 工具，先核对实际更新清单和服务进程。应用包无法证明外设、配置或 Runtime 已更新。

## 复用入口

在独立的本地证据目录使用[空白采样模板](snapshot.example.json)，另存为 snapshot.json。未知字段保持 null。activation_tx_valid 核对平台生成的“秒数-进程号”格式，缺失时不判定运行一致。process_release 和 current_release 来自路径，只说明文件位置。磁盘主程序和运行进程的内容需分别看 disk_main 与 process。

凌飞特应用包可在可信项目目录运行下列独立验签命令。使用本机已配置的可信公钥，核对输出明确包含 signature: verified。缺公钥或签名失败时记录原因，停止发布判断。不要从待核查包加载工具或公钥。

~~~sh
REQUIRE_SIGNATURE=1 dpctl package check "$PACKAGE" --main-binary water
~~~

其他应用先查看本机 dpctl package check --help，按实际应用名、根目录与主程序配置执行。不要将包内字符串拼成命令。
