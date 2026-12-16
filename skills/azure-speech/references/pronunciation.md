# 转写和发音评估

```sh
uv run scripts/speech.py stt --audio talk.flac --auto en-US zh-CN --detail detailed --output transcript.json
uv run scripts/speech.py stt --audio talk.ogg --language en-GB --format text
uv run scripts/speech.py assess --audio sentence.wav --reference "You deserve a better life." --prosody --detail detailed
uv run scripts/speech.py assess --audio reading.m4a --reference-file article.txt --detail full --output report.json --raw original.json
uv run scripts/speech.py assess --audio answer.mp3 --unscripted --detail detailed
```

录音限定本地 WAV、MP3、M4A、FLAC、OGG。已是单声道 16 kHz 16 位 PCM WAV 时直接使用，其他格式由 FFmpeg 转换到临时目录。转写使用连续识别。`--auto` 在开头从 2 至 4 个不同语言的候选中选一种，即使实际语言不在其中也可能选出结果。不能用它区分英美口音。详见[语言识别](https://learn.microsoft.com/azure/ai-services/speech-service/language-identification)。

## 读懂结果

默认 en-US、百分制、音素粒度。详细结果中 offset、duration 单位为秒。识别 confidence 表示识别假设的可信程度，不能当发音分。原始 JSON 存为按识别顺序排列的服务响应数组，保留服务的原始时间单位。只显示确实返回的分数。

| 服务字段 | 输出 | 解释 |
| --- | --- | --- |
| AccuracyScore | accuracy | 与目标发音的接近程度 |
| FluencyScore | fluency | 语流是否顺畅 |
| CompletenessScore | completeness | 参考文本的覆盖程度，自由口语不据此评分 |
| ProsodyScore | prosody | 重音、节奏、语调等 |
| PronScore | pronunciation | 服务给出的综合发音评分 |

- 短句单次识别遇到静音可能提前结束。有参考时启用 EnableMiscue，读取 Omission（漏读）、Insertion（多读）、Mispronunciation（可能错读）。多句、自由口语、超过 30 秒或显式连续时使用连续识别，关闭服务端 EnableMiscue。若短句被静音截断，先检查录音，再考虑连续模式。
- 连续模式有参考时用识别词序与参考做本地差异比对。`local_alignment` 的 Omission、Insertion 和 Mismatch 是候选差异。数字、缩写、分词和识别偏差都可能产生误报。多段时摘要展示前五段评分，详细结果看 segments，不计算虚假的整篇 PronScore。摘要最多列出五处问题，长评估文本会截短。
- en-US 请求 IPA 和最多五个候选音素。音节、候选实际发音和可选的韵律评估仅适用于 en-US。zh-CN 可返回 SAPI 音素名。其他语言可能只有音素分数。en-GB 保持英音模型，不为了得到 IPA 改成美音。核对[功能与语言限制](https://learn.microsoft.com/azure/ai-services/speech-service/how-to-pronunciation-assessment)。
- 详细模式读取 words、syllables、phonemes 及 candidates。NBestPhonemes 的 Score 是候选匹配信息，不能解释为用户确实发出了这个音的概率。保留 Feedback 中的 Break 和 Intonation。若 MissingBreak 或 UnexpectedBreak 的 Confidence 大于 0.75，脚本给出 local_break_hints。Monotone 看整句话的音高变化，勿逐词判错。
- 自由口语不给参考文本，不推断漏读或多读。自由评估使用的转写模型与普通转写不同，需独立转写时说明另一次请求的费用。

## 教学示例

以美式 deserve /dɪˈzɝv/ 为例，重音在第二个音节。若词尾 /v/ 分数较低且 /f/ 排在候选前面，可以说“结尾可能偏清，先试试让上牙轻触下唇，送气时感受喉咙轻轻振动”。对照 fan / van、safe / save，再回到 deserve 和 You deserve a break。单次弱读、尾音清化或录音裁切都可能影响结果。这个例子不代表某次实测。
