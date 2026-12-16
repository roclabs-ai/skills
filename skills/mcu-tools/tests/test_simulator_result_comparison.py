#!/usr/bin/env python3
"""Compare two real simulator binaries using an OFF-applied/no-reply PTY peer.

This optional review entry needs a preserved before binary; it is not a normal
host-suite dependency. Only the local fake peer changes a simulated coil. This
is evidence about HMI acknowledgement handling, not physical-device execution.
All CLI switches used here already exist in the before implementation.
"""
from __future__ import print_function

import argparse
import hashlib
import json
import os
import pty
import re
import select
import struct
import subprocess
import tempfile
import threading
import time

from project_test_paths import ROOT
from simulator_test_support import simulator_environment, read_report, require_text, validate_ppm
from test_rtu_health import crc, normal


POINT = 19
COMPONENT = "Factory Reset:2"
DEFAULT_OUTPUT = os.path.join(ROOT, "build", "architecture-round3", "before-after")
EXPECTED = {
    "before": (0, -1, "操作失败，请检查设备连接"),
    "after": (1, -2, "通信超时，执行结果未确认"),
}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def save_json(path, value):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


class AppliedWithoutReplyPeer(object):
    def __init__(self):
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.frames, self.responses, self.applied_values = [], [], []
        self.coil = 0
        self.error = None
        self.closed = False
        self.done = threading.Event()
        self.started = time.monotonic()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def elapsed_ms(self):
        return round((time.monotonic() - self.started) * 1000, 3)

    def serve(self):
        pending = b""
        try:
            while not self.done.is_set():
                readable, unused, unused2 = select.select([self.master], [], [], .02)
                if not readable:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 8:
                    frame, pending = pending[:8], pending[8:]
                    assert frame[-2:] == crc(frame[:-2]), "invalid request CRC"
                    station, function, address, value = struct.unpack(">BBHH", frame[:6])
                    assert function in (1, 3, 5), "unexpected function %d" % function
                    entry = {"elapsed_ms": self.elapsed_ms(), "hex": frame.hex(),
                             "station": station, "function": function,
                             "address": address, "value": value, "reply_sent": False}
                    self.frames.append(entry)
                    response = normal(frame)
                    if function == 5:
                        assert address == POINT - 1 and value in (0, 0xff00), entry
                        self.coil = 1 if value else 0
                        self.applied_values.append(self.coil)
                        entry["fixture_applied_value"] = self.coil
                        if not value:
                            response = None
                            entry["fixture_action"] = "OFF applied; reply deliberately omitted"
                    if response is not None:
                        packet = response + crc(response)
                        os.write(self.master, packet)
                        entry["reply_sent"] = True
                        self.responses.append({"elapsed_ms": self.elapsed_ms(),
                                               "hex": packet.hex(), "function": function,
                                               "address": address, "value": value})
        except (OSError, AssertionError) as error:
            if not self.done.is_set():
                self.error = str(error)

    def close(self):
        if self.closed:
            return
        self.done.set()
        self.thread.join(timeout=1)
        os.close(self.master)
        os.close(self.slave)
        self.closed = True
        assert not self.thread.is_alive(), "PTY peer did not stop"


def verify_case(version, evidence, report, events, peer, screenshot):
    exit_code, outcome, message = EXPECTED[version]
    assert peer.error is None, peer.error
    assert evidence["exit_code"] == exit_code, evidence["stderr"]
    matches = re.findall(r"UI request state: pending=(\d+) count=(\d+) outcome=(-?\d+)",
                         evidence["stdout"] + "\n" + evidence["stderr"])
    assert matches == [("0", "0", str(outcome))], matches
    evidence["ui_request_state"] = {"pending": 0, "count": 0, "outcome": outcome}
    assert report["version"] == 1 and report["language"] == "zh", report
    assert report["storage_ready"] and not report["access_prompt"], report
    require_text(report, message, check_parent=True)
    assert not any("操作成功" in label["text"] for label in report["labels"]), report
    evidence["visible_result_text"] = message
    validate_ppm(screenshot)
    writes = [frame for frame in peer.frames if frame["function"] == 5]
    commands = [(frame["function"], frame["address"], frame["value"]) for frame in writes]
    assert commands == [(5, POINT - 1, 0xff00), (5, POINT - 1, 0)], commands
    assert writes[0]["reply_sent"] and not writes[1]["reply_sent"], writes
    assert peer.applied_values == [1, 0] and peer.coil == 0, peer.applied_values
    for frame in peer.frames:
        if frame["function"] == 1:
            assert not frame["address"] <= POINT - 1 < frame["address"] + frame["value"], \
                "unexpected command readback"
    evidence["commands"] = commands
    records = [event for event in events if event.get("category") == "modbus" and
               event.get("target") == "0X%d" % POINT]
    assert len(records) == 2, records
    on, off = records
    assert on["phase"] == "press" and off["phase"] == "release", records
    assert on["result"] == "write_ack" and on["error"] == 0, on
    assert off["result"] == "failed" and off["error"] == -3, off
    assert on["operation_id"] > 0 and on["operation_id"] == off["operation_id"], records
    assert on["request_id"] > 0 and off["request_id"] > on["request_id"], records
    assert off["parent_request_id"] == on["request_id"], records
    assert off["has_operation_result"] and off["operation_error"] == -3, off
    checks = [event for event in events if event.get("category") == "shutdown" and
              event.get("phase") == "release_check"]
    if version == "after":
        assert "outcome=confirmed" in on["reason"] and "outcome=unconfirmed" in off["reason"], records
        assert len(checks) == 1 and "outcome=unconfirmed" in checks[0]["reason"], checks
        assert checks[0]["request_id"] == off["request_id"] and \
            checks[0]["parent_request_id"] == on["request_id"], checks
    else:
        assert not checks and "outcome=" not in off["reason"], (checks, off)


