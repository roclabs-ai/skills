"""Extract allowlisted evidence from local application and device logs without extracting archives."""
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


class Profile:
    """Override only in trusted project tests. Input files never select code."""
    topics = {}
    fields = ()
    delays = ()
    state_file = None
    version_file = None
    version_kind = ("system", "version")
    identifiers = ("id", "requestId", "deviceId")

    def classify(self, line):
        return None

    def record(self, name, obj, alias, fields):
        return None, ''

    def enrich(self, line, fields):
        pass

    def finish(self, events):
        pass


def error_marker(message):
    if re.search(r'\b(?:out of memory|oom[-_ ]killer|java\.lang\.OutOfMemoryError|MemoryError)\b', message, re.I):
        return 'system', 'out_of_memory'
    if re.search(r'\b(?:kernel panic|segfault|segmentation fault|application crashed|fatal exception)\b', message, re.I):
        return 'system', 'crash_marker'
    return None


def structured_event(obj, fields, alias, keys, identifiers):
    # Never run free-form messages through the numeric or identifier extractors.
    message = obj.get('message', obj.get('msg', ''))
    kind = error_marker(message) if isinstance(message, str) else None
    level = obj.get('level', obj.get('severity'))
    if not kind and isinstance(level, str) and level.upper() in ('ERROR', 'FATAL', 'CRITICAL'):
        kind = 'application', 'error'
    if not kind:
        return None
    for key in keys:
        value = obj.get(key)
        if type(value) is int and abs(value) < 10**12:
            fields[key] = value
    for key in identifiers:
        value = obj.get(key)
        if isinstance(value, str) and 0 < len(value) <= 128:
            fields[key] = alias(value)
    return kind


def classify(line, profile):
    for tag in re.finditer(r'\[([A-Z_0-9]+)\]|\bevent=([\w-]+)', line):
        key = tag[1] or tag[2]
        if key in profile.topics:
            return profile.topics[key], key
    if re.search(r'未记录\s*\d+\s*条日志', line):
        return 'system', 'missing_logs'
    if 'Linux version ' in line:
        return 'system', 'kernel_start'
    if 'reboot: Restarting system' in line:
        return 'system', 'restart_requested'
    failure = error_marker(line)
    if failure:
        return failure
    match = profile.classify(line)
    if match:
        return match
    direction = re.search(r'\b(TX|RX)\s+(?=[A-Fa-f0-9]{2}\b)', line)
    if direction:
        return 'serial', direction[1]
    if re.search(r'(?:^|\s|\[)(?:ERROR|FATAL|CRITICAL)(?:\]|:|\s|$)', line):
        return 'application', 'error'
    if re.search(r'\b(?:duration_ms|delay_ms|lag_ms)=', line):
        return 'performance', 'sample'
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


def analyze(args, profile):
    delays = ['delay_ms', 'duration_ms', 'lag_ms', *profile.delays]
    keys = ['pid', 't_ms', *profile.fields, *delays]
    number = re.compile(r'\b(' + '|'.join(map(re.escape, keys)) + r')(?:=| +)(-?\d{1,12})(?![\w.])')
    identifier = re.compile(r'\b(' + '|'.join(map(re.escape, profile.identifiers))
                            + r')(?:=| +)"?([^"\s,]{1,128})(?="|\s|,|$)')
    skipped = Counter()
    events, files, aliases = [], {}, {}
    remaining = MAX_BYTES

    def alias(value):
        return aliases.setdefault(value, 'R%d' % (len(aliases) + 1))

    for index, (name, path, size, opener) in enumerate(sources(args.input, skipped), 1):
        if index > MAX_FILES:
            raise ValueError
        if name not in (profile.state_file, profile.version_file) and not re.search(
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
        lines = [content] if name == profile.state_file else io.StringIO(content)
        for num, line in enumerate(lines, 1):
            if len(line) > 65536:
                skipped['long_line'] += 1
                continue
            fields = {}
            raw = ''
            stamp = line
            if name == profile.version_file:
                if not line.strip():
                    continue
                line = 'version=' + line.strip()
                kind = profile.version_kind
            elif (name == profile.state_file or name.lower().endswith('.jsonl')
                  or line.lstrip().startswith('{')):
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
                stamp = str(obj.get('ts', obj.get('timestamp', obj.get('time', ''))))
                # Project parsers historically receive only state files and JSONL.
                kind, line = None, ''
                if name == profile.state_file or name.lower().endswith('.jsonl'):
                    kind, line = profile.record(name, obj, alias, fields)
                if not kind and name != profile.state_file:
                    kind = structured_event(obj, fields, alias, keys, profile.identifiers)
                    line = ''
                if not kind:
                    skipped['unknown_json'] += 1
                    # Keep the timestamp for clock checks, never the unknown payload.
                    fields.clear()
                    line = ''
            else:
                line = re.split(r'\b(?:errorMessage|reason|command)(?:=|\s)', line, maxsplit=1)[0]
                raw = line
                # Ignore quoted free text, retaining only numeric versions.
                line = re.sub(r'(\bversion\s*=\s*)"(\d+(?:\.\d+){1,3})"', r'\1\2', line)
                line = re.sub(r'"(?:[^"\\]|\\.)*(?:"|$)', '""', line)
                kind = classify(line, profile)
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
            fields.update({k: int(v) for k, v in number.findall(line)})
            fields.update(VERSION.findall(line))
            profile.enrich(line, fields)
            if event == 'missing_logs':
                fields['omitted'] = int(re.search(r'未记录\s*(\d+)', line)[1][:12])
            for key, value in identifier.findall(raw):
                fields[key] = alias(value)
            flags = []
            if backwards:
                flags.append('clock_backwards')
            if any(fields.get(k, -1) >= args.slow_ms for k in delays):
                flags.append('slow')
            events.append(dict(source=source, line=num, clock=clock, time=time,
                               topic=topic, event=event, fields=fields, flags=flags))
            if len(events) > MAX_EVENTS:
                raise ValueError
    if not files:
        raise ValueError
    events.sort(key=lambda e: (0, '', e['time']) if e['clock'] == 'utc'
                else (1, e['source'], e['time']) if e['clock'] == 'local' else (2, e['source'], ''))
    profile.finish(events)
    return dict(files=files, warnings=skipped, slow_ms=args.slow_ms, utc_offset=args.utc_offset,
                counts=Counter(e['event'] for e in events),
                flags=Counter(f for e in events for f in e['flags']), events=events)


def main(profile=None):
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
        report = analyze(args, profile or Profile())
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
