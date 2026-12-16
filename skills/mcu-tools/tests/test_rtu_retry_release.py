#!/usr/bin/env python3
"""Real libmodbus and local PTY frame-order regression; never accesses a board."""
from __future__ import print_function
import json
import os
import pty
import select
import struct
import subprocess
import tempfile
import threading
import time

from project_test_paths import ROOT

BINARY = os.path.join(ROOT, "build", "rtu-retry-release-fixture")
EVIDENCE = os.path.join(ROOT, "build", "architecture-round2", "retry-release-after")


def crc(data):
    value = 0xffff
    for byte in bytearray(data):
        value ^= byte
        for unused in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return struct.pack("<H", value)


class Peer(object):
    def __init__(self, coil):
        self.target = (1, 200) if coil else (3, 257)
        self.lines = []
        self.frames = []
        self.error = None
        self.stopping = threading.Event()
        self.first_read = threading.Event()
        self.started = time.monotonic()
        self.master, self.slave = pty.openpty()
        self.temporary = tempfile.TemporaryDirectory(prefix="rtu-retry-release-")
        env = dict((k, v) for k, v in os.environ.items()
                   if not k.startswith("WASH_"))
        env["WASH_OPERATION_LOG"] = ""
        self.process = subprocess.Popen([BINARY, os.ttyname(self.slave)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, cwd=self.temporary.name, env=env)
        self.reader = threading.Thread(target=self.read_output)
        self.server = threading.Thread(target=self.serve)
        self.reader.start()
        self.server.start()

    def read_output(self):
        for line in self.process.stdout:
            self.lines.append(line.rstrip())

    def command(self, command):
        self.process.stdin.write(command)
        self.process.stdin.flush()

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.error:
                raise self.error
            if predicate():
                return
            if self.process.poll() is not None:
                raise AssertionError("fixture exited: " + self.process.stderr.read())
            time.sleep(.001)
        raise AssertionError("PTY fixture timeout: %r" % self.lines)

    def serve(self):
        pending = b""
        try:
            while not self.stopping.is_set():
                readable, unused, unused2 = select.select([self.master], [], [], .01)
                if not readable:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 8:
                    frame, pending = pending[:8], pending[8:]
                    assert frame[-2:] == crc(frame[:-2]), "request CRC invalid"
                    station, fc, address, value = struct.unpack(">BBHH", frame[:6])
                    self.frames.append({"elapsed_ms": round((time.monotonic()-self.started)*1000, 3),
                        "fc": fc, "pdu": address, "value_or_count": value, "hex": frame.hex()})
                    if (fc, address) == self.target:
                        self.first_read.set()
                        continue  # Consume the existing response timeout, without an ACK.
                    if fc == 3:
                        payload = bytes([station, fc, value*2]) + b"\x00\x00" * value
                    elif fc == 1:
                        count = (value+7)//8
                        payload = bytes([station, fc, count]) + b"\x00" * count
                    elif fc == 5:
                        payload = frame[:6]
                    else:
                        raise AssertionError("unexpected FC %d" % fc)
                    os.write(self.master, payload + crc(payload))
        except Exception as error:
            if not self.stopping.is_set():
                self.error = error

    def close(self):
        try:
            if self.process.poll() is None:
                self.command("q")
                self.process.wait(timeout=4)
            assert self.process.returncode == 0, self.process.stderr.read()
            if self.error:
                raise self.error
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.stopping.set()
            self.reader.join(timeout=1)
            self.server.join(timeout=1)
            os.close(self.master)
            os.close(self.slave)
            self.process.stdin.close()
            self.process.stdout.close()
            self.process.stderr.close()
            self.temporary.cleanup()


def run_case(coil, paired):
    peer = Peer(coil)
    case = ("coil" if coil else "register") + ("-paired" if paired else "-release")
    evidence = {"case": case, "passed": False,
                "scope": "local PTY; default response timeout/retry budget; 60s periodic intervals"}
    try:
        peer.wait(lambda: "READY" in peer.lines)
        assert "CONFIG timeout=500 retries=2" in peer.lines, peer.lines
        if not paired:
            peer.command("o")
            peer.wait(lambda: any(line.startswith("RESULT ON ") for line in peer.lines))
        peer.command("c" if coil else "h")
        peer.wait(lambda: any(line.startswith("SUB ") for line in peer.lines))
        assert "SUB %s 0" % ("c" if coil else "h") in peer.lines, peer.lines
        peer.wait(peer.first_read.is_set)
        peer.command("b" if paired else "r")
        peer.wait(lambda: any(line.startswith("QUEUED OFF 0 ") for line in peer.lines))
        peer.wait(lambda: any(line.startswith("READ_DONE ") for line in peer.lines))
        peer.wait(lambda: any(line.startswith("RESULT OFF ") for line in peer.lines))
        # Stop after the logical read completes, before another periodic attempt.
        peer.close()
        frames = peer.frames
        start = next(i for i, frame in enumerate(frames)
                     if (frame["fc"], frame["pdu"]) == peer.target)
        relevant = [frame for frame in frames[start:]
                    if (frame["fc"], frame["pdu"]) == peer.target or
                    (frame["fc"] == 5 and frame["pdu"] == 64)]
        order = ["READ" if (frame["fc"], frame["pdu"]) == peer.target else
                 "ON" if frame["value_or_count"] else "OFF" for frame in relevant]
        expected = ["READ", "ON", "OFF", "READ", "READ"] if paired else ["READ", "OFF", "READ", "READ"]
        assert order == expected, (case, order)
        on = next(line.split() for line in peer.lines if line.startswith("RESULT ON "))
        off = next(line.split() for line in peer.lines if line.startswith("RESULT OFF "))
        queued = next(line.split() for line in peer.lines if line.startswith("QUEUED OFF "))
        assert on[3] == off[3] == "0" and int(off[2]) > int(on[2]), peer.lines
        assert off[5] == "parent=" + on[2], peer.lines
        done = next(line for line in peer.lines if line.startswith("READ_DONE "))
        # success_count/failure_count count logical reads; write ACKs only reset
        # the separate wire-attempt health counter.
        assert done == "READ_DONE failures=1 successes=0 consecutive=2 error=-3", done
        evidence.update({"passed": True, "observed_order": order, "relevant_frames": relevant,
                         "off_queue_to_complete_ms": int(off[4])-int(queued[4]),
                         "read_summary": done})
        print("ok: PTY %s: %s; 3 read attempts, one logical failure, OFF linked to ON" %
              (case, " -> ".join(order)))
    finally:
        if peer.process.poll() is None:
            peer.close()
        evidence["frames"] = peer.frames
        evidence["lines"] = peer.lines
        os.makedirs(EVIDENCE, exist_ok=True)
        with open(os.path.join(EVIDENCE, "rtu-" + case + ".json"), "w") as stream:
            json.dump(evidence, stream, indent=2)
            stream.write("\n")


def main():
    run_case(False, False)
    run_case(True, True)


if __name__ == "__main__":
    main()
