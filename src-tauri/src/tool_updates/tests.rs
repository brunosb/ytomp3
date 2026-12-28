use super::*;
use std::{sync::{Arc, Barrier, atomic::{AtomicUsize, Ordering}}, thread};

fn version(s: &str) -> Version { Version::parse(s).unwrap() }
fn runtime(name: &str, v: &str) -> Runtime {
    Runtime { path: PathBuf::from(name), version: version(v) }
}

#[test]
fn newer_verified_cache_wins_and_latest_cannot_downgrade_it() {
    let bundled = runtime("bundle", "2026.10.01");
    let cached = runtime("verified-cache", "2026.11.02");
    assert_eq!(newest(vec![bundled, cached.clone()]).unwrap().path, cached.path);
    assert!(!needs_update(version("2026.10.31"), Some(&cached)));
    assert!(!needs_update(version("2026.11.02"), Some(&cached)));
    assert!(needs_update(version("2026.11.03"), Some(&cached)));
    assert!(needs_update(version("2026.11.03"), None));
}

#[test]
fn stable_version_parser_rejects_paths_suffixes_and_invalid_dates() {
    for bad in ["../2026.12.01", "2026.12.01/evil", "2026.12.01\n", "2026.12.01rc1",
        "2026.13.01", "2026.02.29", "2026.00.01", "2026.11.31", "26.12.01", "2026.1.1"] {
        assert!(Version::parse(bad).is_err(), "{bad}");
    }
    assert!(Version::parse("2024.02.29").is_ok());
    assert!(version("2026.10.01") > version("2026.09.30"));
}

#[test]
fn official_signature_fixture_rejects_changed_manifest_and_signature() {
    let sums = include_bytes!("test-data/SHA2-256SUMS");
    let sig = include_bytes!("test-data/SHA2-256SUMS.sig");
    security::verify_signature(sums, sig).unwrap();
    assert_eq!(security::expected_hash(sums).unwrap(),
        "f5389d3698ecde4ef06f4e6b1ce0294fe9ac1396228c8990b8d3416d6d177a7d");
    let mut changed = sums.to_vec(); changed[0] ^= 1;
    assert!(security::verify_signature(&changed, sig).is_err());
    let mut changed = sig.to_vec(); let n = changed.len(); changed[n - 2] ^= 1;
    assert!(security::verify_signature(sums, &changed).is_err());
    assert!(security::verify_signature(sums, b"not a signature").is_err());
}

#[test]
fn manifest_rejects_duplicate_missing_or_malformed_executable_hashes() {
    let hash = "a".repeat(64);
    assert_eq!(security::expected_hash(format!("{hash} *yt-dlp.exe\n").as_bytes()).unwrap(), hash);
    for bad in [format!("{hash} yt-dlp.exe\n{hash} yt-dlp.exe\n"),
        "bad yt-dlp.exe\n".to_owned(), format!("{hash} other.exe\n"),
        format!("{} yt-dlp.exe\n", "g".repeat(64))] {
        assert!(security::expected_hash(bad.as_bytes()).is_err());
    }
}

#[test]
fn signed_manifest_does_not_authorize_a_tampered_executable() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("SHA2-256SUMS"), include_bytes!("test-data/SHA2-256SUMS")).unwrap();
    fs::write(dir.path().join("SHA2-256SUMS.sig"), include_bytes!("test-data/SHA2-256SUMS.sig")).unwrap();
    fs::write(dir.path().join("yt-dlp.exe"), fake_pe()).unwrap();
    assert!(security::verify_cached(dir.path()).unwrap_err().contains("Hash"));
}

fn fake_pe() -> Vec<u8> {
    let mut bytes = vec![0; 128]; bytes[..2].copy_from_slice(b"MZ");
    bytes[0x3c..0x40].copy_from_slice(&64u32.to_le_bytes());
    bytes[64..70].copy_from_slice(b"PE\0\0\x64\x86"); bytes
}

