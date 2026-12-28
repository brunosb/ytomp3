import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('release_target', Path(__file__).resolve().parents[1] / 'scripts/verify-release-target.py')
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class ReleaseTargetTests(unittest.TestCase):
    def test_accepts_missing_or_same_commit_lightweight_tag(self):
        module.validate('', '0.1.3', 'a' * 40)
        module.validate('a' * 40 + '\trefs/tags/v0.1.3\n', '0.1.3', 'a' * 40)

    def test_annotated_tags_are_checked_against_peeled_commit(self):
        lines = 'b' * 40 + '\trefs/tags/v0.1.3\n' + 'a' * 40 + '\trefs/tags/v0.1.3^{}\n'
        module.validate(lines, '0.1.3', 'a' * 40)
        with self.assertRaisesRegex(ValueError, 'different source'):
            module.validate(lines, '0.1.3', 'c' * 40)

    def test_refuses_overwriting_an_existing_version_with_new_source(self):
        with self.assertRaisesRegex(ValueError, 'bump'):
            module.validate('a' * 40 + '\trefs/tags/v0.1.3\n', '0.1.3', 'b' * 40)

if __name__ == '__main__':
    unittest.main()
