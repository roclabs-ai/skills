#!/usr/bin/env python3
"""Render the real RTU simulator against a local PTY in all supported languages."""
from __future__ import print_function
import os
import pty
import select
import subprocess
import tempfile
import threading
import time
import struct
import re
from simulator_test_support import simulator_environment, check_output, read_report, require_text
from test_rtu_health import crc, normal

from project_test_paths import ROOT


def run_case(language, state, expected, delay):
    master, slave = pty.openpty()
    done = threading.Event()
    started = time.monotonic()

    def serve():
        pending = b""
        while not done.is_set():
            ready, unused, unused2 = select.select([master], [], [], .05)
            if not ready:
                continue
            pending += os.read(master, 4096)
            while len(pending) >= 8:
                frame, pending = pending[:8], pending[8:]
                elapsed = time.monotonic() - started
                if (state in ("online", "alarm", "recovered", "crc") or
                    (state == "reconnected" and elapsed >= .7) or
                    (state == "lost" and elapsed < .4)):
                    response = normal(frame)
                    if state == "alarm" or (state == "recovered" and
                                             time.monotonic() - started < .5):
                        address, count = struct.unpack(">HH", frame[2:6])
                        if frame[1] == 3 and address <= 260 < address + count:
                            response = bytearray(response)
                            offset = 3 + (260 - address) * 2
                            response[offset:offset + 2] = b"\x00\x01"
                            response = bytes(response)
                    checksum = bytearray(crc(response))
                    if state == "crc":
                        checksum[0] ^= 1
                    os.write(master, response + bytes(checksum))

    thread = threading.Thread(target=serve)
    thread.start()
    output_dir = os.path.join(ROOT, "build", "communication-ui")
    if not os.path.isdir(output_dir):
        os.makedirs(output_dir)
    screenshot = os.path.join(output_dir, language + "-" + state + ".ppm")
    try:
        with tempfile.TemporaryDirectory(prefix="wash-communication-") as temporary:
            config = os.path.join(temporary, "modbus.conf")
            device = os.path.join(temporary, "missing-uart") if state == "missing" else os.ttyname(slave)
            with open(config, "w") as stream:
                stream.write("device=%s\nserial_mode=rs232\nresponse_timeout_ms=100\n"
                             "byte_timeout_ms=10\n" % device)
            env = simulator_environment()
            env.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                       WASH_ALARM_HISTORY_FILE="", WASH_LOCAL_STATE_FILE="")
            output = check_output([
                os.path.join(ROOT, "build", "wash-panel-simulator"),
                "--modbus-config", config, "--serial", device, "--rs232",
                "--no-touch", "--screen", "home", "--language", language,
                "--report-ui-state", "--screenshot", screenshot,
                "--screenshot-delay-ms", str(delay),
            ], cwd=ROOT, env=env, stderr=subprocess.STDOUT, timeout=12).decode("utf-8")
            final = [line for line in output.splitlines() if "UI final state:" in line]
            assert final, output
            alarm_text = final[-1].split(" alarm=", 1)[1]
            if expected:
                assert expected in alarm_text and re.match(r"\d{2}:\d{2}:\d{2}  ", alarm_text), output
                assert not any(prefix in alarm_text for prefix in
                               ("MCU", "当前报警", "Active alarms", "Alarmas activas")), output
            else:
                assert alarm_text == "", output
            report = read_report(screenshot + ".json")
            if state in ("abnormal", "offline", "missing", "lost", "crc"):
                assert report["popup_uuid"] == "185b4f92-94d5-41e1-b438-fc66f0a6c2ae", report
                messages = {
                    "zh": ("通讯超时！", "通讯错误！"),
                    "en": ("Communication timeout!", "Communication error!"),
                    "es": ("¡Tiempo de comunicación agotado!", "¡Error de comunicación!"),
                }
                require_text(report, messages[language][1 if state in ("missing", "crc") else 0])
            else:
                assert report["popup_uuid"] == "", report
            with open(screenshot, "rb") as stream:
                assert stream.readline().strip() == b"P6"
                assert stream.readline().strip() == b"1024 600"
            print("ok: %s %s: %s" % (language, state, final[-1]))
    finally:
        done.set()
        thread.join(timeout=1)
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    for language, alarm in [("zh", "皮带脱落"), ("en", "Belt falling off"), ("es", "correa")]:
        # Device events use the marquee; transport faults use a separate dialog.
        run_case(language, "online", "", 600)
        run_case(language, "abnormal", "", 600)
        run_case(language, "offline", "", 1500)
        run_case(language, "alarm", alarm, 700)
        run_case(language, "recovered", "", 1200)
        run_case(language, "missing", "", 600)
        run_case(language, "crc", "", 600)
        run_case(language, "lost", "", 1800)
        run_case(language, "reconnected", "", 1800)
