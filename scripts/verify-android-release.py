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


# AOSP ApkSignerTool prints SDK-qualified labels for V3.1/V3 groups (649-677),
# or one legacy numbered label. Repeated certificates do not authorize key rotation.
SIGNER_LABEL = r'(?:Signer #([1-9][0-9]*)|Signer \(minSdkVersion=([0-9]{1,10})(?: \(dev release=true\))?, maxSdkVersion=([0-9]{1,10})\))'
CERTIFICATE_LINE = re.compile(SIGNER_LABEL + r' certificate SHA-256 digest: ([a-fA-F0-9]{64})')


def verify_signature(output: str, expected: str) -> str:
    lines = [line for line in output.splitlines() if line.startswith('Signer') and 'certificate SHA-256 digest:' in line]
    certificates = []
    for line in lines:
        match = CERTIFICATE_LINE.fullmatch(line)
        if match is None:
            raise ValueError('APK signing certificate does not match the pinned release identity')
        certificates.append(match)
    if not certificates:
        raise ValueError('APK signing certificate does not match the pinned release identity')
    if any(match[4].lower() != expected for match in certificates):
        raise ValueError('APK signing certificate does not match the pinned release identity')
    numbered = [match for match in certificates if match[1] is not None]
    if numbered and (len(certificates) != 1 or numbered[0][1] != '1'):
        raise ValueError('APK must have exactly one release signer')
    if any(match[2] is not None and not 1 <= int(match[2]) <= int(match[3]) <= 2147483647
           for match in certificates):
        raise ValueError('Invalid APK signer SDK range')
    if re.findall(r'^Number of signers: ([0-9]+)\s*$', output, re.MULTILINE) != ['1']:
        raise ValueError('APK must have exactly one release signer')
    if not re.search(r'^Verified using v[23](?:\.1)? scheme [^\n]*: true\s*$', output, re.MULTILINE):
        raise ValueError('APK requires a verified v2 or v3 signature')
    return expected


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


def inspect_with_sdk(command: list[str]) -> tuple[str, int | None, Exception | None]:
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
        return result.stdout, result.returncode, None
    except subprocess.CalledProcessError as error:
        return error.stdout or '', error.returncode, error
    except (subprocess.TimeoutExpired, OSError) as error:
        return '', None, error


def public_diagnostics(signature: str, manifest: str, signature_code: int | None,
                       manifest_code: int | None, expected: str, commit: str, digest: str) -> dict:
    # Strictly allowlist public fields. Never retain raw stdout/stderr, DNs, paths,
    # warnings, environment or signing inputs. Lists are capped even for bad SDK output.
    hashes = []
    labels = []
    unknown = 0
    for line in signature.splitlines():
        match = re.fullmatch(r'Signer[^\r\n]* certificate SHA-256 digest: ([a-fA-F0-9]{64})', line)
        if match is None:
            continue
        if len(hashes) < 32:
            hashes.append(match[1].lower())
        recognized = CERTIFICATE_LINE.fullmatch(line) if len(line) <= 256 else None
        if recognized is None:
            unknown += 1
        elif len(labels) < 32:
            labels.append(line.split(' certificate ', 1)[0])
    identity = re.search(r"^package: name='([A-Za-z0-9_.]{1,256})' versionCode='([0-9]{1,10})' versionName='([A-Za-z0-9_.+-]{1,64})'", manifest, re.MULTILINE)
    sdk = re.search(r"^sdkVersion:'([0-9]{1,10})'$", manifest, re.MULTILINE)
    abi = re.search(r'^native-code: (.{1,256})$', manifest, re.MULTILINE)
    return {
        'classification': 'PUBLIC-DIAGNOSTIC-NOT-RELEASE-APPROVAL',
        'source_commit': commit, 'apk_sha256': digest, 'expected_certificate_sha256': expected,
        'apksigner': {
            'returncode': signature_code, 'certificate_sha256': hashes, 'signer_labels': labels,
            'unrecognized_certificate_labels': unknown,
            'signer_counts': re.findall(r'^Number of signers: ([0-9]{1,10})$', signature, re.MULTILINE)[:32],
            'verified_schemes': re.findall(r'^Verified using (v[1-4](?:\.1)?) scheme [^\r\n]{1,64}: (true|false)$', signature, re.MULTILINE)[:32],
        },
        'aapt': {
            'returncode': manifest_code, 'package_id': identity[1] if identity else None,
            'version_code': identity[2] if identity else None, 'version_name': identity[3] if identity else None,
            'minimum_api': sdk[1] if sdk else None,
            'application_inspected': bool(re.search(r'^application: ', manifest, re.MULTILINE)),
            'debuggable': bool(re.search(r'^application-debuggable\b', manifest, re.MULTILINE)),
            'test_only': bool(re.search(r'^application-testOnly\b', manifest, re.MULTILINE)),
            'native_code': re.findall(r"'([A-Za-z0-9_-]{1,32})'", abi[1]) if abi else [],
        },
    }


def verify_release(apks: Path, certificate: Path, build_tools: Path, output: Path, commit: str,
                   package_id: str, version: str, code: int, *, diagnostics: Path | None = None) -> dict:
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Expected exact source commit SHA')
    pin = read_certificate(certificate)
    apk = only_release_apk(apks)
    native = inspect_apk(apk)
    signature, signature_code, signature_error = inspect_with_sdk(
        [str(build_tools / 'apksigner'), 'verify', '--verbose', '--print-certs', str(apk)])
    # Gather manifest evidence before enforcing the signature gate, without approving
    # or copying the APK. A pin mismatch must not hide the effective manifest.
    manifest, manifest_code, manifest_error = inspect_with_sdk(
        [str(build_tools / 'aapt'), 'dump', 'badging', str(apk)])
    if diagnostics is not None:
        report = public_diagnostics(signature, manifest, signature_code, manifest_code,
                                    pin['certificate_sha256'], commit, native['sha256'])
        diagnostics.parent.mkdir(parents=True, exist_ok=True)
        diagnostics.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    if signature_error is not None:
        raise signature_error
    verify_signature(signature, pin['certificate_sha256'])
    if manifest_error is not None:
        raise manifest_error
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
    parser.add_argument('--diagnostics', type=Path, help='Public SDK inspection JSON; never a release approval')
    args = parser.parse_args()
    config = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_text(encoding='utf8'))
    tools = args.build_tools or latest_build_tools(Path(os.environ['ANDROID_HOME']))
    evidence = verify_release(args.path, args.certificate, tools, args.output, args.commit,
                              config['identifier'], config['version'], version_code(config['version']),
                              diagnostics=args.diagnostics)
    # Public evidence only; no keystore or secret is read here.
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
