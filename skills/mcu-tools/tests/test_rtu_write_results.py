#!/usr/bin/env python3
"""Verify write completion on real libmodbus/PTY, with no hardware or user data."""
from __future__ import print_function
import os
import pty
import select
import struct
import subprocess
import tempfile
import threading
import time

from project_test_paths import ROOT
BINARY = os.path.join(ROOT, "build", "rtu-write-fixture")
COMPLETED = 3
CONFIRMED, REJECTED, UNCONFIRMED = 1, 2, 3


def crc(data):
    value = 0xffff
    for byte in bytearray(data):
        value ^= byte
        for unused in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return struct.pack("<H", value)


class Peer(object):
    def __init__(self, mode="normal"):
        self.master, self.slave = pty.openpty()
        self.mode = mode
        self.exception_code = 2
        self.applied_writes = 0
        self.new_feedback = False
        self.fail_reads = False
        self.frames = []
        self.lines = []
        self.error = None
        self.done = threading.Event()
        self.write_received = threading.Event()
        self.release_reply = threading.Event()
        self.temporary = tempfile.TemporaryDirectory(prefix="rtu-write-results-")
        self.process = subprocess.Popen([BINARY, os.ttyname(self.slave)],
            cwd=self.temporary.name, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, universal_newlines=True)
        self.reader = threading.Thread(target=self.read_output)
        self.reader.start()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()
        try:
            self.wait(lambda: "READY" in self.lines)
            self.command("e")  # Valid empty page; only 60-second alarm polls remain.
            self.wait(lambda: "SUB e 0" in self.lines)
            time.sleep(.03)
            self.baseline = len(self.frames)
        except Exception:
            self.stop()
            raise

    def read_output(self):
        for line in self.process.stdout:
            self.lines.append(line.strip())

    def command(self, command):
        self.process.stdin.write(command)
        self.process.stdin.flush()

    def wait(self, predicate, timeout=3):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.error:
                raise self.error
            if predicate():
                return
            if self.process.poll() is not None:
                raise AssertionError("fixture exited: %r %s" %
                                     (self.lines, self.process.stderr.read()))
            time.sleep(.002)
        raise AssertionError("timeout: lines=%r frames=%r" % (self.lines[-40:], self.frames))

    def reply(self, frame):
        station, fc, address, count = struct.unpack(">BBHH", frame[:6])
        if fc in (1, 3) and self.fail_reads:
            return bytes(bytearray([station, fc | 0x80, 2]))
        if fc == 1:
            size = (count + 7) // 8
            data = bytearray(size)
            if self.new_feedback and address <= 250 < address + count:
                data[(250 - address) // 8] |= 1 << ((250 - address) % 8)
            return bytes(bytearray([station, fc, size])) + bytes(data)
        if fc == 3:
            values = {217: 24 if self.new_feedback else 8,
                      256: 0xfff4 if self.new_feedback else 0,
                      220: 0x2345 if self.new_feedback else 7,
                      221: 1 if self.new_feedback else 0}
            return bytes(bytearray([station, fc, count * 2])) + b"".join(
                struct.pack(">H", values.get(index, 0))
                for index in range(address, address + count))
        assert fc in (5, 6, 16), "unexpected function %d" % fc
        if self.mode == "held":
            self.write_received.set()
            self.release_reply.wait(timeout=.5)
        if self.mode == "applied_silent":
            self.applied_writes += 1
            self.new_feedback = True
            return None
        if self.mode == "silent":
            return None
        if self.mode == "disconnect":
            os.close(self.master)
            self.master = None
            self.done.set()
            return None
        if self.mode == "exception":
            return bytes(bytearray([station, fc | 0x80, self.exception_code]))
        reply = bytearray(frame[:6])
        if self.mode == "station":
            reply[0] = station + 1
        elif self.mode == "function":
            reply[1] = 6 if fc != 6 else 5
        elif self.mode == "address":
            reply[3] ^= 1
        elif self.mode in ("value", "quantity"):
            reply[5] ^= 1
        elif self.mode == "crc":
            return (bytes(reply) + b"\x00\x00",)
        return bytes(reply)

    def serve(self):
        pending = b""
        try:
            while not self.done.is_set():
                ready, unused, unused2 = select.select([self.master], [], [], .03)
                if not ready:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 7:
                    # FC16 includes byte count + a variable-length data payload.
                    length = 9 + pending[6] if pending[1] == 16 else 8
                    if len(pending) < length:
                        break
                    frame, pending = pending[:length], pending[length:]
                    assert frame[-2:] == crc(frame[:-2]), "invalid request CRC"
                    self.frames.append(frame)
                    reply = self.reply(frame)
                    if reply is not None:
                        raw = reply[0] if isinstance(reply, tuple) else reply + crc(reply)
                        os.write(self.master, raw)
        except (OSError, AssertionError) as error:
            if not self.done.is_set():
                self.error = error

    def write(self, command):
        start = len(self.lines)
        self.command(command)
        self.wait(lambda: any(line.startswith("RESULT ") for line in self.lines[start:]))
        queued = [line.split() for line in self.lines[start:] if line.startswith("QUEUED ")]
        results = [line.split() for line in self.lines[start:] if line.startswith("RESULT ")]
        assert len(queued) == len(results) == 1, self.lines[start:]
        assert queued[0][2] == "0" and int(queued[0][3]) > 0, queued
        result = tuple(int(item) for item in results[0][1:])
        assert result[0] == int(queued[0][3]) and result[1] == COMPLETED, (queued, result)
        return result

    def values(self):
        start = len(self.lines)
        self.command("v")
        self.wait(lambda: any(line.startswith("VALUES ") for line in self.lines[start:]))
        return tuple(int(item) for item in [line for line in self.lines[start:]
                     if line.startswith("VALUES ")][-1].split()[1:])

    def check_result(self):
        start = len(self.lines)
        self.command("r")
        self.wait(lambda: any(line.startswith("CHECK ") for line in self.lines[start:]))
        return tuple(int(item) for item in [line for line in self.lines[start:]
                     if line.startswith("CHECK ")][0].split()[1:])

    def evidence(self):
        start = len(self.lines)
        self.command("a")
        self.wait(lambda: any(line.startswith("EVIDENCE ") for line in self.lines[start:]))
        return tuple(int(item) for item in [line for line in self.lines[start:]
                     if line.startswith("EVIDENCE ")][0].split()[1:])

    def stop(self):
        self.release_reply.set()
        try:
            if self.process.poll() is None:
                self.command("q")
                self.process.wait(timeout=2)
            assert self.process.returncode == 0, self.process.stderr.read()
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.done.set()
            self.thread.join(timeout=1)
            self.reader.join(timeout=1)
            if self.master is not None:
                os.close(self.master)
            os.close(self.slave)
            self.process.stdin.close()
            self.process.stdout.close()
            self.process.stderr.close()
            self.temporary.cleanup()


def test_queue_is_not_completion():
    peer = Peer("held")
    try:
        start = len(peer.lines)
        peer.command("c")
        peer.wait(lambda: peer.write_received.is_set() and any(
            line.startswith("QUEUED c 0 ") for line in peer.lines[start:]))
        request_id, state, unused_result = peer.check_result()
        assert request_id > 0 and state in (1, 2), "accepted request completed before ACK"
        assert not any(line.startswith("RESULT ") for line in peer.lines[start:])
        peer.release_reply.set()
        peer.wait(lambda: any(line.startswith("RESULT ") for line in peer.lines[start:]))
        assert peer.check_result() == (request_id, COMPLETED, 0)
    finally:
        peer.stop()
    print("ok: accepted request remains pending until its wire ACK arrives")


def test_ack_without_feedback():
    peer = Peer()
    try:
        assert peer.values() == (0, 8, 0, 7, 0, 0, 0, 0)
        expected = [b"\x01\x05\x00\x32\xff\x00",
                    b"\x01\x06\x00\x11\x00\x18",
                    b"\x01\x06\x00\x38\xff\xf4",
                    b"\x01\x10\x00\x14\x00\x02\x04\x23\x45\x00\x01"]
        for command, payload in zip("cusm", expected):
            result = peer.write(command)
            assert result[2:] == (0, 0), (command, result)
            assert peer.evidence() == (0, 1, 0, CONFIRMED, CONFIRMED, 0, 0)
            assert peer.frames[-1][:-2] == payload, peer.frames[-1]
            assert peer.values() == (0, 8, 0, 7, 0, 0, 0, 0), "ACK forged snapshot data"
        assert len(peer.frames) == peer.baseline + 4, "write inserted feedback/command reads"
        peer.new_feedback = True
        peer.command("p")
        peer.wait(lambda: len(peer.frames) > peer.baseline + 4)
        peer.wait(lambda: peer.values()[:4] == (1, 24, -12, 0x12345))
        assert peer.values()[4:] == (0, 0, 0, 0), "write target is not read feedback"
        assert peer.check_result()[1:] == (COMPLETED, 0)
        # Later mismatching values are display data, not a retroactive write failure.
        peer.command("e")
        time.sleep(.02)
        peer.new_feedback = False
        peer.command("p")
        peer.wait(lambda: peer.values()[:4] == (0, 8, 0, 7))
        assert peer.check_result()[1:] == (COMPLETED, 0)
        # Read errors also leave the already completed command result alone.
        peer.command("e")
        time.sleep(.02)
        before_failed_reads = len(peer.frames)
        peer.fail_reads = True
        peer.command("p")
        peer.wait(lambda: len(peer.frames) >= before_failed_reads + 4)
        assert peer.check_result()[1:] == (COMPLETED, 0)
    finally:
        peer.stop()
    print("ok: FC05/FC06/FC16 ACK completes, unchanged feedback accepted, polling stays independent")


def test_bad_replies():
    for command in "cum":
        for mode in ("exception", "station", "function", "address",
                     "quantity" if command == "m" else "value", "crc", "silent", "disconnect"):
            peer = Peer(mode)
            try:
                result = peer.write(command)
                assert result[2] < 0 and result[3] == 0, (command, mode, result)
                time.sleep(.12)
                writes = [frame for frame in peer.frames[peer.baseline:] if frame[1] in (5, 6, 16)]
                assert len(writes) == 1, ("write was replayed", command, mode, writes)
                assert peer.check_result()[1:] == (COMPLETED, result[2])
                evidence = peer.evidence()
                expected = REJECTED if mode == "exception" else UNCONFIRMED
                assert evidence[1:5] == (1, 2 if mode == "exception" else 0,
                                          expected, expected), (mode, evidence)
            finally:
                peer.stop()
            print("ok: %s %s fails by request ID without replay" % (command, mode))


def test_exception_evidence():
    # Standard exceptions are preserved per request across later healthy polling.
    for command in "cum":
        for code in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11):
            peer = Peer("exception")
            try:
                peer.exception_code = code
                result = peer.write(command)
                expected = REJECTED if code in (1, 2, 3, 6, 10) else UNCONFIRMED
                evidence = (-5, 1, code, expected, expected, -5, code)
                assert result[2] == -5 and peer.evidence() == evidence, (code, result)
                before = len(peer.frames)
                peer.mode = "normal"
                peer.command("p")
                peer.wait(lambda: len(peer.frames) >= before + 4)
                assert peer.evidence() == evidence, "later read erased exception evidence"
                writes = [frame for frame in peer.frames[peer.baseline:] if frame[1] in (5, 6, 16)]
                assert len(writes) == 1, "exception replayed a write"
            finally:
                peer.stop()
    print("ok: FC05/FC06/FC16 preserve all standard exception codes after later reads")


def test_device_applied_reply_lost():
    for command in "cum":
        peer = Peer("applied_silent")
        try:
            result = peer.write(command)
            evidence = peer.evidence()
            assert result[2] == -3 and evidence[1:5] == (1, 0, UNCONFIRMED, UNCONFIRMED)
            assert peer.applied_writes == 1
            assert peer.values() == (0, 8, 0, 7, 0, 0, 0, 0), "lost ACK fabricated a snapshot"
            peer.command("p")
            peer.wait(lambda: peer.values()[:4] == (1, 24, -12, 0x12345))
            assert peer.evidence() == evidence, "polling retroactively confirmed a command"
            writes = [frame for frame in peer.frames[peer.baseline:] if frame[1] in (5, 6, 16)]
            assert len(writes) == peer.applied_writes == 1, "applied write was replayed"
        finally:
            peer.stop()
    print("ok: device applied writes with lost ACK stay unconfirmed and are never replayed")


if __name__ == "__main__":
    test_queue_is_not_completion()
    test_ack_without_feedback()
    test_bad_replies()
    test_exception_evidence()
    test_device_applied_reply_lost()
    from test_rtu_retry_release import main as test_retry_release
    test_retry_release()
