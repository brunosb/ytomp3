//! Native Windows process/lease regressions. No network, media or external test tools.
#![cfg(windows)]
use super::*;
use super::process::hooks::{self, Faults};
use std::{cell::RefCell, os::windows::{io::{AsRawHandle, FromRawHandle, OwnedHandle}, process::ChildExt}, process::{Child, Command, Stdio}};
use windows_sys::Win32::{Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT}, System::Threading::*};

const FIXTURE: &str = "tool_updates::process_tests::process_fixture";
const ROOT_ENV: &str = "YTOMP3_PROCESS_TEST_ROOT";
const MODE_ENV: &str = "YTOMP3_PROCESS_TEST_MODE";
#[derive(Default)]
struct State { root: PathBuf, leaf: Option<OwnedHandle>, saw_gap: bool }
thread_local! { static STATE: RefCell<State> = RefCell::new(State::default()); }
struct Reset;
impl Drop for Reset { fn drop(&mut self) { hooks::set(Faults::default()); } }

fn fixture(root: &Path, mode: &str) -> Command {
    let mut command = Command::new(std::env::current_exe().unwrap());
    command.args(["--ignored", "--exact", FIXTURE, "--nocapture", "--test-threads=1"])
        .env(ROOT_ENV, root).env(MODE_ENV, mode);
    command
}
fn root() -> PathBuf { STATE.with(|state| state.borrow().root.clone()) }
fn wait_file(path: &Path) {
    let start = Instant::now();
    while !path.is_file() {
        assert!(start.elapsed() < Duration::from_secs(10), "fixture never created {}", path.display());
        std::thread::sleep(Duration::from_millis(5));
    }
}
fn ready(_: &Child) { wait_file(&root().join("leaf-ready")); }
fn capture_live_descendant(_: &Child) {
    let root = root();
    wait_file(&root.join("leaf-pid"));
    let pid: u32 = fs::read_to_string(root.join("leaf-pid")).unwrap().parse().unwrap();
    // SAFETY: synchronize-only access to the test fixture's recorded child PID.
    let handle = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, pid) };
    assert!(!handle.is_null(), "descendant must still be alive before cleanup");
    let handle = unsafe { OwnedHandle::from_raw_handle(handle) };
    assert_eq!(unsafe { WaitForSingleObject(handle.as_raw_handle(), 0) }, WAIT_TIMEOUT,
        "the normal parent's exit must leave a live descendant for this regression");
    STATE.with(|state| state.borrow_mut().leaf = Some(handle));
}
fn assert_descendant_exited() {
    STATE.with(|state| {
        let handle = state.borrow_mut().leaf.take().expect("cleanup hook must observe descendant");
        assert_eq!(unsafe { WaitForSingleObject(handle.as_raw_handle(), 0) }, WAIT_OBJECT_0,
            "run returned before the descendant exited");
    });
}
fn assignment_gap(child: &Child) {
    let handle = child.main_thread_handle();
    // This is deterministic, not a race against a sleep: increment/decrement the
    // real primary thread's suspend count without ever letting it run. The old
    // unsuspended spawn has count zero and fails this assertion.
    let previous = unsafe { SuspendThread(handle.as_raw_handle()) };
    assert_eq!(previous, 1, "the child must already be suspended at the assignment gap");
    assert_eq!(unsafe { ResumeThread(handle.as_raw_handle()) }, 2);
    assert!(!root().join("parent-started").exists());
    std::thread::sleep(Duration::from_millis(50)); // Deliberately widen the old gap.
    assert!(!root().join("leaf-ready").exists(), "no descendant can run before assignment");
    STATE.with(|state| state.borrow_mut().saw_gap = true);
}
fn configure(root: &Path, faults: Faults) -> Reset {
    STATE.with(|state| *state.borrow_mut() = State { root: root.to_owned(), ..State::default() });
    hooks::set(faults);
    Reset
}
fn separate_lease_probe(root: &Path) -> String {
    let mut command = fixture(root, "lease");
    command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    // Deliberately NOT run(): the contender has to reach the OS lock even when
    // this process's lease registry has been poisoned by uncertain cleanup.
    let mut child = command.spawn().unwrap();
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().unwrap() { assert!(status.success()); break; }
        if start.elapsed() >= Duration::from_secs(10) { let _ = child.kill(); panic!("lease contender hung"); }
        std::thread::sleep(Duration::from_millis(5));
    }
    fs::read_to_string(root.join("contender-result")).unwrap()
}

