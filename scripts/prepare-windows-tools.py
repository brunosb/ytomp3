"""Prepare official Windows tools without embedding credentials or executing media jobs.

The signed upstream manifest is retained for the Rust verification/tests; this
transport gate also checks SHA256 before making any downloaded code available.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.request

API = 'https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest'
QUICKJS_URL = 'https://github.com/quickjs-ng/quickjs/releases/download/v0.16.2/qjs-windows-x86_64.exe'
QUICKJS_SHA256 = '7b27412de844403545bd151fbe49191b4d5b91a9e15b5db7c863fea54639a82b'


def fetch(url: str, limit: int) -> bytes:
    deadline = time.monotonic() + 120
    request = urllib.request.Request(url, headers={'User-Agent': 'YToMP3-build'})
    chunks = []
    size = 0
    with urllib.request.urlopen(request, timeout=20) as response:
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError('Runtime download exceeded time limit')
            chunk = response.read(min(65536, limit + 1 - size))
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise ValueError('Runtime download exceeded size limit')
            chunks.append(chunk)
    return b''.join(chunks)


def expected_hash(manifest: bytes) -> str:
    hashes = []
    for line in manifest.decode('utf8').splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip('*') == 'yt-dlp.exe':
            hashes.append(parts[0])
    if len(hashes) != 1 or not re.fullmatch(r'[a-fA-F0-9]{64}', hashes[0]):
        raise ValueError('Invalid official yt-dlp checksum manifest')
    return hashes[0].lower()


def prepare(root: Path, download=fetch) -> str:
    release = json.loads(download(API, 1024 * 1024))
    version = release.get('tag_name', '')
    if not isinstance(version, str) or not re.fullmatch(r'[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}', version):
        raise ValueError('Invalid upstream stable version')
    base = f'https://github.com/yt-dlp/yt-dlp/releases/download/{version}'
    sums = download(base + '/SHA2-256SUMS', 65536)
    signature = download(base + '/SHA2-256SUMS.sig', 65536)
    executable = download(base + '/yt-dlp.exe', 100 * 1024 * 1024)
    if hashlib.sha256(executable).hexdigest() != expected_hash(sums):
        raise ValueError('yt-dlp checksum mismatch')
    quickjs = download(QUICKJS_URL, 20 * 1024 * 1024)
    if hashlib.sha256(quickjs).hexdigest() != QUICKJS_SHA256:
        raise ValueError('QuickJS checksum mismatch')
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='runtime-stage-', dir=root) as folder:
        staging = Path(folder)
        files = {
            'yt-dlp.exe': executable,
            'yt-dlp.version': version.encode('ascii'),
            'SHA2-256SUMS': sums,
            'SHA2-256SUMS.sig': signature,
            'qjs.exe': quickjs,
        }
        for name, data in files.items():
            (staging / name).write_bytes(data)
        for name in files:
            os.replace(staging / name, root / name)
    print(f'Prepared yt-dlp {version} and pinned QuickJS-NG 0.16.2; SHA256 transport checks passed.')
    return version


if __name__ == '__main__':
    prepare(Path(__file__).resolve().parents[1] / 'src-tauri' / 'bin')
