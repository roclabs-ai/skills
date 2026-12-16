"""Compare a local release against a single offline device snapshot."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import tarfile
import zlib

from package_check import HASH, VERSION, digest, inspect_package, kv, read, regular, require, unique


def obj(root, name):
    raw = read(root, name)
    if raw is None:
        return {}
    value = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(value, dict))
    return value


def record(root, name):
    raw = read(root, name)
    return kv(raw) if raw else {}


def runtime(root):
    data = record(root, 'runtime.txt')
    if not data:
        return 'unknown'
    common = {'runtime_record_schema', 'runtime_deploy_id', 'runtime_kind',
              'runtime_source', 'runtime_manifest_sha256'}
    if (data.get('runtime_record_schema') != '1'
            or not re.fullmatch(HASH, data.get('runtime_manifest_sha256', ''))
            or not re.fullmatch(r'[a-zA-Z0-9-]{1,80}', data.get('runtime_deploy_id', ''))):
        return 'invalid'
    if data.get('runtime_kind') == 'dev' and data.get('runtime_source') == 'dev-build' and set(data) == common:
        return 'dev'
    version = data.get('runtime_version', '')
    if data.get('runtime_source') == 'git-tag' and not re.fullmatch(
            r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', version):
        return 'invalid'
    if (set(data) == common | {'runtime_version'} and data['runtime_kind'] == 'release'
            and data['runtime_source'] in ('git-tag', 'signed-kit')
            and re.fullmatch(r'[a-zA-Z0-9_.-]{1,40}', version)):
        return version
    return 'invalid'


def label(value, allowed):
    return value if value in allowed.split() else 'unknown'


def version(value):
    return value if isinstance(value, str) and re.fullmatch(VERSION, value) else 'unknown'


def compare(pkg, root, expected):
    v = pkg['version']
    release = 'releases/' + v
    snap = obj(root, 'snapshot.json')
    before, after = snap.get('identity_before'), snap.get('identity_after')
    identity = 'match' if expected and before == after == expected else 'unknown'
    if expected and any(value and value != expected for value in (before, after)):
        identity = 'mismatch'
    report = dict(identity=identity, verdict='incomplete')
    if identity == 'mismatch' or (before and after and before != after):
        report.update(identity='mismatch', verdict='wrong_device')
        return report
    start = datetime.fromisoformat(str(snap.get('started', '')).replace('Z', '+00:00')) if snap.get('started') else None
    end = datetime.fromisoformat(str(snap.get('finished', '')).replace('Z', '+00:00')) if snap.get('finished') else None
    coherent = bool(start and end and start.tzinfo and end.tzinfo and 0 <= (end-start).total_seconds() <= 60)
    report['sample_window'] = 'ok' if coherent else 'unknown_or_stale'
    report['runtime'] = runtime(root)
    receipt = obj(root, release + '/.installed_result.json')
    manifest_hash = (read(root, release + '/.manifest_sha256') or '').strip()
    installed = (read(root, release + '/.version') or '').strip()
    required = dict(status='installed', name=pkg['name'], version=v,
                    target=pkg['target'], manifest_sha256=pkg['manifest_sha256'])
    def check(value, target):
        if value is None or value == '':
            return 'unknown'
        return 'match' if value == target else 'conflict'

    checks = {'.installed_result.json/' + k: check(receipt.get(k), val)
              for k, val in required.items()}
    checks['.manifest_sha256'] = check(manifest_hash, pkg['manifest_sha256'])
    checks['.version'] = check(installed, v)
    report['installation'] = ('conflict' if 'conflict' in checks.values() else
                              'incomplete' if 'unknown' in checks.values() else 'match')
    report['release_checks'] = checks
    binary = regular(root, release + '/' + pkg['main'])
    report['disk_main'] = 'unknown'
    if binary:
        require(binary.stat().st_size <= 256 * 1024 * 1024)
        with binary.open('rb') as stream:
            report['disk_main'] = check(digest(stream), pkg['main_sha256'])

    usb = record(root, 'state/usb-updater-' + v + '.state')
    report['usb'] = label(usb.get('state'), 'confirmed failed rollback pending') if (
        usb.get('version') == v and usb.get('name') == pkg['name']) else 'unknown'
    result = obj(root, 'install-result.json')
    if result and result.get('manifest_sha256') == pkg['manifest_sha256']:
        report['attempt'] = label(result.get('status'), 'failed installed up-to-date')
        report['error'] = label(result.get('error_code'), 'auth_failed payload_verify_failed archive_invalid manifest_changed runtime_busy')
        if any(k in result and result[k] != required[k] for k in ('name', 'version', 'target')):
            report['attempt'] = 'unlinked'
    elif result:
        report['attempt'] = 'unlinked'
    else:
        report['attempt'] = 'unknown'
    if snap.get('cancelled_manifest_sha256') == pkg['manifest_sha256']:
        report['cancelled'] = True

    activation = obj(root, 'state/activation_state.json')
    status = label(activation.get('status'), 'pending confirmed rollback failed')
    if activation.get('new_version') != v:
        status = 'other_version' if activation else 'unknown'
    tx = activation.get('tx_id')
    report['activation_tx_valid'] = isinstance(tx, str) and bool(re.fullmatch(r'[0-9]+-[1-9][0-9]*', tx))
    report.update(activation=status, phase=label(activation.get('phase'),
                  'prepare stop switch start health activation recover repair'),
                  old_version=version(activation.get('old_version')))
    for field in ('active_version', 'previous_version'):
        report[field] = version((read(root, field) or '').strip())
    current = snap.get('current_target')
    report['current'] = 'match' if current == release else 'conflict' if current else 'unknown'
    report['current_release'] = version(current[9:]) if isinstance(current, str) and current.startswith('releases/') else 'unknown'
    if usb and report['usb'] == 'unknown':
        report['usb'] = 'unlinked'
    report['dev'] = label(snap.get('dev_config_status'), 'valid invalid missing disabled')
    exe = snap.get('exe')
    process = 'unknown'
    if isinstance(exe, str) and exe:
        if exe.endswith(' (deleted)'):
            process = 'deleted'
        elif exe != pkg['target'] + '/' + pkg['main']:
            process = 'other_executable'
        elif snap.get('exe_sha256') and snap['exe_sha256'] != pkg['main_sha256']:
            process = 'hash_conflict'
        elif snap.get('process_state') in ('Z', 'X', 'x'):
            process = 'dead'
        elif (snap.get('exe_sha256') == pkg['main_sha256']
              and snap.get('process_state') in ('R', 'S', 'D')
              and type(snap.get('pid')) is int and snap['pid'] > 0
              and type(snap.get('pid_after')) is int and snap.get('pid_after') == snap['pid']
              and type(snap.get('start_ticks')) is int and snap['start_ticks'] > 0
              and type(snap.get('start_ticks_after')) is int and snap.get('start_ticks_after') == snap['start_ticks']):
            process = 'match'
    report['process'] = process
    prefix = pkg['target'].rsplit('/', 1)[0] + '/'
    if isinstance(exe, str) and exe.startswith(prefix):
        report['process_release'] = version(exe[len(prefix):].split('/', 1)[0])
    report['ready'] = snap.get('ready') if type(snap.get('ready')) is bool else None
    conflicts = (report['disk_main'] == 'conflict' or report['installation'] == 'conflict' or report['current'] == 'conflict'
                 or report['active_version'] not in ('unknown', v)
                 or process not in ('match', 'unknown') or report['dev'] in ('valid', 'invalid')
                 or report['usb'] in ('failed', 'rollback', 'pending', 'unlinked')
                 or report['attempt'] in ('failed', 'unlinked') or report.get('cancelled'))
    if status == 'confirmed' and report['phase'] == 'repair' and report['old_version'] not in ('unknown', v):
        conflicts = True
    if status in ('rollback', 'failed', 'pending'):
        report['verdict'] = 'activation_' + status
    elif conflicts:
        report['verdict'] = 'conflicting_evidence'
    elif (identity == 'match' and coherent and status == 'confirmed'
          and report['activation_tx_valid']
          and (report['phase'] != 'repair' or report['old_version'] == v)
          and report['phase'] in ('activation', 'repair', 'recover')
          and report['installation'] == report['current'] == process == 'match'
          and report['active_version'] == v and report['dev'] in ('disabled', 'missing')
          and report['ready'] is True):
        report['verdict'] = 'running_match'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--expected-id-hash', help='independently known SHA-256 of device identity')
    args = parser.parse_args()
    stage = 'package'
    try:
        pkg = inspect_package(args.package)
        report = {'package': pkg, 'verdict': 'package_only'}
        stage = 'snapshot'
        if args.snapshot:
            require(not args.expected_id_hash or re.fullmatch(HASH, args.expected_id_hash))
            report.update(compare(pkg, args.snapshot, args.expected_id_hash))
        print(json.dumps(report, indent=2))
        return 0 if report['verdict'] == 'running_match' else 1
    except (OSError, ValueError, KeyError, TypeError, EOFError, RecursionError,
            OverflowError, tarfile.TarError, zlib.error):
        print(json.dumps({'verdict': 'invalid_' + stage}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