#[test]
fn ordinary_short_commands_repeatedly_capture_stdout_and_stderr() {
    for iteration in 0..32 {
        let mut command = Command::new("cmd.exe");
        command.args(["/D", "/C", "echo ordinary-stdout&echo ordinary-stderr 1>&2"]);
        let output = process::run(&mut command, Duration::from_secs(5), 4096)
            .unwrap_or_else(|error| panic!("iteration {iteration}: {error}"));
        assert!(output.status.success(), "iteration {iteration}: {}", output.status);
        assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "ordinary-stdout");
        assert_eq!(String::from_utf8_lossy(&output.stderr).trim(), "ordinary-stderr");
    }
}

#[test]
fn ordinary_command_deadline_does_not_quarantine_lease_or_next_run() {
    let dir = tempfile::tempdir().unwrap();
    let lease = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
    let mut command = Command::new("cmd.exe");
    command.args(["/D", "/C", "ping -n 10 127.0.0.1 >NUL"]);
    let start = Instant::now();
    let error = process::run(&mut command, Duration::from_millis(100), 4096).unwrap_err();
    assert!(error.contains("tempo"), "{error}");
    assert!(!error.contains("bloqueio foi preservado"), "{error}");
    assert!(start.elapsed() < Duration::from_secs(5));
    lease.check().unwrap();
    let mut next = Command::new("cmd.exe");
    next.args(["/D", "/C", "echo after-deadline"]);
    let output = process::run(&mut next, Duration::from_secs(5), 4096).unwrap();
    assert!(output.status.success());
    assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "after-deadline");
    drop(lease);
    assert_eq!(separate_lease_probe(dir.path()), "acquired");
}

#[test]
fn ordinary_command_reuse_resets_suspended_flag_for_direct_spawn() {
    let mut command = Command::new("cmd.exe");
    command.args(["/D", "/C", "echo reused-command"]);
    for _ in 0..8 {
        let output = process::run(&mut command, Duration::from_secs(5), 4096).unwrap();
        assert!(output.status.success());
        assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "reused-command");
    }
    // A caller reusing Command outside run() must not get an unresumed child.
    let mut child = command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().unwrap() { assert!(status.success()); break; }
        if start.elapsed() >= Duration::from_secs(5) {
            child.kill().unwrap();
            panic!("reused Command retained CREATE_SUSPENDED");
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}

#[test]
fn suspended_primary_thread_closes_fast_descendant_assignment_gap() {
    let dir = tempfile::tempdir().unwrap();
    let lease = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
    let _reset = configure(dir.path(), Faults {
        before_assignment: Some(assignment_gap), after_start: Some(ready),
        before_cleanup: Some(capture_live_descendant), ..Faults::default()
    });
    let output = process::run(&mut fixture(dir.path(), "tree"), Duration::from_secs(10), 65536).unwrap();
    assert!(output.status.success());
    assert!(STATE.with(|state| state.borrow().saw_gap));
    assert_descendant_exited();
    assert_eq!(separate_lease_probe(dir.path()), "blocked");
    drop(lease);
    assert_eq!(separate_lease_probe(dir.path()), "acquired");
}

#[test]
fn normal_parent_exit_terminates_living_descendant_before_lease_release() {
    let dir = tempfile::tempdir().unwrap();
    let lease = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
    let _reset = configure(dir.path(), Faults {
        after_start: Some(ready), before_cleanup: Some(capture_live_descendant), ..Faults::default()
    });
    assert!(process::run(&mut fixture(dir.path(), "tree"), Duration::from_secs(10), 65536).unwrap().status.success());
    assert_descendant_exited();
    drop(lease);
    assert_eq!(separate_lease_probe(dir.path()), "acquired");
}

#[test]
fn timeout_and_output_overflow_confirm_tree_exit_before_unlock() {
    for (mode, limit, expected) in [("tree-wait", 65536, "tempo"), ("tree-overflow", 1024, "tamanho")] {
        let dir = tempfile::tempdir().unwrap();
        let lease = Lease::acquire(dir.path(), Duration::ZERO).unwrap();
        let _reset = configure(dir.path(), Faults {
            after_start: Some(ready), before_cleanup: Some(capture_live_descendant), ..Faults::default()
        });
        let start = Instant::now();
        let error = process::run(&mut fixture(dir.path(), mode), Duration::from_millis(100), limit).unwrap_err();
        assert!(error.contains(expected), "{error}");
        assert!(start.elapsed() < Duration::from_secs(15));
        assert_descendant_exited();
        drop(lease);
        assert_eq!(separate_lease_probe(dir.path()), "acquired");
    }
}

