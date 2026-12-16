#!/usr/bin/env python3
"""Check persisted result events from real SQLite transactions."""
import json
import os
import subprocess
import tempfile

from project_test_paths import ROOT
with tempfile.TemporaryDirectory(prefix='wash-storage-log-') as directory:
    path = os.path.join(directory, 'operations.jsonl')
    subprocess.check_call([os.path.join(ROOT, 'build/storage-operation-log-test'), path])
    with open(path, encoding='utf-8') as stream:
        raw = stream.read()
    records = [json.loads(line) for line in raw.splitlines()]
    assert len(records) == 10, records
    expected = {600: (2, 'saved'), 601: (2, 'rejected'), 602: (2, 'failed'),
                603: (1, 'rejected'), 604: (1, 'saved'), 605: (1, 'failed'),
                606: (1, 'saved')}
    sources = {600: 'ui', 601: 'remote', 602: 'remote', 603: 'remote',
               604: 'remote', 605: 'ui', 606: 'remote'}
    for operation_id, (count, result) in expected.items():
        selected = [r for r in records if r['operation_id'] == operation_id]
        assert len(selected) == count and all(r['result'] == result for r in selected), selected
        assert len(set(r['request_id'] for r in selected)) == 1
        assert all((r['error'] == 0) == (result == 'saved') for r in selected)
        assert all(r['source'] == sources[operation_id] for r in selected), selected
        assert all(r['unix_ms'] > 0 and r['monotonic_ms'] > 0 for r in selected)
    assert set(r['target'] for r in records if r['operation_id'] == 600) == {'RW100', 'RW101'}
    for record in records:
        if record['category'] == 'password':
            assert not record['has_value'] and record['value'] is None
            assert record['target'] == 'lock_password'
    assert all(secret not in raw for secret in ('secret-invalid', '87654321', '76543210'))
    assert not any('hash' in key or 'salt' in key for record in records for key in record)
print('storage operation logs: commit/failure/rejection, source, pairing, restart, password redaction passed')
