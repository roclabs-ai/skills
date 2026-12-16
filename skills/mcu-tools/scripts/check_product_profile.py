#!/usr/bin/env python3
"""Compare current product facts with the reviewed inventory, without updating it."""
from __future__ import print_function
import argparse
import collections
import csv
import hashlib
import json
import os
import sys

import product_profile as profile_config
import generate_lvgl_screens as generator
import generate_modbus_map as map_generator

DISABLED_ACTIONS = {
    'UI_CONTROL_ACTION_FLINK_BIT': 'FLink 平台位操作尚无本地实现',
    'UI_CONTROL_ACTION_FLINK_WORD': 'FLink 平台字操作尚无本地实现',
    'UI_CONTROL_ACTION_DATA_TRANSFER': '源数据传输动作尚无本地实现',
    'UI_CONTROL_ACTION_SYSTEM': '源系统动作尚无本地实现',
    'UI_CONTROL_ACTION_NONE': '源动作未映射为可执行动作',
}

# Reviewed source inputs. These identities describe the old widgets; a native
# replacement does not make the original widget or controller write available.
USER_MANAGEMENT_INPUTS = {
    '18863814-5f3b-4e27-a7a9-0c834bef6599': {
        '3': '确认新密码', '4': '新密码', '5': '用户名', '6': '原密码'},
    '3eacd675-1ad6-4726-9020-36bee4a00e83': {
        '5': '密码', '6': '用户名', '7': '确认密码', '8': '注销时间'},
    '5331e862-4429-42c4-b721-43891e0e9cbd': {'2': '密码'},
    '5e622841-7b15-406c-8fe9-40b47a5b152f': {'2': '用户名'},
    'ad16075d-af58-45b3-8b28-deba24a30061': {'1': '用户名', '2': '密码'},
}
ACCESS_PASSWORD_SCREEN = 'a4b3cb67-db68-a8a9-d1c3-10c208c51e03'
WIFI_SCREEN = 'c962b84d-996b-4221-a758-3dd16c62db57'

# Check the reviewed entry points as well as the source-widget baseline. This
# is a bounded source check, not a replacement for UI or device acceptance.
REPLACEMENT_EVIDENCE = {
    'named_user_management': {
        'src/ui/ui.c': (
            'return ui_users_create(runtime_parent_override);', 'lv_obj_add_event_cb(users, load_users_cb, LV_EVENT_CLICKED, NULL);'),
        'src/ui/ui_users.c': (
            'int rc = wash_users_submit(service, &request, &v->request_id);',
            'ui_operations_configuration_access(4)', 'WASH_USERS_CHANGE_PASSWORD', 'WASH_USERS_DELETE'),
        'src/security/wash_users.c': (
            'ui_pbkdf2_hmac_sha256(', 'wash_password_matches(',
            'commit_change(u, request, &record', 'expire_locked(u)'),
    },
    'access_password_login': {
        'src/ui/ui.c': (
            'ui_operations_close_inputs, ui_operations_authorize_navigation, navigation_notice',),
        'src/ui/ui_operations.c': (
            'state.access.id = ui_login_view_open(parent, required_level, access_submit_cb, access_cancel_cb, NULL);',
            'wash_auth_session_submit(&state.access.session, password, state.access.required_level,',
            'show_access_prompt(model, required, popup, NULL);'),
        'src/ui/ui_login_view.c': (
            'view->textarea = lv_textarea_create(panel);',
            'lv_obj_add_event_cb(keyboard, submit_event, LV_EVENT_READY, view);'),
    },
    'device_wifi': {
        'src/business/wash_catalog.h': (
            '#define WASH_CATALOG_NET_SETTINGS_UUID "' + WIFI_SCREEN + '"',),
        'src/ui/ui.c': (
            'if(ui_policy_screen_is(model, WASH_CATALOG_NET_SETTINGS_UUID)) return ui_wifi_create(runtime_parent_override);',),
        'src/ui/ui_wifi.c': (
            'secret ? UI_INPUT_VIEW_WIFI_PASSWORD : UI_INPUT_VIEW_WIFI_SSID',
            'ui_input_view_open(lv_layer_top(), &config, input_submit, input_cancel, v);',
            'case WIFI_ACTION_INPUT: accept_input(v); break;',
            'wash_wifi_connect(service, v->ssid, v->password, v->security)'),
        'src/network/wash_wifi.c': (
            '"SET_NETWORK %d ssid %s"', '"SET_NETWORK %d psk %s"',
            'ok(w, "SAVE_CONFIG")', 'w->backend.verify_saved('),
    },
}


