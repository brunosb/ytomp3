//! Bounded subprocess execution, with explicit exit confirmation before lease release.
use std::{fs::File, io::{Seek, SeekFrom}, process::{Child, Command, ExitStatus, Stdio}, sync::Weak, time::{Duration, Instant}};
use super::{LeaseState, quarantine};

#[derive(Debug)]
pub struct Output { pub status: ExitStatus, pub stdout: Vec<u8>, pub stderr: Vec<u8> }

#[cfg(windows)]
struct Job(windows_sys::Win32::Foundation::HANDLE);
#[cfg(windows)]
impl Job {
    fn new() -> Result<Self, String> {
        use windows_sys::Win32::System::JobObjects::*;
        // SAFETY: null security/name pointers request a private, non-inheritable unnamed job.
        let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if handle.is_null() { return Err(std::io::Error::last_os_error().to_string()); }
        let job = Self(handle);
        // SAFETY: zero is a valid initial value for this Windows POD structure.
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { std::mem::zeroed() };
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        // SAFETY: owned handle, live correctly sized structure, documented information class.
        let ok = unsafe { SetInformationJobObject(handle, JobObjectExtendedLimitInformation,
            &info as *const _ as *const _, std::mem::size_of_val(&info) as u32) };
        if ok == 0 { return Err(std::io::Error::last_os_error().to_string()); }
        Ok(job)
    }
    fn assign(&self, child: &Child) -> Result<(), String> {
        use std::os::windows::io::AsRawHandle;
        // SAFETY: the primary thread is still suspended and both handles are live.
        if unsafe { windows_sys::Win32::System::JobObjects::AssignProcessToJobObject(self.0, child.as_raw_handle()) } == 0 {
            return Err(format!("Não foi possível supervisionar o processo: {}", std::io::Error::last_os_error()));
        }
        Ok(())
    }
    fn terminate(&self) -> Result<(), String> {
        // SAFETY: owned live job, no breakaway permission was granted.
        if unsafe { windows_sys::Win32::System::JobObjects::TerminateJobObject(self.0, 1) } == 0 {
            return Err(format!("Encerramento do grupo falhou: {}", std::io::Error::last_os_error()));
        }
        Ok(())
    }
    fn empty(&self) -> Result<bool, String> {
        use windows_sys::Win32::System::JobObjects::*;
        // SAFETY: valid handle, zero-initialized output and exact documented structure size.
        let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = unsafe { std::mem::zeroed() };
        let ok = unsafe { QueryInformationJobObject(self.0, JobObjectBasicAccountingInformation,
            &mut info as *mut _ as *mut _, std::mem::size_of_val(&info) as u32, std::ptr::null_mut()) };
        if ok == 0 { return Err(format!("Contagem do grupo falhou: {}", std::io::Error::last_os_error())); }
        Ok(info.ActiveProcesses == 0)
    }
}
#[cfg(windows)]
impl Drop for Job {
    fn drop(&mut self) {
        // Only an unused or proven-empty job reaches Drop. Uncertain jobs are quarantined.
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0); }
    }
}

