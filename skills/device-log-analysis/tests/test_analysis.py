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

    def test_limits(self):
        self.run_cli(self.root / 'missing', fail=True)
        self.run_cli(self.sample('bad','bad.zip'), fail=True)
        p = self.sample('x'*65537 + '\nRX 12')
        self.assertEqual(self.run_cli(p)['warnings']['long_line'], 1)
        self.run_cli(p, '--utc-offset', '+99:00', fail=True)
        with p.open('wb') as f:
            f.truncate(64*1024*1024+1)
        self.run_cli(p, fail=True)

    def test_output(self):
        p = self.sample('Linux version 1\nlag_ms=400', 'a.log')
        out = self.root / 'out.json'
        r = self.run_cli(p, '--show-paths','--limit','0','--output',out)
        self.assertEqual(r['files']['F1']['path'], str(p))
        self.assertFalse(r['events'])
        self.run_cli(p, '--output', out, fail=True)
        self.assertEqual(len(json.loads(out.read_text())['events']), 2)

    def test_isolation_and_privacy(self):
        p = self.root / 'SECRET.zip'
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('../escape.log', 'Kernel panic')
            z.writestr('SECRET.log', 'event=SECRET\nRX 72 id=SECRET lag_ms=250\n'
                       '2026-01-01T10:00:00 reboot: Restarting system\n'
                       '2026-01-01T09:00:00 Linux version 5.4')
            z.writestr('plugin.py', 'raise RuntimeError')
        r = self.run_cli(p, '--utc-offset', '+08:00')
        self.assertEqual(r['warnings'], {'unsafe_entry': 1, 'unsupported': 1})
        self.assertEqual(r['total'], 3)
        self.assertEqual(r['events'][0]['time'], '2026-01-01T01:00:00+00:00')
        self.assertEqual(r['flags'], {'slow': 1, 'clock_backwards': 1})
        self.assertEqual(r['events'][-1]['fields']['id'], 'R1')

    def test_system_event_with_latency(self):
        r = self.run_cli(self.sample('segfault duration_ms=250\n'
                                     'reboot: Restarting system delay_ms=201\n'
                                     '未记录 12 条日志 lag_ms=400\nlag_ms=40'))
        self.assertEqual([e['event'] for e in r['events']],
                         ['crash_marker', 'restart_requested', 'missing_logs', 'sample'])
        self.assertEqual(r['flags'], {'slow': 3})

    def test_generic_failures_and_serial_boundary(self):
        p = self.sample('RX ui=unknown\nTX AA BB\nERROR: application crashed\n'
                        'Out of memory: Killed process 102\n[ERROR] failed\n'
                        'java.lang.OutOfMemoryError\nSegmentation fault')
        r = self.run_cli(p)
        self.assertEqual(r['counts'], {'TX': 1, 'crash_marker': 2,
                                       'out_of_memory': 2, 'error': 1})
        self.assertEqual(r['events'][0]['line'], 2)

    def test_structured_info_preserves_time_without_exposing_content(self):
        for name in ('app.log', 'app.jsonl'):
            with self.subTest(name=name):
                data = '\n'.join(json.dumps(dict(timestamp=f'2026-01-01T{hour}:00:00Z',
                                                  level=level, message='SECRET pid=99'))
                                 for hour, level in [('12', 'INFO'), ('10', 'ERROR'), ('09', 'INFO')])
                report = self.run_cli(self.sample(data, name))
                self.assertEqual(report['files']['F1']['utc'],
                                 ['2026-01-01T09:00:00+00:00', '2026-01-01T12:00:00+00:00'])
                self.assertEqual(report['counts'], {'error': 1, 'clock_backwards': 1})
                self.assertEqual(report['flags'], {'clock_backwards': 2})
                self.assertTrue(all(not e['fields'] for e in report['events']))

    def test_structured_logs_redact_untrusted_fields(self):
        record = dict(timestamp='2026-01-01T12:00:00Z', level='error', message='SECRET pid=99 lag_ms=888',
                      requestId='SECRET', password='SECRET', pid=3, duration_ms=201)
        for name in ('app.log', 'app.jsonl'):
            p = self.sample(json.dumps(record)+'\n'+json.dumps(
                dict(severity='fatal', msg='out of memory SECRET', requestId='SECRET'))+
                '\n{"level":"info"}\n{"level":[]}\n{"message":', name)
            r = self.run_cli(p)
            self.assertEqual(r['warnings'], {'unknown_json': 2, 'invalid_json': 1})
            self.assertEqual(r['counts'], {'error': 1, 'out_of_memory': 1})
            first, second = r['events']
            self.assertEqual(first['clock'], 'utc')
            self.assertEqual(first['fields'], {'requestId': 'R1', 'pid': 3, 'duration_ms': 201})
            self.assertEqual(first['flags'], ['slow'])
            self.assertEqual(second['fields'], {'requestId': 'R1'})

    def test_project_hooks_keep_their_original_input_types(self):
        import runpy
        from types import SimpleNamespace
        reader = runpy.run_path(str(SCRIPT))
        calls = []

        class Project(reader['Profile']):
            state_file = 'state.json'

            def record(self, name, obj, alias, fields):
                calls.append(name)
                return ('project', 'saved'), ''

            def classify(self, line):
                if line.startswith('TX ui='):
                    return 'project', 'display'

        self.sample('{"level":"error"}\nTX ui=custom\nRX ui=unknown\n', 'app.log')
        self.sample('{"level":"error"}', 'app.jsonl')
        self.sample('{"level":"error"}', 'state.json')
        report = reader['analyze'](SimpleNamespace(input=self.root, show_paths=False,
                                                    utc_offset=None, slow_ms=200), Project())
        self.assertCountEqual(calls, ['app.jsonl', 'state.json'])
        self.assertEqual(report['counts'], {'error': 1, 'display': 1, 'saved': 2})
