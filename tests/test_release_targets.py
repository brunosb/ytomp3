"""Selection uses real Git endpoints, never a last-commit approximation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/release-targets.py'


class ReleaseTargetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Selector test')
        self.git('config', 'user.email', 'selector@example.invalid')
        self.base = self.commit('README.md', 'base')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True).strip()

    def commit(self, path, content):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
        self.git('add', '.')
        self.git('commit', '-qm', path)
        return self.git('rev-parse', 'HEAD')

    def select(self, event, mode='auto', head=None, output=None):
        event_path = self.repo / '.git/event.json'
        event_path.write_text(json.dumps(event))
        command = [sys.executable, str(SCRIPT), '--repo', str(self.repo), '--event-path', str(event_path),
                   '--event-name', 'pull_request' if 'pull_request' in event else
                   'push' if 'before' in event else 'workflow_dispatch', '--targets', mode,
                   '--head', head or self.git('rev-parse', 'HEAD')]
        env = dict(os.environ)
        env.pop('GITHUB_OUTPUT', None)
        if output is not None:
            env['GITHUB_OUTPUT'] = str(output)
        result = subprocess.run(command, text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_multicommit_push_includes_changes_before_last_commit(self):
        self.commit('src-tauri/src/commands.rs', 'windows')
        head = self.commit('docs/ANDROID.md', 'docs')
        result = self.select({'before': self.base, 'after': head})
        self.assertEqual(result['targets'], 'windows')
        self.assertEqual(result['base'], self.base)
        self.assertEqual(result['head'], head)

    def version_manifests(self, version):
        return {
            'package.json': json.dumps({'name': 'ytomp3', 'version': version, 'dependencies': {'dep': '1.0.0'}}),
            'package-lock.json': json.dumps({'name': 'ytomp3', 'version': version, 'lockfileVersion': 3,
                'packages': {'': {'name': 'ytomp3', 'version': version, 'dependencies': {'dep': '1.0.0'}},
                             'node_modules/dep': {'version': '1.0.0'}}}),
            'src-tauri/tauri.conf.json': json.dumps({'version': version, 'identifier': 'com.bruno.ytomp3'}),
            'src-tauri/Cargo.toml': f'[package]\nname = "ytomp3"\nversion = "{version}"\n[dependencies]\ndep = "1.0.0"\n',
            'src-tauri/Cargo.lock': f'version = 4\n[[package]]\nname = "ytomp3"\nversion = "{version}"\n'
                                   'dependencies = ["dep"]\n[[package]]\nname = "dep"\nversion = "1.0.0"\n',
        }

    def commit_files(self, files):
        for path, value in files.items():
            file = self.repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(value)
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture changes')
        return self.git('rev-parse', 'HEAD')

    def test_platform_code_plus_global_version_only_bump_preserves_platform_scope(self):
        base = self.commit_files(self.version_manifests('0.1.1'))
        for version, path, expected in [('0.1.2', 'src-tauri/src/commands.rs', 'windows'),
                                         ('0.1.3', 'src-tauri/plugins/tauri-plugin-mobile-download/src/lib.rs', 'android')]:
            head = self.commit_files(dict(self.version_manifests(version), **{path: version}))
            with self.subTest(platform=expected):
                self.assertEqual(self.select({'before': base, 'after': head})['targets'], expected)
            base = head

    def test_version_only_without_functional_changes_is_a_full_release_not_docs_only(self):
        base = self.commit_files(self.version_manifests('0.1.1'))
        head = self.commit_files(dict(self.version_manifests('0.1.2'), **{'docs/ANDROID.md': 'docs'}))
        self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')

    def test_dependency_changes_with_app_bump_are_never_hidden_in_any_manifest(self):
        for path in self.version_manifests('0.1.1'):
            base = self.commit_files(self.version_manifests('0.1.1'))
            files = self.version_manifests('0.1.2')
            if path.endswith('tauri.conf.json'):
                files[path] = files[path].replace('com.bruno.ytomp3', 'different.app')
            else:
                files[path] = files[path].replace('1.0.0', '2.0.0')
            files['src-tauri/src/commands.rs'] = path
            head = self.commit_files(files)
            with self.subTest(path=path):
                self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')

    def test_manifest_parse_missing_or_unknown_schema_fails_closed(self):
        base = self.commit_files(self.version_manifests('0.1.1'))
        for content in ['not-json', '{}', '{"version": 123}', '{"version":"0.1.2"}']:
            head = self.commit_files({'package.json': content, 'src-tauri/src/commands.rs': content})
            self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')
        # Adding a manifest has no base blob to semantically verify.
        self.git('rm', '-q', 'package.json')
        self.git('commit', '-qm', 'remove manifest')
        base = self.git('rev-parse', 'HEAD')
        head = self.commit_files(self.version_manifests('0.1.2'))
        self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')

    def test_manual_auto_semantic_version_filter_uses_tag_blobs_not_worktree(self):
        base = self.commit_files(self.version_manifests('0.1.1'))
        self.git('tag', 'v0.1.1', base)
        self.commit_files(dict(self.version_manifests('0.1.2'), **{'src-tauri/src/commands.rs': 'windows'}))
        (self.repo / 'package.json').write_text('invalid dirty worktree must not be used')
        self.assertEqual(self.select({})['targets'], 'windows')

    def test_unknown_cargo_lock_shape_fails_closed_not_selector_crash(self):
        base = self.commit_files(self.version_manifests('0.1.1'))
        head = self.commit_files({'src-tauri/Cargo.lock': 'version = 4\npackage = [123]\n',
                                  'src-tauri/src/commands.rs': 'windows'})
        self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')

    def test_cli_outputs_exact_boolean_scope_and_untrusted_endpoints_cannot_inject_outputs(self):
        head = self.commit('src-tauri/src/commands.rs', 'windows')
        output = self.repo / '.git/outputs'
        self.select({'before': self.base, 'after': head}, output=output)
        self.assertIn('targets=windows\nandroid=false\nwindows=true\n', output.read_text())
        output.write_text('')
        self.select({'before': 'malformed\nready=true', 'after': head}, output=output)
        self.assertNotIn('\nready=true', output.read_text())

    def test_renamed_documentation_fails_closed(self):
        self.git('mv', 'README.md', 'GUIDE.md')
        self.git('commit', '-qm', 'rename')
        head = self.git('rev-parse', 'HEAD')
        self.assertEqual(self.select({'before': self.base, 'after': head})['targets'], 'both')

    def test_shared_android_windows_docs_and_unknown_paths(self):
        groups = {
            'both': ['src/App.tsx', 'src/platform.ts', 'src-tauri/src/lib.rs', 'src-tauri/Cargo.lock',
                     'src-tauri/Cargo.toml', 'src-tauri/tauri.conf.json', 'package.json', 'package-lock.json',
                     '.github/workflows/build.yml', 'scripts/prepare-release.py', 'scripts/release-targets.py',
                     'new-unclassified-file', 'src-tauri/new-config.json'],
            'android': ['src-tauri/plugins/tauri-plugin-mobile-download/src/lib.rs',
                        'src-tauri/plugins/tauri-plugin-mobile-download/android/consumer-rules.pro',
                        'scripts/prepare-android.mjs', 'scripts/verify-android-release.py',
                        'scripts/verify-apk.py', 'scripts/AndroidReleaseVerifier.java',
                        'scripts/verify-zip-extra-field-constructors.py', 'src-tauri/tauri.android.conf.json',
                        'src-tauri/capabilities/android.json', 'src-tauri/android-signing-certificate.json',
                        'src-tauri/icons/android/test.png'],
            'windows': ['src-tauri/src/updater.rs', 'src-tauri/src/tool_updates/mod.rs',
                        'scripts/prepare-windows-tools.py', 'src-tauri/tauri.windows.conf.json',
                        'src-tauri/nsis/installer.nsi', 'src-tauri/icons/icon.ico'],
            'none': ['docs/ANDROID.md', 'README.md'],
        }
        for expected, paths in groups.items():
            for path in paths:
                base = self.git('rev-parse', 'HEAD')
                head = self.commit(path, 'changed')
                with self.subTest(path=path):
                    self.assertEqual(self.select({'before': base, 'after': head})['targets'], expected)

    def test_pr_uses_base_and_head_not_synthetic_merge_or_last_commit(self):
        self.commit('src-tauri/tauri.android.conf.json', '{}')
        head = self.commit('docs/ANDROID.md', 'docs')
        event = {'pull_request': {'base': {'sha': self.base}, 'head': {'sha': head}}}
        self.assertEqual(self.select(event)['targets'], 'android')
        self.assertEqual(self.select(event)['head'], head)

    def test_merge_push_uses_event_base_and_exact_merge_head(self):
        self.git('checkout', '-qb', 'feature')
        self.commit('src-tauri/src/commands.rs', 'windows')
        self.git('checkout', '-q', '-')
        self.commit('docs/ANDROID.md', 'docs main')
        self.git('merge', '--no-ff', '-qm', 'merge', 'feature')
        head = self.git('rev-parse', 'HEAD')
        self.assertEqual(self.select({'before': self.base, 'after': head})['targets'], 'windows')

    def test_deleted_paths_and_missing_history_fail_closed(self):
        head = self.commit('README.md', 'change')
        for base in ['', '0' * 40, 'f' * 40, 'HEAD^']:
            with self.subTest(base=base):
                self.assertEqual(self.select({'before': base, 'after': head})['targets'], 'both')
        self.git('rm', '-q', 'README.md')
        self.git('commit', '-qm', 'delete docs')
        self.assertEqual(self.select({'before': head, 'after': self.git('rev-parse', 'HEAD')})['targets'], 'both')

    def test_manual_auto_uses_highest_canonical_version_tag_commit(self):
        self.git('tag', 'v0.1.2', self.base)
        android = self.commit('src-tauri/tauri.android.conf.json', '{}')
        self.git('tag', '-a', 'v0.1.3', '-m', 'immutable version source', android)
        self.git('tag', 'latest', self.base)
        self.commit('src-tauri/src/commands.rs', 'windows')
        result = self.select({})
        self.assertEqual(result['targets'], 'windows')
        self.assertEqual(result['base'], android)
        self.assertIn('v0.1.3', result['reason'])

    def test_manual_explicit_modes_and_no_baseline_fallback(self):
        self.assertEqual(self.select({})['targets'], 'both')
        for mode in ['android', 'windows', 'both']:
            with self.subTest(mode=mode):
                self.assertEqual(self.select({}, mode=mode)['targets'], mode)
        # A PR/push must not let an input override the event diff.
        head = self.commit('README.md', 'docs')
        for mode in ['android', 'windows', 'both']:
            self.assertEqual(self.select({'before': self.base, 'after': head}, mode=mode)['targets'], 'none')

    def test_unrelated_manual_tag_fails_closed_and_head_mismatch_fails_closed(self):
        self.git('checkout', '-qb', 'other')
        unrelated = self.commit('README.md', 'other history')
        self.git('tag', 'v9.0.0', unrelated)
        self.git('checkout', '-q', '-')
        head = self.commit('src-tauri/src/commands.rs', 'windows')
        self.assertEqual(self.select({})['targets'], 'both')
        self.assertEqual(self.select({'before': self.base, 'after': unrelated}, head=head)['targets'], 'both')


if __name__ == '__main__':
    unittest.main()
