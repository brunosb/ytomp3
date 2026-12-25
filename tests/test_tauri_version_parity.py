import json
from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TauriVersionParityTests(unittest.TestCase):
    def check_parity(self, crate, npm_package):
        rust = tomllib.loads((ROOT / 'src-tauri/Cargo.lock').read_text())
        versions = [package['version'] for package in rust['package'] if package['name'] == crate]
        self.assertEqual(len(versions), 1, f'Expected one locked {crate} runtime')
        npm = json.loads((ROOT / 'package-lock.json').read_text())
        js_version = npm['packages']['node_modules/' + npm_package]['version']
        self.assertEqual(versions[0].split('.')[:2], js_version.split('.')[:2],
                         f'{crate} Rust {versions[0]} and {npm_package} JS {js_version} must match major/minor')
        manifest = json.loads((ROOT / 'package.json').read_text())
        self.assertEqual(manifest['dependencies'][npm_package], js_version, 'Pin cross-language runtime versions explicitly')

    def test_tauri_core_runtime_versions_match(self):
        self.check_parity('tauri', '@tauri-apps/api')

    def test_dialog_plugin_runtime_versions_match(self):
        self.check_parity('tauri-plugin-dialog', '@tauri-apps/plugin-dialog')


if __name__ == '__main__':
    unittest.main()
