"""Cross-check synthetic app exports, without device access."""
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DeviceWorkflows(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.skills = self.base / 'installed skills'
        for skill in ('device-log-analysis', 'device-upgrade-check'):
            subprocess.run([sys.executable, ROOT/'scripts/install.py', skill, '--dest', self.skills],
                           check=True, capture_output=True)

    def invoke(self, skill, *args, code=0):
        name = 'analyze.py' if skill == 'device-log-analysis' else 'check.py'
        cmd = [sys.executable, self.skills/skill/'scripts'/name, *args]
        with subprocess.Popen(cmd, cwd=self.base, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            try:
                out, err = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.communicate(timeout=15)
                raise
        self.assertEqual(proc.returncode, code, err or out)
        self.assertNotIn('PRIVATE-', out + err)
        return json.loads(out)

    def test_activation_vs_process(self):
        # Same confirmed state, but a different executable can still be running.
        pkg, snap = self.base/'package', self.base/'snapshot'
        pkg.mkdir()
        v, app = '0.1.26','/opt/device-app'
        rel = 'releases/'+v
        target = app+'/'+rel
        (snap/rel).mkdir(parents=True)
        (snap/'state').mkdir()
        body = b'synthetic build'
        archive = pkg/'payload.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for name, data in [('water',body), ('bin/device-app',b'#!/bin/sh\nexec "$APP_DIR/water" "$@"\n')]:
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                tar.addfile(info,io.BytesIO(data))
        raw = archive.read_bytes()
        manifest = (f'format=1\ntype=tar.gz\nname=device-app\nversion_scheme=semver\nversion={v}\n'
                    f'entry=payload.tar.gz\ntarget={target}\nsha256={sha256(raw).hexdigest()}\n'
                    f'payload_bytes={len(raw)}\nversion_file={target}/.version\n'
                    f'state_file={app}/state/usb-updater-{v}.state\n')
        (pkg/'update.manifest').write_text(manifest)
        digest = sha256(manifest.encode()).hexdigest()
        (snap/rel/'.manifest_sha256').write_text(digest)
        (snap/rel/'.version').write_text(v)
        (snap/rel/'.installed_result.json').write_text(json.dumps(dict(
            status='installed',name='device-app',version=v,target=target,manifest_sha256=digest)))
        (snap/'active_version').write_text(v)
        state = snap/'state/activation_state.json'
        device = 'a'*64
        for status, exe, verdict in [('rollback','0.1.25','activation_rollback'),
                                     ('confirmed','0.1.25','conflicting_evidence'),
                                     ('confirmed',v,'running_match')]:
            state.write_text(json.dumps(dict(status=status, phase='activation', old_version='0.1.25',
                                             new_version=v, tx_id='1797368830-123')))
            (snap/'snapshot.json').write_text(json.dumps(dict(
                identity_before=device,identity_after=device,started='2026-12-15T12:00:00Z',
                finished='2026-12-15T12:00:05Z',pid=10,pid_after=10,start_ticks=5,start_ticks_after=5,
                current_target=rel,dev_config_status='disabled',ready=True,process_state='S',
                exe=f'{app}/releases/{exe}/water',exe_sha256=sha256(body).hexdigest())))
            event = self.invoke('device-log-analysis',state)['events'][0]
            check = self.invoke('device-upgrade-check',pkg,'--snapshot',snap,'--expected-id-hash',
                                device, code=0 if verdict=='running_match' else 1)
            self.assertEqual(event['event'], 'state_'+check['activation'])
            self.assertEqual(event['fields']['new_version'],check['package']['version'])
            self.assertEqual(check['verdict'],verdict)
