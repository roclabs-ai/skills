#!/usr/bin/env python3
"""Verify simulator shutdown with real libmodbus/PTY release acknowledgements.

The peer supplies zero-valued polls. It acknowledges, drops, or rejects only
the requested edge; no device, production database, or hardware is involved.
"""
from __future__ import print_function
import json
import os
import pty
import select
import signal
import struct
import subprocess
import tempfile
import threading
import time

from project_test_paths import ROOT
from simulator_test_support import simulator_environment
from test_rtu_health import crc, normal


BINARY = os.path.join(ROOT, "build", "wash-panel-simulator")
EVIDENCE = os.path.join(ROOT, "build", "architecture-round3", "simulator-shutdown")
POINT = 19
COMPONENT = "Factory Reset:2"


class Peer(object):
    def __init__(self, failure):
        self.failure = failure
        self.master, self.slave = pty.openpty()
        self.frames = []
        self.responses = []
        self.error = None
        self.on_received = threading.Event()
        self.stopping = threading.Event()
        self.started = time.monotonic()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def serve(self):
        pending = b""
        try:
            while not self.stopping.is_set():
                readable, unused, unused2 = select.select([self.master], [], [], .02)
                if not readable:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 8:
                    frame, pending = pending[:8], pending[8:]
                    assert frame[-2:] == crc(frame[:-2]), "invalid request CRC"
                    station, function, address, value = struct.unpack(">BBHH", frame[:6])
                    assert function in (1, 3, 5), function
                    self.frames.append({
                        "elapsed_ms": round((time.monotonic() - self.started) * 1000, 3),
                        "function": function, "address": address, "value": value,
                        "hex": frame.hex(),
                    })
                    response = normal(frame)
                    if function == 5:
                        assert address == POINT - 1, (address, value)
                        assert value in (0, 0xff00), value
                        if value == 0xff00 and self.failure == "on-timeout":
                            response = None
                        elif value == 0 and self.failure == "off-timeout":
                            response = None
                        elif value == 0 and self.failure == "off-rejected":
                            response = bytes([station, function | 0x80, 2])
                        elif value == 0 and self.failure == "off-delayed-ack":
                            # Cross the business 2s release budget, but remain within
                            # this case's 3s RTU response timeout. The ACK must
                            # still be recorded when orderly stop finishes.
                            time.sleep(2.2)
                    if response is not None:
                        os.write(self.master, response + crc(response))
                        self.responses.append({
                            "elapsed_ms": round((time.monotonic() - self.started) * 1000, 3),
                            "function": function, "address": address, "value": value,
                            "hex": (response + crc(response)).hex(),
                        })
                    if function == 5 and value == 0xff00:
                        self.on_received.set()
        except (OSError, AssertionError) as error:
            if not self.stopping.is_set():
                self.error = error

    def wait_for_press(self, process):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.error:
                raise self.error
            if self.on_received.wait(.01):
                assert not any(frame["function"] == 5 and frame["value"] == 0
                               for frame in self.frames), "held button released before SIGTERM"
                return
            if process.poll() is not None:
                output, error = process.communicate()
                raise AssertionError("simulator exited before press: %s\n%s" % (output, error))
        raise AssertionError("simulator never sent the held ON edge")

    def close(self):
        self.stopping.set()
        self.thread.join(timeout=1)
        os.close(self.master)
        os.close(self.slave)
        assert not self.thread.is_alive(), "PTY peer failed to stop"


def read_events(path):
    # The logger creates its file lazily; a normal exit may have no events.
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def verify_release(events, failure, stderr):
    writes = [event for event in events
              if event["category"] == "modbus" and event["target"] == "0X%d" % POINT]
    assert len(writes) == 2, writes
    on, off = writes
    assert on["phase"] == "press" and off["phase"] == "release", writes
    assert on["value"] == 1 and off["value"] == 0, writes
    assert on["operation_id"] > 0 and on["operation_id"] == off["operation_id"], writes
    assert on["request_id"] > 0 and off["request_id"] > on["request_id"], writes
    assert off["parent_request_id"] == on["request_id"], writes
    assert not on["has_operation_result"] and off["has_operation_result"], writes

    expected_on = "unconfirmed" if failure == "on-timeout" else "confirmed"
    expected_off = {"off-timeout": "unconfirmed", "off-rejected": "rejected"}.get(failure, "confirmed")
    for event, outcome in ((on, expected_on), (off, expected_off)):
        assert "outcome=" + outcome in event["reason"], event
        assert (event["error"] == 0) == (outcome == "confirmed"), event
        assert event["result"] == ("write_ack" if outcome == "confirmed" else "failed"), event
    assert (off["operation_error"] != 0) == (failure in (
        "on-timeout", "off-timeout", "off-rejected")), off
    if failure == "off-rejected":
        assert "exception=0x02" in off["reason"], off

    checks = [event for event in events
              if event["category"] == "shutdown" and event["phase"] == "release_check"]
    if failure == "off-delayed-ack":
        # Business now waits for local OFF itself. Its expired budget fixes the
        # exit as abnormal; the subsequent worker drain can still record the
        # original late ACK before the final worker evidence check.
        assert "Warning: business release did not finish before shutdown" in stderr, stderr
        assert not checks, checks
        assert "Shutdown release:" not in stderr, stderr
        return writes
    expected_shutdown = expected_off
    if expected_shutdown == "confirmed":
        assert not checks, checks
        assert "Shutdown release:" not in stderr, stderr
    else:
        assert len(checks) == 1, checks
        check = checks[0]
        assert check["target"] == off["target"] and check["result"] == "failed", check
        assert check["operation_id"] == off["operation_id"], check
        assert check["request_id"] == off["request_id"], check
        assert check["parent_request_id"] == on["request_id"], check
        assert "outcome=" + expected_shutdown in check["reason"], check
        assert "Shutdown release:" in stderr and "outcome=" + expected_shutdown in stderr, stderr
        if failure == "off-rejected":
            assert "exception=0x02" in check["reason"] and "exception=0x02" in stderr, (check, stderr)
    return writes


