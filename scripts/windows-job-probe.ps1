# Windows-only root-cause probe. No app code, media, installs, or persistent state.
# Rust baseline: src-tauri/src/tool_updates/process.rs:292-295 already uses NO_WINDOW|SUSPENDED.
# ABI references: Microsoft Learn /windows/win32/api/winnt/ns-winnt-
# jobobject_basic_accounting_information, jobobject_basic_process_id_list,
# jobobject_basic_limit_information, jobobject_extended_limit_information;
# /api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute.
$ErrorActionPreference = 'Stop'
try {
    Add-Type -ErrorAction Stop -WarningAction SilentlyContinue -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
public static class WindowsJobProbe {
    const uint SUSPENDED=4, NO_WINDOW=0x08000000, DETACHED=8, EXTENDED=0x00080000;
    const int Cap=16;
    public static int Failed;
    static readonly List<object> Rows=new List<object>();
    [StructLayout(LayoutKind.Sequential)] struct Accounting {
        public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime;
        public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses;
    }
    [StructLayout(LayoutKind.Sequential)] struct Ids {
        public uint Assigned, Listed;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst=Cap)] public UIntPtr[] Pids;
    }
    [StructLayout(LayoutKind.Sequential)] struct BasicLimit {
        public long ProcessTime, JobTime; public uint Flags; public UIntPtr Min, Max;
        public uint ActiveLimit; public UIntPtr Affinity; public uint Priority, Scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct Io { public ulong A,B,C,D,E,F; }
    [StructLayout(LayoutKind.Sequential)] struct Limits { public BasicLimit Basic; public Io Io; public UIntPtr A,B,C,D; }
    [StructLayout(LayoutKind.Sequential)] struct Security { public uint Size; public IntPtr Descriptor; public int Inherit; }
    [StructLayout(LayoutKind.Sequential)] struct Startup {
        public uint Size; public IntPtr Reserved, Desktop, Title; public uint X,Y,Width,Height,XChars,YChars,Fill,Flags;
        public ushort Show, ReservedSize; public IntPtr ReservedBytes, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)] struct StartupEx { public Startup Basic; public IntPtr Attributes; }
    [StructLayout(LayoutKind.Sequential)] struct Child { public IntPtr Process, Thread; public uint Pid, Tid; }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern IntPtr CreateJobObjectW(IntPtr s, string name);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool SetInformationJobObject(IntPtr j,int c,ref Limits v,uint n);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr j,IntPtr p);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool IsProcessInJob(IntPtr p,IntPtr j,out bool yes);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr j,int c,out Accounting v,uint n,IntPtr r);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr j,int c,ref Ids v,uint n,IntPtr r);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool CreateProcessW(string app,StringBuilder cmd,IntPtr ps,IntPtr ts,bool inherit,uint flags,IntPtr env,string cwd,ref StartupEx si,out Child pi);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern IntPtr CreateFileW(string p,uint access,uint share,ref Security s,uint disposition,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool InitializeProcThreadAttributeList(IntPtr list,int count,uint flags,ref UIntPtr size);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool UpdateProcThreadAttribute(IntPtr list,uint flags,UIntPtr key,IntPtr value,UIntPtr size,IntPtr previous,IntPtr returned);
    [DllImport("kernel32.dll")] static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError=true)] static extern uint WaitForSingleObject(IntPtr h,uint ms);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool TerminateJobObject(IntPtr j,uint code);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool TerminateProcess(IntPtr p,uint code);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool CloseHandle(IntPtr h);
    static void Check(bool ok) { if(!ok) throw new Win32Exception(Marshal.GetLastWin32Error()); }
    static void Require(bool ok) { if(!ok) throw new Win32Exception(87); }
    static int Code(Exception e) { return e is Win32Exception ? ((Win32Exception)e).NativeErrorCode : e.HResult; }
    static void Error(string mode,int iteration,uint flags,uint pid,string stage,Exception e) {
        Failed=1; Rows.Add(new {mode,iteration,flags,pid,stage,code=Code(e)});
    }
    static void Close(IntPtr h) { if(h!=IntPtr.Zero && h!=new IntPtr(-1)) Check(CloseHandle(h)); }
    static Accounting Count(IntPtr job) {
        Accounting a; Check(QueryInformationJobObject(job,1,out a,(uint)Marshal.SizeOf<Accounting>(),IntPtr.Zero)); return a;
    }
    static HashSet<int> Conhosts() {
        var ids=new HashSet<int>(); var ps=Process.GetProcessesByName("conhost");
        try { Require(ps.Length<=128); foreach(var p in ps) ids.Add(p.Id); }
        finally { foreach(var p in ps) p.Dispose(); }
        return ids;
    }
    static object Name(uint pid) {
        try { using(var p=Process.GetProcessById(checked((int)pid))) {
            string basename=p.ProcessName; return new {pid,basename=basename.Substring(0,Math.Min(64,basename.Length)),code=0};
        }} catch(Exception e) { return new {pid,basename=(string)null,code=Code(e)}; }
    }
    // Job PID snapshots establish membership; newConhostCandidates are ONLY temporal,
    // machine-wide candidates, never ownership evidence and NEVER termination targets.
    // ProcessName is extensionless basename only; accounting/PID/name queries are not atomic.
    static void Snap(string mode,int iteration,uint flags,Child child,IntPtr job,string stage,Stopwatch clock,
                     HashSet<int> baseline,bool assigned,bool inherited,bool runner) {
        var a=Count(job); var ids=new Ids {Pids=new UIntPtr[Cap]};
        Check(QueryInformationJobObject(job,3,ref ids,(uint)Marshal.SizeOf<Ids>(),IntPtr.Zero));
        if(ids.Listed>Cap || ids.Listed!=ids.Assigned) throw new Win32Exception(234);
        var members=new List<object>(); for(int n=0;n<ids.Listed;n++) members.Add(Name(checked((uint)ids.Pids[n].ToUInt64())));
        var candidates=new List<object>(); foreach(int pid in Conhosts()) if(!baseline.Contains(pid)) {
            if(candidates.Count==Cap) throw new Win32Exception(234); candidates.Add(new {pid,basename="conhost"});
        }
        Rows.Add(new {mode,iteration,flags,pid=child.Pid,stage,ms=clock.Elapsed.TotalMilliseconds,
            TotalProcesses=a.TotalProcesses,ActiveProcesses=a.ActiveProcesses,unexpectedTotal=assigned && a.TotalProcesses!=1,
            runnerInJob=runner,childInheritedJob=inherited,processes=members,newConhostCandidates=candidates});
    }
    static void NestJobSafeAssign(IntPtr job,IntPtr process) {
        // Same as current Rust: fresh empty job, no UI limits/breakaway, suspended child.
        // Preserve the runner's outer job; fail closed if nested assignment is rejected.
        Check(AssignProcessToJobObject(job,process));
        bool member; Check(IsProcessInJob(process,job,out member)); Require(member);
    }
    static void One(string mode,int iteration,uint consoleFlags) {
        uint flags=consoleFlags|SUSPENDED|EXTENDED; var clock=Stopwatch.StartNew(); string stage="setup";
        IntPtr job=IntPtr.Zero,input=IntPtr.Zero,output=IntPtr.Zero,attrs=IntPtr.Zero,handles=IntPtr.Zero;
        Child child=new Child(); bool assigned=false,initialized=false,inherited=false,runner=false;
        var baseline=new HashSet<int>();
        try {
            baseline=Conhosts(); Check(IsProcessInJob(new IntPtr(-1),IntPtr.Zero,out runner));
            job=CreateJobObjectW(IntPtr.Zero,null); Check(job!=IntPtr.Zero);
            var limits=new Limits(); limits.Basic.Flags=0x2000; // KILL_ON_JOB_CLOSE, not inherited.
            Check(SetInformationJobObject(job,9,ref limits,(uint)Marshal.SizeOf<Limits>()));
            var security=new Security {Size=(uint)Marshal.SizeOf<Security>(),Inherit=1};
            // Explicit non-pipe stdio, approximating Rust's null stdin / file-backed output.
            input=CreateFileW("NUL",0x80000000,3,ref security,3,0,IntPtr.Zero); Check(input!=new IntPtr(-1));
            output=CreateFileW("NUL",0x40000000,3,ref security,3,0,IntPtr.Zero); Check(output!=new IntPtr(-1));
            UIntPtr size=UIntPtr.Zero; bool sizing=InitializeProcThreadAttributeList(IntPtr.Zero,1,0,ref size);
            Require(!sizing && Marshal.GetLastWin32Error()==122 && size.ToUInt64()>0 && size.ToUInt64()<=65536);
            attrs=Marshal.AllocHGlobal(checked((int)size.ToUInt64()));
            Check(InitializeProcThreadAttributeList(attrs,1,0,ref size)); initialized=true;
            handles=Marshal.AllocHGlobal(2*IntPtr.Size); Marshal.WriteIntPtr(handles,0,input); Marshal.WriteIntPtr(handles,IntPtr.Size,output);
            Check(UpdateProcThreadAttribute(attrs,0,new UIntPtr(0x20002),handles,new UIntPtr((uint)(2*IntPtr.Size)),IntPtr.Zero,IntPtr.Zero));
            var si=new StartupEx {Attributes=attrs}; si.Basic.Size=(uint)Marshal.SizeOf<StartupEx>();
            si.Basic.Flags=0x100; si.Basic.Input=input; si.Basic.Output=output; si.Basic.Error=output;
            string system=Environment.GetFolderPath(Environment.SpecialFolder.System), app=System.IO.Path.Combine(system,"cmd.exe");
            stage="create";
            Check(CreateProcessW(app,new StringBuilder("\""+app+"\" /d /c echo probe"),IntPtr.Zero,IntPtr.Zero,true,flags,IntPtr.Zero,system,ref si,out child));
            Check(IsProcessInJob(child.Process,IntPtr.Zero,out inherited));
            Snap(mode,iteration,flags,child,job,"before_assign",clock,baseline,false,inherited,runner);
            stage="assign"; NestJobSafeAssign(job,child.Process); assigned=true;
            Snap(mode,iteration,flags,child,job,"before_resume",clock,baseline,true,inherited,runner);
            stage="resume"; uint previous=ResumeThread(child.Thread); Check(previous!=uint.MaxValue); Require(previous==1);
            for(int n=0;n<4;n++) {
                Snap(mode,iteration,flags,child,job,"after_resume_"+n,clock,baseline,true,inherited,runner); Thread.Sleep(5);
            }
            stage="direct_wait"; uint wait=WaitForSingleObject(child.Process,500); Check(wait!=uint.MaxValue);
            if(wait!=0) throw new Win32Exception(258);
            Snap(mode,iteration,flags,child,job,"direct_exited",clock,baseline,true,inherited,runner);
        } catch(Exception e) { Error(mode,iteration,flags,child.Pid,stage,e); }
        finally {
            try { if(job!=IntPtr.Zero) Check(TerminateJobObject(job,1)); }
            catch(Exception e) { Error(mode,iteration,flags,child.Pid,"terminate_job",e); }
            try {
                // An unassigned child must still be stopped even if job termination failed.
                if(child.Process!=IntPtr.Zero) {
                    if(!assigned) Check(TerminateProcess(child.Process,1));
                    uint wait=WaitForSingleObject(child.Process,500); Check(wait!=uint.MaxValue);
                    if(wait!=0) throw new Win32Exception(258);
                }
            } catch(Exception e) { Error(mode,iteration,flags,child.Pid,"cleanup_direct",e); }
            try {
                if(job!=IntPtr.Zero) {
                    var deadline=Stopwatch.StartNew(); while(Count(job).ActiveProcesses!=0 && deadline.ElapsedMilliseconds<500) Thread.Sleep(5);
                    Snap(mode,iteration,flags,child,job,"cleanup",clock,baseline,assigned,inherited,runner);
                    if(Count(job).ActiveProcesses!=0) throw new Win32Exception(258);
                }
            } catch(Exception e) { Error(mode,iteration,flags,child.Pid,"cleanup",e); }
            // Close the job FIRST so kill-on-close still protects every assigned process on an error path.
            foreach(IntPtr h in new[]{job,child.Thread,child.Process,input,output}) {
                try { Close(h); } catch(Exception e) { Error(mode,iteration,flags,child.Pid,"close",e); }
            }
            if(initialized) DeleteProcThreadAttributeList(attrs);
            if(attrs!=IntPtr.Zero) Marshal.FreeHGlobal(attrs); if(handles!=IntPtr.Zero) Marshal.FreeHGlobal(handles);
        }
    }
    public static object[] Run() {
        try {
            Require(IntPtr.Size==8 && Marshal.SizeOf<Accounting>()==48 && Marshal.OffsetOf<Accounting>("TotalProcesses").ToInt32()==36);
            Require(Marshal.SizeOf<Ids>()==8+Cap*IntPtr.Size && Marshal.OffsetOf<Ids>("Pids").ToInt32()==8);
            Require(Marshal.SizeOf<Limits>()==144 && Marshal.OffsetOf<BasicLimit>("Flags").ToInt32()==16);
            Require(Marshal.SizeOf<Startup>()==104 && Marshal.SizeOf<StartupEx>()==112 && Marshal.SizeOf<Child>()==24 && Marshal.SizeOf<Security>()==24);
            Rows.Add(new {stage="abi_ok",pointerBytes=IntPtr.Size,accountingBytes=48,pidHeaderBytes=8,pidCapacity=Cap,iterations=40});
            for(int i=0;i<40 && Failed==0;i++) {
                One("default_suspended",i,0);
                if(Failed==0) One("current_no_window_suspended",i,NO_WINDOW);
                if(Failed==0) One("detached_suspended",i,DETACHED);
            }
        } catch(Exception e) { Error("setup",0,0,0,"abi",e); }
        return Rows.ToArray();
    }
}
'@
    [WindowsJobProbe]::Run() | ForEach-Object { ConvertTo-Json -InputObject $_ -Depth 6 -Compress }
    exit [WindowsJobProbe]::Failed
} catch {
    # No exception messages/paths/compiler source: public numeric HRESULT only.
    Write-Output ('{"stage":"bootstrap_error","code":' + $_.Exception.HResult + '}')
    exit 1
}
