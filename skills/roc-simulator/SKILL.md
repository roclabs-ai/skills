---
name: roc-simulator
description: 用 roc-simulator 的 Go 设备模拟器联调凌飞特售水主板、商务售水机控制主板和即热板、小神龙硬币器、纸币器及 Nayax 收款器，解析售水机报文，复现付款、出水、断线与恢复。也用于车友达人 IoT 洗车机和净水机的机型选择及测试环境联调。适合虚拟串口和本机模拟，不用于真实交易、升级部署或通用串口扫描。
---

# ROC 设备模拟器

先判断谁扮演屏幕，谁扮演主板。只分析现有资料时先看记录和配置。需要复现时优先用隔离的虚拟设备。只测试一条业务路径时直接启动对应角色，不必每次运行所有场景。

## 找到实际项目

读当前业务项目和模拟器适用的 AGENTS.md。优先采用用户指定的工作区，其次看 ROC_SIMULATOR_ROOT、当前项目及同级 roc-simulator。以 iot-client/go.mod、cmd/iot-client/main.go 和 internal/server/boards.go 为准。若有多个副本，先核对分支、差异和业务协议。Java 实现仅用于历史对照。

把 `$sim` 设为本技能目录下 `scripts/simulator.py` 的绝对路径，`$repo` 设为选定的 roc-simulator 或 iot-client 目录。脚本使用 Python 3.10+ 标准库。macOS 和 Linux 可用。源码模式从该工作区临时编译，Go 版本按 go.mod，首次可能需要获取依赖。已有可信本机可执行文件时可将 `--repo "$repo"` 换为 `--binary "$binary"`。技能包不含模拟器程序。

```sh
python3 "$sim" --repo "$repo" doctor
python3 "$sim" --repo "$repo" smoke
python3 "$sim" --repo "$repo" parse '72 72 01 09 01 0B 0D 0A'
python3 "$sim" --repo "$repo" run lft nayax
```

- `doctor` 只检查位置、Go 路径和源码信息。dirty 表示构建可能包含本地更改。指定二进制时只检查文件可执行性。
- `smoke` 使用真实模拟器和脚本模拟的对端，依次验证本机协议和状态。检查返回的 checks。不能据此判定 Qt 界面、硬件或后台通过。
- `parse` 调用模拟器解码凌飞特或商务机的十六进制帧。核对方向、长度、校验结果和剩余数据。不要把含密码的帧放入命令历史。
- `run` 保持前台进程，首行 JSON 给出 url、home 和设备路径。保留进程句柄，用另一个终端联调。停止业务端后给本次脚本 Ctrl+C 或 SIGTERM，确认 stopped 和临时目录清理。结束会删除该临时目录，需保留的测试记录放到目录外。

## 按任务加载资料

| 需求 | 入口与验收 |
| --- | --- |
| 售水机选档、投币、付款、出水、校准 | `run lft` 或 `run lft nayax`，读[售水机主板](references/water.md) |
| 商务机制水、双板、断线、报警 | `run commercial`，读[售水机主板](references/water.md) |
| 小神龙收款、投币脉冲、纸币退钞、刷卡异常 | `run coin`、`run coin-local`、`run pulse-bill`、`run serial-bill` 或 `run nayax`，读[收款器](references/payments.md) |
| 云协议洗车机或净水机 | `models` 查询实际机型，`run iot` 打开空会话，读[物联网设备](references/iot.md) |
| 本机接口、隔离、故障定位和测试 | 读[运行与验收](references/operations.md) |

## 验收

1. 核对配置实际生效、串口匹配和首个有效报文。先走正常路径，再一次只改变一个故障条件，恢复后重试并检查下一笔业务。
2. 分开记录模拟器收到的指令、回复、业务程序反应、实际设备或服务端证据。付款结果不明时先查当前订单，避免重复投币或重复提交。模拟收款不代表到账。
3. 只操作本次创建的本机会话。不要清除已有串口链接、覆盖客户配置或连接真实主板、GPIO 和云端。用户明确要求外部联调时另行核对目标、权限和恢复方式。
4. 汇报项目版本、模拟角色、复现步骤、预期与实测、证据、恢复情况及未验证项。省略密码、设备完整标识和无关日志。

逐项执行和记录结果时使用[联调验收清单](tests/验收清单.md)。
