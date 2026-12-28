"""Execute the shipped Python updater with local fixtures, never media/network."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'android/src/main/assets/yt-dlp-update.py'


def zipapp(version):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('__main__.py', 'pass')
        archive.writestr('yt_dlp/version.py', f"__version__ = '{version}'\n")
    return stream.getvalue()


class EngineUpdaterTest(unittest.TestCase):
    def test_invalid_or_untrusted_payloads_never_touch_live_runtime(self):
        spec = importlib.util.spec_from_file_location('engine_update', SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        good = zipapp('2026.12.12')
        checksum = hashlib.sha256(good).hexdigest()
        for failure in ['offline', 'checksum', 'digest', 'manifest', 'html', 'version', 'prerelease', 'tag']:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                live, stage = Path(tmp) / 'live', Path(tmp) / 'stage'
                old = zipapp('2025.11.12')
                live.write_bytes(old)
                binary = b'<!DOCTYPE html>' if failure == 'html' else zipapp('2026.12.11') if failure == 'version' else good
                expected = hashlib.sha256(binary).hexdigest()
                def get(url, limit):
                    if failure == 'offline':
                        raise OSError('No route to host')
                    if url.endswith('/latest'):
                        return json.dumps({'tag_name': '../evil' if failure == 'tag' else '2026.12.12',
                            'draft': False, 'prerelease': failure == 'prerelease',
                            'assets': [{'name': 'yt-dlp', 'digest': 'sha256:' + ('0' * 64 if failure == 'digest' else expected)}]}).encode()
                    if url.endswith('/SHA2-256SUMS'):
                        if failure == 'manifest': return b'no checksums available'
                        return f'{expected}  yt-dlp\n'.encode()
                    return b'corrupted' if failure == 'checksum' else binary
                with self.assertRaises((OSError, ValueError, zipfile.BadZipFile)):
                    module.prepare(live, stage, get)
                self.assertEqual(live.read_bytes(), old)

    def test_transport_enforces_size_timeout_and_https_redirects(self):
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location('engine_update', SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeResponse(io.BytesIO):
            pass
        class FakeOpener:
            def open(self, request, timeout):
                self_request = request
                self.assertion = timeout == 10 and self_request.get_header('Cache-control') == 'no-cache'
                return FakeResponse(b'oversized')
        opener = FakeOpener()
        with patch.object(module.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(ValueError, 'size limit'):
                module.fetch(module.LATEST, 3)
        self.assertTrue(opener.assertion)
        handler = module.OfficialRedirect()
        request = module.urllib.request.Request(module.LATEST)
        for url in ['http://github.com/unsafe', 'https://evil.example/file',
                    'https://github.com:444/file', 'https://name:secret@github.com/file']:
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'Untrusted'):
                handler.redirect_request(request, None, 302, '', {}, url)
        redirect = handler.redirect_request(request, None, 302, '', {},
            'https://release-assets.githubusercontent.com/official')
        self.assertEqual(redirect.full_url, 'https://release-assets.githubusercontent.com/official')

    def test_transport_has_time_size_and_redirect_bounds(self):
        text = SCRIPT.read_text()
        self.assertIn('timeout=10', text)
        self.assertIn('response.read(limit + 1)', text)
        self.assertIn('OfficialRedirect', text, 'Cross-host redirects must be explicitly constrained')
        self.assertIn('os.fsync', text)

    def test_latest_stable_is_fetched_and_verified_each_time(self):
        self.assertTrue(SCRIPT.is_file(), 'No transactional Android updater')
        spec = importlib.util.spec_from_file_location('engine_update', SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        version = '2026.12.12'
        binary = zipapp(version)
        digest = hashlib.sha256(binary).hexdigest()
        calls = []
        def fetch(url, limit):
            calls.append(url)
            if url.endswith('/latest'):
                return json.dumps({'tag_name': version, 'draft': False, 'prerelease': False,
                    'assets': [{'name': 'yt-dlp', 'digest': 'sha256:' + digest}]}).encode()
            if url.endswith('/SHA2-256SUMS'):
                return f'{digest}  yt-dlp\n'.encode()
            return binary
        with tempfile.TemporaryDirectory() as tmp:
            live, candidate = Path(tmp) / 'yt-dlp', Path(tmp) / 'candidate'
            live.write_bytes(zipapp('2025.11.12'))
            old = live.read_bytes()
            self.assertEqual(module.prepare(live, candidate, fetch), version)
            self.assertEqual(live.read_bytes(), old, 'Preparation must never mutate the installed engine')
            self.assertEqual(candidate.read_bytes(), binary)
            candidate.unlink()
            live.write_bytes(binary)
            self.assertEqual(module.prepare(live, candidate, fetch), version)
            self.assertFalse(candidate.exists(), 'Identical verified engine needs no replacement')
        self.assertEqual(calls.count(module.LATEST), 2, 'No cross-job latest cache')
        self.assertEqual(calls.count(module.RELEASES + version + '/yt-dlp'), 1)


if __name__ == '__main__':
    unittest.main()
