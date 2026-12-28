"""Select native release targets from exact event Git endpoints (stdlib + Git)."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

SHA = re.compile(r'[a-f0-9]{40}')
VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
VERSION_MANIFESTS = {'package.json', 'package-lock.json', 'src-tauri/Cargo.toml',
                     'src-tauri/Cargo.lock', 'src-tauri/tauri.conf.json'}


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE).decode('utf8')


def classify(path):
    # All unclassified files, shared code/dependencies and release orchestration
    # remain both. Keep platform exceptions narrow and auditable.
    if path == 'README.md' or (path.startswith('docs/') and path.endswith('.md')):
        return set()
    if (path.startswith(('src-tauri/plugins/tauri-plugin-mobile-download/', 'src-tauri/icons/android/'))
            or path in {'src-tauri/tauri.android.conf.json', 'src-tauri/capabilities/android.json',
                        'src-tauri/android-signing-certificate.json', 'scripts/prepare-android.mjs',
                        'scripts/android-sdk-package.py', 'scripts/apk-signing-certificates.py',
                        'scripts/build-android-release.py', 'scripts/verify-android-release.py',
                        'scripts/verify-apk.py', 'scripts/AndroidReleaseVerifier.java',
                        'scripts/verify-zip-extra-field-constructors.py'}):
        return {'android'}
    if (path.startswith(('src-tauri/src/tool_updates/', 'src-tauri/nsis/', 'src-tauri/bin/'))
            or path in {'src-tauri/src/commands.rs', 'src-tauri/src/updater.rs',
                        'src-tauri/tauri.windows.conf.json', 'src-tauri/icons/icon.ico',
                        'scripts/prepare-windows-tools.py'}):
        return {'windows'}
    return {'android', 'windows'}


def version_only(repo, base, head, path):
    """Ignore only app version fields; preserve all dependencies/configuration."""
    normalized, versions = [], []
    for revision in (base, head):
        blob = git(repo, 'show', f'{revision}:{path}')
        data = tomllib.loads(blob) if path.endswith(('.toml', '.lock')) else json.loads(blob)
        fields = []
        if path == 'src-tauri/Cargo.lock':
            if data['version'] != 4:
                raise ValueError('Unknown Cargo lock schema')
            roots = [package for package in data['package'] if package.get('name') == 'ytomp3']
            if len(roots) != 1 or 'source' in roots[0]:
                raise ValueError('Expected exactly one local ytomp3 root package')
            fields.append(roots[0])
        elif path == 'src-tauri/Cargo.toml':
            if data['package']['name'] != 'ytomp3':
                raise ValueError('Unknown Cargo package identity')
            fields.append(data['package'])
        else:
            if path != 'src-tauri/tauri.conf.json' and data['name'] != 'ytomp3':
                raise ValueError('Unknown npm package identity')
            fields.append(data)
            if path == 'package-lock.json':
                if data['lockfileVersion'] != 3:
                    raise ValueError('Unknown npm lock schema')
                fields.append(data['packages'][''])
            elif path == 'src-tauri/tauri.conf.json' and not isinstance(data['identifier'], str):
                raise ValueError('Unknown Tauri identity')
        removed = [field.pop('version') for field in fields]
        if any(not isinstance(value, str) or not VERSION.fullmatch(value) for value in removed):
            raise ValueError('Invalid application version field')
        if len(set(removed)) != 1:
            raise ValueError('Contradictory application versions')
        versions.append(removed)
        normalized.append(data)
    return versions[0] != versions[1] and normalized[0] == normalized[1]


def select(repo, event_name, event, mode, head):
    base = None
    targets = {'android', 'windows'}
    reason = 'conservative fallback: ambiguous or unavailable Git history'
    try:
        if mode not in ('auto', 'both', 'android', 'windows'):
            raise ValueError('Unknown target mode')
        if event_name == 'workflow_dispatch' and mode != 'auto':
            targets = {'android', 'windows'} if mode == 'both' else {mode}
            return dict(targets=mode, android='android' in targets, windows='windows' in targets,
                        base=None, head=head, reason='explicit manual selection')
        expected_head = head
        if event_name == 'push':
            base, head = event['before'], event['after']
            reason = 'exact push before/after diff'
        elif event_name == 'pull_request':
            base = event['pull_request']['base']['sha']
            head = event['pull_request']['head']['sha']
            reason = 'exact PR base/head diff'
        elif event_name == 'workflow_dispatch':
            tags = [tag for tag in git(repo, 'tag', '--list', 'v*').splitlines()
                    if re.fullmatch(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', tag)]
            tag = max(tags, key=lambda value: tuple(map(int, value[1:].split('.'))))
            base = git(repo, 'rev-parse', f'refs/tags/{tag}^{{commit}}').strip()
            git(repo, 'merge-base', '--is-ancestor', base, head)
            reason = f'exact immutable version tag {tag} source diff'
        else:
            raise ValueError('Unsupported event')
        if (not isinstance(base, str) or not isinstance(head, str) or not SHA.fullmatch(base)
                or not SHA.fullmatch(head) or base == '0' * 40 or head != expected_head
                or git(repo, 'rev-parse', 'HEAD').strip() != head):
            raise ValueError('Invalid or mismatching event endpoints')
        for revision in (base, head):
            git(repo, 'cat-file', '-e', revision + '^{commit}')
        fields = git(repo, 'diff', '--name-status', '-z', '--no-renames', base, head, '--').split('\0')
        if fields[-1] != '' or len(fields) % 2 != 1:
            raise ValueError('Malformed Git diff')
        targets = set()
        version_changed = False
        for index in range(0, len(fields) - 1, 2):
            status, path = fields[index:index + 2]
            if status == 'M' and path in VERSION_MANIFESTS and version_only(repo, base, head, path):
                version_changed = True
                continue
            targets |= classify(path) if status in ('A', 'M') else {'android', 'windows'}
        if version_changed and not targets:
            targets = {'android', 'windows'}  # A new app version alone is not a docs-only run.
    except (KeyError, AttributeError, TypeError, ValueError, OSError, subprocess.SubprocessError, UnicodeError):
        targets = {'android', 'windows'}
        reason = 'conservative fallback: ambiguous or unavailable Git history'
        base = base if isinstance(base, str) and SHA.fullmatch(base) else None
        head = head if isinstance(head, str) and SHA.fullmatch(head) else None
    scope = 'both' if len(targets) == 2 else next(iter(targets), 'none')
    return dict(targets=scope, android='android' in targets, windows='windows' in targets,
                base=base, head=head, reason=reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path('.'))
    parser.add_argument('--event-name', required=True)
    parser.add_argument('--event-path', type=Path, required=True)
    parser.add_argument('--head', required=True)
    parser.add_argument('--targets', choices=['auto', 'both', 'android', 'windows'], default='auto')
    args = parser.parse_args()
    try:
        event = json.loads(args.event_path.read_text(encoding='utf8'))
    except (OSError, ValueError):
        event = {}
    result = select(args.repo, args.event_name, event, args.targets, args.head)
    print(json.dumps(result))
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as stream:
            for key, value in result.items():
                stream.write(f'{key}={json.dumps(value) if isinstance(value, bool) else value or ""}\n')


if __name__ == '__main__':
    main()
