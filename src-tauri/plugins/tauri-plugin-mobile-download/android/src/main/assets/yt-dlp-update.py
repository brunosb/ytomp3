#!/usr/bin/env python3
"""Prepare the official stable Python zipapp. NEVER install or modify the live path.

Runs as a child of the service's owned/cancellable process group. Kotlin supplies
an outer wall-clock deadline, probes the candidate with the packaged Python,
then atomically installs it only after the entire preparation process exits.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request
import zipfile

LATEST = 'https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest'
RELEASES = 'https://github.com/yt-dlp/yt-dlp/releases/download/'
MAX_METADATA = 2 * 1024 * 1024
MAX_MANIFEST = 512 * 1024
MAX_ZIPAPP = 32 * 1024 * 1024


class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if (target.scheme != 'https' or target.username or target.password
                or target.hostname not in {'github.com', 'api.github.com',
                    'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
                or target.port not in (None, 443)):
            raise ValueError('Untrusted release redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit):
    request = urllib.request.Request(url, headers={
        'User-Agent': 'YTOMP3-Android-updater',
        'Cache-Control': 'no-cache',
        'Accept': 'application/vnd.github+json' if url == LATEST else 'application/octet-stream',
    })
    with urllib.request.build_opener(OfficialRedirect()).open(request, timeout=10) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Release response exceeds size limit')
    return data


def prepare(live, candidate, get=fetch):
    release = json.loads(get(LATEST, MAX_METADATA))
    version = release['tag_name']
    if (release.get('draft') is not False or release.get('prerelease') is not False
            or not isinstance(version, str) or not re.fullmatch(r'\d{4}\.\d{2}\.\d{2}(?:\.\d+)?', version)):
        raise ValueError('GitHub did not return a stable release')
    manifest = get(RELEASES + version + '/SHA2-256SUMS', MAX_MANIFEST).decode('utf-8')
    matches = re.findall(r'^([a-fA-F0-9]{64})\s+\*?yt-dlp\s*$', manifest, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous official yt-dlp SHA-256')
    expected = matches[0].lower()
    assets = [asset for asset in release.get('assets', []) if asset.get('name') == 'yt-dlp']
    if len(assets) != 1:
        raise ValueError('Missing or ambiguous official portable yt-dlp asset')
    api_digest = assets[0].get('digest')
    if api_digest is not None and api_digest != 'sha256:' + expected:
        raise ValueError('GitHub asset digest disagrees with official SHA-256 manifest')
    with live.open('rb') as installed:
        current = hashlib.file_digest(installed, hashlib.sha256).hexdigest()
    if current == expected:
        return version
    binary = get(RELEASES + version + '/yt-dlp', MAX_ZIPAPP)
    if hashlib.sha256(binary).hexdigest() != expected:
        raise ValueError('Official yt-dlp SHA-256 mismatch')
    with zipfile.ZipFile(io.BytesIO(binary)) as archive:
        if '__main__.py' not in archive.namelist():
            raise ValueError('Official asset is not a Python zipapp')
        entry = archive.getinfo('yt_dlp/version.py')
        if entry.file_size > 64 * 1024:
            raise ValueError('Invalid zipapp version metadata size')
        text = archive.read(entry).decode('utf-8')
        found = re.search(r'''(?m)^__version__\s*=\s*['"]([^'"]+)['"]\s*$''', text)
        if found is None or found[1] != version:
            raise ValueError('Zipapp version does not match latest stable release')
    # Exclusive create: a stale/foreign candidate must never be silently reused.
    with candidate.open('xb') as output:
        output.write(binary)
        output.flush()
        os.fsync(output.fileno())
    return version


def main():
    live, candidate = map(Path, sys.argv[1:])
    version = prepare(live, candidate)
    print('__MD_LATEST__' + version, flush=True)


if __name__ == '__main__':
    main()
