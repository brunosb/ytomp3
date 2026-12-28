"""Exercise real Git Windows-style checkout; signed fixtures must remain byte exact."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ['src-tauri/src/tool_updates/test-data/SHA2-256SUMS',
            'src-tauri/src/tool_updates/test-data/SHA2-256SUMS.sig']

class SignedFixtureCheckoutTests(unittest.TestCase):
    def test_signed_fixture_bytes_survive_windows_autocrlf(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            def git(*args):
                return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)
            git('init', '--quiet')
            git('config', 'core.autocrlf', 'false')
            for name in FIXTURES:
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / name).read_bytes())
            git('add', '--', *FIXTURES)
            attributes = ROOT / '.gitattributes'
            (repo / '.gitattributes').write_text(attributes.read_text() if attributes.exists() else '')
            git('config', 'core.autocrlf', 'true')
            for name in FIXTURES:
                (repo / name).unlink()
            git('checkout-index', '--force', '--', *FIXTURES)
            for name in FIXTURES:
                with self.subTest(fixture=name):
                    self.assertEqual((repo / name).read_bytes(), (ROOT / name).read_bytes(),
                                     'Git changed signed bytes during Windows-style checkout')

if __name__ == '__main__':
    unittest.main()
