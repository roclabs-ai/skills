"""Synthesize SSML to uniform PCM chunks, then encode once."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from defusedxml import ElementTree

import common as c

RATE = 24000
DEFAULTS = {"en-US": "en-US-JennyNeural", "en-GB": "en-GB-SoniaNeural"}


def ffmpeg(*args):
    tool = shutil.which("ffmpeg")
    c.require(tool, "Install FFmpeg for conversion and MP3 output.")
    try:
        subprocess.run([tool, "-nostdin", "-v", "error", "-n", *args],
                       check=True, capture_output=True, timeout=300)
    except subprocess.SubprocessError:
        raise c.Error("Audio conversion failed. Check format and FFmpeg codecs.") from None


def chunks(text, limit=1800):
    text = text.strip()
    while len(text) > limit:
        part = text[:limit]
        end = limit
        for pattern in (r"\n+", r"(?<=[.!?。！？])\s*","[,;:，；]", r"\s+"):
            matches = list(re.finditer(pattern, part))
            if matches and matches[-1].end() >= limit // 3:
                end = matches[-1].end()
                break
        yield text[:end].strip()
        text = text[end:].lstrip()
    if text:
        yield text


def documents(a):
    if a.file:
        text = a.file.read_text(encoding="utf-8-sig")
    elif a.text is not None:
        text = a.text
    else:
        c.require(not sys.stdin.isatty(), "Provide --text, --file or stdin.")
        text = sys.stdin.read()
    c.require(text.strip(), "Empty text.")
    if a.ssml:
        c.require(not a.voice and not a.language and a.speed is a.pitch is a.volume is None,
                  "Set voice, language and prosody inside SSML.")
        c.require(len(text.encode()) < 64000, "Split long SSML into complete documents.")
        root = ElementTree.fromstring(text, forbid_dtd=True)
        voices = [v.get("name") for v in root.iter() if v.tag.split("}")[-1] == "voice"]
        c.require(root.tag.split("}")[-1] == "speak" and voices and all(voices), "Expected speak and named voice.")
        external = {"audio", "backgroundaudio", "lexicon"}
        c.require(not any(t.tag.split("}")[-1].lower() in external for t in root.iter()),
                  "External SSML audio and lexicons are disabled.")
        return voices, [text]
    lang = a.language or "en-US"
    voice = a.voice or DEFAULTS.get(lang)
    c.require(voice and re.fullmatch("[A-Za-z0-9:._-]+", voice), "Select --voice from voices for this locale.")
    speed = a.speed if a.speed is not None else 1
    pitch = a.pitch or 0
    c.require(.5 <= speed <= 2 and -50 <= pitch <= 50, "Invalid speed or pitch.")
    c.require(a.volume is None or 0 <= a.volume <= 100, "Invalid volume.")
    volume = "" if a.volume is None else f' volume="{a.volume}"'
    prefix = ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
              f'xml:lang={quoteattr(lang)}><voice name={quoteattr(voice)}>'
              f'<prosody rate="{(speed - 1)*100:+.2f}%" pitch="{pitch:+d}%"{volume}>')
    docs = [prefix + escape(s) + "</prosody></voice></speak>" for s in chunks(text)]
    for doc in docs:
        ElementTree.fromstring(doc)
    return voice, docs


def request(doc, location):
    import azure.cognitiveservices.speech as sdk
    config = sdk.SpeechConfig(subscription=c.key(), region=location)
    config.set_speech_synthesis_output_format(sdk.SpeechSynthesisOutputFormat.Raw24Khz16BitMonoPcm)
    synth = sdk.SpeechSynthesizer(speech_config=config, audio_config=None)
    events = []

    def boundary(evt):
        if evt.boundary_type == sdk.SpeechSynthesisBoundaryType.Word:
            events.append({"word": evt.text, "start": evt.audio_offset / 1e7,
                           "duration": evt.duration.total_seconds()})

    synth.synthesis_word_boundary.connect(boundary)
    result = c.bounded(lambda: synth.speak_ssml_async(doc).get(), 180)
    if result.reason != sdk.ResultReason.SynthesizingAudioCompleted:
        c.canceled(result.cancellation_details)
    data = result.audio_data
    c.require(data and len(data) < 600 * RATE * 2, "Empty or truncated synthesis. Shorten the input.")
    return data, events


def segment(doc, location, cache):
    if not cache:
        return request(doc, location)
    token = hashlib.sha256(json.dumps([location, doc, RATE, "pcm16-mono-v1", "1.53.1"]).encode()).hexdigest()
    folder = c.HOME / "tts" / token
    events = c.cached(folder / "words.json", 7 * 86400)
    pcm = folder / "audio.pcm"
    if events is not None and pcm.is_file():
        return pcm.read_bytes(), events
    data, events = request(doc, location)
    c.save_cache(pcm, data)
    c.save_cache(folder / "words.json", events)
    return data, events


def synthesize(a):
    fmt = a.output.suffix.lower()
    c.require(fmt in (".mp3", ".wav"), "Choose .mp3 or .wav.")
    c.require(fmt != ".mp3" or shutil.which("ffmpeg"), "MP3 requires FFmpeg.")
    voice, docs = documents(a)
    events, frames = [], 0
    location = c.region()
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / "merged.wav"
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, RATE, 0, "NONE", ""))
            for doc in docs:
                data, words = segment(doc, location, a.cache)
                if a.timestamps:
                    events.extend(dict(w, start=w["start"] + frames / RATE) for w in words)
                stream.writeframesraw(data)
                frames += len(data) // 2
        if fmt == ".mp3":
            mp3 = audio.with_suffix(fmt)
            ffmpeg("-i", audio, "-codec:a", "libmp3lame", "-b:a", "96k", mp3)
            audio = mp3
        with audio.open("rb") as src, c.private_output(a.output) as dst:
            shutil.copyfileobj(src, dst)
    result = {"voice": voice, "file": str(a.output.resolve()), "duration": frames / RATE, "segments": len(docs)}
    if a.timestamps:
        c.write(a.timestamps, events)
        result.update(timestamps=str(a.timestamps.resolve()), word_count=len(events))
    return result