struct ProcessOwner {
    child: Child,
    leases: Vec<Weak<LeaseState>>,
    #[cfg(windows)] job: Job,
    #[cfg(windows)] assigned: bool,
}
impl ProcessOwner {
    fn start(&mut self) -> Result<(), String> {
        #[cfg(windows)] {
            use std::os::windows::{io::AsRawHandle, process::ChildExt};
            #[cfg(test)] hooks::before_assignment(&self.child);
            self.job.assign(&self.child)?;
            self.assigned = true;
            // ChildExt::main_thread_handle is stable since Rust 1.100. The Child
            // retains the real primary thread handle returned by CreateProcessW.
            // std::Command preserves argv quoting, env_clear/env edits, cwd and
            // explicit Stdio handles; there is no shell or thread enumeration.
            let thread = self.child.main_thread_handle();
            // SAFETY: live primary thread, created suspended, now assigned to our job.
            let previous = unsafe { windows_sys::Win32::System::Threading::ResumeThread(thread.as_raw_handle()) };
            if previous != 1 {
                return Err(format!("Não foi possível retomar o componente ({previous}): {}", std::io::Error::last_os_error()));
            }
        }
        Ok(())
    }
    fn terminate_tree(&self) -> Result<(), String> {
        #[cfg(test)] if hooks::faults().termination { return Err("injected termination failure".into()); }
        // Simulate a successful termination request that leaves a real living
        // descendant. The native job accounting, not a fake count, must time out.
        #[cfg(all(test, windows))] if hooks::faults().membership { return Ok(()); }
        #[cfg(windows)] { self.job.terminate() }
        #[cfg(unix)] {
            // SAFETY: child was created in its own new process group, never the app's group.
            if unsafe { libc::kill(-(self.child.id() as i32), libc::SIGKILL) } == 0 { return Ok(()); }
            let error = std::io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::ESRCH) { Ok(()) } else { Err(error.to_string()) }
        }
    }
    fn tree_empty(&self) -> Result<bool, String> {
        #[cfg(test)] {
            let faults = hooks::faults();
            if faults.accounting { return Err("injected accounting failure".into()); }
        }
        #[cfg(windows)] { self.job.empty() }
        #[cfg(unix)] {
            // kill(group, 0) confirms disappearance, not merely delivery of SIGKILL.
            if unsafe { libc::kill(-(self.child.id() as i32), 0) } == 0 { return Ok(false); }
            let error = std::io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::ESRCH) { Ok(true) } else { Err(error.to_string()) }
        }
    }
    fn confirm_exit(&mut self) -> Result<bool, String> {
        #[cfg(test)] if hooks::faults().child_wait { return Err("injected child wait failure".into()); }
        // Both observations are required. A direct parent's exit does not prove tree exit.
        let exited = self.child.try_wait().map_err(|e| format!("Confirmação do processo: {e}"))?.is_some();
        let empty = self.tree_empty()?;
        Ok(exited && empty)
    }
    fn cleanup(&mut self) -> Result<(), String> {
        #[cfg(test)] hooks::before_cleanup(&self.child);
        let termination = self.terminate_tree();
        // Also covers assignment failure: the suspended child may not be in the job.
        // Do not race TerminateProcess against a successful TerminateJobObject:
        // an already-terminating Windows process can reject the redundant kill.
        #[cfg(windows)] let direct_kill = !self.assigned || termination.is_err();
        #[cfg(unix)] let direct_kill = true;
        if direct_kill && self.child.try_wait().map_err(|e| e.to_string())?.is_none() {
            // A concurrent natural exit is harmless, but must be observed, not assumed.
            if let Err(error) = self.child.kill() {
                if self.child.try_wait().map_err(|e| e.to_string())?.is_none() { return Err(error.to_string()); }
            }
        }
        termination?;
        let start = Instant::now();
        #[cfg(not(test))] let deadline = Duration::from_secs(2);
        #[cfg(test)] let deadline = hooks::faults().cleanup_deadline.unwrap_or(Duration::from_secs(2));
        loop {
            if self.confirm_exit()? { return Ok(()); }
            if start.elapsed() >= deadline { return Err("O grupo ainda contém processos após o prazo de encerramento.".into()); }
            std::thread::sleep(Duration::from_millis(10));
        }
    }
    fn quarantine(self) -> String {
        let leases = quarantine::poison(&self.leases);
        quarantine::retain((self, leases)); // Child's process + primary-thread handles, job and strong OS leases.
        "Não foi possível confirmar o encerramento dos componentes. O bloqueio foi preservado; reinicie o YToMP3 antes de tentar novamente.".into()
    }
}

struct OwnedChild { inner: Option<ProcessOwner> }
impl OwnedChild {
    fn finish(&mut self) -> Result<(), String> {
        if let Some(owner) = self.inner.as_mut() {
            if let Err(error) = owner.cleanup() {
                let owner = self.inner.take().expect("owned child");
                return Err(format!("{error}. {}", owner.quarantine()));
            }
        }
        drop(self.inner.take()); // Only confirmed exit permits normal handle/lease destruction.
        Ok(())
    }
}
impl Drop for OwnedChild {
    fn drop(&mut self) {
        // Emergency path (including panic), not the normal completion mechanism.
        if let Err(error) = self.finish() { eprintln!("{error}"); }
    }
}

