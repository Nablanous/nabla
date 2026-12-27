//! Windows Job Object — 셸이 띄운 백엔드와 그 자손이 셸보다 오래 살지 않게 한다(D146 · D117).
//!
//! Electron 판은 libuv 가 자식을 넣는 Job 에 기댔다(그 Job 은 손자를 조용히 내보내 백엔드 자신의 Job 이 에이전트를 거뒀다). 여기서는 백엔드를
//! 멈춘 채 만들어 kill-on-close Job 에 넣은 뒤 깨운다 — 손자까지 처음부터 그 안에서 뜨고, 셸이 어떻게 끝나든 핸들이 닫히며 트리 전체가 끝난다.
//! 일부러 Job 을 벗어나야 하는 것(업데이트 설치 프로그램)은 `CREATE_BREAKAWAY_FROM_JOB` 으로 뜰 수 있게 `BREAKAWAY_OK` 를 둔다.
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;
pub const CREATE_SUSPENDED: u32 = 0x0000_0004;
pub const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;
pub const DETACHED_PROCESS: u32 = 0x0000_0008;

#[cfg(windows)]
mod imp {
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{CloseHandle, HANDLE};
    use windows::Win32::System::Diagnostics::ToolHelp::{CreateToolhelp32Snapshot, Thread32First, Thread32Next, TH32CS_SNAPTHREAD, THREADENTRY32};
    use windows::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicAccountingInformation, JobObjectExtendedLimitInformation, QueryInformationJobObject,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_BREAKAWAY_OK, JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows::Win32::System::Threading::{OpenProcess, OpenThread, ResumeThread, TerminateProcess, PROCESS_TERMINATE, THREAD_SUSPEND_RESUME};

    pub struct Job(HANDLE);

