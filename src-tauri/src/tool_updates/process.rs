//! Bounded subprocess execution, with explicit exit confirmation before lease release.
use std::{fs::File, io::{Seek, SeekFrom}, process::{Child, Command, ExitStatus, Stdio}, sync::Weak, time::{Duration, Instant}};
use super::{LeaseState, quarantine};

#[derive(Debug)]
pub struct Output { pub status: ExitStatus, pub stdout: Vec<u8>, pub stderr: Vec<u8> }

// Bound both the snapshot allocation and retained lifetime process handles.
#[cfg(windows)]
const MAX_PROCESS_HANDLES: usize = 4096;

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
    fn accounting(&self) -> Result<windows_sys::Win32::System::JobObjects::JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, String> {
        use windows_sys::Win32::System::JobObjects::*;
        // SAFETY: valid handle, zero-initialized output and exact documented structure size.
        let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = unsafe { std::mem::zeroed() };
        let ok = unsafe { QueryInformationJobObject(self.0, JobObjectBasicAccountingInformation,
            &mut info as *mut _ as *mut _, std::mem::size_of_val(&info) as u32, std::ptr::null_mut()) };
        if ok == 0 { return Err(format!("Contagem do grupo falhou: {}", std::io::Error::last_os_error())); }
        Ok(info)
    }
    fn process_ids(&self) -> Result<Vec<usize>, String> {
        use windows_sys::Win32::System::JobObjects::*;
        // Same documented C layout as JOBOBJECT_BASIC_PROCESS_ID_LIST, with a
        // bounded tail instead of its one-element flexible array. usize provides
        // the ULONG_PTR alignment on both 32- and 64-bit Windows.
        #[repr(C)]
        struct Ids { assigned: u32, listed: u32, ids: [usize; MAX_PROCESS_HANDLES] }
        let mut ids = Ids { assigned: 0, listed: 0, ids: [0; MAX_PROCESS_HANDLES] };
        // SAFETY: live job and correctly aligned writable variable-length buffer.
        let ok = unsafe { QueryInformationJobObject(self.0, JobObjectBasicProcessIdList,
            &mut ids as *mut _ as *mut _, std::mem::size_of_val(&ids) as u32, std::ptr::null_mut()) };
        if ok == 0 { return Err(format!("Lista do grupo falhou (limite de processos {MAX_PROCESS_HANDLES}): {}", std::io::Error::last_os_error())); }
        if ids.listed != ids.assigned || ids.listed as usize > MAX_PROCESS_HANDLES {
            return Err("Lista incompleta: limite de processos do grupo excedido.".into());
        }
        Ok(ids.ids[..ids.listed as usize].to_vec())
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
    #[cfg(windows)] members: std::collections::BTreeMap<u32, std::os::windows::io::OwnedHandle>,
    #[cfg(windows)] observation_error: Option<String>,
}
impl ProcessOwner {
    #[cfg(windows)]
    fn observe_members(&mut self) -> Result<(), String> {
        if let Some(error) = &self.observation_error { return Err(error.clone()); }
        let result = self.capture_members();
        // A failed/partial observation is not repaired by a later empty list.
        if let Err(error) = &result { self.observation_error = Some(error.clone()); }
        result
    }
    #[cfg(windows)]
    fn capture_members(&mut self) -> Result<(), String> {
        use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
        use windows_sys::Win32::System::{JobObjects::IsProcessInJob, Threading::*};
        #[cfg(test)] if hooks::faults().member_snapshot { return Err("injected member snapshot failure".into()); }
        #[cfg(not(test))] let limit = MAX_PROCESS_HANDLES;
        #[cfg(test)] let limit = hooks::faults().member_limit.unwrap_or(MAX_PROCESS_HANDLES).min(MAX_PROCESS_HANDLES);
        for id in self.job.process_ids()? {
            let pid = u32::try_from(id).map_err(|_| "PID do grupo inválido")?;
            if pid == self.child.id() || self.members.contains_key(&pid) { continue; }
            if self.members.len() + 1 >= limit { return Err("O limite de processos supervisionados foi excedido.".into()); }
            // Retain the process object BEFORE termination: job ActiveProcesses
            // can reach zero before that object's wait handle becomes signaled.
            // Query access checks the PID still identifies a member, not a reused
            // unrelated PID. No process is killed by PID. Failed opens fail closed.
            // SAFETY: the numeric PID came from the bounded job snapshot; handle
            // inheritance is disabled and null is checked before taking ownership.
            let raw = unsafe { OpenProcess(PROCESS_SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
            if raw.is_null() { return Err(format!("Abertura do processo {pid} falhou: {}", std::io::Error::last_os_error())); }
            // SAFETY: unique ownership of the live, non-inheritable process handle.
            let handle = unsafe { OwnedHandle::from_raw_handle(raw) };
            self.members.insert(pid, handle);
            let handle = self.members.get(&pid).expect("retained member");
            let mut member = 0;
            // SAFETY: live owned process/job handles and writable BOOL output.
            if unsafe { IsProcessInJob(handle.as_raw_handle(), self.job.0, &mut member) } == 0 || member == 0 {
                return Err(format!("Não foi possível confirmar a identidade do processo {pid}: {}", std::io::Error::last_os_error()));
            }
        }
        Ok(())
    }
    #[cfg(windows)]
    fn members_exited(&self) -> Result<bool, String> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::{Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT}, System::Threading::WaitForSingleObject};
        #[cfg(test)] if hooks::faults().member_wait { return Err("injected member wait failure".into()); }
        let mut exited = true;
        for handle in self.members.values() {
            // SAFETY: every retained handle has SYNCHRONIZE access and stays live
            // until confirmed finish, or permanently in quarantine on uncertainty.
            match unsafe { WaitForSingleObject(handle.as_raw_handle(), 0) } {
                WAIT_OBJECT_0 => {},
                WAIT_TIMEOUT => exited = false,
                _ => return Err(format!("Confirmação de descendente falhou: {}", std::io::Error::last_os_error())),
            }
        }
        #[cfg(test)] if hooks::faults().member_pending { return Ok(false); }
        Ok(exited)
    }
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
        #[cfg(windows)] {
            let info = self.job.accounting()?;
            // TotalProcesses counts lifetime admissions (including exited
            // members). Any missed short-lived process or spawn between the last
            // snapshot and termination makes the barrier uncertain, even if the
            // job is already empty. Never "repair" this by trusting an empty list.
            let known = self.members.len() + self.assigned as usize;
            if info.TotalProcesses as usize != known {
                // Diagnostic only: a second numeric snapshot cannot repair the
                // missing lifetime identity or change this fail-closed result.
                // Never log executable paths, argv, environment or captured output.
                let current_ids = self.job.process_ids();
                let retained_ids: Vec<_> = self.members.keys().copied().collect();
                return Err(format!("O grupo contém processos sem confirmação individual de encerramento. \
                    [job-coverage total={} active={} limit_terminated={} retained={} direct_assigned={} \
                    direct_pid={} retained_ids={retained_ids:?} current_ids={current_ids:?}]",
                    info.TotalProcesses, info.ActiveProcesses, info.TotalTerminatedProcesses,
                    self.members.len(), self.assigned, self.child.id()));
            }
            Ok(info.ActiveProcesses == 0)
        }
        #[cfg(unix)] {
            // kill(group, 0) confirms disappearance, not merely delivery of SIGKILL.
            if unsafe { libc::kill(-(self.child.id() as i32), 0) } == 0 { return Ok(false); }
            let error = std::io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::ESRCH) { Ok(true) } else { Err(error.to_string()) }
        }
    }
    fn confirm_exit(&mut self) -> Result<bool, String> {
        #[cfg(test)] if hooks::faults().child_wait { return Err("injected child wait failure".into()); }
        // Accounting is necessary but not a wait/signaling barrier for members.
        let exited = self.child.try_wait().map_err(|e| format!("Confirmação do processo: {e}"))?.is_some();
        #[cfg(windows)] let exited = exited && self.members_exited()?;
        // Sample coverage/accounting AFTER the handle waits: every known creator
        // must be signaled before the final check for a racing lifetime admission.
        let empty = self.tree_empty()?;
        Ok(exited && empty)
    }
    fn cleanup(&mut self) -> Result<(), String> {
        #[cfg(test)] hooks::before_cleanup(&self.child);
        #[cfg(windows)] let snapshot = self.observe_members();
        #[cfg(all(test, windows))] hooks::after_snapshot(&self.child);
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
        // Still attempt termination when enumeration/opening failed; keep every
        // captured handle and the strong lease in quarantine regardless of kill.
        #[cfg(windows)] snapshot?;
        termination?;
        let start = Instant::now();
        #[cfg(not(test))] let deadline = Duration::from_secs(2);
        #[cfg(test)] let deadline = hooks::faults().cleanup_deadline.unwrap_or(Duration::from_secs(2));
        loop {
            if self.confirm_exit()? { return Ok(()); }
            if start.elapsed() >= deadline { return Err("O encerramento do grupo não foi confirmado após o prazo de encerramento.".into()); }
            std::thread::sleep(Duration::from_millis(10));
        }
    }
    fn quarantine(self) -> String {
        let leases = quarantine::poison(&self.leases);
        quarantine::retain((self, leases)); // Child, primary thread, all member handles, job and strong OS leases.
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
        #[cfg(windows)] members: std::collections::BTreeMap::new(),
        #[cfg(windows)] observation_error: None,
    }) };
    let result = (|| {
        let owner = owned.inner.as_mut().expect("owned child");
        owner.start()?;
        #[cfg(test)] hooks::after_start(&owner.child);
        let start = Instant::now();
        loop {
            // Retain lifetime identities while running, not just active PIDs at
            // cleanup. A short-lived member missed between polls fails closed via
            // TotalProcesses rather than silently bypassing individual waits.
            #[cfg(windows)] owner.observe_members()?;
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
        pub member_snapshot: bool,
        pub member_wait: bool,
        pub member_pending: bool,
        pub member_limit: Option<usize>,
        pub cleanup_deadline: Option<Duration>,
        pub before_assignment: Option<fn(&Child)>,
        pub before_cleanup: Option<fn(&Child)>,
        pub after_start: Option<fn(&Child)>,
        pub after_snapshot: Option<fn(&Child)>,
    }
    thread_local! { static FAULTS: std::cell::Cell<Faults> = std::cell::Cell::new(Faults::default()); }
    pub fn faults() -> Faults { FAULTS.with(|faults| faults.get()) }
    pub fn set(faults: Faults) { FAULTS.with(|value| value.set(faults)); }
    #[cfg(windows)]
    pub fn before_assignment(child: &Child) { if let Some(hook) = faults().before_assignment { hook(child); } }
    pub fn before_cleanup(child: &Child) { if let Some(hook) = faults().before_cleanup { hook(child); } }
    pub fn after_start(child: &Child) { if let Some(hook) = faults().after_start { hook(child); } }
    #[cfg(windows)]
    pub fn after_snapshot(child: &Child) { if let Some(hook) = faults().after_snapshot { hook(child); } }
}
