# 事件判读与限制

## 时间与完整性

商务机 FileLogger 的方括号日期在已核对版本中使用北京时间。凌飞特 AppLogger 和支付台账 ts 使用 UTC（世界协调时），串口正文里另有时分秒，取最外层日期。app-switcher 使用系统本地时间，先查设备时区。clock_backwards 表示同一文件相邻可比时间倒退，先排查校时、拼接与轮转。结合启动行、pid（进程编号）和 t_ms（进程内计时）核对重启。missing_logs、input_trace_limit 和 evdev_sync_lost 提示记录可能不完整。

## 从现象找到证据

- 长按失败时，按 hold_seq 对照按下、提前松开、恢复、定时器触发和弹窗阻挡。再看 raw_seq 与 qt_seq 对应的原始输入及界面事件。提前松开无法单独证明触摸屏损坏。
- 卡顿时，区分 ui_gap_ms 的界面循环间隔、lag_ms 的匹配延迟与 from_change_ms 的绘制等待。slow 是筛选提示，默认任一延迟字段达到 200 毫秒，可用 --slow-ms 调整。最大值可能重复上报。held_ms 是按住时长。
- 凌飞特串口按屏幕视角检查 TX 发送与 RX 接收。结合 ui、seq、金额和完成确认检查下一单。包含 BOARD_PAY_STATUS_BEGIN 的行按付款事件归类。未见回复时检查帧日志开关、时间范围和缺行。
- POS 刷卡按 txRef、台账 id、sequence 和金额对照 SALE、ACK（主板应答）、出水完成和打印。金额保留原值，按 decimalDigits 确认小数位。台账 pending_board_ack 表示待确认，board_ack 表示主板已应答，operator_required 表示需人工处理。出现 COMPLETION_UNKNOWN 或序号不符时先查交易流水，避免重复扣款。打印结果 printed 与实际出票分开核实。
- 升级提示、切换记录、activation_state.json 状态、active_version 指针和运行中程序分开报告。用 tx_id 对照确认、回滚与回滚失败。要证明实际运行版本，还需进程或应用启动证据。

## 输入边界

目录及 ZIP 识别 UTF-8 的 .log、.log.1 等数字轮转日志、.txt、.jsonl 和上述两个状态文件。单个文本可直接指定。ZIP 仅读取一层，不解压到磁盘。跳过链接、危险路径、含空字节的文件、超过 65536 字符的行和无法识别的 JSON 记录。编码替换会提示警告。最多 512 个文件或压缩包条目、累计读取 64 MiB、50000 条事件，超限按设备或日期拆分。默认报告仍含时间、金额等业务信息，外发前人工复核。

files 中各时钟下的两个时间分别是该文件最早和最晚可解析的时间，精度最多保留到微秒。检查投诉时段是否在范围内，再查缺行和截断。范围内也可能有空档。no_ledger_result 表示本次输入有待确认记录，同一台账 id 未见 board_ack 或 operator_required。它不能证明主板未回应，先查轮转文件、截断警告和交易系统。

凌飞特 WATER_COMPLETE_HANDLED 表示应用处理了主板完成记录。对照 seq、paid、water 与小票 boardRecord 的 sequence、paidAmount、waterValue 原值。短序号会复用，不能单独作为交易标识。核查单笔时可结合 vending-payment-check。
