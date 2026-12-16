#!/usr/bin/env python3
"""Run the isolated C fixture, then validate every emitted UTF-8 JSONL record."""
from __future__ import print_function
import json
import datetime
import os
import select
import subprocess
import tempfile

from project_test_paths import ROOT
BINARY = os.path.join(ROOT, "build", "operation-log-test")
FIELDS = set("session sequence operation_id request_id parent_request_id unix_ms time "
             "monotonic_ms category name target phase result reason source has_value "
             "value error has_operation_result operation_error".split())


def records(path):
    with open(path, "r", encoding="utf-8", errors="strict") as source:
        result = []
        for line in source:
            assert line.endswith("\n"), (path, "unterminated record")
            item = json.loads(line)
            assert set(item) == FIELDS, (path, item)
            assert item["session"] and item["sequence"] > 0
            assert item["unix_ms"] > 0 and item["monotonic_ms"] > 0
            expected_time = datetime.datetime.fromtimestamp(
                item["unix_ms"] // 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            assert item["time"] == expected_time + ".%03dZ" % (item["unix_ms"] % 1000)
            assert item["has_value"] or item["value"] is None
            assert item["has_operation_result"] or item["operation_error"] is None
            result.append(item)
        assert result, path
        return result


def output_until(process, marker):
    ready, unused, unused2 = select.select([process.stdout], [], [], 5)
    assert ready, "fixture did not emit %s" % marker
    assert process.stdout.readline().strip() == marker


def stop(process):
    output, error = process.communicate("q", timeout=5)
    assert process.returncode == 0, (output, error)


def interprocess_lock(directory):
    path = os.path.join(directory, "shared.jsonl")
    processes = []
    try:
        for command in ("--hold", "--contend"):
            process = subprocess.Popen([BINARY, command, path], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            processes.append(process)
            output_until(process, "READY" if command == "--hold" else "CONTENDED")
        assert len(records(path)) == 1
        stop(processes[0])
        stop(processes[1])
        data = records(path)
        assert len(data) == 2 and len(set(item["session"] for item in data)) == 2
        assert os.path.getsize(path + ".lock") == 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()
    print("ok: separate processes cannot append/rotate the same log concurrently")


def main():
    with tempfile.TemporaryDirectory(prefix="wash-operation-log-") as directory:
        subprocess.check_call([BINARY, directory])
        basic_path = os.path.join(directory, "basic.jsonl")
        data = records(basic_path)
        assert [item["name"] for item in data] == [
            "顶刷\"旋转\\\n", "no-value", "restart-after-partial-tail"]
        assert data[0]["value"] == -12 and data[0]["error"] == 0
        assert data[0]["operation_error"] == -3
        assert data[1]["value"] is None
        assert data[1]["operation_error"] is None
        subprocess.check_call([BINARY, "--restart-process", basic_path])
        restarted = records(basic_path)
        assert len(restarted) == 4 and restarted[-1]["session"] != data[0]["session"]
        queue = records(os.path.join(directory, "queue.jsonl"))
        gap = [item for item in queue if item["phase"] == "gap"]
        assert len(gap) == 1 and gap[0]["value"] == 345
        assert queue[-1] == gap[0]
        partial = records(os.path.join(directory, "partial.jsonl"))
        assert [item["name"] for item in partial] == [
            "partial-first", "partial-second", "partial-third"]
        utf8 = records(os.path.join(directory, "utf8.jsonl"))[0]
        assert utf8["name"] == "a" * 127 + "\ufffd"
        assert utf8["reason"] == "\x01" * 96
        rotated = []
        for suffix in (".2", ".1", ""):
            filename = os.path.join(directory, "rotation.jsonl") + suffix
            assert os.path.getsize(filename) <= 2048
            rotated.extend(records(filename))
        assert rotated[-1]["value"] == 39
        assert [item["sequence"] for item in rotated] == sorted(item["sequence"] for item in rotated)
        identifiers = set()
        for folder, unused_dirs, files in os.walk(directory):
            for filename in files:
                if filename.endswith(".lock"):
                    assert os.path.getsize(os.path.join(folder, filename)) == 0
                    continue
                for item in records(os.path.join(folder, filename)):
                    identity = (item["session"], item["sequence"])
                    assert identity not in identifiers, "duplicate persisted record"
                    identifiers.add(identity)
        interprocess_lock(directory)
    print("ok: strict UTF-8/JSON, complete schema, record uniqueness and restart sessions")


if __name__ == "__main__":
    main()
