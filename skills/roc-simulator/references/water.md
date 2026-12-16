# 售水机主板

## 凌飞特

`run lft` 返回 devices.lft.port。用 lft-water-232 独立电脑测试配置，设 [serial] enabled=true、baud=9600、port 为返回的实际路径。去掉 --demo。检查启动参数上传和空闲帧，屏幕真正收到回包后再测业务。银行卡场景可同时启动 nayax。模拟主板确认银行卡付款和收款器给出刷卡结果是两个环节。

读 GET /state 下的 lftWater.config.switches 与 lftWater.state.Board.Order。注意字段大小写。Phase 依次为 0 待机、1 已选档、2 等现金、3 等银行卡、4 已付款待开始、5 出水中、6 暂停、7 完成待屏幕确认。Paid 和 Price 是协议原始金额，需按当前参数换算，水量为 0.1 升。

| 操作 | 接口与数据 | 观察 |
| --- | --- | --- |
| 屏幕选档并点现金 | POST /boards/lft-water/actions/insert，例 `{"amount":1}` | 先确认 Phase=2 和价格，未足额时不应进入待开始 |
| 投足剩余金额 | POST /boards/lft-water/actions/insert-full，`{}` | 检查 Paid、Phase=4、屏幕状态。未选档时应拒绝 |
| 屏幕点 START 后提前完成模拟出水 | POST /boards/lft-water/actions/finish-dispense，`{}` | Phase=5 或 6 才有效。核对完成记录和屏幕确认，恢复待机后再做第二单 |
| 复现银行卡主板无回复 | PUT /boards/lft-water/config，`{"switches":{"posReply":"none"}}` | 先记录原值。检查 UI=0x07 后的超时处理，再写回原值 |

其他 switches 可选择 payMethodReply（echo、none）、posReply（ok、ok-seq、wrong-seq、reject、none）、saveReply（accept、reject、none、reupload）、recordMode（normal、none、duplicate）、calibrationReply（six、five）。只发需要改变的字段，随后重读状态确认，避免无效枚举被规范化。重复完成记录时检查下一单和小票是否受影响。清除订单会丢失现场，先留证。

凌飞特帧头 72 72，帧尾 0D 0A。屏端通常只计数据长度，模拟主板默认包含 UI 字节。解析方向有些按长度推断，以实际收发日志为准。参考 internal/board/lftwater、业务端 docs/protocol.md 和 tests/protocol_tests.cpp。

## 商务机

`run commercial` 创建两个虚拟端口，子进程临时 home 下 dev/tnt0 对应控制主板，dev/tnt1 对应即热板。macOS 版 water-dispenser-gitee 的 src/Config.h 从 QDir::homePath() 构造这些路径。只给测试屏幕进程设置本次 HOME，启动后实际核对它打开的路径和有效回包。若仍指向个人目录，停止并核实该构建的端口配置。Linux 上另查编译目标和端口设置。模拟器与旧 water-machine-tool 不共用链接。

读 GET /state 的 commercial.state，关注 control、heater、commands、boards 和 traffic。两块板均为 115200。控制板默认每秒上报，即热板每半秒上报。帧头 A5 5A，长度小端，控制板 CRC 校验值高字节在前，即热板低字节在前。

下表均为 POST /boards/commercial/simulation/updates。改变前记录原值，恢复后看串口和界面。

| 场景 | 示例请求体 | 应核对 |
| --- | --- | --- |
| 水位异常 | `{"kind":"tank","tank":"ph85","level":"fault"}` | ph85 或 ph90 支持 empty、ready、full、fault |
| 即热板掉线 | `{"kind":"reporting","board":"heater","connected":false}` | 重连用 true，重新读取端口和恢复后的第一帧 |
| 暂停控制板上报 | `{"kind":"reporting","board":"control","paused":true}` | 对照串口仍在但没有回复，恢复用 false |
| 模拟坏校验 | `{"kind":"reporting","board":"heater","format":"bad-crc"}` | 业务端丢弃异常帧，恢复 normal 后恢复解析 |
| 丢失一次启动 | `{"kind":"drop-start-commands","count":1}` | 观察重试与实际制水状态，不只看按钮 |
| 制水失败 | `{"kind":"production-fault","active":true}` | 核对 productionBlocked，恢复用 false |
| Wi-Fi 失败 | `{"kind":"wifi-result","succeeds":false}` | 使用假数据，观察失败提示和二次操作 |

只有启用 WATER_SIMULATOR_FAULTS 的测试屏幕才读取 .water-screen-simulator.json。模拟器的「屏幕调试」角色能反过来向真实板发命令，与双板模拟互斥。当前脚本不打开该角色。
