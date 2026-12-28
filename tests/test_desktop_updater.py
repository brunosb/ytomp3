"""Source integration guards only; runtime/security tests live in Rust tool_updates/tests.rs.
Run with python -m unittest discover -s tests -p test_desktop_updater.py -v.
"""
from pathlib import Path
import hashlib
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DesktopUpdaterGuards(unittest.TestCase):
    def test_each_download_prepares_runtime_instead_of_bundle_first_lookup(self):
        source = (ROOT / "src-tauri/src/commands.rs").read_text()
        self.assertIn("updater::prepare_for_download(&app)", source,
                      "download must await official update check and hold its runtime lease")
        self.assertNotIn('tool(&app, "yt-dlp.exe")', source,
                         "bundled-first lookup must not bypass verified runtime selection")


    def test_async_worker_preserves_lease_through_supervised_download(self):
        source = (ROOT / "src-tauri/src/commands.rs").read_text()
        self.assertIn("pub async fn download_mp3", source)
        self.assertIn("spawn_blocking", source)
        self.assertLess(source.index("updater::prepare_for_download(&app)"),
                        source.index("tool_updates::run_download(&mut command)"))
        self.assertNotIn("drop(prepared)", source)
        self.assertIn("prepared.warning.as_deref()", source)
        self.assertIn('"--no-update"', source)
        self.assertIn('"--no-plugin-dirs"', source)
        self.assertIn('"--no-remote-components"', source)
        self.assertIn('"--js-runtimes"', source)
        self.assertIn("tool_updates::quickjs_argument", source)

    def test_reference_key_and_signed_fixtures_are_pinned_unmodified(self):
        directory = ROOT / "src-tauri/src/tool_updates"
        expected = {
            "yt-dlp-public.key": "45d6b415928b5f3e228b461fa9e6d7eb56a824931c785ece00279a06c7a6d6e5",
            "test-data/SHA2-256SUMS": "0d7ec4303a02bcbe66154d478852cdf2e07688d39dc4597316e4424ac4e74356",
            "test-data/SHA2-256SUMS.sig": "f05740ee44224bc5ccd5571ae2b526e91a5c22fdbb5335f1351ba9d928d877cb",
        }
        for name, digest in expected.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((directory / name).read_bytes()).hexdigest(), digest)

    def test_signature_and_checksum_gate_execution_and_publication(self):
        source = (ROOT / "src-tauri/src/tool_updates/mod.rs").read_text()
        installer = source.split("fn install(", 1)[1].split("fn reconcile(", 1)[0]
        self.assertLess(installer.index("verify_signature"), installer.index('"{base}/yt-dlp.exe"'))
        self.assertLess(installer.index("hash_bytes"), installer.index("File::create"))
        self.assertLess(installer.index("verify_cached"), installer.index("probe("))
        self.assertLess(installer.index("probe("), installer.index("publish("))
        self.assertNotIn("last-check", source)
        self.assertNotIn("remove_dir_all", source)
        self.assertIn(".https_only(true)", source)
        self.assertIn("response.content_length()", source)
        self.assertIn("read_bounded(response, limit)", source)

    def test_process_runner_has_deadlines_caps_and_descendant_ownership(self):
        source = (ROOT / "src-tauri/src/tool_updates/process.rs").read_text()
        self.assertIn("JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE", source)
        self.assertIn("AssignProcessToJobObject", source)
        self.assertIn("start.elapsed() >= timeout", source)
        self.assertIn("size > limit", source)
        self.assertNotIn(".output()", source)
        self.assertNotIn(".wait()", source)
        updater = (ROOT / "src-tauri/src/updater.rs").read_text()
        self.assertIn('app.emit("tool-update-warning"', updater)
        self.assertIn("eprintln!", updater)

    def test_windows_starts_suspended_and_retains_primary_thread_until_job_assignment(self):
        source = (ROOT / "src-tauri/src/tool_updates/process.rs").read_text()
        self.assertIn("CREATE_SUSPENDED", source)
        self.assertIn("main_thread_handle", source)
        self.assertLess(source.index("job.assign("), source.index("ResumeThread("))
        self.assertNotIn("spawn_with_attributes", source)
        data = tomllib.loads((ROOT / "src-tauri/Cargo.toml").read_text())
        self.assertEqual(data["package"]["rust-version"], "1.100")

    def test_uncertain_cleanup_retains_os_lease_and_process_owner(self):
        source = (ROOT / "src-tauri/src/tool_updates/process.rs").read_text()
        lease = (ROOT / "src-tauri/src/tool_updates/mod.rs").read_text()
        quarantine = ROOT / "src-tauri/src/tool_updates/quarantine.rs"
        self.assertTrue(quarantine.is_file(), "uncertain cleanup needs an explicit quarantine owner")
        self.assertIn("fn finish(", source)
        self.assertIn("fn confirm_exit(", source)
        self.assertIn("quarantine::retain", source)
        self.assertIn("LeaseState", lease)
        self.assertIn("lease.check()?", lease)
        self.assertNotIn("ok == 0 || info.ActiveProcesses == 0", source)
        self.assertNotIn("drop(owned)", source)

    def test_native_process_regressions_are_not_source_only_guards(self):
        path = ROOT / "src-tauri/src/tool_updates/process_tests.rs"
        self.assertTrue(path.is_file(), "native process ownership regressions are required")
        source = path.read_text()
        for name in [
            "suspended_primary_thread_closes_fast_descendant_assignment_gap",
            "normal_parent_exit_terminates_living_descendant_before_lease_release",
            "timeout_and_output_overflow_confirm_tree_exit_before_unlock",
            "uncertain_cleanup_retains_lease_against_separate_process",
            "command_keeps_environment_clear_edits_and_current_directory",
        ]:
            self.assertIn("fn " + name + "(", source)
        for failure in ["termination", "accounting", "membership", "child_wait", "panic"]:
            self.assertIn('"' + failure + '"', source)

    def test_native_windows_tests_prove_ci_bundle_offline_and_process_locking(self):
        source = (ROOT / "src-tauri/src/tool_updates/tests.rs").read_text()
        for test in [
            "installed_bundle_has_official_signature_hash_matching_version_and_quickjs",
            "real_signed_cached_runtime_wins_over_older_bundle_and_works_offline",
            "real_tampered_cached_runtime_falls_back_to_verified_bundle",
            "lease_serializes_separate_application_processes",
            "lease_serializes_threads_and_release_allows_next_owner",
        ]:
            self.assertIn("fn " + test + "(", source)
        self.assertIn('std::env::var_os("CI").is_none()', source)

    def test_independent_lease_application_does_not_claim_component_tree_ownership(self):
        source = (ROOT / "src-tauri/src/tool_updates/tests.rs").read_text()
        test = source.split("fn lease_serializes_separate_application_processes()", 1)[1]
        self.assertNotIn("process::run(", test,
                         "an independent OS-lock contender is not a runtime component")
        self.assertIn(".spawn()", test)
        self.assertIn("child.try_wait()", test)
        self.assertIn("child.kill()", test)
        self.assertIn("start.elapsed() >= Duration::from_secs(10)", test)
        self.assertIn('assert_eq!(run_child(), "blocked")', test)
        self.assertIn('assert_eq!(run_child(), "acquired")', test)
        self.assertIn("owner.check().unwrap()", test)

    def test_lifetime_mismatch_keeps_fail_closed_barrier_and_numeric_evidence(self):
        source = (ROOT / "src-tauri/src/tool_updates/process.rs").read_text()
        barrier = source.split("fn tree_empty(", 1)[1].split("fn confirm_exit(", 1)[0]
        self.assertIn("info.TotalProcesses as usize != known", barrier)
        self.assertIn("return Err(format!(", barrier)
        for field in ["total=", "active=", "limit_terminated=", "retained=",
                      "direct_assigned=", "direct_pid=", "retained_ids=", "current_ids="]:
            self.assertIn(field, barrier)
        self.assertIn("self.job.process_ids()", barrier)

    def test_desktop_only_dependency_versions_preserve_tauri_and_reqwest_lines(self):
        data = tomllib.loads((ROOT / "src-tauri/Cargo.toml").read_text())
        dependencies = data["target"]['cfg(not(target_os = "android"))']["dependencies"]
        self.assertEqual(dependencies["reqwest"]["version"], "0.12")
        self.assertEqual(dependencies["pgp"], "0.21")
        self.assertEqual(dependencies["sha2"], "0.10")
        self.assertEqual(data["dependencies"]["tauri"]["version"], "2")


if __name__ == "__main__":
    unittest.main()
