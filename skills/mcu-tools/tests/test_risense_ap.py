import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from project_test_paths import PATH_ROOT, SCRIPTS

source = PATH_ROOT / SCRIPTS / 'risense_ap.py'
spec = importlib.util.spec_from_file_location('apctl', str(source))
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)


class ProtectionTests(unittest.TestCase):
    def test_wlan0_configuration_fails_before_any_network_command(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'config.json').write_text(json.dumps({
                'interface': 'wlan0', 'address_cidr': '192.168.10.1/24'}))
            with mock.patch.object(ap, 'CONF', directory), mock.patch.object(ap, 'command') as run:
                with self.assertRaisesRegex(RuntimeError, 'dedicated wlan1'):
                    ap.start()
                run.assert_not_called()

    def test_existing_lan_subnet_is_rejected(self):
        routes = 'Iface Destination Gateway Flags RefCnt Use Metric Mask\n'
        routes += 'wlan0 000AA8C0 00000000 0001 0 0 0 00FFFFFF\n'
        self.assertEqual(ap.route_conflicts('192.168.10.1/24', routes),
                         ['wlan0:192.168.10.0/24'])

    def test_default_route_and_ap_route_do_not_block_separate_ap(self):
        routes = 'Iface Destination Gateway Flags RefCnt Use Metric Mask\n'
        routes += 'wlan0 00000000 0158A8C0 0003 0 0 0 00000000\n'
        routes += 'wlan0 0058A8C0 00000000 0001 0 0 0 00FFFFFF\n'
        routes += 'wlan1 000AA8C0 00000000 0001 0 0 0 00FFFFFF\n'
        self.assertEqual(ap.route_conflicts('192.168.10.1/24', routes), [])

    def test_other_usb_adapter_is_not_owned(self):
        paths = {'/sys/class/net/wlan1/device/driver/module': '/sys/module/8821cu',
                 '/sys/class/net/wlan1/device': '/usb/1-1.2/1-1.2:1.0'}
        with mock.patch.object(ap, 'adapter_paths', return_value=['/usb/1-1.3']), \
                mock.patch.object(ap.os.path, 'realpath', side_effect=lambda p: paths[p]):
            self.assertFalse(ap.own_interface())

    def test_reused_pid_of_wifi_client_is_not_owned(self):
        args = b'/sbin/wpa_supplicant\0/etc/risense-ap/hostapd.conf\0'
        with mock.patch.object(ap, 'read', return_value='320'), \
                mock.patch.object(ap, 'pid_identity', return_value='500'), \
                mock.patch('builtins.open', mock.mock_open(read_data=args)):
            self.assertIsNone(ap.process('hostapd'))

    def test_stop_without_owned_state_does_not_touch_network(self):
        with mock.patch.object(ap, 'settings', return_value={'address_cidr': '192.168.10.1/24'}), \
                mock.patch.object(ap, 'load', return_value={}), \
                mock.patch.object(ap, 'process', return_value=None), \
                mock.patch.object(ap, 'save'), mock.patch.object(ap, 'command') as run, \
                mock.patch.object(ap.os, 'kill') as kill:
            self.assertTrue(ap.stop()['stopped'])
            run.assert_not_called()
            kill.assert_not_called()


unittest.main()
