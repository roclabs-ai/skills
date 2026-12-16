from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/check.py'
ID = 'a' * 64
V = '0.1.26'
REL = 'releases/' + V
TARGET = '/opt/device-app/' + REL
BODY = b'example program'
SHA = sha256(BODY).hexdigest()


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.snap = self.root / 'evidence'
        self.snap.mkdir()
        self.package()
        self.sample = dict(identity_before=ID, identity_after=ID, started='2026-12-15T12:00:00Z',
                           finished='2026-12-15T12:00:10Z', current_target=REL,
                           dev_config_status='disabled', pid=120, pid_after=120,
                           start_ticks=50, start_ticks_after=50, process_state='S',
                           exe=TARGET+'/water', exe_sha256=SHA, ready=True)
        self.receipt = dict(status='installed', name='device-app', target=TARGET,
                            version=V, manifest_sha256=self.hash, error='SECRET')
        self.put(REL+'/.installed_result.json', self.receipt)
        self.put(REL+'/.version', V)
        self.put(REL+'/.manifest_sha256', self.hash)
        self.put('state/usb-updater-'+V+'.state', 'state=confirmed\nname=device-app\nversion='+V+'\ntimestamp=1\nmessage=SECRET')
        self.put('active_version', V)
        self.put('previous_version', '0.1.25')
        self.activation()

    def package(self, main='./water'):
        path = self.root / 'payload.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for name, data in [(main, BODY), ('./bin/device-app', b'#!/bin/sh\nexec "$APP_DIR/water" "$@"\n')]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755
                tar.addfile(info, io.BytesIO(data))
        raw = path.read_bytes()
        manifest = (f'format=1\ntype=tar.gz\nname=device-app\nversion_scheme=semver\nversion={V}\n'
                    f'entry=payload.tar.gz\ntarget={TARGET}\nsha256={sha256(raw).hexdigest()}\n'
                    f'payload_bytes={len(raw)}\ninstalled_bytes=100\nversion_file={TARGET}/.version\n'
                    f'state_file=/opt/device-app/state/usb-updater-{V}.state\nsignature=update.sig\n')
        (self.root/'update.manifest').write_text(manifest)
        (self.root/'update.sig').write_bytes(b'placeholder')
        self.hash = sha256(manifest.encode()).hexdigest()

    def put(self, name, data):
        p = self.snap/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data))

    def activation(self, status='confirmed', phase='activation', target=V):
        self.put('state/activation_state.json', dict(status=status, phase=phase,
                 tx_id='1797368830-123', old_version=V if phase == 'repair' else '0.1.25', new_version=target, message='SECRET'))

    def run_check(self, expected='incomplete', package_only=False, **changes):
        self.put('snapshot.json', dict(self.sample, **changes))
        args = [sys.executable, SCRIPT, self.root]
        if not package_only:
            args += ['--snapshot', self.snap, '--expected-id-hash', ID]
        r = subprocess.run(args, capture_output=True, text=True)
        self.assertNotIn('SECRET', r.stdout+r.stderr)
        self.assertNotIn(ID, r.stdout+r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result['verdict'], expected, r.stdout)
        self.assertEqual(r.returncode, 0 if expected == 'running_match' else 2 if expected.startswith('invalid_') else 1)
        return result

    def test_running_and_runtime(self):
        self.assertEqual(self.run_check('running_match')['runtime'], 'unknown')
        self.put('runtime.txt', 'runtime_record_schema=1\nruntime_kind=release\nruntime_source=git-tag\n'
                 'runtime_version=0.3.1\nruntime_deploy_id=abc-1\nruntime_manifest_sha256='+ID)
        self.activation(phase='repair')
        self.assertEqual(self.run_check('running_match')['runtime'], '0.3.1')

    def test_partial(self):
        self.run_check('package_only', package_only=True)
        self.run_check(exe=None)
        self.run_check(ready=False)
        self.run_check(pid_after=121)
        self.run_check(start_ticks_after=51)
        self.run_check(finished='2026-12-15T12:20:00Z')
        self.activation(target='0.1.22')
        self.run_check()

    def test_identity(self):
        self.run_check('wrong_device', identity_after='b'*64)
        self.run_check(identity_before=None)

    def test_process(self):
        for attrs in [dict(exe=TARGET+'/water (deleted)'), dict(exe=TARGET.replace(V,'0.1.25')+'/water'),
                      dict(process_state='Z'), dict(exe_sha256='0'*64), dict(dev_config_status='valid'),
                      dict(current_target='releases/0.1.25')]:
            self.run_check('conflicting_evidence', **attrs)
        self.put('active_version', '0.1.22')
        self.run_check('conflicting_evidence')

    def test_rollback(self):
        for status in ['pending','rollback','failed']:
            self.activation(status, 'health' if status == 'pending' else 'activation')
            self.run_check('activation_'+status)

    def test_same_version(self):
        self.put(REL+'/water','different')
        self.assertEqual(self.run_check('conflicting_evidence')['disk_main'], 'conflict')
        self.put(REL+'/.manifest_sha256', 'b'*64)
        self.assertEqual(self.run_check('conflicting_evidence')['installation'], 'conflict')

    def test_cancel_rejection(self):
        self.run_check('conflicting_evidence', cancelled_manifest_sha256=self.hash)
        self.put('install-result.json', dict(status='failed', error_code='auth_failed', manifest_sha256=self.hash))
        self.assertEqual(self.run_check('conflicting_evidence')['error'], 'auth_failed')
        self.put('install-result.json', dict(status='failed', manifest_sha256=ID))
        self.assertEqual(self.run_check('conflicting_evidence')['attempt'], 'unlinked')

    def test_invalid_package(self):
        (self.root/'payload.tar.gz').write_bytes(b'bad')
        self.run_check('invalid_package')
        self.package('../water')
        self.run_check('invalid_package')

    def test_bad_evidence(self):
        self.put('state/activation_state.json', '{"status":"confirmed","status":"failed"}')
        self.run_check('invalid_snapshot')
        self.activation()
        (self.snap/'runtime.txt').symlink_to(self.snap/'active_version')
        self.run_check('invalid_snapshot')

    def test_incomplete_identity_or_activation(self):
        self.run_check('wrong_device', identity_before=None, identity_after='b'*64)
        self.run_check('wrong_device', identity_after=None, identity_before='b'*64)
        self.run_check(pid_after=120.0)
        self.run_check(start_ticks=1, start_ticks_after=True)
        self.put('state/activation_state.json', dict(status='confirmed', phase='activation', new_version=V))
        self.assertFalse(self.run_check()['activation_tx_valid'])

    def test_partial_receipt_and_process_version(self):
        self.put(REL+'/.installed_result.json', {'status':'installed'})
        self.assertEqual(self.run_check()['installation'], 'incomplete')
        r = self.run_check('conflicting_evidence', exe='/opt/device-app/releases/0.1.25/water')
        self.assertEqual(r['process_release'], '0.1.25')
        self.assertEqual(r['current_release'], V)

    def test_template_and_receipt_only(self):
        template = SCRIPT.parents[1]/'references/snapshot.example.json'
        self.sample = json.loads(template.read_text())
        self.put('state/activation_state.json', {})
        self.put('active_version', '')
        self.put('previous_version', '')
        (self.snap/'state'/('usb-updater-'+V+'.state')).unlink()
        r = self.run_check()
        self.assertEqual(r['installation'], 'match')
        self.assertEqual(r['process'], 'unknown')
