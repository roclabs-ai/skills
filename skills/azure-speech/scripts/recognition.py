"""File recognition, continuous assessment and lossless service evidence."""
import difflib
import json
import re
import tempfile
import threading
import wave
from pathlib import Path

import common as c
from synthesis import ffmpeg

SCORES = {"AccuracyScore": "accuracy", "PronScore": "pronunciation", "FluencyScore": "fluency",
          "CompletenessScore": "completeness", "ProsodyScore": "prosody"}


def prepare(path, folder):
    c.require(path.is_file() and path.suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".ogg"),
              "Expected WAV, MP3, M4A, FLAC or OGG file.")
    normal = False
    try:
        with wave.open(str(path)) as audio:
            normal = audio.getparams()[:3] == (1, 2, 16000)
    except (wave.Error, EOFError):
        pass
    if not normal:
        dst = folder / "input.wav"
        ffmpeg("-protocol_whitelist", "file", "-format_whitelist", "wav,mp3,mov,flac,ogg",
               "-i", path.resolve(), "-vn", "-ac", "1",
               "-ar", "16000", "-c:a", "pcm_s16le", dst)
        path = dst
    with wave.open(str(path)) as audio:
        duration = audio.getnframes() / audio.getframerate()
    c.require(duration > 0, "Empty recording.")
    return path, duration


def assessment_config(sdk, reference, lang, continuous, prosody):
    config = sdk.PronunciationAssessmentConfig(
        reference_text=reference,
        grading_system=sdk.PronunciationAssessmentGradingSystem.HundredMark,
        granularity=sdk.PronunciationAssessmentGranularity.Phoneme,
        enable_miscue=bool(reference) and not continuous)
    if lang == "en-US":
        config.phoneme_alphabet = "IPA"
        config.nbest_phoneme_count = 5
        if prosody:
            config.enable_prosody_assessment()
    return config


def collect(sdk, recognizer, continuous, timeout):
    results, errors = [], []
    done = threading.Event()

    def receive(result):
        if result.reason == sdk.ResultReason.RecognizedSpeech:
            results.append(result)
        elif result.reason == sdk.ResultReason.Canceled:
            details = result.cancellation_details
            if details.reason != sdk.CancellationReason.EndOfStream:
                errors.append(details)
            done.set()

    if continuous:
        recognizer.recognized.connect(lambda evt: receive(evt.result))
        recognizer.canceled.connect(lambda evt: receive(evt.result))
        recognizer.session_stopped.connect(lambda evt: done.set())
        recognizer.start_continuous_recognition()
        try:
            c.require(done.wait(timeout), "Continuous recognition timed out. No automatic retry.")
        finally:
            recognizer.stop_continuous_recognition()
    else:
        receive(recognizer.recognize_once())
    if errors:
        c.canceled(errors[0])
    c.require(results, "No recognized speech. Check silence and locale.")
    return results


def scores(item):
    pa = item.get("PronunciationAssessment", {})
    return {label: pa[key] for key, label in SCORES.items() if pa.get(key) is not None}


def detail_word(word):
    result = {"word": word.get("Word", ""), **scores(word)}
    for field in ("Offset", "Duration"):
        if field in word:
            result[field.lower()] = word[field] / 1e7
    if "Confidence" in word:
        result["confidence"] = word["Confidence"]
    pa = word.get("PronunciationAssessment", {})
    if pa.get("ErrorType") not in (None, "None"):
        result["error"] = pa["ErrorType"]
    feedback = pa.get("Feedback", {})
    if feedback:
        result["feedback"] = feedback
        breaks = feedback.get("Break", {})
        hints = [k for k in ("MissingBreak", "UnexpectedBreak")
                 if (breaks.get(k, {}).get("Confidence") or 0) > .75]
        if hints:
            result["local_break_hints"] = hints
    for group, label in (("Syllables", "Syllable"), ("Phonemes", "Phoneme")):
        units = []
        for unit in word.get(group, []):
            item = scores(unit)
            if unit.get(label):
                item[label.lower()] = unit[label]
            candidates = unit.get("PronunciationAssessment", {}).get("NBestPhonemes")
            if candidates:
                item["candidates"] = [{"phoneme": p["Phoneme"], "score": p["Score"]} for p in candidates]
            units.append(item)
        if units:
            result[group.lower()] = units
    return result


def alignment(reference, spoken):
    def tokens(text):
        return re.findall(r"[一-鿿]|[^\W_一-鿿]+(?:'[^\W_一-鿿]+)*", text.casefold().replace("’", "'"))
    left, right = tokens(reference), tokens(spoken)
    differences = []
    for op, i, j, k, m in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if op != "equal":
            differences.append({"type": {"delete": "Omission", "insert": "Insertion",
                                         "replace": "Mismatch"}[op],
                                "reference_index": i, "expected": left[i:j], "heard": right[k:m]})
    return differences


