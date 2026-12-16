#!/usr/bin/env python3
"""Check that the home screen's translated controls are fully visible."""

import os
import tempfile

from project_test_paths import ROOT
from simulator_test_support import inside, read_report, run, simulator_environment, validate_page, validate_ppm

BINARY = os.path.join(ROOT, "build", "wash-panel-simulator-mock")
HOME_UUID = "c5c9a9e2-f453-4568-b611-242d6f281ba4"
EXPECTED = {
    "zh": ("走行脉冲", "车型选择", "养护设定", "长按锁屏", "顶刷升", "后视镜躲避"),
    "en": ("Travel pulse", "Model", "Maintenance", "Counts", "Hold to lock",
           "Top brush\nup", "Top brush\ndown", "Side brush\nopen",
           "Small brush\nopen", "Mirror\nbypass"),
    "es": ("Pulso de marcha", "Modelo", "Mantenimiento", "Contador", "Mantener para bloquear",
           "Subir cepillo\nsuperior", "Bajar cepillo\nsuperior", "Abrir cepillo\nlateral",
           "Abrir cepillo\npequeño", "Evitar espejo\nretrovisor"),
}


def main():
    with tempfile.TemporaryDirectory(prefix="wash-home-languages-") as directory:
        for language, expected in EXPECTED.items():
            screenshot = os.path.join(directory, language + ".ppm")
            env = simulator_environment()
            env["WASH_OPERATION_LOG_FILE"] = os.path.join(directory, language + ".log")
            run([BINARY, "--no-modbus", "--no-touch", "--access-level", "4",
                 "--language", language, "--screen", "home", "--screenshot", screenshot,
                 "--screenshot-delay-ms", "500"], cwd=ROOT, env=env, check=True)
            report = read_report(screenshot + ".json")
            validate_page(report, HOME_UUID, language)
            validate_ppm(screenshot)
            for text in expected:
                labels = [label for label in report["labels"] if label["text"] == text]
                assert len(labels) == 1, "missing or truncated %s: %r" % (language, text)
                assert inside(labels[0]["rect"], labels[0]["parent_rect"]), \
                    "clipped %s: %r" % (language, text)
            print("%s home labels fit" % language)


if __name__ == "__main__":
    main()
