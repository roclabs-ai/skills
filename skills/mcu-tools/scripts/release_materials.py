#!/usr/bin/env python3
"""Verify and assemble device sources, notices and static-library relink inputs."""
from __future__ import print_function

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile

from mcu_project import project_root
ROOT = project_root()
TOOLS = Path('.agents/skills/mcu-tools/scripts')
MANIFEST = Path('third_party/release-manifest.json')
SOURCE_RECORD = Path('build/release-build-sources.json')
INPUTS = Path('build/release-inputs')
BINARIES = ('wash-panel', 'washd', 'washctl', 'modbus-diag')
MODBUS_LIBRARY = '.deps/t113/libmodbus/lib/libmodbus.a'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def path_in(root, name):
    path = Path(name)
    require(not path.is_absolute() and '..' not in path.parts and name,
            'Unsafe relative path: ' + str(name))
    target = root / path
    require(not target.is_symlink(), 'Unexpected symlink: ' + str(target))
    resolved_root = os.path.realpath(str(root))
    require(os.path.commonpath((resolved_root, os.path.realpath(str(target)))) ==
            resolved_root, 'Path escapes checkout: ' + str(name))
    return target


def sha256(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def verify_files(root, checksums):
    require(bool(checksums), 'Empty checksum list')
    for name, expected in sorted(checksums.items()):
        require(re.match(r'^[0-9a-f]{64}$', expected) is not None,
                'Invalid checksum for ' + name)
        path = path_in(root, name)
        require(path.is_file(), 'Missing required file: ' + name)
        require(sha256(path) == expected, 'Checksum mismatch: ' + name)


def checksum_file(path):
    result = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        digest, name = line.split(None, 1)
        name = name.lstrip('*')
        require(name not in result, 'Duplicate checksum: ' + name)
        result[name] = digest
    return result


def key_values(path):
    result = {}
    for line in path.read_text().splitlines():
        key, value = line.split(None, 1)
        require(key not in result, 'Duplicate record: ' + key)
        result[key] = value
    return result


def comment_bytes(data, origin):
    if origin.get('first_comment') or origin.get('comment_marker'):
        marker = origin.get('comment_marker', '/*').encode('utf-8')
        start = data.index(marker)
        return data[start:data.index(b'*/', start) + 2] + b'\n'
    return data


def check_metadata(root):
    manifest = json.loads((root / MANIFEST).read_text())
    require(manifest['schema_version'] == 1, 'Unsupported release manifest')
    require(manifest['lvgl']['commit'] ==
            (root / 'third_party/lvgl.commit').read_text().strip(),
            'LVGL release manifest differs from its pinned commit')
    archives = {entry['id']: entry for entry in manifest['archives']}
    require(set(archives) == {'libmodbus', 'mbedtls', 'libwebsockets', 'musl'},
            'Missing or duplicate device source archive')
    require(len(archives) == len(manifest['archives']), 'Duplicate source archive')
    download_rows = {}
    for line in (root / 'third_party/download/SHA256SUMS').read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        fields = line.split()
        if len(fields) == 4 and fields[0] == 'cJSON':
            verify_files(root / 'third_party/cjson', {fields[2]: fields[3]})
            continue
        require(len(fields) == 3, 'Invalid download checksum row')
        identity, version, digest = fields
        require((identity, version) not in download_rows, 'Duplicate download checksum')
        download_rows[(identity, version)] = digest
    for entry in archives.values():
        require(download_rows.get((entry['id'], entry['version'])) == entry['sha256'],
                'Archive checksum differs between manifests: ' + entry['id'])
        verify_files(root, {entry['path']: entry['sha256']})
    for name in manifest['vendored_checksums']:
        path = path_in(root, name)
        if name == 'third_party/cjson/SHA256SUMS':
            rows = path.read_text().splitlines()
            require(rows[0] == 'cJSON 1.7.18', 'Unexpected vendored cJSON version')
            checksums = {}
            for row in rows[1:]:
                filename, digest = row.split()
                require(filename not in checksums, 'Duplicate cJSON source checksum')
                checksums[filename] = digest
            verify_files(path.parent, checksums)
        else:
            verify_files(path.parent, checksum_file(path))
    for patch in manifest['patches']:
        verify_files(root, {patch['path']: patch['sha256']})
    identities = set()
    notices = set()
    for component in manifest['components']:
        require(component['id'] not in identities, 'Duplicate component')
        identities.add(component['id'])
        require(component['notices'], 'No notices for ' + component['id'])
        for notice in component['notices']:
            require(notice['path'] not in notices, 'Duplicate license path')
            notices.add(notice['path'])
            verify_files(root, {notice['path']: notice['sha256']})
            origin = notice['origin']
            data = None
            if origin['kind'] == 'archive':
                entry = archives[origin['archive']]
                with tarfile.open(str(root / entry['path'])) as archive:
                    data = archive.extractfile(entry['root'] + '/' + origin['path']).read()
            elif origin['kind'] == 'file':
                data = path_in(root, origin['path']).read_bytes()
            elif origin['kind'] == 'lvgl':
                require(origin['path'] and not Path(origin['path']).is_absolute() and
                        '..' not in Path(origin['path']).parts, 'Invalid LVGL notice origin')
            else:
                require(origin['kind'] == 'upstream-text' and
                        origin['url'].startswith('https://'), 'Unknown notice origin')
            if data is not None:
                require((root / notice['path']).read_bytes() == comment_bytes(data, origin),
                        'License differs from original source: ' + notice['path'])
    require(identities == {'lvgl', 'lodepng', 'tlsf', 'printf', 'source-han-sans',
                           'montserrat', 'font-awesome', 'libmodbus', 'mbedtls',
                           'libwebsockets', 'cjson', 'sqlite', 'musl', 'libgcc'},
            'Device dependency inventory is incomplete')
    lock = key_values(root / manifest['toolchain']['lock'])
    require(re.match(r'^([a-zA-Z0-9][a-zA-Z0-9._:/-]*@)?sha256:[0-9a-f]{64}$', lock['image']) is not None,
            'Release image must be pinned by a full repository digest or local image ID')
    require(lock['platform'] in ('linux/amd64', 'linux/arm64'), 'Unsupported release platform')
    image_archive = manifest['toolchain']['image_archive']
    require(Path(image_archive['file']).name == image_archive['file'] and
            image_archive['file'].endswith('.oci.tar'), 'Invalid toolchain archive name')
    require(re.match(r'^[0-9a-f]{64}$', image_archive['sha256']) is not None,
            'Invalid toolchain archive checksum')
    require(all(re.match(r'^sha256:[0-9a-f]{64}$', image_archive[key]) is not None
                for key in ('manifest_digest', 'config_digest')),
            'Invalid toolchain archive digest')
    require(lock['image'].split('@')[-1] == image_archive['manifest_digest'] and
            lock['platform'] == image_archive['platform'],
            'Toolchain archive differs from the pinned image or platform')
    return manifest


def safe_extract(archive_path, destination, archive_root):
    with tarfile.open(str(archive_path)) as archive:
        members = archive.getmembers()
        links = set(m.name.rstrip('/') for m in members if m.issym())
        seen = set()
        for member in members:
            name = member.name.rstrip('/')
            require(name not in seen, 'Duplicate archive member: ' + name)
            seen.add(name)
            target = path_in(destination, name)
            require(Path(name).parts[0] == archive_root, 'Unexpected archive root: ' + name)
            require(member.isfile() or member.isdir() or member.issym(),
                    'Unsupported archive member: ' + name)
            require(not any(str(parent) in links for parent in Path(name).parents),
                    'Archive entry crosses a symlink: ' + name)
            if member.issym():
                require(not Path(member.linkname).is_absolute(), 'Absolute archive symlink')
                resolved = os.path.realpath(str(target.parent / member.linkname))
                resolved_source = os.path.realpath(str(destination / archive_root))
                require(os.path.commonpath((resolved_source, resolved)) == resolved_source,
                        'Archive symlink escapes source tree')
        archive.extractall(str(destination))


def tree_files(root):
    require(root.is_dir() and not root.is_symlink(), 'Missing source directory: ' + str(root))
    result = {}
    for directory, directories, files in os.walk(str(root), followlinks=False):
        for name in directories[:] + files:
            path = Path(directory) / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                result[relative] = ['symlink', os.readlink(str(path))]
                if name in directories:
                    directories.remove(name)
            elif path.is_file():
                result[relative] = ['file', sha256(path), path.stat().st_mode & 0o111]
    return result


def git(root, *arguments):
    return subprocess.check_output(['git', '-C', str(root)] + list(arguments)).decode('utf-8').strip()


def check_sources(root, manifest):
    lvgl = root / 'third_party/lvgl'
    require(git(lvgl, 'rev-parse', 'HEAD') == manifest['lvgl']['commit'], 'Wrong LVGL source commit')
    require(not git(lvgl, 'status', '--porcelain', '--untracked-files=all'),
            'LVGL has local changes; preserve them and use a separate clean checkout')
    for component in manifest['components']:
        for notice in component['notices']:
            origin = notice['origin']
            if origin['kind'] == 'lvgl':
                data = comment_bytes(path_in(lvgl, origin['path']).read_bytes(), origin)
                require(data == (root / notice['path']).read_bytes(),
                        'License differs from pinned LVGL source: ' + notice['path'])
    with tempfile.TemporaryDirectory(prefix='wash-release-sources-') as temporary:
        stage = Path(temporary)
        for entry in manifest['archives']:
            if entry['id'] == 'musl':
                continue  # The toolchain runtime is checked by its binary digest.
            safe_extract(root / entry['path'], stage, entry['root'])
            if entry['id'] == 'libwebsockets':
                for patch in manifest['patches']:
                    with (root / patch['path']).open('rb') as stream:
                        subprocess.check_call(['patch', '-s', '-p1', '-d', str(stage / entry['root'])],
                                              stdin=stream)
            if entry['id'] == 'libmodbus':
                existing = root / 'build' / entry['root'] / 'src' / entry['root']
            else:
                existing = root / 'third_party/src' / entry['root']
            require(tree_files(existing) == tree_files(stage / entry['root']),
                    'Source cache differs from the release archive and recorded patches: ' + str(existing))


def source_files(root):
    profile = json.loads((root / 'config/product-profile.json').read_text())
    project = profile['paths']['project'].rstrip('/')
    path_in(root, project)
    prefixes = ('src/', 'cmd/', 'config/', 'assets/', 'outputs/', 'docs/',
                '.agents/skills/mcu-tools/', 'third_party/cjson/',
                'third_party/sqlite/', 'third_party/licenses/', 'third_party/patches/')
    singles = {'Makefile', 'LICENSE', 'README.md', 'third_party/README.md',
               str(MANIFEST), 'third_party/NOTICES.md', 'third_party/lvgl.commit', 'third_party/download/SHA256SUMS',
               'docs/releasing.md', 'docs/local-checks.md'}

    def selected(name):
        return (name in singles or name.startswith(prefixes) or
                (name.startswith(project + '/') and not name.startswith(project + '/temp/')))

    untracked = git(root, 'ls-files', '--others', '--exclude-standard', '-z').split('\0')
    require(not any(selected(name) for name in untracked if name),
            'Untracked release source; add it to Git before recording a build')
    names = git(root, 'ls-files', '-z').split('\0')
    result = [name for name in names if name and selected(name)]
    require('Makefile' in result and 'LICENSE' in result and str(MANIFEST) in result,
            'Required application source or manifest is not tracked')
    return sorted(result)


def record_sources(root):
    manifest = check_metadata(root)
    check_sources(root, manifest)
    names = source_files(root)
    require(not git(root, 'diff', 'HEAD', '--name-only', '--', *names),
            'Release source has uncommitted changes; record a committed checkout')
    record = {'git_commit': git(root, 'rev-parse', 'HEAD'),
              'lvgl_commit': manifest['lvgl']['commit'],
              'files': {name: sha256(path_in(root, name)) for name in names}}
    target = root / SOURCE_RECORD
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
    os.replace(str(temporary), str(target))
    print('Recorded {} committed source files before the ARM build'.format(len(names)))


def verify_arm_binary(path):
    with path.open('rb') as stream:
        header = stream.read(52)
        require(len(header) == 52 and header[:6] == b'\x7fELF\x01\x01' and
                struct.unpack_from('<H', header, 18)[0] == 40 and
                struct.unpack_from('<I', header, 36)[0] & 0x400,
                'Expected an ELF32 ARM hard-float device binary: ' + str(path))
        offset = struct.unpack_from('<I', header, 28)[0]
        size, count = struct.unpack_from('<HH', header, 42)
        require(size >= 32 or count == 0, 'Invalid ELF program header')
        for number in range(count):
            stream.seek(offset + size * number)
            item = stream.read(4)
            require(len(item) == 4 and struct.unpack('<I', item)[0] != 3,
                    'Dynamic loader or truncated ELF in device release: ' + str(path))


def read_link_inputs(root, manifest):
    checksums = checksum_file(root / INPUTS / 'SHA256SUMS')
    verify_files(root, checksums)
    toolchain = key_values(root / INPUTS / 'toolchain.txt')
    expected = key_values(root / manifest['toolchain']['lock'])
    expected.update({key: manifest['toolchain'][key] for key in ('target', 'compiler_version')})
    expected.update(manifest['toolchain']['runtime_sha256'])
    require(toolchain == expected, 'Built toolchain or static runtime differs from the release manifest')
    inputs = {}
    for binary in BINARIES:
        filename = str(INPUTS / (binary + '.inputs'))
        require(filename in checksums and 'build/' + binary in checksums,
                'Missing link receipt for ' + binary)
        paths = (root / filename).read_text().splitlines()
        require(paths and len(paths) == len(set(paths)), 'Empty or duplicate link inputs: ' + binary)
        for path in paths:
            require(path in checksums, 'Unrecorded link input: ' + path)
            path_in(root, path)
            require(path.endswith(('.o', '.a', '.c')), 'Unsupported link input: ' + path)
        require((MODBUS_LIBRARY in paths) == (binary != 'washctl'),
                'Unexpected static libmodbus link membership: ' + binary)
        verify_arm_binary(root / 'build' / binary)
        inputs[binary] = paths
    require(str(INPUTS / 'link.args') in checksums and 'third_party/cjson/cJSON.h' in checksums,
            'Missing linker arguments or cJSON header receipt')
    arguments = (root / INPUTS / 'link.args').read_text().splitlines()
    require(arguments == ['-static', '-s', '-Wl,-z,noexecstack', '-lm', '-lpthread'],
            'Release linker settings changed; review the recorded release configuration')
    return inputs, arguments, toolchain


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(source), str(destination))


