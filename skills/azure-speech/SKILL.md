---
name: azure-speech
description: 使用 Microsoft Azure Speech 为英语学习者合成单词、例句或文章，转写录音，评估跟读或自由口语，结合音素和韵律反馈指导纠音。也用于按区域查询声音、诊断 Azure Speech 配置。普通英语问答和离线词义解释无需调用服务。
---

# Azure Speech 英语练习

先确认用户要听示范、转写还是评估。合成会发送文字，识别和评估会发送录音及参考文本，可能计费。只处理用户指定且允许交给 Azure 的资料。不要把录音交给其他服务。排查环境只做本地检查，明确要求联网时才用 `--online`。

## 调用

将下列 `$speech` 换成相对于本文件的 `scripts/speech.py` 绝对路径。从用户的工作目录运行，输入和输出路径以调用位置为准。使用 Python 3.11+、uv 和 FFmpeg。首次运行 uv 会下载依赖。配置、费用、缓存及故障见[运行说明](references/operations.md)。

```sh
uv run "$speech" doctor
uv run "$speech" voices --learning --detail detailed
uv run "$speech" tts --text "You deserve a better life." --speed 0.8 --output example.mp3
uv run "$speech" stt --audio recording.wav --detail detailed --output words.json
uv run "$speech" assess --audio recording.wav --reference "deserve" --detail detailed
uv run "$speech" assess --audio talk.m4a --unscripted
```

- 缺密钥时请用户在本机私密终端执行 `auth login`。不索取密钥、不查看环境变量值、不代填。云端会话未必能访问本机凭据。
- 合成默认美式英语。英音用 `--language en-GB`。选声音、语速、SSML 或时间戳时读[声音与合成](references/voices.md)。
- 只需文字用 `stt`。跟读用 `assess --reference` 或 `--reference-file`，自由口语用 `--unscripted`。多句或句中停顿很长时加 `--continuous`。仅在需要美式韵律分析且接受额外费用时加 `--prosody`。
- 默认 JSON 摘要。要纠音直接选 `--detail detailed`。长录音优先加 `--output` 保存结果，按需读取。需要完整证据时用 `--detail full --output report.json` 或 `--raw service.json`。避免为查看更多细节重复上传。分享文件前核对隐私。
- 看退出码和 `success`。文件重名换路径。鉴权失败核对区域和来源。限流先检查额度。请求超时可能已计费，先确认已完成的部分，避免自动重做。

## 如何教跟读

1. 读[评分解释](references/pronunciation.md)。先确认口音、录音质量和参考文本。给出目标词的标准国际音标（IPA），标明口音和来源。服务没有返回的标音或重音按词典资料单独说明。
2. 只列实际返回的评分。长文用具体片段举例。本地比对、停顿阈值、教学推测和服务标记分别说明。无依据时说明缺少哪些信息。
3. 优先选一两个值得练习的音。结合上下文、音节、候选音素和对照录音，用通俗中文解释可能偏差。低分不能证明读成某个音。考虑英美差异、弱读和连读。
4. 给出舌位、嘴型或气流提示，再给一组只差目标音的词。按用户需要生成正常和慢速示范。邀请用户用同一参考、口音和设置再读一次，对照具体变化，不用单次分数给学习者定级。
