#!/usr/bin/env python3
"""R8 negative fixtures: compare identities and semantics, never just totals."""
from __future__ import print_function
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from project_test_paths import PATH_ROOT as ROOT, SCRIPTS
import product_profile
import check_product_profile as checker


def links(source, target):
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.is_dir():
            links(item, target / item.name)
        else:
            (target / item.name).symlink_to(item.resolve())


def write_json(path, payload):
    if path.is_symlink():
        path.unlink()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    baseline = product_profile.load(str(ROOT))
    protected = [ROOT / 'config/product-profile.json']
    protected += [ROOT / baseline['paths'][key] for key in product_profile.PATH_KEYS if key != 'project']
    protected += [ROOT / path for paths in checker.REPLACEMENT_EVIDENCE.values() for path in paths]
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    original_alarm_records = checker.generator.alarm_records
    def changed_duration(project):
        records = original_alarm_records(project)
        records[0]['source_duration'] += 1
        return records
    try:
        checker.generator.alarm_records = changed_duration
        changed = checker.collect(str(ROOT), baseline)
        assert changed['baseline']['alarm_fingerprint'] != baseline['inventory']['baseline']['alarm_fingerprint']
    finally:
        checker.generator.alarm_records = original_alarm_records
    excluded_screens = product_profile.excluded_screen_uuids(baseline)
    assert len(excluded_screens) == 12
    assert 'c962b84d-996b-4221-a758-3dd16c62db57' not in excluded_screens
    assert all(screen['uuid'] not in excluded_screens for screen in baseline['inventory']['screens'])
    assert checker.excluded_ids(baseline) == set()
    assert all(g['screen_name'] != '联网设置' or g['kind'] == 'unsupported_write'
               for g in baseline['inventory']['gaps'])
    gaps = baseline['inventory']['gaps']
    users = [g for g in gaps if g.get('scope') == 'user_management']
    assert len(users) == 12 and all(g['status'] == 'replaced' and g['replacement']['feature'] == 'named_user_management' for g in users)
    access_id = 'a4b3cb67-db68-a8a9-d1c3-10c208c51e03/NumericCharInfo/1/input'
    access = next(g for g in gaps if g['id'] == access_id)
    assert access['status'] == 'replaced' and access['replacement']['feature'] == 'access_password_login'
    wifi = [g for g in gaps if g.get('scope') == 'controller_wifi_write']
    assert len(wifi) == 2 and all(g['status'] == 'pending' and
                                g['replacement']['feature'] == 'device_wifi' and
                                g['replacement']['status'] == 'implemented' for g in wifi)
    assert len(gaps) == 15 and sum(g['status'] == 'pending' for g in gaps) == 2
    replacements = [n for n in baseline['inventory']['native_inputs'] if 'replacement' in n]
    assert {n['id'] for n in replacements} == {access_id} | {g['id'] for g in wifi} | {g['id'] for g in users}
    assert all(not n['available'] for n in replacements), 'old inputs are still unavailable'
    # Documentation must preserve product decisions and distinguish a plan from
    # an implemented feature; code generation must not restore the old claims.
    report = checker.report(baseline)
    for required in ('已从产品界面移除', '1～4 级密码', '用户管理已替代 12 项',
                     '权限密码已替代 1 项', '本机 Wi-Fi 输入已实现 2 项',
                     '旧控制板写入待实现 2 项', 'TinaLinux 设备自身',
                     '2 条仍待实现、13 条已替代', 'native_inputs.available',
                     '原 Modbus 文本寄存器写入仍缺字符打包和生效确认流程',
                     '与原来的命名用户改密不同'):
        assert required in report, 'missing scope/evidence distinction: ' + required
    for outdated in ('必须确定 TinaLinux 替代产品需求', '尚需决定是否需要',
                     '三类功能已实现', '完整用户管理已实现',
                     '三类功能仍未实现', 'F1/F2/F3',
                     '没有因此删除界面', '当前联网页是说明页',
                     '用户管理和主板联网设置仍未实现',
                     'remaining-feature-migration-plan.md', 'source-migration-audit.md'):
        assert outdated not in report, 'outdated completion/scope claim: ' + outdated
    assert (ROOT / 'docs/product-scope.md').read_text(encoding='utf-8') == report, 'product scope document is stale'
    model = checker.read_json(str(ROOT / baseline['paths']['model']))
    gap = next(g for g in baseline['inventory']['gaps']
               if g['kind'] == 'unsupported_write' and g['screen_name'] == '联网设置'
               and g['component_id'] != '@screen')

    def source_widget(payload, entry):
        screen = next(s for s in payload['screens'] if s['uuid'] == entry['screen_uuid'])
        return next(w for w in screen['widgets'] if str(w['component_id']) == entry['component_id']
                    and w['type'] == entry['component_type'])

    with tempfile.TemporaryDirectory(prefix='wash-profile-fixture-') as directory:
        root = Path(directory)
        (root / SCRIPTS).parent.mkdir(parents=True, exist_ok=True)
        (root / SCRIPTS).symlink_to(ROOT / SCRIPTS, target_is_directory=True)
        for name in ('src', 'config', 'outputs'):
            links(ROOT / name, root / name)
        project = root / baseline['paths']['project']
        project.parent.mkdir(parents=True, exist_ok=True)
        project.symlink_to(ROOT / baseline['paths']['project'], target_is_directory=True)
        profile_path = root / 'config/product-profile.json'
        model_path = root / baseline['paths']['model']

        def run(code, fragment=None, custom=None):
            command = [sys.executable, str(ROOT / SCRIPTS / 'check_product_profile.py'), '--root', str(root)]
            if custom:
                command += ['--profile', custom]
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            output = (result.stdout + result.stderr).decode('utf-8')
            assert result.returncode == code, output
            if fragment:
                assert fragment in output, output

        run(0, '仍有待解决缺口')
        native = [n for n in baseline['inventory']['native_inputs'] if n['input_register_id'] == 65789]
        assert len(native) == 1 and native[0]['available'] and native[0]['input_address'] == 100
        assert native[0]['id'] not in {g['id'] for g in baseline['inventory']['gaps']}
        assert len(baseline['inventory']['keyboard_actions']) == 108
        assert len(baseline['inventory']['native_inputs']) == 43

        password_id = '7829bd7e-090e-44b6-acc4-034e9ec67f88/NumericCharInfo/8/input'
        passwords = [n for n in baseline['inventory']['native_inputs'] if n['input_kind'] == 'UI_INPUT_LOCK_PASSWORD']
        assert len(passwords) == 1 and passwords[0]['id'] == password_id and passwords[0]['available']
        assert password_id not in {g['id'] for g in baseline['inventory']['gaps']}
        # Only this exact source object/address can use the password implementation.
        changed = copy.deepcopy(model)
        password_widget = source_widget(changed, passwords[0])
        password_widget['input']['address'] = '10114'
        write_json(model_path, changed)
        run(1, 'gaps: unregistered item')
        write_json(model_path, model)

        # Add a previously unmapped source action to an existing generated widget.
        changed = copy.deepcopy(model)
        widget = source_widget(changed, gap)
        widget['actions'].append({'type': 'UnimplementedFixtureAction'})
        write_json(model_path, changed)
        run(1, 'gaps: unregistered item')

        # Same total, different identity: moving the unsupported input must still fail.
        changed = copy.deepcopy(model)
        widget = source_widget(changed, gap)
        other = next(w for s in changed['screens'] for w in s['widgets']
                     if s['name'] == '主界面' and w['type'] == 'SwitchInfo')
        other['input'] = copy.deepcopy(widget['input'])
        other['addresses'] = ['4X203']
        widget['input'] = {'kind': 'none', 'max_length': 0, 'device_id': '', 'register_id': '',
                           'address': '', 'has_range': False, 'min_value': '0', 'max_value': '0'}
        write_json(model_path, changed)
        actual = checker.collect(str(root), baseline)
        assert len(actual['gaps']) == len(baseline['inventory']['gaps'])
        run(1, 'gaps: unregistered item')

        changed = copy.deepcopy(model)
        source_widget(changed, gap)['input']['address'] = '999'
        write_json(model_path, changed)
        run(1, 'gaps: changed item')

        changed = copy.deepcopy(model)
        source_widget(changed, gap)['input']['kind'] = 'none'
        write_json(model_path, changed)
        run(1, 'gaps: stale record')
        write_json(model_path, model)

        cases = []
        changed = copy.deepcopy(baseline); changed['inventory']['gaps'].append(copy.deepcopy(changed['inventory']['gaps'][0]))
        cases.append((changed, 'Duplicate gaps'))
        changed = copy.deepcopy(baseline); changed['inventory']['screens'][0]['uuid'] = 'missing-screen'
        cases.append((changed, 'screens:'))
        changed = copy.deepcopy(baseline); changed['inventory']['screens'].append(copy.deepcopy(changed['inventory']['screens'][0]))
        cases.append((changed, 'Duplicate screens'))
        changed = copy.deepcopy(baseline); changed['languages'] = ['zh', 'en', 'ar']
        cases.append((changed, 'zh/en/es'))
        changed = copy.deepcopy(baseline); changed['paths']['bindings'] = 'missing.json'
        cases.append((changed, 'Required profile input missing'))
        changed = copy.deepcopy(baseline); changed['inventory']['gaps'][0]['status'] = 'excluded'
        cases.append((changed, 'gaps: changed item'))
        # A named-user replacement must remain distinct from the level-password
        # input, and it must not conceal the original controller write.
        changed = copy.deepcopy(baseline)
        changed['inventory']['gaps'][0]['replacement'] = copy.deepcopy(access['replacement'])
        cases.append((changed, 'gaps: changed item'))
        changed = copy.deepcopy(baseline)
        changed['inventory']['gaps'][0]['status'] = 'pending'
        cases.append((changed, 'gaps: changed item'))
        changed = copy.deepcopy(baseline)
        next(g for g in changed['inventory']['gaps'] if g['id'] == access_id)['status'] = 'pending'
        cases.append((changed, 'gaps: changed item'))
        changed = copy.deepcopy(baseline)
        changed['inventory']['gaps'] = [g for g in changed['inventory']['gaps'] if g['id'] != wifi[0]['id']]
        cases.append((changed, 'gaps: unregistered item'))
        changed = copy.deepcopy(baseline)
        next(g for g in changed['inventory']['gaps'] if g['id'] == wifi[0]['id'])['replacement']['status'] = 'pending'
        cases.append((changed, 'gaps: changed item'))
        changed = copy.deepcopy(baseline)
        next(n for n in changed['inventory']['native_inputs'] if n['id'] == access_id)['available'] = True
        cases.append((changed, 'native_inputs: changed item'))
        for changed, message in cases:
            write_json(profile_path, changed)
            run(1, message)
        write_json(profile_path, baseline)

        # Removing actual runtime wiring must invalidate its documented status.
        runtime_cases = (
            ('src/ui/ui_users.c', 'int rc = wash_users_submit(service, &request, &v->request_id);', 'int rc = 0;', 'named_user_management'),
            ('src/security/wash_users.c', 'ui_pbkdf2_hmac_sha256(', 'missing_hash_function(', 'named_user_management'),
            ('src/ui/ui.c', 'return ui_wifi_create(runtime_parent_override);', 'return NULL;', 'device_wifi'),
            ('src/ui/ui_operations.c',
             'state.access.id = ui_login_view_open(parent, required_level, access_submit_cb, access_cancel_cb, NULL);',
             'state.access.id = 0;', 'access_password_login'),
            ('src/network/wash_wifi.c', 'ok(w, "SAVE_CONFIG")', 'ok(w, "PING")', 'device_wifi'),
        )
        for name, old, new, feature in runtime_cases:
            path = root / name
            original = path.read_text(encoding='utf-8')
            assert original.count(old) == 1, name
            path.unlink()
            path.write_text(original.replace(old, new), encoding='utf-8')
            run(1, 'Runtime replacement evidence missing: ' + feature)
            path.write_text(original, encoding='utf-8')

        # Configuration checks must work with no local documentation present.
        assert not (root / 'docs').exists()
        write_json(root / 'custom-profile.json', baseline)
        run(0, custom='custom-profile.json')
        run(0)
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}, 'check mutated real inputs'
    print('ok: R8 identities, action/address changes, stale records, invalid profiles rejected; no local documentation required')
    print('ok: local RW100 classified as available; source keyboard/native input relationship recorded; real files unchanged')
    print('ok: named-user inputs replaced; access password replaced; native Wi-Fi implemented and controller writes pending')
    print('ok: false completion, removed controller gaps and missing runtime entry/save paths rejected; generated documentation matches')


if __name__ == '__main__':
    main()
