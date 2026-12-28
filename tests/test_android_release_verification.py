"""SDK API boundary mocks and binary fixtures, NOT native signature proof/deliverables."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from test_apk_signing_certificates import (FINGERPRINT, OTHER_CERT, V2, V3, V31,
                                          apk_bytes, scheme_value, signer)

ROOT = Path(__file__).resolve().parents[1]

SIGNATURE = f'''Verifies
Verified using v2 scheme (APK Signature Scheme v2): true
Number of signers: 1
Signer #1 certificate SHA-256 digest: {FINGERPRINT}
'''

def sdk_proof(**changes):
    return {**dict(verified=True, signer_count=1, certificate_sha256=[FINGERPRINT],
                   schemes={'v2': True, 'v3': False, 'v3.1': False}), **changes}


BADGING = """package: name='com.bruno.ytomp3' versionCode='1003' versionName='0.1.3' platformBuildVersionName='16'
sdkVersion:'26'
application: label='YToMP3' icon='res/icon.png'
native-code: 'arm64-v8a'
"""


class AndroidReleaseVerificationTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('verify_android_release', ROOT / 'scripts/verify-android-release.py')
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.apks = self.root / 'apk'
        self.apks.mkdir()
        self.apk = self.apks / 'app-arm64-release.apk'
        self.apk.write_bytes(apk_bytes())
        self.pin = self.root / 'certificate.json'
        self.pin.write_text(json.dumps({'certificate_sha256': FINGERPRINT, 'alias': 'ytomp3', 'store_type': 'PKCS12'}))
        self.output = self.root / 'verified'
        self.commit = 'a' * 40
        # Explicit SDK API boundary mock: no local Java or native signature claim.
        self.api_patch = patch.object(self.module, 'inspect_signature_api',
                                      return_value=(sdk_proof(), 0, 0, None))
        self.api = self.api_patch.start()
        self.addCleanup(self.api_patch.stop)

    def binary(self):
        return self.module.certificates.extract_certificates(self.apk)

    def test_requires_structured_verified_single_pinned_modern_sdk_proof(self):
        binary = self.binary()
        self.assertEqual(self.module.verify_signature(sdk_proof(), FINGERPRINT, binary), FINGERPRINT)
        bad_proofs = [None, {}, SIGNATURE, sdk_proof(verified=False), sdk_proof(verified=1),
                      sdk_proof(signer_count=0, certificate_sha256=[]),
                      sdk_proof(signer_count=2, certificate_sha256=[FINGERPRINT] * 2),
                      sdk_proof(signer_count=True), sdk_proof(certificate_sha256=['cd' * 32]),
                      sdk_proof(certificate_sha256=[FINGERPRINT, 'cd' * 32]),
                      sdk_proof(schemes={'v2': False, 'v3': False, 'v3.1': False}),
                      sdk_proof(schemes={'v2': False, 'v3': True, 'v3.1': False}),
                      sdk_proof(schemes={'v2': True, 'v3': False, 'v3.1': False, 'v3.2': True}),
                      sdk_proof(schemes={'v2': 1, 'v3': False, 'v3.1': False}),
                      sdk_proof(extra=True)]
        for proof in bad_proofs:
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                self.module.verify_signature(proof, FINGERPRINT, binary)
        with self.assertRaises(ValueError):
            self.module.verify_signature(sdk_proof(), 'cd' * 32, binary)

    def test_extra_unknown_human_proof_does_not_veto_valid_sdk_api_and_binary(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        display = SIGNATURE + 'Verified using future extra scheme (unknown display): true\n'
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
             patch.object(self.module.subprocess, 'run', side_effect=[
                 subprocess.CompletedProcess([], 0, display, ''),
                 subprocess.CompletedProcess([], 0, BADGING, '')]):
            self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                       'com.bruno.ytomp3', '0.1.3', 1003)
        self.api.assert_called_once_with(self.apk, self.root)
        self.assertTrue(self.output.exists())

    def test_all_v2_v3_v31_sdk_groups_must_have_same_pinned_leaf(self):
        pairs = [(V2, scheme_value()), (V3, scheme_value(V3, [signer(V3, sdk=(28, 32))])),
                 (V31, scheme_value(V31, [signer(V31, sdk=(33, 2147483647))]))]
        self.apk.write_bytes(apk_bytes(pairs))
        output = sdk_proof(schemes={'v2': True, 'v3': True, 'v3.1': True})
        self.assertEqual(self.module.verify_signature(output, FINGERPRINT, self.binary()), FINGERPRINT)
        self.apk.write_bytes(apk_bytes(pairs[:2] + [(V31, scheme_value(V31, [signer(V31, OTHER_CERT, (33, 2147483647))]))]))
        with self.assertRaisesRegex(ValueError, 'pinned release identity'):
            self.module.verify_signature(output, FINGERPRINT, self.binary())
        incomplete = self.binary()
        incomplete['complete'] = False
        with self.assertRaises(ValueError):
            self.module.verify_signature(output, FINGERPRINT, incomplete)

    def test_java_helper_contract_uses_official_sdk_and_public_fields_only(self):
        source = (ROOT / 'scripts/AndroidReleaseVerifier.java').read_text()
        for required in ['import com.android.apksig.ApkVerifier;',
                         'new ApkVerifier.Builder(new File(args[0])).build().verify()',
                         '.isVerified()', '.getSignerCertificates()', '.getEncoded()',
                         '.isVerifiedUsingV2Scheme()', '.isVerifiedUsingV3Scheme()',
                         '.isVerifiedUsingV31Scheme()', 'MessageDigest.getInstance("SHA-256")']:
            self.assertIn(required, source)
        for forbidden in ['printStackTrace', 'getSubject', 'getenv', 'Runtime.getRuntime',
                          'ProcessBuilder', 'System.err', 'URLClassLoader']:
            self.assertNotIn(forbidden, source)
        self.assertLessEqual(len(source.splitlines()), 65)

    def test_sdk_api_json_rejects_malformed_duplicate_unbounded_or_unknown_fields(self):
        valid = json.dumps(sdk_proof())
        self.assertEqual(self.module.parse_signature_api(valid), sdk_proof())
        for text in ['', 'null', '[]', valid + ' trailing',
                     valid.replace('"verified": true', '"verified": true, "verified": true'),
                     json.dumps(sdk_proof(extra=True)), ' ' * 8193 + valid,
                     json.dumps(sdk_proof(schemes={'v3.2': True})), '[' * 2000 + ']' * 2000]:
            with self.subTest(text=text[:100]), self.assertRaises(ValueError):
                self.module.parse_signature_api(text)

    def test_sdk_api_subprocess_boundary_mock_is_isolated_and_fail_closed(self):
        self.api_patch.stop()
        jar = self.root / 'tools/lib/apksigner.jar'
        jar.parent.mkdir(parents=True)
        jar.touch()
        java_home = self.root / 'jdk'
        observed = []
        def process(command, **kwargs):
            observed.append(command)
            directory = Path(command[command.index('-d') + 1]) if '-d' in command else Path(command[2].split(os.pathsep)[0])
            self.assertEqual(directory.parent, self.root)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            return subprocess.CompletedProcess(command, 0, '' if '-d' in command else json.dumps(sdk_proof()), '')
        with patch.dict(os.environ, {'JAVA_HOME': str(java_home), 'RUNNER_TEMP': str(self.root)}), \
             patch.object(self.module.subprocess, 'run', side_effect=process):
            proof, compile_code, code, error = self.module.inspect_signature_api(self.apk, self.root / 'tools')
        self.assertIsNone(error)
        self.assertEqual((compile_code, code, proof), (0, 0, sdk_proof()))
        self.assertEqual(observed[0][0], str(java_home / 'bin/javac'))
        self.assertEqual(observed[1][0], str(java_home / 'bin/java'))
        self.assertIn('-proc:none', observed[0])
        self.assertEqual(observed[0][observed[0].index('-cp') + 1], str(jar))
        classpath = observed[1][2].split(os.pathsep)
        self.assertEqual(classpath[1:], [str(jar)])
        self.assertEqual(observed[1][3:], ['AndroidReleaseVerifier', str(self.apk)])
        self.assertFalse(Path(classpath[0]).exists())
        for outputs in [
                [subprocess.CalledProcessError(1, ['javac'], output='SECRET')],
                [subprocess.CompletedProcess([], 0, '', ''), subprocess.CalledProcessError(1, ['java'], output=json.dumps(sdk_proof(verified=False)))],
                [subprocess.CompletedProcess([], 0, '', ''), subprocess.CompletedProcess([], 0, 'bad JSON SECRET', '')],
                [subprocess.CompletedProcess([], 0, '', ''), subprocess.TimeoutExpired(['java'], 60)],
                [FileNotFoundError('SECRET')]]:
            with self.subTest(outputs=outputs), \
                 patch.dict(os.environ, {'JAVA_HOME': str(java_home), 'RUNNER_TEMP': str(self.root)}), \
                 patch.object(self.module.subprocess, 'run', side_effect=outputs):
                proof, _, _, error = self.module.inspect_signature_api(self.apk, self.root / 'tools')
                self.assertIsInstance(error, ValueError)
                self.assertNotIn('SECRET', str(error))
                if len(outputs) == 2 and isinstance(outputs[1], subprocess.CalledProcessError):
                    self.assertFalse(proof['verified'])

    def test_api_failure_or_unverified_json_never_falls_back_to_cli_proof(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        diagnostics = self.root / 'diagnostics.json'
        for api_result in [(None, 1, None, ValueError('compile failed')),
                           (None, 0, 0, ValueError('bad JSON')),
                           (sdk_proof(verified=False), 0, 1, ValueError('verification failed')),
                           (sdk_proof(), 0, 1, None),
                           (sdk_proof(signer_count=0, certificate_sha256=[]), 0, 0, None),
                           (sdk_proof(signer_count=2, certificate_sha256=[FINGERPRINT, 'cd' * 32]), 0, 0, None),
                           (sdk_proof(schemes={'v2': False, 'v3': True, 'v3.1': False}), 0, 0, None)]:
            self.api.return_value = api_result
            with self.subTest(api_result=api_result), \
                 patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
                 patch.object(self.module.subprocess, 'run', side_effect=[
                     subprocess.CompletedProcess([], 0, SIGNATURE, ''),
                     subprocess.CompletedProcess([], 0, BADGING, '')]):
                with self.assertRaises(ValueError):
                    self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                               'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
                report = json.loads(diagnostics.read_text())
                self.assertEqual(report['sdk_api']['result'], api_result[0])
                self.assertTrue(report['binary_certificates']['complete'])
                self.assertFalse(self.output.exists())

    def test_manifest_requires_release_identity_version_and_non_debuggable_application(self):
        result = self.module.verify_manifest(BADGING, 'com.bruno.ytomp3', '0.1.3', 1003)
        self.assertFalse(result['debuggable'])
        self.assertEqual(result['version_code'], 1003)
        for bad in [BADGING + 'application-debuggable\n', BADGING + 'application-testOnly\n',
                    BADGING.replace("versionCode='1003'", "versionCode='1002'"),
                    BADGING.replace("versionName='0.1.3'", "versionName='0.1.2'"),
                    BADGING.replace('com.bruno.ytomp3', 'different.app'),
                    BADGING.replace('application: ', 'not-application: '), '',
                    BADGING.replace("sdkVersion:'26'", "sdkVersion:'25'"),
                    BADGING.replace("'arm64-v8a'", "'x86_64'")]:
            with self.subTest(output=bad):
                with self.assertRaises(ValueError):
                    self.module.verify_manifest(bad, 'com.bruno.ytomp3', '0.1.3', 1003)

    def test_public_pin_is_strict_and_pkcs12_only(self):
        self.assertEqual(self.module.read_certificate(self.pin)['certificate_sha256'], FINGERPRINT)
        for field, value in [('certificate_sha256', 'abcd'), ('certificate_sha256', ' ' + FINGERPRINT),
                             ('store_type', 'JKS'), ('alias', '')]:
            pin = {'certificate_sha256': FINGERPRINT, 'alias': 'ytomp3', 'store_type': 'PKCS12', field: value}
            self.pin.write_text(json.dumps(pin))
            with self.assertRaises(ValueError):
                self.module.read_certificate(self.pin)

    def test_only_verified_bytes_are_staged_with_matching_receipt(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest, 'architecture': 'arm64-v8a'}), \
             patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, SIGNATURE, ''),
                                                                    subprocess.CompletedProcess([], 0, BADGING, '')]) as run:
            result = self.module.verify_release(self.apks, self.pin, self.root / 'build-tools', self.output, self.commit,
                                                'com.bruno.ytomp3', '0.1.3', 1003)
        self.assertEqual(result['sha256'], digest)
        self.assertEqual(result['source_commit'], self.commit)
        self.assertEqual(result['variant'], 'release')
        self.assertTrue(result['signature_verified'])
        self.assertEqual((self.output / 'YToMP3-Android-arm64.apk').read_bytes(), self.apk.read_bytes())
        self.assertEqual(json.loads((self.output / 'android-verification.json').read_text()), result)
        self.assertEqual(run.call_args_list[0].args[0], [str(self.root / 'build-tools/apksigner'), 'verify', '--verbose', '--print-certs', str(self.apk)])
        self.assertEqual(run.call_args_list[1].args[0], [str(self.root / 'build-tools/aapt'), 'dump', 'badging', str(self.apk)])
        for call in run.call_args_list:
            self.assertTrue(call.kwargs['check'])

    def test_release_uses_binary_identity_when_sdk_prints_no_fingerprint_labels(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        signature = '\n'.join(line for line in SIGNATURE.splitlines() if not line.startswith('Signer')) + '\n'
        diagnostics = self.root / 'diagnostic.json'
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
             patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, signature, ''),
                                                                    subprocess.CompletedProcess([], 0, BADGING, '')]):
            result = self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                                'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
        report = json.loads(diagnostics.read_text())
        self.assertEqual(report['apksigner']['certificate_sha256'], [])
        self.assertEqual(result['certificate_sha256'], FINGERPRINT)
        self.assertEqual(result['certificate_source'], 'APK-Signing-Block/leaf-DER/SHA-256')
        self.assertEqual(result['signing_certificates'], report['binary_certificates']['certificates'])

    def test_failed_certificate_or_manifest_gate_never_creates_upload_output(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        cases = [(SIGNATURE, BADGING, sdk_proof(verified=False)),
                 (SIGNATURE, BADGING + 'application-debuggable\n', sdk_proof()),
                 (SIGNATURE, BADGING.replace("versionCode='1003'", "versionCode='1002'"), sdk_proof())]
        for signature, badging, proof in cases:
            self.api.return_value = (proof, 0, 0, None)
            with self.subTest(signature=signature, badging=badging):
                with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
                     patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, signature, ''),
                                                                            subprocess.CompletedProcess([], 0, badging, '')]):
                    with self.assertRaises(ValueError):
                        self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                                    'com.bruno.ytomp3', '0.1.3', 1003)
                self.assertFalse(self.output.exists())

    def test_pin_failure_retains_bounded_public_sdk_diagnostics_but_no_release_output(self):
        diagnostics = self.root / 'diagnostics/public-verification.json'
        unknown = f'Signer (future-label) certificate SHA-256 digest: {FINGERPRINT}\n'
        signature = SIGNATURE.replace(FINGERPRINT, 'cd' * 32)
        signature += 'Signer #1 certificate DN: NEVER-PRINT-THIS-PASSWORD\n' + unknown * 100
        signature += 'environment=NEVER-PRINT-THIS-PASSWORD\n'
        signature += f'Signer #{"9" * 20000} certificate SHA-256 digest: {FINGERPRINT}\n'
        self.apk.write_bytes(apk_bytes([(V2, scheme_value(signers=[signer(certificate=OTHER_CERT)]))]))
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
             patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, signature, ''),
                                                                    subprocess.CompletedProcess([], 0, BADGING, '')]) as run:
            with self.assertRaisesRegex(ValueError, 'pinned release identity'):
                self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                           'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
        report_text = diagnostics.read_text()
        report = json.loads(report_text)
        self.assertEqual(report['classification'], 'PUBLIC-DIAGNOSTIC-NOT-RELEASE-APPROVAL')
        self.assertEqual(report['expected_certificate_sha256'], FINGERPRINT)
        self.assertEqual(report['apksigner']['certificate_sha256'][0], 'cd' * 32)
        self.assertIn('Signer #1', report['apksigner']['signer_labels'])
        self.assertEqual(report['apksigner']['unrecognized_certificate_labels'], 101)
        self.assertEqual(report['apksigner']['returncode'], 0)
        self.assertEqual(report['sdk_api']['result'], sdk_proof())
        self.assertEqual(report['sdk_api']['compile_returncode'], 0)
        self.assertEqual(report['sdk_api']['returncode'], 0)
        self.assertEqual(report['binary_certificates']['source'], 'APK-Signing-Block/leaf-DER/SHA-256')
        self.assertTrue(report['binary_certificates']['complete'])
        self.assertEqual(report['binary_certificates']['certificates'][0]['certificate_sha256'], hashlib.sha256(OTHER_CERT).hexdigest())
        self.assertEqual(report['aapt']['package_id'], 'com.bruno.ytomp3')
        self.assertFalse(report['aapt']['debuggable'])
        self.assertLess(len(report_text), 16384)
        self.assertNotIn('NEVER-PRINT', report_text)
        self.assertNotIn('certificate DN', report_text)
        self.assertFalse(self.output.exists())
        self.assertEqual(run.call_count, 2)  # Manifest is inspected even on a pin mismatch.
        self.assertTrue(all(call.kwargs['timeout'] == 60 for call in run.call_args_list))

    def test_binary_parse_failure_and_native_failure_keep_diagnostics_without_approval(self):
        diagnostics = self.root / 'diagnostics.json'
        for malformed, native_error in [(True, None), (False, ValueError('native-gate-failed')),
                                        (False, zipfile.BadZipFile('invalid-native-zip'))]:
            native_failure = native_error is not None
            with self.subTest(malformed=malformed, native_failure=native_failure):
                diagnostics.unlink(missing_ok=True)
                self.apk.write_bytes(apk_bytes([(V2, scheme_value()), (V2, scheme_value())]) if malformed else apk_bytes())
                digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
                with patch.object(self.module, 'inspect_apk', side_effect=native_error,
                                  return_value={'sha256': digest}), \
                     patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, SIGNATURE, ''),
                                                                            subprocess.CompletedProcess([], 0, BADGING, '')]):
                    with self.assertRaises(type(native_error) if native_failure else ValueError):
                        self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                                   'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
                report = json.loads(diagnostics.read_text())
                self.assertEqual(report['binary_certificates']['complete'], not malformed)
                self.assertEqual(report['binary_certificates']['certificates'][0]['certificate_sha256'], FINGERPRINT)
                self.assertEqual(report['native_packaging_passed'], not native_failure)
                self.assertFalse(self.output.exists())

    def test_sdk_mutation_cannot_approve_different_apk_bytes(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        diagnostics = self.root / 'diagnostics.json'
        calls = 0
        def sdk(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.apk.write_bytes(apk_bytes(comment=b'changed-during-native-inspection'))
            return subprocess.CompletedProcess([], 0, SIGNATURE if calls == 1 else BADGING, '')
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
             patch.object(self.module.subprocess, 'run', side_effect=sdk):
            with self.assertRaisesRegex(ValueError, 'bytes changed'):
                self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                           'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
        self.assertFalse(json.loads(diagnostics.read_text())['same_apk_bytes'])
        self.assertFalse(self.output.exists())

    def test_copy_corruption_or_source_mutation_removes_partial_staging_and_never_writes_receipt(self):
        original = self.apk.read_bytes()
        for mutate_source in [False, True]:
            with self.subTest(mutate_source=mutate_source):
                self.apk.write_bytes(original)
                digest = hashlib.sha256(original).hexdigest()
                def corrupt_copy(source, target):
                    target.write_bytes(original if mutate_source else b'corrupt-copy')
                    if mutate_source:
                        source.write_bytes(apk_bytes(comment=b'mutated-during-copy'))
                with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
                     patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, SIGNATURE, ''),
                                                                            subprocess.CompletedProcess([], 0, BADGING, '')]), \
                     patch.object(self.module.shutil, 'copyfile', side_effect=corrupt_copy):
                    with self.assertRaisesRegex(ValueError, 'bytes changed'):
                        self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                                   'com.bruno.ytomp3', '0.1.3', 1003)
                self.assertFalse(self.output.exists())

    def test_semver_version_code_is_monotonic_for_future_signed_updates(self):
        self.assertEqual(self.module.version_code('0.1.3'), 1003)
        self.assertGreater(self.module.version_code('0.1.3'), self.module.version_code('0.1.2'))
        self.assertGreater(self.module.version_code('0.2.0'), self.module.version_code('0.1.999'))
        self.assertGreater(self.module.version_code('1.0.0'), self.module.version_code('0.999.999'))
        for version in ['0.0.0', '0.01.3', '1.1000.0', '0.1.1000', '2101.0.0', '1.0.0-beta.1']:
            with self.assertRaises(ValueError):
                self.module.version_code(version)

    def test_build_tools_selection_is_numeric_and_requires_both_real_sdk_tools(self):
        sdk = self.root / 'sdk'
        tools = sdk / 'build-tools'
        tools.mkdir(parents=True)
        for version in ['9.0.0', '37.0.0', '38.0.0', '39.0.0-rc1']:
            directory = tools / version
            directory.mkdir()
            (directory / 'apksigner').touch()
            (directory / 'lib').mkdir()
            (directory / 'lib/apksigner.jar').touch()
            if version != '38.0.0':
                (directory / 'aapt').touch()
        self.assertEqual(self.module.latest_build_tools(sdk), tools / '37.0.0')
        for version in ['9.0.0', '37.0.0']:
            (tools / version / 'aapt').unlink()
        with self.assertRaises(ValueError):
            self.module.latest_build_tools(sdk)

    def test_signature_tool_failure_never_creates_upload_output(self):
        with patch.object(self.module, 'inspect_apk', return_value={'sha256': 'a' * 64}), \
             patch.object(self.module.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['apksigner'])):
            with self.assertRaises(subprocess.CalledProcessError):
                self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                            'com.bruno.ytomp3', '0.1.3', 1003)
        self.assertFalse(self.output.exists())

    def test_sdk_failures_still_record_public_diagnostics_and_never_stage_release(self):
        failures = [subprocess.CalledProcessError(1, ['apksigner'], output=SIGNATURE,
                                                 stderr='NEVER-PRINT-THIS-PASSWORD'),
                    subprocess.TimeoutExpired(['apksigner'], 60, output=b'NEVER-PRINT-THIS-PASSWORD'),
                    FileNotFoundError('NEVER-PRINT-THIS-PASSWORD')]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                diagnostics = self.root / 'diagnostics/public-verification.json'
                with patch.object(self.module, 'inspect_apk', return_value={'sha256': 'a' * 64}), \
                     patch.object(self.module.subprocess, 'run', side_effect=[failure, subprocess.CompletedProcess([], 0, BADGING, '')]):
                    with self.assertRaises(type(failure)):
                        self.module.verify_release(self.apks, self.pin, self.root, self.output, self.commit,
                                                   'com.bruno.ytomp3', '0.1.3', 1003, diagnostics=diagnostics)
                text = diagnostics.read_text()
                report = json.loads(text)
                self.assertIn(report['apksigner']['returncode'], [1, None])
                self.assertEqual(report['aapt']['returncode'], 0)
                self.assertNotIn('NEVER-PRINT', text)
                self.assertFalse(self.output.exists())

    def test_debug_unsigned_ambiguous_or_missing_apks_never_reach_verification(self):
        for name in ['app-debug.apk', 'app-release-unsigned.apk', 'app.apk']:
            self.apk.rename(self.apks / name)
            with self.assertRaises(ValueError):
                self.module.only_release_apk(self.apks)
            (self.apks / name).rename(self.apk)
        (self.apks / 'second-release.apk').write_bytes(b'fixture')
        with self.assertRaises(ValueError):
            self.module.only_release_apk(self.apks)
        self.apk.unlink()
        (self.apks / 'second-release.apk').unlink()
        with self.assertRaises(ValueError):
            self.module.only_release_apk(self.apks)


if __name__ == '__main__':
    unittest.main()
