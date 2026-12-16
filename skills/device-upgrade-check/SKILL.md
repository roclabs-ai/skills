---
name: device-upgrade-check
description: 核查 device-platform 应用升级是否真正生效。适用于凌飞特等采用 dpctl 制包、usb-updater 安装、app-switcher 激活的设备，排查升级后仍显示旧版、同版本重打包、取消、坏包拒绝、待确认、回滚、运行旧程序和 Runtime 版本疑问。
---

# 核查设备升级

先确认用户想核查的设备、应用、版本、升级方式和时间。区分应用、Runtime（设备平台运行环境）、打印服务与客户配置。先用本地材料，工具不会连接设备。不要执行包内脚本、发起升级、清除回执、重启或修复设备。

## 核查顺序

1. 从实际分发包目录读取 update.manifest。版本以包为准，核对用户期望的版本和目标路径。不能从压缩包文件名、项目配置或 Windows 工具版本推断应用版本。
2. 在本技能目录用 Python 3.9 以上运行下面命令。PACKAGE 为含清单的目录。只有包时执行第一行。有设备备份时按[取证与判读](references/evidence.md)整理 SNAPSHOT。无独立身份依据时省略最后一个参数及其值。
3. 按文件核对安装、激活、当前指针和进程。查看异常前后的日志时可另用 device-log-analysis。检查重启后的稳定性必须有第二份独立采样。
4. 报告先写采样时哪个版本在运行、确认程度和影响。再列目标包、设备代号、采样时段、各阶段结果、文件名与字段、冲突和待补证据。隐藏客户信息、完整设备标识和无关路径。按[验收清单](tests/验收清单.md)记录结果。

~~~sh
python3 scripts/check.py "$PACKAGE"
python3 scripts/check.py "$PACKAGE" --snapshot "$SNAPSHOT" --expected-id-hash "$EXPECTED_ID_HASH"
~~~

## 读懂结果

- 退出码 0 的 running_match 表示同一次采样中，安装、激活、版本指针、就绪标记和主程序与指定包一致。它无法证明包来源可信、这次操作触发了切换、业务功能正常或重启后仍生效。
- 退出码 1 表示尚未证明一致。package_only 只有包，incomplete 证据不足，wrong_device 停止合并，conflicting_evidence 有冲突。activation_pending、activation_failed、activation_rollback 描述目标版本的激活记录，结合进程和旧版本证据核对恢复。
- 退出码 2 的 invalid_package 或 invalid_snapshot 表示输入损坏、格式不支持或超限。不可据此断言设备拒绝安装。
- 包检查只校验内容摘要和标准启动入口。signature 只报告签名文件是否存在。需要验签时使用该项目可信公钥和对应版本的 dpctl 验包流程，分开记录结果。

自测运行 python3 -m unittest discover -s tests。不要用虚构的采样字段补齐现场材料。
