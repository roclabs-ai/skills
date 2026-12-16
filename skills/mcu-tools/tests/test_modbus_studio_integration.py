#!/usr/bin/env python3
"""Opt-in real Modbus Studio RTU/WSS checks; isolated files, Python 3.5+."""
from __future__ import print_function

import argparse
import csv
import hashlib
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback

import test_runtime_integration as h


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


class Session(object):
    def __init__(self, run):
        self.run = run
        self.client = h.WebSocket(run.port)
        self.sequence = 0
        self.closed = False
        run.clients.append(self)
        require(self.request("login", password="45678901")["status"] == "ok", "login failed")

    def request(self, kind, sequence=None, **fields):
        if sequence is None:
            self.sequence += 1
            sequence = self.sequence
        fields.update(type=kind, request_seq=sequence)
        response = self.client.request(fields)
        self.run.journal("wss.jsonl", {
            "connection_id": self.client.hello["connection_id"],
            "request": dict((k, v) for k, v in fields.items() if k != "password"),
            "response": response})
        return response

    def acquire(self):
        deadline = time.monotonic() + 4
        while True:
            response = self.request("control_acquire")
            if response.get("status") == "ok":
                return response
            require(time.monotonic() < deadline, "control unavailable: %r" % response)
            time.sleep(.05)

    def terminal(self, reference=None, identity=None):
        deadline = time.monotonic() + 4
        while True:
            response = (self.request("query", ref=reference) if reference else
                        self.request("query_request", **identity))
            if response.get("terminal") in (1, -1, -2):
                return response
            require(time.monotonic() < deadline, "result never completed: %r" % response)
            time.sleep(.03)

    def wait_points(self, expected, identifiers):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            message = self.client.recv()
            self.run.journal("wss.jsonl", {"connection_id": self.client.hello["connection_id"],
                                           "push": message})
            if message.get("type") != "points":
                continue
            points = message["points"]
            require([p["id"] for p in points] == identifiers, "subscription membership changed")
            values = dict((p["id"], p["value"]) for p in points if p["quality"] == 2)
            if all(values.get(key) == value for key, value in expected.items()):
                return message
        raise AssertionError("fresh subscribed values never arrived")

    def close(self):
        if not self.closed:
            self.client.close()
            self.closed = True


class Run(object):
    def __init__(self, output):
        self.output = output
        self.clients, self.handles, self.lines = [], [], []
        self.process = self.driver = self.relay = None
        self.collected = {}
        self.result = {"tests": {}, "commands": [], "success": False}

    def journal(self, name, value):
        with open(os.path.join(self.output, name), "a") as stream:
            stream.write(json.dumps(value) + "\n")

    def control(self, **message):
        self.driver.stdin.write(json.dumps(message) + "\n")
        self.driver.stdin.flush()
        require(select.select([self.driver.stdout], [], [], 5)[0], "runtime control reply timed out")
        line = self.driver.stdout.readline()
        require(line, "Modbus Studio runtime exited")
        response = json.loads(line)
        if message["cmd"] == "logs":
            for frame in response:
                self.collected[frame["id"]] = frame
            evidence = {"frame_count": len(response)}
        elif message["cmd"] == "snapshot":
            evidence = {"coil6": response["coils"][6], "coil64": response["coils"][64],
                        "holding57": response["holdingRegisters"][57]}
        else:
            evidence = response
        self.journal("driver-control.jsonl", {"request": message, "response": evidence})
        return response

    def frames(self):
        self.control(cmd="logs")
        return sorted(self.collected.values(), key=lambda row: int(row["id"].split("-")[-1]))

    def marker(self):
        frames = self.frames()
        return int(frames[-1]["id"].split("-")[-1]) if frames else 0

    def writes(self, marker, address=None):
        return [row for row in self.frames()
                if int(row["id"].split("-")[-1]) > marker and row.get("direction") == "rx"
                and row.get("functionCode") in (5, 6, 16)
                and (address is None or row.get("address") == address)]

    def wait_writes(self, marker, count, address=None, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            rows = self.writes(marker, address)
            if len(rows) >= count:
                return rows
            require(time.monotonic() < deadline, "expected RTU write was not received")
            time.sleep(.03)

    def pair(self, marker):
        rows = self.wait_writes(marker, 2, 64)
        time.sleep(.15)
        rows = self.writes(marker, 64)
        require([row["quantity"] for row in rows] == [65280, 0], "not exactly one ON/OFF pair")
        require(self.control(cmd="snapshot")["coils"][64] == 0, "slave remained ON")
        return rows

    def session(self):
        return Session(self)

    def passed(self, name, evidence):
        self.result["tests"][name] = {"pass": True, "evidence": evidence}
        print("PASS " + name, flush=True)

    def launch(self, driver_binary):
        socat = shutil.which("socat")
        require(socat, "socat is required for an isolated PTY pair")
        self.device = os.path.join(self.output, "mcu-pty")
        studio = os.path.join(self.output, "studio-pty")
        relay_log = open(os.path.join(self.output, "serial-frames.log"), "w")
        studio_log = open(os.path.join(self.output, "studio.log"), "w")
        self.handles.extend([relay_log, studio_log])
        command = [socat, "-d", "-d", "-x", "pty,raw,echo=0,link=" + self.device,
                   "pty,raw,echo=0,link=" + studio]
        self.result["commands"].append(command)
        self.relay = subprocess.Popen(command, stderr=relay_log)
        deadline = time.monotonic() + 5
        while not (os.path.exists(self.device) and os.path.exists(studio)):
            require(self.relay.poll() is None and time.monotonic() < deadline, "PTY startup failed")
            time.sleep(.03)
        command = [driver_binary, studio]
        self.result["commands"].append(command)
        self.driver = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=studio_log, universal_newlines=True)
        require(select.select([self.driver.stdout], [], [], 10)[0], "runtime startup timed out")
        require(json.loads(self.driver.stdout.readline()).get("ready"), "runtime startup failed")
        self.port = h.free_port()
        self.process, self.lines, unused_db, unused_log = h.start_process(self, self.output, self.port)
        self.result["commands"].append(self.process.args)

    def close(self):
        for client in self.clients:
            client.close()
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        with open(os.path.join(self.output, "mcu.log"), "w") as stream:
            stream.write("\n".join(self.lines) + "\n")
        if self.driver and self.driver.poll() is None:
            try:
                self.frames()
                self.driver.stdin.write('{"cmd":"quit"}\n')
                self.driver.stdin.flush()
                self.driver.wait(timeout=5)
            except Exception:
                self.driver.terminate()
                self.driver.wait(timeout=5)
        if self.relay and self.relay.poll() is None:
            self.relay.terminate()
            self.relay.wait(timeout=5)
        for handle in self.handles:
            handle.close()
        with open(os.path.join(self.output, "studio-frames.json"), "w") as stream:
            json.dump(list(self.collected.values()), stream, indent=2)
        self.result["process_exit_codes"] = dict((name, process.poll()) for name, process in
            (("mcu", self.process), ("studio", self.driver), ("socat", self.relay)) if process)