def classify_reviewed_input(entry):
    if entry['component_type'] != 'NumericCharInfo':
        return
    screen, component = entry['screen_uuid'], entry['component_id']
    label = USER_MANAGEMENT_INPUTS.get(screen, {}).get(component)
    if label:
        entry.update({'label_zh': label, 'scope': 'user_management', 'status': 'replaced',
                      'reason': '命名用户管理由本机用户管理页面替代；等级密码仍单独使用',
                      'replacement': {'feature': 'named_user_management', 'status': 'implemented',
                                      'implementation': 'ui_users_create / wash_users_submit'}})
    elif screen == ACCESS_PASSWORD_SCREEN and component == '1':
        entry.update({'label_zh': '权限密码', 'scope': 'access_password', 'status': 'replaced',
                      'reason': '权限密码输入已由新登录窗口替代；旧页面保留为说明页',
                      'replacement': {'feature': 'access_password_login', 'status': 'implemented',
                                      'implementation': 'ui_login_view_open / wash_auth_session_submit'}})
    elif screen == WIFI_SCREEN and component in ('1', '2'):
        entry.update({'label_zh': 'Wi-Fi 名称' if component == '1' else 'Wi-Fi 密码',
                      'scope': 'controller_wifi_write',
                      'reason': '旧控制板的 Wi-Fi 文本写入未实现；本机联网不通过此 Modbus 寄存器',
                      'replacement': {'feature': 'device_wifi', 'status': 'implemented',
                                      'implementation': 'ui_wifi_create / wash_wifi_connect'}})


def check_replacement_evidence(root, entries):
    features = {entry['replacement']['feature'] for entry in entries if 'replacement' in entry}
    for feature in sorted(features):
        for path, fragments in REPLACEMENT_EVIDENCE[feature].items():
            with open(os.path.join(root, path), encoding='utf-8') as stream:
                source = ''.join(stream.read().split())
            for fragment in fragments:
                if ''.join(fragment.split()) not in source:
                    raise ValueError('Runtime replacement evidence missing: %s (%s)' % (feature, path))


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def read_json(path):
    with open(path, encoding='utf-8') as stream:
        return json.load(stream)


def unique(items, key, label):
    result = {}
    for item in items:
        ident = item[key]
        if ident in result:
            raise ValueError('Duplicate %s: %s' % (label, ident))
        result[ident] = item
    return result


def widget_key(screen, widget):
    return '%s/%s/%s' % (screen['uuid'], widget['type'], str(widget['component_id']))