def source_tar(root, names, output):
    with output.open('wb') as raw:
        with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode='w') as archive:
                for name in names:
                    path = path_in(root, name)
                    member = archive.gettarinfo(str(path), arcname=name)
                    member.uid = member.gid = member.mtime = 0
                    member.uname = member.gname = ''
                    with path.open('rb') as stream:
                        archive.addfile(member, stream)


def relink_script(inputs, arguments):
    lines = ['#!/bin/sh', 'set -eu',
             'ROOT=$(CDPATH=\'\' cd -- "$(dirname "$0")" && pwd -P)',
             'cd "$ROOT/relink"', 'CC=${CC:-arm-openwrt-linux-muslgnueabi-gcc}',
             'MODBUS=${1:-"$ROOT/relink/' + MODBUS_LIBRARY + '"}',
             'OUTPUT=${2:-"$ROOT/relinked"}',
             '[ ! -e "$OUTPUT" ] || { echo "Output already exists: $OUTPUT" >&2; exit 1; }',
             'mkdir -p "$OUTPUT"']
    for binary in BINARIES:
        values = ['"$MODBUS"' if path == MODBUS_LIBRARY else shlex.quote(path)
                  for path in inputs[binary]]
        lines.append('"$CC" -o "$OUTPUT/' + binary + '" ' +
                     ' '.join(values + [shlex.quote(value) for value in arguments]))
    lines.append('printf "Relinked all four device programs in %s\\n" "$OUTPUT"')
    return '\n'.join(lines) + '\n'


