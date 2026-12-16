# 凌飞特

依据 lft-water-232 的 src/payment/posledger.cpp、src/ui/mainwindow.cpp、src/protocol/protocol.cpp 和 src/print/printjob.cpp。先核对本次版本和演示模式。日志常在设备应用状态目录的 logs 下。

1. POS 指刷卡终端。应用收到 POS_SALE_SUCCEEDED 后先追加 pending_board_ack，接着通知主板。以台账 id 归组。board_ack 表示应用记录了主板应答，operator_required 表示需人工处理。board_rejected 和 board_ack_timeout 分别是拒绝和超时。即使台账缺失也要查 POS_PAYMENT_HELD_LEDGER_FAILED 和 POS_SALE_COMPLETION_UNKNOWN。刷卡渠道最终结果需独立核实。
2. 台账按文件追加顺序读取。遇到重复、倒序或冲突时保留各行。查看原始日志 POS_PAYMENT_ACK_SEQUENCE_MISMATCH 和 POS_PAYMENT_ACK_LEGACY_UNCORRELATED。旧协议没有关联序号时，即使应用接受应答也不能单独证明匹配正确。不要从 UI 付款状态或选档推断出水。
3. 小票按 requestId 归组。只在台账 txRef 与小票 paymentRef 或 job.tx.payment.ref 一一对应时关联。orderNo 只有秒级精度。补打和归档后返回的结果属于原请求。缺少关联时检查日志轮转、打印开关、演示模式和写入故障。
4. boardRecord 是主板完成记录。recordType 的 1 为现金，2 为储值卡，3 为 POS。主板现金记录无法区分纸币与硬币。小票 BILL 仅为本地标签。paidAmount 是消费金额，cashInserted 是投入额，waterValue 保留原值。结合 decimalDigits 确认金额小数位。零消费不算有效购买。主板可能重发，应用会忽略连续相同记录，不能据此断言重复扣款。
5. 小票可能早于完成记录生成。没有 boardRecord 时再核对 WATER_COMPLETE_HANDLED、主板收发和客户实际取水。打印服务返回、非税模式、实际出票和税务确认分开核对。打印失败后补打成功仍保留早期异常。设置变更和测试打印不算订单。
