"""Stage exact, validated native CI artifacts for one versioned GitHub release."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('android_release', ROOT / 'scripts/verify-android-release.py')
assert spec is not None and spec.loader is not None
android_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android_release)


def only_file(root: Path, pattern: str) -> Path:
    matches = sorted(path for path in root.rglob(pattern) if path.is_file())
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one {pattern} in {root}, found {len(matches)}')
    return matches[0]


def prepare(android: Path, windows: Path | None, output: Path, version: str, commit: str,
            certificate: Path = android_release.PUBLIC_PIN, targets: str = 'both') -> dict:
    if targets not in ('both', 'android'):
        raise ValueError('Expected release targets: both or android')
    if targets == 'both' and windows is None:
        raise ValueError('Both targets require a Windows artifact directory')
    if targets == 'android' and windows is not None:
        raise ValueError('Android-only release must not receive Windows artifacts')
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version):
        raise ValueError('Invalid stable release version')
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    apk = only_file(android, '*.apk')
    names = {android_release.APK_NAME: apk}
    if targets == 'both':
        assert windows is not None
        exe = only_file(windows, '*.exe')
        expected_exe = f'YToMP3_{version}_x64-setup.exe'
        if exe.name != expected_exe:
            raise ValueError(f'Windows installer version mismatch: expected {expected_exe}, got {exe.name}')
        names[expected_exe] = exe
    if apk.name != android_release.APK_NAME:
        raise ValueError('Expected the verified release APK filename')
    pin = android_release.read_certificate(certificate)
    receipt = json.loads(only_file(android, android_release.RECEIPT_NAME).read_text(encoding='utf8'))
    package_id = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_text(encoding='utf8'))['identifier']
    expected = dict(pin, source_commit=commit, variant='release', abi='arm64-v8a', minimum_api=26,
                    debuggable=False, signature_verified=True, package_id=package_id,
                    version_name=version, version_code=android_release.version_code(version))
    for field, value in expected.items():
        if not isinstance(receipt, dict) or receipt.get(field) != value or type(receipt[field]) is not type(value):
            raise ValueError(f'Android release verification mismatch: {field}')
    with apk.open('rb') as stream:
        apk_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    if receipt.get('sha256') != apk_hash:
        raise ValueError('Android APK SHA-256 hash differs from the verified bytes')
    output.mkdir(parents=True, exist_ok=False)

    try:
        checksums = {}
        for name, source in sorted(names.items()):
            target = output / name
            shutil.copyfile(source, target)
            with target.open('rb') as stream:
                checksums[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
        if checksums[android_release.APK_NAME] != apk_hash:
            raise ValueError('Staged Android APK SHA-256 hash differs from the verified bytes')
        with apk.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != apk_hash:
                raise ValueError('Source Android APK SHA-256 hash changed while staging verified bytes')
        manifest = {
            'version': version,
            'source_commit': commit,
            'platforms': ['android', 'windows'] if targets == 'both' else ['android'],
            'windows': {'status': 'included'} if targets == 'both' else
                       {'status': 'deferred', 'included': False, 'tested': False},
            'android': {key: value for key, value in dict(expected, device_tested=False).items() if key != 'source_commit'},
            'sha256': checksums,
        }
        (output / 'build-info.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf8')
        (output / 'SHA256SUMS.txt').write_text(''.join(f'{value}  {name}\n' for name, value in checksums.items()), encoding='utf8')
        return manifest
    except BaseException:
        shutil.rmtree(output)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['android', 'output']:
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--windows', type=Path)
    parser.add_argument('--targets', choices=['both', 'android'], default='both')
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--certificate', type=Path, default=android_release.PUBLIC_PIN)
    args = parser.parse_args()
    print(json.dumps(prepare(args.android, args.windows, args.output, args.version, args.commit,
                             certificate=args.certificate, targets=args.targets), indent=2))
