"""Do not replace release assets when an existing version tags different code."""
import argparse
import re
import subprocess


def validate(lines: str, version: str, commit: str) -> None:
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version) or not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Invalid release identity')
    refs = dict((ref, sha) for sha, ref in (line.split() for line in lines.splitlines() if line.strip()))
    tag = f'refs/tags/v{version}'
    existing = refs.get(tag + '^{}', refs.get(tag))
    if existing is not None and existing != commit:
        raise ValueError('This version already tags different source; bump the application version before publishing')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    validate('', args.version, args.commit)
    tag = f'refs/tags/v{args.version}'
    result = subprocess.run(['git', 'ls-remote', '--exit-code', 'origin', tag, tag + '^{}'], capture_output=True, text=True, timeout=30)
    if result.returncode not in (0, 2):
        raise RuntimeError('Cannot verify existing release tag: ' + result.stderr.strip())
    validate(result.stdout, args.version, args.commit)
    print('Release tag is absent or matches the exact tested source.')
