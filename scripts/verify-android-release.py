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
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_PIN = ROOT / 'src-tauri/android-signing-certificate.json'
APK_NAME = 'YToMP3-Android-arm64.apk'
RECEIPT_NAME = 'android-verification.json'

spec = importlib.util.spec_from_file_location('verify_apk', ROOT / 'scripts/verify-apk.py')
assert spec is not None and spec.loader is not None
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)
inspect_apk = packaging.inspect_apk

spec = importlib.util.spec_from_file_location('apk_signing_certificates', ROOT / 'scripts/apk-signing-certificates.py')
assert spec is not None and spec.loader is not None
certificates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(certificates)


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


# These human-friendly labels are diagnostic-only, never signing authority.
SIGNER_LABEL = r'(?:Signer #([1-9][0-9]*)|Signer \(minSdkVersion=([0-9]{1,10})(?: \(dev release=true\))?, maxSdkVersion=([0-9]{1,10})\))'
CERTIFICATE_LINE = re.compile(SIGNER_LABEL + r' certificate SHA-256 digest: ([a-fA-F0-9]{64})')


def parse_signature_api(output: str) -> dict:
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate SDK API JSON field')
            result[key] = value
        return result

    if not isinstance(output, str) or len(output) > 8192:
        raise ValueError('Invalid bounded SDK API JSON')
    proof = json.loads(output, object_pairs_hook=unique_object)
    if not isinstance(proof, dict) or set(proof) != {'verified', 'signer_count', 'certificate_sha256', 'schemes'}:
        raise ValueError('Invalid SDK API proof fields')
    hashes, schemes = proof['certificate_sha256'], proof['schemes']
    if (type(proof['verified']) is not bool or type(proof['signer_count']) is not int
            or not 0 <= proof['signer_count'] <= 32 or not isinstance(hashes, list)
            or len(hashes) != proof['signer_count']
            or any(not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value) for value in hashes)
            or not isinstance(schemes, dict) or set(schemes) != {'v2', 'v3', 'v3.1'}
            or any(type(value) is not bool for value in schemes.values())):
        raise ValueError('Invalid SDK API proof types or schemes')
    return proof


def inspect_signature_api(apk: Path, build_tools: Path) -> tuple[dict | None, int | None, int | None, Exception | None]:
    compile_code = api_code = None
    proof = None
    try:
        jar = (build_tools / 'lib/apksigner.jar').resolve(strict=True)
        home = os.environ.get('JAVA_HOME')
        compiler = str(Path(home) / 'bin/javac') if home else shutil.which('javac', path=os.defpath)
        if not compiler:
            raise ValueError('JDK compiler required')
        java = Path(compiler).resolve().parent / 'java'
        temporary = os.environ.get('RUNNER_TEMP') or os.environ.get('TMPDIR')
        if not temporary:
            raise ValueError('Runner temporary directory required')
        with tempfile.TemporaryDirectory(prefix='android-release-verifier-', dir=temporary) as directory:
            os.chmod(directory, 0o700)
            _, compile_code, error = inspect_with_sdk([
                compiler, '-proc:none', '-implicit:none', '-sourcepath', directory,
                '-cp', str(jar), '-d', directory, str(ROOT / 'scripts/AndroidReleaseVerifier.java')])
            if error is not None or compile_code != 0:
                raise ValueError('SDK API helper compilation failed')
            output, api_code, error = inspect_with_sdk([
                str(java), '-cp', os.pathsep.join((directory, str(jar))),
                'AndroidReleaseVerifier', str(apk)])
            # Even a nonzero SDK result may contain bounded public evidence.
            proof = parse_signature_api(output)
            if error is not None or api_code != 0:
                raise ValueError('SDK API verification process failed')
        return proof, compile_code, api_code, None
    except (ValueError, OSError) as error:
        return proof, compile_code, api_code, ValueError('Native SDK API proof unavailable')


