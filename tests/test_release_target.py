import importlib.util
import io
import json
import os
from email.message import Message
from http.client import HTTPMessage
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.request

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/verify-release-target.py'
spec = importlib.util.spec_from_file_location('release_target', SCRIPT)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class ReleaseTargetTests(unittest.TestCase):
    def test_accepts_missing_or_same_commit_lightweight_tag(self):
        module.validate('', '0.1.3', 'a' * 40)
        module.validate('a' * 40 + '\trefs/tags/v0.1.3\n', '0.1.3', 'a' * 40)

    def test_annotated_tags_are_checked_against_peeled_commit(self):
        lines = 'b' * 40 + '\trefs/tags/v0.1.3\n' + 'a' * 40 + '\trefs/tags/v0.1.3^{}\n'
        module.validate(lines, '0.1.3', 'a' * 40)
        with self.assertRaisesRegex(ValueError, 'different source'):
            module.validate(lines, '0.1.3', 'c' * 40)

    def test_refuses_overwriting_an_existing_version_with_new_source(self):
        with self.assertRaisesRegex(ValueError, 'bump'):
            module.validate('a' * 40 + '\trefs/tags/v0.1.3\n', '0.1.3', 'b' * 40)

class ReleaseAssetGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.assets = Path(self.temp.name) / 'release-assets'
        self.assets.mkdir()
        self.names = ['YToMP3-Android-arm64.apk', 'build-info.json', 'SHA256SUMS.txt']
        for name in self.names:
            (self.assets / name).write_bytes(b'explicit-offline-fixture')
        self.base = 'https://api.github.com/repos/owner/repo'
        self.responses = {
            self.base: {'full_name': 'owner/repo', 'private': False},
            self.base + '/releases/tags/v0.1.3': {'id': 7, 'tag_name': 'v0.1.3'},
            self.base + '/releases/7/assets?per_page=100&page=1':
                [{'id': i + 1, 'name': name} for i, name in enumerate(self.names)],
            self.base + '/releases/7/assets?per_page=100&page=2': [],
        }
        self.requests = []

    def open_response(self, request, timeout):
        self.requests.append(request)
        self.assertEqual(timeout, 30)
        self.assertEqual(request.get_method(), 'GET')
        self.assertNotIn('offline-fixture-token', request.full_url)
        self.assertEqual(request.get_header('Authorization'), 'Bearer offline-fixture-token')
        response = self.responses[request.full_url]
        if isinstance(response, BaseException):
            raise response
        return io.BytesIO(json.dumps(response).encode())

    def run_guard(self, repository='owner/repo', token='offline-fixture-token'):
        env = {'GITHUB_REPOSITORY': repository, 'GITHUB_TOKEN': token}
        args = [str(SCRIPT), '--version', '0.1.3', '--commit', 'a' * 40]
        same_tag = subprocess.CompletedProcess([], 0, 'a' * 40 + '\trefs/tags/v0.1.3\n', '')
        opener = mock.Mock()
        opener.open.side_effect = self.open_response
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(sys, 'argv', args), \
             mock.patch('subprocess.run', return_value=same_tag), \
             mock.patch('urllib.request.build_opener', return_value=opener) as builder, \
             mock.patch('sys.stdout', new_callable=io.StringIO):
            self.builder = builder
            old_cwd = Path.cwd()
            try:
                os.chdir(self.assets.parent)
                runpy.run_path(str(SCRIPT), run_name='__main__')
            finally:
                os.chdir(old_cwd)

    def http_error(self, code):
        error = urllib.error.HTTPError('https://api.github.com/offline-fixture', code,
                                       'fixture-status', Message(), io.BytesIO())
        self.addCleanup(error.close)
        return error

    def test_same_commit_same_scope_rerun_and_partial_upload_are_allowed(self):
        for names in [self.names, self.names[:1], []]:
            with self.subTest(names=names):
                self.responses[self.base + '/releases/7/assets?per_page=100&page=1'] = [
                    {'id': i + 1, 'name': name} for i, name in enumerate(names)]
                self.run_guard()

    def test_default_both_scope_rerun_is_allowed_when_exact_staged_names_include_exe(self):
        name = 'YToMP3_0.1.3_x64-setup.exe'
        (self.assets / name).write_bytes(b'explicit-windows-fixture')
        self.responses[self.base + '/releases/7/assets?per_page=100&page=1'].append({'id': 4, 'name': name})
        self.run_guard()

    def test_new_release_404_requires_access_to_repository_and_releases(self):
        self.responses[self.base + '/releases/tags/v0.1.3'] = self.http_error(404)
        self.responses[self.base + '/releases?per_page=1'] = []
        self.run_guard()
        self.assertEqual([request.full_url for request in self.requests], [
            self.base, self.base + '/releases/tags/v0.1.3', self.base + '/releases?per_page=1'])

    def test_missing_private_or_unauthorized_repository_fails_closed(self):
        for error in [self.http_error(404), self.http_error(403), self.http_error(401)]:
            with self.subTest(code=error.code):
                self.responses[self.base] = error
                self.requests.clear()
                with self.assertRaisesRegex(RuntimeError, 'GitHub|repository'):
                    self.run_guard()
                self.assertEqual(len(self.requests), 1)

    def test_invalid_repository_and_missing_token_reject_before_any_api_request(self):
        for repository, token in [
            ('', 'offline-fixture-token'), ('owner/repo/extra', 'offline-fixture-token'),
            ('https://github.com/owner/repo', 'offline-fixture-token'),
            ('owner/repo?token=secret', 'offline-fixture-token'),
            ('owner/repo#fragment', 'offline-fixture-token'),
            ('owner/repo@evil.example', 'offline-fixture-token'),
            ('owner/..', 'offline-fixture-token'), ('owner/repo\n', 'offline-fixture-token'),
            ('owner/repo', ''), ('owner/repo', ' '),
        ]:
            with self.subTest(repository=repository, token_present=bool(token)):
                self.requests.clear()
                with self.assertRaisesRegex(ValueError, 'repository|GITHUB_TOKEN'):
                    self.run_guard(repository, token)
                self.assertEqual(self.requests, [])

    def test_authenticated_transport_never_redirects_to_another_host(self):
        self.run_guard()
        handlers = self.builder.call_args.args
        guards = [handler for handler in handlers if isinstance(handler, urllib.request.HTTPRedirectHandler)]
        self.assertEqual(len(guards), 1, 'authenticated API requests must disable automatic redirects')
        for status in [301, 302, 303, 307, 308]:
            request = urllib.request.Request(self.base, headers={'Authorization': 'Bearer offline-fixture-token'})
            self.assertIsNone(guards[0].redirect_request(request, io.BytesIO(), status, 'redirect', HTTPMessage(),
                                                        'https://evil.example/leak'))

    def test_network_failures_never_include_credentials_or_remote_error_text(self):
        self.responses[self.base] = urllib.error.URLError('offline-fixture-token secret remote detail')
        with self.assertRaisesRegex(RuntimeError, 'GitHub') as caught:
            self.run_guard()
        self.assertNotIn('offline-fixture-token', str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_malformed_asset_pages_fail_closed_instead_of_looking_empty(self):
        for payload in [{}, None, '', {'message': 'error'}, [None], [{}],
                        [{'id': 1, 'name': None}], [{'id': True, 'name': self.names[0]}]]:
            with self.subTest(payload=payload):
                self.responses[self.base + '/releases/7/assets?per_page=100&page=1'] = payload
                with self.assertRaisesRegex(ValueError, 'asset|response'):
                    self.run_guard()

    def test_malformed_or_mismatched_repository_response_rejects(self):
        for payload in [None, {}, {'full_name': 'someone/else'}, {'full_name': 7}]:
            with self.subTest(payload=payload):
                self.responses[self.base] = payload
                with self.assertRaisesRegex(ValueError, 'repository|response'):
                    self.run_guard()

    def test_malformed_release_identity_cannot_select_another_release(self):
        self.responses[self.base + '/releases?per_page=1'] = []
        for payload in [None, {}, {'id': '7', 'tag_name': 'v0.1.3'},
                        {'id': True, 'tag_name': 'v0.1.3'}, {'id': -1, 'tag_name': 'v0.1.3'},
                        {'id': 7, 'tag_name': 'v0.1.2'}]:
            with self.subTest(payload=payload):
                self.responses[self.base + '/releases/tags/v0.1.3'] = payload
                with self.assertRaisesRegex(ValueError, 'release|response'):
                    self.run_guard()

    def test_repeated_asset_ids_or_names_across_pages_fail_closed(self):
        for asset in [{'id': 1, 'name': self.names[1]}, {'id': 99, 'name': self.names[0]}]:
            with self.subTest(asset=asset):
                self.responses[self.base + '/releases/7/assets?per_page=100&page=2'] = [asset]
                self.responses[self.base + '/releases/7/assets?per_page=100&page=3'] = []
                with self.assertRaisesRegex(ValueError, 'pagination|duplicate'):
                    self.run_guard()

    def test_more_than_one_hundred_assets_are_all_checked_until_empty_page(self):
        names = self.names + [f'fixture-{i}' for i in range(98)]
        for name in names:
            (self.assets / name).write_bytes(b'fixture')
        assets = [{'id': i + 1, 'name': name} for i, name in enumerate(names)]
        self.responses[self.base + '/releases/7/assets?per_page=100&page=1'] = assets[:100]
        self.responses[self.base + '/releases/7/assets?per_page=100&page=2'] = assets[100:]
        self.responses[self.base + '/releases/7/assets?per_page=100&page=3'] = []
        self.run_guard()
        self.assertEqual(len(self.requests), 5)
        self.assertTrue(self.requests[-1].full_url.endswith('page=3'))

    def test_pagination_without_a_terminal_empty_page_hits_a_finite_bound(self):
        for page in range(1, 101):
            name = f'fixture-page-{page}'
            (self.assets / name).write_bytes(b'fixture')
            self.responses[self.base + f'/releases/7/assets?per_page=100&page={page}'] = [
                {'id': page, 'name': name}]
        with self.assertRaisesRegex(ValueError, 'pagination.*bound'):
            self.run_guard()
        self.assertEqual(len(self.requests), 102)

    def test_endpoint_errors_and_pagination_failures_cannot_be_treated_as_new_release(self):
        original = dict(self.responses)
        for endpoint in ['', '/releases/tags/v0.1.3', '/releases/7/assets?per_page=100&page=2']:
            for error in [self.http_error(code) for code in [301, 302, 401, 403, 404, 429, 500]] + [
                    urllib.error.URLError('fixture offline'), TimeoutError('fixture timeout')]:
                with self.subTest(endpoint=endpoint, error=type(error).__name__, code=getattr(error, 'code', None)):
                    self.responses = dict(original)
                    self.responses[self.base + endpoint] = error
                    # Only the tag endpoint's 404 may proceed, and only after releases access is proved.
                    self.responses[self.base + '/releases?per_page=1'] = self.http_error(403)
                    with self.assertRaisesRegex(RuntimeError, 'GitHub'):
                        self.run_guard()

    def test_release_404_with_inaccessible_private_releases_endpoint_rejects(self):
        self.responses[self.base]['private'] = True
        self.responses[self.base + '/releases/tags/v0.1.3'] = self.http_error(404)
        for response in [self.http_error(404), self.http_error(401), self.http_error(403),
                         urllib.error.URLError('fixture offline'), {}]:
            with self.subTest(response=type(response).__name__):
                self.responses[self.base + '/releases?per_page=1'] = response
                with self.assertRaises((RuntimeError, ValueError)):
                    self.run_guard()

    def test_empty_or_non_file_staging_rejects_before_reading_release_state(self):
        for name in self.names:
            (self.assets / name).unlink()
        with self.assertRaisesRegex(ValueError, 'staged|asset'):
            self.run_guard()
        self.assertEqual(self.requests, [])
        (self.assets / 'nested').mkdir()
        with self.assertRaisesRegex(ValueError, 'staged|asset'):
            self.run_guard()
        self.assertEqual(self.requests, [])
        (self.assets / 'nested').rmdir()
        (self.assets / self.names[0]).symlink_to(SCRIPT)
        with self.assertRaisesRegex(ValueError, 'staged|asset'):
            self.run_guard()
        self.assertEqual(self.requests, [])

    def test_404_with_contradictory_or_malformed_releases_list_fails_closed(self):
        self.responses[self.base + '/releases/tags/v0.1.3'] = self.http_error(404)
        for payload in [[None], [{}], [{'id': 7, 'tag_name': 'v0.1.3'}]]:
            with self.subTest(payload=payload):
                self.responses[self.base + '/releases?per_page=1'] = payload
                with self.assertRaisesRegex(ValueError, 'release|response'):
                    self.run_guard()

    def test_unknown_asset_on_later_page_rejects_even_with_short_pages_and_wrong_counts(self):
        self.responses[self.base + '/releases/tags/v0.1.3']['assets'] = []
        self.responses[self.base + '/releases/tags/v0.1.3']['assets_count'] = 0
        self.responses[self.base + '/releases/7/assets?per_page=100&page=2'] = [
            {'id': 4, 'name': 'YToMP3_0.1.3_x64-setup.exe'}]
        with self.assertRaisesRegex(ValueError, 'asset|scope'):
            self.run_guard()
        self.assertEqual(len(self.requests), 4)

    def test_same_tag_same_commit_with_old_exe_rejects_android_only_before_publication(self):
        self.responses[self.base + '/releases/7/assets?per_page=100&page=1'].append(
            {'id': 4, 'name': 'YToMP3_0.1.3_x64-setup.exe'})
        with self.assertRaisesRegex(ValueError, 'asset|scope'):
            self.run_guard()
        self.assertEqual(sorted(path.name for path in self.assets.iterdir()), sorted(self.names))


if __name__ == '__main__':
    unittest.main()
