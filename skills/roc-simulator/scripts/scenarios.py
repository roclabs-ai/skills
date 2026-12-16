"""Local scenarios against the simulator's own virtual ports, never a caller-supplied serial path."""
import os
import re
import select
import sys
import time

from runtime import COMMERCIAL, LFT, check, devices, snapshot


def wait_for(read, expected, label, seconds=3):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if value == expected:
            return
        check(time.monotonic() < deadline, f"{label}: expected {expected}, got {value}")
        time.sleep(.03)


def virtual_port(path):
    check(re.fullmatch(r"/dev/(?:ttys[0-9]+|pts/[0-9]+)", path), "Expected a virtual terminal")
    return os.fdopen(os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NOFOLLOW), "r+b", buffering=0)


def lft_frame(ui, *payload):
    body = bytes([len(payload), ui, *payload])
    return b"rr" + body + bytes([sum(body) % 256, 13, 10])


def read_exact(port, size, deadline):
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        check(remaining > 0 and select.select([port], [], [], remaining)[0], "Virtual port timeout")
        part = port.read(size - len(data))
        check(part, "Virtual port disconnected")
        data.extend(part)
    return bytes(data)


def lft_reply(port, ui):
    # A fresh board sends LEN = UI + DATA. Other traffic can precede the reply.
    deadline = time.monotonic() + 4
    while True:
        header = read_exact(port, 3, deadline)
        check(header[:2] == b"rr" and header[2] > 0, "Invalid LFT header")
        body = read_exact(port, header[2] + 3, deadline)
        check(body[-2:] == b"\r\n" and (header[2] + sum(body[:-3])) % 256 == body[-3],
              "Invalid LFT checksum or tail")
        if body[0] == ui:
            return body[1:-3]


def decode_cash_record(record):
    check(len(record) == 15 and record[1] == 1, "LFT cash completion record")
    return dict(sequence=record[0], recordType=record[1],
                paidAmount=int.from_bytes(record[2:5], "big"),
                cashInserted=int.from_bytes(record[5:8], "big"),
                waterValue=int.from_bytes(record[12:14], "big"))


def lft_order(api):
    records = []
    state = api.state()["lftWater"]["state"]
    check(state["Virtual"], "Expected virtual LFT")
    api.call(LFT + "/actions/insert-full", {}, expect=409)
    with virtual_port(state["Port"]) as port:
        def order():
            return api.state()["lftWater"]["state"]["Board"]["Order"]

        def phase(number):
            wait_for(lambda: order()["Phase"], number, "LFT order phase")

        port.write(lft_frame(6, 0))
        check(len(lft_reply(port, 3)) == 51, "LFT startup parameters")
        # Use the same button, method and completion ACK as TestCashPurchase.
        for _ in range(2):
            port.write(lft_frame(1, 1, 0, 0, 0, 0))
            phase(1)
            port.write(lft_frame(4, 1))
            phase(2)
            check(lft_reply(port, 4) == bytes([1]), "Cash method ACK")
            price = order()["Price"]
            check(price > 1, "Expected a divisible test price")
            api.call(LFT + "/actions/insert", {"amount": price - 1})
            check(order()["Paid"] == price - 1 and order()["Phase"] == 2, "Partial payment")
            api.call(LFT + "/actions/insert-full", {})
            phase(4)
            port.write(lft_frame(2, 1, 0, 0, 0, 0, 0))
            phase(5)
            api.call(LFT + "/actions/finish-dispense", {})
            phase(7)
            record = lft_reply(port, 8)
            records.append(decode_cash_record(record))
            port.write(lft_frame(6, 1))
            phase(0)
            check(order()["Paid"] == 0, "Payment leaked to next order")
    for reply in ("none", "ok"):
        api.call(LFT + "/config", {"switches": {"posReply": reply}}, "PUT")
        check(api.state()["lftWater"]["config"]["switches"]["posReply"] == reply, "POS switch")
    return records


def read_board(port, name):
    src, kind, size, order = {"control": (2, 0, 48, "big"), "heater": (3, 9, 6, "little")}[name]
    deadline = time.monotonic() + 4
    header = read_exact(port, 7, deadline)
    check(header[:5] == bytes([0xa5, 0x5a, src, 1, kind]), f"Unexpected {name} header")
    check(int.from_bytes(header[5:], "little") == size, f"Unexpected {name} body length")
    body = read_exact(port, size, deadline)
    check(read_exact(port, 2, deadline) == crc16(header + body).to_bytes(2, order), f"Invalid {name} CRC")
    return body


def commercial(api, home):
    def sim():
        return api.state()["commercial"]["state"]

    for name, link in (("control", "tnt0"), ("heater", "tnt1")):
        path = home / "dev" / link
        check(path.is_symlink() and os.readlink(path) == sim()[name]["device"], f"Wrong {link}")
        with virtual_port(sim()[name]["device"]) as port:
            read_board(port, name)
    for level in ("fault", "ready"):
        api.call(COMMERCIAL + "/updates", {"kind": "tank", "tank": "ph85", "level": level})
        wait_for(lambda: sim()["boards"]["ph85"], level, "Tank level")
    for online in (False, True):
        api.call(COMMERCIAL + "/updates", {"kind": "reporting", "board": "heater", "connected": online})
        wait_for(lambda: sim()["heater"]["online"], online, "Heater connection")
        wait_for(lambda: (home / "dev/tnt1").exists(), online, "Heater link")
    with virtual_port(sim()["heater"]["device"]) as port:
        read_board(port, "heater")


