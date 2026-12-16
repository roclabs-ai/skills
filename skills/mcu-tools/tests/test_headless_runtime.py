#!/usr/bin/env python3
"""Check headless startup against launcher paths without touching a device."""
from __future__ import print_function

import os
import shutil
import subprocess
import sys
import tempfile
import time

from simulator_test_support import simulator_environment

from project_test_paths import ROOT
BIN = os.path.join(ROOT, "build", "washd-host")


def main():
    directory = tempfile.mkdtemp(prefix="wash-headless-runtime-")
    try:
        env = simulator_environment()
        env["WASH_LOCAL_STATE_FILE"] = ""
        env["WASH_ALARM_HISTORY_FILE"] = ""
        env["WASH_DATABASE_FILE"] = os.path.join(directory, "wash.db")
        env["WASH_OPERATION_LOG_FILE"] = os.path.join(directory, "operations.jsonl")
        env["WASH_MODBUS_CONFIG"] = os.path.join(directory, "missing.conf")
        missing = subprocess.Popen([BIN, "--no-lock"], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = missing.communicate(timeout=8)[0].decode("utf-8", "replace")
        if missing.returncode != 2 or "Modbus runtime config not found" not in output:
            raise AssertionError("headless ignored launcher Modbus config: " + output)

        invalid_port = subprocess.Popen([BIN, "--no-modbus", "--net-port", "invalid"],
                                        cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT)
        output = invalid_port.communicate(timeout=8)[0].decode("utf-8", "replace")
        if invalid_port.returncode != 2 or "--net-port must be 1..65535" not in output:
            raise AssertionError("headless accepted invalid WSS port: " + output)

        no_log_env = env.copy()
        no_log_env["WASH_OPERATION_LOG_FILE"] = ""
        no_log = subprocess.Popen([BIN, "--no-modbus", "--no-lock"], cwd=ROOT,
                                  env=no_log_env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        output = no_log.communicate(timeout=8)[0].decode("utf-8", "replace")
        if no_log.returncode == 0 or "Unable to start headless operation log" not in output:
            raise AssertionError("headless accepted disabled operation log: " + output)

        invalid_directory = os.path.join(directory, "log-directory")
        os.mkdir(invalid_directory)
        invalid_fifo = os.path.join(directory, "log-fifo")
        os.mkfifo(invalid_fifo)
        for invalid_path in (invalid_directory, invalid_fifo,
                             os.path.join(directory, "missing-parent", "operations.jsonl")):
            bad_log_env = env.copy()
            bad_log_env["WASH_OPERATION_LOG_FILE"] = invalid_path
            bad_log = subprocess.Popen([BIN, "--no-modbus", "--no-lock"], cwd=ROOT,
                                       env=bad_log_env, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT)
            try:
                output = bad_log.communicate(timeout=6)[0].decode("utf-8", "replace")
            finally:
                if bad_log.poll() is None:
                    bad_log.kill()
                    bad_log.communicate()
            if (bad_log.returncode == 0 or "boot=" in output or
                    "Unable to start headless operation log" not in output):
                raise AssertionError("headless became ready without a usable log: " + output)

        env["WASH_MODBUS_CONFIG"] = os.path.join(directory, "unused.conf")
        running = subprocess.Popen([BIN, "--no-lock", "--no-modbus"], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            time.sleep(0.5)
            running.terminate()
            output = running.communicate(timeout=15)[0].decode("utf-8", "replace")
        finally:
            if running.poll() is None:
                running.kill()
                running.communicate()
        if running.returncode != 0 or "boot=" not in output:
            raise AssertionError("headless did not shut down cleanly: " + output)
        if not os.path.isfile(env["WASH_OPERATION_LOG_FILE"]):
            raise AssertionError("headless ignored launcher operation log path")

        env["WASH_DATABASE_FILE"] = directory  # A directory cannot be opened as SQLite.
        failed = subprocess.Popen([BIN, "--no-lock", "--no-modbus"], cwd=ROOT, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = failed.communicate(timeout=10)[0].decode("utf-8", "replace")
        if failed.returncode == 0 or "Headless storage initialization failed" not in output:
            raise AssertionError("headless reported ready with failed storage: " + output)
        print("headless runtime checks passed")
        return 0
    finally:
        shutil.rmtree(directory)


if __name__ == "__main__":
    sys.exit(main())
