# 查洗车屏操作记录

这个电脑端小工具读取项目已有的操作日志，列出操作时间、目标、每一步结果和原始记录位置。它不会修改日志，也不会连接或控制洗车设备。

目前支持：启动、暂停、首页复位、恢复出厂参数、切换语言。默认读取 `build/simulator-state/operations.jsonl`，以及同目录下存在的 `.1`、`.2` 旧记录。这里默认是模拟器记录，不是现场设备验收结果。

## 先看一次查询结果

在项目根目录运行，需要 Python 3.5 或更新版本，不需要安装其他库：

```sh
python3 .agents/skills/mcu-tools/scripts/wash_log_query.py --operation language_change --limit 2
```

这是手动选择“切换语言”，不会调用 AI。它可以在没有 TypeSafe 密钥时检查日志读取和结果显示。

手动选择其他操作：

| 参数 | 查什么 |
| --- | --- |
| `--operation start` | 启动 |
| `--operation pause` | 暂停 |
| `--operation reset` | 首页复位 |
| `--operation factory_reset` | 恢复出厂参数 |
| `--operation language_change` | 切换语言 |

这些对应关系取自当前页面代码：首页指令分别是 `0X7`、`0X8`、`0X9`；恢复出厂参数是 `0X19`；语言切换按本地操作名匹配。将来修改这些功能的地址时，要一起维护 `wash_log_records.py` 中的对应关系。

## 用一句话查询

先在运行命令的环境中配置 `TYPESAFE_API_KEY`，然后运行：

```sh
python3 .agents/skills/mcu-tools/scripts/wash_log_query.py '点了开始没反应'
```

也可以将密钥单独保存在仓库外的本机纯文本文件，用 `--api-key-file /密钥文件的绝对路径` 指定。不要把密钥提交到 Git。工具不会打印密钥。

TypeSafe 只判断要查哪种操作、有没有指定具体时间。发给服务的内容是查询句子和固定的操作说明；日志原文留在本机。程序按日志显示结果，不让模型编写故障原因。

没有密钥或服务不可用时会报错，不会暗中改用关键词匹配。涉及多种操作、无法确定或不在支持范围内时，会请你明确选择。

可先看请求内容，不联网、不需要密钥：

```sh
python3 .agents/skills/mcu-tools/scripts/wash_log_query.py '点了开始没反应' --dry-run
```

## 指定日志和时间

```sh
python3 .agents/skills/mcu-tools/scripts/wash_log_query.py --operation start \
  --log /日志文件的绝对路径/operations.jsonl \
  --since '2026-09-20T14:00:00+08:00' \
  --until '2026-09-20T15:00:00+08:00'
```

时间必须带时区，结果统一显示 UTC。没有明确范围时，列出该文件中最近的 5 次匹配操作，并不把“刚才”猜成某一分钟。若句子包含“昨天”“下午两点”等具体限制，需用 `--since`、`--until` 明确填写；工具暂不自动换算这些日期。

`--limit` 修改显示数量；`--no-rotated` 只读指定文件；`--json` 输出结构化报告。同一次操作的按下、松开等记录放在一起，即使其中一个阶段落在时间范围之外，也保留它以便看全经过。

## 怎么看结果

- “没有找到记录”只说明提供的文件中没有匹配记录，不能证明操作没有发生。
- “主板已正常回复”只对应写入应答，不证明电机、水泵等已经动作。模拟器和测试也能产生这种结果。
- 一次操作有多个步骤时逐条显示，某一步回复正常不会盖掉另一步失败。
- 日志坏行、记录器报告丢失记录时会提示，不会修复或覆盖原文件。

## 验证

```sh
python3 .agents/skills/mcu-tools/tests/test_wash_log_query.py
```

在项目根目录直接运行该脚本；现有整套主机检查也会执行它。测试文件位于本技能的 [tests/test_wash_log_query.py](../tests/test_wash_log_query.py)。这组测试使用临时日志和模拟的 API 返回，验证程序行为，不代表 TypeSafe 已在真实服务上正确理解中文。当前默认选项概率门槛为 0.8，前两项概率差为 0.2，仅用于这个试验；可通过 `--min-probability`、`--min-margin` 调整，需用真实查询样本评估，不能把概率当作结果正确的保证。

真实服务验证时，分别试“点了开始没反应”“刚才暂停那次”“看一下复位记录”“查恢复出厂记录”“查切换语言”“启动和暂停都查一下”“今天天气怎么样”。检查操作选择、歧义和不支持请求；再用现有日志核对显示记录。保留原始结果，不能用模拟返回替代这一项验证。

接口依据：[TypeSafe HTTP API](https://docs.typesafe.ai/api)、[Choice](https://docs.typesafe.ai/primitives/choice)、[函数选择示例](https://docs.typesafe.ai/cookbooks/function_calling)，核对日期为 2026-09-20。
