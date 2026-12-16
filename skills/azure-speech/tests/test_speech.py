# /// script
# requires-python = ">=3.11"
# dependencies = ["azure-cognitiveservices-speech==1.53.1", "keyring==25.7.0", "defusedxml==0.7.1"]
# ///
"""Offline tests. No real credentials or service connections."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import azure.cognitiveservices.speech as sdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import common as c
import recognition as r
import speech
import synthesis as t

SECRET = "offline-test-value"
PA = "PronunciationAssessment"
WORD = {"Word": "deserve", "Offset": 5000000, "Duration": 1000000,
        PA: {"AccuracyScore": 65, "ErrorType": "Mispronunciation",
             "Feedback": {"Break": {"UnexpectedBreak": {"Confidence": .86}},
                          "Intonation": {"ErrorTypes": ["Monotone"]}}},
        "Syllables": [{"Syllable": "dɪ", PA: {"AccuracyScore": 73}}],
        "Phonemes": [{"Phoneme": "ɪ", PA: {"AccuracyScore": 53,
                      "NBestPhonemes": [{"Phoneme": "ə", "Score": 74}]}}]}
ROW = {"DisplayText": "Deserve.", "NBest": [{"Lexical": "deserve", "Confidence": .91,
       PA: {"AccuracyScore": 65, "PronScore": 62}, "Words": [WORD]}]}


class Events(unittest.TestCase):
    def test_canceled(self):
        for field in ("code", "error_code"):
            for reason, expected in (("TooManyRequests", "429"), ("AuthenticationFailure", "Authorization"),
                                     ("Forbidden", "quota")):
                with self.assertRaisesRegex(c.Error, expected):
                    c.canceled(NS(**{field: NS(name=reason)}, error_details=SECRET))

    def test_events(self):
        class Signal:
            def connect(self, handler):
                self.handler = handler

        class Recognizer:
            recognized, canceled, session_stopped = Signal(), Signal(), Signal()
            stopped = False

            def start_continuous_recognition(self):
                for text in ("one", "two"):
                    self.recognized.handler(NS(result=NS(reason=sdk.ResultReason.RecognizedSpeech, text=text)))
                self.canceled.handler(NS(result=NS(reason=sdk.ResultReason.Canceled,
                    cancellation_details=NS(reason=sdk.CancellationReason.EndOfStream))))

            def stop_continuous_recognition(self):
                self.stopped = True

        rec = Recognizer()
        self.assertEqual([x.text for x in r.collect(sdk, rec, True, 1)], ["one", "two"])
        self.assertTrue(rec.stopped)

    def test_timeout(self):
        from threading import Event
        release = Event()
        try:
            with self.assertRaisesRegex(c.Error, "timeout"):
                c.bounded(release.wait, .01)
        finally:
            release.set()

    def test_synthesis_event(self):
        from datetime import timedelta
        with patch.object(sdk, "SpeechSynthesizer") as maker, patch.object(c, "key", return_value=SECRET):
            synth = maker.return_value
            def speak(doc):
                callback = synth.synthesis_word_boundary.connect.call_args.args[0]
                callback(NS(text="hello", audio_offset=1000000, duration=timedelta(seconds=.4),
                            boundary_type=sdk.SpeechSynthesisBoundaryType.Word))
                return NS(get=lambda: NS(reason=sdk.ResultReason.SynthesizingAudioCompleted,
                                         audio_data=bytes(24000)))
            synth.speak_ssml_async.side_effect = speak
            _, words = t.request("<speak/>", "eastus")
            self.assertEqual(words, [{"word": "hello", "start": .1, "duration": .4}])


class Speech(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "测试 audio"
        self.base.mkdir()
        self.wav = self.base / "录音.wav"
        self.make_wave(1)
        self.env = self.enterContext(patch.dict(os.environ, {"PATH": os.environ["PATH"],
                                     "AZURE_SPEECH_KEY": SECRET}, clear=True))
        self.enterContext(patch.object(c, "HOME", self.base))
        self.store = self.enterContext(patch.object(c, "vault")).return_value
        self.store.get_password.return_value = None
        self.client = self.enterContext(patch("urllib.request.build_opener")).return_value
        self.collect = self.enterContext(patch.object(r, "collect"))
        self.request = self.enterContext(patch.object(t, "request"))

    def make_wave(self, seconds):
        with wave.open(str(self.wav), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(b"\x01\x00" * 16000 * seconds)

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["speech.py", *map(str, args)]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                actual = speech.main()
            except SystemExit as exc:
                actual = exc.code
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())
        self.assertEqual(actual, code, err.getvalue())
        if code and not (args == ("doctor",) and out.getvalue()):
            self.assertFalse(out.getvalue())
            return json.loads(err.getvalue())
        return json.loads(out.getvalue())

    def test_auth(self):
        self.env["SPEECH_KEY"] = "secondary"
        self.assertEqual(c.key(), SECRET)
        self.store.get_password.assert_not_called()
        del self.env["AZURE_SPEECH_KEY"]
        self.assertEqual(c.key(), "secondary")
        del self.env["SPEECH_KEY"]
        self.store.get_password.return_value = SECRET
        with patch("sys.stdin.isatty", return_value=True), patch("getpass.getpass", return_value=SECRET):
            self.assertEqual(self.cli("auth", "login", "--region", "westus")["region"], "westus")
        self.store.set_password.assert_called_once_with(c.SERVICE, "key", SECRET)
        self.assertNotIn(SECRET, (self.base / "region").read_text())
        self.cli("auth", "logout")
        self.store.delete_password.assert_called_once()

    def test_missing_and_redaction(self):
        self.cli("auth", "login", "--key", SECRET, code=2)
        del self.env["AZURE_SPEECH_KEY"]
        self.store.get_password.side_effect = RuntimeError(SECRET)
        self.assertFalse(self.cli("auth", "status")["key_present"])
        self.cli("doctor", code=1)
        self.client.open.assert_not_called()
        self.cli("doctor", "--online", code=1)
        self.cli("stt", "--audio", self.wav, code=1)
        self.cli("auth", "logout", code=1)

    def test_voices_cache(self):
        row = {"ShortName": "en-US-JennyNeural", "Gender": "Female", "VoiceType": "Neural",
               "Locale": "en-US", "StyleList": ["chat"], "SecondaryLocaleList": ["fr-FR"]}
        self.client.open.return_value.__enter__.side_effect = lambda: io.BytesIO(json.dumps([row]).encode())
        args = ["voices", "--gender", "female", "--type", "neural", "--learning", "--multilingual",
                "--style", "chat", "--language", "fr-FR", "--detail", "detailed"]
        self.assertEqual(self.cli(*args)["voices"], [row])
        self.assertEqual(self.cli("voices", "--language", "en-GB")["count"], 0)
        self.assertEqual(self.client.open.call_count, 1)
        self.cli("voices", "--refresh")
        self.assertEqual(self.client.open.call_count, 2)

    @patch("time.sleep")
    def test_network(self, sleep):
        for status in (401, 429, 503, None):
            self.client.open.reset_mock()
            self.client.open.side_effect = (urllib.error.HTTPError("", status, SECRET, {}, None)
                                            if status else TimeoutError(SECRET))
            self.cli("doctor", "--online", code=1)
            self.assertEqual(self.client.open.call_count, 1 if status == 401 else 3)
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [1, 2] * 3)

    def test_synthesis(self):
        self.request.return_value = (bytes(48000), [{"word": "a", "start": .1}])
        text = ("A & B < C. " * 200).strip()
        parts = list(t.chunks(text))
        self.assertEqual(" ".join(parts), text)
        self.assertTrue(all(len(p) <= 1800 for p in parts))
        output = self.base / "长句.wav"
        stamps = self.base / "words.json"
        args = ["tts", "--text", text, "--cache", "--speed", ".8", "--pitch", "-2"]
        info = self.cli(*args, "--output", output, "--timestamps", stamps)
        self.assertEqual(info["duration"], len(parts))
        self.assertEqual(json.loads(stamps.read_text())[1]["start"], 1.1)
        self.assertIn("&amp; B &lt;", self.request.call_args.args[0])
        self.cli(*args, "--output", output, code=1)
        self.request.reset_mock()
        self.cli(*args, "--output", self.base / "复用.mp3")
        self.request.assert_not_called()
        self.cli(*args, "--volume", "65", "--output", self.base / "new.wav")
        self.assertTrue(self.request.called)

    def test_inputs(self):
        args = ["tts", "--output", self.base / "x.wav"]
        self.cli(*args, "--text", "a", "--speed", "0", code=1)
        self.cli(*args, "--text", "<!DOCTYPE x><speak/>", "--ssml", code=1)
        self.request.assert_not_called()
        self.request.return_value = (bytes(2400), [])
        ssml = '<speak><voice name="en-US-JennyNeural">word</voice></speak>'
        with patch("sys.stdin", io.StringIO(ssml)):
            self.cli(*args, "--ssml")
        self.assertEqual(self.request.call_args.args[0], ssml)

    def test_external_ssml(self):
        for tag in ("audio", "lexicon", "mstts:backgroundaudio"):
            with self.subTest(tag=tag):
                doc = ('<speak xmlns:mstts="https://www.w3.org/2001/mstts">'
                       f'<{tag} src="https://example.invalid/private"/>'
                       '<voice name="en-US-JennyNeural">test</voice></speak>')
                self.cli("tts", "--ssml", "--text", doc, "--output", self.base / "x.wav", code=1)
        self.request.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_private_output(self):
        self.request.return_value = (bytes(4800), [])
        old = os.umask(0o022)
        try:
            for ext in ("wav", "mp3"):
                output = self.base / ("demo." + ext)
                stamps = self.base / (ext + ".json")
                self.cli("tts", "--text", "test", "--output", output, "--timestamps", stamps)
                for path in (output, stamps):
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        finally:
            os.umask(old)

    def test_saved_transcript_preview(self):
        text = "a" * 600 + "private tail"
        self.collect.return_value = [NS(json=json.dumps({"DisplayText": text}))]
        path = self.base / "long.txt"
        result = self.cli("stt", "--audio", self.wav, "--format", "text", "--output", path)
        self.assertEqual(result["recognized"], text[:500] + "…")
        self.assertEqual(path.read_text(), text)

    def test_audio(self):
        for ext in ("mp3", "m4a", "ogg", "flac"):
            path = self.base / ("录音." + ext)
            t.ffmpeg("-i", self.wav, path)
            with tempfile.TemporaryDirectory() as tmp:
                _, duration = r.prepare(path, Path(tmp))
                self.assertAlmostEqual(duration, 1, delta=.1)

    def test_reference_file(self):
        self.collect.return_value = [NS(json=json.dumps(ROW))]
        path = self.base / "原文.txt"
        for text, continuous in (("deserve", False), ("Mr. Lee paid 3.14 dollars.", False),
                                 ("One. Two.", True)):
            path.write_text(text, encoding="utf-8")
            for mode, value in (("--reference", text), ("--reference-file", path)):
                self.cli("assess", "--audio", self.wav, mode, value)
                self.assertEqual(self.collect.call_args.args[2], continuous)

    def test_playlist(self):
        playlist = self.base / "playlist.mp3"
        playlist.write_text("ffconcat version 1.0\nfile '录音.wav'\n", encoding="utf-8")
        self.cli("stt", "--audio", playlist, code=1)
        self.collect.assert_not_called()

    def test_stt(self):
        self.collect.return_value = [NS(json=json.dumps(ROW))] * 2
        result = self.cli("stt", "--audio", self.wav, "--detail", "detailed")
        self.assertEqual(result["recognized"], "Deserve. Deserve.")
        self.assertEqual(result["words"][0]["offset"], .5)
        self.assertEqual(result["segments"][1]["confidence"], .91)
        self.assertTrue(self.collect.call_args.args[2])
        self.cli("stt", "--audio", self.wav, "--auto", "en-GB", "en-US", code=1)

    def test_auto_and_text(self):
        self.collect.return_value = [NS(json=json.dumps(ROW))]
        with patch.object(sdk, "AutoDetectSourceLanguageResult", return_value=NS(language="en-US")):
            result = self.cli("stt", "--audio", self.wav, "--auto", "en-US", "zh-CN")
            self.assertEqual(result["language"], "en-US")
        path = self.base / "text.txt"
        self.cli("stt", "--audio", self.wav, "--format", "text", "--output", path)
        self.assertEqual(path.read_text(), "Deserve.")

    def test_text_file(self):
        self.request.return_value = (bytes(2400), [])
        src = self.base / "example.txt"
        src.write_text("Tea & coffee.", encoding="utf-8")
        self.cli("tts", "--file", src, "--language", "en-GB", "--output", self.base / "uk.wav")
        doc = self.request.call_args.args[0]
        self.assertIn("en-GB-SoniaNeural", doc)
        self.assertIn("Tea &amp; coffee.", doc)

    def test_word(self):
        self.collect.return_value = [NS(json=json.dumps(ROW))]
        result = self.cli("assess", "--audio", self.wav, "--reference", "deserve", "--detail", "detailed")
        self.assertFalse(self.collect.call_args.args[2])
        self.assertEqual(result["scores"], {"accuracy": 65, "pronunciation": 62})
        word = result["words"][0]
        self.assertEqual(word["phonemes"][0]["candidates"][0]["phoneme"], "ə")
        self.assertEqual(word["syllables"][0]["accuracy"], 73)
        self.assertEqual(word["local_break_hints"], ["UnexpectedBreak"])

    def test_sentence(self):
        self.collect.return_value = [NS(json=json.dumps(ROW))]
        output = self.base / "full.json"
        raw = self.base / "raw.json"
        args = ["assess", "--audio", self.wav, "--reference", "You deserve a better life.", "--prosody"]
        info = self.cli(*args, "--output", output, "--raw", raw, "--detail", "full")
        self.assertNotIn("azure", info)
        self.assertEqual(json.loads(output.read_text())["azure"], [ROW])
        self.assertEqual(json.loads(raw.read_text()), [ROW])
        self.cli(*args, "--language", "en-GB", code=1)

    def test_long(self):
        self.make_wave(31)
        self.collect.return_value = [NS(json=json.dumps(ROW))] * 2
        args = ["assess", "--audio", self.wav]
        result = self.cli(*args, "--reference", "You deserve deserve")
        self.assertTrue(self.collect.call_args.args[2])
        self.assertEqual(result["local_alignment"][0]["type"], "Omission")
        self.assertNotIn("scores", result)
        self.assertNotIn("local_alignment", self.cli(*args, "--unscripted"))
        self.assertEqual(r.alignment("a b", "a x b")[0]["type"], "Insertion")

    def test_real_sdk_config(self):
        for reference, continuous in (("hello", False), ("hello", True), ("", True)):
            cfg = r.assessment_config(sdk, reference, "en-US", continuous, True)
            data = json.loads(cfg.to_json())
            self.assertEqual(data.get("enableMiscue", False), bool(reference) and not continuous)
            self.assertEqual(data["phonemeAlphabet"], "IPA")
            self.assertEqual(data["nbestPhonemeCount"], 5)
            self.assertTrue(data["enableProsodyAssessment"])


if __name__ == "__main__":
    unittest.main()
