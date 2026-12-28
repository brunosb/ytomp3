"""Stage exact, validated native CI artifacts for one versioned GitHub release."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('android_release', ROOT / 'scripts/verify-android-release.py')
assert spec is not None and spec.loader is not None
android_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android_release)
PREVIOUS_RELEASES = 'https://github.com/brunosb/ytomp3/releases'
WINDOWS_RECEIPT = 'windows-build.json'


def only_file(root: Path, pattern: str) -> Path:
    matches = sorted(path for path in root.rglob(pattern) if path.is_file())
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one {pattern} in {root}, found {len(matches)}')
    return matches[0]


def windows_identity(windows: Path, version: str, commit: str, run_id: str | None) -> tuple[Path, dict]:
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version):
        raise ValueError('Invalid stable release version')
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    if not isinstance(run_id, str) or not re.fullmatch(r'[1-9][0-9]*', run_id):
        raise ValueError('Windows build requires the exact CI run ID')
    exe = only_file(windows, '*.exe')
    expected_exe = f'YToMP3_{version}_x64-setup.exe'
    if exe.name != expected_exe:
        raise ValueError(f'Windows installer version mismatch: expected {expected_exe}, got {exe.name}')
    with exe.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    return exe, dict(version=version, source_commit=commit, run_id=run_id,
                     filename=expected_exe, sha256=checksum)


def record_windows(windows: Path, version: str, commit: str, run_id: str | None) -> dict:
    _, receipt = windows_identity(windows, version, commit, run_id)
    with (windows / WINDOWS_RECEIPT).open('x', encoding='utf8') as stream:
        stream.write(json.dumps(receipt, indent=2) + '\n')
    return receipt


def prepare(android: Path | None, windows: Path | None, output: Path, version: str, commit: str,
            certificate: Path = android_release.PUBLIC_PIN, targets: str = 'both', run_id: str | None = None) -> dict:
    if targets not in ('both', 'android', 'windows'):
        raise ValueError('Expected release targets: both, android or windows')
    use_android, use_windows = targets != 'windows', targets != 'android'
    if use_windows and windows is None:
        raise ValueError('Selected targets require a Windows artifact directory')
    if not use_windows and windows is not None:
        raise ValueError('Android-only release must not receive Windows artifacts')
    if use_android and android is None:
        raise ValueError('Selected targets require an Android artifact directory')
    if not use_android and android is not None:
        raise ValueError('Windows-only release must not receive Android artifacts')
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version):
        raise ValueError('Invalid stable release version')
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    names = {}
    expected = {}
    windows_expected = {}
    apk = exe = None
    apk_hash = ''
    if use_windows:
        assert windows is not None
        exe, windows_expected = windows_identity(windows, version, commit, run_id)
        windows_receipt = json.loads(only_file(windows, WINDOWS_RECEIPT).read_text(encoding='utf8'))
        for field, value in windows_expected.items():
            if (not isinstance(windows_receipt, dict) or windows_receipt.get(field) != value
                    or type(windows_receipt[field]) is not type(value)):
                raise ValueError(f'Windows build receipt mismatch: {field}')
        names[exe.name] = exe
    if use_android:
        assert android is not None
        apk = only_file(android, '*.apk')
        names[android_release.APK_NAME] = apk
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
        if use_android:
            assert apk is not None
            if checksums[android_release.APK_NAME] != apk_hash:
                raise ValueError('Staged Android APK SHA-256 hash differs from the verified bytes')
            with apk.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != apk_hash:
                    raise ValueError('Source Android APK SHA-256 hash changed while staging verified bytes')
        if use_windows:
            assert exe is not None
            if checksums[exe.name] != windows_expected['sha256']:
                raise ValueError('Staged Windows EXE SHA-256 hash differs from the built bytes')
            with exe.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != windows_expected['sha256']:
                    raise ValueError('Source Windows EXE SHA-256 hash changed while staging built bytes')
        platforms = (['android'] if use_android else []) + (['windows'] if use_windows else [])
        manifest = {
            'version': version,
            'source_commit': commit,
            'platforms': platforms,
            'deferred_platforms': [platform for platform in ['android', 'windows'] if platform not in platforms],
            'previous_releases': PREVIOUS_RELEASES,
            'windows': {'status': 'included'} if use_windows else
                       {'status': 'deferred', 'included': False, 'tested': False},
            'android': {key: value for key, value in dict(expected, device_tested=False).items() if key != 'source_commit'}
                       if use_android else {'status': 'deferred', 'included': False, 'tested': False},
            'windows_build': windows_expected if use_windows else None,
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
    parser.add_argument('--android', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--record-windows', action='store_true')
    parser.add_argument('--run-id', default=os.environ.get('GITHUB_RUN_ID'))
    parser.add_argument('--windows', type=Path)
    parser.add_argument('--targets', choices=['both', 'android', 'windows'], default='both')
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--certificate', type=Path, default=android_release.PUBLIC_PIN)
    args = parser.parse_args()
    if args.record_windows:
        if args.windows is None or args.android is not None or args.output is not None:
            parser.error('--record-windows requires --windows only, without --android/--output')
        result = record_windows(args.windows, args.version, args.commit, args.run_id)
    else:
        if args.output is None:
            parser.error('--output is required for release staging')
        result = prepare(args.android, args.windows, args.output, args.version, args.commit,
                         certificate=args.certificate, targets=args.targets, run_id=args.run_id)
    print(json.dumps(result, indent=2))