fn capture(file: &mut File, limit: u64) -> Result<Vec<u8>, String> {
    file.seek(SeekFrom::Start(0)).map_err(|e| e.to_string())?;
    super::read_bounded(file, limit)
}

pub(super) fn run(command: &mut Command, timeout: Duration, limit: u64) -> Result<Output, String> {
    let leases = quarantine::holds()?;
    let mut stdout = tempfile::tempfile().map_err(|e| e.to_string())?;
    let mut stderr = tempfile::tempfile().map_err(|e| e.to_string())?;
    command.stdin(Stdio::null())
        .stdout(Stdio::from(stdout.try_clone().map_err(|e| e.to_string())?))
        .stderr(Stdio::from(stderr.try_clone().map_err(|e| e.to_string())?));
    #[cfg(windows)] {
        use std::os::windows::process::CommandExt;
        use windows_sys::Win32::System::Threading::{CREATE_NO_WINDOW, CREATE_SUSPENDED};
        // The retained primary thread is resumed only AFTER job assignment.
        command.creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED);
    }
    #[cfg(unix)] {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    #[cfg(windows)] let job = Job::new()?;
    let spawned = command.spawn();
    #[cfg(windows)] {
        use std::os::windows::process::CommandExt;
        // Do not leave a reusable Command configured to create an unresumed child.
        command.creation_flags(windows_sys::Win32::System::Threading::CREATE_NO_WINDOW);
    }
    let child = spawned.map_err(|e| format!("Não foi possível iniciar o componente: {e}"))?;
    let mut owned = OwnedChild { inner: Some(ProcessOwner {
        child, leases, #[cfg(windows)] job, #[cfg(windows)] assigned: false,
    }) };
    let result = (|| {
        let owner = owned.inner.as_mut().expect("owned child");
        owner.start()?;
        #[cfg(test)] hooks::after_start(&owner.child);
        let start = Instant::now();
        loop {
            let size = stdout.metadata().map_err(|e| e.to_string())?.len()
                .saturating_add(stderr.metadata().map_err(|e| e.to_string())?.len());
            if size > limit { return Err("Saída do processo excedeu o limite de tamanho.".to_owned()); }
            if let Some(status) = owner.child.try_wait().map_err(|e| e.to_string())? { return Ok(status); }
            if start.elapsed() >= timeout { return Err("O processo excedeu o tempo limite.".into()); }
            std::thread::sleep(Duration::from_millis(20));
        }
    })();
    // Fallible finish runs while the synchronous caller still owns the OS lease.
    // Never let a timeout, capture error or successful parent exit bypass cleanup.
    if let Err(cleanup) = owned.finish() {
        return Err(match result { Err(error) => format!("{error} {cleanup}"), Ok(_) => cleanup });
    }
    let status = result?;
    let out = capture(&mut stdout, limit)?;
    let err = capture(&mut stderr, limit.saturating_sub(out.len() as u64))?;
    Ok(Output { status, stdout: out, stderr: err })
}

#[cfg(test)]
pub(super) mod hooks {
    use super::*;
    #[derive(Clone, Copy, Default)]
    pub struct Faults {
        pub termination: bool,
        pub accounting: bool,
        pub membership: bool,
        pub child_wait: bool,
        pub cleanup_deadline: Option<Duration>,
        pub before_assignment: Option<fn(&Child)>,
        pub before_cleanup: Option<fn(&Child)>,
        pub after_start: Option<fn(&Child)>,
    }
    thread_local! { static FAULTS: std::cell::Cell<Faults> = std::cell::Cell::new(Faults::default()); }
    pub fn faults() -> Faults { FAULTS.with(|faults| faults.get()) }
    pub fn set(faults: Faults) { FAULTS.with(|value| value.set(faults)); }
    #[cfg(windows)]
    pub fn before_assignment(child: &Child) { if let Some(hook) = faults().before_assignment { hook(child); } }
    pub fn before_cleanup(child: &Child) { if let Some(hook) = faults().before_cleanup { hook(child); } }
    pub fn after_start(child: &Child) { if let Some(hook) = faults().after_start { hook(child); } }
}
