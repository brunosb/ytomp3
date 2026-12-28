"""Behavior tests for packaging real CI output (tiny explicit fixtures only)."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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
        self.apk = self.android / 'YToMP3-Android-arm64.apk'
        self.apk.write_bytes(b'explicit-test-fixture-not-an-apk')
        self.pin = self.root / 'public-pin.json'
        self.pin.write_text(json.dumps({'certificate_sha256': 'ab' * 32, 'alias': 'ytomp3', 'store_type': 'PKCS12'}))
        self.receipt = dict(json.loads(self.pin.read_text()), source_commit='a' * 40, variant='release',
                            abi='arm64-v8a', signature_verified=True, debuggable=False,
                            minimum_api=26, package_id='com.bruno.ytomp3', version_name='0.1.3', version_code=1003,
                            sha256=hashlib.sha256(self.apk.read_bytes()).hexdigest())
        self.write_receipt()
        exe = self.windows / 'YToMP3_0.1.3_x64-setup.exe'
        exe.write_bytes(b'explicit-test-fixture-not-an-executable')
        self.windows_receipt = dict(version='0.1.3', source_commit='a' * 40, run_id='12345',
                                    filename=exe.name, sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
        self.write_windows_receipt()

    def write_windows_receipt(self):
        (self.windows / 'windows-build.json').write_text(json.dumps(self.windows_receipt))

    def write_receipt(self):
        (self.android / 'android-verification.json').write_text(json.dumps(self.receipt))

    def package(self, version='0.1.3', commit='a' * 40, targets='both'):
        windows = self.windows if targets != 'android' else None
        android = self.android if targets != 'windows' else None
        return self.module.prepare(android, windows, self.output, version, commit,
                                   certificate=self.pin, targets=targets, run_id='12345')

    def test_prepares_both_targets_and_manifest_with_exact_hashes(self):
        manifest = self.package()
        self.assertEqual(manifest['version'], '0.1.3')
        self.assertEqual(manifest['source_commit'], 'a' * 40)
        self.assertEqual(manifest['platforms'], ['android', 'windows'])
        self.assertEqual(manifest['windows'], {'status': 'included'})
        expected = {'YToMP3-Android-arm64.apk', 'YToMP3_0.1.3_x64-setup.exe'}
        self.assertEqual(set(manifest['sha256']), expected)
        self.assertEqual(set(path.name for path in self.output.iterdir()),
                         expected | {'build-info.json', 'SHA256SUMS.txt'})
        self.assertEqual(manifest['android']['variant'], 'release')
        self.assertEqual(manifest['android']['certificate_sha256'], 'ab' * 32)
        self.assertEqual(manifest['android']['version_code'], 1003)
        self.assertFalse(manifest['android']['debuggable'])
        self.assertTrue(manifest['android']['signature_verified'])
        for name in expected:
            self.assertEqual(hashlib.sha256((self.output / name).read_bytes()).hexdigest(), manifest['sha256'][name])
        self.assertEqual(json.loads((self.output / 'build-info.json').read_text()), manifest)
        checksums = (self.output / 'SHA256SUMS.txt').read_text()
        for name, checksum in manifest['sha256'].items():
            self.assertIn(f'{checksum}  {name}\n', checksums)

    def test_android_only_needs_no_windows_and_declares_deferred_scope(self):
        (self.windows / 'YToMP3_0.1.3_x64-setup.exe').unlink()
        manifest = self.module.prepare(self.android, None, self.output, '0.1.3', 'a' * 40,
                                       certificate=self.pin, targets='android')
        self.assertEqual(manifest['platforms'], ['android'])
        self.assertEqual(manifest['windows'], {'status': 'deferred', 'included': False, 'tested': False})
        self.assertEqual(manifest['source_commit'], self.receipt['source_commit'])
        self.assertEqual(set(manifest['sha256']), {self.apk.name})
        self.assertEqual(set(path.name for path in self.output.iterdir()),
                         {self.apk.name, 'build-info.json', 'SHA256SUMS.txt'})
        self.assertEqual(hashlib.sha256((self.output / self.apk.name).read_bytes()).hexdigest(),
                         manifest['sha256'][self.apk.name])
        self.assertEqual(json.loads((self.output / 'build-info.json').read_text()), manifest)
        self.assertEqual((self.output / 'SHA256SUMS.txt').read_text(),
                         f'{manifest["sha256"][self.apk.name]}  {self.apk.name}\n')

    def test_windows_only_needs_no_android_pin_or_receipt_and_declares_deferred_scope(self):
        exe = self.windows / 'YToMP3_0.1.3_x64-setup.exe'
        receipt = {'version': '0.1.3', 'source_commit': 'a' * 40, 'run_id': '12345',
                   'filename': exe.name, 'sha256': hashlib.sha256(exe.read_bytes()).hexdigest()}
        (self.windows / 'windows-build.json').write_text(json.dumps(receipt))
        self.pin.unlink()
        self.apk.unlink()
        manifest = self.module.prepare(None, self.windows, self.output, '0.1.3', 'a' * 40,
                                       certificate=self.pin, targets='windows', run_id='12345')
        self.assertEqual(manifest['platforms'], ['windows'])
        self.assertEqual(manifest['android'], {'status': 'deferred', 'included': False, 'tested': False})
        self.assertNotIn('certificate_sha256', json.dumps(manifest))
        self.assertEqual(set(path.name for path in self.output.iterdir()),
                         {exe.name, 'build-info.json', 'SHA256SUMS.txt'})
        self.assertEqual(manifest['sha256'], {exe.name: receipt['sha256']})
        self.assertEqual(manifest['deferred_platforms'], ['android'])
        self.assertIn('/releases', manifest['previous_releases'])

    def test_windows_only_rejects_android_input(self):
        with self.assertRaisesRegex(ValueError, 'Android'):
            self.module.prepare(self.android, self.windows, self.output, '0.1.3', 'a' * 40,
                                targets='windows', run_id='12345')
        self.assertFalse(self.output.exists())

    def test_windows_receipt_must_match_version_source_run_filename_and_bytes(self):
        original = dict(self.windows_receipt)
        for field, value in [('version', '0.1.2'), ('source_commit', 'b' * 40), ('run_id', '999'),
                             ('filename', 'old.exe'), ('sha256', '0' * 64), ('run_id', 12345)]:
            self.windows_receipt = dict(original, **{field: value})
            self.write_windows_receipt()
            for targets in ['both', 'windows']:
                with self.subTest(field=field, targets=targets), self.assertRaisesRegex(ValueError, 'Windows'):
                    self.package(targets=targets)
                self.assertFalse(self.output.exists())
        self.windows_receipt = original
        self.write_windows_receipt()
        (self.windows / original['filename']).write_bytes(b'changed-exe')
        for targets in ['both', 'windows']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'Windows'):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_missing_windows_receipt_rejected_and_no_same_run_identity_rejected(self):
        (self.windows / 'windows-build.json').unlink()
        for targets in ['both', 'windows']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'exactly one'):
                self.package(targets=targets)
        self.write_windows_receipt()
        with self.assertRaisesRegex(ValueError, 'run'):
            self.module.prepare(None, self.windows, self.output, '0.1.3', 'a' * 40, targets='windows')

    def test_windows_producer_cli_records_exact_built_bytes_and_refuses_overwrite(self):
        (self.windows / 'windows-build.json').unlink()
        command = [sys.executable, str(ROOT / 'scripts/prepare-release.py'), '--record-windows',
                   '--windows', str(self.windows), '--version', '0.1.3', '--commit', 'a' * 40,
                   '--run-id', '12345']
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), self.windows_receipt)
        self.assertEqual(json.loads((self.windows / 'windows-build.json').read_text()), self.windows_receipt)
        self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)

    def test_windows_copy_and_source_mutation_remove_partial_staging(self):
        original = self.module.shutil.copyfile
        exe = self.windows / self.windows_receipt['filename']
        content = exe.read_bytes()
        for mutate_source in [False, True]:
            exe.write_bytes(content)
            def corrupt(source, target):
                original(source, target)
                if source == exe:
                    (source if mutate_source else target).write_bytes(b'corrupted')
            with mock.patch.object(self.module.shutil, 'copyfile', side_effect=corrupt):
                with self.assertRaisesRegex(ValueError, 'Windows'):
                    self.package(targets='windows')
            self.assertFalse(self.output.exists())

    def test_missing_android_fails_both_modes_without_creating_release(self):
        self.apk.unlink()
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'exactly one'):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_missing_windows_still_blocks_default_both(self):
        (self.windows / 'YToMP3_0.1.3_x64-setup.exe').unlink()
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_selection_rejects_missing_windows_unknown_scope_and_stale_windows_in_android(self):
        for targets, windows in [('both', None), ('invalid', None), ('android', self.windows)]:
            with self.subTest(targets=targets, windows=windows):
                with self.assertRaises(ValueError):
                    self.module.prepare(self.android, windows, self.output, '0.1.3', 'a' * 40,
                                        certificate=self.pin, targets=targets)
                self.assertFalse(self.output.exists())

    def test_cli_all_scopes_package_only_the_selected_fixture_bytes(self):
        for targets in ['android', 'windows', 'both']:
            output = self.root / f'cli-{targets}'
            command = [sys.executable, str(ROOT / 'scripts/prepare-release.py'),
                       '--output', str(output),
                       '--version', '0.1.3', '--commit', 'a' * 40, '--certificate', str(self.pin), '--run-id', '12345']
            if targets != 'windows':
                command += ['--android', str(self.android)]
            if targets != 'android':
                command += ['--windows', str(self.windows)]
            if targets != 'both':
                command += ['--targets', targets]
            with self.subTest(targets=targets):
                result = subprocess.run(command, check=True, capture_output=True, text=True)
                manifest = json.loads(result.stdout)
                self.assertEqual(manifest, json.loads((output / 'build-info.json').read_text()))
                self.assertEqual(manifest['source_commit'], 'a' * 40)
                self.assertEqual(len(list(output.iterdir())), 4 if targets == 'both' else 3)
                for name, digest in manifest['sha256'].items():
                    self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest)

    def test_ambiguous_artifacts_are_rejected(self):
        (self.android / 'extra.apk').write_bytes(b'fixture')
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'exactly one'):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_version_and_commit_are_validated_before_writes(self):
        for targets in ['both', 'android']:
            for version, commit in [('../escape', 'a' * 40), ('0.1.3', 'main')]:
                with self.subTest(targets=targets, version=version), self.assertRaises(ValueError):
                    self.package(version, commit, targets=targets)
                self.assertFalse(self.output.exists())

    def test_wrong_windows_installer_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'version'):
            self.package(version='0.1.4')
        self.assertFalse(self.output.exists())

    def test_missing_verification_receipt_never_publishes(self):
        (self.android / 'android-verification.json').unlink()
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaises((ValueError, FileNotFoundError)):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_changed_apk_bytes_after_verification_never_publish(self):
        self.apk.write_bytes(b'changed-after-native-verification')
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'hash|SHA|bytes'):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_copy_corruption_rejects_verified_receipt_and_removes_partial_staging(self):
        copyfile = self.module.shutil.copyfile

        def corrupt_copy(source, target):
            copyfile(source, target)
            if source == self.apk:
                target.write_bytes(b'corrupted-during-copy')

        for targets in ['both', 'android']:
            with self.subTest(targets=targets):
                self.output = self.root / f'corrupt-{targets}'
                with mock.patch.object(self.module.shutil, 'copyfile', side_effect=corrupt_copy):
                    with self.assertRaisesRegex(ValueError, 'SHA|hash|bytes'):
                        self.package(targets=targets)
                self.assertFalse(self.output.exists(), 'failed packaging must remove partial staging')

    def test_source_mutation_after_copy_removes_even_correctly_copied_staging(self):
        copyfile = self.module.shutil.copyfile
        original = self.apk.read_bytes()

        def mutate_source_after_copy(source, target):
            copyfile(source, target)
            if source == self.apk:
                source.write_bytes(b'changed-after-copy')

        for targets in ['both', 'android']:
            with self.subTest(targets=targets):
                self.apk.write_bytes(original)
                self.output = self.root / f'mutated-{targets}'
                with mock.patch.object(self.module.shutil, 'copyfile', side_effect=mutate_source_after_copy):
                    with self.assertRaisesRegex(ValueError, 'SHA|hash|bytes'):
                        self.package(targets=targets)
                self.assertFalse(self.output.exists(), 'failed packaging must remove partial staging')

    def test_receipt_must_match_source_pin_version_and_release_variant(self):
        original = dict(self.receipt)
        for field, value in [('source_commit', 'b' * 40), ('certificate_sha256', 'cd' * 32),
                             ('variant', 'debug'), ('debuggable', True), ('signature_verified', False),
                             ('version_code', 1002), ('version_name', '0.1.2'), ('store_type', 'JKS'),
                             ('alias', 'other'), ('abi', 'x86_64'), ('minimum_api', 25),
                             ('package_id', 'different.app'), ('debuggable', 0), ('signature_verified', 1)]:
            self.receipt = dict(original, **{field: value})
            self.write_receipt()
            for targets in ['both', 'android']:
                with self.subTest(field=field, value=value, targets=targets):
                    with self.assertRaises(ValueError):
                        self.package(targets=targets)
                    self.assertFalse(self.output.exists())

    def test_debug_or_unverified_filename_is_never_renamed_to_release(self):
        self.apk.rename(self.android / 'app-debug.apk')
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, 'release|name'):
                self.package(targets=targets)
            self.assertFalse(self.output.exists())

    def test_existing_output_is_never_overwritten(self):
        self.output.mkdir()
        marker = self.output / 'untouched'
        marker.write_text('retain')
        for targets in ['both', 'android']:
            with self.subTest(targets=targets), self.assertRaises(FileExistsError):
                self.package(targets=targets)
            self.assertEqual(marker.read_text(), 'retain')

if __name__ == '__main__':
    unittest.main()