#[test]
fn bundled_hash_and_pe_architecture_are_checked_before_execution() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("yt-dlp.exe");
    let bytes = fake_pe(); fs::write(&path, &bytes).unwrap();
    let hash = security::hash_bytes(&bytes);
    assert!(security::verify_executable(&path, &hash).is_ok());
    let mut bad = bytes.clone(); bad[68] = 0x4c; bad[69] = 1;
    fs::write(&path, &bad).unwrap();
    assert!(security::verify_executable(&path, &security::hash_bytes(&bad)).is_err());
    fs::write(&path, [&bytes[..], b"modified"].concat()).unwrap();
    assert!(security::verify_executable(&path, &hash).is_err());
}

#[test]
fn atomic_pointer_replacement_preserves_old_pointer_on_failure() {
    let dir = tempfile::tempdir().unwrap();
    write_pointer(dir.path(), "current", version("2026.10.01")).unwrap();
    write_pointer(dir.path(), "current", version("2026.11.02")).unwrap();
    assert_eq!(fs::read_to_string(dir.path().join("current")).unwrap(), "2026.11.02");
    assert!(write_pointer(dir.path(), "missing/current", version("2026.12.03")).is_err());
    assert_eq!(fs::read_to_string(dir.path().join("current")).unwrap(), "2026.11.02");
}

#[test]
fn immutable_publish_never_replaces_existing_version_directory() {
    let dir = tempfile::tempdir().unwrap();
    let destination = dir.path().join("2026.11.02"); fs::create_dir(&destination).unwrap();
    fs::write(destination.join("sentinel"), b"in use").unwrap();
    let staging = tempfile::tempdir_in(dir.path()).unwrap();
    fs::write(staging.path().join("new"), b"candidate").unwrap();
    assert!(publish(staging, dir.path(), version("2026.11.02"), None).is_err());
    assert_eq!(fs::read(destination.join("sentinel")).unwrap(), b"in use");
    assert!(!dir.path().join("current").exists());
}

#[test]
fn publish_preserves_previous_pointer_and_recovery_finds_unpointed_version() {
    let dir = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir_in(dir.path()).unwrap();
    fs::write(staging.path().join("sentinel"), b"candidate").unwrap();
    publish(staging, dir.path(), version("2026.11.02"), Some(version("2026.10.01"))).unwrap();
    assert_eq!(fs::read_to_string(dir.path().join("previous")).unwrap(), "2026.10.01");
    fs::remove_file(dir.path().join("current")).unwrap();
    assert_eq!(cached_versions(dir.path()).unwrap(), vec![version("2026.11.02")]);
    fs::write(dir.path().join("current"), b"../../escape").unwrap();
    assert_eq!(cached_versions(dir.path()).unwrap(), vec![version("2026.11.02")]);
}

#[test]
fn offline_fallback_is_explicit_and_without_runtime_fails_closed() {
    let current = runtime("verified", "2026.11.02");
    let (selected, warning) = reconcile(Some(current.clone()), Err("offline".to_owned()), |_| panic!("offline must not install")).unwrap();
    assert_eq!(selected.path, current.path);
    assert!(warning.unwrap().contains("offline"));
    assert!(reconcile(None, Err("offline".to_owned()), |_| unreachable!()).is_err());
}

#[test]
fn failed_integrity_or_smoke_probe_preserves_working_runtime_with_warning() {
    let current = runtime("verified", "2026.11.02");
    for error in ["Hash inválido", "Assinatura inválida", "--version expirou"] {
        let (selected, warning) = reconcile(Some(current.clone()), Ok(version("2026.12.01")), |_| Err(error.to_owned())).unwrap();
        assert_eq!(selected.path, current.path);
        assert!(warning.unwrap().contains(error));
    }
    assert!(reconcile(None, Ok(version("2026.12.01")), |_| Err("Hash inválido".to_owned())).is_err());
}

#[test]
fn latest_stable_is_checked_for_every_prepare_without_freshness_marker() {
    let checks = AtomicUsize::new(0);
    let dir = tempfile::tempdir().unwrap();
    for _ in 0..3 {
        let result = prepare_with(dir.path(), &dir.path().join("missing/yt-dlp.exe"), false,
            || { checks.fetch_add(1, Ordering::SeqCst); Err("offline".to_owned()) },
            |_, _| panic!("offline prepare must not install"));
        assert!(result.is_err());
    }
    assert_eq!(checks.load(Ordering::SeqCst), 3);
}