def check_disconnect(run):
    owner = run.session()
    owner.acquire()
    marker = run.marker()
    require(owner.request("press", operation_id=h.MOMENTARY).get("press_token"), "press rejected")
    run.wait_writes(marker, 1, 64)
    require(run.control(cmd="snapshot")["coils"][64] == 1, "ON not observed before disconnect")
    started = time.monotonic()
    owner.close()
    rows = run.pair(marker)
    replacement = run.session()
    acquired = replacement.acquire()
    replacement.close()
    run.passed("disconnect_release", {"writes": rows, "reacquire": acquired,
                                      "host_elapsed_ms": round((time.monotonic() - started) * 1000)})


def check_heartbeat(run):
    owner = run.session()
    owner.acquire()
    marker = run.marker()
    require(owner.request("press", operation_id=h.MOMENTARY).get("press_token"), "press rejected")
    run.wait_writes(marker, 1, 64)
    require(owner.request("heartbeat")["status"] == "ok", "heartbeat rejected")
    started = time.monotonic()
    rows = run.pair(marker)
    elapsed = time.monotonic() - started
    denied = owner.request("submit", operation_id=h.START)
    require(denied.get("reason") == "no_control", "expired control still accepted an operation")
    require(not run.writes(marker, 6), "expired controller wrote to slave")
    acquired = owner.acquire()
    owner.close()
    run.passed("heartbeat_expiry", {"writes": rows, "denied": denied, "reacquire": acquired,
                                    "host_elapsed_ms": round(elapsed * 1000)})


def check_duplicate(run):
    client = run.session()
    client.acquire()
    marker = run.marker()
    first = client.request("submit", operation_id=h.START)
    sequence = client.sequence
    duplicate = client.request("submit", sequence=sequence, operation_id=h.START)
    conflict = client.request("submit", sequence=sequence, operation_id=h.START, value=1)
    require(first.get("ref") and first["ref"] == duplicate.get("ref"), "duplicate lost original result")
    require(conflict.get("reason") == "request_conflict", "conflicting duplicate was accepted")
    result = client.terminal(first["ref"])
    require(result.get("terminal") == 1, "original command unconfirmed")
    stale = client.request("submit", sequence=sequence, operation_id=h.START)
    require(stale.get("reason") == "stale_request", "old sequence accepted after query")
    rows = run.writes(marker)
    require(len(rows) == 1 and rows[0]["address"] == 6, "duplicate produced extra RTU writes")
    client.close()
    run.passed("duplicate_and_conflict", {"first": first, "duplicate": duplicate, "conflict": conflict,
                                          "stale": stale, "result": result, "writes": rows})


