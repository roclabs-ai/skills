#!/usr/bin/env python3
"""Negative fixtures prove the quality gates fail rather than merely run."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from simulator_test_support import (simulator_environment, run, read_report, validate_page,
                                    validate_ppm, require_text, require_control, require_dark_pixel)
from project_test_paths import PATH_ROOT as ROOT, SCRIPTS
import check_generated as generated

def rejected(call):
    try: call()
    except AssertionError: return
    raise AssertionError('negative fixture unexpectedly passed')

def links(source, target):
    target.mkdir(parents=True,exist_ok=True)
    for item in source.iterdir():
        if item.is_dir(): links(item,target/item.name)
        else: (target/item.name).symlink_to(item.resolve())

def replace(path, data):
    path.unlink();path.write_bytes(data)

def generator_fixtures():
    observed=[ROOT/p for p in generated.OUTPUTS]+list((ROOT/'config').glob('*.csv'))
    before={p:hashlib.sha256(p.read_bytes()).digest() for p in observed}
    with tempfile.TemporaryDirectory(prefix='wash-gate-fixture-') as directory:
        root=Path(directory)
        (root/SCRIPTS).parent.parent.mkdir(parents=True,exist_ok=True)
        (root/SCRIPTS).parent.symlink_to((ROOT/SCRIPTS).parent,target_is_directory=True)
        (root/'Makefile').symlink_to(ROOT/'Makefile')
        for name in ('src','outputs','config',generated.PROJECT): links(ROOT/name,root/name)
        def check(code, drift=True):
            p=subprocess.run([sys.executable,str(ROOT/SCRIPTS/'check_generated.py'),'--root',str(root)],
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
            assert p.returncode==code,(p.stdout,p.stderr)
            if code and drift: assert b'Generated drift:' in p.stderr,p.stderr
        check(0)
        path=root/'src/ui/generated_screens.c';original=path.read_bytes();replace(path,original+b'\n/* stale */\n');check(1);replace(path,original)
        path=root/'src/protocol/modbus_points.h';original=path.read_bytes();replace(path,original.replace(b'\n',b'\r\n'));check(1);replace(path,original)
        path=root/generated.MODEL;original=path.read_bytes();model=json.loads(original);model['screens'][0]['name']+=' fixture';replace(path,json.dumps(model,ensure_ascii=False).encode());check(1);replace(path,original)
        model=json.loads(original);path=root/generated.PROJECT/model['screens'][0]['source_file'];original=path.read_bytes()
        tree=ET.fromstring(original);node=tree.find('{http://schemas.flexem.com/fs/model/1}Width');assert node is not None;node.text='1023'
        replace(path,ET.tostring(tree,encoding='utf-8'));check(1);replace(path,original)
        excluded=root/generated.PROJECT/'HMI/Frame/Basic/c3be9c44-6a33-4701-8ef7-2714e960484e.wcfg'
        original=excluded.read_bytes()
        tree=ET.fromstring(original);node=tree.find('{http://schemas.flexem.com/fs/model/1}Width');assert node is not None;node.text='1023'
        replace(excluded,ET.tostring(tree,encoding='utf-8'));check(0);replace(excluded,original)
        check(0)
        missing=root/'config/modbus-map.csv';missing.unlink();check(1,False)
        assert not missing.exists(), 'check recreated a missing controlled input'
    assert before=={p:hashlib.sha256(p.read_bytes()).digest() for p in observed},'verification changed repository inputs'
    print('ok: stale C/model/source detected; original files unchanged')

def ui_fixtures():
    try: run([sys.executable,'-c','import time; time.sleep(2)'],timeout=0.05)
    except subprocess.TimeoutExpired: pass
    else: raise AssertionError('hung process was not rejected')
    model=json.loads((ROOT/generated.MODEL).read_text());home=next(s for s in model['screens'] if s['name']=='主界面')
    with tempfile.TemporaryDirectory(prefix='wash-ui-gates-') as directory:
        path=Path(directory)/'home.ppm';env=simulator_environment({'WASH_DATABASE_FILE':'/must/not/open.db','WASH_LOCAL_STATE_FILE':'/must/not/read.csv','WASH_UNKNOWN':'bad','PATH':os.environ['PATH']})
        assert env['WASH_DATABASE_FILE']==':memory:' and 'WASH_UNKNOWN' not in env
        def render(extra=None):
            run([str(ROOT/'build/wash-panel-simulator-mock'),'--no-touch','--language','en','--screen','Home','--screenshot',str(path),'--screenshot-delay-ms','150']+(extra or []),env=env,cwd=str(ROOT),check=True)
            return read_report(str(path)+'.json')
        report=render();validate_page(report,home['uuid'],'en');pixels=validate_ppm(str(path));require_dark_pixel(pixels,512,380);rejected(lambda:require_dark_pixel(bytes([255])*len(pixels),512,380));require_text(report,'Start');require_control(report,'8')
        bad=copy.deepcopy(report);bad['page_uuid']='wrong';rejected(lambda:validate_page(bad,home['uuid'],'en'))
        bad=copy.deepcopy(report);bad['access_prompt']=True;rejected(lambda:validate_page(bad,home['uuid'],'en'))
        bad=copy.deepcopy(report);bad['labels']=[];rejected(lambda:require_text(bad,'Start'))
        bad=copy.deepcopy(report)
        for c in bad['controls']:
            if c['component']=='8': c['rect']=[-1,0,10,20]
        rejected(lambda:require_control(bad,'8'))
        path.write_bytes(b'P6\n1024 600\n255\n');rejected(lambda:validate_ppm(str(path)))
        database=Path(directory)/'broken.db';database.write_bytes(b'corrupt database')
        env['WASH_DATABASE_FILE']=str(database);broken=render();rejected(lambda:validate_page(broken,home['uuid'],'en'))
        assert database.read_bytes()==b'corrupt database'
        env=simulator_environment();protected=render(['--screen','Parameter Settings','--access-level','0'])
        assert protected['access_prompt'];rejected(lambda:validate_page(protected,home['uuid'],'en'))
    print('ok: wrong page, access prompt, real storage error, missing text, bounds and truncated images rejected; environment isolated')

if __name__=='__main__':
    generator_fixtures();ui_fixtures()
