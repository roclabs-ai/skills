#!/usr/bin/env python3
"""Manage the dedicated RTL8811CU AP on TinaLinux (Python 3.5 compatible)."""
import fcntl
import glob
import hashlib
import ipaddress
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time

ROOT = '/opt/risense-ap'
CONF = '/etc/risense-ap'
RUN = '/tmp/risense-ap'
IFACE = 'wlan1'
MODULE = '8821cu'


def read(path):
    with open(path) as stream:
        return stream.read().strip()


def load(path, default=None):
    try:
        return json.loads(read(path))
    except FileNotFoundError:
        return default


def save(state):
    target = RUN + '/state.json'
    with open(target + '.new', 'w') as stream:
        json.dump(state, stream, indent=2, sort_keys=True)
    os.replace(target + '.new', target)


def command(args):
    return subprocess.check_output(args, stderr=subprocess.STDOUT,
                                   universal_newlines=True, timeout=20)


def settings():
    config = load(CONF + '/config.json')
    if config['interface'] != IFACE or IFACE == 'wlan0':
        raise RuntimeError('Only the dedicated wlan1 AP interface is allowed')
    address = ipaddress.IPv4Interface(config['address_cidr'])
    if address.network.prefixlen != 24 or not address.ip.is_private:
        raise RuntimeError('AP must use a private /24 subnet')
    return config


def route_conflicts(cidr, routes):
    subnet = ipaddress.IPv4Interface(cidr).network
    conflicts = []
    for line in routes.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[0] == IFACE or fields[7] == '00000000':
            continue
        if not (int(fields[3], 16) & 1):
            continue
        address = socket.inet_ntoa(struct.pack('<I', int(fields[1], 16)))
        mask = socket.inet_ntoa(struct.pack('<I', int(fields[7], 16)))
        network = ipaddress.IPv4Network(address + '/' + mask, strict=False)
        if subnet.overlaps(network):
            conflicts.append(fields[0] + ':' + str(network))
    return conflicts


def adapter_paths():
    found = []
    for path in glob.glob('/sys/bus/usb/devices/*'):
        try:
            if read(path + '/idVendor') == '0bda' and read(path + '/idProduct') == 'c811':
                found.append(os.path.realpath(path))
        except (IOError, OSError):
            pass
    return found


def own_interface():
    path = '/sys/class/net/' + IFACE
    driver = os.path.basename(os.path.realpath(path + '/device/driver/module'))
    device = os.path.realpath(path + '/device')
    return driver == MODULE and any(device.startswith(p + '/') for p in adapter_paths())


def pid_identity(pid):
    try:
        # Fields after the parenthesized process name start with field 3.
        fields = read('/proc/%d/stat' % pid).rsplit(')', 1)[1].split()
        return fields[19] if fields[0] != 'Z' else None
    except (IOError, OSError, IndexError):
        return None


def process(name):
    try:
        pid = int(read(RUN + '/' + name + '.pid'))
        with open('/proc/%d/cmdline' % pid, 'rb') as stream:
            args = stream.read().split(b'\0')
        marker = (CONF + '/' + name + '.conf').encode()
        expected = any(arg == marker or arg == b'--conf-file=' + marker for arg in args)
        identity = pid_identity(pid)
        if pid > 1 and expected and identity and os.path.basename(args[0].decode()) == name:
            return {'pid': pid, 'start': identity}
    except (IOError, OSError, ValueError, IndexError):
        pass
    return None


def control(message):
    local = RUN + '/query-' + str(os.getpid())
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        sock.settimeout(2)
        if os.path.exists(local):
            os.unlink(local)
        sock.bind(local)
        sock.connect(RUN + '/hostapd/' + IFACE)
        sock.send(message.encode())
        return sock.recv(8192).decode('utf-8', 'replace')
    finally:
        sock.close()
        if os.path.exists(local):
            os.unlink(local)


def status():
    services = {name: process(name) for name in ('hostapd', 'dnsmasq')}
    try:
        ap = dict(line.split('=', 1) for line in control('STATUS').splitlines() if '=' in line)
    except (IOError, OSError):
        ap = {}
    return {'active': own_interface() and all(services.values()) and ap.get('state') == 'ENABLED',
            'interface': IFACE, 'services': services,
            'ssid': ap.get('ssid[0]'), 'stations': ap.get('num_sta[0]', '0'),
            'hostapd_state': ap.get('state', 'STOPPED')}


def preflight():
    config = settings()
    manifest = load(ROOT + '/manifest.json')
    if read('/proc/sys/kernel/osrelease') != manifest['kernel_release']:
        raise RuntimeError('Driver does not match the running kernel release')
    with open(ROOT + '/8821cu.ko', 'rb') as stream:
        if hashlib.sha256(stream.read()).hexdigest() != manifest['sha256']:
            raise RuntimeError('Driver checksum mismatch')
    conflicts = route_conflicts(config['address_cidr'], read('/proc/net/route'))
    if conflicts:
        raise RuntimeError('AP subnet conflicts with ' + ', '.join(conflicts))
    if len(adapter_paths()) != 1:
        raise RuntimeError('Expected exactly one connected RTL8811CU adapter')
    if os.path.exists('/sys/module/' + MODULE):
        if read('/sys/module/' + MODULE + '/srcversion') != manifest['srcversion']:
            raise RuntimeError('A different 8821cu driver is already loaded')
        if not own_interface():
            raise RuntimeError('Loaded driver does not own the dedicated AP interface')
    elif os.path.exists('/sys/class/net/' + IFACE):
        raise RuntimeError('wlan1 is already used by another device')
    return config


