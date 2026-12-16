#!/usr/bin/env python3
"""Run headless WSS, storage and real RTU against an isolated local PTY."""
from __future__ import print_function

import base64
import hashlib
import json
import os
import pty
import select
import signal
import socket
import sqlite3
import ssl
import struct
import subprocess
import tempfile
import threading
import time

from project_test_paths import ROOT
from simulator_test_support import simulator_environment


BIN = os.path.join(ROOT, "build", "washd-host-rtu")
UI_BIN = os.path.join(ROOT, "build", "wash-panel-simulator")
CERT = os.path.join(ROOT, "build", "wss-test", "cert.pem")
KEY = os.path.join(ROOT, "build", "wss-test", "key.pem")
OUTPUT = os.path.join(ROOT, "build", "runtime-integration", "result.json")
START = "c5c9a9e2-f453-4568-b611-242d6f281ba4|924b49e6-ab8f-4908-819e-2ab14e4cfa68|click"
RW100 = "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input"
FACTORY_SETUP = "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|c71871f2-da22-45c8-b4b8-367e1e4374e5|click"
MOMENTARY = "0106a886-646d-4638-ba91-074ddb200c88|2412deb5-2c3a-4a34-91c6-30c2bb020af2|click"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def crc(data):
    value = 0xffff
    for byte in bytearray(data):
        value ^= byte
        for unused in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return struct.pack("<H", value)


