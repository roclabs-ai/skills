#!/usr/bin/env python3
"""Render representative generated pages headlessly with the mock backend."""

from __future__ import print_function

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from simulator_test_support import simulator_environment, run as qa_run, check_call as qa_call, preserve, read_report, require_text, require_control, require_dark_pixel


from project_test_paths import ROOT
BINARY = os.path.join(ROOT, "build", "wash-panel-simulator-mock")
CASES = (
    ("Welcome", "zh", 500),
    ("home", "es", 500),
    ("Parameter Settings", "es", 500),
    ("Wash Statistics", "es", 500),
    ("Side Brush Settings", "zh", 500),
    ("History Alarm", "en", 5500),
)


def validate_ppm(path):
    with open(path, "rb") as stream:
        magic = stream.readline().strip()
        dimensions = stream.readline().strip()
        maximum = stream.readline().strip()
        data = stream.read()
    if magic != b"P6" or dimensions != b"1024 600" or maximum != b"255":
        raise AssertionError("invalid screenshot header: %r %r %r" %
                             (magic, dimensions, maximum))
    if len(data) != 1024 * 600 * 3:
        raise AssertionError("invalid screenshot byte count: %d" % len(data))
    sample = set(tuple(data[offset:offset + 3])
                 for offset in range(0, len(data) - 2, 4095))
    if len(sample) < 8:
        raise AssertionError("rendered screenshot has too little color variation")
    return data


def alarm_history_checksum(records):
    checksum = 2166136261
    for record in records:
        for value in record:
            value &= (1 << 64) - 1
            for shift in range(0, 64, 8):
                checksum = ((checksum ^ ((value >> shift) & 0xFF)) *
                            16777619) & 0xFFFFFFFF
    return checksum


def write_alarm_history(path, records):
    with open(path, "w") as stream:
        stream.write("THA2,%08X\n" % alarm_history_checksum(records))
        for record in records:
            stream.write("%u,%u,%d,%d\n" % record)


def local_state_checksum(records):
    checksum = 2166136261
    for record in records:
        for value in record:
            for shift in range(0, 32, 8):
                checksum = ((checksum ^ ((value >> shift) & 0xFF)) *
                            16777619) & 0xFFFFFFFF
    return checksum


def write_local_state(path, records):
    with open(path, "w") as stream:
        stream.write("TLS2,%08X\n" % local_state_checksum(records))
        for record in records:
            stream.write("%u,%u\n" % record)


