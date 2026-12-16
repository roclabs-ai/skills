#!/usr/bin/env python3
"""Check readable English labels on the machine-operation pages."""

import os
import tempfile

from project_test_paths import ROOT
from simulator_test_support import inside, read_report, run, simulator_environment, validate_page, validate_ppm

BINARY = os.path.join(ROOT, "build", "wash-panel-simulator-mock")
PAGES = {
    "205066f6-3f04-4c0c-ad77-41717c41227e": ("Skip front", "Skip rear"),
    "0106a886-646d-4638-ba91-074ddb200c88": (
        "Rotate top brush", "Raise top brush", "Lower top brush", "Side brush forward",
        "Side brush reverse", "Side brush open", "Turn small brush out"),
    "d2518794-d1a8-417e-93d8-196bba4995bf": (
        "Top brush ON", "Side brush ON", "Bottom spray ON", "Gloss wax ON",
        "Top blower ON", "RO water ON", "Foam ON", "Mirror bypass ON"),
    "ec7a995e-7d3b-43bf-94a0-94216d91eb6c": (
        "Brush water ON", "Pre-wash water ON", "Foam ON", "RO water ON", "Water wax ON"),
    "1b3690cf-dd5f-446b-ae32-c409b71a59d6": (
        "Left top blower ON", "Left side blower ON", "Right top blower ON", "Right side blower ON"),
}


def main():
    with tempfile.TemporaryDirectory(prefix="wash-operation-languages-") as directory:
        for page, expected in PAGES.items():
            screenshot = os.path.join(directory, page + ".ppm")
            env = simulator_environment()
            env["WASH_OPERATION_LOG_FILE"] = os.path.join(directory, page + ".log")
            run([BINARY, "--no-modbus", "--no-touch", "--access-level", "4", "--language", "en",
                 "--screen", page, "--screenshot", screenshot, "--screenshot-delay-ms", "300"],
                cwd=ROOT, env=env, check=True)
            report = read_report(screenshot + ".json")
            validate_page(report, page, "en")
            validate_ppm(screenshot)
            for text in expected:
                labels = [label for label in report["labels"] if label["text"] == text]
                assert len(labels) == 1, "missing or truncated: %r" % text
                assert inside(labels[0]["rect"], labels[0]["parent_rect"]), "clipped: %r" % text
            print("operation labels fit: " + page)


if __name__ == "__main__":
    main()
