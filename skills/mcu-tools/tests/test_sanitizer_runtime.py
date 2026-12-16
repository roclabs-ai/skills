#!/usr/bin/env python3
"""Negative fixtures prove the selected sanitizer actually detects errors at runtime."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

MEMORY_ERROR = '''#include <stdlib.h>
int main(int argc, char **argv) {
    (void)argv;
    int *values = malloc(2 * sizeof(*values));
    values[argc + 2] = 7;
    int result = values[argc + 2];
    free(values);
    return result;
}
'''
UNDEFINED_ERROR = '''#include <limits.h>
int main(void) { volatile int value = INT_MAX; return value + 1; }
'''
THREAD_ERROR = '''#include <pthread.h>
#include <stdio.h>
static volatile int counter;
static void *update(void *unused) {
    (void)unused;
    for (int i = 0; i < 10000; ++i) ++counter;
    return NULL;
}
int main(void) {
    pthread_t a, b;
    if (pthread_create(&a, NULL, update, NULL)) return 2;
    if (pthread_create(&b, NULL, update, NULL)) return 2;
    pthread_join(a, NULL); pthread_join(b, NULL);
    printf("%d\\n", counter);
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['address', 'thread'])
    args = parser.parse_args()
    flags = ['-O1', '-g', '-fno-omit-frame-pointer', '-fno-sanitize-recover=all',
             '-fsanitize=' + ('address,undefined' if args.mode == 'address' else 'thread')]
    fixtures = [('memory', MEMORY_ERROR, 'AddressSanitizer'),
                ('undefined', UNDEFINED_ERROR, 'runtime error: signed integer overflow')]
    if args.mode == 'thread':
        fixtures = [('thread', THREAD_ERROR, 'ThreadSanitizer: data race')]
    with tempfile.TemporaryDirectory(prefix='wash-sanitizer-runtime-') as temporary:
        root = Path(temporary)
        for name, source, expected in fixtures:
            path = root / (name + '.c')
            binary = root / name
            path.write_text(source)
            subprocess.check_call(shlex.split(os.environ.get('HOST_CC', 'cc')) +
                                  flags + [str(path), '-o', str(binary), '-lpthread'])
            result = subprocess.run([str(binary)], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=30)
            output = result.stdout.decode('utf-8', errors='replace')
            assert result.returncode != 0 and expected in output, output
            print('ok: {} fixture rejected with {}'.format(name, expected))


if __name__ == '__main__':
    main()
