#!/usr/bin/env python3
"""Verify HMI-only supervision and bounded, truthful shutdown statuses."""

from __future__ import print_function

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time


from project_test_paths import ROOT, SCRIPTS
SOURCE = os.path.join(ROOT, str(SCRIPTS), "run-stack.sh")


def write_script(path, body):
    with open(path, "w") as stream:
        stream.write("#!/bin/sh\nset -eu\n")
        stream.write(body)
    os.chmod(path, 0o700)


def wait_for_event(path, event, process, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.exists(path):
            with open(path, "r") as stream:
                if event in stream.read().splitlines():
                    return
        if process.poll() is not None:
            raise AssertionError("supervisor exited before child event %r" % event)
        time.sleep(0.01)
    raise AssertionError("child event %r did not arrive" % event)


def finish_fixture(process):
    # Every fixture owns a fresh process group. Clean up even on assertion or
    # timeout failures; no real HMI/device process can belong to this group.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass
    process.communicate(timeout=3)


def test_natural_exit(stack, temp_dir, environment, shell):
    wash_log = environment["WASH_LOG"]
    write_script(os.path.join(temp_dir, "run-device.sh"),
                 'echo "$*" >> "$WASH_LOG"\n'
                 'sleep 1\n'
                 'echo completed >> "$WASH_LOG"\n'
                 'exit "$1"\n')
    process = subprocess.Popen([shell, stack, "0", "argument with spaces"],
                               cwd=temp_dir, env=environment, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        stdout, stderr = process.communicate(timeout=12)
        if process.returncode != 0:
            raise AssertionError("stack supervisor failed: %r %r" % (stdout, stderr))
        with open(wash_log, "r") as stream:
            wash_events = [line.strip() for line in stream if line.strip()]
        if wash_events != ["0 argument with spaces", "completed"]:
            raise AssertionError("HMI arguments/lifecycle changed: %r" % wash_events)
    finally:
        finish_fixture(process)
    failed = subprocess.Popen([shell, stack, "7"], cwd=temp_dir, env=environment,
                              start_new_session=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
    try:
        failed.communicate(timeout=12)
        if failed.returncode != 7:
            raise AssertionError("HMI failure status was not preserved")
    finally:
        finish_fixture(failed)
    os.unlink(wash_log)


def test_signal_exit(stack, temp_dir, environment, shell, shutdown_signal,
                     child_status, ignore_term=False, repeat_signal=False):
    wash_log = environment["WASH_LOG"]
    environment = environment.copy()
    environment["CHILD_STATUS"] = str(child_status)
    environment["IGNORE_TERM"] = "1" if ignore_term else "0"
    environment["DELAY_TERM"] = "1" if repeat_signal else "0"
    if ignore_term:
        environment["PATH"] = os.path.join(temp_dir, "fast-clock") + os.pathsep + environment["PATH"]
        environment["SLEEP_LOG"] = os.path.join(temp_dir, "sleeps.log")
    write_script(os.path.join(temp_dir, "run-device.sh"),
                 'exec "$TEST_PYTHON" "$TEST_CHILD" "$@"\n')
    process = subprocess.Popen([shell, stack], cwd=temp_dir, env=environment,
                               start_new_session=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    try:
        wait_for_event(wash_log, "ready", process)
        initial_ticks = 0
        if ignore_term and os.path.exists(environment["SLEEP_LOG"]):
            with open(environment["SLEEP_LOG"], "r") as stream:
                initial_ticks = len(stream.read().splitlines())
        started = time.monotonic()
        process.send_signal(shutdown_signal)
        if repeat_signal:
            wait_for_event(wash_log, "term", process)
            process.send_signal(signal.SIGINT)
            process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=18)
        elapsed = time.monotonic() - started
        if ignore_term:
            if process.returncode == 0:
                raise AssertionError("forced termination was reported as success")
            with open(environment["SLEEP_LOG"], "r") as stream:
                sleeps = stream.read().splitlines()
            # Exclude startup ticks; allow one main-loop sleep racing TERM.
            cleanup_ticks = len(sleeps) - initial_ticks
            if cleanup_ticks not in (80, 81) or set(sleeps) != {"1"} or elapsed > 16:
                raise AssertionError("80-second shutdown bound changed: %d ticks, %.2fs" % (cleanup_ticks, elapsed))
            os.unlink(environment["SLEEP_LOG"])
        elif process.returncode != child_status:
            raise AssertionError("child shutdown status %d became %d: %r %r" %
                                 (child_status, process.returncode, stdout, stderr))
        with open(wash_log, "r") as stream:
            events = stream.read().splitlines()
        expected = ["ready"] if ignore_term else ["ready", "term", "completed"]
        if events != expected:
            raise AssertionError("shutdown ran more than once or lost child completion: %r" % events)
    finally:
        finish_fixture(process)
        if os.path.exists(wash_log):
            os.unlink(wash_log)


def main():
    temp_dir = tempfile.mkdtemp(prefix="wash-panel-run-stack-test-")
    try:
        stack = os.path.join(temp_dir, "run-stack.sh")
        shutil.copyfile(SOURCE, stack)
        os.chmod(stack, 0o700)
        child = os.path.join(temp_dir, "fake_wash.py")
        with open(child, "w") as stream:
            stream.write('import os, signal, sys, time\n'
                         'def record(event):\n'
                         '    with open(os.environ["WASH_LOG"], "a") as log:\n'
                         '        log.write(event + "\\n")\n'
                         'def stop(signum, frame):\n'
                         '    record("term")\n'
                         '    if os.environ["DELAY_TERM"] == "1": time.sleep(0.6)\n'
                         '    record("completed")\n'
                         '    sys.exit(int(os.environ["CHILD_STATUS"]))\n'
                         'signal.signal(signal.SIGTERM, signal.SIG_IGN if \n'
                         '              os.environ["IGNORE_TERM"] == "1" else stop)\n'
                         'record("ready")\n'
                         'while True: signal.pause()\n')
        environment = os.environ.copy()
        environment["WASH_LOG"] = os.path.join(temp_dir, "wash.log")
        environment["TEST_PYTHON"] = sys.executable
        environment["TEST_CHILD"] = child
        os.mkdir(os.path.join(temp_dir, "fast-clock"))
        write_script(os.path.join(temp_dir, "fast-clock", "sleep"),
                     'echo "$1" >> "$SLEEP_LOG"\n'
                     'exec "$TEST_PYTHON" -c "import time; time.sleep(0.002)"\n')
        environment.pop("TUNNEL_STACK_LOG", None)
        shells = ["/bin/sh"]
        dash = shutil.which("dash")
        if dash and os.path.realpath(dash) != os.path.realpath(shells[0]):
            shells.append(dash)
        for shell in shells:
            test_natural_exit(stack, temp_dir, environment, shell)
            for shutdown_signal in (signal.SIGTERM, signal.SIGINT):
                for child_status in (0, 1):
                    test_signal_exit(stack, temp_dir, environment, shell,
                                     shutdown_signal, child_status)
            test_signal_exit(stack, temp_dir, environment, shell, signal.SIGTERM,
                             1, repeat_signal=True)
            test_signal_exit(stack, temp_dir, environment, shell, signal.SIGTERM,
                             0, ignore_term=True)
            print("HMI supervisor natural/signal/status/forced-stop cases passed: " + shell)
        print("all HMI-only supervisor tests passed")
        return 0
    finally:
        shutil.rmtree(temp_dir)


if __name__ == "__main__":
    sys.exit(main())
