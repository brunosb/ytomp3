"""Source-only flag guard; Windows behavior is exercised by native Rust tests."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WindowsProcessFlagsTests(unittest.TestCase):
    def test_detached_spawn_keeps_suspended_assignment_without_console_or_breakaway(self):
        source = (ROOT / "src-tauri/src/tool_updates/process.rs").read_text()
        runner = source.split("pub(super) fn run(", 1)[1].split("#[cfg(test)]\npub(super) mod hooks", 1)[0]
        spawn, after_spawn = runner.split("let spawned = command.spawn();", 1)
        self.assertIn("command.creation_flags(DETACHED_PROCESS | CREATE_SUSPENDED);", spawn)
        self.assertIn(
            "command.creation_flags(windows_sys::Win32::System::Threading::DETACHED_PROCESS);",
            after_spawn,
        )
        self.assertNotIn("CREATE_NO_WINDOW", runner)
        self.assertNotIn("BREAKAWAY", source)
        self.assertLess(source.index("job.assign("), source.index("ResumeThread("))


if __name__ == "__main__":
    unittest.main()
