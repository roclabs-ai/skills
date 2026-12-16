# 安装、凭据与费用

只复制 `azure-speech/` 即可。在装有 uv 和 FFmpeg 的电脑上，uv 按脚本内联依赖选择 Python 3.11+ 并创建隔离环境。首次下载依赖需要访问 Python 软件源。微软 Speech SDK 需要支持的平台及系统运行库，遇到安装问题可试 `uv run --python 3.12 scripts/speech.py doctor`。参阅[微软 SDK 安装说明](https://learn.microsoft.com/azure/ai-services/speech-service/quickstarts/setup-platform)和[uv 脚本说明](https://docs.astral.sh/uv/guides/scripts/)。

从技能目录开始，在 macOS 的 fish 私密终端运行

```fish
set speech (pwd)/scripts/speech.py
uv run "$speech" auth login --region eastus
uv run "$speech" auth status
uv run "$speech" doctor
uv run "$speech" doctor --online
```

在隐藏提示符输入密钥。区域要匹配 Azure 资源，参阅[区域支持](https://learn.microsoft.com/azure/ai-services/speech-service/regions)。环境变量优先级为 AZURE_SPEECH_KEY、SPEECH_KEY、原生凭据库。区域顺序为 AZURE_SPEECH_REGION、SPEECH_REGION、上次保存的区域、eastus。可用 `set -gx AZURE_SPEECH_REGION westus` 临时调整。只使用公共云区域标识，专用终结点和其他云需另行适配。

通过 keyring 直接使用 macOS Keychain、Windows Credential Manager 或 Linux Secret Service。后者需要可用的桌面密钥服务。无凭据库时让用户在受信环境注入密钥，禁止把密钥拼入参数、聊天、配置或日志。`auth logout` 删除该技能的原生密钥，保留区域，不清除外部环境变量。登录会替换本技能的已存密钥。拒绝明文回退。远程机器需单独配置。

## 运行边界

- `doctor` 检查本机，缺少关键项时输出检查报告并以 1 退出。`doctor --online` 额外请求声音目录，只验证该接口的连通性和权限。其他命令成功返回 0，运行失败返回 1，命令行语法错误返回 2。默认 stdout 是 JSON。`stt --format text` 可直接打印文字。错误发往 stderr。
- 服务请求前确认允许上传。临时转换文件在正常结束时清理。输出文件不会覆盖已有路径。在 macOS 和 Linux 上，新建音频及报告仅供当前用户读写。报告、时间戳、缓存和原始响应可能包含私人内容。账号配置和缓存位于用户主目录的 `.azure-speech-skill/`。声音目录按区域复用 24 小时，可用 `--refresh` 更新。合成只有加 `--cache` 才在 tts 子目录缓存原始采样和单词事件，复用期 7 天。键包含最终 SSML、区域、SDK 版本及采样格式。过期文件可能仍留在磁盘，可按需清理。录音不缓存。
- 仅对只读声音查询的 429、服务故障和网络异常有限重试，遵守短 Retry-After，长等待则返回错误。识别和合成超时后不主动重发。鉴权失败检查区域、密钥及访问权限。403 或 429 检查免费额度、并发、区域容量和限流。失败前已完成的片段可能产生费用。
- 标准实时识别按音频时长计费，神经语音合成按字符计费。基础发音评估按标准语音转文字计费，韵律为附加项。官方 F0 价格表列出标准与自定义实时识别合计每月 5 小时、神经合成每月 50 万字符。以实际资源、地区和套餐为准，不推定免费额度覆盖所有评估或附加项。参阅[价格表](https://azure.microsoft.com/pricing/details/speech/)与[评分计费说明](https://learn.microsoft.com/azure/ai-services/speech-service/pronunciation-assessment-tool#pricing)。
- 离线测试用 `uv run tests/test_speech.py -v`。使用本地生成的音频、模拟服务和真实 SDK 配置对象。只有明确需要联调时才用真实凭据运行在线诊断、合成或录音命令。