def verify_signature(proof: dict, expected: str, binary: dict) -> str:
    # Revalidate even at the Python boundary. Human CLI text is never authority.
    proof = parse_signature_api(json.dumps(proof))
    if proof['verified'] is not True:
        raise ValueError('Native SDK API did not verify the APK')
    if proof['signer_count'] != 1:
        raise ValueError('APK must have exactly one release signer')
    if proof['certificate_sha256'] != [expected]:
        raise ValueError('APK signing certificate does not match the pinned release identity')
    modern = {scheme for scheme, verified in proof['schemes'].items() if verified}
    if not modern:
        raise ValueError('APK requires a verified v2 or v3 signature')
    leaves = binary.get('certificates', [])
    if binary.get('complete') is not True or binary.get('source') != certificates.SOURCE or not 1 <= len(leaves) <= certificates.MAX_SIGNERS:
        raise ValueError('Incomplete binary APK certificate evidence')
    if any(leaf['certificate_sha256'] != expected for leaf in leaves):
        raise ValueError('APK signing certificate does not match the pinned release identity')
    if modern != {leaf['scheme'] for leaf in leaves}:
        raise ValueError('Native verified schemes do not match binary APK signing schemes')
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
                       manifest_code: int | None, expected: str, commit: str, digest: str,
                       binary: dict) -> dict:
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
        'binary_certificates': binary,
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
    with apk.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    native_error = None
    try:
        native = inspect_apk(apk)
        if native['sha256'] != digest:
            raise ValueError('APK bytes changed during native packaging inspection')
    except (ValueError, OSError, zipfile.BadZipFile) as error:
        native_error = error
    signature, signature_code, signature_error = inspect_with_sdk(
        [str(build_tools / 'apksigner'), 'verify', '--verbose', '--print-certs', str(apk)])
    # Gather manifest evidence before enforcing the signature gate, without approving
    # or copying the APK. A pin mismatch must not hide the effective manifest.
    manifest, manifest_code, manifest_error = inspect_with_sdk(
        [str(build_tools / 'aapt'), 'dump', 'badging', str(apk)])
    api, compile_code, api_code, api_error = inspect_signature_api(apk, build_tools)
    binary_error = None
    try:
        binary = certificates.extract_certificates(apk)
    except certificates.CertificateParseError as error:
        binary, binary_error = error.evidence, error
    except OSError as error:
        binary = {'source': certificates.SOURCE, 'complete': False,
                  'certificates': [], 'error': 'apk-read-failed', 'apk_sha256': None,
                  'classification': 'EXTRACT-ONLY-NOT-SIGNATURE-VERIFICATION'}
        binary_error = error
    if diagnostics is not None:
        report = public_diagnostics(signature, manifest, signature_code, manifest_code,
                                    pin['certificate_sha256'], commit, digest, binary)
        report['sdk_api'] = {'compile_returncode': compile_code, 'returncode': api_code, 'result': api}
        report['native_packaging_passed'] = native_error is None
        report['same_apk_bytes'] = binary['apk_sha256'] == digest
        diagnostics.parent.mkdir(parents=True, exist_ok=True)
        diagnostics.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    if signature_error is not None:
        raise signature_error
    if signature_code != 0:
        raise ValueError('Native apksigner did not exit successfully')
    if binary_error is not None:
        raise binary_error
    if binary['apk_sha256'] != digest:
        raise ValueError('APK bytes changed after native signature verification')
    if native_error is not None:
        raise native_error
    if api_error is not None:
        raise api_error
    if compile_code != 0 or api_code != 0:
        raise ValueError('Native SDK API helper did not exit successfully')
    verify_signature(api, pin['certificate_sha256'], binary)
    if manifest_error is not None:
        raise manifest_error
    if manifest_code != 0:
        raise ValueError('Native aapt did not exit successfully')
    identity = verify_manifest(manifest, package_id, version, code)
    evidence = dict(pin, **identity, source_commit=commit, variant='release', abi='arm64-v8a',
                    signature_verified=True, sha256=digest, certificate_source=certificates.SOURCE,
                    signing_certificates=binary['certificates'])
    with apk.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('APK bytes changed before staging')
    output.mkdir(parents=True, exist_ok=False)
    target = output / APK_NAME
    try:
        shutil.copyfile(apk, target)
        for path in (apk, target):
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != evidence['sha256']:
                    raise ValueError('APK bytes changed after verification or during copy')
        (output / RECEIPT_NAME).write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf8')
    except (OSError, ValueError):
        # mkdir above established exclusive ownership; never remove a pre-existing
        # directory, and never leave a partial APK where an uploader might find it.
        shutil.rmtree(output)
        raise
    return evidence


def latest_build_tools(sdk: Path) -> Path:
    candidates = [path for path in (sdk / 'build-tools').iterdir()
                  if re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', path.name)
                  and (path / 'apksigner').is_file() and (path / 'aapt').is_file()
                  and (path / 'lib/apksigner.jar').is_file()]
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
