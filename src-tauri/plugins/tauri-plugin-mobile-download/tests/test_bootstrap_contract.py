"""SDK-free bootstrap source guards; these do not execute Kotlin or R8."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'android/src/main/java/com/bruno/ytomp3/download'


class BootstrapContract(unittest.TestCase):
    def test_reflective_zip_extra_fields_keep_only_public_noarg_constructors(self):
        rules = (ROOT / 'android/consumer-rules.pro').read_text()
        active = re.sub(r'#[^\n]*', '', rules)
        self.assertRegex(active, (
            r'-keep,allowobfuscation\s+class\s+\*\s+implements\s+'
            r'org\.apache\.commons\.compress\.archivers\.zip\.ZipExtraField\s*'
            r'\{\s*public\s+<init>\(\);\s*\}'
        ), 'ExtraFieldUtils reflectively constructs ZIP fields in minified release builds')
        for disabled in ('-dontoptimize', '-dontshrink', '-dontobfuscate'):
            self.assertNotIn(disabled, active)
        gradle = (ROOT / 'android/build.gradle.kts').read_text()
        self.assertIn('consumerProguardFiles("consumer-rules.pro")', gradle)

    def test_bootstrap_stages_identify_the_operation_before_it_runs(self):
        service = (MAIN / 'DownloadService.kt').read_text()
        steps = [
            ('var stage = "URL validation"', 'DownloadPolicy.videoUrl(rawUrl)'),
            ('stage = "Folder access"', 'SafStorage.selectedTree(this, folder)'),
            ('stage = "Private cache"', 'JobStore.directory(this, id)'),
            ('stage = "Python/yt-dlp initialization"', 'YoutubeDL.init(applicationContext)'),
            ('stage = "FFmpeg initialization"', 'FFmpeg.init(applicationContext)'),
        ]
        previous = -1
        for marker, operation in steps:
            self.assertIn(marker, service)
            marker_at = service.index(marker)
            operation_at = service.index(operation)
            self.assertLess(previous, marker_at)
            self.assertLess(marker_at, operation_at)
            previous = operation_at
        self.assertNotIn('stage = "Initialization"', service)
        self.assertIn('var initializing = true', service)
        self.assertLess(service.index('initializing = false'), service.index('stage = "yt-dlp update"'))
        self.assertIn('else if (initializing)', service)
        self.assertIn('BootstrapFailure.describe(error)', service)

    def test_bootstrap_cause_summary_is_bounded_type_only(self):
        path = MAIN / 'BootstrapFailure.kt'
        code = path.read_text() if path.exists() else ''
        self.assertIn('internal object BootstrapFailure', code)
        self.assertIn('MAX_CAUSES = 4', code)
        self.assertIn('MAX_TYPE_LENGTH = 64', code)
        self.assertIn('it === failure', code, 'Cycle detection must use exception identity')
        for unsafe in ('.message', '.localizedMessage', 'stackTrace', 'printStackTrace', 'android.util.Log'):
            self.assertNotIn(unsafe, code)


if __name__ == '__main__':
    unittest.main()
