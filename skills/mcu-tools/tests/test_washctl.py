#!/usr/bin/env python3
"""Exercise the compiled CLI against WSS + real RTU on test-owned PTYs.

All certificates, credentials, databases and logs are disposable fixtures.
Python 3.5 compatible; no device, existing HMI service or user data is touched.
"""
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
import sys
import tempfile
import termios
import threading
import time

import test_runtime_integration as live
from project_test_paths import ROOT


BIN = os.path.join(ROOT, "build", "washctl-host")
OUTPUT = os.path.join(ROOT, "build", "washctl-test")
PARAMETER = "0725834a-42aa-4eff-8902-05641955b448|6789d3cf-39be-4a63-a6b5-b3ec62dfc363|input"
PROTECTED = "c962b84d-996b-4221-a758-3dd16c62db57|67884931-b1ae-4567-acc2-36d35271898b|input"
NAVIGATION = "c5c9a9e2-f453-4568-b611-242d6f281ba4|edec0ddf-47fc-4880-9913-5c48c094c0f9|click"
require = live.require


class Peer(live.RTUPeer):
    def __init__(self):
        self.write_reply = "ok"
        self.read_blocked_until = {}
        self.read_values = {257: 9}
        self.changing_alarm = False
        self.write_times = []
        super(Peer, self).__init__()

    def response(self, frame):
        if frame[1] in (5, 6, 16):
            with self.lock:
                self.write_times.append((time.monotonic(), struct.unpack(">BHH", frame[1:6])))
        reply = super(Peer, self).response(frame)
        if frame[1] == 3:
            address, count = struct.unpack(">HH", frame[2:6])
            with self.lock:
                for point in range(address, address + count):
                    if time.monotonic() < self.read_blocked_until.get(point, 0):
                        return None
                reply = bytearray(reply)
                for point in range(address, address + count):
                    value = self.read_values.get(point)
                    if point == 261 and self.changing_alarm:
                        value = len(self.frames) % 2
                    if value is not None:
                        offset = 3 + 2 * (point - address)
                        reply[offset:offset + 2] = struct.pack(">H", value)
                reply = bytes(reply)
        if frame[1] == 6:
            if self.write_reply == "timeout":
                return None
            if self.write_reply == "rejected":
                return bytes(bytearray([frame[0], 0x86, 3]))
            if self.write_reply == "delayed":
                time.sleep(.07)
        return reply


class Session(object):
    def __init__(self, port, logged_in=True):
        self.ws = live.WebSocket(port)
        self.seq = 0
        if logged_in:
            # These request/reply observers do not consume public notifications.
            # Public-event behavior is exercised by test_remote_read instead.
            require(self.request("login", password="45678901", public_events=False)["status"] == "ok", "fixture login")

    def request(self, kind, **fields):
        self.seq += 1
        fields.update(type=kind, request_seq=self.seq)
        return self.ws.request(fields)

    def close(self):
        self.ws.close()


