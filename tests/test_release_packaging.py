"""Behavior tests for packaging real CI output (tiny explicit fixtures only)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ReleasePackagingTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('prepare_release', ROOT / 'scripts/prepare-release.py')
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.android = self.root / 'android'
        self.windows = self.root / 'windows'
        self.output = self.root / 'release'
        self.android.mkdir()
        self.windows.mkdir()
        (self.android / 'app-debug.apk').write_bytes(b'explicit-test-fixture-not-an-apk')
        (self.windows / 'YToMP3_0.1.3_x64-setup.exe').write_bytes(b'explicit-test-fixture-not-an-executable')

    def package(self, version='0.1.3', commit='a' * 40):
        return self.module.prepare(self.android, self.windows, self.output, version, commit)

    def test_prepares_both_targets_and_manifest_with_exact_hashes(self):
        manifest = self.package()
        self.assertEqual(manifest['version'], '0.1.3')
        self.assertEqual(manifest['source_commit'], 'a' * 40)
        expected = {'YToMP3-Android-arm64-debug.apk', 'YToMP3_0.1.3_x64-setup.exe'}
        self.assertEqual(set(manifest['sha256']), expected)
        import hashlib
        for name in expected:
            self.assertEqual(hashlib.sha256((self.output / name).read_bytes()).hexdigest(), manifest['sha256'][name])
        self.assertEqual(json.loads((self.output / 'build-info.json').read_text()), manifest)
        checksums = (self.output / 'SHA256SUMS.txt').read_text()
        for name, checksum in manifest['sha256'].items():
            self.assertIn(f'{checksum}  {name}\n', checksums)

    def test_missing_either_platform_fails_without_creating_release(self):
        (self.android / 'app-debug.apk').unlink()
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_ambiguous_artifacts_are_rejected(self):
        (self.android / 'extra.apk').write_bytes(b'fixture')
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_version_and_commit_are_validated_before_writes(self):
        for version, commit in [('../escape', 'a' * 40), ('0.1.3', 'main')]:
            with self.assertRaises(ValueError):
                self.package(version, commit)
            self.assertFalse(self.output.exists())

    def test_wrong_windows_installer_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'version'):
            self.package(version='0.1.4')
        self.assertFalse(self.output.exists())

    def test_existing_output_is_never_overwritten(self):
        self.output.mkdir()
        marker = self.output / 'untouched'
        marker.write_text('retain')
        with self.assertRaises(FileExistsError):
            self.package()
        self.assertEqual(marker.read_text(), 'retain')

if __name__ == '__main__':
    unittest.main()
