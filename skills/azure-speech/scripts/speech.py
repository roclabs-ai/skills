# /// script
# requires-python = ">=3.11"
# dependencies = ["azure-cognitiveservices-speech==1.53.1", "keyring==25.7.0", "defusedxml==0.7.1"]
# ///
"""Azure Speech skill entry point."""
import argparse
import json
import sys
from pathlib import Path

import common as c


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Argparse errors can echo unknown arguments, including credentials.
        self.exit(2, '{"success":false,"error":"Invalid arguments. See --help. Never pass a key on the command line."}\n')


def parser():
    root = Parser(description="Azure Speech · use auth login in a private terminal")
    commands = root.add_subparsers(dest="command", required=True)
    auth = commands.add_parser("auth").add_subparsers(dest="action", required=True)
    auth.add_parser("login").add_argument("--region", help="Azure region, default eastus")
    auth.add_parser("status")
    auth.add_parser("logout")
    commands.add_parser("doctor").add_argument("--online", action="store_true",
                                               help="Check credentials using the regional voices endpoint")
    voices = commands.add_parser("voices")
    voices.add_argument("--language")
    voices.add_argument("--gender", type=str.title, choices=["Female", "Male", "Neutral"])
    voices.add_argument("--type", dest="voice_type")
    voices.add_argument("--style")
    for option in ("learning", "multilingual", "refresh"):
        voices.add_argument("--" + option, action="store_true")
    tts = commands.add_parser("tts")
    source = tts.add_mutually_exclusive_group()
    source.add_argument("--text")
    source.add_argument("--file", type=Path, help="UTF-8 file, otherwise read stdin")
    tts.add_argument("--ssml", action="store_true", help="Input is a complete speak document")
    tts.add_argument("--voice")
    tts.add_argument("--speed", type=float, help="0.5 to 2")
    tts.add_argument("--pitch", type=int, help="Relative percent (-50 to 50)")
    tts.add_argument("--volume", type=int, help="Absolute volume (0 to 100)")
    tts.add_argument("--cache", action="store_true", help="Cache synthesized speech locally")
    tts.add_argument("--timestamps", type=Path, help="Word timing JSON file")
    tts.add_argument("--output", required=True, type=Path, help="Destination .wav or .mp3")
    stt = commands.add_parser("stt")
    stt.add_argument("--auto", nargs="+", metavar="LOCALE", help="2-4 candidate languages at start")
    stt.add_argument("--format", choices=["text", "json"], default="json")
    assess = commands.add_parser("assess")
    mode = assess.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reference")
    mode.add_argument("--reference-file", type=Path)
    mode.add_argument("--unscripted", action="store_true")
    assess.add_argument("--prosody", action="store_true", help="Optional paid en-US add-on")
    assess.add_argument("--continuous", action="store_true", help="Multiple sentences, automatic above 30 s")
    for p in (tts, stt, assess):
        p.add_argument("--language", help="Locale, default en-US")
    for p in (stt, assess):
        p.add_argument("--audio", type=Path, required=True)
    for p in (voices, stt, assess):
        p.add_argument("--detail", choices=["summary", "detailed", "full"], default="summary")
        p.add_argument("--output", type=Path, help="Save selected detail, print compact summary")
        p.add_argument("--raw", type=Path, help="Save original service JSON")
    return root


def run(a):
    if a.command == "auth":
        return c.auth(a)
    if a.command == "doctor":
        return c.doctor(a.online)
    files = [getattr(a, k, None) for k in ("output", "raw", "timestamps")]
    c.preflight([p for p in files if p])
    if getattr(a, "language", None):
        c.locale(a.language)
    if a.command == "tts":
        from synthesis import synthesize
        return synthesize(a)
    plain = getattr(a, "format", None) == "text"
    if a.command == "voices":
        raw, render = c.voices(a)
    else:
        from recognition import recognize
        raw, render = recognize(a)
    result = render(a.detail)
    if a.raw:
        c.write(a.raw, raw)
    if a.output:
        c.write(a.output, result["recognized"] if plain else result)
        result = render("summary")
        result["file"] = str(a.output.resolve())
        if len(result.get("recognized", "")) > 500:
            result["recognized"] = result["recognized"][:500] + "…"
    if a.raw:
        result["raw_file"] = str(a.raw.resolve())
    if plain and not a.output:
        if a.raw:
            print(json.dumps({"raw_file": result["raw_file"]}), file=sys.stderr)
        return result["recognized"]
    return result


def main():
    try:
        result = run(parser().parse_args())
        print(result if isinstance(result, str) else json.dumps({"success": True, **result}, ensure_ascii=False))
        return 0 if not isinstance(result, dict) or result.get("success", True) else 1
    except Exception as exc:
        message = str(exc) if isinstance(exc, c.Error) else "Operation failed. Check files, dependencies and doctor."
        print(json.dumps({"success": False, "error": message}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
