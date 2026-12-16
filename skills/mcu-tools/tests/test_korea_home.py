#!/usr/bin/env python3
"""Render the Korean O2-262 home in both requested languages, without a device."""
from __future__ import print_function
import os
import tempfile
from project_test_paths import ROOT
from simulator_test_support import inside, read_report, run, simulator_environment, validate_page, validate_ppm

BINARY = os.path.join(ROOT, 'build', 'wash-panel-simulator-mock')
HOME_UUID = 'c5c9a9e2-f453-4568-b611-242d6f281ba4'
EXPECTED = {
    'zh': ('模式1', '模式2', '模式3', '模式4', '启动', '取消', '暂停', '复位',
           '洗车量清零', '报警复位', '手动', '手动画面', '自动画面', '报警画面',
           '参数画面', 'I/O画面', '机器编号', '洗车量', '暂无数据'),
    'en': ('Mode 1', 'Mode 2', 'Mode 3', 'Mode 4', 'Start', 'Cancel', 'Pause', 'Reset',
           'Clear count', 'Reset alarm', 'Manual', 'Automatic', 'Alarms', 'Settings',
           'I/O', 'Machine No.', 'Wash count', 'No data'),
}


def main():
    with tempfile.TemporaryDirectory(prefix='korea-home-check-') as directory:
        for language, expected in EXPECTED.items():
            screenshot = os.path.join(directory, language + '.ppm')
            env = simulator_environment()
            env['WASH_OPERATION_LOG_FILE'] = os.path.join(directory, language + '.log')
            run([BINARY, '--no-modbus', '--no-touch', '--language', language,
                 '--screen', 'home', '--screenshot', screenshot,
                 '--screenshot-delay-ms', '500'], cwd=ROOT, env=env, check=True)
            report = read_report(screenshot + '.json')
            validate_page(report, HOME_UUID, language)
            pixels = validate_ppm(screenshot)
            assert len(set(pixels[::193])) > 16, 'background did not render'
            labels = report['labels']
            for text in expected:
                matches = [item for item in labels if item['text'] == text]
                assert matches, 'missing %s label %r' % (language, text)
                assert any(inside(item['rect'], item['parent_rect']) for item in matches), \
                    'label outside its control: %r' % text
            assert sum(item['text'] == '0' for item in labels) == 2, 'initial count and machine number must be zero'
            assert sum(item['text'] == '—' for item in labels) == 1, 'machine state is still unknown'
            assert not any(item['text'] in ('车型选择', 'Top brush up') for item in labels), \
                'other machine home content appeared'
            print('%s Korean home: 1024x600, labels, initial readings and artwork passed' % language)
        env = simulator_environment()
        env['WASH_OPERATION_LOG_FILE'] = os.path.join(directory, 'unsupported.log')
        result = run([BINARY, '--no-modbus', '--no-touch', '--language', 'es'],
                     cwd=ROOT, env=env, check=False)
        assert result.returncode != 0 and 'Unknown language' in result.stderr, \
            'Korean project must accept only Chinese and English'
        print('unsupported languages are rejected')


if __name__ == '__main__':
    main()