def package(root, output):
    require(not output.exists() and not output.is_symlink(),
            'Output already exists; preserve it and choose a new directory: ' + str(output))
    manifest = check_metadata(root)
    record = json.loads((root / SOURCE_RECORD).read_text())
    require(record['git_commit'] == git(root, 'rev-parse', 'HEAD'), 'Build belongs to a different Git commit')
    require(record['lvgl_commit'] == manifest['lvgl']['commit'], 'Build belongs to a different LVGL commit')
    require(set(record['files']) == set(source_files(root)), 'Release source inventory changed after build preparation')
    verify_files(root, record['files'])
    check_sources(root, manifest)
    inputs, arguments, toolchain = read_link_inputs(root, manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.' + output.name + '.', dir=str(output.parent)))
    try:
        paths = set(path for group in inputs.values() for path in group)
        paths.add('third_party/cjson/cJSON.h')
        for path in sorted(paths):
            copy_file(path_in(root, path), stage / 'relink' / path)
        for binary in BINARIES:
            copy_file(root / 'build' / binary, stage / 'bin' / binary)
        for component in manifest['components']:
            for notice in component['notices']:
                copy_file(root / notice['path'], stage / 'licenses' / Path(notice['path']).name)
        copy_file(root / 'LICENSE', stage / 'licenses/wash-panel-Apache-2.0.txt')
        copy_file(root / MANIFEST, stage / MANIFEST.name)
        notices = (root / 'third_party/NOTICES.md').read_text()
        notices = notices.replace('(../LICENSE)', '(licenses/wash-panel-Apache-2.0.txt)')
        notices = notices.replace('(../docs/releasing.md)', '(README.md)')
        notices = notices.replace('(patches/', '(sources/patches/')
        (stage / 'THIRD_PARTY_NOTICES.md').write_text(notices)
        copy_file(root / 'config/tina-toolchain.lock', stage / 'config/tina-toolchain.lock')
        copy_file(root / TOOLS / 'project-root.sh', stage / TOOLS / 'project-root.sh')
        copy_file(root / TOOLS / 'run-tina-container.sh', stage / TOOLS / 'run-tina-container.sh')
        copy_file(root / TOOLS / 'verify-release-relink.sh', stage / 'verify-relink.sh')
        sources = stage / 'sources'
        sources.mkdir()
        for entry in manifest['archives']:
            copy_file(root / entry['path'], sources / Path(entry['path']).name)
        for patch in manifest['patches']:
            copy_file(root / patch['path'], sources / 'patches' / Path(patch['path']).name)
        source_tar(root, sorted(record['files']), sources / 'application.tar.gz')
        with (sources / 'lvgl.tar.gz').open('wb') as stream:
            subprocess.check_call(['git', '-C', str(root / 'third_party/lvgl'),
                                   'archive', '--format=tar.gz', manifest['lvgl']['commit']], stdout=stream)
        (stage / 'relink.sh').write_text(relink_script(inputs, arguments))
        receipt = {'git_commit': record['git_commit'], 'lvgl_commit': record['lvgl_commit'],
                   'toolchain': toolchain, 'source_files': record['files'],
                   'link_inputs': inputs, 'link_arguments': arguments,
                   'binaries': {binary: sha256(stage / 'bin' / binary) for binary in BINARIES}}
        (stage / 'build-info.json').write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
        (stage / 'README.md').write_text(bundle_readme(record['git_commit']))
        files = sorted(path for path in stage.rglob('*') if path.is_file())
        checksums = {str(path.relative_to(stage)): sha256(path) for path in files}
        (stage / 'SHA256SUMS').write_text(''.join('{}  {}\n'.format(checksums[name], name)
                                                for name in sorted(checksums)))
        verify_files(stage, checksums)
        # Detect an edit during the copy, rather than sealing mixed build inputs.
        verify_files(root, record['files'])
        verify_files(root, checksum_file(root / INPUTS / 'SHA256SUMS'))
        require(not output.exists() and not output.is_symlink(), 'Output appeared while assembling release')
        os.rename(str(stage), str(output))
        print('Assembled {} verified files in {}'.format(len(files), output))
    finally:
        if stage.exists():
            shutil.rmtree(str(stage))


def bundle_readme(commit):
    return '''# wash-panel 设备程序与发布材料

本包来自提交 `{commit}`，包含四个 ARMv7 musl 静态程序。来源、版本与许可见
[第三方声明](THIRD_PARTY_NOTICES.md)、[依赖清单](release-manifest.json)和
[本次构建记录](build-info.json)。所有文件的 SHA-256 在 `SHA256SUMS`。

在本目录检查文件完整性：

```sh
sha256sum -c SHA256SUMS
# macOS 可用：shasum -a 256 -c SHA256SUMS
```

安装并启动 Docker，按应用源码归档中的 `docs/local-checks.md` 校验并导入
ARM64 OCI 镜像后，可在本目录执行完整重新链接验证：

```sh
sh .agents/skills/mcu-tools/scripts/run-tina-container.sh sh verify-relink.sh
```

镜像归档不包含在本包内，需要另行取得；文件名与摘要见 `release-manifest.json`
的 `toolchain.image_archive`。入口按 `config/tina-toolchain.lock` 选择已安装的
固定 ARM64 镜像，只挂载本包，并关闭编译容器的
网络。验证先从 `relink/` 的完整输入重新链接四个程序，核对与 `bin/` 逐字节一致；
再解压随包 libmodbus 源码，在临时副本中修改版本常量、重编该库并重新链接，确认
三个使用该库的程序发生变化，`washctl` 保持不变。原材料不会被替换。

在同一工具链容器内，也可指定自己的 libmodbus 静态库和一个新的输出目录：

```sh
sh relink.sh /work/my-libmodbus/lib/libmodbus.a /work/my-relinked-programs
```

`licenses/` 包含应用与第三方原文；`sources/` 包含应用源码快照、完整 LVGL、
libmodbus、Mbed TLS、libwebsockets、musl 上游归档及项目补丁。应用源码快照保留
构建工具、生成资源和当前 FStudio 项目源文件，排除了项目临时目录中的运行数据库。
musl 是上游基础源码，实际工具链中的运行库另以摘要记录。更详细的构建说明及设备
验收说明位于应用源码归档的 `docs/releasing.md` 和 `docs/device-acceptance.md`。
'''.format(commit=commit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'record', 'package', 'verify'))
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, default=Path('build/release/materials'))
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.action == 'check':
            manifest = check_metadata(root)
            print('Verified {} device components and their source/license checksums'.format(len(manifest['components'])))
        elif args.action == 'record':
            record_sources(root)
        elif args.action == 'package':
            package(root, path_in(root, str(args.output)))
        else:
            output = path_in(root, str(args.output))
            verify_files(output, checksum_file(output / 'SHA256SUMS'))
            print('Verified release bundle checksums: ' + str(output))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, tarfile.TarError) as error:
        print('Release materials: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
