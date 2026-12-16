#!/usr/bin/env python3
"""Page sessions over real local WSS and test-owned RTU; no device/user data.

Python 3.5 compatible. Reuses the existing certificates, login and serial
fixtures and checks actual requests/writes rather than source-code strings.
"""
from __future__ import print_function
import json
import os
import struct
import subprocess
import tempfile
import time

import test_washctl as base
import test_runtime_integration as live
from test_remote_read import Client, ok
from project_test_paths import ROOT

HOME = "c5c9a9e2-f453-4568-b611-242d6f281ba4"
MAINT = "f5bf1894-608d-4bc1-94a6-b539925f3a82"
PARAM = "7829bd7e-090e-44b6-acc4-034e9ec67f88"
BRUSH = "0106a886-646d-4638-ba91-074ddb200c88"
WATER = "ec7a995e-7d3b-43bf-94a0-94216d91eb6c"
SIDE = "0725834a-42aa-4eff-8902-05641955b448"
TOP = "0b6751cd-16d9-4fff-aeac-b9fa522aa0fd"
FACTORY = "b26b4516-447c-4fb9-8e5e-31f4a189c5fa"
OPTIONS = "d2518794-d1a8-417e-93d8-196bba4995bf"
WHEEL_OPTION = OPTIONS + "|d52b3e0b-ea54-42e0-810c-cd207ed123ba|click"
WHEEL_WATER = WATER + "|d1ffe53a-8555-4ae7-a047-30591251153c|click"
require = base.require
OUTPUT = os.path.join(ROOT, "build", "remote-pages-test")
EVIDENCE = {}


class Peer(live.RTUPeer):
    def __init__(self):
        self.reads_online = True
        self.navigation_reply = "ok"
        super(Peer, self).__init__()

    def response(self, frame):
        reply = super(Peer, self).response(frame)
        if frame[1] in (1, 2, 3, 4) and not self.reads_online:
            return None
        if frame[1] == 5 and struct.unpack(">H", frame[2:4])[0] == 9:
            if self.navigation_reply == "timeout":
                return None
            if self.navigation_reply == "rejected":
                return bytes(bytearray([frame[0], 0x85, 3]))
        return reply


def context(page):
    return {"page_id": page["id"], "page_revision": page["revision"]}


def flags(page):
    return ["--page-id", page["id"], "--page-revision", page["revision"]]


def link_to(reply, target):
    return next(item for item in reply["links"] if item["page_id"] == target)


def valid_snapshot(reply):
    require(reply["alarm_total"] == len(reply["alarms"]), "incomplete alarms")
    require([x["index"] for x in reply["alarms"]] == list(range(reply["alarm_total"])), "alarm order")
    points = reply["points"]["points"]
    require(len(points) <= 48 and len(set(x["id"] for x in points)) == len(points), "points bound/duplicates")
    require(reply["page"]["ready"] == all(x["quality"] == 2 for x in points), "whole-page readiness")
    require(all(x["id"].split("|")[0] == reply["page"]["id"] for x in reply["operations"]), "foreign operation")
    size = len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    require(size < 65536, "reply exceeds protocol limit")
    EVIDENCE["maximum_cli_reply_bytes"] = max(size, EVIDENCE.get("maximum_cli_reply_bytes", 0))


