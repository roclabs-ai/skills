"""Read only regular files. Never unpack or execute the supplied release."""
import gzip
import hashlib
from pathlib import Path
import re
import tarfile
import tempfile

LIMIT = 256 * 1024 * 1024
VERSION = r'[0-9]{1,10}(?:\.[0-9]{1,10}\.[0-9]{1,10})?'
HASH = r'[a-f0-9]{64}'


def require(ok):
    if not ok:
        raise ValueError


def regular(root, relative):
    require(root.is_dir() and not root.is_symlink())
    path = root
    for part in relative.split('/'):
        require(part not in ('', '.', '..') and re.fullmatch(r'[a-zA-Z0-9_.-]+', part))
        path = path / part
        require(not path.is_symlink())
    if not path.exists():
        return None
    require(path.is_file())
    return path


def read(root, name):
    path = regular(root, name)
    if not path:
        return None
    with path.open('rb') as f:
        raw = f.read(65537)
    require(len(raw) <= 65536 and b'\0' not in raw)
    return raw.decode('utf-8')


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def kv(text):
    return unique(line.split('=', 1) for line in text.splitlines() if line.strip())


def digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(chunk)
    return h.hexdigest()


def archive_main(path, expected):
    # Bound expansion including tar headers before parsing member metadata.
    with path.open('rb') as raw, tempfile.TemporaryFile() as tmp:
        require(digest(raw) == expected)
        raw.seek(0)
        with gzip.GzipFile(fileobj=raw) as gz:
            while True:
                chunk = gz.read(1024 * 1024)
                if not chunk:
                    break
                require(tmp.tell() + len(chunk) <= LIMIT)
                tmp.write(chunk)
        tmp.seek(0)
        with tarfile.open(fileobj=tmp, mode='r:') as archive:
            files = {}
            for i, item in enumerate(archive):
                require(i < 4096 and (item.isdir() or item.isfile()) and not item.issparse())
                name = item.name.removeprefix('./')
                require(not name.startswith('/') and '..' not in name.split('/'))
                if item.isdir():
                    continue
                require(name and str(Path(name)) == name and name not in files and 0 <= item.size <= LIMIT)
                files[name] = item
            entry = files['bin/device-app']
            require(entry.size <= 65536)
            script = archive.extractfile(entry).read()
            commands = re.findall(rb'^exec "\$APP_DIR/([a-zA-Z0-9_./-]+)"', script, re.M)
            require(len(commands) == 1)
            main = commands[0].decode()
            require(files[main].mode & 0o111 and entry.mode & 0o111)
            return main, digest(archive.extractfile(files[main]))


def inspect_package(root):
    raw = read(root, 'update.manifest')
    require(raw)
    m = kv(raw)
    version = m['version']
    require(re.fullmatch(VERSION, version) and m['format'] == '1' and m['type'] == 'tar.gz')
    require(m['version_scheme'] == ('semver' if '.' in version else 'integer'))
    require(re.fullmatch(r'[a-zA-Z0-9_-]+', m['name']))
    base = m['target'].removesuffix('/releases/' + version)
    require(re.fullmatch(r'/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+', base))
    require(m['target'] == base + '/releases/' + version)
    require(m['version_file'] == m['target'] + '/.version')
    require(m['state_file'] == base + '/state/usb-updater-' + version + '.state')
    payload = regular(root, m['entry'])
    require(payload and 0 < payload.stat().st_size == int(m['payload_bytes']) <= LIMIT)
    main, sha = archive_main(payload, m['sha256'])
    signature = regular(root, m['signature']) if m.get('signature') else None
    return dict(version=version, target=m['target'], name=m['name'], main=main,
                main_sha256=sha, manifest_sha256=hashlib.sha256(raw.encode()).hexdigest(),
                signature='present_unverified' if signature and signature.stat().st_size else 'missing')
