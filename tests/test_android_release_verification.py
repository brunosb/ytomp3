"""Release-gate tests with explicit SDK-output fixtures, not signed deliverables."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FINGERPRINT = 'ab' * 32
SIGNATURE = f'''Verifies
Verified using v2 scheme (APK Signature Scheme v2): true
Number of signers: 1
Signer #1 certificate SHA-256 digest: {FINGERPRINT}
'''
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
        self.apk.write_bytes(b'explicit-test-fixture-not-a-real-apk')
        self.pin = self.root / 'certificate.json'
        self.pin.write_text(json.dumps({'certificate_sha256': FINGERPRINT, 'alias': 'ytomp3', 'store_type': 'PKCS12'}))
        self.output = self.root / 'verified'
        self.commit = 'a' * 40

    def test_requires_exact_public_certificate_and_modern_signature(self):
        self.assertEqual(self.module.verify_signature(SIGNATURE, FINGERPRINT), FINGERPRINT)
        for bad in [SIGNATURE.replace(FINGERPRINT, 'cd' * 32), SIGNATURE.replace('true', 'false'),
                    SIGNATURE.replace('Number of signers: 1', 'Number of signers: 2'),
                    SIGNATURE + f'Signer #2 certificate SHA-256 digest: {FINGERPRINT}\n', '',
                    SIGNATURE.replace('Signer #1', 'Source Stamp')]:
            with self.subTest(output=bad):
                with self.assertRaises(ValueError):
                    self.module.verify_signature(bad, FINGERPRINT)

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

    def test_failed_certificate_or_manifest_gate_never_creates_upload_output(self):
        digest = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        cases = [(SIGNATURE.replace(FINGERPRINT, 'cd' * 32), BADGING),
                 (SIGNATURE, BADGING + 'application-debuggable\n'),
                 (SIGNATURE, BADGING.replace("versionCode='1003'", "versionCode='1002'"))]
        for signature, badging in cases:
            with self.subTest(signature=signature, badging=badging):
                with patch.object(self.module, 'inspect_apk', return_value={'sha256': digest}), \
                     patch.object(self.module.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0, signature, ''),
                                                                            subprocess.CompletedProcess([], 0, badging, '')]):
                    with self.assertRaises(ValueError):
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