class Session(object):
    def __init__(self, fixture, port=None, password="45678901"):
        self.fixture = fixture
        opened = fixture.run(["session-open"], port=port, password=password)
        self.token = opened["session"]
        self.initial_lifetime = opened["valid_for_ms"]
        self.page = None

    def call(self, args, expected=0):
        run = subprocess.run([base.BIN, "--session-stdin", "--background"] + args,
                             input=self.token + "\n", universal_newlines=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        reply = json.loads(run.stdout)
        require(run.returncode == reply["exit_code"] == expected,
                "unexpected CLI result for %r: %r stderr=%r" % (args, reply, run.stderr))
        require(self.token not in run.stdout + run.stderr, "session credential leaked")
        return reply

    def enter(self, target, via=None, expected=0, source=None):
        args = ["page-enter", target]
        source = self.page if source is None else source
        if source:
            args += flags(source)
        if via:
            args += ["--via", via]
        reply = self.call(args, expected)
        if expected == 0:
            valid_snapshot(reply)
            self.page = reply["page"]
        return reply

    def follow(self, reply, target, expected=0):
        link = link_to(reply, target)
        return self.enter(target, link["operation_id"] if link["action_required"] else None, expected)

    def close(self):
        self.call(["session-close"])

    def event(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            batch = self.call(["events"])
            for event in batch["events"]:
                if predicate(event):
                    return event
            time.sleep(.05)
        raise AssertionError("page event missing")


def enter_raw(client, target, page=None, via=None, wait_ms=1000):
    values = context(page) if page else {}
    values.update(target_page_id=target, wait_ms=wait_ms)
    if via:
        values["operation_id"] = via
    return client.ask("page_enter", **values)


def wait_available(client):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        if ok(client.ask("status"))["control_state"] == "available":
            return
        time.sleep(.05)
    raise AssertionError("control did not release")


def set_machine(session, category):
    session.call(["submit", live.RW100, "--value", str(category)])
    require(session.call(["device-info"])["data"]["machine_category"] == category,
            "test machine category not saved")


def check_machine_guards(fixture):
    navigation = [
        (BRUSH, (3, 4)),
        ("1b3690cf-dd5f-446b-ae32-c409b71a59d6", (3,)),
        ("f638a1cf-64a4-473e-8c23-c754557638eb", (1,)),
        ("40950e88-e51e-4a83-83be-0704a7246a35", (1, 2)),
        ("7ed13fb9-a3f0-4e60-9f08-8b564e6d8028", (2,)),
    ]
    matrix = []
    EVIDENCE["machine_guards"] = matrix

    def check_wheel(session, category, operation, address, page=None):
        mark = fixture.mark()
        allowed = category == 1
        reply = session.call(["submit", operation] + (flags(page) if page else []), 0 if allowed else 4)
        writes = [(row[0], row[1], row[2]) for row in fixture.writes(mark)]
        if allowed:
            require(reply["data"]["terminal"] == 1 and len(writes) == 1 and
                    writes[0][:2] == (5, address), "supported wheel operation did not write once")
        else:
            require(reply["reason"] == "condition_not_met" and not writes,
                    "unsupported wheel operation wrote the serial port")
        matrix.append({"category": category, "operation": operation,
                       "page_mode": page is not None, "allowed": allowed, "writes": writes})

    def check_link(session, category, source, target, allowed):
        link = link_to(source, target)
        require(link["allowed"] == allowed, "page link availability disagrees with machine category")
        mark = fixture.mark()
        reply = session.follow(source, target, expected=0 if allowed else 4)
        if not allowed:
            require(link["reason"] == reply["reason"] == "condition_not_met",
                    "page list and entry rejection disagree")
            require(reply["page"]["id"] == source["page"]["id"] and
                    reply["page"]["revision"] == source["page"]["revision"],
                    "denied machine-specific link changed current page")
            require(not fixture.writes(mark), "denied machine-specific link wrote the serial port")
            current = session.call(["page-read"])
            require([point["id"] for point in current["points"]["points"]] ==
                    [point["id"] for point in source["points"]["points"]],
                    "denied navigation changed subscribed points")
        matrix.append({"category": category, "target": target, "allowed": allowed,
                       "writes": [(row[0], row[1], row[2]) for row in fixture.writes(mark)]})
        return session.follow(reply, source["page"]["id"]) if allowed else source

    for category in (3, 2, 1, 4, 5):
        session = Session(fixture)
        try:
            set_machine(session, category)
            # Existing CLI callers must obey the same restrictions without page mode.
            check_wheel(session, category, WHEEL_OPTION, 33)
            check_wheel(session, category, WHEEL_WATER, 81)
            home = session.enter(HOME)
            maintenance = session.follow(home, MAINT)
            for target, categories in navigation:
                maintenance = check_link(session, category, maintenance, target, category in categories)
            water = session.follow(maintenance, WATER)
            check_wheel(session, category, WHEEL_WATER, 81, water["page"])
            maintenance = session.follow(water, MAINT)
            home = session.follow(maintenance, HOME)
            options = session.follow(home, OPTIONS)
            check_wheel(session, category, WHEEL_OPTION, 33, options["page"])
            home = session.follow(options, HOME)
            params = session.follow(home, PARAM)
            check_link(session, category, params, TOP, category in (1, 3, 4))
        finally:
            session.close()


def check_cli(fixture):
    session = Session(fixture)
    try:
        set_machine(session, 3)
        pages = session.call(["pages"])["data"]["pages"]
        require(len(pages) == 24 and max(p["read_count"] for p in pages) == 35, "page scope or read capacity changed")
        require(not session.call(["page-current"])["data"]["page_mode"], "fresh session already in page mode")
        require(session.enter(MAINT, expected=4)["reason"] == "page_entry_required", "bypassed entry action")
        fixture.peer.reads_online = False
        home = session.enter(HOME)
        require(not home["page"]["ready"], "invalid reads reported ready")
        EVIDENCE["enter_waiting"] = home
        revision = home["page"]["revision"]
        require(session.call(["page-current"])["page"]["revision"] == revision, "read changed revision")
        waiting = session.call(["page-read", "--timeout-ms", "100"], 5)
        valid_snapshot(waiting)
        require(waiting["reason"] == "points_timeout" and not waiting["page"]["ready"], "strict page read changed meaning")
        fixture.peer.reads_online = True
        update = session.event(lambda e: e.get("type") == "points" and e.get("page", {}).get("ready"))
        require(update["page"]["revision"] == revision and all(x["quality"] == 2 for x in update["points"]), "ready update lost page context")
        require(any(x["value"] == 0 for x in update["points"]), "zero-value readiness not exercised")
        EVIDENCE["ready_event"] = update
        good = session.call(["page-read"])
        valid_snapshot(good)
        require(good["page"]["revision"] == revision, "page-read repeated enter")
        require(good["valid_for_ms"] < session.initial_lifetime, "background page reads prolonged login")
        home_ids = [p["id"] for p in good["points"]["points"]]
        foreign = next(p for p in (199, 201, 0) if p not in home_ids)
        for command in (["status", "--points", str(foreign)], ["snapshot", "--points", str(foreign)], ["watch-clear"]):
            require(session.call(command, 4)["reason"] == "page_points_mismatch", "legacy read bypass")
        marker = fixture.mark()
        require(session.follow(home, MAINT)["transition"]["terminal"] == 1, "enter action unconfirmed")
        maintenance = session.call(["page-read"])
        valid_snapshot(maintenance)
        require(len(fixture.writes(marker)) == 1, "enter action repeated")
        revision = session.page["revision"]
        session.enter(MAINT)
        require(session.page["revision"] == revision and len(fixture.writes(marker)) == 1, "same-page request repeated action")
        brush = session.follow(maintenance, BRUSH)
        brush = session.call(["page-read"])
        valid_snapshot(brush)
        require(session.call(["submit", live.MOMENTARY], 4)["reason"] == "page_context_required", "context omitted")
        require(session.call(["submit", live.MOMENTARY] + flags(home["page"]), 4)["reason"] == "stale_page", "old page accepted")
        require(session.call(["submit", base.PARAMETER, "--value", "8"] + flags(brush["page"]), 4)["reason"] == "operation_not_on_page", "foreign operation accepted")
        press = session.call(["press", live.MOMENTARY] + flags(brush["page"]))
        require(press["lease_ms"] > 0, "page press failed")
        require(session.enter(MAINT, expected=4)["reason"] == "press_busy", "page switch while held")
        release = session.call(["press-release"])
        require(release["cleanup"]["state"] == "retained", "release without page context failed")
        require(session.call(["result", press["data"]["ref"]])["data"]["terminal"] == 1, "old result query rejected")
        fixture.peer.set_alarm(True)
        active = session.event(lambda e: e.get("type") == "alarms_changed" and any(a["state"] == "active" for a in e["alarms"]))
        require("page" not in active, "public alarm incorrectly scoped")
        EVIDENCE["alarm_event"] = active
        maintenance = session.follow(brush, MAINT)
        water = session.follow(maintenance, WATER)
        session.call(["page-read"])
        for event in session.call(["events"])["events"]:
            if event.get("type") == "points":
                require(event["page"]["revision"] == water["page"]["revision"], "old page event survived enter barrier")
        fixture.peer.set_alarm(False)
        session.event(lambda e: e.get("type") == "alarms_changed" and any(a["state"] == "normal" for a in e["alarms"]))
        fixture.peer.reads_online = False
        invalid = session.event(lambda e: e.get("type") == "points" and e.get("page", {}).get("ready") is False)
        require(invalid["page"]["revision"] == water["page"]["revision"], "invalidity changed revision")
        fixture.peer.reads_online = True
        session.event(lambda e: e.get("type") == "points" and e.get("page", {}).get("ready") is True)
        maintenance = session.follow(water, MAINT)
        home = session.follow(maintenance, HOME)
        require(home["transition"]["terminal"] == 1, "exit action not confirmed")
        params = session.follow(home, PARAM)
        side = session.follow(params, SIDE)
        result = session.call(["submit", base.PARAMETER, "--value", "8"] + flags(side["page"]))
        require(result["data"]["terminal"] == 1 and result["cleanup"]["state"] == "retained", "page parameter save")
        require(all(op["required_level"] >= 2 for op in side["operations"]), "parent permission omitted")
        params = session.follow(side, PARAM)
        top = session.follow(params, TOP)
        params = session.follow(top, PARAM)
        home = session.follow(params, HOME)
        stats = session.follow(home, "8a914e90-1fa5-4637-a037-dc2ae066c390")
        valid_snapshot(session.call(["page-read"]))
        require(len(stats["points"]["points"]) == 35, "large page incomplete")
        EVIDENCE["statistics_page"] = stats
        session.call(["events"])
        time.sleep(8)
        overflow = session.call(["events"])
        require(overflow["overflow"] is True, "notification overflow not reported")
        restored = session.call(["page-read"])
        valid_snapshot(restored)
        require(restored["page"]["revision"] == stats["page"]["revision"], "overflow recovery reentered page")
        writes = [(w[0], w[1], w[2]) for w in fixture.writes(marker)]
        require(writes == [(5, 9, 65280), (5, 64, 65280), (5, 64, 0), (5, 9, 0),
                           (6, 57, 8), (5, 9, 65280), (5, 9, 0)], "repeated or unexpected writes: %r" % writes)
        EVIDENCE["flow_writes"] = writes
    finally:
        fixture.peer.reads_online = True
        fixture.peer.set_alarm(False)
        session.close()


def check_device_guards(fixture):
    fixture.run(["submit", live.RW100, "--value", "3"])
    client = Client(fixture.port)
    try:
        client.login()
        client.sequence = 1
        home = ok(enter_raw(client, HOME))
        valid_snapshot(home)
        nav = link_to(home, MAINT)
        mark = fixture.mark()
        require(enter_raw(client, MAINT, home["page"])["reason"] == "page_action_required", "implicit business navigation")
        require(enter_raw(client, BRUSH, home["page"])["reason"] == "page_link_required", "bypassed maintenance parent")
        ok(client.ask("control_acquire"))
        denied = client.ask("submit", operation_id=nav["operation_id"], **context(home["page"]))
        require(denied["reason"] == "page_enter_required", "old submit bypassed page navigation")
        require(client.ask("submit", operation_id=live.MOMENTARY)["reason"] == "page_context_required", "raw write without page context")
        maintenance = ok(enter_raw(client, MAINT, home["page"], nav["operation_id"]))
        brush = ok(enter_raw(client, BRUSH, maintenance["page"]))
        pressed = ok(client.ask("press", operation_id=live.MOMENTARY, **context(brush["page"])))
        require(enter_raw(client, MAINT, brush["page"])["reason"] == "release_pending", "device switched while press active")
        ok(client.ask("release", press_token=pressed["press_token"]))
        ok(client.ask("control_release"))
        wait_available(client)
        require(client.ask("subscribe", points=[])["reason"] == "page_points_mismatch", "raw clear bypass")
        require(client.ask("snapshot", points=[199], wait_ms=0)["reason"] == "page_points_mismatch", "raw snapshot bypass")
        require(client.ask("login", password="45678901")["reason"] == "page_mode_active", "relogin removed page constraints")
        current = ok(client.ask("page_current"))
        require(current["page"]["revision"] == brush["page"]["revision"], "denied request changed page")
        ok(client.ask("logout"))
        ok(client.ask("login", password="45678901"))
        require(not ok(client.ask("page_current"))["page_mode"], "new login retained old page")
        fresh = ok(enter_raw(client, HOME))
        require(fresh["page"]["revision"] != home["page"]["revision"], "revision reused after login")
        require(len(fixture.writes(mark)) == 3, "guard checks wrote device")
    finally:
        client.close()


def check_permissions(fixture):
    session = Session(fixture, password="00123456")
    try:
        home = session.enter(HOME)
        denied = session.follow(home, PARAM, expected=4)
        require(denied["reason"] == "permission_denied" and denied["page"]["id"] == HOME, "protected page changed on denial")
        require(session.enter(SIDE, expected=4)["reason"] == "page_link_required", "skipped protected parent")
    finally:
        session.close()


def check_transition_failures(fixture):
    for failure, code in (("rejected", 4), ("timeout", 5)):
        session = Session(fixture)
        try:
            home = session.enter(HOME)
            mark = fixture.mark()
            fixture.peer.navigation_reply = failure
            failed = session.follow(home, MAINT, expected=code)
            require(failed["page"]["id"] == HOME and failed["page"]["revision"] == home["page"]["revision"], "failed action committed page")
            require(failed["transition"]["terminal"] < 0, "missing failed action receipt")
            require(failed["reason"] in ("transition_rejected", "transition_unconfirmed"), "misleading accepted reason")
            session.call(["page-current"])
            session.call(["page-read"])
            require(len(fixture.writes(mark)) == 1, "failed entry was retried")
            EVIDENCE[failure + "_transition"] = failed
        finally:
            fixture.peer.navigation_reply = "ok"
            session.close()


class ReplyDrop(base.DropProxy):
    """Drop one reply but continue relaying later read/cleanup requests."""
    def relay(self, stream, upstream):
        while not self.done.is_set():
            message = self.read(stream)
            self.messages.append(message["type"])
            reply = upstream.request(message)
            if message["type"] == self.drop_type and not self.dropped:
                self.dropped = True
                require(reply["status"] == "ok", "drop fixture did not observe success")
                continue
            self.send(stream, reply)


def check_lost_reply(fixture):
    proxy = ReplyDrop(fixture, "never")
    session = Session(fixture, port=proxy.port)
    try:
        home = session.enter(HOME)
        proxy.drop_type = "page_enter"
        mark = fixture.mark()
        link = link_to(home, MAINT)
        missing = session.call(["page-enter", MAINT, "--via", link["operation_id"], "--timeout-ms", "300"] + flags(home["page"]), 5)
        require("page" not in missing and proxy.dropped, "CLI invented a confirmed page")
        current = session.call(["page-current"])
        require(current["page"]["id"] == MAINT, "read-only reconciliation lost committed page")
        ticket = missing["request"]
        found = session.call(["result", "--boot-id", ticket["boot_id"], "--connection-id", ticket["connection_id"],
                              "--request-seq", str(ticket["request_seq"])])
        require(found["data"]["terminal"] == 1 and len(fixture.writes(mark)) == 1, "lost reply repeated original action")
        EVIDENCE["lost_reply"] = missing
    finally:
        session.close()
        proxy.close()


def check_disconnect(fixture):
    proxy = base.DropProxy(fixture, "never")
    session = Session(fixture, port=proxy.port)
    try:
        home = session.enter(HOME)
        proxy.drop_type = "page_enter"
        mark = fixture.mark()
        link = link_to(home, MAINT)
        lost = session.call(["page-enter", MAINT, "--via", link["operation_id"]] + flags(home["page"]), 5)
        require("page" not in lost and proxy.dropped, "disconnect invented current page")
        require(session.call(["page-current"], 3)["reason"] == "session_expired", "disconnected session reused")
    finally:
        proxy.close()
    fresh = Session(fixture)
    try:
        require(not fresh.call(["page-current"])["data"]["page_mode"], "reconnect silently restored page")
        ticket = lost["request"]
        result = fresh.call(["result", "--boot-id", ticket["boot_id"], "--connection-id", ticket["connection_id"],
                             "--request-seq", str(ticket["request_seq"])])
        require(result["data"]["terminal"] == 1 and len(fixture.writes(mark)) == 1, "reconnect repeated navigation")
    finally:
        fresh.close()


def check_disconnect_press(fixture):
    fixture.run(["submit", live.RW100, "--value", "3"])
    client = Client(fixture.port)
    mark = fixture.mark()
    try:
        client.login()
        client.sequence = 1
        home = ok(enter_raw(client, HOME))
        ok(client.ask("control_acquire"))
        maintenance = ok(enter_raw(client, MAINT, home["page"], link_to(home, MAINT)["operation_id"]))
        brush = ok(enter_raw(client, BRUSH, maintenance["page"]))
        ok(client.ask("press", operation_id=live.MOMENTARY, **context(brush["page"])))
    finally:
        client.close()
    fixture.peer.wait(lambda rows: any(row[:3] == (5, 64, 0) for row in rows[mark:]), "disconnected page press release")
    fresh = Session(fixture)
    try:
        require(not fresh.call(["page-current"])["data"]["page_mode"], "new connection kept page")
        require([(w[0], w[1], w[2]) for w in fixture.writes(mark)] ==
                [(5, 9, 65280), (5, 64, 65280), (5, 64, 0)], "disconnect duplicated or omitted release")
    finally:
        fresh.close()


def main():
    os.makedirs(OUTPUT, exist_ok=True)
    original_peer = base.Peer
    base.Peer = Peer
    results = []
    try:
        for check in (check_machine_guards, check_cli, check_device_guards, check_permissions, check_transition_failures, check_lost_reply, check_disconnect, check_disconnect_press):
            with tempfile.TemporaryDirectory(prefix="pages-", dir=OUTPUT) as directory:
                fixture = base.Fixture(directory)
                started = time.monotonic()
                try:
                    check(fixture)
                    results.append({"case": check.__name__, "passed": True, "seconds": round(time.monotonic() - started, 2)})
                    print(check.__name__ + " PASS", flush=True)
                finally:
                    fixture.close()
    finally:
        base.Peer = original_peer
        with open(os.path.join(OUTPUT, "summary.json"), "w") as stream:
            json.dump({"cases": results, "evidence": EVIDENCE}, stream, ensure_ascii=False, indent=2)
    print("remote pages: %d isolated groups PASS" % len(results))


if __name__ == "__main__":
    main()