def check_other_client(run):
    owner = run.session()
    owner.acquire()
    marker = run.marker()
    pressed = owner.request("press", operation_id=h.MOMENTARY)
    require(pressed.get("press_token"), "press rejected")
    run.wait_writes(marker, 1, 64)
    other = run.session()
    replies = [other.request("control_acquire"), other.request("submit", operation_id=h.START),
               other.request("release", press_token=pressed["press_token"])]
    require(all(reply.get("status") != "ok" for reply in replies), "another client stole control")
    require(len(run.writes(marker)) == 1 and run.control(cmd="snapshot")["coils"][64] == 1,
            "unauthorized operation changed the held output")
    released = owner.request("release", press_token=pressed["press_token"])
    require(owner.terminal(released["ref"])["terminal"] == 1, "owner release unconfirmed")
    rows = run.pair(marker)
    owner.close()
    other.close()
    run.passed("second_client_rejected", {"denials": replies, "writes": rows})


def check_query_after_disconnect(run):
    sender = run.session()
    sender.acquire()
    marker = run.marker()
    sender.sequence += 1
    message = {"type": "submit", "request_seq": sender.sequence, "operation_id": h.START}
    sender.client.send(message)
    run.journal("wss.jsonl", {"request_without_reading_reply": message})
    run.wait_writes(marker, 1, 6)
    identity = {"boot_id": sender.client.hello["boot_id"],
                "connection_id": sender.client.hello["connection_id"], "target_seq": sender.sequence}
    sender.close()
    viewer = run.session()
    result = viewer.terminal(identity=identity)
    require(result["terminal"] == 1, "reconnected query did not recover original outcome")
    time.sleep(.15)
    rows = run.writes(marker)
    require(len(rows) == 1 and rows[0]["address"] == 6, "query/reconnection replayed the command")
    viewer.close()
    run.passed("query_after_lost_reply", {"identity": identity, "result": result, "writes": rows})


def check_subscriptions(run):
    viewer = run.session()
    first = viewer.request("subscribe", points=[199, 201])
    require(first["status"] == "ok", "initial readable subscription rejected")
    evidence = []
    for index, points in enumerate(([10], [199, 10], [10, 199])):
        denied = viewer.request("subscribe", points=points)
        require(denied.get("status") == "denied" and denied.get("reason") == "point_not_readable",
                "incorrect unreadable-point result: %r" % denied)
        run.control(cmd="set", area="holding-register", address=257, value=21 + index)
        run.control(cmd="set", area="holding-register", address=261, value=index % 2)
        update = viewer.wait_points({199: 21 + index, 201: index % 2}, [199, 201])
        evidence.append({"denied": denied, "retained_subscription_update": update})
    replacement = viewer.request("subscribe", points=[199])
    require(replacement["status"] == "ok" and len(replacement["points"]) == 1, "replacement failed")
    run.control(cmd="set", area="holding-register", address=257, value=77)
    replaced = viewer.wait_points({199: 77}, [199])
    cleared = viewer.request("subscribe", points=[])
    require(cleared.get("status") == "ok" and cleared.get("points") == [], "unsubscribe failed")
    run.control(cmd="set", area="holding-register", address=257, value=78)
    viewer.client.tls.settimeout(.4)
    try:
        unexpected = viewer.client.recv()
        require(unexpected.get("type") != "points", "unsubscribe still pushed points")
    except socket.timeout:
        pass
    viewer.close()
    run.passed("invalid_subscription_retains_previous", {
        "cases": evidence, "replacement": replaced, "unsubscribe": cleared})


def check_subscription_capacity(run):
    with open(os.path.join(h.ROOT, "config", "modbus-map.csv")) as stream:
        rows = list(csv.DictReader(stream))
    readable = [index for index, point in enumerate(rows)
                if int(point["read_fc"]) and point["access"] != "write"]
    clients = [run.session() for unused in range(3)]
    evidence = []
    for index, client in enumerate(clients):
        selected = readable[index * 48:(index + 1) * 48]
        reply = client.request("subscribe", points=selected)
        require(reply.get("status") == "ok" and [p["id"] for p in reply["points"]] == selected,
                "48-point subscription failed")
        point = rows[selected[0]]
        value = 1 if point["area"] == "0X" else 31 + index
        run.control(cmd="set", area="coil" if point["area"] == "0X" else "holding-register",
                    address=int(point["main_addr"]) - 1, value=value)
        pushed = client.wait_points({selected[0]: value}, selected)
        evidence.append({"selected": selected, "push": pushed})
    clients[0].close()
    for index in (1, 2):
        selected = readable[index * 48:(index + 1) * 48]
        point = rows[selected[0]]
        value = 0 if point["area"] == "0X" else 41 + index
        run.control(cmd="set", area="coil" if point["area"] == "0X" else "holding-register",
                    address=int(point["main_addr"]) - 1, value=value)
        evidence[index]["after_other_disconnect"] = clients[index].wait_points({selected[0]: value}, selected)
    for client in clients:
        client.close()
    run.passed("three_clients_144_points", evidence)


