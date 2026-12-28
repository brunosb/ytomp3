"""Small inert DEX fixtures; optional historic APKs are never downloaded."""
import hashlib
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/verify-zip-extra-field-constructors.py'
PREFIX = 'org.apache.commons.compress.archivers.zip.'
# Commons Compress 1.12 ExtraFieldUtils static registry, in registration order.
NAMES = ('AsiExtraField', 'X5455_ExtendedTimestamp', 'X7875_NewUnix', 'JarMarker',
         'UnicodePathExtraField', 'UnicodeCommentExtraField', 'Zip64ExtendedInformationExtraField',
         'X000A_NTFS', 'X0014_X509Certificates', 'X0015_CertificateIdForFile',
         'X0016_CertificateIdForCentralDirectory', 'X0017_StrongEncryptionHeader',
         'X0019_EncryptionRecipientCertificateList')
TARGETS = tuple(PREFIX + name for name in NAMES)


def uleb(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    return result + bytes([value])


def dex_fixture(names, flags=0x10001, omit=None, class_flags=1):
    """Only class definitions and inert return-void constructors, no SDK needed."""
    strings = sorted({'L' + name.replace('.', '/') + ';' for name in names} | {'V', '<init>'})
    types = sorted([s for s in strings if s != '<init>'], key=strings.index)
    descriptors = ['L' + name.replace('.', '/') + ';' for name in names]
    descriptors.sort(key=types.index)
    string_off, type_off = 112, 112 + 4 * len(strings)
    proto_off = type_off + 4 * len(types)
    method_off, class_off = proto_off + 12, proto_off + 12 + 8 * len(names)
    data_off = class_off + 32 * len(names)
    b = bytearray(data_off)
    string_offsets = []
    for s in strings:
        string_offsets.append(len(b))
        b += uleb(len(s)) + s.encode() + b'\0'
    class_data = []
    for i, desc in enumerate(descriptors):
        while len(b) % 4:
            b.append(0)
        code = len(b)
        b += struct.pack('<4H2I H', 1, 1, 0, 0, 0, 1, 0x0e)
        class_data.append(len(b))
        if desc == omit:
            b += b'\0\0\0\0'
        else:
            b += b'\0\0\1\0' + uleb(i) + uleb(flags) + uleb(code)
    b[:8] = b'dex\n035\0'
    struct.pack_into('<20I', b, 32, len(b), 112, 0x12345678, 0, 0, 0,
                     len(strings), string_off, len(types), type_off, 1, proto_off,
                     0, 0, len(names), method_off, len(names), class_off, len(b) - data_off, data_off)
    for i, off in enumerate(string_offsets):
        struct.pack_into('<I', b, string_off + 4 * i, off)
    for i, t in enumerate(types):
        struct.pack_into('<I', b, type_off + 4 * i, strings.index(t))
    struct.pack_into('<3I', b, proto_off, strings.index('V'), types.index('V'), 0)
    for i, desc in enumerate(descriptors):
        struct.pack_into('<HHI', b, method_off + 8 * i, types.index(desc), 0, strings.index('<init>'))
        struct.pack_into('<8I', b, class_off + 32 * i, types.index(desc), class_flags,
                         0xffffffff, 0, 0xffffffff, 0, class_data[i], 0)
    b[12:32] = hashlib.sha1(b[32:]).digest()
    struct.pack_into('<I', b, 8, zlib.adler32(b[12:]) & 0xffffffff)
    return bytes(b)


class ZipExtraFieldsTests(unittest.TestCase):
    def invoke(self, dex=None, mapping=None, apk_path=None, mapping_path=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if apk_path is None:
                apk_path = root / 'release.apk'
                with zipfile.ZipFile(apk_path, 'w') as archive:
                    archive.writestr('classes.dex', dex if dex is not None else dex_fixture(self.renamed))
            if mapping_path is None:
                mapping_path = root / 'mapping.txt'
                mapping_path.write_text(mapping if mapping is not None else self.mapping)
            return subprocess.run([sys.executable, str(SCRIPT), '--apk', str(apk_path),
                                   '--mapping', str(mapping_path)], capture_output=True, text=True)

    def setUp(self):
        self.renamed = ['fixture.F' + str(i) for i in range(13)]
        self.mapping = ''.join(f'{source} -> {target}:\n' for source, target in zip(TARGETS, self.renamed))

    def test_release_gate_checks_all_thirteen_source_identities_after_renaming(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('13/13', result.stdout)
        for source in TARGETS:
            self.assertIn(source, result.stdout)


    def test_mapping_root_selects_exactly_one_generated_variant_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'outputs/mapping'
            root.mkdir(parents=True)
            missing = self.invoke(mapping_path=root)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn('exactly one mapping.txt', missing.stderr)
            for variant in ('universalRelease', 'arm64Release'):
                with self.subTest(variant=variant):
                    mapping = root / variant / 'mapping.txt'
                    mapping.parent.mkdir()
                    mapping.write_text(self.mapping)
                    (mapping.parent / 'seeds.txt').write_text('not a mapping\n')
                    result = self.invoke(mapping_path=root)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('13/13', result.stdout)
                    second = root / 'otherRelease/mapping.txt'
                    second.parent.mkdir()
                    second.write_text(self.mapping)
                    ambiguous = self.invoke(mapping_path=root)
                    self.assertNotEqual(ambiguous.returncode, 0)
                    self.assertIn('exactly one mapping.txt', ambiguous.stderr)
                    second.unlink()
                    second.parent.rmdir()
                    mapping.unlink()

    def test_mapping_discovery_rejects_symlinks_in_files_directories_and_ancestors(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            outside = base / 'outside'
            outside.mkdir()
            (outside / 'mapping.txt').write_text(self.mapping)
            root = base / 'mapping'
            root.mkdir()
            link = root / 'mapping.txt'
            link.symlink_to(outside / 'mapping.txt')
            for path in (link, root):
                result = self.invoke(mapping_path=path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('symlink', result.stderr)
            link.unlink()
            link = root / 'variant'
            link.symlink_to(outside, target_is_directory=True)
            for path in (root, link, link / 'mapping.txt'):
                result = self.invoke(mapping_path=path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('symlink', result.stderr)

    def test_mapping_discovery_is_depth_and_entry_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mapping = root / 'one/two/three/mapping.txt'
            mapping.parent.mkdir(parents=True)
            mapping.write_text(self.mapping)
            result = self.invoke(mapping_path=root)
            self.assertEqual(result.returncode, 0, result.stderr)
            mapping.unlink()
            deep = mapping.parent / 'four'
            deep.mkdir()
            (deep / 'mapping.txt').write_text(self.mapping)
            result = self.invoke(mapping_path=root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('depth outside bound', result.stderr)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'mapping.txt').write_text(self.mapping)
            for i in range(4096):
                (root / f'ignored-{i}.txt').touch()
            result = self.invoke(mapping_path=root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('entry count outside bound', result.stderr)

    def test_mapping_size_bound_applies_to_direct_and_discovered_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mapping = root / 'mapping.txt'
            for size in (0, 32 * 1024 * 1024 + 1):
                with mapping.open('wb') as stream:
                    stream.truncate(size)
                for path in (mapping, root):
                    result = self.invoke(mapping_path=path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('mapping size outside bound', result.stderr)

    def test_missing_or_private_constructor_fails_even_with_other_public_constructors(self):
        for data in (dex_fixture(self.renamed, omit='Lfixture/F0;'),
                     dex_fixture(self.renamed, flags=0x10002), dex_fixture(self.renamed, flags=0x10009),
                     dex_fixture(self.renamed, class_flags=0x401)):
            with self.subTest(dex_sha256=hashlib.sha256(data).hexdigest()):
                result = self.invoke(dex=data)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('ZIP constructor gate FAILED', result.stderr)

    def test_source_identity_cannot_be_replaced_by_a_constructor_count(self):
        renamed = self.renamed[:-1] + ['fixture.Unrelated']
        result = self.invoke(dex=dex_fixture(renamed))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing DEX classes', result.stderr)

    def test_target_mapping_is_required_unique_and_complete(self):
        for mapping in ('', self.mapping[:-1], self.mapping.replace('fixture.F12', 'fixture.F0'),
                        self.mapping + f'{TARGETS[0]} -> fixture.Other:\n',
                        '\n'.join(self.mapping.splitlines()[:-1]) + '\n',
                        self.mapping + 'not a mapping\n', self.mapping + '    unfinished ->\n'):
            with self.subTest(mapping=mapping[-100:]):
                result = self.invoke(mapping=mapping)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('mapping', result.stderr)

    def test_unrelated_r8_class_merging_is_allowed(self):
        result = self.invoke(mapping=self.mapping + 'other.One -> a:\nother.-$$Lambda$Two -> a:\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_malformed_or_truncated_dex_fails_closed(self):
        original = dex_fixture(self.renamed)
        for data in (b'', original[:111], original[:-1], b'bad magic' + original[9:]):
            with self.subTest(size=len(data)):
                result = self.invoke(dex=data)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('ZIP constructor gate FAILED', result.stderr)
        # Valid checksum but invalid ID-table offset must still fail, without a traceback.
        data = bytearray(original)
        struct.pack_into('<I', data, 60, len(data) + 4)
        data[12:32] = hashlib.sha1(data[32:]).digest()
        struct.pack_into('<I', data, 8, zlib.adler32(data[12:]) & 0xffffffff)
        result = self.invoke(dex=bytes(data))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DEX offset', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_truncated_uleb_is_bounded(self):
        spec = importlib.util.spec_from_file_location('zip_gate', SCRIPT)
        assert spec is not None and spec.loader is not None
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        dex = gate.Dex.__new__(gate.Dex)
        for data in (b'\x80', b'\xff' * 5, b'\x80' * 100):
            dex.b = data
            with self.assertRaises(ValueError):
                dex.uleb(0)

    def test_missing_mapping_file_fails_closed(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--apk', str(SCRIPT),
                                 '--mapping', str(ROOT / 'no-such-mapping.txt')], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('ZIP constructor gate FAILED', result.stderr)

    def test_multidex_targets_are_checked_and_duplicate_definitions_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / 'release.apk'
            with zipfile.ZipFile(apk, 'w') as archive:
                archive.writestr('classes.dex', dex_fixture(self.renamed[:6]))
                archive.writestr('classes2.dex', dex_fixture(self.renamed[6:]))
            result = self.invoke(apk_path=apk)
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(apk, 'a') as archive:
                archive.writestr('classes3.dex', dex_fixture(self.renamed[:1]))
            result = self.invoke(apk_path=apk)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('multiple DEX', result.stderr)

    @unittest.skipUnless(Path('/opt/data/artifacts/ytomp3/v0.1.3/YToMP3-Android-arm64.apk').is_file(),
                         'historic APK is optional local evidence, never fetched by tests')
    def test_actual_old_release_is_red_with_explicit_reconstructed_baseline_mapping(self):
        apk = Path('/opt/data/artifacts/ytomp3/v0.1.3/YToMP3-Android-arm64.apk')
        self.assertEqual(hashlib.sha256(apk.read_bytes()).hexdigest(),
                         '0f1a2ff87e1bb83491fb91f0baf4914d56f283eb93eb0808348a031b8ea0fed2')
        # NOT an actual R8 mapping: the completed diagnostic matched registration order
        # against the unminified debug DEX. Only this old-baseline test uses these names.
        old_names = ('t7', 'ec0', 'fc0', 'ql', 'o70', 'n70', 'ic0', 'yb0', 'zb0',
                     'ac0', 'bc0', 'cc0', 'dc0')
        reconstructed = '# RECONSTRUCTED OLD BASELINE FIXTURE; not generated R8 mapping\n' + ''.join(
            f'{source} -> {target}:\n' for source, target in zip(TARGETS, old_names))
        result = self.invoke(apk_path=apk, mapping=reconstructed)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('13/13 missing public ()V constructors', result.stderr)
        for source in TARGETS:
            self.assertIn(source, result.stderr)

    @unittest.skipUnless(Path('/opt/data/artifacts/ytomp3/YToMP3-Android-arm64-debug-44ed000.apk').is_file(),
                         'historic debug APK is optional local evidence, never fetched by tests')
    def test_actual_old_debug_has_all_thirteen_public_noarg_constructors(self):
        # Identity map is an explicit unminified debug fixture, never release evidence.
        identity = ''.join(f'{source} -> {source}:\n' for source in TARGETS)
        result = self.invoke(apk_path=Path('/opt/data/artifacts/ytomp3/YToMP3-Android-arm64-debug-44ed000.apk'),
                             mapping=identity)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('13/13', result.stdout)


if __name__ == '__main__':
    unittest.main()
