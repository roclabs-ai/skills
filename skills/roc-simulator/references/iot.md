# IoT 洗车机和净水机

先运行 `models` 读取当前版本实际支持的 id、name 和 family。IoT 设备通过网络协议模拟，凌飞特与商务机的屏幕联调使用虚拟串口。不要因为名称中都有净水机就选择相同模式。

`run iot` 仅启动空白本机会话。GET /api/state 的 types 是机型表，devices 是当前实例，logs 是运行记录。内部测试可在 iot-client 目录运行 `go test -mod=readonly -count=1 -v ./internal/device ./internal/wire ./internal/app`，包含旧版、标准版和新版协议的本机注册测试。参考 internal/device/device.go、internal/app/app_test.go 和 internal/server/server.go。

## 只在本地检查设备定义

在本次空白会话内，先确认机型 101 存在。POST /api/devices 可以用下列虚构数据添加一台未连接的设备，预计返回 201。

```json
{"type":101,"machineIds":[101],"iotId":"101","url":"127.0.0.1:1"}
```

显式给出一台设备的字符串 iotId，避免通过 Web 服务查号。url 是主机加端口，上例不用于建立连接。重新读取 state，核对新增项的 key、type、machineId 和 connection。只删除刚创建的测试项，用 DELETE /api/devices/{key}。smoke 对 101 和 400 分别做这项检查。

## 用户要求连接测试环境时

先确认明确授权的测试服务器、设备身份、机型和协议。不要沿用默认地址或复用真实客户标识。省略 iotId 会触发外部查号。读取已有配置还可能自动补查缺失 ID。

1. 对已核实的测试实例使用 POST /api/devices/{key}/connect，空对象。核对注册响应和 connection。避免全量连接。
2. 读取该实例当前 actions。只使用 available 为真的动作，按 inputs 的 id、options 和类型核对参数。POST /api/devices/{key}/actions/{action} 的 values 是字符串映射。不要猜动作名称或把其他机型的流程直接套用。
3. 记录设备工作状态、服务端实际接收与回复、异常后是否能重复操作。用 POST /api/devices/{key}/disconnect 停止本次连接。没有后台证据时只报告模拟器端结果。
