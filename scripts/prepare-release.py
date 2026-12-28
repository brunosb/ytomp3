"""Stage exact, validated native CI artifacts for one versioned GitHub release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


def only_file(root: Path, pattern: str) -> Path:
    matches = sorted(path for path in root.rglob(pattern) if path.is_file())
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one {pattern} in {root}, found {len(matches)}')
    return matches[0]


def prepare(android: Path, windows: Path, output: Path, version: str, commit: str) -> dict:
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version):
        raise ValueError('Invalid stable release version')
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    apk = only_file(android, '*.apk')
    exe = only_file(windows, '*.exe')
    expected_exe = f'YToMP3_{version}_x64-setup.exe'
    if exe.name != expected_exe:
        raise ValueError(f'Windows installer version mismatch: expected {expected_exe}, got {exe.name}')
    output.mkdir(parents=True, exist_ok=False)
    names = {'YToMP3-Android-arm64-debug.apk': apk, expected_exe: exe}
    checksums = {}
    for name, source in sorted(names.items()):
        target = output / name
        shutil.copyfile(source, target)
        with target.open('rb') as stream:
            checksums[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    manifest = {
        'version': version,
        'source_commit': commit,
        'android': {'abi': 'arm64-v8a', 'minimum_api': 26, 'variant': 'debug', 'device_tested': False},
        'sha256': checksums,
    }
    (output / 'build-info.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf8')
    (output / 'SHA256SUMS.txt').write_text(''.join(f'{value}  {name}\n' for name, value in checksums.items()), encoding='utf8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['android', 'windows', 'output']:
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.android, args.windows, args.output, args.version, args.commit), indent=2))
