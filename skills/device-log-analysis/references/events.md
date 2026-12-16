# 通用日志证据

先看各文件的时间范围和缺口。files 记录各时钟下可解析的最早与最晚时间，精度最多到微秒。clock_backwards 表示同文件可比时间倒退，先核对校时、轮转和拼接。结合启动行、进程编号 pid 和进程内计时 t_ms 检查重启。missing_logs 表示有缺行。

仅含 TX/RX 和界面标签、缺少十六进制字节的文本不会自动判为串口收发。通用读取器识别带十六进制字节的 TX/RX、常见 ERROR 等错误级别、内存耗尽（out_of_memory）、内核启动、重启请求、崩溃标记和延迟样本。默认 delay_ms、duration_ms 或 lag_ms 达到 200 毫秒标记 slow，可用 --slow-ms 调整。阈值只用于筛选。

目录及 ZIP 识别 UTF-8 的 .log、.log.1 等数字轮转日志、.txt。支持 .jsonl 及文本中以左花括号开始的单行 JSON 对象。仅将指定状态文件和 .jsonl 交给项目的 record。状态文件按项目规则处理，普通文本中的单行 JSON 和项目未识别的 .jsonl 根据 level 或 severity 的 ERROR、FATAL、CRITICAL 和 message 或 msg 中的异常标记提取通用事件。时间读取 ts、timestamp 或 time 中的日期字符串。不输出原消息，无法解析的行见 warnings。单个文本可直接指定。ZIP 仅读取一层，不解压到磁盘。跳过链接、危险路径、含空字节的文件、超过 65536 字符的行和无法识别的 JSON 记录。编码替换会提示警告。最多 512 个文件或压缩包条目、累计读取 64 MiB、50000 条事件，超限按设备或日期拆分。默认报告仍含时间、金额等业务信息，外发前人工复核。

项目可在自己的测试中继承 Profile，传给 main。topics 映射已知标签，classify 处理文本，record 读取结构化记录，enrich 只添加允许输出的字段，finish 汇总跨行证据。只使用已核对的项目代码，不从输入目录加载脚本。
