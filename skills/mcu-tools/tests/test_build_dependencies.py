#!/usr/bin/env python3
"""Build isolated real targets; direct/transitive headers must trigger recompilation."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from project_test_paths import PATH_ROOT as ROOT, SCRIPTS, TESTS
TARGETS=['build/alarm-test','build/modbus-unit-test','build/business-ops-test','build/modbus-diag-host',
         'build/storage-test','build/password-test','build/rtu-health-fixture',str(Path('build/test-ui-storage')/TESTS/'ui_storage_test.o')]

def main():
    with tempfile.TemporaryDirectory(prefix='wash-dependency-test-') as directory:
        root=Path(directory)
        shutil.copy2(str(ROOT/'Makefile'),str(root/'Makefile'))
        for name in ('src','config',SCRIPTS,TESTS):
            shutil.copytree(str(ROOT/name),str(root/name),ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('third_party','assets'):
            (root/name).symlink_to(ROOT/name,target_is_directory=True)
        assert not (root/'build').exists(), 'fixture must start without build artifacts'
        assert not (root/'scripts').exists(), 'fixture must not provide legacy script paths'
        def build():
            p=subprocess.run(['make','-j4']+TARGETS,cwd=str(root),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
            if p.returncode:
                raise AssertionError(p.stdout.decode('utf-8',errors='replace'))
        def times():
            paths=list((root/'build').rglob('*.o'))+[root/p for p in TARGETS]
            return {p:p.stat().st_mtime_ns for p in paths}
        build();before=times();build();assert before==times(),'unchanged sources rebuilt'
        for header in ('src/protocol/modbus_worker.h','src/protocol/modbus_types.h','src/storage/wash_storage.h','src/security/wash_password.h','src/alarm/wash_alarm.h','src/alarm/wash_alarm_data.h','config/lv_conf.h'):
            before=times()
            affected=[p.with_suffix('.o') for p in (root/'build').rglob('*.d') if header in p.read_text()]
            assert affected,'missing dependency for '+header
            time.sleep(1.05)  # Includes make implementations/filesystems with second resolution.
            with (root/header).open('a') as f:f.write('\n/* isolated dependency fixture */\n')
            build();after=times()
            for obj in affected: assert after[obj]>before[obj],'stale object: '+str(obj)
            build();assert after==times(),'repeat build should be a no-op'
        print('ok: independent profiles rebuild direct/transitive headers; unchanged builds are no-ops')
if __name__=='__main__':main()