    // SAFETY: Job 핸들은 어느 스레드에서 써도 되는 커널 객체다.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn kill_on_close() -> Result<Job, String> {
            // SAFETY: 이름 없는 Job 을 만들고 그 한도 칸만 채운다.
            unsafe {
                let handle = CreateJobObjectW(None, PCWSTR::null()).map_err(|e| e.to_string())?;
                let job = Job(handle);
                let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
                info.BasicLimitInformation.LimitFlags =
                    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
                SetInformationJobObject(
                    job.0,
                    JobObjectExtendedLimitInformation,
                    std::ptr::from_ref(&info).cast(),
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                )
                .map_err(|e| e.to_string())?;
                Ok(job)
            }
        }

        pub fn assign(&self, child: &Child) -> Result<(), String> {
            // SAFETY: 핸들은 `child` 가 사는 동안 유효하다.
            unsafe { AssignProcessToJobObject(self.0, HANDLE(child.as_raw_handle())).map_err(|e| e.to_string()) }
        }

        /// Job 안의 프로세스 전부를 끝낸다 — 부모(백엔드)가 먼저 끝났어도 그 자손은 Job 안에 남아 있으므로 함께 끝난다.
        pub fn terminate(&self) {
            // SAFETY: 우리 Job 핸들이다.
            unsafe {
                let _ = TerminateJobObject(self.0, 1);
            }
        }

        /// 지금 Job 안에서 도는 프로세스의 수.
        pub fn active_processes(&self) -> Option<u32> {
            let mut info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION::default();
            // SAFETY: 우리 Job 핸들이고, 칸의 크기를 그대로 넘긴다.
            unsafe {
                QueryInformationJobObject(
                    Some(self.0),
                    JobObjectBasicAccountingInformation,
                    std::ptr::from_mut(&mut info).cast(),
                    std::mem::size_of::<JOBOBJECT_BASIC_ACCOUNTING_INFORMATION>() as u32,
                    None,
                )
                .ok()?;
            }
            Some(info.ActiveProcesses)
        }
    }

    /// 멈춘 채 만든 자식을 Job 에 넣고 깨운다. Job 을 못 만들었거나, 못 넣었거나, 못 깨웠으면 깨우지 않은 채로 끝낸다 — Job 밖에서 도는 백엔드는
    /// 없다(손자가 셸보다 오래 사는 길이 거기서 열린다).
    pub fn adopt_suspended(child: &mut Child, job: Result<Job, String>) -> Result<Job, String> {
        let adopted = job.and_then(|job| job.assign(child).map(|()| job)).and_then(|job| resume_process(child.id()).map(|()| job));
        if adopted.is_err() {
            let _ = child.kill();
            let _ = child.wait();
        }
        adopted
    }

    impl Drop for Job {
        fn drop(&mut self) {
            // SAFETY: 한 번만 닫는다 — 닫히면 kill-on-close 가 남은 프로세스를 거둔다.
            unsafe {
                let _ = CloseHandle(self.0);
            }
        }
    }

    /// 멈춘 채 만든 프로세스의 스레드를 깨운다(갓 만든 프로세스에는 스레드가 하나다).
    pub fn resume_process(pid: u32) -> Result<(), String> {
        // SAFETY: 스냅숏 · 스레드 핸들은 이 함수 안에서 닫는다.
        unsafe {
            let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0).map_err(|e| e.to_string())?;
            let mut entry = THREADENTRY32 { dwSize: std::mem::size_of::<THREADENTRY32>() as u32, ..Default::default() };
            let mut resumed = 0;
            let mut more = Thread32First(snapshot, &mut entry).is_ok();
            while more {
                if entry.th32OwnerProcessID == pid {
                    if let Ok(thread) = OpenThread(THREAD_SUSPEND_RESUME, false, entry.th32ThreadID) {
                        if ResumeThread(thread) != u32::MAX {
                            resumed += 1;
                        }
                        let _ = CloseHandle(thread);
                    }
                }
                more = Thread32Next(snapshot, &mut entry).is_ok();
            }
            let _ = CloseHandle(snapshot);
            if resumed == 0 {
                return Err(format!("no thread of process {pid} could be resumed"));
            }
            Ok(())
        }
    }

    /// 지금 도는 프로세스의 사실 — 스냅숏 한 번으로 부모 · 이름을 읽고, 만든 시각은 물을 때 연다(열 수 없는 프로세스는 0).
    pub fn process_facts() -> impl Fn(u32) -> Option<crate::port::ProcFacts> {
        use std::collections::HashMap;
        use windows::Win32::Foundation::FILETIME;
        use windows::Win32::System::Diagnostics::ToolHelp::{Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS};
        use windows::Win32::System::Threading::{GetProcessTimes, PROCESS_QUERY_LIMITED_INFORMATION};

        let mut rows: HashMap<u32, (u32, String)> = HashMap::new();
        // SAFETY: 스냅숏 핸들은 이 블록 안에서 닫는다.
        unsafe {
            if let Ok(snapshot) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) {
                let mut entry = PROCESSENTRY32W { dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
                let mut more = Process32FirstW(snapshot, &mut entry).is_ok();
                while more {
                    let len = entry.szExeFile.iter().position(|&c| c == 0).unwrap_or(entry.szExeFile.len());
                    rows.insert(entry.th32ProcessID, (entry.th32ParentProcessID, String::from_utf16_lossy(&entry.szExeFile[..len])));
                    more = Process32NextW(snapshot, &mut entry).is_ok();
                }
                let _ = CloseHandle(snapshot);
            }
        }
        let created = |pid: u32| -> u64 {
            // SAFETY: 핸들은 이 함수 안에서 닫는다.
            unsafe {
                let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else { return 0 };
                let (mut made, mut exit, mut kernel, mut user) = (FILETIME::default(), FILETIME::default(), FILETIME::default(), FILETIME::default());
                let ok = GetProcessTimes(handle, &mut made, &mut exit, &mut kernel, &mut user).is_ok();
                let _ = CloseHandle(handle);
                if ok {
                    (u64::from(made.dwHighDateTime) << 32) | u64::from(made.dwLowDateTime)
                } else {
                    0
                }
            }
        };
        move |pid| {
            let (parent, name) = rows.get(&pid)?.clone();
            Some(crate::port::ProcFacts { parent, name, created: created(pid) })
        }
    }

    /// 셸이 띄우지 않은 프로세스를 끝낸다 — 이미 없으면 false(끝낼 것이 없다).
    pub fn terminate_pid(pid: u32) -> bool {
        // SAFETY: 핸들은 이 함수 안에서 닫는다.
        unsafe {
            let Ok(handle) = OpenProcess(PROCESS_TERMINATE, false, pid) else { return false };
            let _ = TerminateProcess(handle, 1);
            let _ = CloseHandle(handle);
            true
        }
    }
}

