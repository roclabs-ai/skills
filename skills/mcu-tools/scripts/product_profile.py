#!/usr/bin/env python3
"""Shared product configuration. Reading it never changes the baseline."""
from __future__ import print_function
import argparse
import json
import os

from mcu_project import project_root
ROOT = str(project_root())
DEFAULT_PROFILE = 'config/product-profile.json'
PATH_KEYS = ('project', 'model', 'bindings', 'extract_csv', 'map_csv', 'approvals_csv',
             'write_review', 'ui_header', 'ui_source', 'points_header', 'points_source')


def load(root=ROOT, path=None):
    path = path or DEFAULT_PROFILE
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    with open(path, encoding='utf-8') as stream:
        profile = json.load(stream)
    if profile.get('version') != 1:
        raise ValueError('Unsupported product profile version')
    if profile.get('languages') != ['zh', 'en', 'es']:
        raise ValueError('This runtime supports the approved zh/en/es profile only')
    if profile.get('resolution') != [1024, 600]:
        raise ValueError('This runtime requires 1024x600')
    for key in PATH_KEYS:
        value = profile.get('paths', {}).get(key)
        if not isinstance(value, str) or not value or os.path.isabs(value) or '..' in value.replace('\\', '/').split('/'):
            raise ValueError('Invalid profile path: ' + key)
    if not isinstance(profile.get('inventory'), dict):
        raise ValueError('Missing profile inventory')
    return profile


def local_numeric_input(widget):
    # Mirrors the existing native input contract in ui.c / ui_local_state.h.
    return widget['input_kind'] == 'UI_INPUT_NUMERIC' and widget['input_register_id'] == 65789


def disabled_input(widget):
    return (widget['input_kind'] != 'UI_INPUT_NONE' and
            widget['write_point'] == 'UI_POINT_NONE' and not local_numeric_input(widget) and widget['input_kind'] != 'UI_INPUT_LOCK_PASSWORD')


def excluded_screen_uuids(profile):
    """Screens decided out of the product runtime. Source .wcfg files stay."""
    found = []
    for decision in profile.get('scope_decisions', []):
        if not decision.get('decision') or not decision.get('authority'):
            raise ValueError('Scope decision requires reason and authority')
        screens = decision.get('screen_uuids', [])
        if not isinstance(screens, list):
            raise ValueError('screen_uuids must be a list')
        for ident in screens:
            if not isinstance(ident, str) or not ident or ident in found:
                raise ValueError('Invalid or duplicate excluded screen: ' + str(ident))
            found.append(ident)
    return found


def filter_model(model, excluded):
    excluded = set(excluded)
    screens = [screen for screen in model.get('screens', []) if screen.get('uuid') not in excluded]
    filtered = dict(model)
    filtered['screens'] = screens
    filtered['screen_count'] = len(screens)
    return filtered


def apply_screen_filter(path, profile):
    with open(path, encoding='utf-8') as stream:
        model = json.load(stream)
    filtered = filter_model(model, excluded_screen_uuids(profile))
    with open(path, 'w', encoding='utf-8') as stream:
        json.dump(filtered, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    return filtered


def assert_excluded_sources(root, profile):
    project = os.path.join(root, profile['paths']['project'])
    missing = []
    for ident in excluded_screen_uuids(profile):
        found = False
        for dirpath, _, files in os.walk(os.path.join(project, 'HMI')):
            if ident + '.wcfg' in files:
                found = True
                break
        if not found:
            missing.append(ident)
    if missing:
        raise ValueError('Excluded screen missing from source project: ' + ', '.join(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=ROOT)
    parser.add_argument('--profile')
    parser.add_argument('--path', choices=PATH_KEYS)
    parser.add_argument('--filter-model', help='Drop product-excluded screens from a model JSON file')
    args = parser.parse_args()
    profile = load(args.root, args.profile)
    if args.filter_model:
        filtered = apply_screen_filter(args.filter_model, profile)
        print('Product model has {0} screens'.format(filtered['screen_count']))
        return
    if not args.path:
        parser.error('--path is required unless --filter-model is set')
    print(profile['paths'][args.path])


if __name__ == '__main__':
    main()
