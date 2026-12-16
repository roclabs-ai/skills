#!/usr/bin/env python3
"""Regression checks for offline HMI password provisioning."""

from __future__ import print_function

import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile


from project_test_paths import ROOT

import hash_wash_passwords


def read_thp(path):
    with open(path, "r") as stream:
        lines = [line.strip() for line in stream if line.strip()]
    _magic, iterations, salt = lines[0].split(",")
    return int(iterations), bytes.fromhex(salt), [line.split(",")[1] for line in lines[1:]]


def check_generate(directory):
    script = os.path.join(os.path.dirname(os.path.abspath(hash_wash_passwords.__file__)),
                          "hash_wash_passwords.py")
    chip = "20681d9801040a5000005c0000000000"
    record = os.path.join(directory, "records", "device-passwords.csv")
    for index in range(2):
        output = os.path.join(directory, "generated-%d.thp" % index)
        subprocess.check_call([sys.executable, script, output, "--generate", "--device-id", chip,
                               "--record", record, "--iterations", "10000"],
                              stdout=subprocess.DEVNULL)
        with open(record, "r") as stream:
            rows = [line.strip().split(",") for line in stream if line.strip()]
        if rows[0] != ["device_id", "created_utc", "level1", "level2", "level3", "level4"]:
            raise AssertionError("record header changed")
        if len(rows) != index + 2 or rows[-1][0] != chip:
            raise AssertionError("each generation must append one row for the chip id")
        passwords = rows[-1][2:]
        if len(passwords) != 4 or any(not p.isdigit() or len(p) != 8 for p in passwords):
            raise AssertionError("generated passwords must be four 8-digit numbers")
        iterations, salt, hashes = read_thp(output)
        for password, digest in zip(passwords, hashes):
            if hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex() != digest:
                raise AssertionError("THP1 file does not match the recorded passwords")
    if stat.S_IMODE(os.stat(record).st_mode) != 0o600:
        raise AssertionError("password record must be mode 600")
    if stat.S_IMODE(os.stat(os.path.dirname(record)).st_mode) != 0o700:
        raise AssertionError("password record directory must be mode 700")
    for bad in ("0" * 32, "not-a-chip-id", chip.upper()):
        output = os.path.join(directory, "rejected.thp")
        code = subprocess.call([sys.executable, script, output, "--generate", "--device-id", bad,
                                "--record", record], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if code == 0 or os.path.exists(output):
            raise AssertionError("invalid chip id must not produce a password file: " + bad)


def main():
    directory = tempfile.mkdtemp(prefix="wash-password-test-")
    try:
        path = os.path.join(directory, "passwords.thp")
        passwords = ["11112222", "22223333", "33334444", "44445555"]
        salt = bytes(bytearray([0x5A] * 16))
        hash_wash_passwords.write_hash_file(path, passwords, 10000, salt)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        if mode != 0o600:
            raise AssertionError("password hash file mode is %o, expected 600" % mode)
        with open(path, "r") as stream:
            lines = [line.strip() for line in stream if line.strip()]
        if lines[0] != "THP1,10000," + salt.hex() or len(lines) != 5:
            raise AssertionError("invalid THP1 password file structure")
        for level, password in enumerate(passwords, 1):
            expected = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                           salt, 10000).hex()
            if lines[level] != "%d,%s" % (level, expected):
                raise AssertionError("level %d hash mismatch" % level)
        if any(name.startswith("passwords.thp.tmp-") for name in os.listdir(directory)):
            raise AssertionError("temporary password file was not atomically cleaned")
        check_generate(directory)
    finally:
        shutil.rmtree(directory)
    print("all HMI password provisioning tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
