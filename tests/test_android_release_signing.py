"""Signing lifecycle tests use inert bytes, never a real private key."""
import base64
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AndroidSigningLifecycleTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('build_android_release', ROOT / 'scripts/build-android-release.py')
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = dict(os.environ, RUNNER_TEMP=str(self.root),
                                ANDROID_KEYSTORE_BASE64=base64.b64encode(b'explicit-inert-signing-test-fixture').decode(),
                                ANDROID_KEYSTORE_PASSWORD='inert-fixture-password',
                                ANDROID_KEY_ALIAS='ytomp3', ANDROID_KEY_PASSWORD='inert-fixture-password')

    def test_build_receives_private_pkcs12_file_and_only_process_scoped_signing_values(self):
        child = '''import os, pathlib, stat
p = pathlib.Path(os.environ['ANDROID_KEYSTORE_PATH'])
assert p.suffix == '.p12'
assert p.read_bytes() == b'explicit-inert-signing-test-fixture'
assert stat.S_IMODE(p.stat().st_mode) == 0o600
assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
assert p.is_relative_to(pathlib.Path(os.environ['RUNNER_TEMP']))
assert 'ANDROID_KEYSTORE_BASE64' not in os.environ
for name in ['ANDROID_KEYSTORE_PASSWORD', 'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD']:
    assert os.environ[name]
'''
        self.module.build_release(self.environment, [sys.executable, '-c', child])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertNotIn('ANDROID_KEYSTORE_PATH', self.environment)

    def test_failed_build_still_removes_private_file(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.module.build_release(self.environment, [sys.executable, '-c', 'raise SystemExit(23)'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_secrets_or_temp_directory_fail_before_child_runs(self):
        for name in ['RUNNER_TEMP', 'ANDROID_KEYSTORE_BASE64', 'ANDROID_KEYSTORE_PASSWORD', 'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD']:
            for bad in ['', '   ']:
                environment = dict(self.environment, **{name: bad})
                with self.subTest(name=name, bad=repr(bad)):
                    with self.assertRaisesRegex(ValueError, 'required'):
                        self.module.build_release(environment, ['must-not-run'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_base64_is_rejected_without_leaving_private_file(self):
        with self.assertRaisesRegex(ValueError, 'base64'):
            self.module.build_release(dict(self.environment, ANDROID_KEYSTORE_BASE64='not base64!'), ['must-not-run'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_empty_decoded_keystore_is_rejected(self):
        with self.assertRaises(ValueError):
            self.module.build_release(dict(self.environment, ANDROID_KEYSTORE_BASE64='===='), ['must-not-run'])
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