def collect(root, profile):
    paths = {key: os.path.join(root, value) for key, value in profile['paths'].items()}
    for key, path in paths.items():
        if not os.path.exists(path):
            raise ValueError('Required profile input missing: %s (%s)' % (key, path))
    model = read_json(paths['model'])
    bindings = read_json(paths['bindings'])
    profile_config.assert_excluded_sources(root, profile)
    screens = model['screens']
    unique(screens, 'uuid', 'screen UUID')
    known = {s['uuid']: (s['name'], generator.ENGLISH_TITLES.get(s['name'], s['name']),
                         generator.SPANISH_TITLES.get(s['name'], s['name'])) for s in screens}
    binding_index = generator.load_binding_index(paths['bindings'])
    with open(paths['map_csv'], encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    approvals = map_generator.load_write_approvals(paths['approvals_csv'])
    reviews = map_generator.load_review_hashes(paths['write_review'])
    map_generator.validate_rows(rows, approvals, reviews)
    writable = {r['point_id'] for r in rows if r.get('access') in ('write', 'readwrite')}
    facts = {'screens': [], 'gaps': [], 'native_inputs': [], 'keyboard_actions': [],
             'source_text_gaps': []}
    generated_count = 0

    def location(screen, widget=None):
        return {'screen_uuid': screen['uuid'], 'screen_name': screen['name'],
                'component_type': widget['type'] if widget else '@screen',
                'component_id': str(widget['component_id']) if widget else '@screen'}

    def action_facts(screen, source, converted, widget=None):
        if len(source) != len(converted):
            raise ValueError('Action representation mismatch: ' + screen['uuid'])
        base = widget_key(screen, widget) if widget else screen['uuid'] + '/@screen'
        for index, (action, mapped) in enumerate(zip(source, converted)):
            entry = location(screen, widget)
            entry.update({'id': base + '/action/' + str(index), 'action_index': index,
                          'addresses': action.get('address_nodes', []),
                          'fingerprint': digest({'source': action, 'mapped': mapped})})
            if mapped['kind'] in DISABLED_ACTIONS:
                entry.update({'kind': 'disabled_action', 'status': 'pending',
                              'reason': DISABLED_ACTIONS[mapped['kind']]})
                facts['gaps'].append(entry)
            elif mapped['kind'] == 'UI_CONTROL_ACTION_KEYBOARD':
                entry['replacement'] = 'LVGL native keyboard; not a one-to-one input mapping'
                facts['keyboard_actions'].append(entry)

    for screen in screens:
        if not os.path.isfile(os.path.join(paths['project'], screen['source_file'])):
            raise ValueError('Missing source page: ' + screen['source_file'])
        originals = {widget_key(screen, w): w for w in screen['widgets']}
        if len(originals) != len(screen['widgets']):
            raise ValueError('Duplicate widget identity: ' + screen['uuid'])
        generated = generator.selected_widgets(screen, known, binding_index)
        generated_count += len(generated)
        facts['screens'].append({'uuid': screen['uuid'], 'name': screen['name'],
                                 'source_file': screen['source_file'],
                                 'source_widgets': len(screen['widgets']),
                                 'generated_widgets': len(generated),
                                 'source_fingerprint': digest(screen),
                                 'generated_fingerprint': digest(generated)})
        for source in screen['widgets']:
            texts = source.get('texts', {})
            meaningful = lambda lang: any(v.strip() not in ('', '-', '—') for v in texts.get(lang, []))
            if meaningful('1'):
                missing = [lang for lang, key in (('en', '2'), ('es', '3')) if not meaningful(key)]
                if missing:
                    facts['source_text_gaps'].append({'id': widget_key(screen, source), 'languages': missing})
        for widget in generated:
            key = '%s/%s/%s' % (screen['uuid'], widget['source_type'], widget['component_id'])
            source = originals[key]
            action_facts(screen, source.get('actions', []), widget['control_actions'], source)
            entry = location(screen, source)
            entry.update({'id': key + '/input', 'input_kind': widget['input_kind'],
                          'addresses': source.get('addresses', []),
                          'input_register_id': widget['input_register_id'],
                          'input_address': widget['input_address'], 'write_point': widget['write_point'],
                          'fingerprint': digest({'source': source.get('input', {}),
                                                 'addresses': source.get('addresses', []),
                                                 'kind': widget['input_kind'],
                                                 'write_point': widget['write_point'],
                                                 'writable': widget['write_point'] in writable})})
            reason = None
            if widget['write_point'] != 'UI_POINT_NONE' and (
                    widget['write_point'] not in writable or widget['input_kind'] == 'UI_INPUT_TEXT'):
                entry['kind'] = 'unsupported_write'
                reason = '文本寄存器打包协议未定义' if widget['input_kind'] == 'UI_INPUT_TEXT' else '点位当前不允许写入'
            elif profile_config.disabled_input(widget):
                entry['kind'] = 'disabled_input'
                reason = '无可用 Modbus 写入绑定，且不属于已实现的本地 RW 数值输入'
            if reason:
                entry.update({'status': 'pending', 'reason': reason})
                classify_reviewed_input(entry)
                facts['gaps'].append(entry)
            if widget['input_kind'] != 'UI_INPUT_NONE':
                native = {key: value for key, value in entry.items()
                          if key not in ('status', 'reason', 'scope', 'label_zh')}
                # Availability still refers to this generated input. Native
                # replacements are recorded separately under replacement.
                native['available'] = reason is None
                native['implementation'] = 'show_native_input / LVGL keyboard'
                facts['native_inputs'].append(native)
        action_facts(screen, screen.get('actions', []),
                     [generator.control_action_for(a, known) for a in screen.get('actions', [])])
    for name in facts:
        facts[name].sort(key=lambda item: item.get('id', item.get('uuid')))
    check_replacement_evidence(root, facts['gaps'])
    alarms = generator.alarm_records(paths['project'])
    # Keep the existing fingerprint wire keys; this historical key does not
    # establish seconds or a trigger delay. Raw source values remain checked.
    fingerprint_alarms = [dict(item) for item in alarms]
    for item in fingerprint_alarms:
        item['duration_s'] = item.pop('source_duration')
    facts['baseline'] = {
        'screens': len(screens), 'source_widgets': sum(len(s['widgets']) for s in screens),
        'generated_widgets': generated_count, 'points': len(rows), 'point_map_fingerprint': digest(rows),
        'binding_fingerprint': digest(bindings),
        'populated_references': len(bindings.get('occurrences', [])),
        'effective_references': sum(bool(item.get('active', True)) for item in bindings.get('occurrences', [])),
        'alarms': len(alarms),
        'alarm_fingerprint': digest(fingerprint_alarms), 'history_limit': generator.alarm_history_limit(paths['project'])}
    return facts


def compare(expected, actual):
    errors = []
    for section in ('screens', 'gaps', 'native_inputs', 'keyboard_actions', 'source_text_gaps'):
        key = 'uuid' if section == 'screens' else 'id'
        before = unique(expected[section], key, section)
        after = unique(actual[section], key, section)
        for ident in sorted(set(before) | set(after)):
            if ident not in before:
                errors.append('%s: unregistered item: %s' % (section, ident))
            elif ident not in after:
                errors.append('%s: stale record (update inventory after review): %s' % (section, ident))
            elif before[ident] != after[ident]:
                errors.append('%s: changed item: %s' % (section, ident))
    if expected['baseline'] != actual['baseline']:
        errors.append('Structure/point/alarm baseline changed')
    return errors


def excluded_ids(profile):
    known = {g['id'] for g in profile['inventory']['gaps']}
    excluded = set()
    for decision in profile.get('scope_decisions', []):
        if not decision.get('decision') or not decision.get('authority'):
            raise ValueError('Scope decision requires reason and authority')
        for ident in decision.get('gap_ids', []):
            if ident not in known or ident in excluded:
                raise ValueError('Invalid or duplicate scope decision item: ' + ident)
            excluded.add(ident)
    return excluded


def status_summary(entries):
    pending = collections.Counter(g.get('scope', 'other') for g in entries if g['status'] == 'pending')
    replaced = sum(g['status'] == 'replaced' and g.get('scope') == 'access_password' for g in entries)
    users = sum(g['status'] == 'replaced' and g.get('scope') == 'user_management' for g in entries)
    wifi = sum(g.get('replacement', {}).get('feature') == 'device_wifi' and
               g['replacement']['status'] == 'implemented' for g in entries)
    summary = '用户管理已替代 %d 项；权限密码已替代 %d 项；本机 Wi-Fi 输入已实现 %d 项，旧控制板写入待实现 %d 项。' % (
        users, replaced, wifi, pending['controller_wifi_write'])
    if pending['other']:
        summary += '其他待解决条目 %d 项。' % pending['other']
    return summary


def report(profile):
    facts = profile['inventory']
    excluded = excluded_ids(profile)
    entries = [g for g in facts['gaps'] if g['id'] not in excluded]
    pending = [g for g in entries if g['status'] == 'pending']
    lines = ['# 当前功能与原工程迁移状态', '',
             '<!-- Generated by check_product_profile.py --print-report; do not edit by hand. -->', '',
             '**%s**' % status_summary(entries), '',
             '清单保留原来的 %d 条记录用于追溯，其中 %d 条仍待实现、%d 条已替代。Wi-Fi 两条记录同时注明本机联网已实现和旧控制板写入未实现，不把两个目标算成同一件事。' % (
                 len(entries), len(pending), sum(g['status'] == 'replaced' for g in entries)), '',
             '## 当前能做什么，仍缺什么', '',
             '| 功能 | 当前状态 | 范围 |', '|---|---|---|',
             '| 用户账号管理 | 已由新页面替代 | 支持命名用户新增、删除、改密、登录和注销时间。现有 1～4 级密码单独使用。 |',
             '| 权限密码输入 | 已由新登录窗口替代 | 输入密码、校验等级，并继续受保护的操作；旧“密码输入”页面保留为说明页。 |',
             '| 本机 Wi-Fi 名称和密码 | 已实现 | 新联网页支持搜索、选网、手动输入、连接和保存，管理 TinaLinux 设备自身的无线网络。 |',
             '| 旧控制板 Wi-Fi 名称和密码写入 | 未实现 | 原 Modbus 文本寄存器写入仍缺字符打包和生效确认流程，不能用本机联网成功代替。 |',
             '| 参数页的锁屏密码 | 已实现 | 修改等级 1 密码，保存后生效；与原来的命名用户改密不同。 |', '',
             '用户管理使用新的本机页面；原来的单独输入页面仍保留为说明页。', '',
             '新实现的入口见[页面创建](../src/ui/ui.c)、[用户管理](../src/ui/ui_users.c)、[权限登录](../src/ui/ui_login_view.c)、[权限验证与续办](../src/ui/ui_operations.c)、[本机联网页](../src/ui/ui_wifi.c)及[联网后台](../src/network/wash_wifi.c)。实际设备测试的版本和范围见[验收记录](device-acceptance.md)。', '',
             '## 逐项记录', '',
             '| 序号 | 原页面 | 输入项（控件号） | 状态 | 说明 |',
             '|---|---|---|---|---|']
    for number, entry in enumerate(entries, 1):
        state = '已替代' if entry['status'] == 'replaced' else '未实现'
        if entry.get('scope') == 'controller_wifi_write':
            state = '本机已实现；旧控制板写入未实现'
        target = '%s（%s）' % (entry.get('label_zh', entry['component_type']), entry['component_id'])
        if 'action_index' in entry:
            target += ' / action[%s]' % entry['action_index']
        lines.append('| %s | %s | %s | %s | %s |' % (
            number, entry['screen_name'], target, state, entry['reason']))
    lines += ['', '## 清单与检查器的含义', '',
              '- [产品清单](../config/product-profile.json)中的 gaps 保留旧条目的身份和输入资料；status=pending 才计入待实现，status=replaced 表示功能已有替代入口。',
              '- replacement 单独记录已实现的替代功能。Wi-Fi 的旧控制板写入仍为 pending，同时其本机联网 replacement 为 implemented。',
              '- native_inputs.available 只表示原生成控件能否提交，不代表替代页面是否可用；替代关系记录在 replacement 中。',
              '- 检查器核对具体页面、控件、地址和既有指纹，并核对替代实现的关键源码入口。缺少入口或删掉旧控制板写入缺口，都会报错。',
              '- 关键源码入口检查不是完整的行为测试。基线检查通过不等于原工程全部迁移，也不等于真机或整机验收通过。', '',
              '报告生成命令：', '', chr(96) * 3 + 'sh',
              'python3 .agents/skills/mcu-tools/scripts/check_product_profile.py --print-report > docs/product-scope.md',
              chr(96) * 3, '', '## 已决定不纳入当前产品的功能', '']
    for decision in profile.get('scope_decisions', []):
        lines.append('- **%s。**' % decision['decision'])
    lines += ['', '上述范围决定不排除用户管理，也不把本机联网与旧控制板联网合并。原工程文件仍保留作核对依据。', '',
              '## 版本范围', '',
              '- 中文、英文、西班牙语；1024 × 600；当前登记 %d 个页面。' % len(facts['screens']),
              '- 页面和控件数量不代表所有功能都已完成。',
              '- 源文本缺失：英文 %d 项、西班牙语 %d 项；不等于最终显示缺失数量。' % tuple(
                  sum(lang in g['languages'] for g in facts['source_text_gaps']) for lang in ('en', 'es'))]
    return '\n'.join(lines) + '\n'


def check(root, profile_path=None):
    profile = profile_config.load(root, profile_path)
    excluded_ids(profile)
    facts = collect(root, profile)
    errors = compare(profile['inventory'], facts)
    if errors:
        raise ValueError('\n'.join(errors))
    return facts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=profile_config.ROOT)
    parser.add_argument('--profile')
    parser.add_argument('--print-report', action='store_true', help='Print documentation; never update configuration')
    args = parser.parse_args()
    try:
        if args.print_report:
            check(args.root, args.profile)
            print(report(profile_config.load(args.root, args.profile)), end='')
            return 0
        facts = check(args.root, args.profile)
        print('版本基线检查通过；仍有待解决缺口。' if any(
            g['status'] == 'pending' for g in facts['gaps']) else '版本基线检查通过。')
        print(status_summary(facts['gaps']))
        print('This is not full parity or release acceptance.')
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print('Product profile check failed: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
