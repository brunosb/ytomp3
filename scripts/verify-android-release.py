"""Gate release uploads on native packaging, pinned APK signature and manifest identity."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_PIN = ROOT / 'src-tauri/android-signing-certificate.json'
APK_NAME = 'YToMP3-Android-arm64.apk'
RECEIPT_NAME = 'android-verification.json'

spec = importlib.util.spec_from_file_location('verify_apk', ROOT / 'scripts/verify-apk.py')
assert spec is not None and spec.loader is not None
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)
inspect_apk = packaging.inspect_apk


def read_certificate(path: Path) -> dict:
    pin = json.loads(path.read_text(encoding='utf8'))
    if not isinstance(pin, dict) or not re.fullmatch(r'[a-fA-F0-9]{64}', str(pin.get('certificate_sha256', ''))):
        raise ValueError('Invalid public signing certificate SHA-256')
    if pin.get('store_type') != 'PKCS12' or not isinstance(pin.get('alias'), str) or not pin['alias'].strip():
        raise ValueError('Expected a public PKCS12 signing identity with an alias')
    return {'certificate_sha256': pin['certificate_sha256'].lower(), 'alias': pin['alias'], 'store_type': 'PKCS12'}


def only_release_apk(root: Path) -> Path:
    apks = sorted(path for path in root.rglob('*.apk') if path.is_file())
    if len(apks) != 1:
        raise ValueError(f'Expected exactly one release APK, found {len(apks)}')
    apk = apks[0]
    if not apk.name.endswith('-release.apk') or 'debug' in apk.name.lower() or 'unsigned' in apk.name.lower():
        raise ValueError('Expected a signed release APK filename, never debug or unsigned')
    return apk


def verify_signature(output: str, expected: str) -> str:
    certificates = re.findall(r'^Signer #[0-9]+ certificate SHA-256 digest: ([a-fA-F0-9]{64})\s*$', output, re.MULTILINE)
    if len(certificates) != 1 or certificates[0].lower() != expected:
        raise ValueError('APK signing certificate does not match the pinned release identity')
    if not re.search(r'^Number of signers: 1\s*$', output, re.MULTILINE):
        raise ValueError('APK must have exactly one release signer')
    if not re.search(r'^Verified using v[23](?:\.1)? scheme [^\n]*: true\s*$', output, re.MULTILINE):
        raise ValueError('APK requires a verified v2 or v3 signature')
    return certificates[0].lower()


def verify_manifest(output: str, package_id: str, version: str, version_code: int) -> dict:
    identity = re.search(r"^package: name='([^']+)' versionCode='([0-9]+)' versionName='([^']+)'", output, re.MULTILINE)
    if identity is None or identity.groups() != (package_id, str(version_code), version):
        raise ValueError('APK package/versionCode/versionName does not match this release')
    if not re.search(r'^application: ', output, re.MULTILINE):
        raise ValueError('APK application manifest was not inspected')
    if re.search(r'^application-(?:debuggable|testOnly)\b', output, re.MULTILINE):
        raise ValueError('APK manifest is debuggable or test-only, not release')
    if not re.search(r"^sdkVersion:'26'\s*$", output, re.MULTILINE):
        raise ValueError('APK minimum API must be 26')
    if not re.search(r"^native-code: 'arm64-v8a'\s*$", output, re.MULTILINE):
        raise ValueError('APK must contain only the requested ARM64 ABI')
    return {'package_id': package_id, 'version_name': version, 'version_code': version_code,
            'minimum_api': 26, 'debuggable': False}


def version_code(version: str) -> int:
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version):
        raise ValueError('Expected a stable semantic version')
    major, minor, patch = map(int, version.split('.'))
    code = major * 1_000_000 + minor * 1_000 + patch
    if minor >= 1000 or patch >= 1000 or not 1 <= code <= 2_100_000_000:
        raise ValueError('Version cannot be represented unambiguously as an Android versionCode')
    return code


def verify_release(apks: Path, certificate: Path, build_tools: Path, output: Path, commit: str,
                   package_id: str, version: str, code: int) -> dict:
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    pin = read_certificate(certificate)
    apk = only_release_apk(apks)
    native = inspect_apk(apk)
    signature = subprocess.run([str(build_tools / 'apksigner'), 'verify', '--verbose', '--print-certs', str(apk)],
                               check=True, capture_output=True, text=True).stdout
    verify_signature(signature, pin['certificate_sha256'])
    manifest = subprocess.run([str(build_tools / 'aapt'), 'dump', 'badging', str(apk)],
                              check=True, capture_output=True, text=True).stdout
    identity = verify_manifest(manifest, package_id, version, code)
    evidence = dict(pin, **identity, source_commit=commit, variant='release', abi='arm64-v8a',
                    signature_verified=True, sha256=native['sha256'])
    output.mkdir(parents=True, exist_ok=False)
    target = output / APK_NAME
    shutil.copyfile(apk, target)
    with target.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != evidence['sha256']:
            raise ValueError('APK bytes changed after verification')
    (output / RECEIPT_NAME).write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf8')
    return evidence


def latest_build_tools(sdk: Path) -> Path:
    candidates = [path for path in (sdk / 'build-tools').iterdir()
                  if re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', path.name)
                  and (path / 'apksigner').is_file() and (path / 'aapt').is_file()]
    if not candidates:
        raise ValueError('No complete stable Android build-tools installation found')
    return max(candidates, key=lambda path: tuple(map(int, path.name.split('.'))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--certificate', type=Path, default=PUBLIC_PIN)
    parser.add_argument('--build-tools', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    config = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_text(encoding='utf8'))
    tools = args.build_tools or latest_build_tools(Path(os.environ['ANDROID_HOME']))
    evidence = verify_release(args.path, args.certificate, tools, args.output, args.commit,
                              config['identifier'], config['version'], version_code(config['version']))
    # Public evidence only; no keystore or secret is read here.
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
