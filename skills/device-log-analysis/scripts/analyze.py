"""Extract allowlisted evidence from local device logs without extracting archives."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import io
import json
import zlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 512
MAX_EVENTS = 50000
STAMP = re.compile(r'^\[?(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)?)(?=$|[\s\]])')
TAGS = {
    'touch': 'home_hold_pressed home_hold_released_before_timeout home_hold_resumed home_hold_timer_fired home_hold_cancelled home_hold_released home_hold_blocked_by_dialog input_field_painted qt_gesture_end qt_touch_without_mouse debug_wifi_painted evdev_sync_lost input_trace_limit',
    'payment': 'POS_SALE_REQUEST POS_SALE_DENIED POS_SALE_OFFLINE POS_VEND_FAULT POS_SALE_SUCCEEDED POS_PAYMENT_ACK_WAIT_UI07 POS_PAYMENT_ACK_MATCHED POS_PAYMENT_ACK_SEQUENCE_MISMATCH POS_PAYMENT_ACK_REJECTED POS_SALE_COMPLETION_UNKNOWN POS_LEDGER_PENDING POS_LEDGER_RESOLVED POS_LEDGER_UNRESOLVED POS_LEDGER_OPERATOR_REQUIRED POS_LEDGER_WRITE_FAILED POS_SALE_CANCELLED WATER_COMPLETE_HANDLED BOARD_PAY_STATUS_BEGIN',
    'print': 'PRINT_PROVIDER_RESULT PRINT_PROVIDER_BLOCKS_SALE LOCAL_PRINTER_PROBE_FAILED',
    'update': 'confirmed already_active stale_pending_rollback_repaired rollback_stop_failed hook',
}
TOPIC = {tag: topic for topic, tags in TAGS.items() for tag in tags.split()}
UI = 'idle pay-method pay pos-pay pos-pay-ack water-complete water-complete-ack startup-params-request params param-save param-save-ack calibration'.split()
FIELDS = 'pid t_ms hold_seq held_ms raw_seq qt_seq seq sequence amount paid inserted water type decimalDigits dec btn button ok omitted'.split()
DELAYS = 'ui_gap_ms ui_max_gap_ms ui_since_tick_ms from_change_ms delay_ms duration_ms lag_ms'.split()
NUMBER = re.compile(r'\b(' + '|'.join(FIELDS + DELAYS) + r')(?:=| +)(-?\d{1,12})(?![\w.])')
VERSION = re.compile(r'\b(version|old_version|new_version)\s*(?:=|:)\s*"?(\d{1,5}(?:\.\d{1,5}){1,3})(?![\w.-])')


def timestamp(line, offset):
    match = STAMP.match(line)
    if not match:
        return 'unknown', ''
    value = match[1].replace('Z', '+00:00')
    value = re.sub(r'(\.\d{6})\d+', r'\1', value)
    value = re.sub(r'(\.\d{1,5})(?!\d)', lambda m: m[1].ljust(7, '0'), value)
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None and offset:
            dt = datetime.fromisoformat(value + offset)
        if dt.tzinfo is None:
            return 'local', dt.isoformat()
        return 'utc', dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        return 'unknown', ''


def classify(line):
    for tag in re.finditer(r'\[([A-Z_0-9]+)\]|\bevent=([\w-]+)', line):
        key = tag[1] or tag[2]
        if key in TOPIC:
            return TOPIC[key], key
    for marker, key in [('health check failed and rolled back:', 'rolled_back'),
                        ('health check failed and rollback failed:', 'rollback_failed'),
                        ('confirmed pending activation:', 'confirmed'),
                        ('confirmed:', 'confirmed'),
                        ('[DevicePlatform] update prompt', 'prompt'),
                        ('[DevicePlatform] maintenance started', 'maintenance'),
                        ('[DevicePlatform] showing update complete notice', 'notice')]:
        if marker in line and re.search(r'(?<!\w)' + re.escape(marker), line):
            return 'update', key
    direction = re.search(r'\b(TX|RX)\s+(?=[A-Fa-f0-9]{2}\b|ui=)', line)
    if direction:
        return 'serial', direction[1]
    if '[性能]' in line or re.search(r'\b(?:ui_gap_ms|lag_ms|ui_max_gap_ms)=', line):
        return 'performance', 'sample'
    if re.search(r'未记录\s*\d+\s*条日志', line):
        return 'system', 'missing_logs'
    if 'Linux version ' in line:
        return 'system', 'kernel_start'
    if 'reboot: Restarting system' in line:
        return 'system', 'restart_requested'
    if 'Kernel panic' in line or 'segfault' in line:
        return 'system', 'crash_marker'
    return None


def sources(root, skipped):
    if root.is_symlink():
        raise ValueError
    paths = [root]
    if root.is_dir():
        paths = []
        def fail(error):
            raise error
        for base, dirs, files in os.walk(root, onerror=fail):
            for name in sorted(dirs + files):
                path = Path(base) / name
                if path.is_symlink():
                    skipped['link'] += 1
                elif name in files:
                    paths.append(path)
            dirs.sort()
            if len(paths) > MAX_FILES:
                raise ValueError
    for path in paths:
        if not path.is_file():
            raise ValueError
        if path.suffix.lower() == '.zip':
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > MAX_FILES:
                    raise ValueError
                for item in archive.infolist():
                    name = PurePosixPath(item.filename.replace('\\', '/'))
                    if item.is_dir():
                        continue
                    if name.is_absolute() or '..' in name.parts or stat.S_ISLNK(item.external_attr >> 16):
                        skipped['unsafe_entry'] += 1
                        continue
                    yield name.name, str(path) + '!' + item.filename, item.file_size, lambda: archive.open(item)
        else:
            yield path.name, str(path), path.stat().st_size, lambda: path.open("rb")


def analyze(args):
    skipped = Counter()
    events, files, aliases = [], {}, {}
    remaining = MAX_BYTES

    def alias(value):
        return aliases.setdefault(value, 'R%d' % (len(aliases) + 1))

    for index, (name, path, size, opener) in enumerate(sources(args.input, skipped), 1):
        if index > MAX_FILES:
            raise ValueError
        if name not in ('activation_state.json', 'active_version') and not re.search(
                r'\.(?:log(?:\.[\d_-]+)?|txt|jsonl)$', name, re.I) and (args.input.is_dir() or args.input.suffix.lower() == '.zip'):
            skipped['unsupported'] += 1
            continue
        if size > remaining:
            raise ValueError
        with opener() as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError
        if b'\0' in data:
            skipped['binary'] += 1
            continue
        source = 'F%d' % index
        files[source] = {'bytes': len(data)}
        if args.show_paths:
            files[source]['path'] = path
        content = data.decode('utf-8-sig', errors='replace')
        if '\ufffd' in content:
            skipped['encoding_warning'] += 1
        last = {}
        lines = [content] if name == 'activation_state.json' else io.StringIO(content)
        for num, line in enumerate(lines, 1):
            if len(line) > 65536:
                skipped['long_line'] += 1
                continue
            fields = {}
            raw = ''
            stamp = line
            if name == 'active_version':
                if not line.strip():
                    continue
                line = 'version=' + line.strip()
                kind = ('update', 'active_version')
            elif name == 'activation_state.json' or name.lower().endswith('.jsonl'):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, RecursionError):
                    skipped['invalid_json'] += 1
                    continue
                if not isinstance(obj, dict):
                    skipped['unknown_json'] += 1
                    continue
                stamp = str(obj.get('ts', ''))
                status = obj.get('status')
                if name == 'activation_state.json' and status in ('pending', 'confirmed', 'rollback', 'failed'):
                    kind = ('update', 'state_' + status)
                    line = ' '.join(k + '=' + str(obj.get(k, '')) for k in ('old_version', 'new_version'))
                    if isinstance(obj.get('tx_id'), str) and obj['tx_id']:
                        fields['tx_id'] = alias(obj['tx_id'])
                elif status in ('pending_board_ack', 'board_ack', 'operator_required') and isinstance(obj.get('id'), str) and obj['id']:
                    kind = ('payment', 'ledger_' + status)
                    fields['id'] = alias(obj['id'])
                    if isinstance(obj.get('txRef'), str) and obj['txRef']:
                        fields['txRef'] = alias(obj['txRef'])
                    line = ' '.join(k + '=' + str(obj[k]) for k in FIELDS if type(obj.get(k)) is int)
                else:
                    skipped['unknown_json'] += 1
                    continue
            else:
                line = re.split(r'\b(?:errorMessage|reason|command)(?:=|\s)', line, maxsplit=1)[0]
                raw = line
                # Ignore quoted free text, retaining only numeric versions.
                line = re.sub(r'(\bversion\s*=\s*)"(\d+(?:\.\d+){1,3})"', r'\1\2', line)
                line = re.sub(r'"(?:[^"\\]|\\.)*(?:"|$)', '""', line)
                kind = classify(line)
            clock, time = timestamp(stamp, args.utc_offset)
            backwards = time and time < last.get(clock, '')
            if time:
                last[clock] = time
                span = files[source].setdefault(clock, [time, time])
                span[0] = min(span[0], time)
                span[1] = max(span[1], time)
            if not kind and not backwards:
                continue
            topic, event = kind or ('system', 'clock_backwards')
            fields.update({k: int(v) for k, v in NUMBER.findall(line)})
            if topic == 'update':
                fields.update(VERSION.findall(line))
                confirmed = re.search(r'\bconfirmed(?: pending activation)?:\s*(\d{1,5}(?:\.\d{1,5}){1,3})(?=\s|$)', line)
                if confirmed:
                    fields['version'] = confirmed[1]
            if event == 'missing_logs':
                fields['omitted'] = int(re.search(r'未记录\s*(\d+)', line)[1][:12])
            for key, value in re.findall(r'\b(id|tx_id|txRef|requestId|deviceId)(?:=| +)"?([^"\s,]{1,128})(?="|\s|,|$)', raw):
                fields[key] = alias(value)
            ui = re.search(r'\bui=([\w-]+)', line)
            if ui and ui[1] in UI:
                fields['ui'] = ui[1]
            printed = re.search(r'\bprinted(?:=| +)(true|false)\b', line)
            if printed:
                fields['printed'] = printed[1] == 'true'
            flags = []
            if backwards:
                flags.append('clock_backwards')
            if any(fields.get(k, -1) >= args.slow_ms for k in DELAYS):
                flags.append('slow')
            events.append(dict(source=source, line=num, clock=clock, time=time,
                               topic=topic, event=event, fields=fields, flags=flags))
            if len(events) > MAX_EVENTS:
                raise ValueError
    if not files:
        raise ValueError
    events.sort(key=lambda e: (0, '', e['time']) if e['clock'] == 'utc'
                else (1, e['source'], e['time']) if e['clock'] == 'local' else (2, e['source'], ''))
    # Do not assume that rotated ledger files are in chronological order.
    results = {e['fields']['id'] for e in events
               if e['event'] in ('ledger_board_ack', 'ledger_operator_required')}
    for entry in events:
        if entry['event'] == 'ledger_pending_board_ack' and entry['fields']['id'] not in results:
            entry['flags'].append('no_ledger_result')
    return dict(files=files, warnings=skipped, slow_ms=args.slow_ms, utc_offset=args.utc_offset,
                counts=Counter(e['event'] for e in events),
                flags=Counter(f for e in events for f in e['flags']), events=events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--show-paths', action='store_true')
    parser.add_argument('--utc-offset', help='offset for all naive dates, e.g. +08:00')
    parser.add_argument('--slow-ms', type=int, default=200)
    parser.add_argument('--limit', type=int, default=30)
    parser.add_argument('--output', type=Path, help='new full JSON report')
    args = parser.parse_args()
    if args.utc_offset and not re.fullmatch(r'[+-](?:0\d|1[0-4]):[0-5]\d', args.utc_offset):
        parser.error('invalid UTC offset')
    if args.limit < 0 or args.slow_ms <= 0:
        parser.error('invalid limit or threshold')
    try:
        report = analyze(args)
        report["total"] = len(report["events"])
        if args.output:
            with args.output.open('x', encoding='utf8') as out:
                json.dump(report, out, indent=2)
        report['events'] = report['events'][:args.limit]
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error):
        parser.error('check input format, limits, permissions and whether output already exists')


if __name__ == '__main__':
    main()
