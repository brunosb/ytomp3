"""No executable or network calls: explicit byte fixtures and injected transport."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class WindowsRuntimePreparationTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('prepare_windows', ROOT / 'scripts/prepare-windows-tools.py')
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = b'MZ-explicit-unit-test-fixture-not-an-executable'
        self.qjs = b'MZ-second-unit-test-fixture'
        setattr(self.module, 'QUICKJS_SHA256', hashlib.sha256(self.qjs).hexdigest())
        self.calls = []
        self.replies = {
            self.module.API: json.dumps({'tag_name': '2026.12.12'}).encode(),
            self.module.QUICKJS_URL: self.qjs,
            'https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp.exe': self.exe,
            'https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/SHA2-256SUMS': (hashlib.sha256(self.exe).hexdigest() + '  yt-dlp.exe\n').encode(),
            'https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/SHA2-256SUMS.sig': b'explicit-unit-test-signature-not-cryptographic',
        }

    def fetch(self, url, limit):
        self.calls.append(url)
        return self.replies[url]

    def test_pins_one_tag_and_prepares_metadata_for_native_signature_validation(self):
        self.module.prepare(self.root, self.fetch)
        self.assertEqual((self.root / 'yt-dlp.version').read_text(), '2026.12.12')
        self.assertEqual((self.root / 'yt-dlp.exe').read_bytes(), self.exe)
        self.assertEqual((self.root / 'qjs.exe').read_bytes(), self.qjs)
        self.assertTrue((self.root / 'SHA2-256SUMS.sig').exists())
        self.assertFalse(any('latest/download' in url for url in self.calls))

    def test_invalid_tag_is_rejected_before_downloading_code(self):
        self.replies[self.module.API] = b'{"tag_name":"../../escape"}'
        with self.assertRaisesRegex(ValueError, 'version'):
            self.module.prepare(self.root, self.fetch)
        self.assertEqual(self.calls, [self.module.API])
        self.assertFalse((self.root / 'yt-dlp.exe').exists())

    def test_tampered_exe_and_quickjs_are_never_published_to_bin(self):
        for asset in ['yt-dlp.exe', 'qjs']:
            with self.subTest(asset=asset):
                original = dict(self.replies)
                url = self.module.QUICKJS_URL if asset == 'qjs' else 'https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp.exe'
                self.replies[url] = b'MZ-tampered'
                with self.assertRaisesRegex(ValueError, 'checksum'):
                    self.module.prepare(self.root, self.fetch)
                self.assertFalse((self.root / 'yt-dlp.exe').exists())
                self.replies = original

    def test_manifest_rejects_missing_duplicate_or_invalid_hash(self):
        for sums in [b'no entries', b'bad  yt-dlp.exe\n', (('a' * 64 + '  yt-dlp.exe\n') * 2).encode()]:
            with self.assertRaisesRegex(ValueError, 'checksum'):
                self.module.expected_hash(sums)

if __name__ == '__main__':
    unittest.main()
