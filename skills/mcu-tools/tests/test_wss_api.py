#!/usr/bin/env python3
"""Live WSS checks for the headless business runtime. Python 3.5 compatible."""
from __future__ import print_function
import base64
import csv
import hashlib
import json
import os
import re
import select
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time

from project_test_paths import ROOT
BIN = os.path.join(ROOT, "build", "washd-host")
failures = 0


def expect(cond, name):
    global failures
    if cond:
        return
    failures += 1
    print("FAIL " + name, file=sys.stderr)


def password_file(path):
    passwords = ["00123456", "23456789", "34567890", "45678901"]
    salt = b"\x00" * 16
    with open(path, "w") as handle:
        handle.write("THP1,10000,00000000000000000000000000000000\n")
        for index, password in enumerate(passwords):
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, 10000)
            handle.write("%d,%s\n" % (index + 1, digest.hex() if hasattr(digest, "hex") else digest.encode("hex")))


class Client(object):
    def __init__(self, cert, port=8443, expected_status=101):
        ctx = ssl.create_default_context(cafile=cert)
        ctx.check_hostname = False
        sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.tls = ctx.wrap_socket(sock, server_hostname="localhost")
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            "GET /api/v1/ws HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (port, key))
        self.tls.sendall(request.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.tls.recv(4096)
            if not chunk:
                raise EOFError("closed during websocket upgrade")
            data += chunk
        self.http_status = int(data.split(b"\r\n", 1)[0].split()[1])
        expect(self.http_status == expected_status, "websocket admission status")
        if self.http_status != 101:
            self.tls.close()
            return
        self.buffer = data.split(b"\r\n\r\n", 1)[1]
        self.hello = json.loads(self.recv())

    def read_exact(self, length):
        data = self.buffer[:length]
        self.buffer = self.buffer[length:]
        while len(data) < length:
            chunk = self.tls.recv(length - len(data))
            if not chunk:
                raise RuntimeError("closed frame")
            data += chunk
        return data

    def recv(self):
        # Public events have dedicated coverage in test_remote_read.
        while True:
            header = self.read_exact(2)
            length = header[1] & 0x7f
            if length == 126:
                length = int.from_bytes(self.read_exact(2), "big")
            elif length == 127:
                length = int.from_bytes(self.read_exact(8), "big")
            payload = self.read_exact(length).decode("utf-8")
            if json.loads(payload).get("type") not in ("status_changed", "alarms_changed"):
                return payload

    def frame(self, obj):
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return self.raw_frame(body)

    def raw_frame(self, body, opcode=1, final=True):
        mask = os.urandom(4)
        if len(body) < 126:
            frame = bytearray([(0x80 if final else 0) | opcode, 0x80 | len(body)])
        elif len(body) <= 65535:
            frame = bytearray([(0x80 if final else 0) | opcode, 0xfe])
            frame.extend(len(body).to_bytes(2, "big"))
        else:
            frame = bytearray([(0x80 if final else 0) | opcode, 0xff])
            frame.extend(len(body).to_bytes(8, "big"))
        frame.extend(mask)
        frame.extend(bytearray(body[i] ^ mask[i % 4] for i in range(len(body))))
        return bytes(frame)

    def send(self, obj):
        self.tls.sendall(self.frame(obj))

    def send_raw(self, body):
        self.tls.sendall(self.raw_frame(body))

    def send_many(self, objects):
        self.tls.sendall(b"".join(self.frame(obj) for obj in objects))

    def close(self):
        self.tls.close()


def check_input_validation(client, database):
    """Exercise the real JSON boundary and inspect only this test's database."""
    rw_input = "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input"
    seq = [0]

    def receive():
        while True:
            response = json.loads(client.recv())
            if response.get("type") != "points":
                return response

    def request(kind, **fields):
        seq[0] += 1
        fields.update(type=kind, request_seq=seq[0])
        client.send(fields)
        return receive()

    def persisted():
        connection = sqlite3.connect(database)
        try:
            return connection.execute("SELECT value FROM settings WHERE address=100").fetchone()
        finally:
            connection.close()

    def saved(receipt, value):
        ref = receipt.get("ref", "")
        expect(receipt.get("status") == "ok" and ref, "integer boundary is accepted")
        deadline = time.monotonic() + 3
        result = {}
        while ref and time.monotonic() < deadline:
            result = request("query", ref=ref)
            if result.get("terminal"):
                break
            time.sleep(0.02)
        steps = result.get("steps", [])
        expect(result.get("terminal") == 1 and steps and steps[0].get("value") == value,
               "integer boundary finishes with the exact value")
        expect(persisted() == (value,), "integer boundary is persisted exactly")

    def not_recorded(target_seq):
        result = request("query_request", boot_id=client.hello["boot_id"],
                         connection_id=client.hello["connection_id"], target_seq=target_seq)
        expect(result.get("reason") == "result_unavailable" and not result.get("ref"),
               "rejected input never enters the operation registry")

    expect(request("login", password="00123456").get("status") == "ok", "validation client login")
    expect(request("control_acquire").get("status") == "ok", "validation client control")
    first = request("submit", operation_id=rw_input, value=1)
    first_seq = seq[0]
    client.send({"type": "submit", "request_seq": first_seq, "operation_id": rw_input, "value": 1})
    replay = receive()
    expect(replay.get("status") == "ok" and replay.get("ref") == first.get("ref"),
           "identical latest submit reuses its receipt")
    client.send({"type": "submit", "request_seq": first_seq, "operation_id": rw_input, "value": 2})
    expect(receive().get("reason") == "request_conflict", "same sequence with different integer is rejected")
    saved(first, 1)


    # Full identifiers are required; none of these queries may accept a prefix.
    for boot in (client.hello["boot_id"] + "garbage", client.hello["boot_id"][:7],
                 " " + client.hello["boot_id"], "+" + client.hello["boot_id"], "gggggggg"):
        result = request("query_request", boot_id=boot,
                         connection_id=client.hello["connection_id"], target_seq=first_seq)
        expect(result.get("reason") == "bad_json", "malformed boot identifier rejected: " + boot)
    result = request("query_request", boot_id=client.hello["boot_id"].upper(),
                     connection_id=client.hello["connection_id"], target_seq=first_seq)
    expect(result.get("ref") == first.get("ref"), "complete uppercase hex boot identifier is valid")
    wrong_boot = "%08x" % (int(client.hello["boot_id"], 16) ^ 1)
    result = request("query_request", boot_id=wrong_boot,
                     connection_id=client.hello["connection_id"], target_seq=first_seq)
    expect(result.get("reason") == "boot_mismatch", "well-formed other boot retains its error")
    boot, internal = first["ref"].split(":")
    for ref in (first["ref"] + "garbage", first["ref"] + " ", boot[:7] + ":" + internal,
                boot + ":+" + internal, boot + ":-1", boot + ":0", boot + ":",
                boot + ":18446744073709551616", " " + first["ref"]):
        expect(request("query", ref=ref).get("reason") == "bad_ref",
               "malformed operation reference rejected: " + ref)

    # JSON escaped NUL differs from a literal backslash followed by u0000.
    malformed = [
        {"type": "submit\0suffix", "operation_id": rw_input, "value": 2},
        {"type": "submit", "operation_id": rw_input + "\0suffix", "value": 2},
        {"type\0suffix": "submit", "operation_id": rw_input, "value": 2},
        {"type": "query", "ref": first["ref"] + "\0suffix"},
        {"type": "query_request", "boot_id": boot + "\0suffix",
         "connection_id": client.hello["connection_id"], "target_seq": first_seq},
        {"type": "submit", "operation_id": rw_input, "value": 2, "extra": {"x": ["\0"]}},
    ]
    for fields in malformed:
        seq[0] += 1
        rejected_seq = seq[0]
        fields["request_seq"] = rejected_seq
        client.send(fields)
        expect(receive().get("reason") == "bad_json", "escaped NUL rejected in any JSON string")
        not_recorded(rejected_seq)
        expect(persisted() == (1,), "escaped NUL request leaves saved value unchanged")
    # Reset the isolated fixture even when this regression runs against old code.
    saved(request("submit", operation_id=rw_input, value=1), 1)
    expect(request("heartbeat", note="literal \\u0000 and quote \\\" text").get("status") == "ok",
           "ordinary escaped backslash text is not rejected as NUL")

    missing_value = request("submit", operation_id=rw_input)
    expect(missing_value.get("status") == "denied" and
           missing_value.get("reason") == "value_required", "numeric input requires a value")
    not_recorded(seq[0])
    expect(persisted() == (1,), "missing value does not save an implicit zero")

    for value in (10.9, -0.5, 2147483648, -2147483649, 1e100, -1e100, "10", None, True, {}, []):
        result = request("submit", operation_id=rw_input, value=value)
        rejected_seq = seq[0]
        expect(result.get("status") == "denied" and result.get("reason") == "bad_json",
               "invalid submit value rejected: " + repr(value))
        if value == 10.9:
            client.send({"type": "submit", "request_seq": rejected_seq, "operation_id": rw_input, "value": 2})
            expect(receive().get("reason") == "stale_request", "rejected parsed sequence cannot be reused")
        not_recorded(rejected_seq)
        expect(persisted() == (1,), "invalid submit leaves the saved value unchanged")

    # These are valid JSON numeric spellings that overflow a double to infinity.
    for number in (b"1e309", b"-1e309"):
        seq[0] += 1
        raw = json.dumps({"type": "submit", "request_seq": seq[0],
                          "operation_id": rw_input, "value": "NUMBER"}).encode("ascii")
        client.send_raw(raw.replace(b'"NUMBER"', number))
        expect(receive().get("reason") == "bad_json", "non-finite numeric value rejected before conversion")
        not_recorded(seq[0])
        expect(persisted() == (1,), "non-finite value does not save")

    # Exact int32 boundaries reach the business range check without conversion UB.
    for value in (-2147483648, 2147483647):
        result = request("submit", operation_id=rw_input, value=value)
        expect(result.get("reason") == "out_of_range", "int32 boundary reaches business range check")
        not_recorded(seq[0])
    expect(request("heartbeat").get("status") == "ok", "control remains usable after invalid values")

    for suffix in (b"GARBAGE", b"{}", b"\0", b"\0GARBAGE", b" \r\n\t\0{}", b"\x01"):
        seq[0] += 1
        raw = json.dumps({"type": "submit", "request_seq": seq[0],
                          "operation_id": rw_input, "value": 2}).encode("ascii")
        client.send_raw(raw + suffix)
        expect(receive().get("reason") == "bad_json", "trailing bytes reject the complete request")
        not_recorded(seq[0])
        expect(persisted() == (1,), "malformed JSON does not execute its valid prefix")

    # Parse failures do not consume a sequence; valid JSON with legal trailing
    # whitespace can still use that sequence, and the upper business bound works.
    seq[0] += 1
    raw = json.dumps({"type": "submit", "request_seq": seq[0],
                      "operation_id": rw_input, "value": 10}).encode("ascii")
    client.send_raw(raw + b"\0")
    expect(receive().get("reason") == "bad_json", "NUL is not the wire message terminator")
    client.send_raw(raw + b" \t\r\n")
    saved(receive(), 10)

    with open(os.path.join(ROOT, "src", "protocol", "modbus_points.h")) as handle:
        point_count = int(re.search(r"MB_POINT_COUNT\s*=\s*(\d+)", handle.read()).group(1))
    with open(os.path.join(ROOT, "config", "modbus-map.csv")) as handle:
        readable = [index for index, point in enumerate(csv.DictReader(handle))
                    if int(point["read_fc"]) and point["access"] != "write"]
    boundary_points = [readable[0], readable[-1]]
    valid = request("subscribe", points=boundary_points)
    expect(valid.get("status") == "ok" and
           [point["id"] for point in valid.get("points", [])] == boundary_points,
           "first and last readable point identifiers are preserved")
    for points in ([10], [199, 10], [10, 199]):
        result = request("subscribe", points=points)
        expect(result.get("status") == "denied" and result.get("reason") == "point_not_readable",
               "write-only point rejected with its actual reason: " + repr(points))
    for points in ([-1], [point_count], [65537, 1.9], [1.9], [1, "2"], [True], [None],
                   [1e100], list(range(49)), None, {}):
        result = request("subscribe", points=points)
        expect(result.get("status") == "denied" and result.get("reason") == "bad_json",
               "invalid subscription rejected in full: " + repr(points))
    expect(len(request("subscribe", points=readable[:48]).get("points", [])) == 48,
           "subscription capacity boundary remains accepted")
    expect(request("subscribe", points=[]).get("points") == [], "empty subscription still clears points")

    for kind, size, items in (("catalog", 8, "operations"), ("alarms", 16, "alarms")):
        initial = request(kind)
        expect(initial.get("status") == "ok" and initial.get("page") == 0 and initial.get(items),
               "omitted page still selects the first page")
        for page in (-1, 0.5, "0", None, True, {}, [], 536870912, 2147483648, 1e100):
            result = request(kind, page=page)
            expect(result.get("status") == "denied" and result.get("reason") == "bad_json",
                   "invalid or overflowing page rejected: " + repr(page))
        end_page = (initial["total"] - 1) // size
        last = request(kind, page=end_page)
        expect(last.get("status") == "ok" and last.get(items), "last data page remains available")
        result = request(kind, page=(2147483647 - size) // size)
        expect(result.get("status") == "ok" and result.get(items) == [],
               "largest safe page is empty instead of wrapping to the first page")
    request("logout")



def check_sequence_precision(cert, port):
    client = Client(cert, port)
    try:
        client.send({"type": "login", "request_seq": 1, "password": "00123456"})
        expect(json.loads(client.recv()).get("status") == "ok", "sequence check login")
        for sequence in (2147483648, 9007199254740990, 9007199254740991):
            client.send({"type": "status", "request_seq": sequence})
            result = json.loads(client.recv())
            expect(result.get("status") == "ok" and type(result.get("request_seq")) is int and
                   result["request_seq"] == sequence,
                   "safe request sequence is returned as the exact JSON integer: %d" % sequence)
    finally:
        client.close()


def check_message_sizes(cert, port):
    for fragmented in (False, True):
        for size in (16383, 16384, 16385):
            client = Client(cert, port)
            try:
                body = json.dumps({"type": "login", "request_seq": 1,
                                   "password": "00123456"}).encode("ascii")
                body += b" " * (size - len(body))
                if fragmented:
                    split = 8192
                    client.tls.sendall(client.raw_frame(body[:split], final=False) +
                                       client.raw_frame(body[split:], opcode=0))
                else:
                    client.send_raw(body)
                if size <= 16384:
                    try:
                        result = json.loads(client.recv())
                        accepted = result.get("status") == "ok"
                    except (RuntimeError, ValueError, OSError):
                        accepted = False
                    expect(accepted, "legal message size accepted: %d fragmented=%s" % (size, fragmented))
                else:
                    try:
                        client.recv()
                        closed = client.read_exact(1) == b""
                    except socket.timeout:
                        closed = False
                    except (RuntimeError, ValueError, OSError):
                        closed = True
                    expect(closed, "oversize message closes its connection")
            finally:
                client.close()
    client = Client(cert, port)
    try:
        client.send({"type": "login", "request_seq": 1, "password": "00123456"})
        expect(json.loads(client.recv()).get("status") == "ok", "listener remains usable after oversize messages")
    finally:
        client.close()


def check_password_save(client, database):
    """Use the supported password message and verify the real credentials."""
    password_input = "7829bd7e-090e-44b6-acc4-034e9ec67f88|4419f72f-373e-4be1-a101-249b18c999f4|input"
    seq = [0]

    def request(kind, **fields):
        seq[0] += 1
        fields.update(type=kind, request_seq=seq[0])
        client.send(fields)
        while True:
            result = json.loads(client.recv())
            if result.get("request_seq") == seq[0] and result.get("type") == kind:
                return result

    def password_rows():
        connection = sqlite3.connect(database)
        try:
            return connection.execute("SELECT * FROM lock_password").fetchall()
        finally:
            connection.close()

    expect(request("login", password="23456789").get("status") == "ok", "password editor login")
    expect(request("control_acquire").get("status") == "ok", "password editor control")
    before = password_rows()
    denied = request("submit", operation_id=password_input, value=9371)
    expect(denied.get("status") == "unsupported" and denied.get("reason") == "unsupported" and
           not denied.get("ref"), "generic password input is explicitly unsupported")
    expect(password_rows() == before, "generic password input leaves stored credentials unchanged")
    expect(request("password", password="009731").get("status") == "ok",
           "dedicated password message commits the new password")
    expect(password_rows() != before, "password success follows the database change")
    expect(request("catalog").get("reason") == "login_required", "password change revokes the old session")
    new_login = request("login", password="009731")
    expect(new_login.get("status") == "ok" and new_login.get("level") == 1,
           "new lock password preserves its leading zeros")
    request("logout")
    # Check the old password last: a wrong login deliberately starts a delay.
    old_login = request("login", password="00123456")
    expect(old_login.get("status") == "denied" and old_login.get("reason") == "permission_denied",
           "old lock password no longer logs in")


def check_save_log(path):
    with open(path) as handle:
        raw = handle.read()
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    saves = [row for row in rows if row.get("category") in ("local_setting", "password")]
    expect(any(row.get("target") == "RW100" for row in saves), "RW save is recorded")
    expect(any(row.get("category") == "password" and row.get("result") == "saved" for row in saves),
           "dedicated password save is recorded")
    expect(all(row.get("source") == "remote" for row in saves), "WSS saves retain their remote source")
    operation_ids = [row["operation_id"] for row in saves]
    expect(len(operation_ids) == len(set(operation_ids)), "separate WSS saves have distinct operation ids")
    runtime_ids = set(row["operation_id"] for row in rows if row.get("category") == "runtime")
    expect(not runtime_ids.intersection(operation_ids), "runtime and business operation ids do not collide")
    rejected_password = [row for row in rows if row.get("reason") == "unsupported" and
                         row.get("target", "").startswith("7829bd7e-090e-44b6-acc4-034e9ec67f88|4419f72f")]
    expect(rejected_password and all(not row.get("has_value") and row.get("value") is None
                                    for row in rejected_password), "rejected password input is redacted")
    expect('"value":9371' not in raw and "009731" not in raw and "00123456" not in raw,
           "password values do not appear in the log")


def main():
    if not os.path.isfile(BIN):
        print("missing " + BIN, file=sys.stderr)
        return 1
    temp = tempfile.mkdtemp(prefix="wash-wss-")
    passwords = os.path.join(temp, "passwords")
    database = os.path.join(temp, "wash.db")
    cert = os.path.join(ROOT, "build", "wss-test", "cert.pem")
    key = os.path.join(ROOT, "build", "wss-test", "key.pem")
    password_file(passwords)
    os.chmod(passwords, 0o600)
    env = os.environ.copy()
    env["WASH_PASSWORD_HASH_FILE"] = passwords
    env["WASH_DATABASE_FILE"] = database
    env["WASH_LOCAL_STATE_FILE"] = ""
    env["WASH_ALARM_HISTORY_FILE"] = ""
    env["WASH_OPERATION_LOG_FILE"] = os.path.join(temp, "operations.jsonl")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    proc = subprocess.Popen(
        [BIN, "--no-lock", "--no-modbus", "--net-enable", "--net-cert", cert, "--net-key", key,
         "--net-addr", "127.0.0.1", "--net-port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        ready = False
        startup_output = bytearray()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and proc.poll() is None:
            readable, _, _ = select.select([proc.stdout], [], [], 0.1)
            if readable:
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                startup_output.extend(chunk)
                if b"boot=" in startup_output:
                    ready = True
                    break
        expect(ready, "server stays up")
        if not ready:
            proc.terminate()
            try:
                output = proc.communicate(timeout=3)[0]
            except subprocess.TimeoutExpired:
                proc.kill()
                output = proc.communicate(timeout=3)[0]
            print((bytes(startup_output) + output).decode("utf-8", "replace"), file=sys.stderr)
            return 1
        client = Client(cert, port)
        expect(client.hello.get("type") == "hello" and client.hello.get("boot_id"), "hello identifies this boot")
        expect(isinstance(client.hello.get("connection_id"), str), "connection_id is a decimal string")
        client.send({"type": "not-json"})
        # malformed is still valid JSON; send a truncated frame content via a bad object type
        client.send({"type": "submit", "request_seq": 1})
        denied = json.loads(client.recv())
        expect(denied.get("status") == "denied", "control requires login")
        client.send({"type": "login", "request_seq": 2, "password": "00123456"})
        deadline = time.time() + 5
        login = None
        while time.time() < deadline:
            login = json.loads(client.recv())
            if login.get("type") == "login":
                break
        expect(login and login.get("status") == "ok" and login.get("level", 0) >= 1, "login grants a level")
        expect(login.get("reason") == "", "login reply carries the common reason field")
        for seq, kind in ((3, "catalog"), (4, "alarms"), (5, "query")):
            request = {"type": kind, "request_seq": seq}
            if kind == "query":
                request["ref"] = "bad-ref"
            client.send(request)
        burst = [json.loads(client.recv()) for _ in range(3)]
        expect([(item.get("request_seq"), item.get("type")) for item in burst] ==
               [(3, "catalog"), (4, "alarms"), (5, "query")],
               "back-to-back requests keep every response in order")
        expect(isinstance(burst[2].get("steps"), list) and burst[2].get("step_count") == 0,
               "query exposes step details even when the ref is unavailable")
        client.send({"type": "catalog", "request_seq": 6, "page": 0})
        catalog = json.loads(client.recv())
        expect(catalog.get("status") == "ok" and catalog.get("total", 0) > 0, "catalog page returns operations")
        expect("|" in catalog["operations"][0]["id"], "catalog id is not the short component number")
        expect(catalog.get("reason") == "", "catalog reply carries the common reason field")
        client.send({"type": "alarms", "request_seq": 7, "page": 0})
        alarms = json.loads(client.recv())
        expect(alarms.get("status") == "ok" and alarms.get("total", 0) > 0, "alarm query returns a page")
        client.send({"type": "subscribe", "request_seq": 8, "points": [199, 201]})
        subscribed = json.loads(client.recv())
        expect(subscribed.get("status") == "ok", "subscribe is accepted")
        points = subscribed.get("points")
        expect(isinstance(points, list) and len(points) == 2 and
               set(("id", "value", "quality", "updated_ms")).issubset(points[0]),
               "subscribe returns value, quality and sample time")
        client.send({"type": "submit", "operation_id": "missing-seq"})
        missing = json.loads(client.recv())
        expect(missing.get("status") == "denied" and missing.get("reason") == "bad_json",
               "missing request_seq is rejected")
        client.send({"type": "password", "request_seq": 9, "password": "45678901"})
        changed = json.loads(client.recv())
        expect(changed.get("status") == "denied" and changed.get("reason") == "permission_denied",
               "level 1 cannot change the lock password")
        client.send({"type": "control_acquire", "request_seq": 10})
        acquired = json.loads(client.recv())
        expect(acquired.get("status") == "ok", "first client acquires control")
        client.send({"type": "control_release", "request_seq": 9})
        old_release = json.loads(client.recv())
        expect(old_release.get("status") == "denied" and old_release.get("reason") == "stale_request",
               "old control sequence cannot release a newer control grant")
        client.send({"type": "heartbeat", "request_seq": 9})
        old_heartbeat = json.loads(client.recv())
        expect(old_heartbeat.get("status") == "denied" and old_heartbeat.get("reason") == "stale_request",
               "old heartbeat sequence is rejected")
        client.send({"type": "heartbeat", "request_seq": 11})
        heartbeat = json.loads(client.recv())
        expect(heartbeat.get("status") == "ok", "control holder heartbeat is accepted")
        client.send({"type": "press", "request_seq": 12, "operation_id": "missing|missing|click"})
        rejected_press = json.loads(client.recv())
        expect(rejected_press.get("status") != "ok" and "press_token" not in rejected_press,
               "a rejected press carries no press_token")
        client.send({"type": "release", "request_seq": 13, "press_token": "999999"})
        release = json.loads(client.recv())
        expect(release.get("type") == "release" and "ref" in release and
               "terminal" in release and isinstance(release.get("steps"), list),
               "release reply carries a queryable receipt shape")
        other = Client(cert, port, expected_status=409)
        expect(other.http_status == 409, "second connection is refused before login or control")
        other.close()
        client.send({"type": "logout", "request_seq": 14})
        logged_out = json.loads(client.recv())
        expect(logged_out.get("status") == "ok", "logout is accepted")
        client.send({"type": "heartbeat", "request_seq": 15})
        after_logout = json.loads(client.recv())
        expect(after_logout.get("status") == "denied" and after_logout.get("reason") == "login_required",
               "logged-out heartbeat is not reported as control keepalive")
        client.send({"type": "control_recover", "request_seq": 16})
        unauthorized_recovery = json.loads(client.recv())
        expect(unauthorized_recovery.get("reason") == "login_required",
               "network recovery requires the existing login")
        client.close()
        abandoned = Client(cert, port)
        abandoned.send({"type": "login", "request_seq": 1, "password": "00123456"})
        abandoned.close()
        resumed = Client(cert, port)
        resumed_login = None
        for attempt in range(1, 21):
            resumed.send({"type": "login", "request_seq": attempt, "password": "00123456"})
            resumed_login = json.loads(resumed.recv())
            if resumed_login.get("status") == "ok":
                break
            if resumed_login.get("reason") != "auth_busy":
                break
            time.sleep(0.05)
        expect(resumed_login and resumed_login.get("status") == "ok",
               "disconnect during login does not leave authentication busy")
        resumed.close()
        cancelled = Client(cert, port)
        cancelled.send_many([
            {"type": "login", "request_seq": 1, "password": "00123456"},
            {"type": "logout", "request_seq": 2}])
        logout_seen = False
        for _ in range(3):
            response = json.loads(cancelled.recv())
            if response.get("type") == "logout":
                logout_seen = response.get("status") == "ok"
                break
        expect(logout_seen, "logout after pending login is acknowledged")
        cancelled.send({"type": "catalog", "request_seq": 3, "page": 0})
        after_cancel = None
        for _ in range(3):
            response = json.loads(cancelled.recv())
            if response.get("type") == "catalog":
                after_cancel = response
                break
        expect(after_cancel and after_cancel.get("status") == "denied" and
               after_cancel.get("reason") == "login_required",
               "logout cancels an in-flight login")
        # The same connection can log in again after the cancelled worker drains.
        settled_login = None
        for attempt in range(4, 24):
            cancelled.send({"type": "login", "request_seq": attempt, "password": "00123456"})
            settled_login = json.loads(cancelled.recv())
            if settled_login.get("status") == "ok":
                break
            if settled_login.get("reason") != "auth_busy":
                break
            time.sleep(0.05)
        expect(settled_login and settled_login.get("status") == "ok",
               "authentication worker drains after pending logout")
        cancelled.close()
        validation = Client(cert, port)
        try:
            check_input_validation(validation, database)
        finally:
            validation.close()
        check_sequence_precision(cert, port)
        check_message_sizes(cert, port)
        password_editor = Client(cert, port)
        try:
            check_password_save(password_editor, database)
        finally:
            password_editor.close()
        plain = socket.create_connection(("127.0.0.1", port), timeout=2)
        plain.sendall(b"GET /api/v1/ws HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        try:
            plain.recv(32)
            plaintext = True
        except socket.error:
            plaintext = False
        plain.close()
        expect(not plaintext, "plaintext is rejected")
        def rss_kb(pid):
            out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])
            return int(out.strip() or b"0")
        before = rss_kb(proc.pid)
        for _ in range(12):
            again = Client(cert, port)
            again.send({"type": "not-json"})
            try:
                again.recv()
            except Exception:
                pass
            again.close()
        growth = rss_kb(proc.pid) - before
        expect(growth < 4096, "repeated connections do not grow without bound (%d KiB)" % growth)
        # A websocket frame larger than 16 KiB must close that connection only.
        blown = Client(cert, port)
        payload = b"x" * 20000
        mask = os.urandom(4)
        frame = bytearray([0x81, 0x80 | 126])
        frame.extend(len(payload).to_bytes(2, "big"))
        frame.extend(mask)
        frame.extend(bytearray(payload[i] ^ mask[i % 4] for i in range(len(payload))))
        blown.tls.sendall(frame)
        blown.close()
        still = Client(cert, port)
        expect(still.hello.get("type") == "hello", "listener survives an oversized frame")
        still.close()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
    check_save_log(env["WASH_OPERATION_LOG_FILE"])
    missing_env = env.copy()
    missing_env["WASH_DATABASE_FILE"] = os.path.join(temp, "missing.db")
    missing = subprocess.Popen(
        [BIN, "--no-lock", "--no-modbus", "--net-enable"],
        cwd=ROOT, env=missing_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    missing_out = missing.communicate(timeout=5)[0].decode("utf-8", "replace")
    expect(missing.returncode == 2 and "plaintext" not in missing_out.lower(),
           "missing certificate is a startup error")
    if failures:
        print("%d WSS checks failed" % failures, file=sys.stderr)
        return 1
    print("WSS API checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
