#!/usr/bin/env python3
"""Real SQLite files: locks, read-only storage, import atomicity and process exit."""
import hashlib
import os
import sqlite3
import subprocess
import tempfile
from test_simulator_smoke import write_local_state, write_alarm_history
from project_test_paths import ROOT
BINARY = os.path.join(ROOT, 'build/storage-test')
def run(mode, db, settings='', alarms='', expected=0, extra=None):
    env = os.environ.copy()
    env.pop('WASH_TEST_CRASH_WRITE', None)
    env.pop('WASH_TEST_CRASH_IMPORT', None)
    if extra: env.update(extra)
    p = subprocess.run([BINARY, mode, db, settings, alarms], env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert p.returncode == expected, (p.returncode, p.stdout, p.stderr)
    return p
with tempfile.TemporaryDirectory(prefix='wash-storage-faults-') as root:
    db, settings, alarms = [os.path.join(root, n) for n in ('wash.db','local.csv','alarms.csv')]
    write_local_state(settings, [(100,2),(101,1)])
    write_alarm_history(alarms, [(3,1,1700000000,0),(2,0,1699999900,1700000000)])
    original = [open(p,'rb').read() for p in (settings,alarms)]
    run('--probe', db, settings, alarms, 77, {'WASH_TEST_CRASH_IMPORT':'1'})
    run('--probe', db, settings, alarms)
    with sqlite3.connect(db) as c:
        assert c.execute('pragma user_version').fetchone() == (2,)
        assert c.execute('select address,value from settings order by address').fetchall() == [(100,2),(101,1)]
        assert c.execute('select count(*) from alarms').fetchone() == (2,)
    assert [open(p,'rb').read() for p in (settings,alarms)] == original
    run('--write', db, expected=77, extra={'WASH_TEST_CRASH_WRITE':'1'})
    run('--probe', db)
    with sqlite3.connect(db) as c:
        assert c.execute('select value from settings where address=100').fetchone() == (2,)
        assert c.execute('pragma integrity_check').fetchone() == ('ok',)
        c.execute('begin immediate')
        run('--write', db, expected=2)
        c.rollback()
    os.chmod(db, 0o400)
    run('--write', db, expected=2)
    os.chmod(db, 0o600)
    run('--write', db)
    with sqlite3.connect(db) as c:
        assert c.execute('select value from settings order by address').fetchall() == [(9,),(9,)]
        c.execute('pragma user_version=99')
    before = hashlib.sha256(open(db,'rb').read()).digest()
    run('--probe', db, expected=1)
    assert hashlib.sha256(open(db,'rb').read()).digest() == before
    os.unlink(db)
    # Both classes must validate before either becomes visible.
    with open(alarms,'w') as f: f.write('THA2,00000000\n3,1,1700000000,0\n')
    run('--probe',db,settings,alarms,expected=1)
    with sqlite3.connect(db) as c:
        assert c.execute('pragma user_version').fetchone() == (0,)
        assert c.execute("select count(*) from sqlite_master where name='settings'").fetchone() == (0,)
    os.unlink(db)
    for invalid in ([(100,1),(100,2)], [(i,1) for i in range(129)]):
        write_local_state(settings, invalid)
        run('--probe',db,settings,expected=1)
        os.unlink(db)
    write_local_state(settings, [(100,2)])
    link = os.path.join(root,'link.csv')
    os.symlink(settings,link)
    run('--probe',db,link,expected=1); os.unlink(db); os.unlink(link)
    os.link(settings,link)
    run('--probe',db,settings,expected=1); os.unlink(db); os.unlink(link)
    write_alarm_history(alarms, [(3,1,1700000000,0),(3,1,1700000001,0)])
    run('--probe',db,settings,alarms,expected=1); os.unlink(db)
    with open(db,'wb') as f: f.write(b'corrupt database fixture')
    before = open(db,'rb').read()
    run('--probe',db,expected=1)
    assert open(db,'rb').read() == before
print('storage fault tests passed')