class RTUPeer(object):
    def __init__(self):
        self.master, self.slave = pty.openpty()
        self.device = os.ttyname(self.slave)
        self.lock = threading.Lock()
        self.frames = []
        self.alarm_active = False
        self.release_reply = "ok"
        self.error = None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.serve)
        self.thread.daemon = True
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return list(self.frames)

    def set_alarm(self, active):
        with self.lock:
            self.alarm_active = active

    def set_release_reply(self, reply):
        with self.lock:
            self.release_reply = reply

    def response(self, frame):
        station, function, address, count = struct.unpack(">BBHH", frame[:6])
        with self.lock:
            self.frames.append((function, address, count, frame.hex()))
            active = self.alarm_active
            release_reply = self.release_reply
        if function == 5 and address == 64 and count == 0:
            if release_reply == "timeout":
                return None
            if release_reply == "rejected":
                return bytes(bytearray([station, function | 0x80, 2]))
        if function in (1, 2):
            return bytes(bytearray([station, function, (count + 7) // 8])) + bytes(bytearray((count + 7) // 8))
        if function in (3, 4):
            values = bytearray()
            for point in range(address, address + count):
                values.extend(struct.pack(">H", 1 if active and point == 261 else 0))
            return bytes(bytearray([station, function, len(values)])) + bytes(values)
        require(function in (5, 6, 16), "unexpected RTU function %d" % function)
        return frame[:6]

    def serve(self):
        pending = b""
        try:
            while not self.done.is_set():
                readable, unused, unused2 = select.select([self.master], [], [], .05)
                if not readable:
                    continue
                pending += os.read(self.master, 4096)
                while len(pending) >= 8:
                    length = 9 + pending[6] if pending[1] == 16 else 8
                    if len(pending) < length:
                        break
                    frame, pending = pending[:length], pending[length:]
                    require(crc(frame[:-2]) == frame[-2:], "bad RTU request CRC")
                    response = self.response(frame)
                    if response is not None:
                        os.write(self.master, response + crc(response))
        except OSError as error:
            if not self.done.is_set():
                self.error = error
        except Exception as error:
            self.error = error

    def wait(self, predicate, description, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.error is not None:
                raise self.error
            if predicate(self.snapshot()):
                return
            time.sleep(.02)
        raise AssertionError("RTU timeout: " + description)

    def close(self):
        self.done.set()
        self.thread.join(1)
        os.close(self.master)
        os.close(self.slave)


class WebSocket(object):
    def __init__(self, port, expected_status=101):
        context = ssl.create_default_context(cafile=CERT)
        sock = socket.create_connection(("127.0.0.1", port), timeout=4)
        self.tls = context.wrap_socket(sock, server_hostname="localhost")
        self.tls.settimeout(4)
        self.pending = b""
        nonce = base64.b64encode(os.urandom(16)).decode("ascii")
        request = ("GET /api/v1/ws HTTP/1.1\r\nHost: localhost\r\n"
                   "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % nonce)
        self.tls.sendall(request.encode("ascii"))
        while b"\r\n\r\n" not in self.pending:
            chunk = self.tls.recv(4096)
            if not chunk:
                raise EOFError("WSS closed during upgrade")
            self.pending += chunk
        header, self.pending = self.pending.split(b"\r\n\r\n", 1)
        self.http_status = int(header.split(b"\r\n", 1)[0].split()[1])
        require(self.http_status == expected_status, "unexpected WSS admission status: %d" % self.http_status)
        if self.http_status != 101:
            self.tls.close()
            return
        self.hello = self.recv()
        require(self.hello.get("type") == "hello", "WSS hello missing")

    def read_exact(self, length):
        while len(self.pending) < length:
            chunk = self.tls.recv(max(4096, length - len(self.pending)))
            if not chunk:
                raise EOFError("WSS closed")
            self.pending += chunk
        result, self.pending = self.pending[:length], self.pending[length:]
        return result

    def recv(self):
        first, second = bytearray(self.read_exact(2))
        length = second & 127
        if length == 126:
            length = struct.unpack(">H", self.read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self.read_exact(8))[0]
        require(first & 15 == 1, "unexpected WSS frame opcode")
        return json.loads(self.read_exact(length).decode("utf-8"))

    @staticmethod
    def frame(message):
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        length = len(body)
        mask = os.urandom(4)
        if length < 126:
            header = bytes(bytearray([0x81, 0x80 | length]))
        elif length <= 65535:
            header = bytes(bytearray([0x81, 0xfe])) + struct.pack(">H", length)
        else:
            header = bytes(bytearray([0x81, 0xff])) + struct.pack(">Q", length)
        return header + mask + bytes(bytearray(body[i] ^ mask[i % 4] for i in range(length)))

    def send(self, message):
        self.tls.sendall(self.frame(message))

    def send_many(self, messages):
        self.tls.sendall(b"".join(self.frame(message) for message in messages))

    def request(self, message):
        self.send(message)
        for unused in range(20):
            reply = self.recv()
            if reply.get("type") == message["type"] and reply.get("request_seq") == message["request_seq"]:
                return reply
        raise AssertionError("WSS reply missing for " + message["type"])

    def login(self, sequence=1):
        reply = self.request({"type": "login", "request_seq": sequence, "password": "45678901"})
        require(reply.get("status") == "ok" and reply.get("level") == 4, "level-4 login failed")

    def close(self):
        self.tls.close()


def password_file(path):
    passwords = ("00123456", "23456789", "34567890", "45678901")
    salt = bytes(bytearray(16))
    with open(path, "w") as stream:
        stream.write("THP1,10000,00000000000000000000000000000000\n")
        for level, password in enumerate(passwords, 1):
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, 10000)
            stream.write("%d,%s\n" % (level, digest.hex()))
    os.chmod(path, 0o600)


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def rss_kb(pid):
    data = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])
    return int(data.strip() or b"0")


def query_until_terminal(client, request, first_seq, timeout=5):
    deadline = time.monotonic() + timeout
    sequence = first_seq
    while time.monotonic() < deadline:
        message = dict(request)
        message["request_seq"] = sequence
        result = client.request(message)
        if result.get("terminal") == 1:
            return result, sequence + 1
        require(result.get("terminal") in (0, None), "operation failed: %r" % result)
        sequence += 1
        time.sleep(.05)
    raise AssertionError("operation did not confirm: %r" % request)


def start_process(peer, directory, port):
    config = os.path.join(directory, "modbus.conf")
    with open(config, "w") as stream:
        stream.write("device=%s\nstation=1\naddress_base=1\nserial_mode=rs232\nrts_mode=none\n"
                     "response_timeout_ms=100\nbyte_timeout_ms=10\nmax_retries=0\n"
                     "poll_fast_ms=100\npoll_alarm_ms=100\npoll_normal_ms=200\n"
                     "poll_slow_ms=500\nstale_after_ms=2000\n" % peer.device)
    passwords = os.path.join(directory, "passwords")
    database = os.path.join(directory, "wash.db")
    operation_log = os.path.join(directory, "operations.jsonl")
    password_file(passwords)
    # Never inherit a caller's configured database or legacy import paths.
    env = simulator_environment()
    env.update(WASH_PASSWORD_HASH_FILE=passwords,
               WASH_DATABASE_FILE=database,
               WASH_OPERATION_LOG_FILE=operation_log,
               WASH_LOCAL_STATE_FILE="", WASH_ALARM_HISTORY_FILE="")
    command = [BIN, "--no-lock", "--modbus-config", config, "--net-enable",
               "--net-cert", CERT, "--net-key", KEY, "--net-addr", "127.0.0.1",
               "--net-port", str(port)]
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, universal_newlines=True)
    lines = []
    ready = threading.Event()

    def read_output():
        for line in process.stdout:
            lines.append(line.rstrip())
            if "washd boot=" in line:
                ready.set()

    reader = threading.Thread(target=read_output)
    reader.daemon = True
    reader.start()
    require(ready.wait(10), "headless RTU startup failed: %r" % lines)
    return process, lines, database, operation_log


def count_start_writes(frames):
    return len([item for item in frames if item[0:3] == (5, 6, 0xff00)])


def run_ui_inputs(peer, directory):
    """Drive generated UI widgets through the real RTU simulator, then inspect SQLite."""
    config = os.path.join(directory, "ui-modbus.conf")
    with open(config, "w") as stream:
        stream.write("device=%s\nstation=1\naddress_base=1\nserial_mode=rs232\nrts_mode=none\n"
                     "response_timeout_ms=100\nbyte_timeout_ms=10\nmax_retries=0\n" % peer.device)
    database = os.path.join(directory, "ui.db")
    log_path = os.path.join(directory, "ui-operations.jsonl")
    environment = simulator_environment()
    environment.update(WASH_DATABASE_FILE=database,
                       WASH_LOCAL_STATE_FILE="", WASH_ALARM_HISTORY_FILE="",
                       WASH_OPERATION_LOG_FILE=log_path)
    cases = (("Home:8", "Home", ["--activate", "Home:8"],
              os.path.join(directory, "ui-home.ppm")),
             ("Factory Setup:2", "Welcome",
              ["--activate", "Welcome:3", "--activate", "Factory Setup:2"],
              os.path.join(directory, "ui-factory.ppm")))
    results = {}
    for name, screen, actions, screenshot in cases:
        before = len(peer.snapshot())
        command = [UI_BIN, "--modbus-config", config, "--serial", peer.device, "--rs232",
                   "--no-touch", "--screen", screen, "--access-level", "4", "--language", "zh"]
        command += actions + ["--report-ui-state", "--screenshot", screenshot,
                              "--screenshot-delay-ms", "500"]
        run = subprocess.run(command, cwd=ROOT, env=environment, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, timeout=12)
        require(run.returncode == 0, "UI %s failed: %s" % (name, run.stdout[-3000:]))
        require(peer.error is None, "UI %s RTU peer failed: %r" % (name, peer.error))
        frames = peer.snapshot()[before:]
        writes = [list(frame) for frame in frames if frame[0] in (5, 6, 16)]
        if name == "Home:8":
            require(writes == [[5, 6, 0xff00, "01050006ff006c3b"]],
                    "UI Home:8 sent unexpected RTU writes: %r" % writes)
        else:
            require(writes == [], "UI Factory Setup save unexpectedly wrote RTU: %r" % writes)
        results[name] = {"rtu_writes": writes, "exit": run.returncode,
                         "state": [line for line in run.stdout.splitlines()
                                   if line.startswith("UI request state:")]}
    with sqlite3.connect(database) as db:
        saved = db.execute("SELECT value FROM settings WHERE address=101").fetchone()
    require(saved == (1,), "UI Factory Setup did not commit RW101=1: %r" % (saved,))
    results["Factory Setup:2"]["saved_rw101"] = saved[0]
    return results


def run_recovery(peer, port):
    client = WebSocket(port)
    sequence = [1]
    evidence = []

    def request(kind, **fields):
        sequence[0] += 1
        fields.update(type=kind, request_seq=sequence[0])
        return client.request(fields)

    def await_control(status):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            reply = request("control_acquire")
            if reply.get("status") == status:
                return reply
            time.sleep(.025)
        raise AssertionError("control did not become %s: %r" % (status, reply))

    def edges_since(start):
        return [frame for frame in peer.snapshot()[start:] if frame[0] == 5 and frame[1] == 64]

    try:
        client.login()
        for failure in ("rejected", "timeout"):
            await_control("ok")
            start = len(peer.snapshot())
            press = request("press", operation_id=MOMENTARY)
            require(press.get("status") == "ok", "recovery press rejected: %r" % press)
            require(isinstance(press.get("press_token"), str) and press["press_token"].isdigit(),
                    "press_token is a decimal string")
            peer.wait(lambda frames: len(edges_since(start)) == 1, "recovery ON")
            peer.set_release_reply(failure)
            release = request("release", press_token=press["press_token"])
            require(release.get("status") == "ok", "initial release not accepted")
            require(request("control_release").get("status") == "ok", "start existing release cleanup")
            await_control("fault")
            blocked = request("submit", operation_id=START)
            require(blocked.get("status") != "ok", "fault allowed an ordinary command")
            before_retry = len(edges_since(start))
            require(before_retry == 2, "failure automatically resent release")
            retry = request("control_recover")
            require(retry.get("status") == "ok", "manual retry not accepted: %r" % retry)
            # Same network sequence is never permitted to execute recovery again.
            duplicate = client.request({"type": "control_recover", "request_seq": sequence[0]})
            require(duplicate.get("reason") == "stale_request", "duplicate recovery was executed")
            await_control("fault")
            require(len(edges_since(start)) == 3, "retry must send only one OFF")
            peer.set_release_reply("ok")
            require(request("control_recover").get("status") == "ok", "retry after repair failed")
            await_control("ok")
            old = request("query", ref=release["ref"])
            require(old.get("terminal") in (-1, -2), "recovery rewrote the old failed result")
            frames = edges_since(start)
            require([frame[2] for frame in frames] == [65280, 0, 0, 0],
                    "recovery must never repeat ON: %r" % frames)
            require(request("control_release").get("status") == "ok", "end recovered control")
            evidence.append({"failure": failure, "writes": frames, "old_terminal": old["terminal"]})
        print("WSS recovery over real RTU: failure stays locked; manual OFF retries restore control without replaying ON")
        return evidence
    finally:
        peer.set_release_reply("ok")
        client.close()


def main():
    require(os.path.isfile(BIN), "missing headless RTU binary")
    require(os.path.isfile(UI_BIN), "missing real RTU UI simulator")
    peer = RTUPeer()
    process = None
    client = None
    recovered = None
    with tempfile.TemporaryDirectory(prefix="wash-runtime-integration-") as directory:
        try:
            port = free_port()
            process, lines, database, operation_log = start_process(peer, directory, port)
            peer.wait(lambda frames: any(frame[0] in (1, 3) for frame in frames), "initial serial poll")
            client = WebSocket(port)
            boot = client.hello["boot_id"]
            old_connection = client.hello["connection_id"]
            client.login()
            grant = client.request({"type": "control_acquire", "request_seq": 2})
            require(grant.get("status") == "ok", "remote control not granted: %r" % grant)
            client.send({"type": "submit", "request_seq": 3, "operation_id": START})
            peer.wait(lambda frames: count_start_writes(frames) >= 1, "first START RTU frame")
            client.close()  # Deliberately discard the accepted operation's ref.
            client = None

            recovered = WebSocket(port)
            recovered.login()
            old_query = {"type": "query_request", "boot_id": boot,
                         "connection_id": old_connection, "target_seq": 3}
            first_result, next_seq = query_until_terminal(recovered, old_query, 2)
            require(first_result.get("ref") and first_result.get("steps_confirmed") == 1,
                    "reconnected query lost the original write: %r" % first_result)
            time.sleep(.25)
            require(count_start_writes(peer.snapshot()) == 1,
                    "reconnected query or lost reply repeated the START write")

            grant = recovered.request({"type": "control_acquire", "request_seq": next_seq})
            require(grant.get("status") == "ok", "reconnected control not granted: %r" % grant)
            next_seq += 1

            # Invalid strings must not execute a valid prefix on the real RTU path.
            writes_before = [frame for frame in peer.snapshot() if frame[0] in (5, 6, 16)]
            for fields in ({"type": "submit\0suffix", "operation_id": START},
                           {"type": "submit", "operation_id": START + "\0suffix"},
                           {"type\0suffix": "submit", "operation_id": START}):
                rejected_seq = next_seq
                fields["request_seq"] = rejected_seq
                recovered.send(fields)
                result = recovered.recv()
                while result.get("type") in ("status_changed", "alarms_changed", "points"):
                    result = recovered.recv()
                require(result.get("type") == "error" and result.get("request_seq") == 0 and
                        result.get("reason") == "bad_json", "escaped NUL was not rejected: %r" % result)
                next_seq += 1
                result = recovered.request({"type": "query_request", "request_seq": next_seq,
                    "boot_id": boot, "connection_id": recovered.hello["connection_id"],
                    "target_seq": rejected_seq})
                require(result.get("reason") == "result_unavailable" and not result.get("ref"),
                        "rejected request entered the operation registry")
                next_seq += 1
            time.sleep(.25)
            require([frame for frame in peer.snapshot() if frame[0] in (5, 6, 16)] == writes_before,
                    "malformed requests wrote to the simulated device")
            saved = recovered.request({"type": "submit", "request_seq": next_seq,
                                       "operation_id": RW100, "value": 3})
            require(saved.get("status") == "ok" and saved.get("ref"), "remote save rejected: %r" % saved)
            next_seq += 1
            save_result, next_seq = query_until_terminal(recovered,
                {"type": "query", "ref": saved["ref"]}, next_seq)
            require(save_result.get("steps_confirmed") == 1, "save result unconfirmed")
            with sqlite3.connect(database) as db:
                stored = db.execute("SELECT value FROM settings WHERE address=100").fetchone()
            require(stored == (3,), "remote save did not commit RW100")

            next_seq += 1
            factory = recovered.request({"type": "submit", "request_seq": next_seq,
                                         "operation_id": FACTORY_SETUP})
            require(factory.get("status") == "ok" and factory.get("ref"),
                    "factory setup save rejected: %r" % factory)
            next_seq += 1
            factory_result, next_seq = query_until_terminal(recovered,
                {"type": "query", "ref": factory["ref"]}, next_seq)
            require(factory_result.get("steps_confirmed") >= 1,
                    "factory setup save result unconfirmed")
            with sqlite3.connect(database) as db:
                factory_value = db.execute("SELECT value FROM settings WHERE address=101").fetchone()
            require(factory_value == (1,), "factory setup did not commit RW101")

            baseline_rss = rss_kb(process.pid)
            # Another viewer is refused at connection time, so it cannot queue
            # device requests or affect the existing controller.
            for unused in range(24):
                visitor = WebSocket(port, expected_status=409)
                visitor.close()
            started = time.monotonic()
            next_seq += 1
            second = recovered.request({"type": "submit", "request_seq": next_seq,
                                        "operation_id": START})
            require(second.get("status") == "ok", "refused connections disturbed the controller")
            peer.wait(lambda frames: count_start_writes(frames) >= 2, "START after refused connections")
            responsiveness_ms = int((time.monotonic() - started) * 1000)
            require(responsiveness_ms < 4000, "refused connections delayed the controller")
            next_seq += 1
            second_result, next_seq = query_until_terminal(recovered,
                {"type": "query", "ref": second["ref"]}, next_seq)
            require(second_result.get("steps_confirmed") == 1, "RTU write after refused connections failed")
            time.sleep(.2)
            end_rss = rss_kb(process.pid)
            growth_kb = end_rss - baseline_rss
            require(growth_kb < 12288, "locked control/reconnect memory grew %d KiB" % growth_kb)

            peer.set_alarm(True)
            alarm = None
            deadline = time.monotonic() + 9
            while time.monotonic() < deadline:
                next_seq += 1
                alarm = recovered.request({"type": "alarms", "request_seq": next_seq, "page": 0})
                if alarm.get("alarms", [None, None])[1].get("state") == "active":
                    break
                time.sleep(.2)
            require(alarm and alarm["alarms"][1]["state"] == "active",
                    "headless RTU alarm did not become active")
            active = 0
            persisted_deadline = time.monotonic() + 4
            while time.monotonic() < persisted_deadline:
                with sqlite3.connect(database) as db:
                    active = db.execute("SELECT count(*) FROM alarms WHERE alarm_index=1 AND active=1").fetchone()[0]
                if active:
                    break
                time.sleep(.05)
            require(active >= 1, "headless alarm was not persisted")
            require(any(frame[0] == 3 and frame[1] <= 261 < frame[1] + frame[2]
                        for frame in peer.snapshot()), "alarm register was not polled over RTU")

            recovered.close()
            recovered = None
            recovery_evidence = run_recovery(peer, port)
            process.send_signal(signal.SIGTERM)
            require(process.wait(timeout=8) == 0, "headless shutdown failed: %r" % lines[-12:])
            require(os.path.isfile(operation_log), "headless operation log missing")
            frames = peer.snapshot()
            remote_writes = [list(frame) for frame in frames if frame[0] in (5, 6, 16)]
            peer.set_alarm(False)
            ui = run_ui_inputs(peer, directory)
            require(ui["Home:8"]["rtu_writes"] == remote_writes[:1],
                    "UI and WSS START RTU frames differ")
            require(ui["Factory Setup:2"]["saved_rw101"] == factory_value[0],
                    "UI and WSS Factory Setup saves differ")
            evidence = {
                "entry": "real simulator UI and WSS headless, both via libmodbus RTU to one test PTY peer",
                "operation_id": START,
                "expected_ui_point": "MB_COIL_7",
                "ui": ui,
                "remote_rtu_writes": remote_writes,
                "ui_wss_start_frame_identical": True,
                "ui_wss_factory_rw101_identical": True,
                "first_request_ref_recovered": first_result["ref"],
                "first_request_write_count": 1,
                "save_operation_id": RW100,
                "saved_rw100": stored[0],
                "factory_setup_operation_id": FACTORY_SETUP,
                "saved_rw101": factory_value[0],
                "alarm_4X262": alarm["alarms"][1]["state"],
                "second_connections_refused": 24,
                "existing_connection_command_ms": responsiveness_ms,
                "headless_remote_reconnect_rss_before_kb": baseline_rss,
                "headless_remote_reconnect_rss_after_kb": end_rss,
                "headless_remote_reconnect_rss_delta_kb": growth_kb,
                "shutdown_exit": process.returncode,
                "manual_recovery": recovery_evidence,
            }
            os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
            with open(OUTPUT, "w") as stream:
                json.dump(evidence, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.write("\n")
            print("real UI/WSS RTU parity and headless save/alarm/disconnect/single-connection integration passed")
            print("evidence: " + OUTPUT)
        finally:
            for conn in (client, recovered):
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            peer.close()


if __name__ == "__main__":
    main()
