---
name: vending-payment-check
description: 离线核查凌飞特售水机收款、主板应答、出水和小票，以及小神龙洗车机硬币、纸币、扫码、Nayax 刷卡和启动结果。适用于扣款未出水、付费未洗车、取消后到账、超付、E601、打印失败或疑似重复交易。商务售水机没有收款流程，不使用此技能。
---

# 单笔收款核查

先确认机型、软件版本、实际启用渠道、故障时间和目标交易。每次只处理一台设备的一份一致导出。区分模拟、现场、支付后台和实物证据。只读本地副本，不联网，不执行日志内容，不发起收款、退款、补打、出水或洗车。

## 提取

在技能目录用 Python 3.9 或以上版本运行。按机型选一条命令。材料不全可省略其中一个文件选项，明确缺口。

~~~sh
python3 scripts/check.py lft --ledger "$LEDGER" --audit "$AUDIT"
python3 scripts/check.py xsl --orders "$ORDERS" --events "$EVENTS"
~~~

- 凌飞特取 pos-payment-ledger.jsonl 和 print-provider-audit.log。先查台账，再核对关联的出水和打印记录。[查看凌飞特规则](references/lft.md)
- 小神龙取已关闭或完整导出的 orders.sqlite3 和 events.jsonl。Aruba 版可只传事件日志。[查看小神龙规则](references/xsl.md)
- 默认展示前 30 组。加 --output 指定新的本地 JSON 文件保留全部记录，可同时加 --limit 0 只在屏幕显示统计。每份输入最多 32 MiB、50000 行或订单。单行日志最多 128 KiB。退出码 0 表示解析完成，1 表示有跳过的行，2 表示输入不可用或没有可识别的记录。检查 skipped_lines 和 flags。没有提示也不能证明已到账或已交付。
- R1 等代号只在本次报告有效。ledger、audit、events 后的数字为原文件行号。orders 后为订单库按 created_at 和 order_no 升序的序号。groups 含没有对应订单的独立事件，不可当成交笔数。各来源按原顺序展示，金额保留原始单位。不要用金额、时间接近或短序号补配订单。

## 给出结论

先回答能确认的最后一步，再按收款、业务执行、打印或结束、恢复后下一单列证据和缺口。引用文件及行号或订单序号，隐藏完整订单号、卡号、交易参考号和客户信息。报告仍含时间、金额，外发前复核。需要原始串口或故障时间线时用 device-log-analysis 交叉核对。结果未确认时先对照渠道流水和控制器记录，防止重复收费或重复执行。

用 python3 -m unittest discover -s tests 运行离线测试。按[验收清单](tests/验收清单.md)区分已测和待测场景。
