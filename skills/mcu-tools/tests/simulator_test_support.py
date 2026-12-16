"""Isolated simulator environment, bounded processes and reusable QA assertions."""
import json
import os
import shutil
import subprocess
import tempfile

from project_test_paths import ROOT

def simulator_environment(source=None):
    source = os.environ if source is None else source
    env = dict((k,v) for k,v in source.items() if not k.startswith('WASH_'))
    env.update(SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy', SDL_RENDER_DRIVER='software',
               WASH_DATABASE_FILE=':memory:', WASH_LOCAL_STATE_FILE='',
               WASH_ALARM_HISTORY_FILE='', WASH_PASSWORD_HASH_FILE='')
    return env

def preserve(directory):
    root=os.path.join(ROOT,'build','qa-failures');os.makedirs(root,exist_ok=True)
    target=tempfile.mkdtemp(prefix='case-',dir=root)
    shutil.copytree(directory,os.path.join(target,'artifacts'))
    print('Failure artifacts: '+target)
    return target

def run(args, **kwargs):
    """Always capture a per-screenshot log; preserve it before callers clean up."""
    kwargs.setdefault('timeout',20)
    kwargs.setdefault('stdout',subprocess.PIPE);kwargs.setdefault('stderr',subprocess.PIPE)
    kwargs.setdefault('universal_newlines',True)
    screenshot = args[args.index('--screenshot')+1] if '--screenshot' in args else None
    if screenshot:
        log_path=screenshot+'.log'
    else:
        log_root=os.path.join(ROOT,'build','qa-logs');os.makedirs(log_root,exist_ok=True)
        fd,log_path=tempfile.mkstemp(prefix='process-',suffix='.log',dir=log_root);os.close(fd)
    if screenshot and '--report-ui-json' not in args:
        args=list(args)+['--report-ui-json',screenshot+'.json']
    try:
        result=subprocess.run(args,**kwargs)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        with open(log_path,'w') as f: f.write(str(error)+'\n'+str(error.stdout)+'\n'+str(error.stderr))
        if screenshot: preserve(os.path.dirname(screenshot))
        else: print('Failure log: '+log_path)
        raise
    with open(log_path,'w') as f: f.write((result.stdout or '')+'\n'+(result.stderr or ''))
    return result

def check_call(args, **kwargs):
    kwargs['check']=True
    return run(args,**kwargs).returncode

def read_report(path):
    with open(path,encoding='utf-8') as f: return json.load(f)

def validate_page(report, uuid, language, popup=False):
    assert report.get('version')==1, 'missing/unsupported UI report'
    assert report.get('storage_ready') is True, 'storage initialization failed'
    assert report.get('access_prompt') is False, 'permission prompt obscures target'
    assert report.get('language')==language, 'wrong language'
    key='popup_uuid' if popup else 'page_uuid'
    assert report.get(key)==uuid, 'wrong displayed target: '+str(report)
    if not popup: assert not report.get('popup_uuid'), 'unexpected popup'

def validate_ppm(path):
    with open(path,'rb') as f:
        assert f.readline()==b'P6\n', 'wrong image format'
        assert f.readline()==b'1024 600\n', 'wrong image dimensions'
        assert f.readline()==b'255\n', 'wrong image depth'
        pixels=f.read()
    assert len(pixels)==1024*600*3, 'truncated or oversized screenshot'
    return pixels

def inside(rect, bounds):
    x1,y1,x2,y2=rect;a,b,c,d=bounds
    return a<=x1<=x2<=c and b<=y1<=y2<=d

def require_text(report, text, bounds=(0,0,1023,599), check_parent=False):
    labels=[label for label in report['labels'] if text in label['text']]
    assert labels, 'missing visible text: '+text
    assert any(inside(label['rect'],bounds) for label in labels), 'text outside bounds: '+text
    if check_parent: assert any(inside(label['parent_rect'],bounds) for label in labels), 'text control outside bounds: '+text

def require_control(report, component, bounds=(0,0,1023,599)):
    controls=[c for c in report['controls'] if c['component']==str(component)]
    assert controls, 'missing visible control: '+str(component)
    assert all(inside(c['rect'],bounds) for c in controls), 'control outside bounds: '+str(component)
    return controls

def check_output(args, **kwargs):
    kwargs['check']=True
    return run(args,**kwargs).stdout.encode('utf-8')

def require_dark_pixel(pixels, x, y, max_total=180, max_blue=100):
    offset=(y*1024+x)*3
    pixel=pixels[offset:offset+3]
    assert len(pixel)==3 and sum(pixel)<=max_total and pixel[2]<=max_blue, 'unexpected display region color'
