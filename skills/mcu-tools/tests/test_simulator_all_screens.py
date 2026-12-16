#!/usr/bin/env python3
"""Verify actual page/popup identity and complete renders in all three languages."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from simulator_test_support import simulator_environment, run, read_report, validate_page, validate_ppm, preserve

from project_test_paths import ROOT
BINARY=os.path.join(ROOT,'build','wash-panel-simulator-mock')
import product_profile

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile')
    args=parser.parse_args()
    profile=product_profile.load(ROOT,args.profile)
    model=os.path.join(ROOT,profile['paths']['model'])
    with open(model,encoding='utf-8') as f: screens=json.load(f)['screens']
    assert {s['uuid'] for s in screens}=={s['uuid'] for s in profile['inventory']['screens']}
    assert len(screens)==profile['inventory']['baseline']['screens']
    width,height=profile['resolution']
    directory=tempfile.mkdtemp(prefix='wash-all-screens-')
    try:
        for language in profile['languages']:
            for index,screen in enumerate(screens):
                path=os.path.join(directory,'%s-%02d.ppm'%(language,index))
                popup=screen['width']<width or screen['height']<height
                navigation=['--screen','home','--popup',screen['uuid']] if popup else ['--screen',screen['uuid']]
                run([BINARY,'--no-touch','--access-level','4','--language',language]+navigation+
                    ['--screenshot',path,'--screenshot-delay-ms','250'],cwd=ROOT,env=simulator_environment(),check=True)
                validate_page(read_report(path+'.json'),screen['uuid'],language,popup)
                validate_ppm(path)
                print('ok %s %02d/%d: %s'%(language,index+1,len(screens),screen['name']))
    except BaseException:
        preserve(directory);raise
    finally:
        shutil.rmtree(directory)
    print('All %d pages x %d languages verified by displayed UUID and complete screenshot'%(len(screens),len(profile['languages'])))
    return 0
if __name__=='__main__':sys.exit(main())
