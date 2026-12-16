#!/usr/bin/env python3
"""Exercise real libmodbus using a host PTY; never accesses device hardware."""
from __future__ import print_function
import os
import pty
import select
import struct
import subprocess
import threading
import tempfile
import time

from project_test_paths import ROOT
BINARY = os.path.join(ROOT, "build", "rtu-health-fixture")


def crc(data):
    value = 0xffff
    for byte in bytearray(data):
        value ^= byte
        for unused in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return struct.pack("<H", value)


class Peer(object):
    def __init__(self, respond, quiet=False):
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.respond = respond
        self.frames = []
        self.states = []
        self.lines = []
        self.error = None
        self.done = threading.Event()
        self.process = subprocess.Popen([BINARY, self.path] + (["quiet"] if quiet else []), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        universal_newlines=True)
        self.reader = threading.Thread(target=self.read_output)
        self.reader.start()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def read_output(self):
        for line in self.process.stdout:
            self.lines.append(line.strip())
            if line.startswith("STATE "):
                self.states.append(tuple(int(v) for v in line.split()[1:]))

    def serve(self):
        pending = b""
        try:
            while not self.done.is_set():
                ready, unused, unused2 = select.select([self.master], [], [], .05)
                if not ready:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 8:
                    frame, pending = pending[:8], pending[8:]
                    assert frame[-2:] == crc(frame[:-2]), "invalid RTU request CRC"
                    self.frames.append((time.monotonic(), frame))
                    response = self.respond(frame, len(self.frames))
                    if response is not None:
                        os.write(self.master, response[0] if isinstance(response, tuple)
                                 else response + crc(response))
        except (OSError, AssertionError) as error:
            if not self.done.is_set():
                self.error = error

    def wait(self, predicate, timeout=4):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.error:
                raise self.error
            if predicate():
                return
            time.sleep(.005)
        raise AssertionError("timeout; states=%r frames=%d" % (self.states, len(self.frames)))

    def stop(self):
        start = time.monotonic()
        try:
            self.process.stdin.write("q\n")
            self.process.stdin.flush()
            self.process.wait(timeout=2)
            assert self.process.returncode == 0, self.process.stderr.read()
            assert time.monotonic() - start < 1.5, "worker stop exceeded transaction budget"
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.done.set()
            self.thread.join(timeout=1)
            self.reader.join(timeout=1)
            os.close(self.master)
            os.close(self.slave)
            self.process.stdin.close()
            self.process.stdout.close()
            self.process.stderr.close()


def normal(frame):
    station, fc, address, count = struct.unpack(">BBHH", frame[:6])
    if fc == 3:
        return bytes(bytearray([station, fc, count * 2])) + b"\x00\x00" * count
    if fc == 1:
        size = (count + 7) // 8
        return bytes(bytearray([station, fc, size])) + b"\x00" * size
    if fc == 5:
        return frame[:6]
    raise AssertionError("unexpected function %d" % fc)


def test_late_response_recovery():
    # A single late reply queues responses to the intervening retries. Without
    # protocol resynchronization, those valid but stale frames can keep later
    # requests failing even after the peer has returned to normal speed.
    def delayed_once(frame, number):
        if number == 2:
            time.sleep(.3)  # fixture response timeout is 50 ms
        return normal(frame)

    peer = Peer(delayed_once)
    try:
        peer.wait(lambda: len(peer.frames) >= 30)
        start = len(peer.states)
        baseline = peer.states[-1]
        target = len(peer.frames) + 30
        peer.wait(lambda: len(peer.frames) >= target)
        observed = [baseline] + peer.states[start:]
        assert all(state[:2] == (2, 0) for state in observed), (
            "one late reply left the RTU stream out of sync: %r" % observed)
    finally:
        peer.stop()
    print("ok: one late RTU reply recovers without persistent retry/status oscillation")


