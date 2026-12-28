"""Post-R8 APK gate for the Commons Compress 1.12 reflective ZIP registry (stdlib only)."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import struct
import sys
import zipfile
import zlib

PREFIX = 'org.apache.commons.compress.archivers.zip.'
# ExtraFieldUtils.<clinit>, Commons Compress 1.12; also confirmed in the original debug DEX.
TARGETS = tuple(PREFIX + name for name in (
    'AsiExtraField', 'X5455_ExtendedTimestamp', 'X7875_NewUnix', 'JarMarker',
    'UnicodePathExtraField', 'UnicodeCommentExtraField', 'Zip64ExtendedInformationExtraField',
    'X000A_NTFS', 'X0014_X509Certificates', 'X0015_CertificateIdForFile',
    'X0016_CertificateIdForCentralDirectory', 'X0017_StrongEncryptionHeader',
    'X0019_EncryptionRecipientCertificateList'))
MAX_DEX = 64 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def selected_mapping(path):
    """Accept a file or one real mapping.txt within four levels of the supplied root."""
    path = path.absolute()
    require('..' not in path.parts, 'mapping path must not traverse outside root')
    require(not any(p.is_symlink() for p in (path, *path.parents)), 'mapping symlink rejected')
    if path.is_file():
        return path
    require(path.is_dir(), 'mapping path must be a regular file or directory')
    root = path.resolve()
    pending, matches, entries = [(root, 0)], [], 0
    while pending:
        directory, depth = pending.pop()
        with os.scandir(directory) as children:
            for child in children:
                entries += 1
                require(entries <= 4096, 'mapping discovery entry count outside bound')
                require(not child.is_symlink(), 'mapping symlink rejected')
                candidate = Path(child.path)
                require(candidate.resolve().is_relative_to(root), 'mapping path outside root')
                if child.is_dir(follow_symlinks=False):
                    require(depth < 3, 'mapping discovery depth outside bound')
                    pending.append((candidate, depth + 1))
                elif child.name == 'mapping.txt':
                    require(child.is_file(follow_symlinks=False), 'mapping must be a regular file')
                    matches.append(candidate)
                    require(len(matches) <= 1, 'expected exactly one mapping.txt under mapping root')
    require(len(matches) == 1, 'expected exactly one mapping.txt under mapping root')
    return matches[0]


def read_mapping(path):
    path = selected_mapping(path)
    require(0 < path.stat().st_size <= 32 * 1024 * 1024, 'mapping size outside bound')
    text = path.read_text(encoding='utf8')
    require(text.endswith('\n'), 'truncated mapping')
    name = r'[^.\s:;\[\]/]+(?:\.[^.\s:;\[\]/]+)*'
    result, current = {}, None
    for line in text.splitlines():
        require(len(line) <= 16384, 'mapping line outside bound')
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if line[0].isspace():
            require(current is not None and re.fullmatch(r'\s+\S.* -> \S+', line), 'malformed mapping member')
            continue
        match = re.fullmatch(f'({name}) -> ({name}):', line)
        if match is None:
            raise ValueError('malformed class mapping')
        current, renamed = match.groups()
        if current in TARGETS:
            require(current not in result, 'duplicate target source mapping')
            result[current] = 'L' + renamed.replace('.', '/') + ';'
    require(set(result) == set(TARGETS), 'mapping missing registered ZIP classes')
    # Unrelated R8 classes may legitimately merge. Only these 13 identities must be distinct.
    require(len(set(result.values())) == 13, 'duplicate target obfuscation mapping')
    return result


class Dex:
    """Only header/ID tables, class_data and constructor metadata; no bytecode decompiler."""
    def __init__(self, data):
        self.b = data
        require(112 <= len(data) <= MAX_DEX and data[:8] in
                [b'dex\n' + v + b'\0' for v in (b'035', b'037', b'038', b'039', b'040')], 'invalid DEX header')
        require(self.u(32) == len(data) and self.u(36) == 112 and self.u(40) == 0x12345678, 'invalid DEX size/endian')
        require(data[12:32] == hashlib.sha1(data[32:]).digest() and
                self.u(8) == zlib.adler32(data[12:]) & 0xffffffff, 'invalid DEX checksum/truncated data')
        self.strings, string_bytes = [], 0
        for off in self.table(56, 4):
            p = self.u(off)
            _, p = self.uleb(p)
            end = data.find(b'\0', p, min(p + 1048576, len(data)))
            require(end >= p, 'unterminated DEX string')
            string_bytes += end - p
            require(string_bytes <= MAX_DEX, 'DEX string data outside bound')
            self.strings.append(data[p:end])
        self.types = [self.at(self.strings, self.u(o)) for o in self.table(64, 4)]
        self.protos = []
        for off in self.table(72, 12):
            return_type, args = self.at(self.types, self.u(off + 4)), self.u(off + 8)
            if args:
                self.span(args + 4, self.u(args) * 2)
            self.protos.append(return_type == b'V' and (not args or self.u(args) == 0))
        self.methods = [(self.at(self.types, self.h(o)), self.at(self.protos, self.h(o + 2)),
                         self.at(self.strings, self.u(o + 4))) for o in self.table(88, 8)]
        self.classes = {}
        for off in self.table(96, 32):
            name = self.at(self.types, self.u(off))
            require(name not in self.classes, 'duplicate DEX class')
            self.classes[name] = (self.u(off + 4), self.u(off + 24))

    def span(self, off, size):
        require(0 <= off <= len(self.b) and 0 <= size <= len(self.b) - off, 'DEX offset outside data')

    def u(self, off):
        self.span(off, 4)
        return struct.unpack_from('<I', self.b, off)[0]

    def h(self, off):
        self.span(off, 2)
        return struct.unpack_from('<H', self.b, off)[0]

    def table(self, header, width):
        count, off = self.u(header), self.u(header + 4)
        require(count <= (1048576 if header == 56 else 65536), 'DEX table count outside bound')
        require(not count or off >= 112, 'invalid DEX table offset')
        self.span(off, count * width)
        return range(off, off + count * width, width)

    @staticmethod
    def at(items, index):
        require(0 <= index < len(items), 'invalid DEX index')
        return items[index]

    def uleb(self, p):
        value = 0
        for i in range(5):
            self.span(p, 1)
            byte = self.b[p]
            p += 1
            require(i != 4 or byte < 16, 'invalid DEX ULEB128')
            value |= (byte & 127) << (7 * i)
            if byte < 128:
                return value, p
        raise ValueError('unterminated DEX ULEB128')

    def public_noarg(self, name):
        flags, p = self.classes[name]
        if not p or not flags & 1 or flags & (0x200 | 0x400):
            return False
        counts = []
        for _ in range(4):
            count, p = self.uleb(p)
            counts.append(count)
        require(sum(counts) <= len(self.b) // 2, 'DEX class_data count outside bound')
        for _ in range(counts[0] + counts[1]):
            _, p = self.uleb(p)
            _, p = self.uleb(p)
        found = None
        seen = set()
        for kind, count in enumerate(counts[2:]):
            index = 0
            for _ in range(count):
                delta, p = self.uleb(p)
                index += delta
                access, p = self.uleb(p)
                code, p = self.uleb(p)
                owner, noarg_void, method = self.at(self.methods, index)
                require(owner == name and index not in seen, 'invalid/duplicate encoded method')
                seen.add(index)
                if method == b'<init>' and noarg_void:
                    require(found is None, 'duplicate no-arg constructor')
                    require(kind == 0, 'constructor must be a direct method')
                    require(code >= 112 and code % 4 == 0 and self.u(code + 12) > 0, 'invalid constructor code')
                    self.span(code, 16 + 2 * self.u(code + 12))
                    found = bool(access & 1 and access & 0x10000 and not access & (2 | 4 | 8 | 0x100 | 0x400))
        return bool(found)


def verify(apk, mapping):
    targets = read_mapping(mapping)
    require(0 < apk.stat().st_size <= 512 * 1024 * 1024, 'APK size outside bound')
    found, missing = set(), []
    with zipfile.ZipFile(apk) as archive:
        dexes = [i for i in archive.infolist() if re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex', i.filename)]
        require(len(archive.infolist()) <= 4096 and 1 <= len(dexes) <= 16 and
                sum(i.file_size for i in dexes) <= 128 * 1024 * 1024, 'APK DEX count/size outside bound')
        require(len({i.filename for i in dexes}) == len(dexes), 'duplicate APK DEX entry')
        for info in dexes:
            require(112 <= info.file_size <= MAX_DEX, 'DEX size outside bound')
            dex = Dex(archive.read(info))
            for source, renamed in targets.items():
                name = renamed.encode('ascii')
                if name in dex.classes:
                    require(source not in found, 'registered class appears in multiple DEX files')
                    found.add(source)
                    if not dex.public_noarg(name):
                        missing.append(source)
    absent = set(TARGETS) - found
    require(not absent, 'missing DEX classes: ' + ', '.join(sorted(absent)))
    require(not missing, f'{len(missing)}/13 missing public ()V constructors: ' + ', '.join(missing))
    return targets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apk', required=True, type=Path)
    parser.add_argument('--mapping', required=True, type=Path,
                        help='actual R8 mapping file or outputs/mapping root containing exactly one mapping.txt')
    args = parser.parse_args()
    try:
        targets = verify(args.apk, args.mapping)
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError) as error:
        print(f'ZIP constructor gate FAILED: {error}', file=sys.stderr)
        return 1
    print('ZIP constructor gate: 13/13 public ()V constructors retained in APK')
    for source, renamed in targets.items():
        print(f'{source} -> {renamed}: public <init>()V')
    return 0


if __name__ == '__main__':
    sys.exit(main())
