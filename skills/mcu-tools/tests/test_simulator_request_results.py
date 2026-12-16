#!/usr/bin/env python3
"""Verify rendered LVGL write results against a real RTU peer with zero feedback."""
from __future__ import print_function
import os
import json
import pty
import select
import struct
import subprocess
import tempfile
import threading
from simulator_test_support import simulator_environment, run, read_report, require_text
from test_rtu_health import crc, normal

from project_test_paths import ROOT


SUCCESS_TEXT = {"zh": "操作成功", "en": "Operation succeeded", "es": "Operación correcta"}
FAILURE_TEXT = {"zh": "通信超时，执行结果未确认",
                "en": "Communication timed out; execution unconfirmed",
                "es": "Tiempo de comunicación agotado; ejecución sin confirmar"}


def run_case(language, fail_edge=None, component=None, point=None):
    master, slave = pty.openpty()
    done = threading.Event()
    edges = []
    frames = []
    errors = []
    screen = "Brush Control 340" if component else "Factory Reset"
    component = component or "2"
    point = point or 19
    failed_value = {"on": b"\xff\x00", "off": b"\x00\x00"}.get(fail_edge)

    def serve():
        pending = b""
        try:
            while not done.is_set():
                ready, unused, unused2 = select.select([master], [], [], .05)
                if not ready:
                    continue
                pending += os.read(master, 4096)
                while len(pending) >= 8:
                    frame, pending = pending[:8], pending[8:]
                    assert frame[-2:] == crc(frame[:-2]), frame
                    frames.append(frame)
                    if frame[1] == 5:
                        edges.append((struct.unpack(">H", frame[2:4])[0], frame[4:6]))
                        if frame[4:6] == failed_value:
                            continue
                    # All periodic read responses stay zero, even after a write.
                    response = normal(frame)
                    os.write(master, response + crc(response))
        except (OSError, AssertionError) as error:
            if not done.is_set():
                errors.append(error)

    thread = threading.Thread(target=serve)
    thread.start()
    directory = os.path.join(ROOT, "build", "request-results-ui")
    if not os.path.isdir(directory):
        os.makedirs(directory)
    try:
        with tempfile.TemporaryDirectory(prefix="wash-r2-ui-") as temporary:
            config = os.path.join(temporary, "modbus.conf")
            with open(config, "w") as stream:
                stream.write("device=%s\nserial_mode=rs232\nresponse_timeout_ms=100\nbyte_timeout_ms=10\n" % os.ttyname(slave))
            env = simulator_environment()
            log_path = os.path.join(temporary, "operations.jsonl")
            env.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                       WASH_ALARM_HISTORY_FILE="", WASH_LOCAL_STATE_FILE="",
                       WASH_OPERATION_LOG_FILE=log_path)
            case_name = "brush-" + component if screen == "Brush Control 340" else "reset"
            path = os.path.join(directory, language + "-" + case_name + "-" + (fail_edge or "success") + ".ppm")
            result = run([
                os.path.join(ROOT, "build", "wash-panel-simulator"),
                "--modbus-config", config, "--serial", os.ttyname(slave), "--rs232",
                "--no-touch", "--screen", screen, "--access-level", "4",
                "--activate", screen + ":" + component, "--language", language,
                "--report-ui-state", "--screenshot", path, "--screenshot-delay-ms", "400",
            ], cwd=ROOT, env=env, stderr=subprocess.STDOUT, timeout=10)
            output = result.stdout
            expected_exit = 1 if screen == "Factory Reset" and fail_edge == "off" else 0
            assert result.returncode == expected_exit, (result.returncode, output)
            assert not errors, errors
            if screen == "Factory Reset":
                assert "UI state: screen=主界面 popup= depth=0" in output, output
            expected = "UI request state: pending=0 count=0 outcome=%d" % (-2 if fail_edge else 1)
            assert expected in output, output
            expected_edges = [(point - 1, b"\xff\x00")]
            if screen == "Factory Reset":
                expected_edges.append((point - 1, b"\x00\x00"))
            assert edges == expected_edges, edges
            for frame in frames:
                if frame[1] == 1:
                    address, count = struct.unpack(">HH", frame[2:6])
                    assert not address <= point - 1 < address + count, "unexpected command readback"
            report = read_report(path + ".json")
            if fail_edge:
                require_text(report, FAILURE_TEXT[language])
            assert not any(SUCCESS_TEXT[language] in label["text"]
                           for label in report["labels"]), "unexpected success toast"
            with open(log_path, encoding="utf-8") as stream:
                events = [json.loads(line) for line in stream]
            writes = [entry for entry in events if entry["category"] == "modbus"
                      and entry["target"] == "0X%d" % point]
            assert len(writes) == len(expected_edges), writes
            assert len(set(entry["operation_id"] for entry in writes)) == 1, writes
            assert all(entry["operation_id"] > 0 and entry["request_id"] > 0 for entry in writes), writes
            for entry, edge in zip(writes, expected_edges):
                expected_result = "failed" if edge[1] == failed_value else "write_ack"
                assert entry["result"] == expected_result, writes
                expected_outcome = "unconfirmed" if edge[1] == failed_value else "confirmed"
                assert "outcome=" + expected_outcome in entry["reason"], writes
            if screen == "Factory Reset":
                assert writes[1]["parent_request_id"] == writes[0]["request_id"], writes
                assert writes[1]["has_operation_result"], writes
                assert (writes[1]["operation_error"] != 0) == bool(fail_edge), writes
            else:
                assert not writes[0]["has_operation_result"], writes
            with open(path + ".operations.jsonl", "w", encoding="utf-8") as stream:
                for entry in events:
                    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            with open(path, "rb") as stream:
                assert stream.readline().strip() == b"P6"
                assert stream.readline().strip() == b"1024 600"
            print("ok: %s %s, exact command sequence, %s logged, no success toast, zero feedback" %
                  (language, case_name, "failure" if fail_edge else "ACK"))
    finally:
        done.set()
        thread.join(timeout=1)
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    for language in ("zh", "en", "es"):
        run_case(language)
        run_case(language, "on")
        run_case(language, "off")
        for component, point in (("1", 51), ("3", 53), ("4", 54), ("5", 55),
                                 ("6", 56), ("8", 57), ("16", 64)):
            run_case(language, component=component, point=point)