class Fixture(object):
    def __init__(self, directory):
        self.directory = directory
        self.port = live.free_port()
        self.peer = Peer()
        self.process = None
        self.results = []
        self.cert = os.path.join(directory, "cert.pem")
        self.key = os.path.join(directory, "key.pem")
        config = os.path.join(directory, "certificate.conf")
        with open(config, "w") as stream:
            stream.write("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                         "[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n"
                         "basicConstraints=critical,CA:TRUE\nkeyUsage=digitalSignature,keyEncipherment,keyCertSign\n"
                         "extendedKeyUsage=serverAuth\n")
        with open(os.path.join(directory, "certificate.log"), "w") as log:
            subprocess.check_call(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                                   "-days", "1", "-config", config, "-keyout", self.key,
                                   "-out", self.cert], stdout=log, stderr=log)
        os.chmod(self.key, 0o600)
        live.CERT, live.KEY = self.cert, self.key
        self.process, self.lines, self.database, self.operation_log = live.start_process(
            self.peer, directory, self.port)

    def args(self, command, port=None, json_output=True):
        return [BIN, "--host", "localhost", "--port", str(port or self.port), "--ca", self.cert,
                "--password-stdin"] + ([] if json_output else ["--text"]) + command

    def run(self, command, expected=0, password="45678901", port=None, json_output=True, new_password=None):
        started = time.monotonic()
        input_text = password + "\n" + (new_password + "\n" if new_password is not None else "")
        run = subprocess.run(self.args(command, port, json_output), input=input_text,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, timeout=25)
        require(run.returncode == expected, "CLI exit %d != %d for %r: %s\n%s" %
                (run.returncode, expected, command, run.stdout, run.stderr))
        require("mbedtls_ssl_conf_alpn_protocols absent" not in run.stderr,
                "CLI emitted an unexpected ALPN warning: " + run.stderr)
        require(password not in run.stdout + run.stderr, "password leaked to output")
        if new_password and len(new_password) >= 4:
            require(new_password not in run.stdout + run.stderr, "new password leaked to output")
        if not json_output:
            return run.stdout
        data = json.loads(run.stdout)
        require(len(run.stdout.splitlines()) == 1, "JSON stdout contains extra lines")
        require(data["exit_code"] == expected, "JSON disagrees with process exit")
        self.results.append({"command": command, "exit": run.returncode,
                             "elapsed_ms": int((time.monotonic() - started) * 1000), "result": data})
        return data

    def writes(self, marker=0):
        return [row for row in self.peer.snapshot()[marker:] if row[0] in (5, 6, 16)]

    def mark(self):
        return len(self.peer.snapshot())

    def use_ui(self):
        """Swap only this fixture's runtime; keep its private PTY and data."""
        self.process.terminate()
        require(self.process.wait(timeout=10) == 0, "headless fixture did not exit")
        self.ui_log = open(os.path.join(self.directory, "ui-runtime.log"), "w+")
        environment = live.simulator_environment()
        environment.update(WASH_PASSWORD_HASH_FILE=os.path.join(self.directory, "passwords"),
                           WASH_DATABASE_FILE=self.database,
                           WASH_OPERATION_LOG_FILE=self.operation_log)
        command = [live.UI_BIN, "--no-touch", "--modbus-config", os.path.join(self.directory, "modbus.conf"),
                   "--serial", self.peer.device, "--rs232", "--net-enable", "--net-addr", "127.0.0.1",
                   "--net-port", str(self.port), "--net-cert", self.cert, "--net-key", self.key]
        self.process = subprocess.Popen(command, cwd=ROOT, env=environment,
                                        stdout=self.ui_log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                session = Session(self.port)
                session.close()
                return
            except (OSError, EOFError):
                time.sleep(.05)
        self.ui_log.seek(0)
        raise AssertionError("UI runtime did not start: " + self.ui_log.read())

    def close(self):
        if self.process is not None:
            self.process.terminate()
            code = self.process.wait(timeout=10)
            with open(os.path.join(self.directory, "runtime.log"), "w") as stream:
                stream.write("\n".join(self.lines) + "\n")
            require(code == 0, "fixture runtime exit %r: %r" % (code, self.lines[-10:]))
        self.peer.close()
        if hasattr(self, "ui_log"):
            self.ui_log.close()
        require(self.peer.error is None, "RTU fixture error: %r" % self.peer.error)


class DropProxy(object):
    """Discard exactly one real accepted reply, retaining the real hello IDs.

    Reconnecting CLI requests use the real runtime's query registry. This proxy
    cannot invent a successful business result or an RTU write.
    """
    def __init__(self, fixture, drop_type, silent=False, expected_status="ok"):
        self.fixture, self.drop_type = fixture, drop_type
        self.silent = silent
        self.expected_status = expected_status
        self.dropped = False
        self.messages = []
        self.done = threading.Event()
        self.errors = []
        self.sessions = []
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.socket.listen(4)
        self.socket.settimeout(.1)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if hasattr(ssl, "PROTOCOL_TLS_SERVER") else ssl.PROTOCOL_TLS)
        self.context.load_cert_chain(fixture.cert, fixture.key)
        self.thread = threading.Thread(target=self.serve)
        self.thread.daemon = True
        self.thread.start()

    @staticmethod
    def exact(stream, size):
        data = b""
        while len(data) < size:
            chunk = stream.recv(size - len(data))
            if not chunk:
                raise EOFError()
            data += chunk
        return data

    @classmethod
    def read(cls, stream):
        first, second = bytearray(cls.exact(stream, 2))
        if first & 15 == 8:
            raise EOFError()
        require(first & 15 == 1 and first & 128 and second & 128, "unexpected client frame")
        size = second & 127
        if size == 126:
            size = struct.unpack(">H", cls.exact(stream, 2))[0]
        elif size == 127:
            size = struct.unpack(">Q", cls.exact(stream, 8))[0]
        require(size <= 16384, "unbounded client message")
        mask = cls.exact(stream, 4)
        payload = cls.exact(stream, size)
        return json.loads(bytes(bytearray(payload[i] ^ mask[i % 4] for i in range(size))).decode("utf-8"))

    @staticmethod
    def send(stream, message):
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
        header = bytes(bytearray([0x81, len(payload)])) if len(payload) < 126 else b"\x81\x7e" + struct.pack(">H", len(payload))
        stream.sendall(header + payload)

    def handle(self, raw):
        upstream = None
        stream = None
        try:
            raw.settimeout(8)
            stream = self.context.wrap_socket(raw, server_side=True)
            header = b""
            while not header.endswith(b"\r\n\r\n"):
                header += self.exact(stream, 1)
                require(len(header) < 8192, "oversized handshake")
            nonce = next(line.split(b":", 1)[1].strip() for line in header.split(b"\r\n")
                         if line.lower().startswith(b"sec-websocket-key:"))
            accept = base64.b64encode(hashlib.sha1(nonce + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            stream.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                           b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            upstream = live.WebSocket(self.fixture.port)
            self.send(stream, upstream.hello)
            self.relay(stream, upstream)
        except (EOFError, OSError):
            pass
        except Exception as error:
            self.errors.append(repr(error))
        finally:
            if upstream:
                upstream.close()
            if stream:
                stream.close()
            raw.close()

    def relay(self, stream, upstream):
        while not self.done.is_set():
            message = self.read(stream)
            self.messages.append(message["type"])
            reply = upstream.request(message)
            if message["type"] == self.drop_type and not self.dropped:
                self.dropped = True
                require(reply["status"] == self.expected_status, "proxy discarded an unexpected outcome")
                if self.silent:
                    # Keep TLS open without returning the reply, until the
                    # CLI's own timeout closes the original connection.
                    while not self.done.is_set():
                        self.read(stream)
                return
            self.send(stream, reply)

    def serve(self):
        while not self.done.is_set():
            try:
                raw, unused = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            session = threading.Thread(target=self.handle, args=(raw,))
            session.daemon = True
            self.sessions.append(session)
            session.start()

    def close(self):
        self.done.set()
        self.socket.close()
        self.thread.join(2)
        for session in self.sessions:
            session.join(2)
        require(not self.errors, "proxy failed: %r" % self.errors)


class SlowLinkProxy(object):
    def __init__(self, port, rate=1024, latency=.15):
        self.upstream_port, self.rate, self.latency = port, rate, latency
        self.done = threading.Event()
        self.errors, self.sessions = [], []
        self.received, self.forwarded = 0, 0
        self.socket = socket.socket()
        self.socket.bind(('127.0.0.1', 0))
        self.port = self.socket.getsockname()[1]
        self.socket.listen(4)
        self.socket.settimeout(.1)
        self.thread = threading.Thread(target=self.serve)
        self.thread.daemon = True
        self.thread.start()

    def handle(self, client):
        server = None
        try:
            server = socket.create_connection(('127.0.0.1', self.upstream_port), 5)
            sockets = [client, server]
            outgoing = {client: b'', server: b''}
            for sock in sockets:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setblocking(False)
            pending = []
            credit, updated = 0., time.monotonic()
            while not self.done.is_set():
                now = time.monotonic()
                credit = min(128., credit+(now-updated)*self.rate)
                updated = now
                while pending and pending[0][0] <= now:
                    outgoing[server] += pending.pop(0)[1]
                readable, writable, unused = select.select(sockets,
                    [s for s in sockets if outgoing[s] and (s is server or credit >= 1)], [], .01)
                for sock in readable:
                    data = sock.recv(16384)
                    if not data:
                        return
                    target = server if sock is client else client
                    if sock is client:
                        pending.append((time.monotonic()+self.latency, data))
                    else:
                        outgoing[target] += data
                    if sock is server:
                        self.received += len(data)
                    if len(outgoing[target]) > 1024*1024:
                        raise AssertionError('slow-link queue overflow')
                for sock in writable:
                    limit = min(len(outgoing[sock]), int(credit)) if sock is client else len(outgoing[sock])
                    count = sock.send(outgoing[sock][:limit])
                    outgoing[sock] = outgoing[sock][count:]
                    if sock is client:
                        credit -= count
                        self.forwarded += count
        except OSError:
            pass
        except Exception as error:
            self.errors.append(repr(error))
        finally:
            client.close()
            if server is not None:
                server.close()

    def serve(self):
        while not self.done.is_set():
            try:
                client, unused = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            thread = threading.Thread(target=self.handle, args=(client,))
            thread.daemon = True
            self.sessions.append(thread)
            thread.start()

    def close(self):
        self.done.set()
        self.socket.close()
        self.thread.join(2)
        for thread in self.sessions:
            thread.join(2)
        if self.errors:
            raise AssertionError('slow-link proxy failed: '+repr(self.errors))


class ReplyDelayProxy(DropProxy):
    """Delay one real reply while continuing to relay client traffic.

    No heartbeat or control response is invented. Subsequent replies stay in
    order behind it, as with a congested server-to-client connection.
    """
    def __init__(self, fixture, delayed_type="control_acquire", delay=3.8):
        self.delay = delay
        self.reply_ready = threading.Event()
        self.delivered = False
        self.before_ack_messages = []
        self.heartbeat_statuses = []
        self.delay_elapsed = 0
        super(ReplyDelayProxy, self).__init__(fixture, delayed_type)

    @staticmethod
    def take_frames(buffer, masked):
        frames = []
        while len(buffer) >= 2:
            first, second = bytearray(buffer[:2])
            if first & 15 == 8:
                raise EOFError()
            require(first & 128 and first & 15 == 1 and bool(second & 128) == masked,
                    "unexpected delayed-proxy frame")
            length, offset = second & 127, 2
            if length == 126:
                if len(buffer) < 4: break
                length, offset = struct.unpack(">H", buffer[2:4])[0], 4
            elif length == 127:
                if len(buffer) < 10: break
                length, offset = struct.unpack(">Q", buffer[2:10])[0], 10
            require(length <= 16384, "unbounded delayed-proxy message")
            end = offset + (4 if masked else 0) + length
            if len(buffer) < end: break
            wire, buffer = buffer[:end], buffer[end:]
            payload = wire[offset + (4 if masked else 0):]
            if masked:
                mask = wire[offset:offset + 4]
                payload = bytes(bytearray(payload[i] ^ mask[i % 4] for i in range(length)))
            frames.append((json.loads(payload.decode("utf-8")), wire))
        return buffer, frames

    def relay(self, stream, upstream):
        # Read and write both directions independently. Waiting synchronously
        # for an upstream reply would also delay client heartbeats on real Wi-Fi.
        server = upstream.tls
        sockets = [stream, server]
        buffers = {stream: b"", server: upstream.pending}
        outgoing = {stream: b"", server: b""}
        upstream.pending = b""
        for sock in sockets: sock.setblocking(False)
        pending = []
        delayed_at = None
        while not self.done.is_set():
            if pending and time.monotonic() - delayed_at >= self.delay:
                self.before_ack_messages = list(self.messages)
                self.delay_elapsed = time.monotonic() - delayed_at
                outgoing[stream] += b"".join(pending)
                pending = []
                self.delivered = True
            readable, writable, unused = select.select(
                sockets, [sock for sock in sockets if outgoing[sock]], [], .02)
            for sock in sockets:
                if sock in readable or sock.pending():
                    try:
                        data = sock.recv(65536)
                        if not data: raise EOFError()
                        buffers[sock] += data
                    except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                        pass
                buffers[sock], frames = self.take_frames(buffers[sock], sock is stream)
                for message, wire in frames:
                    if sock is stream:
                        self.messages.append(message["type"])
                        outgoing[server] += wire
                    elif message.get("type") == self.drop_type and message.get("status") == "ok" and delayed_at is None:
                        delayed_at = time.monotonic()
                        pending.append(wire)
                        self.reply_ready.set()
                    elif pending:
                        pending.append(wire)
                        if message.get("type") == "heartbeat":
                            self.heartbeat_statuses.append(message.get("status"))
                    else:
                        outgoing[stream] += wire
                require(len(outgoing[sock]) + len(buffers[sock]) <= 1024 * 1024, "proxy queue overflow")
            for sock in writable:
                try:
                    count = sock.send(outgoing[sock])
                    outgoing[sock] = outgoing[sock][count:]
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                    pass


def check_delayed_acquire(run):
    for command, kind, writes in (
            (["submit", PARAMETER, "--value", "8"], "submit", [(6, 57, 8)]),
            (["hold", live.MOMENTARY, "--duration-ms", "600"], "press",
             [(5, 64, 0xff00), (5, 64, 0)])):
        proxy = ReplyDelayProxy(run)
        marker = run.mark()
        try:
            result = run.run(command, port=proxy.port)
            require(proxy.delivered and proxy.delay_elapsed > 3, "acquisition was not delayed past heartbeat expiry")
            require(proxy.heartbeat_statuses and all(value == "ok" for value in proxy.heartbeat_statuses),
                    "waiting client failed to keep the granted control alive")
            require(not any(value in proxy.before_ack_messages for value in ("submit", "press", "release")),
                    "client acted before receiving control confirmation")
            require(proxy.messages.count("control_acquire") == 1 and proxy.messages.count(kind) == 1,
                    "delayed confirmation replayed control or action")
            require([row[:3] for row in run.writes(marker)] == writes, "delayed control produced wrong/duplicate RTU writes")
            require(result["accepted"] and result["data"]["terminal"] == 1 and
                    result["cleanup"]["state"] == "confirmed" and not result.get("reconnected"),
                    "delayed confirmation did not finish on its original connection")
            run.results.append({"acquire_delay_ms": int(proxy.delay_elapsed * 1000),
                                "before_ack_messages": proxy.before_ack_messages,
                                "heartbeat_statuses": proxy.heartbeat_statuses})
        finally:
            proxy.close()



def check_hold_deadline(run):
    proxy = ReplyDelayProxy(run, delayed_type="query", delay=1.2)
    marker = run.mark()
    try:
        result = run.run(["hold", live.MOMENTARY, "--duration-ms", "600"], port=proxy.port)
        require(proxy.delivered and proxy.delay_elapsed >= 1.2, "hold result was not delayed beyond its duration")
        require(result["data"]["terminal"] == 1 and result["release"]["terminal"] == 1 and
                result["cleanup"]["state"] == "confirmed" and not result.get("reconnected"),
                "normal hold deadline was confused with a lost or interrupted hold")
        require([row[:3] for row in run.writes(marker)] == [(5, 64, 0xff00), (5, 64, 0)],
                "late read confirmation duplicated or lost an ON/OFF")
        require(proxy.messages.count("press") == 1 and proxy.messages.count("release") == 1,
                "late read confirmation replayed a write")
        run.results.append({"hold_result_delay_ms": int(proxy.delay_elapsed * 1000),
                            "result": result, "proxy_messages": proxy.messages})
    finally:
        proxy.close()


def check_press_deadline(run):
    for delayed in (False, True):
        proxy = ReplyDelayProxy(run, delayed_type="press", delay=1.8) if delayed else None
        marker = len(run.peer.write_times)
        try:
            result = run.run(["hold", live.MOMENTARY, "--duration-ms", "600"],
                             expected=5 if delayed else 0, port=proxy.port if proxy else None)
            with run.peer.lock:
                writes = list(run.peer.write_times[marker:])
            require([row[1] for row in writes] == [(5, 64, 0xff00), (5, 64, 0)], "press delay duplicated/lost an edge")
            elapsed = (writes[1][0] - writes[0][0]) * 1000
            require(350 <= elapsed < 1000, "600 ms hold exceeded its end deadline: %.1f ms" % elapsed)
            require(result["cleanup"]["state"] == "confirmed", "press deadline cleanup unconfirmed")
            if proxy:
                require(proxy.reply_ready.is_set() and not proxy.delivered, "press reply was not withheld")
                require(result["reason"] == "hold_ack_timeout" and result.get("reconnected"), "late press reported success")
                require(proxy.messages.count("press") == 1 and proxy.messages.count("control_acquire") == 1,
                        "late press reacquired or replayed control")
                require("release" not in proxy.messages, "release invented without a press token")
            run.results.append({"press_reply_delayed": delayed, "requested_ms": 600, "on_to_off_ms": elapsed})
        finally:
            if proxy:
                proxy.close()

def check_acquire_denied(run):
    owner = Session(run.port)
    marker = run.mark()
    try:
        require(owner.request("control_acquire")["status"] == "ok", "fixture control owner")
        result = run.run(["submit", PARAMETER, "--value", "8"], expected=4)
        require(result["reason"] == "device_busy", "second connection bypassed admission")
        status = owner.request("status")
        require(status["control_state"] == "remote" and
                status["control_connection"] == owner.ws.hello["connection_id"], "rejected client disturbed the owner")
        require(not run.writes(marker), "rejected acquisition wrote to the controller")
        require(owner.request("control_release")["status"] == "ok", "fixture owner release")
    finally:
        owner.close()


def check_acquire_cancel(run, timeout_ms=1500):
    for interrupted in (False, True):
        proxy = ReplyDelayProxy(run, delay=7)
        marker = run.mark()
        process = subprocess.Popen(run.args(["--timeout-ms", str(timeout_ms), "submit", PARAMETER, "--value", "8"], proxy.port),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   universal_newlines=True)
        try:
            process.stdin.write("45678901\n")
            process.stdin.flush()
            require(proxy.reply_ready.wait(timeout_ms / 1000 + 3), "acquisition did not reach the real runtime")
            if interrupted:
                process.send_signal(signal.SIGINT)
            stdout, stderr = process.communicate(timeout=10)
            result = json.loads(stdout)
            require(process.returncode == (130 if interrupted else 6), "pending acquisition exit: " + stdout + stderr)
            require(not proxy.delivered and not run.writes(marker), "unconfirmed acquisition actuated a controller")
            require(proxy.messages.count("control_acquire") == 1, "pending acquisition was retried")
            observer = Session(run.port)
            try:
                deadline = time.monotonic() + 2
                while observer.request("status")["control_state"] != "available":
                    require(time.monotonic() < deadline, "cancelled acquisition retained control")
                    time.sleep(.02)
            finally:
                observer.close()
            run.results.append({"acquire_cancel": "signal" if interrupted else "timeout", "result": result})
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)
            proxy.close()


def check_slow_link(run):
    # The real TLS stream is rate-limited without decoding, dropping or
    # reordering frames. The uplink delay lets the initial alarm snapshot enter
    # TCP before the control request, just as in the observed Wi-Fi failure.
    pause = "c5c9a9e2-f453-4568-b611-242d6f281ba4|b2cc288f-0144-40f0-abef-f69714aadd37|click"
    proxy = SlowLinkProxy(run.port)
    marker = run.mark()
    try:
        result = run.run(["--timeout-ms", "6000", "submit", pause], port=proxy.port)
        require(result["accepted"] and result["data"]["terminal"] == 1 and
                result["cleanup"]["state"] == "confirmed" and not result.get("reconnected"),
                "slow link did not complete the pause on its original connection")
        queried = run.run(["--timeout-ms", "6000", "result", result["data"]["ref"]], port=proxy.port)
        require(queried["data"]["terminal"] == 1, "slow result query lost the receipt")
        require([row[:3] for row in run.writes(marker)] == [(5, 7, 0xff00)],
                "slow link lost or repeated the pause write")
        run.results.append({"slow_link_bytes_per_second": proxy.rate,
                            "uplink_latency_ms": int(proxy.latency * 1000),
                            "server_bytes": proxy.received, "delivered_bytes": proxy.forwarded})
    finally:
        proxy.close()


def check_point_reads(run):
    marker = run.mark()
    # No other WSS client subscribes first. The normal point has no value yet,
    # while the alarm point can already be valid from background collection.
    with run.peer.lock:
        run.peer.read_blocked_until[257] = time.monotonic() + 1.2
    cold = run.run(["status", "--points", "199,201"])
    require({p["id"]: p["value"] for p in cold["points"]["points"]} == {199: 9, 201: 0},
            "first point query did not wait for actual RTU values")
    require(all(p["quality"] == 2 for p in cold["points"]["points"]), "first query returned invalid points")
    require(cold["data"]["control_state"] == "available", "point query acquired control")

    with run.peer.lock:
        run.peer.read_blocked_until[256] = float("inf")
        run.peer.changing_alarm = True
    try:
        partial = run.run(["status", "--points", "198,201", "--timeout-ms", "1200"], expected=5)
        require(partial["reason"] == "points_timeout" and partial["outcome"] == "unconfirmed",
                "missing point was reported as success")
        points = {p["id"]: p for p in partial["points"]["points"]}
        require(points[198]["quality"] != 2 and points[201]["quality"] == 2,
                "timeout did not retain partial readings")
        require(1200 <= run.results[-1]["elapsed_ms"] < 3500, "point updates reset the timeout")
        text = run.run(["status", "--points", "198", "--timeout-ms", "800"], expected=5, json_output=False)
        require("等待有效读数超时" in text and "查询完成" not in text, "human timeout is unclear")
        for sig in (signal.SIGINT, signal.SIGTERM):
            before = run.mark()
            command = ["status", "--points", "198", "--timeout-ms", "5000"]
            process = subprocess.Popen(run.args(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, universal_newlines=True)
            try:
                process.stdin.write("45678901\n")
                process.stdin.close()
                process.stdin = None
                run.peer.wait(lambda frames: any(f[0] == 3 and f[1] <= 256 < f[1] + f[2]
                                                for f in frames[before:]), "CLI subscribed to blocked point")
                # A previous query may leave one read in flight. Allow login
                # and the subscription reply to finish, then verify below
                # that the signal actually interrupted the point wait.
                time.sleep(1)
                process.send_signal(sig)
                stdout, stderr = process.communicate(timeout=3)
                data = json.loads(stdout)
                require(process.returncode == 128 + sig and data["outcome"] == "interrupted",
                        "point wait ignored signal: " + stdout + stderr)
                require([p["id"] for p in data.get("points", {}).get("points", [])] == [198],
                        "signal interrupted login instead of the point wait")
                run.results.append({"command": command, "signal": int(sig), "result": data})
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
    finally:
        with run.peer.lock:
            run.peer.read_blocked_until.clear()
            run.peer.changing_alarm = False
    recovered = run.run(["status", "--points", "198"])
    require(recovered["points"]["points"][0]["quality"] == 2 and
            recovered["points"]["points"][0]["value"] == 0, "valid zero read did not recover")
    require(run.writes(marker) == [], "waiting for points wrote RTU")


def check_reads(run):
    observer = Session(run.port, logged_in=False)
    marker = run.mark()
    try:
        require(observer.request("status")["reason"] == "login_required", "status bypassed login")
        require(observer.request("login", password="45678901")["status"] == "ok", "observer login")
        catalogs = [observer.request("catalog", page=page) for page in (0, 1)]
        expected_alarms = observer.request("alarms", page=1)["alarms"]
    finally:
        observer.close()
    status = run.run(["status", "--points", "199,201"])
    require(status["data"]["control_state"] == "available", "read acquired control")
    require(len(status["points"]["points"]) == 2, "requested points absent")
    require(all(p["quality"] == 2 for p in status["points"]["points"]), "invalid query succeeded")
    for page, actual in enumerate(catalogs):
        catalog = run.run(["operations", "--page", str(page)])["data"]
        require(catalog["operations"] == actual["operations"] and catalog["total"] == actual["total"], "catalog differs from API")
    alarms = run.run(["alarms", "--page", "1"])["data"]
    require(alarms["alarms"] == expected_alarms, "alarm values differ")
    require("控制状态：本机可用" in run.run(["status"], json_output=False), "human output unusable")
    require(run.writes(marker) == [], "read-only commands wrote RTU")


def check_catalog(run):
    session = Session(run.port)
    entries = []
    try:
        page = 0
        while True:
            reply = session.request("catalog", page=page)
            entries.extend(reply["operations"])
            if len(entries) >= reply["total"]:
                break
            page += 1
        session.close()
        session = None
        require(len(entries) == 412 and len(set(row["id"] for row in entries)) == len(entries), "catalog lost identities")
        indexed = {row["id"]: row for row in entries}
        machine = indexed[live.RW100]
        require(machine["label_zh"] == "机型分类" and machine["command"] == "submit" and
                machine["value_required"] and machine["input_has_range"] and
                (machine["input_min"], machine["input_max"]) == (1, 10) and
                machine["read_command"] == "device-info" and machine["read_field"] == "machine_category",
                "machine parameter cannot be discovered or read remotely")
        parameter = indexed[PARAMETER]
        require(parameter["supported"] == 1 and parameter["label_zh"] != "0" and
                (parameter["input_min"], parameter["input_max"]) == (-20, 20) and
                parameter["read_point"] == 199 and parameter["read_command"] == "status", "parameter contract missing")
        require(indexed[PROTECTED]["required_level"] == 3, "protected input permission missing")
        require(indexed[live.MOMENTARY]["command"] == "hold" and indexed[live.START]["command"] == "submit",
                "press and one-shot commands remain ambiguous")
        for row in entries:
            require((row["command"] in ("submit", "hold")) == bool(row["supported"]), "catalog support disagrees with command")
        with sqlite3.connect(run.database) as database:
            settings = database.execute("SELECT * FROM settings ORDER BY address").fetchall()
        marker = run.mark()
        for operation in (NAVIGATION, live.RW100.replace("|input", "|click")):
            require(indexed[operation]["supported"] == 0 and indexed[operation]["unavailable_reason"] == "not_remote_operation",
                    "UI-only navigation advertised as executable")
            rejected = run.run(["submit", operation], expected=4)
            require(rejected["reason"] == "not_remote_operation" and rejected["accepted"] is False,
                    "UI-only operation falsely succeeded")
        require(run.run(["submit", live.MOMENTARY], expected=4)["reason"] == "use_hold", "RESET accepted as one-shot")
        require(not run.writes(marker), "catalog/rejected commands wrote RTU")
        with sqlite3.connect(run.database) as database:
            require(database.execute("SELECT * FROM settings ORDER BY address").fetchall() == settings, "UI-only submit changed settings")
        machine_page = next(i // 8 for i, row in enumerate(entries) if row["id"] == live.RW100)
        human = run.run(["operations", "--page", str(machine_page)], json_output=False)
        require("机型分类" in human and "--value（1～10）" in human and "命令：submit" in human and
                "读取：device-info" in human, "human catalog missing usage")
        run.results.append({"catalog_entries": len(entries), "remote_executable": sum(row["supported"] for row in entries),
                            "hold_operations": sum(row["command"] == "hold" for row in entries)})
    finally:
        if session:
            session.close()


def check_extra_reads(run):
    marker = run.mark()
    require(run.run(["device-info"])["data"]["machine_category"] == 1, "CLI cannot read saved machine category")
    require("机型分类：370 / 390（1）" in run.run(["device-info"], json_output=False), "device info human output missing")
    session = Session(run.port)
    try:
        require(session.request("subscribe", points=[201])["status"] == "ok", "alarm fixture subscription")
        run.peer.set_alarm(True)
        deadline = time.monotonic() + 5
        while True:
            history = session.request("alarm_history")
            if any(row["index"] == 1 and row["active"] for row in history["records"]):
                break
            require(time.monotonic() < deadline, "new alarm absent from CLI history")
            time.sleep(.05)
        session.close()
        session = None
        history = run.run(["alarm-history"])["data"]
        require(any(row["index"] == 1 and row["active"] for row in history["records"]),
                "CLI lost the active alarm after the observer disconnected")
        session = Session(run.port)
        require(session.request("subscribe", points=[201])["status"] == "ok", "alarm restore subscription")
        run.peer.set_alarm(False)
        deadline = time.monotonic() + 5
        while True:
            history = session.request("alarm_history")
            if any(row["index"] == 1 and not row["active"] and row["restored_at"] for row in history["records"]):
                break
            require(time.monotonic() < deadline, "restored alarm absent from CLI history")
            time.sleep(.05)
        session.close()
        session = None
        history = run.run(["alarm-history"])["data"]
        require(any(row["index"] == 1 and not row["active"] and row["restored_at"] for row in history["records"]),
                "CLI lost the restored alarm after the observer disconnected")
        require("发生：" in run.run(["alarm-history"], json_output=False), "human history missing times")
        logs = run.run(["operation-log"])["data"]
        require(logs["page_size"] == 8 and logs["total"] > 0 and logs["records"], "operation log empty after actual writes")
        require(all(isinstance(row["sequence"], str) and "result" in row for row in logs["records"]), "log IDs or outcomes lost")
        require("结果：" in run.run(["operation-log"], json_output=False), "human log missing outcome")
        for command in ("alarm-history", "operation-log"):
            empty = run.run([command, "--page", "100000"])["data"]
            require(empty["records"] == [] and empty["total"] > 0, "history pagination discarded total")
        require(not run.writes(marker), "new read commands wrote RTU")
    finally:
        run.peer.set_alarm(False)
        if session:
            session.close()


def check_password_command(run):
    marker = run.mark()
    for new_password in (None, "", "123456789", "12x4", "1234\x005678"):
        run.run(["password"], expected=2, new_password=new_password)
    denied = run.run(["password"], expected=4, password="00123456", new_password="00109876")
    require(denied["reason"] == "permission_denied", "password change bypassed admin permission")
    require(run.run(["password"], new_password="00109876")["data"]["status"] == "ok", "password save not confirmed")
    run.run(["status"], password="00109876")
    require(run.run(["status"], password="00123456", expected=3)["reason"] == "login_denied", "old password still works")
    time.sleep(1.05)  # A real failed login starts the existing one-second cooldown.
    proxy = DropProxy(run, "password")
    try:
        result = run.run(["password"], expected=5, new_password="00349876", port=proxy.port)
        require(result["reason"] == "password_unconfirmed" and not result.get("reconnected"), "lost password reply was treated as certain")
        require(proxy.messages.count("password") == 1 and "control_acquire" not in proxy.messages, "password replayed/acquired control")
        run.run(["status"], password="00349876")
        require(run.run(["status"], password="00109876", expected=3)["reason"] == "login_denied", "lost-reply old password still works")
        time.sleep(1.05)
    finally:
        proxy.close()
    run.run(["password"], new_password="00123456")
    run.run(["status"], password="00123456")
    with open(run.operation_log) as stream:
        log = stream.read()
    for secret in ("00109876", "00349876", "00123456", "45678901"):
        require(secret not in log, "password written to operation log")
    require(not run.writes(marker), "password changed controller outputs")


def check_writes(run):
    marker = run.mark()
    saved = run.run(["submit", live.RW100, "--value", "1"])
    require(saved["accepted"] and saved["data"]["terminal"] == 1 and saved["cleanup"]["state"] == "confirmed", "save was only accepted")
    with sqlite3.connect(run.database) as database:
        require(database.execute("SELECT value FROM settings WHERE address=100").fetchone() == (1,), "save did not reach database")
    run.run(["result", saved["data"]["ref"]])
    ticket = saved["request"]
    run.run(["result", "--boot-id", ticket["boot_id"], "--connection-id", ticket["connection_id"],
             "--request-seq", str(ticket["request_seq"])])
    require(run.writes(marker) == [], "local save/query wrote serial")
    marker = run.mark()
    run.peer.write_reply = "delayed"
    result = run.run(["submit", PARAMETER, "--value", "8"])
    run.peer.write_reply = "ok"
    require(result["data"]["terminal"] == 1 and result["data"]["steps_confirmed"] == 1, "write reported before receipt")
    require([row[:3] for row in run.writes(marker)] == [(6, 57, 8)], "write was not exactly once")
    marker = run.mark()
    denied = run.run(["submit", PROTECTED, "--value", "10"], expected=4, password="00123456")
    require(denied["reason"] == "permission_denied", "low-level write was not denied by business layer")
    require(denied["accepted"] is False, "denied request was reported as accepted")
    for command in (["submit", PARAMETER, "--value", "21"], ["submit", PARAMETER],
                    ["submit", "not-an-operation"], ["status", "--points", "160"],
                    ["hold", live.START, "--duration-ms", "600"]):
        run.run(command, expected=4)
    require(run.writes(marker) == [], "rejected request wrote serial")
    old = "%08x:1" % (int(ticket["boot_id"], 16) ^ 1)
    require(run.run(["result", old], expected=5)["reason"] == "boot_mismatch", "old boot aliased a new result")
    require(run.run(["result", ticket["boot_id"] + ":18446744073709551615"], expected=5)["reason"] == "result_unavailable", "unknown result looked successful")
    for mode, code, terminal in (("rejected", 4, -1), ("timeout", 5, -2)):
        marker = run.mark()
        run.peer.write_reply = mode
        result = run.run(["submit", PARAMETER, "--value", "9"], expected=code)
        run.peer.write_reply = "ok"
        require(result["data"]["terminal"] == terminal, "final write outcome was lost")
        require(result["accepted"] and result["reason"] == ("execution_rejected" if terminal == -1 else "execution_unconfirmed"),
                "admission was confused with final result")
        require(len(run.writes(marker)) == 1, "failed write retried")


def check_hold(run):
    marker = run.mark()
    held = run.run(["hold", live.MOMENTARY, "--duration-ms", "3400"])
    require(held["release"]["terminal"] == 1 and held["cleanup"]["state"] == "confirmed", "hold release not confirmed")
    require([row[:3] for row in run.writes(marker)] == [(5, 64, 0xff00), (5, 64, 0)], "hold did not make one ON/OFF pair")
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        marker = run.mark()
        process = subprocess.Popen(run.args(["hold", live.MOMENTARY, "--duration-ms", "10000"]),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   universal_newlines=True)
        try:
            process.stdin.write("45678901\n")
            process.stdin.flush()
            run.peer.wait(lambda frames: any(row[:3] == (5, 64, 0xff00) for row in frames[marker:]), "CLI press")
            if signal_number == signal.SIGINT:
                time.sleep(.3)  # interrupt after the press receipt has arrived
            process.send_signal(signal_number)
            stdout, stderr = process.communicate(timeout=15)
            result = json.loads(stdout)
            require(process.returncode == 128 + signal_number and result["outcome"] == "interrupted", "signal exit status lost")
            require(result["cleanup"]["state"] == "confirmed", "signal cleanup not confirmed: %r" % result)
            if signal_number == signal.SIGINT:
                require(result["release"]["terminal"] == 1 and not result.get("reconnected"), "normal interrupt did not pair release on the same connection")
            require([row[:3] for row in run.writes(marker)] == [(5, 64, 0xff00), (5, 64, 0)], "signal duplicated or lost OFF")
            require("45678901" not in stdout + stderr, "signal exposed password")
            run.results.append({"signal": signal_number, "result": result})
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def check_lost_replies(run):
    for kind, silent in (("submit", False), ("press", False), ("release", False),
                         ("query", False), ("control_release", False), ("submit", True)):
        proxy = DropProxy(run, kind, silent)
        marker = run.mark()
        try:
            is_hold = kind in ("press", "release")
            command = ["hold", live.MOMENTARY, "--duration-ms", "400"] if is_hold else ["submit", PARAMETER, "--value", "7"]
            if silent:
                command += ["--timeout-ms", "1000"]
            result = run.run(command, expected=5 if kind == "press" else 0, port=proxy.port)
            require(proxy.dropped and result.get("reconnected"), "lost reply did not reconnect for query")
            if kind != "query":
                require(proxy.messages.count(kind) == 1, "CLI repeated lost command")
            require(proxy.messages.count("control_acquire") == 1, "CLI reacquired control after reconnect")
            require("query_request" in proxy.messages or "query" in proxy.messages, "CLI never queried original result")
            expected = [(5, 64, 0xff00), (5, 64, 0)] if is_hold else [(6, 57, 7)]
            require([row[:3] for row in run.writes(marker)] == expected, "lost reply duplicated writes")
            require(result["cleanup"]["state"] == "confirmed", "disconnect cleanup unconfirmed")
        finally:
            proxy.close()


def check_fault(run):
    marker = run.mark()
    run.peer.set_release_reply("rejected")
    # Exercise a rejected OFF after a complete hold. A 100 ms hold can expire
    # during the first press query, whose correct outcome is hold_ended_early.
    rejected = run.run(["hold", live.MOMENTARY, "--duration-ms", "3400"], expected=4)
    require(rejected["data"]["terminal"] == 1 and rejected["reason"] == "execution_rejected",
            "fault test did not reach a confirmed press and rejected release")
    require(rejected["release"]["terminal"] == -1 and rejected["cleanup"]["status"]["control_state"] == "fault", "rejected release lost fault lock")
    require([row[:3] for row in run.writes(marker)] == [(5, 64, 0xff00), (5, 64, 0)], "CLI retried failed OFF")
    marker = run.mark()
    failed = run.run(["recover"], expected=5)
    require(failed["cleanup"]["status"]["control_state"] == "fault", "failed recovery removed fault lock")
    require([row[:3] for row in run.writes(marker)] == [(5, 64, 0)], "failed recovery looped OFF or sent ON")
    run.peer.set_release_reply("ok")
    marker = run.mark()
    recovered = run.run(["recover"])
    require(recovered["cleanup"]["status"]["control_state"] == "available", "recovery only acknowledged before completion")
    require([row[:3] for row in run.writes(marker)] == [(5, 64, 0)], "explicit recovery did not make exactly one OFF")
    marker = run.mark()
    run.run(["recover"])
    require(not run.writes(marker), "idle recovery wrote RTU")
    session = Session(run.port)
    try:
        require(session.request("control_acquire")["status"] == "ok", "fixture owner acquisition")
        require(run.run(["recover"], expected=4)["reason"] == "device_busy", "recovery bypassed connection admission")
        require(session.request("status")["control_state"] == "remote", "recovery disturbed active owner")
        require(session.request("control_release")["status"] == "ok", "fixture owner release")
    finally:
        session.close()
    run.peer.set_release_reply("rejected")
    run.run(["hold", live.MOMENTARY, "--duration-ms", "600"], expected=4)
    run.peer.set_release_reply("ok")
    proxy = DropProxy(run, "control_recover")
    marker = run.mark()
    try:
        recovered = run.run(["recover"], port=proxy.port)
        require(recovered.get("reconnected") and recovered["cleanup"]["state"] == "confirmed", "lost recovery reply not checked read-only")
        require(proxy.messages.count("control_recover") == 1 and "control_acquire" not in proxy.messages, "recovery repeated or acquired control")
        require([row[:3] for row in run.writes(marker)] == [(5, 64, 0)], "lost recovery reply duplicated OFF")
    finally:
        proxy.close()


def check_terminal(run):
    """Use an actual controlling terminal, including interrupt during input."""
    cases = (("status", False, None, None, 0), ("status", True, None, None, 130),
             ("password", False, "00246801", "00246801", 0),
             ("password", False, "00246801", "00246802", 2))
    for kind, interrupted, new_password, confirmation, expected in cases:
        master, slave = pty.openpty()
        process = None
        try:
            command = run.args([kind], json_output=False)
            command.remove("--password-stdin")
            # Keep a terminal owner alive long enough to inspect the restored
            # settings: macOS invalidates the slave when its session exits.
            # All Python runs after exec, without preexec_fn in this threaded test.
            helper = ("import fcntl,os,signal,subprocess,sys,termios\n"
                      "fcntl.ioctl(0,termios.TIOCSCTTY,0)\n"
                      "child=subprocess.Popen(sys.argv[1:])\n"
                      "signal.signal(signal.SIGINT,lambda s,f: child.send_signal(s))\n"
                      "signal.signal(signal.SIGTERM,lambda s,f: child.send_signal(s))\n"
                      "code=child.wait()\n"
                      "echo=bool(termios.tcgetattr(0)[3]&termios.ECHO)\n"
                      "sys.stderr.write('\\nTTY_ECHO_RESTORED=%d\\n' % echo)\n"
                      "sys.stderr.flush()\n"
                      "sys.exit(code)\n")
            process = subprocess.Popen([sys.executable, "-c", helper] + command,
                                       stdin=slave, stdout=subprocess.PIPE, stderr=slave,
                                       start_new_session=True, universal_newlines=True)
            terminal_output = b""
            deadline = time.monotonic() + 5
            while "登录密码：".encode("utf-8") not in terminal_output:
                require(time.monotonic() < deadline and process.poll() is None, "terminal password prompt missing")
                if select.select([master], [], [], .05)[0]:
                    terminal_output += os.read(master, 4096)
            require(not termios.tcgetattr(slave)[3] & termios.ECHO, "password echo was not disabled")
            # The helper owns the terminal and reports restored settings. A
            # parent-held slave keeps the Linux master open after both exit.
            os.close(slave)
            slave = None
            if interrupted:
                process.send_signal(signal.SIGINT)
            else:
                os.write(master, b"45678901\n")
            pending = [("新操作密码（1 至 8 位数字）：".encode("utf-8"), new_password),
                       ("再次输入新操作密码：".encode("utf-8"), confirmation)] if kind == "password" else []
            # Drain the PTY as well as stdout while waiting. Waiting for exit
            # before draining a terminal can block its final close on macOS.
            stdout_bytes = b""
            descriptors = [master, process.stdout.fileno()]
            deadline = time.monotonic() + 15
            while descriptors or process.poll() is None:
                require(time.monotonic() < deadline, "terminal command did not finish")
                for descriptor in select.select(descriptors, [], [], .05)[0]:
                    try:
                        chunk = os.read(descriptor, 4096)
                    except OSError:
                        if descriptor != master:
                            raise
                        chunk = b""
                    if not chunk:
                        descriptors.remove(descriptor)
                    elif descriptor == master:
                        terminal_output += chunk
                        if pending and pending[0][0] in terminal_output:
                            unused, secret = pending.pop(0)
                            os.write(master, (secret + "\n").encode("ascii"))
                    else:
                        stdout_bytes += chunk
            stdout = stdout_bytes.decode("utf-8")
            require(process.returncode == expected, "terminal CLI exit: " + stdout)
            require(b"TTY_ECHO_RESTORED=1" in terminal_output, "terminal echo was not restored")
            require(b"45678901" not in terminal_output and "45678901" not in stdout, "terminal exposed password")
            if kind == "password":
                require(new_password.encode("ascii") not in terminal_output and new_password not in stdout,
                        "terminal exposed new password")
                require("操作密码已保存" in stdout if expected == 0 else "两次终端输入须一致" in stdout,
                        "terminal password confirmation outcome missing")
                run.run(["status"], password=new_password if expected == 0 else "00123456")
                if expected == 0:
                    run.run(["password"], new_password="00123456")
            else:
                require("命令已中断" in stdout if interrupted else "控制状态：本机可用" in stdout, "terminal result missing")
            run.results.append({"terminal_input": kind + ("_interrupt" if interrupted else "_confirmation" if new_password else "_login"),
                                "result": {"exit_code": process.returncode, "stdout": stdout, "echo_restored": True}})
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)


def check_arguments_and_tls(run):
    for command in (["submit", PARAMETER, "--value", "1.5"], ["hold", live.MOMENTARY],
                    ["status", "--port", "0"], ["status", "--timeout-ms", "nan"],
                    ["status", "--points", "1,"], ["status", "--points", ",1"],
                    ["status", "--points", ",".join(["1"] * 49)],
                    ["status", "--value", "1"], ["result", "12345678:0"],
                    ["password", "12345678"], ["recover", "--value", "1"],
                    ["device-info", "--page", "1"], ["operation-log", "--page", "-1"],
                    ["submit", PARAMETER, "--value", "2147483648"]):
        run.run(command, expected=2)
    run.run(["status", "--host", "127.0.0.1"], expected=6)  # certificate only names localhost
    run.run(["status", "--ca", os.path.join(run.directory, "missing-ca")], expected=6)
    for password in ("12345678901234567", "45678901\x00", "45678901\rX"):
        run.run(["status"], expected=2, password=password)
    run.run(["status"], password="45678901\r")
    require(run.run(["status"], expected=3, password="99999999")["outcome"] == "error", "login denial exit")


def check_short_passwords(run):
    for password in ("7", "07", "007"):
        editor = Session(run.port)
        try:
            require(editor.request("password", password=password).get("status") == "ok",
                    "short lock password was not saved")
        finally:
            editor.close()
        result = subprocess.run(run.args(["status"]), input=password + "\n",
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=25)
        require(result.returncode == 0, "CLI did not accept a saved short lock password")
        data = json.loads(result.stdout)
        require(data["exit_code"] == 0, "short-password JSON disagrees with process exit")
        run.results.append({"password_digits": len(password), "result": data})


def main():
    os.makedirs(OUTPUT, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fixture-", dir=OUTPUT) as directory:
        fixture = Fixture(directory)
        completed = []
        try:
            with_ui = sys.argv[1:] == ["--ui"]
            require(not sys.argv[1:] or with_ui, "use --ui or no arguments")
            if with_ui:
                fixture.use_ui()
            checks = (check_point_reads, check_reads, check_slow_link, check_writes, check_catalog, check_extra_reads,
                      check_hold, check_hold_deadline, check_press_deadline, check_delayed_acquire, check_acquire_cancel,
                      check_fault, check_password_command) if with_ui else (
                check_point_reads, check_reads, check_slow_link, check_writes, check_catalog, check_extra_reads,
                check_hold, check_hold_deadline, check_press_deadline, check_delayed_acquire, check_acquire_cancel,
                check_acquire_denied, check_lost_replies, check_fault, check_password_command, check_terminal,
                check_short_passwords, check_arguments_and_tls)
            for check in checks:
                check(fixture)
                completed.append(check.__name__)
                print("PASS " + check.__name__, flush=True)
            record = {"runtime": "ui" if with_ui else "headless", "groups": completed, "commands": fixture.results,
                      "rtu_frames": [list(row) for row in fixture.peer.snapshot()]}
            with open(os.path.join(OUTPUT, "ui-result.json" if with_ui else "result.json"), "w") as stream:
                json.dump(record, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        finally:
            fixture.close()
    print("washctl: all local integration checks passed")


if __name__ == "__main__":
    main()
