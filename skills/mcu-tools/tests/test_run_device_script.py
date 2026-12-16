#!/usr/bin/env python3
"""Validate the POSIX/BusyBox-compatible production launcher fail-closed paths."""

from __future__ import print_function

import os
import shutil
import stat
import subprocess
import sys
import tempfile


from project_test_paths import ROOT, SCRIPTS
SCRIPT = os.path.join(ROOT, str(SCRIPTS), "run-device.sh")


def main():
    temp_dir = tempfile.mkdtemp(prefix="wash-panel-run-device-test-")
    try:
        app = os.path.join(temp_dir, "fake-wash")
        state_dir = os.path.join(temp_dir, "state")
        password = os.path.join(temp_dir, "passwords.thp")
        modbus_config = os.path.join(temp_dir, "modbus.conf")
        report = os.path.join(temp_dir, "report.txt")
        with open(app, "w") as stream:
            stream.write("#!/bin/sh\n")
            stream.write("printf '%s\\n%s\\n%s\\n%s\\n%s\\n%s\\n' ")
            stream.write("\"$WASH_DATABASE_FILE\" ")
            stream.write("\"$WASH_PASSWORD_HASH_FILE\" ")
            stream.write("\"$WASH_LOCAL_STATE_FILE\" ")
            stream.write("\"$WASH_ALARM_HISTORY_FILE\" ")
            stream.write("\"$WASH_MODBUS_CONFIG\" \"$*\" > \"$REPORT\"\n")
        os.chmod(app, 0o700)
        os.mkdir(state_dir)
        with open(password, "w") as stream:
            stream.write("THP1 fixture\n")
        os.chmod(password, 0o600)
        with open(modbus_config, "w") as stream:
            stream.write("device=/dev/ttyS4\\nbaud=9600\\n")
        os.chmod(modbus_config, 0o600)

        environment = os.environ.copy()
        environment.pop("WASH_DATABASE_FILE", None)
        environment.update({
            "WASH_APP": app,
            "WASH_STATE_DIR": state_dir,
            "WASH_PASSWORD_HASH_FILE": password,
            "WASH_MODBUS_CONFIG": modbus_config,
            "REPORT": report,
        })
        subprocess.check_call([SCRIPT, "--probe"], cwd=temp_dir, env=environment)
        with open(report, "r") as stream:
            lines = [line.rstrip("\n") for line in stream]
        expected = [
            os.path.join(state_dir, "wash.db"),
            password,
            os.path.join(state_dir, "local-state.csv"),
            os.path.join(state_dir, "alarm-history.csv"),
            modbus_config,
            "--probe",
        ]
        if lines != expected:
            raise AssertionError("launcher exported unexpected runtime paths: %r" % lines)
        if stat.S_IMODE(os.stat(state_dir).st_mode) != 0o700 or \
           stat.S_IMODE(os.stat(password).st_mode) != 0o600:
            raise AssertionError("launcher did not enforce state/password permissions")

        symlink_state = os.path.join(temp_dir, "state-link")
        os.symlink(state_dir, symlink_state)
        environment["WASH_STATE_DIR"] = symlink_state
        result = subprocess.call([SCRIPT], cwd=temp_dir, env=environment,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result == 0:
            raise AssertionError("launcher accepted a symlinked state directory")

        environment["WASH_STATE_DIR"] = state_dir
        password_link = os.path.join(temp_dir, "password-link")
        os.symlink(password, password_link)
        environment["WASH_PASSWORD_HASH_FILE"] = password_link
        result = subprocess.call([SCRIPT], cwd=temp_dir, env=environment,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result == 0:
            raise AssertionError("launcher accepted a symlinked password file")

        environment["WASH_PASSWORD_HASH_FILE"] = password
        config_link = os.path.join(temp_dir, "modbus-link")
        os.symlink(modbus_config, config_link)
        environment["WASH_MODBUS_CONFIG"] = config_link
        result = subprocess.call([SCRIPT], cwd=temp_dir, env=environment,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result == 0:
            raise AssertionError("launcher accepted a symlinked Modbus config")

        print("all production launcher tests passed")
        return 0
    finally:
        shutil.rmtree(temp_dir)


if __name__ == "__main__":
    sys.exit(main())
