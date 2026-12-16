"""Command line entry to the local simulator skill."""
import argparse
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from runtime import TARGETS, check, devices, doctor, locate, session, snapshot


def emit(**info):
    print(json.dumps(info, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--repo", help="roc-simulator checkout or iot-client directory")
    src.add_argument("--binary", type=Path, help="Trusted local iot-client executable instead of Go source")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Inspect source or executable without starting it")
    sub.add_parser("models", help="List the actual IoT models without connecting to a server")
    sub.add_parser("smoke", help="Exercise isolated virtual devices and fault recovery")
    sub.add_parser("parse", help="Decode a water board frame locally").add_argument("hex")
    run = sub.add_parser("run", help="Keep virtual devices open in the foreground until Ctrl+C")
    run.add_argument("devices", nargs="+", choices=TARGETS)
    run.add_argument("--active-low", action="store_true", help="Low pulses for coin-local optocoupler")
    args = parser.parse_args()
    if args.command == "run" and args.active_low and "coin-local" not in args.devices:
        parser.error("--active-low requires coin-local")
    if args.command == "run" and "coin-local" in args.devices and sys.platform != "darwin":
        parser.error("coin-local requires macOS. Use coin for local preview on Linux.")
    if args.binary:
        binary = args.binary.expanduser().resolve()
        check(binary.is_file() and os.access(binary, os.X_OK), "Expected executable --binary")
        meta = {"binary": str(binary), "platform": sys.platform}
    else:
        root = locate(args.repo)
        meta = doctor(root)
    if args.command == "doctor":
        emit(**meta)
        return
    check(sys.platform in ("darwin", "linux"), "This runner requires macOS or Linux")
    with tempfile.TemporaryDirectory(prefix="roc-sim-") as tmp:
        home = Path(tmp).resolve()
        if not args.binary:
            check(meta["go"], "Go missing. Supply --binary or install the project's toolchain.")
            binary = home / "iot-client"
            subprocess.run(["go", "build", "-mod=readonly", "-o", str(binary), "./cmd/iot-client"],
                           cwd=root, check=True, timeout=240, env=dict(os.environ, GOWORK="off"))
        with session(binary, home) as api:
            if args.command == "parse":
                result = {"frames": api.call("/tools/parse", {"hex": args.hex})}
            elif args.command == "models":
                result = {"models": api.state()["types"]}
            elif args.command == "smoke":
                from scenarios import smoke
                result = smoke(api, home)
            else:
                with devices(api, args.devices, args.active_low):
                    emit(url=f"http://127.0.0.1:{api.port}", home=str(home),
                         devices=snapshot(api, args.devices), **meta)
                    try:
                        while api.proc.poll() is None:
                            time.sleep(.5)
                    except KeyboardInterrupt:
                        pass
                    check(api.proc.poll() is None, "Simulator exited unexpectedly")
                result = {"stopped": args.devices}
    emit(success=True, **meta, **result)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError,
            http.client.HTTPException) as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
