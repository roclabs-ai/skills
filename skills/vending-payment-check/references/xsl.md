# 小神龙

按 xiao-shen-long 的 src/core/Models.h、OrderHistory.cpp、AppController.cpp 和 EventLog.cpp 解析。另一份 xiaoshenlong-aruba 项目仅按实际存在的事件判断，不能套用主项目的数据库和收款渠道。缺少订单号的收钞、洗车开始和结束事件单独保留。

- 使用只读离线 SQLite 订单库。存在 -wal 或 -journal 时先取得一致的数据库备份，不要删除日志文件。orders 表按本机 order_no 识别。扫码事件 order_id 对应外部 payment_reference，wash_started 和 device_start_failed 使用本机编号。重复参考号只提示歧义。
- cash 为纸币，coin 为硬币，qr 为扫码，pos 为刷卡。按订单 currency 和 decimal_places 解读 amount、paid_amount，整数 120 在两位小数时为 1.20。硬币换汇时订单计价与目录标价可能不同。扫码事件 amount 可能是方案标价，不能直接替代支付后台实收。bill_inserted 和 coin_inserted 中 accumulated 是累计值，不能相加。bill_stack_unconfirmed 表示收钞结果待查。
- 订单状态按源码枚举顺序读取。PaymentPending 是支付中，PaymentUnconfirmed 需查流水，CashPaymentInterrupted 需核对已收现金。PaymentAmountMismatch 单独核实金额。qr_paid_after_cancel 要核对取消后的交易、履约和退款记录，不能自动重新启动。
- Paid 只表示应用记录已付。PaidStartNotSent、PaidStartRejected、PaidStartUnconfirmed 对应 E601，分别指启动未发出、被拒绝、未确认。旧版 StartFailed 无法直接判断是否收过款。Washing 是洗车中，Stopped 表示已停止。WashEndUnconfirmed 需要核对结束。Completed 有可能由重启恢复按计划结束时间补记，检查 wash_recovered 和控制器实际记录。
- 没有订单号的 wash_finished 只作旁证。不得将洗车倒计时、模拟支付、后台上传成功或缺少报错作为实际完成的唯一证据。