def run_case(version, binary, directory):
    os.makedirs(directory)
    peer = AppliedWithoutReplyPeer()
    process = None
    screenshot = os.path.join(directory, "screen.ppm")
    report_path = os.path.join(directory, "ui-report.json")
    log_path = os.path.join(directory, "operations.jsonl")
    config = os.path.join(directory, "modbus.conf")
    evidence = {"version": version, "binary": binary, "binary_sha256": sha256(binary),
                "passed": False, "scope": "local simulator and PTY; no physical device",
                "stdout": "", "stderr": "", "response_timeout_ms": 100}
    try:
        with open(config, "w") as stream:
            stream.write("device=%s\nserial_mode=rs232\nresponse_timeout_ms=100\nbyte_timeout_ms=10\n" % peer.path)
        env = simulator_environment()
        env["WASH_OPERATION_LOG_FILE"] = log_path
        arguments = [binary, "--modbus-config", config, "--serial", peer.path, "--rs232",
                     "--no-touch", "--screen", "Factory Reset", "--access-level", "4",
                     "--activate", COMPONENT, "--language", "zh", "--report-ui-state",
                     "--report-ui-json", report_path, "--screenshot", screenshot,
                     "--screenshot-delay-ms", "400"]
        evidence["arguments"] = arguments
        process = subprocess.Popen(arguments, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, universal_newlines=True)
        started = time.monotonic()
        try:
            stdout, stderr = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=2)
            evidence.update({"stdout": stdout, "stderr": stderr, "exit_code": process.returncode})
            raise AssertionError("simulator exceeded the 10-second fixture timeout")
        evidence.update({"stdout": stdout, "stderr": stderr, "exit_code": process.returncode,
                         "elapsed_ms": round((time.monotonic() - started) * 1000, 3)})
        peer.close()
        report = read_report(report_path)
        with open(log_path, encoding="utf-8") as stream:
            events = [json.loads(line) for line in stream if line.strip()]
        evidence["operations"] = events
        verify_case(version, evidence, report, events, peer, screenshot)
        evidence["passed"] = True
    except Exception as error:
        evidence["error"] = str(error)
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            stdout, stderr = process.communicate(timeout=2)
            evidence.update({"stdout": stdout, "stderr": stderr, "exit_code": process.returncode})
        peer.close()
        evidence.update({"frames": peer.frames, "responses": peer.responses,
                         "fixture_applied_values": peer.applied_values,
                         "fixture_final_coil": peer.coil, "peer_error": peer.error})
        for name in ("stdout", "stderr"):
            with open(os.path.join(directory, name + ".txt"), "w", encoding="utf-8") as stream:
                stream.write(evidence[name])
        evidence["artifact_sha256"] = {
            name: sha256(os.path.join(directory, name)) for name in
            ("screen.ppm", "ui-report.json", "operations.jsonl", "stdout.txt", "stderr.txt", "modbus.conf")
            if os.path.isfile(os.path.join(directory, name))}
        save_json(os.path.join(directory, "evidence.json"), evidence)
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True, help="preserved simulator binary before the change")
    parser.add_argument("--after", required=True, help="actual simulator binary after the change")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="evidence root; each execution creates a fresh run directory")
    args = parser.parse_args(argv)
    binaries = {}
    for version in ("before", "after"):
        binary = os.path.abspath(os.path.expanduser(getattr(args, version)))
        if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
            parser.error("%s must be an executable simulator binary: %s" % (version, binary))
        binaries[version] = binary
    output = os.path.abspath(os.path.expanduser(args.output))
    os.makedirs(output, exist_ok=True)
    directory = tempfile.mkdtemp(prefix="run-", dir=output)
    results = {version: run_case(version, binaries[version], os.path.join(directory, version))
               for version in ("before", "after")}
    passed = all(result["passed"] for result in results.values())
    same_commands = results["before"].get("commands") == results["after"].get("commands")
    summary = {"passed": passed and same_commands, "same_commands": same_commands,
               "scope": "OFF applied only in the local PTY fixture; its reply is dropped",
               "evidence_directory": directory, "results": results}
    save_json(os.path.join(directory, "comparison.json"), summary)
    for version in ("before", "after"):
        result = results[version]
        print("%s: passed=%s exit=%s UI=%s %s" %
              (version, result["passed"], result.get("exit_code"),
               result.get("ui_request_state"), result.get("error", "")))
    print("Evidence: " + directory)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
