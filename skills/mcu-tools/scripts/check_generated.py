#!/usr/bin/env python3
"""Read-only verification of checked-in models and generated runtime C files."""
import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import product_profile

from product_profile import ROOT
# Compatibility constants for the existing isolated negative fixtures.
_DEFAULT = product_profile.load(ROOT)
PROJECT = _DEFAULT['paths']['project']
MODEL = _DEFAULT['paths']['model']
BINDINGS = _DEFAULT['paths']['bindings']
OUTPUTS = [_DEFAULT['paths'][key] for key in
           ('model', 'ui_header', 'ui_source', 'points_header', 'points_source')]

def normalized(path):
    with open(path, encoding='utf-8', newline='') as f:
        if path.endswith('.json'):
            return json.dumps(json.load(f), ensure_ascii=False, sort_keys=True, indent=2)
        return f.read()

def check(root, profile_path=None):
    profile = product_profile.load(root, profile_path)
    inputs = profile['paths']
    outputs = [inputs[key] for key in ('model', 'ui_header', 'ui_source', 'points_header', 'points_source')]
    selected_profile = profile_path or product_profile.DEFAULT_PROFILE
    if not os.path.isabs(selected_profile): selected_profile = os.path.join(root, selected_profile)
    with tempfile.TemporaryDirectory(prefix='wash-generated-') as temp:
        def run(script, args):
            p = subprocess.run([sys.executable, os.path.join(root, '.agents', 'skills', 'mcu-tools', 'scripts', script)] + args,
                               cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=120)
            if p.returncode:
                raise RuntimeError(script + ': ' + p.stdout + p.stderr)
        model = os.path.join(temp,'screens.json')
        project = os.path.join(root, inputs["project"])
        run('extract_fstudio_screens.py', [project,'--output',model,'--markdown',os.path.join(temp,'screens.md')])
        product_profile.apply_screen_filter(model, profile)
        paths = [model] + [os.path.join(temp, os.path.basename(p)) for p in outputs[1:]]
        catalog_header = os.path.join(temp, 'wash_catalog_data.h')
        catalog_source = os.path.join(temp, 'wash_catalog_data.c')
        run('generate_lvgl_screens.py', [model,project,'--profile',selected_profile,'--bindings',os.path.join(root,inputs['bindings']),
                                       '--header',paths[1],'--source',paths[2],
                                       '--catalog-header',catalog_header,'--catalog-source',catalog_source])
        # Pass copies of controlled inputs: even a generator's initialization
        # fallback must never write into the repository during verification.
        map_args=[]
        for option,relative in [('--map-csv',inputs['map_csv']),
                                ('--approvals-csv',inputs['approvals_csv']),
                                ('--write-review-points',inputs['write_review'])]:
            copied=os.path.join(temp,os.path.basename(relative))
            shutil.copyfile(os.path.join(root,relative),copied)
            map_args += [option,copied]
        run('generate_modbus_map.py', ['--profile',selected_profile]+map_args+['--header',paths[3],'--source',paths[4]])
        pairs = list(zip(outputs, paths)) + [
            ('src/business/wash_catalog_data.h', catalog_header),
            ('src/business/wash_catalog_data.c', catalog_source),
        ]
        different = False
        for relative, generated in pairs:
            actual, expected = normalized(os.path.join(root, relative)), normalized(generated)
            if actual != expected:
                different = True
                print('Generated drift: ' + relative, file=sys.stderr)
                diff = list(difflib.unified_diff(actual.splitlines(), expected.splitlines(),
                                                fromfile=relative, tofile='regenerated/'+relative))
                print('\n'.join(diff[:60]), file=sys.stderr)
                if len(diff)>60: print('... diff truncated', file=sys.stderr)
        return not different

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',default=ROOT,help='repository or isolated verification fixture')
    parser.add_argument("--profile")
    args=parser.parse_args()
    try:
        if not check(os.path.abspath(args.root), args.profile): return 1
    except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired) as error:
        print('Generated check failed: '+str(error),file=sys.stderr);return 1
    print('Generated model, UI C/H, business catalog and Modbus C/H match their inputs')
    return 0
if __name__=='__main__': sys.exit(main())
