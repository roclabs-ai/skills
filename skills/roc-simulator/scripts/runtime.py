"""Run an isolated roc-simulator process. No external Python dependencies."""
import contextlib
import http.client
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import sys

LFT = "/boards/lft-water"
COMMERCIAL = "/boards/commercial/simulation"
CASH = {"coin": "Coin", "pulse-bill": "PulseBill", "serial-bill": "SerialBill", "nayax": "Nayax"}
TARGETS = ("lft", "commercial", *CASH, "coin-local", "iot")


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def locate(path):
    explicit = path or os.getenv("ROC_SIMULATOR_ROOT")
    here = Path.cwd()
    roots = [Path(explicit).expanduser()] if explicit else [here, here.parent / "roc-simulator"]
    for root in roots:
        for client in (root, root / "iot-client"):
            module = client / "go.mod"
            if (module.is_file() and "github.com/roc-workspace/roc-simulator/iot-client" in module.read_text()
                    and (client / "cmd/iot-client/main.go").is_file()
                    and (client / "internal/server/boards.go").is_file()):
                return client.resolve()
    raise RuntimeError("Specify --repo pointing to roc-simulator or its iot-client directory.")


def doctor(root):
    mod = (root / "go.mod").read_text()
    meta = {"client": str(root), "go": shutil.which("go"),
            "minimum_go": re.search(r"(?m)^go (\S+)", mod)[1],
            "platform": sys.platform, "virtual_serial_platform": sys.platform in ("darwin", "linux")}
    if shutil.which("git"):
        for key, args in (("revision", ["rev-parse", "--short", "HEAD"]),
                          ("dirty", ["status", "--porcelain", "--", "."])):
            p = subprocess.run(["git", "--no-optional-locks", *args], cwd=root, text=True, capture_output=True)
            if not p.returncode:
                meta[key] = bool(p.stdout) if key == "dirty" else p.stdout.strip()
    return meta


class API:
    def __init__(self, address, proc):
        check(re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", address), "Unexpected simulator address")
        self.port = int(address.rsplit(":", 1)[1])
        self.proc = proc

    def call(self, path, data=None, method=None, expect=200):
        check(self.proc.poll() is None, "Simulator exited")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=12)
        try:
            body = None if data is None else json.dumps(data).encode()
            conn.request(method or ("GET" if data is None else "POST"), "/api" + path,
                         body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            value = json.loads(response.read())
            check(response.status == expect, f"{path}: expected {expect}, got {response.status}: {str(value)[:220]}")
            return value
        finally:
            conn.close()

    def state(self):
        return self.call("/state")


@contextlib.contextmanager
def session(binary, home):
    env = dict(os.environ, HOME=str(home), TMPDIR=str(home))
    with subprocess.Popen([str(binary), "-headless", "-port", "0", "-config", str(home / "iot.config")],
                          cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          text=True, start_new_session=True) as proc:
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                check(poll.select(12), "Timeout waiting for simulator")
            address = proc.stdout.readline().strip()
            check(address, "Simulator startup failed. Check stderr and loopback permissions.")
            api = API(address, proc)
            state = api.state()
            check(not state["devices"] and not state["cashRunning"] and not state["lftWater"]["running"]
                  and not state["commercial"]["running"] and not state["commercial"]["screenRunning"],
                  "Expected a clean simulator")
            check(Path(state["commercial"]["portsDir"]).resolve() == home / "dev",
                  "Commercial ports are outside the temporary home")
            check(state["lftWater"]["config"]["port"]["mode"] == "virtual", "Expected virtual LFT port")
            yield api
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise RuntimeError("Simulator did not shut down normally")


def route(name):
    if name == "lft":
        return LFT
    if name == "commercial":
        return COMMERCIAL
    return "/cash/" + ("coin" if name == "coin-local" else name)


def snapshot(api, targets):
    state = api.state()
    cash = api.call("/cash")
    view = {}
    for name in targets:
        if name == "iot":
            view[name] = {"models": len(state["types"]), "connected": False}
        elif name == "lft":
            board = state["lftWater"]["state"]
            view[name] = dict(port=board["Port"], order=board["Board"]["Order"],
                              last_rx=board["Board"]["LastRx"], dropped=board["Dropped"],
                              switches=state["lftWater"]["config"]["switches"])
        elif name == "commercial":
            sim = state["commercial"]["state"]
            view[name] = {k: sim[k] for k in ("control", "heater", "commands", "boards")}
            view[name]["boards"].pop("fixed", None)
        else:
            key = CASH["coin" if name == "coin-local" else name]
            view[name] = {k: v for k, v in cash[key].items() if k != "Events"}
    return view


@contextlib.contextmanager
def devices(api, names, active_low=False):
    check(len(set(map(route, names))) == len(names), "Select each device only once, coin and coin-local share a slot")
    with contextlib.ExitStack() as cleanup:
        for name in names:
            check(name in TARGETS, "Unknown virtual device")
            if name == "iot":
                continue  # An empty workspace. Adding a device is a separate action.
            base = route(name)
            data = {}
            if name in ("coin", "pulse-bill", "coin-local"):
                data = {"mode": "local" if name == "coin-local" else "preview"}
            if name == "coin-local":
                data["pulseActiveLow"] = active_low
            api.call(base + "/start", data)
            cleanup.callback(api.call, base + "/stop", {})
        yield