#[test]
fn uncertain_cleanup_retains_lease_against_separate_process() {
    // Fault cases run in independent application processes: permanent quarantine
    // is intentionally not resettable, and must not poison parallel test owners.
    for failure in ["termination", "accounting", "membership", "child_wait", "panic",
        "member_snapshot", "member_wait", "member_pending", "member_limit", "spawn_race", "missed_exit"] {
        let dir = tempfile::tempdir().unwrap();
        let mut command = fixture(dir.path(), "fault");
        command.env("YTOMP3_PROCESS_TEST_FAILURE", failure);
        // Not a component run(): this supervisor must not claim an exit barrier
        // for the fault application's unrelated, short-lived OS-lock contenders.
        let stdout = tempfile::tempfile().unwrap();
        let stderr = tempfile::tempfile().unwrap();
        command.stdin(Stdio::null()).stdout(stdout.try_clone().unwrap()).stderr(stderr.try_clone().unwrap());
        let mut child = command.spawn().unwrap();
        let start = Instant::now();
        let status = loop {
            if let Some(status) = child.try_wait().unwrap() { break status; }
            if start.elapsed() >= Duration::from_secs(30) {
                let _ = child.kill(); panic!("{failure}: fault application hung");
            }
            std::thread::sleep(Duration::from_millis(5));
        };
        use std::io::{Read, Seek, SeekFrom};
        let read = |mut file: fs::File| {
            file.seek(SeekFrom::Start(0)).unwrap();
            let mut bytes = String::new(); file.take(65536).read_to_string(&mut bytes).unwrap(); bytes
        };
        assert!(status.success(), "{failure}: {} {}", read(stdout), read(stderr));
        // OS teardown of the fault process is the documented recovery boundary.
        assert_eq!(separate_lease_probe(dir.path()), "acquired");
    }
}

#[test]
fn command_keeps_environment_clear_edits_and_current_directory() {
    let dir = tempfile::tempdir().unwrap();
    let cwd = dir.path().join("diretório com espaços"); fs::create_dir(&cwd).unwrap();
    let mut command = fixture(dir.path(), "inspect");
    let quoted_args = ["--skip", "a \"quoted\" argument\\", "--skip", "位置 com espaços"];
    command.args(quoted_args);
    command.env_clear().env(ROOT_ENV, dir.path()).env(MODE_ENV, "inspect")
        .env("YTOMP3_QUOTED", "a \"quoted\" value\\")
        .env("YTOMP3_REMOVED", "discard").env_remove("YTOMP3_REMOVED").current_dir(&cwd);
    assert!(process::run(&mut command, Duration::from_secs(10), 65536).unwrap().status.success());
    assert_eq!(fs::read_to_string(dir.path().join("inspected-cwd")).unwrap(), cwd.to_string_lossy());
    assert_eq!(fs::read_to_string(dir.path().join("inspected-env")).unwrap(), "a \"quoted\" value\\");
    assert_eq!(fs::read_to_string(dir.path().join("inspected-count")).unwrap(), "3");
    let args: Vec<String> = serde_json::from_str(&fs::read_to_string(dir.path().join("inspected-argv")).unwrap()).unwrap();
    assert!(args.ends_with(&quoted_args.map(str::to_owned)), "Windows argv quoting changed: {args:?}");
}

fn panic_before_assignment(_: &Child) { panic!("injected unwind before assignment"); }
fn spawn_after_snapshot(_: &Child) {
    fs::write(root().join("spawn-request"), b"spawn").unwrap();
    wait_file(&root().join("late-ready"));
}
fn exit_before_first_snapshot(child: &Child) {
    ready(child);
    fs::write(root().join("late-exit"), b"exit").unwrap();
    spawn_after_snapshot(child);
    wait_file(&root().join("late-exited"));
}
fn fault_case(root: &Path) {
    let failure = std::env::var("YTOMP3_PROCESS_TEST_FAILURE").unwrap();
    let lease = Lease::acquire(root, Duration::ZERO).unwrap();
    let faults = Faults {
        termination: failure == "termination", accounting: failure == "accounting" || failure == "panic",
        membership: failure == "membership", child_wait: failure == "child_wait",
        member_snapshot: failure == "member_snapshot", member_wait: failure == "member_wait",
        member_pending: failure == "member_pending",
        member_limit: if failure == "member_limit" { Some(1) } else { None },
        cleanup_deadline: Some(Duration::from_millis(60)),
        before_assignment: if failure == "panic" { Some(panic_before_assignment) } else { None },
        after_start: if failure == "panic" { None } else if failure == "missed_exit" { Some(exit_before_first_snapshot) } else { Some(ready) },
        before_cleanup: if failure == "membership" || failure == "member_pending" { Some(capture_live_descendant) } else { None },
        after_snapshot: if failure == "spawn_race" { Some(spawn_after_snapshot) } else { None },
        ..Faults::default()
    };
    let reset = configure(root, faults);
    let start = Instant::now();
    if failure == "panic" {
        assert!(std::panic::catch_unwind(|| {
            let _ = process::run(&mut fixture(root, "tree"), Duration::from_secs(10), 65536);
        }).is_err());
    } else {
        let mode = if failure == "spawn_race" || failure == "missed_exit" { "tree-race" } else { "tree" };
        let error = process::run(&mut fixture(root, mode), Duration::from_secs(10), 65536).unwrap_err();
        assert!(error.contains("bloqueio foi preservado"), "{error}");
        match failure.as_str() {
            "termination" => assert!(error.contains("injected termination")),
            "accounting" => assert!(error.contains("injected accounting")),
            "child_wait" => assert!(error.contains("injected child wait")),
            "membership" | "member_pending" => assert!(error.contains("após o prazo")),
            "member_snapshot" => assert!(error.contains("injected member snapshot")),
            "member_wait" => assert!(error.contains("injected member wait")),
            "member_limit" => assert!(error.contains("limite de processos")),
            "spawn_race" | "missed_exit" => assert!(error.contains("processos sem confirmação individual"), "{error}"),
            _ => unreachable!(),
        }
        if failure == "membership" {
            STATE.with(|state| {
                let state = state.borrow();
                let leaf = state.leaf.as_ref().expect("real living descendant observed before cleanup");
                assert_eq!(unsafe { WaitForSingleObject(leaf.as_raw_handle(), 0) }, WAIT_TIMEOUT,
                    "real descendant and nonzero native job membership must survive the deadline");
            });
        }
        // The descendant may or may not have finished terminating on an uncertain
        // return. Neither state permits dropping the quarantine's strong OS lease.
    }
    assert!(start.elapsed() < Duration::from_secs(15), "cleanup must fail bounded");
    assert!(lease.check().is_err());
    drop(reset);
    drop(lease); // Only the quarantine owner can now be retaining the real OS lock.
    assert_eq!(separate_lease_probe(root), "blocked");
    assert!(Lease::acquire(root, Duration::ZERO).is_err());
    let error = process::run(&mut fixture(root, "leaf"), Duration::from_secs(1), 65536).unwrap_err();
    assert!(error.contains("bloqueio foi preservado"), "poison must prevent further execution");
}