def main():
    test_late_response_recovery()
    # Ten silent reads cross both boundaries; offline probes are single frames.
    mode = ["silent"]
    def first_scenario(frame, n):
        if mode[0] == "normal":
            return normal(frame)
        if n == 7:
            reply = normal(frame)
            checksum = bytearray(crc(reply))
            checksum[0] ^= 1
            return (reply + bytes(checksum),)
        return None
    peer = Peer(first_scenario)
    try:
        peer.wait(lambda: any(s[:2] == (1, 2) for s in peer.states))
        peer.process.stdin.write("w\n")
        peer.process.stdin.flush()
        peer.wait(lambda: any(s[:2] == (0, 10) for s in peer.states))
        assert sum(1 for t, frame in peer.frames if frame[1] == 5) == 1, "write was replayed"
        for count, state in [(2, 1), (3, 3), (9, 3), (10, 0)]:
            assert any(s[:2] == (state, count) for s in peer.states), peer.states
        assert not any(s[0] == 2 for s in peer.states), "open UART incorrectly marked online"
        peer.wait(lambda: len(peer.frames) >= 12, timeout=3)
        assert peer.frames[10][0] - peer.frames[9][0] >= .95
        assert peer.frames[11][0] - peer.frames[10][0] >= .95
        assert peer.frames[10][1][2:6] == struct.pack(">HH", 260, 16)
        mode[0] = "normal"
        peer.wait(lambda: any(s[:2] == (2, 0) for s in peer.states))
    finally:
        peer.stop()
    print("ok: real RTU mixed read/write/CRC thresholds, UART != online, probes and recovery")

    # One invalid address must not prevent polling other blocks. An exception
    # reply clears the communication streak while retaining operation failure.
    def intermittent(frame, n):
        if n <= 2:
            return None
        if n == 3:
            return bytes(bytearray([1, 0x83, 2]))
        address = struct.unpack(">H", frame[2:4])[0]
        return None if address == 260 else normal(frame)
    peer = Peer(intermittent)
    try:
        peer.wait(lambda: len(peer.frames) >= 20)
        assert any(s[:2] == (2, 0) for s in peer.states), peer.states
        assert not any(s[1] >= 10 for s in peer.states), peer.states
        assert any(struct.unpack(">H", f[2:4])[0] == 276 for t, f in peer.frames)
    finally:
        peer.stop()
    print("ok: legal exception and healthy neighboring blocks prevent false offline")

    peer = Peer(lambda frame, n: normal(frame), quiet=True)
    try:
        peer.wait(lambda: any(s == (2, 0, 1) for s in peer.states))
        peer.wait(lambda: peer.states[-1] == (2, 0, 0))
        assert len(peer.frames) == 4, "quiet fixture must only read initial alarm blocks"
    finally:
        peer.stop()
    print("ok: data expiry does not change communication state")

    # Open failure does not fabricate ten wire failures.
    with tempfile.TemporaryDirectory(prefix="rtu-missing-") as temporary:
        process = subprocess.Popen([BINARY, os.path.join(temporary, "uart")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, universal_newlines=True)
        try:
            time.sleep(.15)
            output, error = process.communicate("q\n", timeout=2)
            assert process.returncode == 0, error
            assert "STATE 0 0 0" in output, output
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    print("ok: UART open failure is offline without invented attempts")

    # Force a send syscall on an already-open UART after its peer disappears.
    master, slave = pty.openpty()
    process = subprocess.Popen([BINARY, os.ttyname(slave), "send-failure"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, universal_newlines=True)
    try:
        ready, unused, unused2 = select.select([process.stdout], [], [], 2)
        assert ready and process.stdout.readline().strip() == "READY"
        os.close(master)
        master = None
        output, error = process.communicate("w", timeout=2)
        assert process.returncode == 0 and "SEND -" in output, (output, error)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        if master is not None:
            os.close(master)
        os.close(slave)
    print("ok: real libmodbus direct write failure returns without infinite recovery")

    # Real descriptor failure: remove the PTY peer while a request is pending;
    # write() failures must return instead of entering library recovery loops.
    peer = Peer(lambda frame, n: normal(frame))
    try:
        peer.wait(lambda: any(s[0] == 2 for s in peer.states))
        peer.done.set()
        peer.thread.join(timeout=1)
        os.close(peer.master)
        peer.master = os.open(os.devnull, os.O_RDONLY)  # preserve cleanup ownership
        peer.process.stdin.write("w\n")
        peer.process.stdin.flush()
        peer.wait(lambda: any(line.startswith("WRITE ") for line in peer.lines))
    finally:
        peer.stop()
    print("ok: real RTU peer removal / send failure permits bounded stop")


if __name__ == "__main__":
    main()
