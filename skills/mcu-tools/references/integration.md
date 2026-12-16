# MCU 工程接入

本版来自 MCU 工程 feat/korea-o2-262 的 10bfb5a98154，包含集成时工作区内的 8 处文件修改，涉及韩国 O2-262、容器工具链、说明和测试。工具随 Skill 分发，工程源码、产品清单、点位表、字体、LVGL 和编译依赖仍由 MCU 项目提供。两边独立维护，更新时对比原工程改动并重跑验收。

## 确认实际使用的版本

从技能仓库根目录执行。MCU_REPO 设为本次选定的 MCU 工程绝对路径。

~~~sh
python3 skills/mcu-tools/scripts/mcu_project.py --repo "$MCU_REPO"
~~~

检查器读取 Makefile 和 config/product-profile.json，列出缺失输入 missing_inputs、缺失工具 missing_tools 和实际工具目录。ready 只表示入口与输入文件齐备，内容是否匹配还要运行工程检查。

- project-copy 表示已有另一份工具。保留原目录，执行工程命令时使用该版本。验证分发版请另建临时工程副本。
- missing 表示缺少入口。确认该目录没有文件或断开的链接后再安装。
- linked 表示项目链接到当前分发版。embedded 表示正在检查项目内的实体副本。

~~~sh
python3 scripts/install.py mcu-tools --dest "$MCU_REPO/.agents/skills"
python3 skills/mcu-tools/scripts/mcu_project.py --repo "$MCU_REPO"
cd "$MCU_REPO"
make check-generated
make test-host
~~~

个人目录安装只供发现技能。Makefile 直接调用 .agents/skills/mcu-tools 下的 scripts 和 tests。主机测试需要工程依赖，离线运行前准备好 LVGL、SDL、libmodbus 和工程锁定的 WSS 依赖。部分用例会监听本机回环地址。产品清单或写入审核表有差异时，先与原工程对照，不自动更新批准过的基线。

其他可选依赖按任务提供。页面点位表和 PDF 从相邻的 ../memory/mcu 读取审核资料，也可设置 WASH_DOCS_DIR。Modbus Studio 联调默认使用相邻的 ../modbus，必要时给 test_modbus_studio_integration.py 传入 --modbus-root。字体生成依赖 lv_font_conv，离线时先确认本机缓存。详见[工具清单](tool-map.md)。

## 容器和发布

容器通常只挂载工程目录，无法访问指向外部的链接。需要实体文件时，在技能仓库根目录针对尚未安装工具的独立工程执行以下命令。

~~~sh
dest="$MCU_REPO/.agents/skills/mcu-tools"
test -d "$MCU_REPO" && test -f "$MCU_REPO/Makefile" && test ! -L "$dest" && test ! -e "$dest" &&
  mkdir -p "$MCU_REPO/.agents/skills" &&
  git archive HEAD:skills mcu-tools | tar -xf - -C "$MCU_REPO/.agents/skills"
~~~

发布脚本还依赖 MCU 仓库中 Git 跟踪的文件。临时解包只能用于检查，正式发布前核对项目内已跟踪的版本。工具链以 config/tina-toolchain.lock 为准，可先用 sh .agents/skills/mcu-tools/scripts/run-tina-container.sh --print 查看。通用 SDK 环境由 embedded-linux-sdk 检查。韩国版离线打包保持 GIT_SYNC=0 和 WRITE_USB=0，不自动同步或写盘。设备端路径由启动脚本规定，实机步骤见[验收清单](../tests/验收清单.md)。
