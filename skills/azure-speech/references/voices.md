# 声音与合成

在技能目录运行示例。先用当前资源的声音列表确认可用性。以下名称是试听起点，清晰度和偏好由学习者判断。

| 口音 | 建议试听 |
| --- | --- |
| 美式 | en-US-JennyNeural（默认）、en-US-GuyNeural |
| 英式 | en-GB-SoniaNeural（英音默认） |

```sh
uv run scripts/speech.py voices --language en-GB --gender Female --type Neural --detail detailed
uv run scripts/speech.py voices --multilingual --style chat --refresh --detail detailed
uv run scripts/speech.py voices --detail full --output voices.json
uv run scripts/speech.py tts --file article.txt --language en-GB --output article.wav --timestamps words.json
uv run scripts/speech.py tts --text "deserve" --voice en-US-JennyNeural --speed 0.8 --pitch -3 --volume 80 --output word.mp3
echo 'Try again.' | uv run scripts/speech.py tts --output try.wav
uv run scripts/speech.py tts --ssml --file practice.xml --output practice.wav
```

`voices` 用区域 REST 接口读取声音目录。摘要给出匹配总数和前 12 个名称等信息。详细模式提供所有匹配项的 StyleList 和 SecondaryLocaleList（如果存在）。语言筛选包含次要语言。`--learning` 取上表与当前区域可用声音的交集。`--raw` 保存未筛选目录。参考[声音列表字段](https://learn.microsoft.com/azure/ai-services/speech-service/rest-text-to-speech)和[语言支持](https://learn.microsoft.com/azure/ai-services/speech-service/language-support)。

普通文本按段落、句子、标点和空白优先拆分，每段最多 1,800 个字符，保留末尾无标点的文本。语速为 0.5 到 2 倍，音调为相对百分比 -50 到 50，音量为 0 到 100。其他语言显式选择匹配的声音。语音合成标记语言（SSML）可以精细指定发音、停顿和语调。完整输入示例

```xml
<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">
  <voice name="en-US-JennyNeural">deserve<break time="400ms"/>You deserve a break.</voice>
</speak>
```

SSML 自带声音和语调，不与普通参数混用。脚本拒绝外部音频、背景音频、词典、DTD 和大于等于 64,000 字节的 SSML。自行将长 SSML 分成完整文档，控制长停顿。实时合成每请求最多 10 分钟，WebSocket 单轮 SSML 上限 64 KB。不同声音对标签的支持有差异。见[微软限制表](https://learn.microsoft.com/azure/ai-services/speech-service/speech-services-quotas-and-limits)和[语调参数](https://learn.microsoft.com/azure/ai-services/speech-service/speech-synthesis-markup-voice)。

SDK 返回 24 kHz 单声道 16 位采样。脚本逐段拼接后写 WAV，MP3 通过 FFmpeg 编码一次。时间戳 JSON 中 start 和 duration 单位为秒，按合并后的采样时长换算，MP3 播放器可能有编码延迟。没有单词边界事件时返回空列表。见[单词事件](https://learn.microsoft.com/python/api/azure-cognitiveservices-speech/azure.cognitiveservices.speech.speechsynthesiswordboundaryeventargs)。
