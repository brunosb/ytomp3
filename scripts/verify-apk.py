"""Inspect a real CI APK's packaging; this does not prove device execution."""
import argparse
import hashlib
import json
import pathlib
import struct
import zipfile


def inspect_apk(apk: pathlib.Path) -> dict:
    with zipfile.ZipFile(apk) as archive:
        names = archive.namelist()
        if archive.testzip() is not None:
            raise ValueError('APK archive is corrupt')
        if 'AndroidManifest.xml' not in names:
            raise ValueError('AndroidManifest.xml missing')
        if any(name.lower().endswith('.exe') for name in names):
            raise ValueError('Windows executable found inside Android APK')
        libraries = sorted(name for name in names if name.startswith('lib/arm64-v8a/'))
        executables = ['libytomp3_lib.so', 'libpython.so', 'libqjs.so', 'libffmpeg.so', 'libffprobe.so']
        containers = ['libpython.zip.so', 'libffmpeg.zip.so']
        for component in executables + containers:
            name = 'lib/arm64-v8a/' + component
            if name not in names:
                raise ValueError(f'Missing ARM64 runtime: {component}')
            with archive.open(name) as stream:
                header = stream.read(64)
                if component in executables:
                    if (len(header) < 64 or header[:6] != b'\x7fELF\x02\x01'
                            or int.from_bytes(header[18:20], 'little') != 183):
                        raise ValueError(f'Not an ARM64 little-endian ELF executable: {component}')
                    offset = struct.unpack_from('<Q', header, 32)[0]
                    entry_size, count = struct.unpack_from('<HH', header, 54)
                    if entry_size != 56 or not 1 <= count <= 128 or offset + count * entry_size > archive.getinfo(name).file_size:
                        raise ValueError(f'Invalid ELF program headers: {component}')
                    stream.seek(offset)
                    program = stream.read(entry_size * count)
                    loads = [struct.unpack_from('<IIQQQQQQ', program, i * entry_size)
                             for i in range(count)
                             if struct.unpack_from('<I', program, i * entry_size)[0] == 1]
                    if not loads or any(segment[7] < 16384 or segment[2] % 16384 != segment[3] % 16384 for segment in loads):
                        raise ValueError(f'Native library is not aligned for 16 KiB pages: {component}')
                elif not header.startswith(b'PK\x03\x04'):
                    raise ValueError(f'Not a ZIP runtime data container: {component}')
    digest = hashlib.sha256()
    with apk.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return {
        'path': str(apk),
        'bytes': apk.stat().st_size,
        'sha256': digest.hexdigest(),
        'architecture': 'arm64-v8a',
        'entry_count': len(names),
        'native_libraries': libraries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=pathlib.Path)
    args = parser.parse_args()
    apks = sorted(args.path.rglob('*.apk')) if args.path.is_dir() else [args.path]
    if not apks:
        parser.error('No APK was produced')
    for apk in apks:
        print(json.dumps(inspect_apk(apk), indent=2))


if __name__ == '__main__':
    main()
