#!/usr/bin/env python3
"""Isolated SQLite password migrations, crash recovery, and corruption failures."""
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from project_test_paths import PATH_ROOT as ROOT
BINARY = ROOT / 'build/password-test'

def run(mode, db, expected=0, extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('WASH_', 'WASH_TEST_'))}
    if extra:
        env.update(extra)
    p = subprocess.run([str(BINARY), mode, str(db)], env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=20)
    assert p.returncode == expected, (mode, p.returncode, p.stdout, p.stderr)
    for password in (b'00123456', b'01234567', b'23456789'):
        assert password not in p.stdout + p.stderr

with tempfile.TemporaryDirectory(prefix='wash-password-faults-') as folder:
    db = Path(folder) / 'wash.db'
    # Real v1 schema and business rows, with no CSV files involved.
    with sqlite3.connect(str(db)) as c:
        c.executescript('''CREATE TABLE settings(address INTEGER PRIMARY KEY,value INTEGER NOT NULL);
        CREATE TABLE alarms(id INTEGER PRIMARY KEY,alarm_index INTEGER NOT NULL,active INTEGER NOT NULL,occurred INTEGER NOT NULL,restored INTEGER NOT NULL);
        CREATE UNIQUE INDEX one_active_alarm ON alarms(alarm_index) WHERE active=1;
        INSERT INTO settings VALUES(100,7);
        INSERT INTO alarms VALUES(1,0,0,100,200);
        PRAGMA user_version=1;''')
    run('--probe', db)
    with sqlite3.connect(str(db)) as c:
        assert c.execute('pragma user_version').fetchone() == (2,)
        assert c.execute('select * from settings').fetchall() == [(100, 7)]
        assert c.execute('select * from alarms').fetchall() == [(1, 0, 0, 100, 200)]
        assert c.execute('select * from lock_password').fetchall() == []
    run('--write', db, 77, {'WASH_TEST_CRASH_WRITE': '1'})
    run('--probe', db)
    with sqlite3.connect(str(db)) as c:
        assert c.execute('select * from lock_password').fetchall() == []
    run('--write', db, 78, {'WASH_TEST_CRASH_PASSWORD_AFTER_COMMIT': '1'})
    run('--verify', db)
    before = db.read_bytes()
    run('--write', db, 77, {'WASH_TEST_CRASH_WRITE': '1'})
    run('--verify', db)
    db.chmod(0o400)
    run('--write', db, 2)
    db.chmod(0o600)
    run('--verify', db)
    for path in Path(folder).iterdir():
        raw = path.read_bytes()
        assert b'00123456' not in raw and b'01234567' not in raw
    with sqlite3.connect(str(db)) as c:
        c.execute('pragma ignore_check_constraints=on')
        c.execute("update lock_password set hash=x'00'")
    corrupt = hashlib.sha256(db.read_bytes()).digest()
    run('--probe', db, 1)
    assert hashlib.sha256(db.read_bytes()).digest() == corrupt
    db.unlink()
    # A migration conflict must roll back and retain the old schema version.
    with sqlite3.connect(str(db)) as c:
        c.executescript('CREATE TABLE lock_password(x); PRAGMA user_version=1;')
    run('--probe', db, 1)
    with sqlite3.connect(str(db)) as c:
        assert c.execute('pragma user_version').fetchone() == (1,)
print('password upgrade, crash, readonly and corruption tests passed')