#[cfg(windows)]
pub use imp::{adopt_suspended, process_facts, resume_process, terminate_pid, Job};

#[cfg(not(windows))]
pub fn terminate_pid(pid: u32) -> bool {
    std::process::Command::new("kill").arg(pid.to_string()).status().is_ok_and(|s| s.success())
}

/// Windows 밖에서는 프로세스 나무를 읽지 않는다 — 주인을 모르면 옛 판처럼 셋이 맞는 백엔드를 자기 것으로 본다.
#[cfg(not(windows))]
pub fn process_facts() -> impl Fn(u32) -> Option<crate::port::ProcFacts> {
    |_pid| None
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    use std::time::{Duration, Instant};

    /// cmd 의 따옴표 · 넘겨주기 문법은 Rust 의 인자 따옴표를 거치면 깨진다 — 명령 줄을 그대로 넘긴다.
    fn suspended(line: &str) -> std::process::Child {
        Command::new("cmd.exe").raw_arg(line).stdout(Stdio::null()).creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED).spawn().unwrap()
    }

    #[test]
    fn a_suspended_child_runs_inside_the_job_and_dies_with_it() {
        let mut child = suspended("/c ping -n 30 127.0.0.1");
        let job = adopt_suspended(&mut child, Job::kill_on_close()).unwrap();
        assert!(child.try_wait().unwrap().is_none(), "running after resume");
        let closed = Instant::now();
        drop(job);
        child.wait().unwrap();
        assert!(closed.elapsed() < Duration::from_secs(10), "closing the job ends the 30 s child at once");
    }

    #[test]
    fn a_child_that_cannot_enter_its_job_is_ended_without_ever_running() {
        let marker = std::env::temp_dir().join(format!("nabla-job-ran-{}.txt", std::process::id()));
        let _ = std::fs::remove_file(&marker);
        let mut child = suspended(&format!("/c echo ran> \"{}\"", marker.display()));
        let refused = adopt_suspended(&mut child, Err("no job".into()));
        assert!(refused.is_err());
        assert!(child.try_wait().unwrap().is_some(), "the suspended child was ended");
        std::thread::sleep(Duration::from_millis(300));
        assert!(!marker.exists(), "it never ran a single instruction of its command");
    }

    #[test]
    fn ending_the_job_ends_a_grandchild_whose_parent_already_exited() {
        let mut child = suspended("/c start \"\" /b ping -n 60 127.0.0.1 >nul");
        let job = adopt_suspended(&mut child, Job::kill_on_close()).unwrap();
        child.wait().unwrap();
        let end = Instant::now() + Duration::from_secs(5);
        while job.active_processes() == Some(0) && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(job.active_processes().is_some_and(|n| n >= 1), "the grandchild outlived its parent inside the job");
        job.terminate();
        let end = Instant::now() + Duration::from_secs(10);
        while job.active_processes() != Some(0) && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert_eq!(job.active_processes(), Some(0), "terminating the job ended the grandchild");
    }

    #[test]
    fn a_child_of_a_running_program_has_a_live_owner() {
        let mut child = suspended("/c ping -n 30 127.0.0.1 >nul");
        let job = adopt_suspended(&mut child, Job::kill_on_close()).unwrap();
        let facts = process_facts();
        let me = facts(std::process::id()).expect("the test process is in the snapshot");
        let row = facts(child.id()).expect("the child is in the snapshot");
        assert_eq!(row.parent, std::process::id());
        assert!(row.name.eq_ignore_ascii_case("cmd.exe"));
        assert!(row.created >= me.created && me.created > 0, "creation times are read");
        assert!(crate::port::has_live_owner(child.id(), &facts), "the test process that started it is running");
        drop(job);
        let _ = child.wait();
    }

    #[test]
    fn terminating_a_missing_pid_reports_nothing_to_end() {
        assert!(!terminate_pid(u32::MAX - 1));
    }
}
