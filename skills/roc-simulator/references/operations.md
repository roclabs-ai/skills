# 运行与验收

## 隔离会话

脚本调用 `iot-client -headless -port 0 -config <临时目录>/iot.config`。无界面模式只提供本机 HTTP 接口。模拟器子进程的 HOME、TMPDIR 和工作目录均指向本次临时目录。新配置没有已有设备，不触发旧配置中的设备 ID 查询。不会自动接管已经打开的桌面程序。桌面模式关闭页面不等于停止设备。

保持 run 运行，取首行 url 作为下面的 BASE，格式为 http://127.0.0.1 加本次实际端口。每次重启都重新读取。下例用 jq 筛选结果，也可用 Python 标准库读取 JSON。

```sh
curl --noproxy '*' -fsS --max-time 5 "$BASE/api/state" | jq '{cashRunning,lft:.lftWater.running,commercial:.commercial.running}'
curl --noproxy '*' -fsS --max-time 5 "$BASE/api/cash" | jq '{CoinOpen,PulseBillOpen,SerialBillOpen,NayaxOpen}'
```

专题表格中的路径统一相对于 `$BASE/api`。使用本次会话的地址，禁止重定向，不连接旧进程。POST、PUT 需要 application/json，包括空对象。读取状态不要输出整份配置或日志。示例仅在凌飞特模拟订单已等待现金且需要投足时执行一次。

```sh
curl --noproxy '*' -sS --max-time 5 -w '\nHTTP %{http_code}\n' -H 'Content-Type: application/json' -d '{}' "$BASE/api/boards/lft-water/actions/insert-full"
```

返回成功后再查状态。400 常见于参数、字段或枚举不符，403 检查 Host 和来源，409 检查当前订单和设备角色，415 检查请求类型。部分收款器状态错误也会返回 500，优先读具体错误与设备状态。超时后先核对动作是否已经发生。

- 编译失败时检查所选源码、go.mod、Go 工具链和模块缓存。只读构建不改 go.mod。没有源码时使用用户提供的可信 Go 二进制，核对其帮助支持 -headless、-config 和 -port。
- 无法监听回环端口或分配虚拟串口时，报告运行权限或系统限制。不要改用对外监听，不能将跳过的测试记为通过。
- 发现其他模拟器或遗留串口时先确认归属。本技能不请求 removeStale，不改真实用户的 ~/dev/tnt0 或 tnt1。只停止自己启动的进程。强制结束、断电时清理可能中断，核对本次进程和临时路径后处理。
- 故障复现记录至少包含时间、设备、操作、发出与收到的帧、业务结果和恢复证据。商业机 Wi-Fi 报文可能有敏感数据，保留已脱敏摘要。

## 可重复验证

在技能目录执行。默认只跑离线测试。指定可信二进制后还会进行真实本机虚拟串口测试。

```sh
python3 tests/test_simulator.py -v
ROC_SIM_TEST_BINARY="$binary" python3 tests/test_simulator.py -v
```

源码模式在 iot-client 目录用 `go test -mod=readonly -count=1 -v ./...`。检查 FAIL 和 SKIP。优先核对 internal/server、internal/board、internal/cash、internal/app 和 internal/device。自动测试通过后，涉及界面、真实支付、后台或动作执行的结论仍需各自的证据。

smoke 输出的 lft_cash_records 保留两次虚拟主板完成帧的序号、记录类型、实付、投入和水量原值。模拟器将完成记录中的金额换算为分，水量按协议原值记录。跨技能验证用这些字段生成样例，无法证明真实业务程序收到报文。
