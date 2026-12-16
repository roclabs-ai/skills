import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/analyze.py'


class Analysis(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_cli(self, path, *options, fail=False):
        r = subprocess.run([sys.executable, SCRIPT, path, *options], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2 if fail else 0, r.stderr)
        self.assertNotIn('SECRET', r.stdout + r.stderr)
        if not fail:
            return json.loads(r.stdout)

    def sample(self, data, name='SECRET.log'):
        path = self.root / name
        path.write_text(data, encoding='utf8')
        return path

    def test_time_and_touch(self):
        p = self.sample('[2026-12-15 10:11:12.555] [性能] pid=42 event=home_hold_released_before_timeout held_ms=850\n'
                        '2026-12-15T02:11:12.111Z [INFO] [12:00:00.555] RX 72 72 ui=pay card=SECRET\n'
                        '[12:00:01.111] TX 72 72 ui=pos-pay-ack ok=1')
        self.assertEqual([e['clock'] for e in self.run_cli(p)['events']], ['utc','local','unknown'])
        r = self.run_cli(p, '--utc-offset', '+08:00')
        self.assertEqual([e['line'] for e in r['events']], [2,1,3])
        self.assertEqual(r['events'][0]['fields'], {'ui': 'pay'})
        self.assertEqual(r['events'][1]['time'], '2026-12-15T02:11:12.555000+00:00')
        self.assertEqual(r['flags'], {'clock_backwards': 1})

    def test_gap_and_missing(self):
        p = self.sample('[2026-12-15 11:00:00] info\n[2026-12-15 10:59:00] [性能] ui_gap_ms=200\n未记录 123 条日志')
        self.assertEqual(self.run_cli(p)['flags'], {'slow': 1, 'clock_backwards': 1})
        self.assertEqual(self.run_cli(p, '--slow-ms','201')['counts']['missing_logs'], 1)
        self.assertNotIn('slow', self.run_cli(p, '--slow-ms','201')['flags'])

    def test_ledger(self):
        p = self.sample('\n'.join(json.dumps(dict(ts='2026-12-15T01:02:03.123Z', id='SECRET',
                     amount=123, decimalDigits=2, status=status)) for status in
                     ('pending_board_ack', 'operator_required', 'board_ack')) + '\n{', 'pos-payment-ledger.jsonl')
        r = self.run_cli(p)
        self.assertEqual(r['warnings']['invalid_json'], 1)
        self.assertEqual({e['fields']['id'] for e in r['events']}, {'R1'})
        self.assertEqual(r['events'][-1]['event'], 'ledger_board_ack')
        self.assertFalse(r['flags'])

    def test_zip_and_privacy(self):
        p = self.root / 'SECRET.zip'
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('../escape.log', 'event=confirmed')
            z.writestr('SECRET/a.log.1', '[POS_SALE_SUCCEEDED] amount 150 txRef "SECRET"\n'
                       '[POS_SALE_COMPLETION_UNKNOWN] txRef "SECRET" reason SECRET\n'
                       '[PRINT_PROVIDER_RESULT] printed false requestId "SECRET2" errorMessage SECRET')
            z.writestr('a.txt', b'\0binary')
            z.writestr('photo.jpg', 'event=confirmed')
        r = self.run_cli(p)
        self.assertEqual(r['warnings'], {'unsafe_entry':1,'binary':1,'unsupported':1})
        self.assertEqual(r['total'], 3)
        self.assertEqual(r['events'][1]['fields']['txRef'], 'R1')
        self.assertFalse(r['events'][2]['fields']['printed'])
        self.assertFalse((self.root / 'escape.log').exists())

    def test_update(self):
        self.sample('0.1.25\n', 'active_version')
        self.sample('{\n"status":"rollback","old_version":"0.1.25","new_version":"0.1.26","tx_id":"SECRET"}', 'activation_state.json')
        self.sample('2026-12-15T01:00:00 event=confirmed version=0.1.26 tx_id=SECRET', 'app-switcher.log')
        r = self.run_cli(self.root)
        events = {e['event']:e['fields'] for e in r['events']}
        self.assertEqual(events['state_rollback']['tx_id'], events['confirmed']['tx_id'])
        self.assertEqual(events['active_version']['version'], '0.1.25')
        self.assertEqual(events['state_rollback']['new_version'], '0.1.26')

    def test_output(self):
        p = self.sample('event=evdev_sync_lost\n[性能] lag_ms=400', 'a.log')
        out = self.root / 'out.json'
        r = self.run_cli(p, '--show-paths','--limit','0','--output',out)
        self.assertEqual(r['files']['F1']['path'], str(p))
        self.assertFalse(r['events'])
        self.run_cli(p, '--output', out, fail=True)
        self.assertEqual(len(json.loads(out.read_text())['events']), 2)

    def test_limits(self):
        self.run_cli(self.root / 'missing', fail=True)
        self.run_cli(self.sample('bad','bad.zip'), fail=True)
        p = self.sample('x'*65537 + '\n[POS_PAYMENT_ACK_MATCHED] sequence 3')
        self.assertEqual(self.run_cli(p)['warnings']['long_line'], 1)
        self.run_cli(p, '--utc-offset', '+99:00', fail=True)
        with p.open('wb') as f:
            f.truncate(64*1024*1024+1)
        self.run_cli(p, fail=True)

    def test_free_text(self):
        p = self.sample('[PRINT_PROVIDER_RESULT] printed false errorMessage "amount 12345678901 lag_ms=999"\n'
                        '[POS_SALE_REQUEST] ref "amount 789 lag_ms=600" amount 150')
        r = self.run_cli(p)
        self.assertEqual(r['events'][0]['fields'], {'printed':False})
        self.assertEqual(r['events'][1]['fields'], {'amount':150})
        self.assertFalse(r['flags'])

    def test_confirm_and_precision(self):
        p = self.sample('2026-12-15T01:02:03.123456789Z confirmed: 0.1.26\n'
                        'confirmed pending activation: 0.1.27\nunconfirmed: 0.1.28')
        r = self.run_cli(p)
        self.assertEqual(r['total'], 2)
        self.assertEqual(r['events'][0]['time'], '2026-12-15T01:02:03.123456+00:00')
        self.assertEqual([e['fields']['version'] for e in r['events']], ['0.1.26','0.1.27'])

    def test_restart_and_truncated_ledger(self):
        self.sample('reboot: Restarting system\nLinux version 5.4\n未记录 12 条日志')
        self.sample('{"id":"SECRET","status":"pending_board_ack"}\n{"status":"board_ack"', 'ledger.jsonl')
        r = self.run_cli(self.root)
        self.assertEqual(r['counts']['kernel_start'], 1)
        self.assertEqual(r['counts']['restart_requested'], 1)
        self.assertEqual(r['events'][2]['fields']['omitted'], 12)
        self.assertEqual(r['flags'], {'no_ledger_result':1})
        self.assertEqual(r['warnings']['invalid_json'], 1)