#[test]
fn bounded_reader_rejects_chunked_overflow_and_prerelease_metadata() {
    assert_eq!(read_bounded(&b"abc"[..], 3).unwrap(), b"abc");
    assert!(read_bounded(&b"abcd"[..], 3).is_err());
    assert!(stable_release(br#"{"tag_name":"2026.11.02","draft":false,"prerelease":false}"#).is_ok());
    for invalid in [br#"{"tag_name":"2026.11.02","draft":true,"prerelease":false}"#.as_slice(),
        br#"{"tag_name":"2026.11.02","draft":false,"prerelease":true}"#.as_slice(),
        br#"{"tag_name":"../../evil"}"#.as_slice(), br#"{"tag_name":"2026.11.02"}"#.as_slice()] {
        assert!(stable_release(invalid).is_err());
    }
}

#[test]
fn lease_serializes_threads_and_release_allows_next_owner() {
    let dir = tempfile::tempdir().unwrap();
    let barrier = Arc::new(Barrier::new(5));
    let active = Arc::new(AtomicUsize::new(0));
    let maximum = Arc::new(AtomicUsize::new(0));
    let threads: Vec<_> = (0..4).map(|_| {
        let (root, barrier, active, maximum) = (dir.path().to_owned(), barrier.clone(), active.clone(), maximum.clone());
        thread::spawn(move || {
            barrier.wait(); let _lease = Lease::acquire(&root, Duration::from_secs(5)).unwrap();
            let now = active.fetch_add(1, Ordering::SeqCst) + 1;
            maximum.fetch_max(now, Ordering::SeqCst);
            thread::sleep(Duration::from_millis(30)); active.fetch_sub(1, Ordering::SeqCst);
        })
    }).collect();
    barrier.wait(); for child in threads { child.join().unwrap(); }
    assert_eq!(maximum.load(Ordering::SeqCst), 1);
    let first = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
    assert!(Lease::acquire(dir.path(), Duration::from_millis(30)).is_err());
    drop(first); assert!(Lease::acquire(dir.path(), Duration::ZERO).is_ok());
}

fn shell(script: &str) -> std::process::Command {
    #[cfg(windows)] { let mut c = std::process::Command::new("cmd.exe"); c.args(["/D", "/C", script]); c }
    #[cfg(not(windows))] { let mut c = std::process::Command::new("sh"); c.args(["-c", script]); c }
}

#[test]
fn process_runner_captures_output_and_enforces_deadline_without_media() {
    let mut command = shell("echo 2026.11.02");
    let output = process::run(&mut command, Duration::from_secs(5), 4096).unwrap();
    assert!(output.status.success());
    assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "2026.11.02");
    #[cfg(windows)] let script = "ping -n 10 127.0.0.1 >NUL";
    #[cfg(not(windows))] let script = "sleep 10";
    let start = std::time::Instant::now();
    let error = process::run(&mut shell(script), Duration::from_millis(100), 4096).unwrap_err();
    assert!(error.contains("tempo")); assert!(start.elapsed() < Duration::from_secs(5));
}

#[test]
fn process_runner_enforces_output_limit() {
    let mut command = shell("echo output-exceeds-limit");
    assert!(process::run(&mut command, Duration::from_secs(5), 2).is_err());
}

#[cfg(windows)]
fn prepared_bundle() -> Option<PathBuf> {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("bin");
    if !directory.join("yt-dlp.exe").is_file() {
        assert!(std::env::var_os("CI").is_none(), "CI must prepare the Windows runtime before cargo test --lib");
        eprintln!("Local-only skip: no prepared Windows runtime in bin/");
        return None;
    }
    Some(directory)
}

#[cfg(windows)]
#[test]
fn installed_bundle_has_official_signature_hash_matching_version_and_quickjs() {
    let Some(directory) = prepared_bundle() else { return; };
    let version = bundled_metadata(&directory.join("yt-dlp.exe")).unwrap();
    let executable = security::verify_cached(&directory).expect("CI bundle must have an official signed manifest and matching executable");
    probe(&executable, version).expect("bundled --version must match the recorded release tag");
    assert!(quickjs_argument(&directory.join("qjs.exe")).unwrap().starts_with("quickjs:"));
}

#[cfg(windows)]
fn copy_runtime(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for file in ["yt-dlp.exe", "yt-dlp.version", "SHA2-256SUMS", "SHA2-256SUMS.sig"] {
        fs::copy(from.join(file), to.join(file)).unwrap();
    }
}

#[cfg(windows)]
#[test]
fn real_signed_cached_runtime_wins_over_older_bundle_and_works_offline() {
    let Some(source) = prepared_bundle() else { return; };
    let version = bundled_metadata(&source.join("yt-dlp.exe")).unwrap();
    let dir = tempfile::tempdir().unwrap();
    let bundle = dir.path().join("bin"); copy_runtime(&source, &bundle);
    // Deliberately older metadata: bundled smoke would fail. The newer signed cache must win.
    fs::write(bundle.join("yt-dlp.version"), b"2000.01.01").unwrap();
    let root = dir.path().join("updates");
    let cache = root.join(version.to_string()); copy_runtime(&source, &cache);
    let (current, errors) = local_runtime(&root, &bundle.join("yt-dlp.exe"));
    assert!(errors.is_empty(), "{errors:?}");
    let (selected, warning) = reconcile(current, Err("offline test".into()), |_| panic!("must not install offline")).unwrap();
    assert_eq!(selected.path, cache.join("yt-dlp.exe"));
    assert!(warning.unwrap().contains("offline test"));
}

#[cfg(windows)]
#[test]
fn real_tampered_cached_runtime_falls_back_to_verified_bundle() {
    let Some(source) = prepared_bundle() else { return; };
    let version = bundled_metadata(&source.join("yt-dlp.exe")).unwrap();
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join("updates");
    let cache = root.join(version.to_string()); copy_runtime(&source, &cache);
    let mut file = OpenOptions::new().append(true).open(cache.join("yt-dlp.exe")).unwrap();
    file.write_all(b"tampered").unwrap(); drop(file);
    let (current, errors) = local_runtime(&root, &source.join("yt-dlp.exe"));
    assert_eq!(current.unwrap().path, source.join("yt-dlp.exe"));
    assert!(errors.iter().any(|error| error.contains("Hash")), "{errors:?}");
}

#[test]
#[ignore = "subprocess-only fixture for the cross-process ownership test"]
fn lease_child_fixture() {
    let root = PathBuf::from(std::env::var_os("YTOMP3_TEST_LEASE_ROOT").expect("subprocess-only fixture"));
    let outcome = match Lease::acquire(&root, Duration::ZERO) {
        Ok(_lease) => "acquired",
        Err(_) => "blocked",
    };
    fs::write(root.join("child-outcome"), outcome).unwrap();
}

#[test]
fn lease_serializes_separate_application_processes() {
    let dir = tempfile::tempdir().unwrap();
    let owner = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
    let run_child = || {
        let mut command = std::process::Command::new(std::env::current_exe().unwrap());
        command.args(["--ignored", "--exact", "tool_updates::tests::lease_child_fixture", "--nocapture"])
            .env("YTOMP3_TEST_LEASE_ROOT", dir.path());
        // Independent application, not a downloaded runtime component. Like the
        // fault-test outer supervisor, this only waits for the OS-lock contender;
        // it must not snapshot/poison the parent application's component leases.
        // The fixture executes no components and launches no child applications.
        use std::process::Stdio;
        let mut child = command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::inherit())
            .spawn().unwrap();
        let start = Instant::now();
        let status = loop {
            if let Some(status) = child.try_wait().unwrap() { break status; }
            if start.elapsed() >= Duration::from_secs(10) {
                let _ = child.kill();
                let cleanup = Instant::now();
                while child.try_wait().unwrap().is_none() && cleanup.elapsed() < Duration::from_secs(2) {
                    thread::sleep(Duration::from_millis(5));
                }
                panic!("lease test application exceeded its deadline");
            }
            thread::sleep(Duration::from_millis(5));
        };
        assert!(status.success(), "lease test application failed: {status}");
        fs::read_to_string(dir.path().join("child-outcome")).unwrap()
    };
    assert_eq!(run_child(), "blocked");
    owner.check().unwrap(); // A contender must not quarantine the owning application.
    drop(owner);
    assert_eq!(run_child(), "acquired");
    assert!(Lease::acquire(dir.path(), Duration::ZERO).is_ok());
}