def run_case(mode, failure=None):
    case = mode + "-" + (failure or "ack")
    peer = Peer(failure)
    process = None
    evidence = {"case": case, "passed": False, "scope": "local simulator and PTY only"}
    os.makedirs(EVIDENCE, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="wash-shutdown-ui-") as temporary:
            config = os.path.join(temporary, "modbus.conf")
            log_path = os.path.join(temporary, "operations.jsonl")
            with open(config, "w") as stream:
                response_timeout = 3000 if failure == "off-delayed-ack" else 100
                stream.write("device=%s\nserial_mode=rs232\nresponse_timeout_ms=%d\nbyte_timeout_ms=10\n" %
                             (os.ttyname(peer.slave), response_timeout))
                evidence["response_timeout_ms"] = response_timeout
            environment = simulator_environment()
            environment["WASH_OPERATION_LOG_FILE"] = log_path
            arguments = [BINARY, "--modbus-config", config, "--serial", os.ttyname(peer.slave),
                         "--rs232", "--no-touch", "--screen", "Factory Reset",
                         "--access-level", "4", "--language", "en", "--report-ui-state"]
            if mode == "held-sigterm":
                arguments += ["--hold", COMPONENT]
            elif mode == "released-exit":
                arguments += ["--activate", COMPONENT, "--exit-after-activate"]
            else:
                assert mode == "normal" and failure is None
                arguments += ["--screenshot", os.path.join(EVIDENCE, "normal.ppm"),
                              "--screenshot-delay-ms", "100"]
            process = subprocess.Popen(arguments, cwd=ROOT, env=environment,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       universal_newlines=True)
            if mode == "held-sigterm":
                peer.wait_for_press(process)
                process.send_signal(signal.SIGTERM)
            exit_started = time.monotonic()
            stdout, stderr = process.communicate(timeout=10)
            evidence.update({"exit_code": process.returncode, "stdout": stdout, "stderr": stderr,
                             "exit_wait_ms": round((time.monotonic() - exit_started) * 1000, 3)})
            events = read_events(log_path)
            evidence["operations"] = events
            assert not peer.error, peer.error
            expected_exit = 1 if failure in ("off-timeout", "off-rejected", "off-delayed-ack") else 0
            assert process.returncode == expected_exit, evidence
            writes = [frame for frame in peer.frames if frame["function"] in (5, 6)]
            if mode == "normal":
                assert not writes, writes
                assert not [event for event in events if event["category"] == "shutdown"], events
            else:
                expected = [(5, POINT - 1, 0xff00), (5, POINT - 1, 0)]
                actual = [(frame["function"], frame["address"], frame["value"]) for frame in writes]
                assert actual == expected, (case, actual)
                verify_release(events, failure, stderr)
                if failure == "off-delayed-ack":
                    reply = next(response for response in peer.responses
                                 if response["function"] == 5 and response["value"] == 0)
                    assert reply["elapsed_ms"] - writes[1]["elapsed_ms"] >= 2100, (reply, writes)
            for frame in peer.frames:
                if frame["function"] == 1:
                    assert not frame["address"] <= POINT - 1 < frame["address"] + frame["value"], "unexpected command readback"
            evidence["passed"] = True
            print("ok: %s, exit=%d, writes=%d; OFF step determines shutdown result" %
                  (case, expected_exit, len(writes)))
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            stdout, stderr = process.communicate()
            evidence.update({"stdout": stdout, "stderr": stderr, "exit_code": process.returncode})
        peer.close()
        evidence["frames"] = peer.frames
        evidence["responses"] = peer.responses
        with open(os.path.join(EVIDENCE, case + ".json"), "w", encoding="utf-8") as stream:
            json.dump(evidence, stream, ensure_ascii=False, indent=2)
            stream.write("\n")


def main():
    run_case("normal")
    for mode in ("held-sigterm", "released-exit"):
        for failure in (None, "on-timeout", "off-timeout", "off-rejected"):
            run_case(mode, failure)
    run_case("released-exit", "off-delayed-ack")


if __name__ == "__main__":
    main()
