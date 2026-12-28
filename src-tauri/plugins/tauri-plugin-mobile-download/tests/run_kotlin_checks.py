#!/usr/bin/env python3
"""Explicit opt-in remote execution of only SDK-independent Kotlin tests.

Uploads the named public repository source/tests to JetBrains' Kotlin playground.
No credentials, Android sources, media URLs or native runtime are submitted.
This is not an Android/Gradle build. Default mode prints toolchain instructions;
remote mode needs --remote. The script never installs a toolchain.
"""
import argparse
import json
from pathlib import Path
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'android/src/main/java/com/bruno/ytomp3/download'
TEST = ROOT / 'android/src/test/java/com/bruno/ytomp3/download'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', action='store_true')
    args = parser.parse_args()
    if not args.remote:
        parser.error('Use the Gradle testDebugUnitTest task with an existing toolchain, or explicitly opt into --remote')
    files = []
    for name, path in [('RuntimeUpdateGate.kt', MAIN / 'RuntimeUpdateGate.kt'),
                       ('RuntimeUpdateTest.kt', TEST / 'RuntimeUpdateTest.kt')]:
        files.append({'name': name, 'text': path.read_text() if path.exists() else '// Not implemented yet'})
    # Playground forbids JUnit's reflective discovery; invoke the same @Test methods
    # directly. Assertions remain real JUnit assertions; a thrown assertion fails run.
    import re
    methods = re.findall(r'@Test\s+fun\s+(\w+)\s*\(', (TEST / 'RuntimeUpdateTest.kt').read_text())
    if not methods:
        raise RuntimeError('No focused Kotlin test methods discovered')
    calls = '\n'.join(f'    suite.{method}()' for method in methods)
    files.append({'name': 'Main.kt', 'text': '''
import com.bruno.ytomp3.download.RuntimeUpdateTest
fun main() {
    val suite = RuntimeUpdateTest()
''' + calls + f'\n    println("OK ({len(methods)} tests)")\n}}\n'})
    body = json.dumps({'args': '', 'files': files}).encode()
    request = urllib.request.Request('https://api.kotlinlang.org/api/2.2.21/compiler/run',
        data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=180) as response:
        result = json.load(response)
    print(json.dumps(result, indent=2))
    diagnostics = [e for errors in result.get('errors', {}).values() for e in errors
                   if e.get('severity') == 'ERROR']
    if result.get('exception') or diagnostics or 'FAILURES' in result.get('text', ''):
        return 1
    if 'OK (' not in result.get('text', ''):
        print('No positive JUnit completion evidence', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