def check_parameter(run):
    client = run.session()
    client.acquire()
    marker = run.marker()
    operation = "0725834a-42aa-4eff-8902-05641955b448|6789d3cf-39be-4a63-a6b5-b3ec62dfc363|input"
    submitted = client.request("submit", operation_id=operation, value=8)
    require(submitted.get("ref"), "parameter rejected")
    result = client.terminal(submitted["ref"])
    require(result["terminal"] == 1 and run.control(cmd="snapshot")["holdingRegisters"][57] == 8,
            "parameter not confirmed in slave memory")
    rows = run.writes(marker)
    require(len(rows) == 1 and rows[0]["address"] == 57, "unexpected parameter write sequence")
    client.close()
    run.passed("parameter_write", {"result": result, "writes": rows})


def build_driver(repository, output):
    directory = os.path.join(output, "driver")
    os.makedirs(os.path.join(directory, "src"))
    fixture = os.path.join(os.path.dirname(__file__), "fixtures", "modbus_studio_integration", "main.rs")
    shutil.copyfile(fixture, os.path.join(directory, "src", "main.rs"))
    with open(os.path.join(directory, "Cargo.toml"), "w") as stream:
        stream.write('[package]\nname = "mcu-studio-isolated-test"\nversion = "0.1.0"\nedition = "2021"\n'
                     '[dependencies]\nmodbus-runtime = { path = %s }\n'
                     'tokio = { version = "1", features = ["full"] }\nserde_json = "1"\n' %
                     json.dumps(os.path.join(repository, "src-tauri", "crates", "runtime")))
    target = os.path.join(h.ROOT, "build", "modbus-studio-cargo-target")
    with open(os.path.join(output, "driver-build.log"), "w") as log:
        subprocess.check_call(["cargo", "build", "--offline", "--manifest-path",
                               os.path.join(directory, "Cargo.toml"), "--target-dir", target],
                              cwd=h.ROOT, stdout=log, stderr=subprocess.STDOUT)
    return os.path.join(target, "debug", "mcu-studio-isolated-test")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modbus-root", default=os.path.join(os.path.dirname(h.ROOT), "modbus"))
    parser.add_argument("--output", help="new output directory; existing results are never overwritten")
    args = parser.parse_args()
    repository = os.path.abspath(args.modbus_root)
    require(os.path.isfile(os.path.join(repository, "src-tauri", "crates", "runtime", "Cargo.toml")),
            "--modbus-root must point to the Modbus Studio source checkout")
    os.makedirs(os.path.join(h.ROOT, "build"), exist_ok=True)
    output = os.path.abspath(args.output) if args.output else tempfile.mkdtemp(
        prefix="modbus-studio-", dir=os.path.join(h.ROOT, "build"))
    if not os.path.isdir(output):
        os.makedirs(output)
    require(not os.path.exists(os.path.join(output, "result.json")), "choose a new output directory")
    run = Run(output)
    try:
        with open(os.path.join(output, "mcu-build.log"), "w") as log:
            subprocess.check_call(["make", "headless-host-rtu", "build/wss-test/cert.pem"], cwd=h.ROOT,
                                  stdout=log, stderr=subprocess.STDOUT)
        driver = build_driver(repository, output)
        run.result.update(topology="MCU WSS -> real libmodbus -> isolated PTYs -> Modbus Studio Rust RTU runtime",
                          modbus_repository=repository,
                          modbus_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository).decode().strip(),
                          binary_sha256=digest(h.BIN), runtime_driver_sha256=digest(driver),
                          source_hashes=dict((path, digest(os.path.join(h.ROOT, path))) for path in
                              ("src/business/wash_ops.c", "src/business/wash_ops.h", "src/net/wash_net.c")))
        run.launch(driver)
        for check in (check_disconnect, check_heartbeat, check_duplicate, check_other_client,
                      check_query_after_disconnect, check_subscriptions, check_subscription_capacity,
                      check_parameter):
            check(run)
        run.result["success"] = True
    except Exception as error:
        run.result["failure"] = str(error)
        traceback.print_exc()
    finally:
        run.close()
        run.result["boundaries"] = ["Local host only; no hardware, deployment or Modbus Studio desktop UI",
                                    "Rust runtime uses its real RTU implementation; no Python slave substitute"]
        with open(os.path.join(output, "result.json"), "w") as stream:
            json.dump(run.result, stream, indent=2)
        print("Evidence: " + output)
    return 0 if run.result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