def main():
    if not os.path.isfile(BINARY):
        raise AssertionError("missing simulator mock binary; run make simulator-mock")
    output_dir = tempfile.mkdtemp(prefix="wash-panel-ui-smoke-")
    environment = simulator_environment()
    environment["SDL_VIDEODRIVER"] = "dummy"
    environment["SDL_AUDIODRIVER"] = "dummy"
    environment.pop("WASH_PASSWORD_HASH_FILE", None)
    history_file = os.path.join(output_dir, "alarm-history.csv")
    environment["WASH_ALARM_HISTORY_FILE"] = history_file
    environment["WASH_DATABASE_FILE"] = ":memory:"
    environment["WASH_OPERATION_LOG_FILE"] = os.path.join(output_dir, "operations.jsonl")
    database = os.path.join(output_dir, "history.db")
    try:
        parameter_pixels = None
        home_pixels = None
        home_report = None
        for index, (screen, language, delay_ms) in enumerate(CASES):
            environment["WASH_DATABASE_FILE"] = database if screen == "History Alarm" else ":memory:"
            output = os.path.join(output_dir, "%02d.ppm" % index)
            qa_call([
                BINARY, "--no-touch", "--language", language,
                "--access-level", "4", "--screen", screen,
                "--screenshot", output, "--screenshot-delay-ms", str(delay_ms),
            ], cwd=ROOT, env=environment)
            pixels = validate_ppm(output)
            report = read_report(output + ".json")
            if screen == "home":
                for component in (8, 11, 12): require_control(report, component)
                for text in ("Iniciar", "Pausar", "Reiniciar"): require_text(report, text)
            if screen == "History Alarm":
                for text in ("OCCURRED", "ALARM MESSAGE", "RESTORED"): require_text(report, text)
            if screen == "Parameter Settings" and language == "es":
                parameter_pixels = pixels
            if screen == "home" and language == "es":
                home_pixels = pixels
                home_report = report
            print("ok: rendered %s (%s)" % (screen, language))

        environment["WASH_DATABASE_FILE"] = ":memory:"
        if home_pixels is None:
            raise AssertionError("missing home baseline screenshot")
        require_dark_pixel(home_pixels, 512, 380)
        car_offset = (380 * 1024 + 512) * 3
        car_pixel = tuple(home_pixels[car_offset:car_offset + 3])
        if car_pixel[2] > 100 or sum(car_pixel) > 180:
            raise AssertionError("dedicated polished home background was replaced by flat generated UI")
        print("ok: preserved polished home composition and vehicle artwork")
        if parameter_pixels is None:
            raise AssertionError("missing parameter baseline screenshot")
        theme_offset = (300 * 1024 + 10) * 3
        theme_pixel = tuple(parameter_pixels[theme_offset:theme_offset + 3])
        if theme_pixel[2] > 120 or sum(theme_pixel) > 220:
            raise AssertionError("generated business screen regressed to the saturated source background")
        print("ok: applied the dark production theme beyond the home screen")

        popup_output = os.path.join(output_dir, "popup.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "es", "--access-level", "4",
            "--screen", "Parameter Settings", "--popup", "Side Brush Settings",
            "--screenshot", popup_output, "--screenshot-delay-ms", "700",
        ], cwd=ROOT, env=environment)
        popup_pixels = validate_ppm(popup_output)
        popup_report = read_report(popup_output + ".json")
        assert popup_report["popup_uuid"] and popup_report["popup_rect"]
        for component in (1, 2): require_control(popup_report, component, popup_report["popup_rect"])
        for text in ("Cepillo trasero", "Cepillo frontal"):
            require_text(popup_report, text, popup_report["popup_rect"])
        def pixel(data, x, y):
            offset = (y * 1024 + x) * 3
            return tuple(data[offset:offset + 3])

        def is_dimmed(base, rendered, factor=0.8):
            return all(abs(rendered[index] - int(base[index] * factor)) <= 3
                       for index in range(3))

        # The mock replies immediately, and --activate itself settles for 150 ms.
        # This screenshot verifies completed ACK with unchanged polled state.
        # The real pending barrier/target-only disable assertion lives in
        # ui_write_results_test.c::home_start_pending_case.
        home_start_output = os.path.join(output_dir, "home-start-ack.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "es", "--access-level", "4",
            "--screen", "Home", "--activate", "Home:8",
            "--report-ui-state",
            "--screenshot", home_start_output, "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, check=True)
        home_start_pixels = validate_ppm(home_start_output)
        home_start_report = read_report(home_start_output + ".json")
        if "UI request state: pending=0 count=0 outcome=1" not in completed.stderr:
            raise AssertionError("Start ACK did not complete its real request")
        with open(environment["WASH_OPERATION_LOG_FILE"], "r") as stream:
            start_events = [event for event in (json.loads(line) for line in stream)
                            if event.get("category") == "modbus" and
                            event.get("target") == "0X7"]
        if (len(start_events) != 1 or start_events[0].get("result") != "write_ack" or
                start_events[0].get("error") != 0 or start_events[0].get("value") != 1 or
                not start_events[0].get("request_id")):
            raise AssertionError("Start did not record exactly one successful write ACK")
        baseline_controls = dict((c["component"], c["disabled"])
                                 for c in home_report["controls"])
        completed_controls = dict((c["component"], c["disabled"])
                                  for c in home_start_report["controls"])
        if completed_controls != baseline_controls or completed_controls.get("8") is not False:
            raise AssertionError("Start ACK left controls disabled or changed unrelated controls")
        for component in (8, 11, 12):
            control = require_control(home_report, component)[0]
            x1, y1, x2, unused_y2 = control["rect"]
            # Compare the entire state artwork above its translated label.
            for y in range(y1, y1 + 94):
                start = (y * 1024 + x1) * 3
                end = (y * 1024 + x2 + 1) * 3
                if home_pixels[start:end] != home_start_pixels[start:end]:
                    raise AssertionError("ACK changed read-state artwork for control %s" % component)
        if pixel(home_pixels, 330, 100) != pixel(home_start_pixels, 330, 100):
            raise AssertionError("Start ACK repainted an unrelated mode control")
        print("ok: Start ACK completes once, restores controls, and preserves actual read-state artwork")

        for machine_category in (1, 2, 3, 4):
            maintenance_state = os.path.join(
                output_dir, "maintenance-state-%d.csv" % machine_category)
            write_local_state(maintenance_state,
                              [(100, machine_category), (101, 1)])
            maintenance_environment = environment.copy()
            maintenance_environment["WASH_LOCAL_STATE_FILE"] = maintenance_state
            maintenance_output = os.path.join(
                output_dir, "maintenance-%d.ppm" % machine_category)
            qa_call([
                BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
                "--screen", "Maintenance", "--screenshot", maintenance_output,
                "--screenshot-delay-ms", "300",
            ], cwd=ROOT, env=maintenance_environment)
            maintenance_pixels = validate_ppm(maintenance_output)
            # Sample the solid upper body of the shared source button artwork,
            # away from its transparent corners and localized label glyphs.
            water_pixel = pixel(maintenance_pixels, 506, 261)
            brush_pixel = pixel(maintenance_pixels, 259, 261)
            blower_pixel = pixel(maintenance_pixels, 750, 261)
            if brush_pixel != water_pixel:
                raise AssertionError(
                    "RW100=%d brush route was covered by a disabled variant" %
                    machine_category)
            if (machine_category <= 3) != (blower_pixel == water_pixel):
                raise AssertionError(
                    "RW100=%d blower route visibility does not match source" %
                    machine_category)
        print("ok: selected one visible Maintenance route per RW100 machine category")

        maintenance_340_state = os.path.join(output_dir, "maintenance-route-340.csv")
        write_local_state(maintenance_340_state, [(100, 3), (101, 1)])
        maintenance_340_environment = environment.copy()
        maintenance_340_environment["WASH_LOCAL_STATE_FILE"] = \
            maintenance_340_state
        for component_id, expected_screen in (
                ("7", "刷组选择340"), ("8", "风机选择340")):
            route_output = os.path.join(
                output_dir, "maintenance-route-340-%s.ppm" % component_id)
            completed = qa_run([
                BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
                "--screen", "Maintenance",
                "--activate", "Maintenance:%s" % component_id,
                "--report-ui-state",
                "--screenshot", route_output, "--screenshot-delay-ms", "100",
            ], cwd=ROOT, env=maintenance_340_environment,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                universal_newlines=True, check=True)
            validate_ppm(route_output)
            if "UI state: screen=%s " % expected_screen not in completed.stderr:
                raise AssertionError(
                    "RW100=3 Maintenance component %s did not enter %s: %s" %
                    (component_id, expected_screen, completed.stderr))
        print("ok: RW100=3 activates the exact 340 brush and blower source pages")

        optional_output = os.path.join(output_dir, "optional-340.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Optional Functions", "--screenshot", optional_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=maintenance_340_environment)
        optional_pixels = validate_ppm(optional_output)
        if pixel(optional_pixels, 100, 430) != pixel(optional_pixels, 300, 430):
            raise AssertionError(
                "RW100=3 Optional Functions still renders the inactive wheel-brush control")

        water_output = os.path.join(output_dir, "water-340.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Water System", "--screenshot", water_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=maintenance_340_environment)
        water_pixels = validate_ppm(water_output)
        if pixel(water_pixels, 685, 325) != pixel(water_pixels, 950, 325):
            raise AssertionError(
                "RW100=3 Water System still renders the inactive wheel-water control")

        advanced_output = os.path.join(output_dir, "advanced-340.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Advanced Settings", "--screenshot", advanced_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=maintenance_340_environment)
        advanced_pixels = validate_ppm(advanced_output)
        if pixel(advanced_pixels, 2, 565) != pixel(advanced_pixels, 100, 565):
            raise AssertionError(
                "RW100=3 Advanced Settings still renders the unsupported drain control")
        print("ok: RW100=3 hides the three source-inactive controls")

        brush_output = os.path.join(output_dir, "brush-340.ppm")
        brush_busy_output = os.path.join(output_dir, "brush-340-write-busy.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Brush Control 340", "--screenshot", brush_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=maintenance_340_environment)
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Brush Control 340", "--write-pending-preview",
            "--screenshot", brush_busy_output, "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=maintenance_340_environment)
        brush_pixels = validate_ppm(brush_output)
        brush_busy_pixels = validate_ppm(brush_busy_output)
        if pixel(brush_pixels, 50, 160) == pixel(brush_busy_pixels, 50, 160):
            raise AssertionError("write-busy state did not visibly disable the active control")
        if pixel(brush_pixels, 50, 300) != pixel(brush_busy_pixels, 50, 300):
            raise AssertionError("write-busy state repainted an unrelated write control")
        if pixel(brush_pixels, 860, 520) != pixel(brush_busy_pixels, 860, 520):
            raise AssertionError("write-busy state incorrectly disabled the Return button")
        print("ok: write-busy state dims only the active control")

        cpu_fault_environment = maintenance_340_environment.copy()
        cpu_fault_environment["WASH_MOCK_CPU_FAULT"] = "1"
        cpu_fault_output = os.path.join(output_dir, "welcome-cpu-fault.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Welcome", "--report-ui-state",
            "--screenshot", cpu_fault_output, "--screenshot-delay-ms", "700",
        ], cwd=ROOT, env=cpu_fault_environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        validate_ppm(cpu_fault_output)
        fault_report = read_report(cpu_fault_output + ".json")
        # Default mock alarms now activate on the first valid snapshot.
        # Compare the same scene without the battery fault to isolate its count.
        cpu_fault_environment.pop("WASH_MOCK_CPU_FAULT", None)
        baseline_cpu_output = os.path.join(output_dir, "welcome-no-cpu-fault.ppm")
        qa_run([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Welcome", "--report-ui-state",
            "--screenshot", baseline_cpu_output,
            "--screenshot-delay-ms", "700",
        ], cwd=ROOT, env=cpu_fault_environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        import re
        baseline_report = read_report(baseline_cpu_output + ".json")
        # Read the actual visible welcome status card; --report-ui-state may
        # report the separately bound alarm marquee instead of this total.
        def visible_alarm_counts(report):
            matches = [re.search(r"^MCU 在线 · 当前报警: (\d+)", item["text"])
                       for item in report["labels"]]
            return [int(match.group(1)) for match in matches if match]
        fault_counts = visible_alarm_counts(fault_report)
        baseline_counts = visible_alarm_counts(baseline_report)
        if (len(fault_counts) != 1 or len(baseline_counts) != 1 or
                fault_counts[0] != baseline_counts[0] + 1):
            raise AssertionError("CPU fault must add exactly one visible alarm: %s / %s" %
                                 (fault_counts, baseline_counts))
        require_text(fault_report, "CPU时钟电池故障")
        if any("CPU时钟电池故障" in item["text"] for item in baseline_report["labels"]):
            raise AssertionError("CPU battery warning must be hidden when its read state is 0")
        print("ok: CPU clock battery fault contributes to the displayed alarm total")

        if not is_dimmed(pixel(parameter_pixels, 10, 300),
                         pixel(popup_pixels, 10, 300)):
            raise AssertionError("popup did not preserve/dim the left underlying margin")
        if not is_dimmed(pixel(parameter_pixels, 1000, 300),
                         pixel(popup_pixels, 1000, 300)):
            raise AssertionError("popup did not preserve/dim the right underlying margin")
        if is_dimmed(pixel(parameter_pixels, 512, 300),
                     pixel(popup_pixels, 512, 300)):
            raise AssertionError("centered popup panel was not rendered over its parent")
        print("ok: rendered centered 924x479 popup over Parameter Settings")

        network_output = os.path.join(output_dir, "network-popup.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "es", "--access-level", "4",
            "--screen", "Parameter Settings", "--activate", "Parameter Settings:9",
            "--report-ui-state", "--screenshot", network_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        network_pixels = validate_ppm(network_output)
        if "popup=联网设置 depth=1" not in completed.stdout + completed.stderr:
            raise AssertionError("native network settings did not open from the source popup")
        if pixel(network_pixels, 700, 530) == pixel(network_pixels, 700, 470):
            raise AssertionError("native network settings lost its visible connection action")
        if pixel(network_pixels, 900, 50) == pixel(network_pixels, 900, 100):
            raise AssertionError("native network settings lost its visible Back action")
        print("ok: rendered multilingual native network settings from the original popup entry")

        stale_notice_output = os.path.join(output_dir, "stale-notice.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Parameter Settings", "--activate", "Parameter Settings:5",
            "--report-ui-state", "--screenshot", stale_notice_output,
            "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "UI state: screen=小刷设置 popup=小刷设置 depth=1" not in completed.stderr:
            raise AssertionError("disabled 0X10 notification template still blocked navigation")
        active_notice_output = os.path.join(output_dir, "active-notice.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Parameter Settings", "--activate", "Parameter Settings:14",
            "--report-ui-state", "--screenshot", active_notice_output,
            "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "UI state: screen=参数设定 popup= depth=0" not in completed.stderr:
            raise AssertionError("enabled 0X10 notification bypassed the point write policy")
        print("ok: disabled notification templates navigate; enabled 0X10 follows point write policy")

        reset_followup_output = os.path.join(output_dir, "reset-followup.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "Factory Reset", "--activate", "Factory Reset:2",
            "--report-ui-state", "--screenshot", reset_followup_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        validate_ppm(reset_followup_output)
        if "UI state: screen=主界面 popup= depth=0" not in completed.stderr:
            raise AssertionError(
                "Reset release followup was blocked before closing the source window")
        if "UI request state: pending=0 count=0 outcome=1" not in completed.stderr:
            raise AssertionError("Closed-page reset did not finish its matched request group")
        print("ok: Reset release writes OFF before its close-window followup")

        input_output = os.path.join(output_dir, "input.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "es", "--access-level", "4",
            "--screen", "home", "--input-preview", "4X57",
            "--screenshot", input_output, "--screenshot-delay-ms", "700",
        ], cwd=ROOT, env=environment)
        input_pixels = validate_ppm(input_output)
        input_report = read_report(input_output + ".json")
        assert input_report["input_open"]
        for text in ("Cancelar", "Confirmar"): require_text(input_report, text, check_parent=True)
        if home_pixels is None or not is_dimmed(pixel(home_pixels, 10, 300),
                                                pixel(input_pixels, 10, 300), 0.3):
            raise AssertionError("native input did not preserve/dim its parent screen")
        keyboard_pixel = pixel(input_pixels, 250, 240)
        if min(keyboard_pixel) < 220:
            raise AssertionError("native numeric keyboard was not rendered")
        print("ok: rendered native numeric input for 4X57")

        access_output = os.path.join(output_dir, "access.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "es", "--access-level", "0",
            "--screen", "Parameter Settings", "--screenshot", access_output,
            "--screenshot-delay-ms", "700",
        ], cwd=ROOT, env=environment)
        access_pixels = validate_ppm(access_output)
        if home_pixels is None or not is_dimmed(pixel(home_pixels, 10, 300),
                                                pixel(access_pixels, 10, 300), 0.3):
            raise AssertionError("access prompt did not preserve/dim the protected parent")
        if min(pixel(access_pixels, 270, 240)) < 220:
            raise AssertionError("native password keyboard was not rendered")
        print("ok: rendered level-2 native password prompt")

        mirror_output = os.path.join(output_dir, "mirror-no-password.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "es", "--access-level", "0",
            "--screen", "home", "--activate", "Home:16",
            "--screenshot", mirror_output, "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=environment)
        mirror_pixels = validate_ppm(mirror_output)
        if min(pixel(mirror_pixels, 270, 240)) >= 220:
            raise AssertionError("source level-0 mirror bypass incorrectly opened a password prompt")
        print("ok: source level-0 mirror bypass did not request a password")

        factory_state = os.path.join(output_dir, "factory-state.csv")
        factory_environment = environment.copy()
        factory_environment["WASH_LOCAL_STATE_FILE"] = factory_state
        factory_database = os.path.join(output_dir, "factory.db")
        factory_environment["WASH_DATABASE_FILE"] = factory_database
        factory_output = os.path.join(output_dir, "factory-flow.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--screen", "Welcome",
            "--activate", "Welcome:3", "--activate", "Factory Setup:2",
            "--screenshot", factory_output, "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=factory_environment)
        factory_pixels = validate_ppm(factory_output)
        with sqlite3.connect(factory_database) as connection:
            if connection.execute("SELECT value FROM settings WHERE address=101").fetchone() != (1,):
                raise AssertionError("factory flow did not commit RW101=1")
        if os.path.exists(factory_state):
            raise AssertionError("daily saves must not create a legacy CSV")
        print("ok: source Welcome → Factory Setup flow persisted RW101")

        entry_output = os.path.join(output_dir, "factory-entry.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "1",
            "--screen", "Welcome", "--activate", "Welcome:7", "--screenshot", entry_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=factory_environment)
        entry_pixels = validate_ppm(entry_output)
        sample_offsets = range(0, len(factory_pixels) - 2, 4095)
        similar = sum(factory_pixels[offset:offset + 3] ==
                      entry_pixels[offset:offset + 3] for offset in sample_offsets)
        sample_count = len(range(0, len(factory_pixels) - 2, 4095))
        if similar < sample_count * 0.7:
            raise AssertionError("persisted RW101 did not enable the system entrance")
        print("ok: persisted RW101 enabled Welcome system entrance")

        lock_output = os.path.join(output_dir, "lock-flow.ppm")
        qa_call([
            BINARY, "--no-touch", "--language", "zh", "--access-level", "4",
            "--screen", "home", "--activate", "Home:23",
            "--activate", "Welcome:7", "--screenshot", lock_output,
            "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=factory_environment)
        lock_pixels = validate_ppm(lock_output)
        if min(pixel(lock_pixels, 270, 240)) < 220:
            raise AssertionError("long-press lock did not clear the access session")
        print("ok: long-press lock cleared access and required level-1 login")

        with sqlite3.connect(database) as connection:
            count = connection.execute("SELECT count(*) FROM alarms").fetchone()[0]
        if count < 2:
            raise AssertionError("alarm persistence was not exercised")
        print("ok: persisted %d alarm events" % count)
        environment["WASH_DATABASE_FILE"] = database

        report_output = os.path.join(output_dir, "history-report.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--screen", "home", "--report-alarm-history",
            "--screenshot", report_output, "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "Alarm history events: %d" % count not in completed.stderr:
            raise AssertionError("saved SQLite alarm history was not reloaded")

        environment["WASH_DATABASE_FILE"] = ":memory:"
        records = [(index % 51, 0, 1700000000 - index * 60,
                    1700000030 - index * 60) for index in range(75)]
        write_alarm_history(history_file, records)
        virtual_output = os.path.join(output_dir, "history-virtual.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--screen", "History Alarm",
            "--alarm-history-index", "64", "--report-alarm-history",
            "--screenshot", virtual_output, "--screenshot-delay-ms", "300",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        validate_ppm(virtual_output)
        if "Alarm history events: 75" not in completed.stderr:
            raise AssertionError("virtualized alarm history did not load older events")
        print("ok: virtualized scrolling across 75 imported events")

        with open(history_file, "w") as stream:
            stream.write("THA2,00000000\n0,1,1,0\n")
        corrupt_output = os.path.join(output_dir, "history-corrupt.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--screen", "home", "--report-alarm-history",
            "--screenshot", corrupt_output, "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "Alarm history events: 0" not in completed.stderr:
            raise AssertionError("corrupt alarm history did not fail closed")
        print("ok: rejected corrupt alarm-history checksum")

        duplicate_active = [(0, 1, 1700000100, 0), (0, 1, 1700000000, 0)]
        write_alarm_history(history_file, duplicate_active)
        duplicate_output = os.path.join(output_dir, "history-duplicate-active.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--no-modbus", "--screen", "home",
            "--report-alarm-history", "--screenshot", duplicate_output,
            "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "Alarm history events: 0" not in completed.stderr:
            raise AssertionError("duplicate active alarm records were accepted")

        write_alarm_history(history_file, [(0, 0, 1700000000, 1700000030)])
        history_link = os.path.join(output_dir, "alarm-history-link.csv")
        os.symlink(history_file, history_link)
        linked_environment = environment.copy()
        linked_environment["WASH_ALARM_HISTORY_FILE"] = history_link
        linked_output = os.path.join(output_dir, "history-symlink.ppm")
        completed = qa_run([
            BINARY, "--no-touch", "--no-modbus", "--screen", "home",
            "--report-alarm-history", "--screenshot", linked_output,
            "--screenshot-delay-ms", "100",
        ], cwd=ROOT, env=linked_environment, stdout=subprocess.PIPE,
           stderr=subprocess.PIPE, universal_newlines=True, check=True)
        if "Alarm history events: 0" not in completed.stderr:
            raise AssertionError("symlinked alarm history was accepted")
        print("ok: rejected duplicate-active and symlinked alarm histories")
    except BaseException:
        preserve(output_dir)
        raise
    finally:
        shutil.rmtree(output_dir)
    print("all simulator UI smoke tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