#[test]
#[ignore = "subprocess-only process ownership fixture"]
fn process_fixture() {
    let root = PathBuf::from(std::env::var_os(ROOT_ENV).unwrap());
    match std::env::var(MODE_ENV).unwrap().as_str() {
        "leaf" => {
            fs::write(root.join("leaf-ready"), b"ready").unwrap();
            std::thread::sleep(Duration::from_secs(30));
        }
        "leaf-race" => {
            fs::write(root.join("leaf-ready"), b"ready").unwrap();
            wait_file(&root.join("spawn-request"));
            let mut late = fixture(&root, "late-leaf").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
            if root.join("late-exit").exists() {
                assert!(late.wait().unwrap().success());
                drop(late); // Remove the fixture's last handle before reporting the missed lifetime member.
                fs::write(root.join("late-exited"), b"exited").unwrap();
            }
            std::thread::sleep(Duration::from_secs(30));
        }
        "late-leaf" => {
            fs::write(root.join("late-ready"), b"ready").unwrap();
            if !root.join("late-exit").exists() { std::thread::sleep(Duration::from_secs(30)); }
        }
        mode @ ("tree" | "tree-wait" | "tree-overflow" | "tree-race") => {
            fs::write(root.join("parent-started"), b"started").unwrap();
            // This child is deliberately launched immediately, outside run().
            // It inherits the parent's job and cannot escape the assignment gap.
            let leaf = fixture(&root, if mode == "tree-race" { "leaf-race" } else { "leaf" }).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
            fs::write(root.join("leaf-pid"), leaf.id().to_string()).unwrap();
            wait_file(&root.join("leaf-ready"));
            if mode == "tree-overflow" { println!("{}", "x".repeat(16384)); }
            if mode == "tree-wait" || mode == "tree-overflow" { std::thread::sleep(Duration::from_secs(30)); }
            drop(leaf); // Child::drop does not kill it: production runner must own the tree.
        }
        "lease" => {
            let outcome = match Lease::acquire(&root, Duration::ZERO) { Ok(_lease) => "acquired", Err(_) => "blocked" };
            fs::write(root.join("contender-result"), outcome).unwrap();
        }
        "fault" => fault_case(&root),
        "inspect" => {
            fs::write(root.join("inspected-cwd"), std::env::current_dir().unwrap().to_string_lossy().as_bytes()).unwrap();
            fs::write(root.join("inspected-env"), std::env::var("YTOMP3_QUOTED").unwrap()).unwrap();
            assert!(std::env::var_os("YTOMP3_REMOVED").is_none());
            fs::write(root.join("inspected-count"), std::env::vars_os().count().to_string()).unwrap();
            fs::write(root.join("inspected-argv"), serde_json::to_string(&std::env::args().collect::<Vec<_>>()).unwrap()).unwrap();
        }
        mode => panic!("unexpected fixture mode {mode}"),
    }
}