def render(raw, languages, reference, assess, continuous, level):
    segments, words, lexical = [], [], []
    for index, row in enumerate(raw):
        best = (row.get("NBest") or [{}])[0]
        text = row.get("DisplayText") or best.get("Display") or best.get("Lexical", "")
        lexical.append(best.get("Lexical") or text)
        segment = {"text": text, **scores(best)}
        if languages[index]:
            segment["language"] = languages[index]
        if "Confidence" in best:
            segment["confidence"] = best["Confidence"]
        for k in ("Offset", "Duration"):
            if k in row:
                segment[k.lower()] = row[k] / 1e7
        segments.append(segment)
        words.extend(detail_word(w) for w in best.get("Words", []))
    out = {"recognized": " ".join(s["text"] for s in segments), "segment_count": len(raw)}
    if len(set(languages)) == 1 and languages[0]:
        out["language"] = languages[0]
    if len(raw) == 1 and "confidence" in segments[0]:
        out["confidence"] = segments[0]["confidence"]
    if assess:
        out["mode"] = "scripted" if reference else "unscripted"
        out["continuous"] = continuous
        if not any(any(k in s for k in SCORES.values()) for s in segments):
            out["warning"] = "No service scores returned. Check assessment locale and recording."
        if reference:
            out["reference"] = reference
        if len(raw) == 1:
            out["scores"] = scores((raw[0].get("NBest") or [{}])[0])
        else:
            out["score_scope"] = "per_segment"
            out["segment_scores"] = [{k: s[k] for k in SCORES.values() if k in s} for s in segments[:5]]
        issues = [w for w in words if w.get("error") or w.get("local_break_hints")
                  or w.get("feedback", {}).get("Intonation", {}).get("ErrorTypes")
                  or w.get("feedback", {}).get("Break", {}).get("ErrorTypes")]
        out["issues"] = [{k: v for k, v in w.items() if k not in ("phonemes", "syllables")}
                         for w in issues[:5]]
        if continuous and reference:
            out["local_alignment"] = alignment(reference, " ".join(lexical))
    if level != "summary":
        out.update(words=words, segments=segments)
        if level == "full":
            out["azure"] = raw
    else:
        for k in ("recognized", "reference"):
            if len(out.get(k, "")) > 500 and assess:
                out[k] = out[k][:500] + "…"
        if "local_alignment" in out:
            out["local_alignment"] = out["local_alignment"][:5]
            for diff in out["local_alignment"]:
                for k in ("heard", "expected"):
                    diff[k] = diff[k][:12]
    return out


def multiple_sentences(text):
    text = re.sub(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|e\.g|i\.e)\.", "", text, flags=re.I)
    return bool(re.search(r"(?:[.!?]\s+|[。！？]\s*|\n+)\S", text))


def recognize(a):
    import azure.cognitiveservices.speech as sdk
    assess = a.command == "assess"
    lang = a.language or "en-US"
    reference = ""
    auto = getattr(a, "auto", None)
    if auto:
        c.require(not a.language and 2 <= len(auto) <= 4 and
                  len({c.locale(v).split("-")[0] for v in auto}) == len(auto),
                  "Use 2-4 distinct base languages with --auto and omit --language.")
    if assess:
        c.require(not a.prosody or lang == "en-US", "Prosody requires en-US.")
        if not a.unscripted:
            reference = (a.reference_file.read_text(encoding="utf-8-sig") if a.reference_file else a.reference).strip()
            c.require(reference, "Reference cannot be blank.")
    with tempfile.TemporaryDirectory() as tmp:
        path, seconds = prepare(a.audio, Path(tmp))
        continuous = (not assess or seconds > 30 or a.continuous
                      or a.unscripted or multiple_sentences(reference))
        config = sdk.SpeechConfig(subscription=c.key(), region=c.region())
        config.output_format = sdk.OutputFormat.Detailed
        config.request_word_level_timestamps()
        options = {"auto_detect_source_language_config": sdk.languageconfig.AutoDetectSourceLanguageConfig(
            languages=auto)} if auto else {"language": lang}
        recognizer = sdk.SpeechRecognizer(speech_config=config, audio_config=sdk.audio.AudioConfig(
            filename=str(path.resolve())), **options)
        if assess:
            pa = assessment_config(sdk, reference, lang, continuous, a.prosody)
            pa.apply_to(recognizer)
        timeout = 60 + seconds * 2
        results = c.bounded(lambda: collect(sdk, recognizer, continuous, timeout), timeout + 15)
        raw = [json.loads(result.json) for result in results]
        languages = [sdk.AutoDetectSourceLanguageResult(r).language if auto else lang for r in results]
        del recognizer
    return raw, lambda level: render(raw, languages, reference, assess, continuous, level)