def reject_other_ap():
    for path in glob.glob('/proc/[0-9]*/cmdline'):
        try:
            with open(path, 'rb') as stream:
                args = stream.read().split(b'\0')
            if not args or os.path.basename(args[0].decode()) != 'hostapd':
                continue
            for arg in args[1:]:
                filename = arg.decode()
                if filename.startswith('/') and filename.endswith('.conf') and os.path.isfile(filename):
                    if filename != CONF + '/hostapd.conf' and 'interface=' + IFACE in read(filename).splitlines():
                        raise RuntimeError('Another hostapd owns wlan1; stop that AP first')
        except (IOError, OSError, UnicodeError):
            pass


def stop():
    config = settings()
    state = load(RUN + '/state.json', {})
    for name in ('dnsmasq', 'hostapd'):
        item = process(name)
        if not item:
            continue
        try:
            os.kill(item['pid'], signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 5
        while pid_identity(item['pid']) == item['start'] and time.monotonic() < deadline:
            time.sleep(0.1)
        if pid_identity(item['pid']) == item['start']:
            raise RuntimeError(name + ' did not stop')
    if state.get('address_added') and os.path.exists('/sys/class/net/' + IFACE):
        if not own_interface():
            raise RuntimeError('Refusing to modify a different network adapter')
        addresses = command(['ip', '-4', '-o', 'addr', 'show', 'dev', IFACE])
        if config['address_cidr'] in addresses.split():
            command(['ip', 'addr', 'del', config['address_cidr'], 'dev', IFACE])
        command(['ip', 'link', 'set', 'dev', IFACE, 'down'])
    if state.get('module_loaded_by_service') and os.path.exists('/sys/module/' + MODULE):
        command(['rmmod', MODULE])
    save({'active': False})
    return {'active': False, 'stopped': True}


def start():
    config = preflight()
    current = status()
    if current['active']:
        addresses = command(['ip', '-4', '-o', 'addr', 'show', 'dev', IFACE])
        if config['address_cidr'] not in addresses.split():
            raise RuntimeError('Running AP address differs from saved configuration')
        current['already_running'] = True
        return current
    reject_other_ap()
    if load(RUN + '/state.json', {}) or any(process(n) for n in ('hostapd', 'dnsmasq')):
        stop()
    state = {'active': False, 'module_loaded_by_service': False, 'address_added': False}
    module_was_loaded = os.path.exists('/sys/module/' + MODULE)
    save(state)
    try:
        if not module_was_loaded:
            command(['insmod', ROOT + '/8821cu.ko', 'ifname=' + IFACE,
                     'rtw_power_mgnt=0', 'rtw_enusbss=0', 'rtw_ips_mode=0'])
            state['module_loaded_by_service'] = True
            save(state)
        deadline = time.monotonic() + 10
        while not own_interface() and time.monotonic() < deadline:
            time.sleep(0.25)
        if not own_interface():
            raise RuntimeError('RTL8811CU did not create wlan1')
        command(['dnsmasq', '--test', '--conf-file=' + CONF + '/dnsmasq.conf'])
        addresses = command(['ip', '-4', '-o', 'addr', 'show', 'dev', IFACE])
        if addresses.strip():
            raise RuntimeError('Dedicated AP adapter already has an address')
        command(['ip', 'addr', 'add', config['address_cidr'], 'dev', IFACE])
        state['address_added'] = True
        save(state)
        command(['ip', 'link', 'set', 'dev', IFACE, 'up'])
        command(['hostapd', '-B', '-P', RUN + '/hostapd.pid', CONF + '/hostapd.conf'])
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if 'state=ENABLED\n' in control('STATUS'):
                    break
            except (IOError, OSError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError('hostapd did not enable the AP')
        command(['dnsmasq', '--conf-file=' + CONF + '/dnsmasq.conf'])
        result = status()
        if not result['active']:
            raise RuntimeError('AP services did not remain active')
        state['active'] = True
        save(state)
        return result
    except Exception as error:
        if not module_was_loaded and os.path.exists('/sys/module/' + MODULE):
            state['module_loaded_by_service'] = True
            save(state)
        try:
            stop()
        except Exception as cleanup_error:
            raise RuntimeError('AP start failed: %s; cleanup failed: %s' % (error, cleanup_error))
        raise


def main():
    os.umask(0o077)
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    action = sys.argv[1] if len(sys.argv) == 2 else 'status'
    if action == 'boot':
        log_path = RUN + '/service.log'
        if os.path.exists(log_path) and os.path.getsize(log_path) > 65536:
            os.replace(log_path, log_path + '.old')
        with open(log_path, 'ab', 0) as log, open(os.devnull, 'rb') as null:
            subprocess.Popen([sys.executable, __file__, 'boot-start'], stdin=null,
                             stdout=log, stderr=log, close_fds=True, start_new_session=True)
        return 0
    with open(RUN + '/control.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({'busy': True}))
            return 1
        if action == 'check':
            preflight()
            result = {'configuration_ok': True}
        elif action in ('start', 'boot-start'):
            if action == 'boot-start':
                deadline = time.monotonic() + 20
                while not adapter_paths() and time.monotonic() < deadline:
                    time.sleep(0.5)
            result = start()
        elif action == 'stop':
            result = stop()
        elif action == 'status':
            result = status()
        else:
            raise RuntimeError('Use start, stop, status, check or boot')
        print(json.dumps(result, sort_keys=True))
        return 0 if action != 'status' or result['active'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        sys.exit(1)
