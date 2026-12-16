"""Private configuration, safe file output and regional voice discovery."""
import getpass
import importlib
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import warnings
from pathlib import Path

HOME = Path.home() / ".azure-speech-skill"
SERVICE = "azure-speech-skill"


class Error(Exception):
    """Only static, non-sensitive diagnostics can cross the CLI boundary."""


def require(condition, message):
    if not condition:
        raise Error(message)


def locale(value):
    require(re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})+", value), "Expected a locale such as en-US.")
    return value


def preflight(paths):
    require(len({p.resolve() for p in paths}) == len(paths), "Use distinct output paths.")
    for p in paths:
        require(not p.exists() and not p.is_symlink(), "Destination exists. Choose a new file.")
        p.parent.mkdir(parents=True, exist_ok=True)


def private_output(path):
    return open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600))


def write(path, data):
    if not isinstance(data, (bytes, str)):
        data = json.dumps(data, ensure_ascii=False)
    if isinstance(data, str):
        data = data.encode()
    with private_output(path) as out:
        out.write(data)


def cached(path, ttl):
    try:
        if time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def save_cache(path, data):
    import tempfile
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        f = Path(tmp) / "new"
        write(f, data)
        f.replace(path)


def vault():
    try:
        if sys.platform == "darwin":
            from keyring.backends.macOS import Keyring
        elif sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Keyring
        else:
            from keyring.backends.SecretService import Keyring
        return Keyring()
    except Exception:
        raise Error("Native credential manager unavailable. Use environment variables.") from None


def region(value=None):
    value = value or os.getenv("AZURE_SPEECH_REGION") or os.getenv("SPEECH_REGION")
    if not value:
        path = HOME / "region"
        value = path.read_text().strip() if path.is_file() else "eastus"
    require(re.fullmatch("[a-z][a-z0-9]{1,39}", value), "Invalid region identifier.")
    return value


def credentials():
    secret = os.getenv("AZURE_SPEECH_KEY") or os.getenv("SPEECH_KEY")
    if secret:
        return secret, "environment"
    try:
        secret = vault().get_password(SERVICE, "key")
        return (secret, "native") if secret else (None, "missing")
    except Exception:
        return None, "unavailable"


def key():
    secret, _ = credentials()
    require(secret and secret.strip() and not any(ch.isspace() for ch in secret),
            "Missing or invalid key. Use auth login or check the environment.")
    return secret


def status():
    secret, source = credentials()
    return {"region": region(), "key_present": bool(secret), "source": source}


def auth(a):
    if a.action == "status":
        return status()
    store = vault()
    try:
        return update_auth(a, store)
    except Error:
        raise
    except Exception:
        raise Error("Credential operation failed. Check native vault access and auth status.") from None


def update_auth(a, store):
    if a.action == "login":
        selected = region(a.region)
        require(sys.stdin.isatty(), "Run login in a private interactive terminal.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            secret = getpass.getpass("Speech key: ")
        require(secret and not any(ch.isspace() for ch in secret), "Invalid key input.")
        store.set_password(SERVICE, "key", secret)
        save_cache(HOME / "region", selected)
    elif store.get_password(SERVICE, "key"):
        store.delete_password(SERVICE, "key")
    return status()


def doctor(online):
    info = status()
    deps = {}
    for module in ("azure.cognitiveservices.speech", "keyring", "defusedxml"):
        try:
            importlib.import_module(module)
            deps[module] = True
        except Exception:
            deps[module] = False
    info.update(python=sys.version.split()[0], dependencies=deps,
                ffmpeg=shutil.which("ffmpeg"), online=online)
    if online:
        fetch(info["region"])
        info["voices_authorized"] = True
    info["success"] = bool(info["key_present"] and info["ffmpeg"] and all(deps.values())
                           and sys.version_info >= (3, 11))
    return info


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(location):
    url = f"https://{location}.tts.speech.microsoft.com/cognitiveservices/voices/list"
    request = urllib.request.Request(url, headers={"Ocp-Apim-Subscription-Key": key()})
    client = urllib.request.build_opener(NoRedirect)
    for attempt in range(3):
        try:
            with client.open(request, timeout=12) as response:
                data = json.load(response)
                require(isinstance(data, list) and data, "Invalid voices response.")
                return data
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise Error("Authentication failed. Check key, region and resource access.") from None
            if exc.code != 429 and exc.code < 500:
                raise Error("Voice endpoint rejected request. Check region.") from None
            message = "Rate limit or quota exhausted (429)." if exc.code == 429 else "Azure unavailable."
            delay = exc.headers.get("Retry-After") if exc.headers else None
            if delay and (not delay.isdigit() or int(delay) > 15):
                raise Error(message) from None
        except (OSError, ValueError):
            message, delay = "Network timeout or invalid response.", None
        if attempt < 2:
            time.sleep(max(2 ** attempt, int(delay or 0)))
    raise Error(message)


def voices(a):
    location = region()
    path = HOME / "voices" / (location + ".json")
    data = None if a.refresh else cached(path, 86400)
    if not data:
        data = fetch(location)
        save_cache(path, data)
    selected = []
    for v in data:
        extra = v.get("SecondaryLocaleList", [])
        if a.language and a.language not in [v["Locale"], *extra]:
            continue
        if a.gender and v.get("Gender") != a.gender:
            continue
        if a.voice_type and v.get("VoiceType", "").lower() != a.voice_type.lower():
            continue
        if a.style and a.style not in v.get("StyleList", []):
            continue
        if a.multilingual and not extra:
            continue
        if a.learning and v["ShortName"] not in ("en-US-JennyNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"):
            continue
        selected.append(v)

    def render(level):
        rows = selected
        if level != "full":
            fields = ["ShortName", "Locale", "Gender", "VoiceType"]
            if level == "detailed":
                fields += ["StyleList", "SecondaryLocaleList"]
            rows = [{k: v[k] for k in fields if k in v} for v in rows]
        if level == "summary":
            rows = rows[:12]
        return {"region": location, "count": len(selected), "voices": rows}
    return data, render


def bounded(call, seconds):
    """Bound SDK waits without resending a possibly billable request."""
    results = queue.Queue()

    def work():
        try:
            results.put((True, call()))
        except Exception as exc:
            results.put((False, exc))

    threading.Thread(target=work, daemon=True).start()
    try:
        ok, value = results.get(timeout=seconds)
    except queue.Empty:
        raise Error("SDK timeout. Request may be billed. No automatic retry.") from None
    if not ok:
        raise value
    return value


def canceled(details):
    code = getattr(details, "error_code", None) or getattr(details, "code", None)
    name = getattr(code, "name", "")
    if name == "Forbidden":
        raise Error("Access denied. Check resource permissions and remaining quota.")
    if name == "AuthenticationFailure":
        raise Error("Authorization failed. Check key and region.")
    if name == "TooManyRequests":
        raise Error("Rate limit or quota exhausted (429). No automatic retry.")
    raise Error("Azure canceled the request. Check connectivity, locale, input and quota. No retry.")
