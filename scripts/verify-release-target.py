"""Do not replace release assets when an existing version tags different code."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.request


def validate(lines: str, version: str, commit: str) -> None:
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version) or not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Invalid release identity')
    refs = dict((ref, sha) for sha, ref in (line.split() for line in lines.splitlines() if line.strip()))
    tag = f'refs/tags/v{version}'
    existing = refs.get(tag + '^{}', refs.get(tag))
    if existing is not None and existing != commit:
        raise ValueError('This version already tags different source; bump the application version before publishing')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward an Authorization header, even to another API URL.


def verify_assets(repository: str, version: str, assets: Path) -> None:
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}', repository) or repository.split('/')[-1] in ('.', '..'):
        raise ValueError('Expected exact GitHub owner/repository identifier')
    token = os.environ.get('GITHUB_TOKEN', '')
    if not token or any(character.isspace() for character in token):
        raise ValueError('GITHUB_TOKEN is required for release verification')
    staged_paths = list(assets.iterdir())
    if not staged_paths or any(path.is_symlink() or not path.is_file() for path in staged_paths):
        raise ValueError('Expected nonempty staged release assets containing only regular files')
    staged = {path.name for path in staged_paths}
    base = f'https://api.github.com/repos/{repository}'
    opener = urllib.request.build_opener(NoRedirect())
    missing = object()

    def get(path, allow_missing=False):
        request = urllib.request.Request(base + path, headers={
            'Authorization': 'Bearer ' + token,
            'Accept': 'application/vnd.github+json',
        })
        try:
            with opener.open(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if allow_missing and error.code == 404:
                return missing
            raise RuntimeError(f'Cannot verify GitHub release state (HTTP {error.code})') from None
        except (OSError, ValueError):
            raise RuntimeError('Cannot verify GitHub release state (network or invalid response)') from None

    repo = get('')  # A release 404 alone cannot establish access to a private repository.
    if (not isinstance(repo, dict) or not isinstance(repo.get('full_name'), str)
            or repo['full_name'].lower() != repository.lower()):
        raise ValueError('Invalid GitHub repository response')
    release = get(f'/releases/tags/v{version}', allow_missing=True)
    if release is missing:
        # Metadata access is not enough: prove the releases endpoint is accessible too.
        releases = get('/releases?per_page=1')
        if (not isinstance(releases, list) or len(releases) > 1 or any(
                not isinstance(item, dict) or type(item.get('id')) is not int or item['id'] <= 0
                or not isinstance(item.get('tag_name'), str) or item['tag_name'] == f'v{version}'
                for item in releases)):
            raise ValueError('Invalid or contradictory GitHub releases response')
        return
    if (not isinstance(release, dict) or type(release.get('id')) is not int or release['id'] <= 0
            or release.get('tag_name') != f'v{version}'):
        raise ValueError('Invalid GitHub release identity response')
    seen_ids, seen_names = set(), set()
    # Read until an actual empty page; embedded assets/counts and short pages cannot truncate the check.
    for page in range(1, 101):
        existing = get(f'/releases/{release["id"]}/assets?per_page=100&page={page}')
        if not isinstance(existing, list) or len(existing) > 100:
            raise ValueError('Invalid GitHub release asset page response')
        if not existing:
            return
        for asset in existing:
            if (not isinstance(asset, dict) or type(asset.get('id')) is not int or asset['id'] <= 0
                    or not isinstance(asset.get('name'), str)):
                raise ValueError('Invalid GitHub release asset response')
            if asset['id'] in seen_ids or asset['name'] in seen_names:
                raise ValueError('Invalid release asset pagination: duplicate asset identity')
            seen_ids.add(asset['id'])
            seen_names.add(asset['name'])
            if asset['name'] not in staged:
                raise ValueError('Existing release contains assets outside the staged publication scope')
    raise ValueError('Release asset pagination exceeded its safety bound')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--assets', type=Path, default=Path('release-assets'))
    args = parser.parse_args()
    validate('', args.version, args.commit)
    tag = f'refs/tags/v{args.version}'
    result = subprocess.run(['git', 'ls-remote', '--exit-code', 'origin', tag, tag + '^{}'], capture_output=True, text=True, timeout=30)
    if result.returncode not in (0, 2):
        raise RuntimeError('Cannot verify existing release tag: ' + result.stderr.strip())
    validate(result.stdout, args.version, args.commit)
    verify_assets(os.environ.get('GITHUB_REPOSITORY', ''), args.version, args.assets)
    print('Release tag matches the tested source and existing assets match the staged scope, or release is absent.')
