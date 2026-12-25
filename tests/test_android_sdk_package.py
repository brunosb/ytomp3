import importlib.util
from pathlib import Path
import unittest


class AndroidSdkPackageTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/android-sdk-package.py'
        spec = importlib.util.spec_from_file_location('android_sdk_package', path)
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_integer_sdk_resolves_published_zero_minor_package(self):
        self.assertEqual(self.module.choose_package(37, ['platforms;android-37.0', 'platforms;android-37.1']),
                         'platforms;android-37.0')

    def test_existing_integer_package_is_not_changed_to_a_higher_minor(self):
        self.assertEqual(self.module.choose_package(36, ['platforms;android-36', 'platforms;android-36.1']),
                         'platforms;android-36')

    def test_missing_platform_does_not_silently_change_compile_sdk(self):
        with self.assertRaises(ValueError):
            self.module.choose_package(37, ['platforms;android-36', 'platforms;android-37.2'])

    def test_parses_published_platform_identifiers_not_display_names(self):
        xml = b'<repository><remotePackage path="platforms;android-37.0"/><remotePackage path="platform-tools"/></repository>'
        self.assertEqual(self.module.platform_packages(xml), ['platforms;android-37.0'])


if __name__ == '__main__':
    unittest.main()
