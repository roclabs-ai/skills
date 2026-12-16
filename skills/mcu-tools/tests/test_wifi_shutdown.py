#!/usr/bin/env python3
"""Run the real supervisor and Wi-Fi worker with isolated fake radio I/O."""
from __future__ import print_function
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
from project_test_paths import ROOT, SCRIPTS


def run_supervisor(source):
    directory = tempfile.mkdtemp(prefix="wash-wifi-shutdown-")
    process = None
    try:
        stack = os.path.join(directory, "run-stack.sh")
        shutil.copyfile(source, stack)
        launcher = os.path.join(directory, "run-device.sh")
        with open(launcher, "w") as stream:
            stream.write('#!/bin/sh\nexec "$WIFI_TEST_BINARY" --shutdown-recovery\n')
        os.chmod(launcher, 0o700)
        environment = os.environ.copy()
        environment.pop("TUNNEL_STACK_LOG", None)
        environment["WIFI_TEST_BINARY"] = os.path.join(str(ROOT), "build", "wifi-test")
        process = subprocess.Popen(["/bin/sh", stack], cwd=directory, env=environment,
                                   start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if not select.select([process.stdout], [], [], 5)[0] or process.stdout.readline() != b"READY\n":
            raise AssertionError("fake Wi-Fi did not enter recovery")
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        output, error = process.communicate(timeout=25)
        return process.returncode, time.monotonic() - started, output.decode(), error.decode()
    finally:
        if process is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
            process.communicate(timeout=3)
        shutil.rmtree(directory)


if __name__ == "__main__":
    status, elapsed, output, error = run_supervisor(os.path.join(str(ROOT), str(SCRIPTS), "run-stack.sh"))
    assert status == 0, (status, elapsed, output, error)
    assert elapsed > 13 and "WIFI_STOPPED result=0 backup=0" in output and "APP_CLEANUP" in output, (elapsed, output)
    print("supervised Wi-Fi recovered after %.2fs and continued application cleanup PASS" % elapsed)
