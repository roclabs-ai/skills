# 收款器与小神龙

读取 GET /cash 的 Coin、PulseBill、SerialBill、Nayax 和对应的 Open 字段。先核对屏幕实际启用的支付后端、币种、测试配置来源和串口，避开客户配置。下列 POST 路径相对于本次会话的 /api，发送 JSON。返回成功只表示模拟器完成了当前操作。

## 硬币器和脉冲纸币器

- `run coin` 或 `run pulse-bill` 在模拟器内部预览。以 coin 为例，先向 /cash/coin/actions/preview 发 `{"enabled":true}`，再向 /cash/coin/actions/send 发 `{"count":2}`。检查 sent 与累计 Count，最后将 enabled 恢复 false。脉冲纸币器替换为 pulse-bill。预览不能证明业务程序收到信号。金额映射以接收端为准，先用少量脉冲，长串发送可能超过 HTTP 等待时间。
- `run coin-local` 供 macOS 上的小神龙 Debug 版实际对接。按业务项目 CMakeLists.txt 确认 ENABLE_LOCAL_COIN_GPIO 或对应的本地收款开关。若 [coin] optocoupler=true，启动时加 --active-low。使用两个不同的测试 GPIO 编号和正确的每脉冲金额。把 devices.coin-local.LocalPath 作为本次业务进程的 XSL_COIN_GPIO。屏幕进入硬币付款后，先看 Coin.Enabled，再向 /cash/coin/actions/send 发 count。不用 preview 代替实际屏幕开门。关停重启会产生新路径。
- coin 和 coin-local 共用同一个通道。关闭桌面收款器窗口不会停止已启动的设备。核对通道状态后再开始下一轮。

## 串口纸币器

`run serial-bill`，取 devices.serial-bill.Port。业务端 [bill] 配置 enabled=true、mode=rs232 和该串口。使用 ICT104U 协议，9600 波特、8 数据位、偶校验、1 停止位。先确认 Connected 和 Enabled 为真、Pending 为零。根据业务项目的纸币映射，向 /cash/serial-bill/actions/insert 发送如 `{"code":64}`。code 是协议编号，范围 0x40 到 0x44，不直接表示面额。

观察验钞、等待决策、收钞或退钞、最终入账。上一张还在等待时不要送下一张。当前模拟器默认等待决策 5 秒，超时退钞。凭协议回包和订单金额一起确认结果。

## Nayax 银行卡

`run nayax` 使用 MDB 控制板 V2.8 模拟收款。取 devices.nayax.Port。小神龙 [pos] 配置 enabled=true、port 和 baud=9600，8 数据位、无校验、1 停止位。先核对 ENABLE_MDB，去掉 --simulate-payments，避免业务端绕过串口。凌飞特按本项目终端配置另核对。

收到请求后先核对 Nayax.Phase=1、Product 和 Amount，金额单位为百分之一货币单位。向 /cash/nayax/actions/resolve 只发一次以下结果。

| 场景 | 请求体 | 后续检查 |
| --- | --- | --- |
| 通过 | `{"result":"approved"}` | 屏幕处理、售卖结果和完成收款 |
| POS 取消 | `{"result":"cancelled"}` | 主机取消并返回可重试状态 |
| POS 故障 | `{"result":"fault"}` | 错误提示、未执行设备动作、下一单可用 |
| 超时 | 保持等待，不发 resolve | 让业务程序自己判断超时，核对最终订单 |

收款器的 Phase、Sale、Events 与售水主板 Order 分开记录。单独通过收款器测试不能证明售水主板也确认了支付。
