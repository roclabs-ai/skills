#!/usr/bin/env python3
"""Isolated real WSS + RTU checks for public events and persisted read pages."""
from __future__ import print_function

import json
import os
import socket
import sqlite3
import tempfile
import time

from test_runtime_integration import RTUPeer, WebSocket, free_port, require, start_process
from test_wash_log_query import record


class Peer(RTUPeer):
    def __init__(self):
        self.online = True
        super(Peer, self).__init__()

    def response(self, frame):
        response = super(Peer, self).response(frame)
        with self.lock:
            return response if self.online else None

    def set_online(self, online):
        with self.lock:
            self.online = online


class Client(WebSocket):
    def __init__(self, port):
        self.events = []
        self.sequence = 0
        super(Client, self).__init__(port)

    def ask(self, kind, **fields):
        self.sequence += 1
        fields.update(type=kind, request_seq=self.sequence)
        self.send(fields)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            reply = self.recv()
            if reply.get("type") == kind and reply.get("request_seq") == self.sequence:
                return reply
            self.events.append(reply)
        raise AssertionError("missing reply: %s" % kind)

    def event(self, predicate, description, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for i, value in enumerate(self.events):
                if predicate(value):
                    return self.events.pop(i)
            try:
                self.events.append(self.recv())
            except socket.timeout:
                pass
        raise AssertionError("missing event %s; received %r" % (description, self.events[-5:]))

    def drain(self, duration=.25):
        deadline = time.monotonic() + duration
        try:
            while time.monotonic() < deadline:
                self.tls.settimeout(max(.01, deadline - time.monotonic()))
                self.events.append(self.recv())
        except socket.timeout:
            pass
        finally:
            self.tls.settimeout(4)


def ok(reply):
    require(reply.get("status") == "ok", "request failed: %r" % reply)
    return reply


def public(client, **fields):
    return client.event(lambda event: event.get("type") == "status_changed" and
                        all(event.get(key) == value for key, value in fields.items()),
                        "public status %r" % fields)


def alarm(client, state):
    event = client.event(lambda event: event.get("type") == "alarms_changed" and
                         any(item["index"] == 1 and item["state"] == state
                             for item in event["alarms"]), "alarm " + state)
    item = next(item for item in event["alarms"] if item["index"] == 1)
    require(all(item.get(key) for key in ("addr", "label_zh", "label_en", "label_es")),
            "alarm push is missing its description: %r" % item)
    return item


def stop(process, output):
    if process.poll() is None:
        process.terminate()
    process.wait(timeout=8)
    require(process.returncode == 0, "runtime shutdown failed: %r" % output[-15:])


def seed(directory, database, log_path):
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT OR REPLACE INTO settings VALUES(100,3)")
        connection.executemany("INSERT INTO alarms VALUES(?,?,?,?,?)", [
            (i, 1, 0, 0 if i == 17 else 1700000000 + i, 0 if i == 17 else 1700000100 + i)
            for i in range(1, 18)])
    for part, suffix in enumerate((".2", ".1", "")):
        with open(log_path + suffix, "w") as stream:
            for i in range(part * 7, part * 7 + 7):
                item = record(session="persisted-fixture", sequence=i + 1,
                              operation_id=18446744073709551615 - i,
                              name="persisted-operation-%02d" % i,
                              result="rejected" if i % 2 else "write_ack",
                              reason="controller_rejected" if i % 2 else "normal_write_response")
                stream.write(json.dumps(item, separators=(",", ":")) + "\n")


def check_public_event_opt_out(port):
    quiet = Client(port)
    try:
        ok(quiet.ask("login", password="45678901", public_events=False))
        quiet.drain(.2)
        require(not quiet.events, "opt-out login received an unsolicited snapshot")
        require(ok(quiet.ask("alarms", page=0))["alarms"], "opt-out hid requested alarms")
        ok(quiet.ask("control_acquire"))
        require(ok(quiet.ask("status"))["control_state"] == "remote", "opt-out hid requested status")
        ok(quiet.ask("control_release"))
        quiet.drain(.2)
        require(not quiet.events, "public transition ignored the opt-out")
        subscribed = ok(quiet.ask("subscribe", points=[199]))
        require(len(subscribed["points"]) == 1, "opt-out disabled page subscription")
        quiet.event(lambda event: event.get("type") == "points", "subscribed point update")
        require(not any(event.get("type") in ("status_changed", "alarms_changed") for event in quiet.events),
                "page subscription enabled public notifications")
        ok(quiet.ask("subscribe", points=[]))
        quiet.events = []
        for invalid in (0, 1, None, "false", [], {}):
            denied = quiet.ask("login", password="45678901", public_events=invalid)
            require(denied.get("status") == "denied" and denied.get("reason") == "bad_json",
                    "non-boolean public_events was accepted")
        require(quiet.ask("login", password="99999999", public_events=True).get("reason") == "permission_denied",
                "invalid password changed notification settings")
        quiet.drain(1.1)  # Also wait out the existing failed-login backoff.
        require(not quiet.events, "failed login changed public notification settings")
        ok(quiet.ask("login", password="45678901"))
        public(quiet, control_state="available")
        alarm(quiet, "normal")
        quiet.drain(.1)
        quiet.events = []
        quiet.sequence += 1
        login = {"type": "login", "request_seq": quiet.sequence,
                 "password": "45678901", "public_events": False}
        quiet.sequence += 1
        quiet.send_many([login, {"type": "logout", "request_seq": quiet.sequence}])
        while quiet.recv().get("type") != "logout":
            pass
        quiet.drain(.3)
        require(not quiet.events, "cancelled login emitted late public notifications")
        ok(quiet.ask("login", password="45678901", public_events=True))
        public(quiet, control_state="available")
        alarm(quiet, "normal")
    finally:
        quiet.close()
    print("PASS public-event opt-out: requested reads, page updates, login validation and reset")


def main():
    with tempfile.TemporaryDirectory(prefix="wash-remote-read-") as directory:
        peer = Peer()
        process, output, clients = None, [], []
        try:
            port = free_port()
            process, output, database, log_path = start_process(peer, directory, port)
            stop(process, output)
            seed(directory, database, log_path)
            process, output, database, log_path = start_process(peer, directory, port)
            check_public_event_opt_out(port)
            first = Client(port)
            clients.append(first)
            refused = WebSocket(port, expected_status=409)
            refused.close()
            for kind in ("device_info", "alarm_history", "operation_log"):
                require(first.ask(kind).get("reason") == "login_required", kind + " requires login")
            ok(first.ask("login", password="00123456"))
            public(first, device_link="online", data_valid=True, control_state="available")
            alarm(first, "normal")

            info = ok(first.ask("device_info"))
            require(info.get("program_name") == "wash-panel" and info.get("device_name") == "Risense Car Wash" and
                    info.get("program_version") == "0.1.0" and info.get("protocol_version") == "1" and
                    info.get("machine_category") == 3 and info.get("machine_category_label") == "340" and
                    "chip_serial" not in info, "project device info: %r" % info)
            if not os.path.exists("/sys/class/sunxi_info/sys_info"):
                require(info["device_id"] is None and not info["device_id_available"],
                        "host without chip must not invent an ID")
            require("model" not in info, "invented exact model")
            history = ok(first.ask("alarm_history", page=0))
            tail = ok(first.ask("alarm_history", page=1))
            require(history["total"] == 17 and history["page_size"] == 16 and
                    [row["id"] for row in history["records"]] == [str(i) for i in range(17, 1, -1)] and
                    [row["id"] for row in tail["records"]] == ["1"], "persisted alarm pagination")
            require(history["records"][0]["occurred_at"] == 0 and history["records"][0]["restored_at"] == 0,
                    "unknown history time was fabricated")
            require(ok(first.ask("alarm_history", page=2))["records"] == [], "alarm history end page")
            for kind in ("alarm_history", "operation_log"):
                for value in (-1, .5, "0", 2147483647):
                    require(first.ask(kind, page=value).get("reason") == "bad_json", "page validation " + kind)

            # Startup is the only new log record; wait for its existing deferred flush.
            deadline = time.monotonic() + 4
            while True:
                page = ok(first.ask("operation_log", page=0))
                if page["total"] >= 22 or time.monotonic() >= deadline:
                    break
                time.sleep(.05)
            require(page["total"] == 22, "persisted log total: %r" % page)
            before = [open(log_path + suffix, "rb").read() for suffix in (".2", ".1", "")]
            logs = page["records"]
            for number in (1, 2):
                logs.extend(ok(first.ask("operation_log", page=number))["records"])
            persisted = [row for row in logs if row["session"] == "persisted-fixture"]
            require([row["name"] for row in persisted] ==
                    ["persisted-operation-%02d" % i for i in range(20, -1, -1)], "log order across rotations")
            require(persisted[-1]["operation_id"] == "18446744073709551615", "log ID lost precision")
            require(persisted[1]["result"] == "rejected" and persisted[1]["reason"] == "controller_rejected",
                    "persisted failure was changed to success")
            require(ok(first.ask("operation_log", page=3))["records"] == [], "operation log end page")
            after = [open(log_path + suffix, "rb").read() for suffix in (".2", ".1", "")]
            require(before == after, "read-only queries changed the operation log")

            # The admitted connection replaces its page and keeps public events.
            a, b, c = 239, 240, 241  # Existing readable HR300/301/302 points.
            for point in (a, b):
                reply = ok(first.ask("subscribe", points=[point]))
                require([row["id"] for row in reply["points"]] == [point], "new page current values missing")
                first.event(lambda event: event.get("type") == "points" and
                            any(row["id"] == point and row["quality"] == 2 for row in event["points"]),
                            "page becomes readable")
            first.events = []
            changed = ok(first.ask("subscribe", points=[c]))
            require([row["id"] for row in changed["points"]] == [c], "replacement page current values")
            first.events = []  # Earlier events precede the replacement acknowledgement.
            first.drain(.3)
            require(all([row["id"] for row in event["points"]] == [c]
                        for event in first.events if event.get("type") == "points"), "old page still pushed")

            first.events = []
            ok(first.ask("login", password="45678901"))
            ok(first.ask("control_acquire"))
            public(first, control_state="remote", control_connection=first.hello["connection_id"])
            first.events = []
            ok(first.ask("login", password="45678901"))
            public(first, control_state="remote", control_connection=first.hello["connection_id"])
            require(ok(first.ask("status"))["control_connection"] == first.hello["connection_id"],
                    "public refresh changed the existing login/control behavior")
            ok(first.ask("control_release"))
            public(first, control_state="available", control_connection="0")
            first.events = []
            peer.set_alarm(True)
            alarm(first, "active")
            active_history = ok(first.ask("alarm_history"))
            require(active_history["total"] == 18 and active_history["records"][0]["active"],
                    "active alarm not reflected in existing history")
            active_id = active_history["records"][0]["id"]
            first.events = []
            peer.set_online(False)
            public(first, data_valid=False)
            alarm(first, "unknown")
            unavailable = ok(first.ask("alarm_history"))["records"][0]
            require(unavailable["id"] == active_id and unavailable["active"] and unavailable["restored_at"] == 0,
                    "communication loss falsely cleared an alarm")
            first.events = []
            peer.set_alarm(False)
            peer.set_online(True)
            public(first, device_link="online", data_valid=True)
            alarm(first, "normal")
            restored = ok(first.ask("alarm_history"))["records"][0]
            require(restored["id"] == active_id and not restored["active"] and restored["restored_at"] > 0,
                    "restored alarm history missing")

            # Cancel an outstanding read with logout; no later private result/event.
            first.sequence += 1
            pending = {"type": "operation_log", "request_seq": first.sequence}
            first.sequence += 1
            first.send_many([pending, {"type": "logout", "request_seq": first.sequence}])
            while first.recv().get("type") != "logout":
                pass
            first.events = []
            first.drain(.3)
            require(not first.events, "events/read results escaped after logout")
            require(first.ask("operation_log").get("reason") == "login_required", "logout left read access")
            ok(first.ask("login", password="00123456"))
            public(first, device_link="online", data_valid=True)
            alarm(first, "normal")
            first.drain(.2)
            require(not any(event.get("type") == "points" for event in first.events), "old page survived logout")
            ok(first.ask("operation_log"))
            first.close()
            clients.remove(first)
            reconnected = Client(port)
            clients.append(reconnected)
            ok(reconnected.ask("login", password="00123456"))
            public(reconnected, device_link="online", data_valid=True)
            alarm(reconnected, "normal")
            require(not any(frame[0] in (5, 6, 16) for frame in peer.snapshot()), "read queries wrote to RTU")
            require(peer.error is None, "RTU fixture failed: %r" % peer.error)
            print("PASS remote read: auth, project info, persisted alarm/log pages, exact IDs, read-only files")
            print("PASS public events: single connection, page changes, control ownership, alarm active/unknown/clear, logout/reconnect")
        finally:
            for client in clients:
                client.close()
            if process is not None:
                stop(process, output)
            peer.close()


if __name__ == "__main__":
    main()
