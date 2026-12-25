"""Linux-only harmless subprocess tests of the EXACT Kotlin launch script.

This executes the shell/OS protocol, not the Kotlin runner or Android APIs.
A child-subreaper ensures this container can reap test grandchildren itself.
"""
import ctypes
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import threading


def wait_for_pid_file(path, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            text = path.read_text().strip()
        except FileNotFoundError:
            text = ''
        if text.isdecimal() and int(text) > 1:
            return int(text)
        time.sleep(.01)
    raise TimeoutError(f'PID contents not ready: {path.name}')

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'android/src/main/java/com/bruno/ytomp3/download/ProcessGroupRunner.kt'


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('setsid'), 'Linux setsid required')
class ProcessProtocol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # PR_SET_CHILD_SUBREAPER (Linux) applies only to this test process.
        if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
            raise unittest.SkipTest('child subreaper unavailable')

    def setUp(self):
        text = SOURCE.read_text() if SOURCE.exists() else ''
        match = re.search(r'const val LAUNCH_SCRIPT = """(.*?)"""', text, re.S)
        self.assertIsNotNone(match, 'No gated process-group launch script exists')
        assert match is not None
        self.script = match.group(1).replace("${'$'}", '$')
        self.temp = tempfile.TemporaryDirectory(prefix='native-protocol-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def launch(self, payload, args=()):
        pidfile = self.directory / 'session.pid'
        setsid = shutil.which('setsid')
        assert setsid is not None
        process = subprocess.Popen([setsid, '/bin/sh', '-c', self.script,
                                    'mobile-download', str(pidfile), sys.executable, '-c', payload, *args],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert process.stdin is not None and process.stdout is not None
        pgid = None
        def cleanup():
            assert process.stdin is not None and process.stdout is not None
            process.stdin.close() if not process.stdin.closed else None
            if pgid:
                self.end_group(process, pgid)
            elif process.poll() is None:
                process.kill()
                process.wait(timeout=3)
            process.stdout.close()
        self.addCleanup(cleanup)
        pgid = wait_for_pid_file(pidfile)
        self.assertEqual(pgid, os.getpgid(pgid))
        self.assertNotEqual(os.getpgrp(), pgid)
        return process, pgid

    def reap(self):
        while True:
            try:
                if os.waitpid(-1, os.WNOHANG)[0] == 0:
                    return
            except ChildProcessError:
                return

    def exists(self, pgid):
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False

    def end_group(self, process, pgid):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                process.poll()  # Reap the directly owned root first.
                self.reap()
                if not self.exists(pgid):
                    return
                time.sleep(.01)
        self.assertFalse(self.exists(pgid), 'group still exists; cleanup/release must stay blocked')

    def test_pid_handshake_waits_for_content_not_just_file_creation(self):
        ready = self.directory / 'delayed.pid'
        ready.touch()
        def write_pid():
            time.sleep(.05)
            ready.write_text(str(os.getpid()))
        writer = threading.Thread(target=write_pid)
        writer.start()
        try:
            self.assertEqual(wait_for_pid_file(ready), os.getpid())
        finally:
            writer.join(timeout=2)

    def test_cancel_before_go_never_executes_payload(self):
        marker = self.directory / 'executed'
        process, pgid = self.launch('import pathlib,sys; pathlib.Path(sys.argv[1]).touch()', [str(marker)])
        assert process.stdin is not None
        process.stdin.close()
        process.wait(timeout=3)
        self.end_group(process, pgid)
        self.assertFalse(marker.exists())

    def test_arguments_are_literal_not_shell_code(self):
        marker = self.directory / 'injected'
        literal = f"'; $(touch {marker}) ; spaces and \"quotes\""
        process, pgid = self.launch('import sys; print(sys.argv[1])', [literal])
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(b'GO\n')
        process.stdin.flush()
        process.wait(timeout=3)
        self.assertEqual(literal, process.stdout.read().decode().strip())
        self.end_group(process, pgid)
        self.assertFalse(marker.exists())

    def test_cancel_kills_term_ignoring_child_and_grandchild(self):
        ready = self.directory / 'ready'
        child = ('import subprocess,signal,time,pathlib,sys; '
                 'signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                 'p=subprocess.Popen([sys.executable,"-c","import signal,time; '
                 'signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)"]); '
                 'pathlib.Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)')
        payload = ('import subprocess,signal,time,sys; signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                   'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]]); time.sleep(60)')
        process, pgid = self.launch(payload, [child, str(ready)])
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(b'GO\n')
        process.stdin.flush()
        grandchild = wait_for_pid_file(ready)
        self.assertEqual(pgid, os.getpgid(grandchild))
        # Reproduce the reviewed parent-only cancellation defect as a negative control.
        process.kill()
        process.wait(timeout=3)
        self.assertTrue(self.exists(pgid), 'parent-only kill unexpectedly removed descendants')
        os.kill(grandchild, 0)  # The harmless grandchild demonstrably survived the parent.
        self.end_group(process, pgid)
        self.assertFalse(self.exists(pgid))
        with self.assertRaises(ProcessLookupError):
            os.kill(grandchild, 0)


if __name__ == '__main__':
    unittest.main()
