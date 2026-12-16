#!/usr/bin/env python3
"""Provision a mode-0600 PBKDF2-HMAC-SHA256 HMI password file."""

from __future__ import print_function

import argparse
import getpass
import hashlib
import os
import random
import re
import sys
import time


MIN_ITERATIONS = 10000
MAX_ITERATIONS = 1000000
SALT_SIZE = 16
DEVICE_ID = re.compile(r"^[0-9a-f]{32}$")
RECORD_HEADER = "device_id,created_utc,level1,level2,level3,level4\n"


def write_hash_file(path, passwords, iterations=20000, salt=None):
    if len(passwords) != 4:
        raise ValueError("exactly four access-level passwords are required")
    for level, password in enumerate(passwords, 1):
        if not password.isdigit() or len(password) < 4 or len(password) > 16:
            raise ValueError("level %d password must contain 4..16 digits" % level)
    if iterations < MIN_ITERATIONS or iterations > MAX_ITERATIONS:
        raise ValueError("iterations must be %d..%d" %
                         (MIN_ITERATIONS, MAX_ITERATIONS))
    if salt is None:
        salt = os.urandom(SALT_SIZE)
    if len(salt) != SALT_SIZE:
        raise ValueError("salt must be %d bytes" % SALT_SIZE)

    hashes = [hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                  salt, iterations)
              for password in passwords]
    temporary = path + ".tmp-%d" % os.getpid()
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write("THP1,%d,%s\n" % (iterations, salt.hex()))
            for level, digest in enumerate(hashes, 1):
                stream.write("%d,%s\n" % (level, digest.hex()))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        directory = os.path.dirname(os.path.abspath(path)) or "."
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def generate_passwords(digits=8, rng=None):
    """Four random numeric passwords; SystemRandom keeps Python 3.5 support."""
    if digits < 4 or digits > 16:
        raise ValueError("digits must be 4..16")
    rng = rng or random.SystemRandom()
    return ["".join(rng.choice("0123456789") for _ in range(digits))
            for _level in range(4)]


def append_record(path, device_id, passwords):
    """Append one plaintext record to an owner-only CSV; the latest row wins."""
    if not DEVICE_ID.match(device_id) or device_id == "0" * 32:
        raise ValueError("device id must be a non-zero 32-digit lowercase hex chip id")
    directory = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(directory):
        os.makedirs(directory, 0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a") as stream:
        os.chmod(path, 0o600)
        if stream.tell() == 0:
            stream.write(RECORD_HEADER)
        created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        stream.write("%s,%s,%s\n" % (device_id, created, ",".join(passwords)))
        stream.flush()
        os.fsync(stream.fileno())


def collect_passwords():
    values = []
    for level in range(1, 5):
        first = getpass.getpass("Access level %d password: " % level)
        second = getpass.getpass("Repeat level %d password: " % level)
        if not first or first != second:
            raise ValueError("level %d passwords are empty or do not match" % level)
        if not first.isdigit() or len(first) < 4 or len(first) > 16:
            raise ValueError("level %d password must contain 4..16 digits" % level)
        values.append(first)
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="output THP1 file (created/replaced with mode 0600)")
    parser.add_argument("--iterations", type=int, default=20000)
    parser.add_argument("--generate", action="store_true",
                        help="generate random passwords instead of prompting; needs --device-id and --record")
    parser.add_argument("--device-id", help="device chip id (sunxi_serial) for the record")
    parser.add_argument("--record", help="owner-only CSV that receives the generated passwords")
    parser.add_argument("--digits", type=int, default=8, help="generated password length (4..16)")
    args = parser.parse_args()
    if args.generate and (not args.device_id or not args.record):
        parser.error("--generate requires --device-id and --record")
    try:
        if args.generate:
            passwords = generate_passwords(args.digits)
            # Record first: a device must never hold passwords nobody kept.
            append_record(args.record, args.device_id, passwords)
        else:
            passwords = collect_passwords()
        write_hash_file(args.output, passwords, args.iterations)
    except (OSError, ValueError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    print("Wrote %s (PBKDF2-HMAC-SHA256, %d iterations)" %
          (args.output, args.iterations))
    if args.generate:
        print("Passwords for device %s recorded in %s" % (args.device_id, args.record))
    return 0


if __name__ == "__main__":
    sys.exit(main())