def crc16(data):
    crc = 0xffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    return crc


def mdb(body):
    data = bytes.fromhex(body)
    return data + crc16(data).to_bytes(2, "little")


def expect_bytes(port, expected, label):
    got = read_exact(port, len(expected), time.monotonic() + 2)
    check(got == expected, f"{label} reply mismatch")


def serial_bill(api):
    bill = api.call("/cash")["SerialBill"]
    check(bill["Virtual"] and not bill["Enabled"], "Expected inhibited bill validator")
    with virtual_port(bill["Port"]) as port:
        port.write(bytes([0x5e]))
        expect_bytes(port, bytes([0x80, 0x8f]), "Validator boot")
        port.write(bytes([0x02, 0x3e]))
        expect_bytes(port, bytes([0x3e]), "Validator enabled")
        for decision, event in ((0x02, 0x10), (0x0f, 0x11)):
            api.call("/cash/serial-bill/actions/insert", {"code": 0x40})
            expect_bytes(port, bytes([0x81, 0x40]), "Note offered")
            check(api.call("/cash")["SerialBill"]["Pending"] == 0x40, "Missing pending note")
            port.write(bytes([decision]))
            expect_bytes(port, bytes([event]), "Validator decision")
            check(not api.call("/cash")["SerialBill"]["Pending"], "Pending note after decision")


def nayax(api):
    # Test vectors from internal/cash/nayax/virtual_test.go, using a simulated host.
    with virtual_port(api.call("/cash")["Nayax"]["Port"]) as port:
        def exchange(body, expected):
            port.write(mdb(body))
            expect_bytes(port, mdb(expected), "Nayax")

        exchange("E1 06 10 07 00 02", "E1 06 10 07 00 02")
        for result, status in (("approved", "04 00 05 DC"), ("cancelled", "40 00 00 00"), ("fault", "84 00 00 00")):
            exchange("E1 10 20 04 00 03 06 00 07 00 00 05 DC", "E1 10 20 04 00 03")
            state = api.call("/cash")["Nayax"]
            check(state["Amount"] == 1500 and state["Product"] == 7, "Wrong virtual order")
            api.call("/cash/nayax/actions/resolve", {"result": result})
            exchange("E1 03 00 03 00 02", "E1 03 04 " + status)
            if result == "approved":
                exchange("E1 06 10 03 00 01", "E1 06 10 03 00 01")
                exchange("E1 06 10 01 00 01", "E1 06 10 01 00 01")
            else:
                exchange("E1 06 10 02 00 01", "E1 06 10 02 00 01")


def smoke(api, home):
    passed = []
    models = {model["id"] for model in api.state()["types"]}
    for model in (101, 400):
        check(model in models, "Missing reference IoT model")
        # Explicit synthetic ID bypasses Web lookup. Never call connect.
        api.call("/devices", {"type": model, "machineIds": [model], "iotId": str(model),
                              "url": "127.0.0.1:1"}, expect=201)
        entries = api.state()["devices"]
        check(len(entries) == 1 and entries[0]["type"] == model, "IoT registration mismatch")
        api.call("/devices/" + entries[0]["key"], method="DELETE")
        check(not api.state()["devices"], "IoT cleanup failed")
    passed.append("offline IoT wash and water model selection")
    for frame, label in (("72720109010b0d0a", "calibration"), ("a55a0102010100056798", "PH9.5")):
        check(label in str(api.call("/tools/parse", {"hex": frame})), "Unexpected decode")
    passed.append("two frame formats")
    with devices(api, ["lft"]):
        records = lft_order(api)
        passed.append("two cash orders + POS switch")
    with devices(api, ["commercial"]):
        commercial(api, home)
        passed.append("dual reports + tank recovery + heater reconnect")
    for name in ("coin", "pulse-bill"):
        with devices(api, [name]):
            base = "/cash/" + name + "/actions/"
            api.call(base + "preview", {"enabled": True})
            check(api.call(base + "send", {"count": 2})["sent"] == 2, name)
            api.call(base + "preview", {"enabled": False})
            state = snapshot(api, [name])[name]
            check(state["Count"] == 2 and not state["Enabled"], name)
            passed.append(name + " preview")
    with devices(api, ["serial-bill", "nayax"]):
        serial_bill(api)
        passed.append("serial bill accept/return")
        nayax(api)
        passed.append("Nayax approved/cancelled/fault")
    if sys.platform == "darwin":
        with devices(api, ["coin-local"]):
            link = api.call("/cash")["Coin"]["LocalPath"]
            check(os.path.isfile(link), "Local coin link missing")
        check(not os.path.exists(link), "Coin link survived stop")
        passed.append("macOS local coin lifecycle")
    state = api.state()
    check(not state["cashRunning"] and not state["lftWater"]["running"]
          and not state["commercial"]["running"], "Device still running")
    for name in ("tnt0", "tnt1"):
        check(not os.path.lexists(home / "dev" / name), "Link survived stop")
    return {"checks": passed, "lft_cash_records": records, "scope": "isolated simulator and simulated peers"}
