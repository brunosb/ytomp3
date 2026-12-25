import importlib.util
import io
import pathlib
import struct
import tempfile
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIBRARIES = ['libytomp3_lib.so', 'libpython.so', 'libqjs.so', 'libffmpeg.so', 'libffprobe.so']
ARCHIVES = ['libpython.zip.so', 'libffmpeg.zip.so']
ENTRIES = ['AndroidManifest.xml'] + ['lib/arm64-v8a/' + name for name in LIBRARIES + ARCHIVES]


class ApkPackagingTests(unittest.TestCase):
    def inspect(self, entries=None, machine=183, alignment=16384):
        spec = importlib.util.spec_from_file_location('verify_apk', ROOT / 'scripts' / 'verify-apk.py')
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Tiny explicit test fixtures, never a deliverable APK or runtime binary.
        elf = bytearray(120)
        elf[:6] = b'\x7fELF\x02\x01'
        struct.pack_into('<H', elf, 18, machine)
        struct.pack_into('<Q', elf, 32, 64)
        struct.pack_into('<HH', elf, 54, 56, 1)
        struct.pack_into('<IIQQQQQQ', elf, 64, 1, 5, 0, 0, 0, 120, 120, alignment)
        nested = io.BytesIO()
        with zipfile.ZipFile(nested, 'w') as archive:
            archive.writestr('fixture-only.txt', b'test data')
        with tempfile.TemporaryDirectory(prefix='ytomp3-apk-test-') as folder:
            apk = pathlib.Path(folder) / 'fixture.apk'
            with zipfile.ZipFile(apk, 'w') as archive:
                for name in ENTRIES if entries is None else entries:
                    data = nested.getvalue() if name.endswith('.zip.so') else bytes(elf)
                    archive.writestr(name, data)
            return module.inspect_apk(apk)

    def test_reports_expected_arm64_runtime_entries(self):
        result = self.inspect()
        self.assertEqual(result['architecture'], 'arm64-v8a')
        self.assertEqual(result['entry_count'], len(ENTRIES))

    def test_rejects_accidentally_bundled_windows_runtime(self):
        with self.assertRaisesRegex(ValueError, 'Windows'):
            self.inspect(ENTRIES + ['assets/bin/yt-dlp.exe'])

    def test_rejects_missing_conversion_engine(self):
        with self.assertRaisesRegex(ValueError, 'ffmpeg'):
            self.inspect([name for name in ENTRIES if not name.endswith('/libffmpeg.so')])

    def test_rejects_non_arm64_elf_despite_matching_filename(self):
        with self.assertRaisesRegex(ValueError, 'ELF|ARM64'):
            self.inspect(machine=62)

    def test_rejects_4k_only_native_libraries_on_16k_devices(self):
        with self.assertRaisesRegex(ValueError, '16 KiB'):
            self.inspect(alignment=4096)

    def test_requires_exact_runtime_names_including_embedded_archives(self):
        names = [name for name in ENTRIES if not name.endswith('/libpython.so')]
        with self.assertRaisesRegex(ValueError, 'runtime|Missing'):
            self.inspect(names + ['lib/arm64-v8a/not-really-python.fake'])

    def test_data_zip_containers_are_required_but_not_interpreted_as_elf(self):
        self.inspect()
        with self.assertRaisesRegex(ValueError, 'libpython.zip.so'):
            self.inspect([name for name in ENTRIES if not name.endswith('/libpython.zip.so')])


if __name__ == '__main__':
    unittest.main()
