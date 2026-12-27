//! 자식 프로세스가 데몬보다 오래 살지 못하게 하는 그릇.
//!
//! Windows 는 Job Object 다 — `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 를 건 job 의 마지막 핸들이 닫히면(정상 종료든 데몬이 죽어 OS 가 핸들을
//! 거두든) 안의 프로세스가 전부 끝난다. job 에 든 프로세스가 띄운 손주도 job 을 물려받는다. 데몬 자신을 넣으면(`assign_current_process`)
//! 띄운 자식이 처음부터 job 안에서 태어나 "띄운 뒤 넣기 전" 의 틈이 없다.
//!
//! POSIX 는 프로세스 그룹으로 흉내 낸다 — 자식을 자기 그룹의 우두머리로 띄우고(`prepare_command`) 놓을 때 그룹째 `SIGKILL` 한다.
//! 사라진 그룹은 목록에서 빼고(번호가 다시 쓰인 뒤 엉뚱한 그룹을 죽이지 않게) 끝낸 그룹도 잊는다. 자기 그룹을 새로 만든 손주(대화형 셸의
//! 작업 제어)는 그룹째 보내는 신호에 걸리지 않는다. 데몬이 `SIGKILL` 로 죽으면 이 정리는 돌지 못한다(Windows 와 다른 점이다).

use std::io;

#[cfg(windows)]
mod imp {
    use std::io;
    use std::mem::{size_of, zeroed};
    use std::os::windows::io::AsRawHandle;
    use std::ptr::null;

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOBOBJECT_BASIC_ACCOUNTING_INFORMATION,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JobObjectBasicAccountingInformation, JobObjectExtendedLimitInformation,
        QueryInformationJobObject, SetInformationJobObject, TerminateJobObject,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE};

    pub struct JobObject {
        handle: HANDLE,
    }

    // job 핸들은 커널 객체라 어느 스레드에서 써도 된다.
    unsafe impl Send for JobObject {}
    unsafe impl Sync for JobObject {}

    impl JobObject {
        pub fn new_kill_on_close() -> io::Result<Self> {
            let handle = unsafe { CreateJobObjectW(null(), null()) };
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            let job = JobObject { handle };
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = unsafe {
                SetInformationJobObject(
                    job.handle,
                    JobObjectExtendedLimitInformation,
                    (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                )
            };
            if ok == 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(job)
        }

        fn assign_handle(&self, process: HANDLE) -> io::Result<()> {
            if unsafe { AssignProcessToJobObject(self.handle, process) } == 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        }

        pub fn assign_child(&self, child: &std::process::Child) -> io::Result<()> {
            self.assign_handle(child.as_raw_handle() as HANDLE)
        }

        pub fn assign_pid(&self, pid: u32) -> io::Result<()> {
            let process = unsafe { OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid) };
            if process.is_null() {
                return Err(io::Error::last_os_error());
            }
            let assigned = self.assign_handle(process);
            unsafe { CloseHandle(process) };
            assigned
        }

        pub fn assign_current_process(&self) -> io::Result<()> {
            self.assign_handle(unsafe { GetCurrentProcess() })
        }

        pub fn active_processes(&self) -> io::Result<u32> {
            let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = unsafe { zeroed() };
            let ok = unsafe {
                QueryInformationJobObject(
                    self.handle,
                    JobObjectBasicAccountingInformation,
                    (&mut info as *mut JOBOBJECT_BASIC_ACCOUNTING_INFORMATION).cast(),
                    size_of::<JOBOBJECT_BASIC_ACCOUNTING_INFORMATION>() as u32,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(info.ActiveProcesses)
        }

        pub fn terminate(&self) -> io::Result<()> {
            if unsafe { TerminateJobObject(self.handle, 1) } == 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        }
    }

    impl Drop for JobObject {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.handle) };
        }
    }

    pub fn prepare_command(_command: &mut std::process::Command) {}
}

#[cfg(unix)]
mod imp {
    use std::io;
    use std::os::unix::process::CommandExt;
    use std::sync::Mutex;

    pub struct JobObject {
        groups: Mutex<Vec<i32>>,
    }

    /// 그룹이 아직 있는가 — 남은 구성원이 하나라도 있으면(좀비 포함) 그 번호는 다른 그룹에 다시 쓰이지 않는다.
    fn group_exists(group: i32) -> bool {
        let signalled = unsafe { libc::kill(-group, 0) } == 0;
        signalled || io::Error::last_os_error().raw_os_error() != Some(libc::ESRCH)
    }

    impl JobObject {
        pub fn new_kill_on_close() -> io::Result<Self> {
            Ok(JobObject { groups: Mutex::new(Vec::new()) })
        }

        fn groups(&self) -> std::sync::MutexGuard<'_, Vec<i32>> {
            let mut groups = self.groups.lock().unwrap_or_else(|e| e.into_inner());
            // 이미 사라진 그룹은 뺀다 — 번호가 남의 새 그룹에 다시 쓰인 뒤에 `killpg` 하면 엉뚱한 그룹이 죽는다
            groups.retain(|g| group_exists(*g));
            groups
        }

        pub fn assign_child(&self, child: &std::process::Child) -> io::Result<()> {
            self.assign_pid(child.id())
        }

        /// `pid` 는 자기 그룹의 우두머리여야 한다(`prepare_command` 로 띄운 자식 · portable-pty 의 자식은 setsid 로 그렇다).
        pub fn assign_pid(&self, pid: u32) -> io::Result<()> {
            let pgid = i32::try_from(pid).map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "pid out of range"))?;
            let mut groups = self.groups();
            if !groups.contains(&pgid) {
                groups.push(pgid);
            }
            Ok(())
        }

        pub fn assign_current_process(&self) -> io::Result<()> {
            Ok(())
        }

        pub fn active_processes(&self) -> io::Result<u32> {
            Ok(self.groups().len() as u32)
        }

        /// 그룹마다 `SIGKILL` 을 보내고 목록을 비운다 — 다 끝낸 그룹의 번호를 쥐고 있다가 뒤에 다시 보내지 않게.
        pub fn terminate(&self) -> io::Result<()> {
            let mut groups = self.groups();
            for group in groups.drain(..) {
                unsafe { libc::killpg(group, libc::SIGKILL) };
            }
            Ok(())
        }
    }

    impl Drop for JobObject {
        fn drop(&mut self) {
            let _ = self.terminate();
        }
    }

    pub fn prepare_command(command: &mut std::process::Command) {
        command.process_group(0);
    }
}

/// 닫히면 안의 프로세스를 모두 끝내는 그릇. `Drop` 이 곧 정리다.
pub struct JobObject(imp::JobObject);

impl JobObject {
    pub fn new_kill_on_close() -> io::Result<Self> {
        imp::JobObject::new_kill_on_close().map(JobObject)
    }

    pub fn assign_child(&self, child: &std::process::Child) -> io::Result<()> {
        self.0.assign_child(child)
    }

    pub fn assign_pid(&self, pid: u32) -> io::Result<()> {
        self.0.assign_pid(pid)
    }

    /// 이 프로세스 자신을 넣는다 — 이후 띄우는 자식은 모두 job 안에서 태어난다(Windows). POSIX 에서는 아무것도 하지 않는다.
    pub fn assign_current_process(&self) -> io::Result<()> {
        self.0.assign_current_process()
    }

    pub fn active_processes(&self) -> io::Result<u32> {
        self.0.active_processes()
    }

    pub fn terminate(&self) -> io::Result<()> {
        self.0.terminate()
    }
}

/// 자식을 job 에 넣을 수 있는 모양으로 띄우게 준비한다 — POSIX 는 자기 프로세스 그룹, Windows 는 할 일이 없다.
pub fn prepare_command(command: &mut std::process::Command) {
    imp::prepare_command(command)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};

    fn long_child() -> Command {
        if cfg!(windows) {
            let mut c = Command::new("ping");
            c.args(["-n", "60", "127.0.0.1"]);
            c
        } else {
            let mut c = Command::new("sleep");
            c.arg("60");
            c
        }
    }

    fn wait_exit(child: &mut std::process::Child, within: Duration) -> bool {
        let deadline = Instant::now() + within;
        while Instant::now() < deadline {
            if child.try_wait().unwrap().is_some() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        false
    }

    #[test]
    fn closing_the_job_kills_the_assigned_child() {
        let job = JobObject::new_kill_on_close().unwrap();
        let mut command = long_child();
        prepare_command(&mut command);
        let mut child = command.stdout(Stdio::null()).spawn().unwrap();
        job.assign_child(&child).unwrap();
        assert_eq!(job.active_processes().unwrap(), 1);
        assert!(child.try_wait().unwrap().is_none(), "the child is still running");
        drop(job);
        assert!(wait_exit(&mut child, Duration::from_secs(10)), "the child outlived its job");
    }

    #[test]
    fn terminate_ends_children_assigned_by_pid() {
        let job = JobObject::new_kill_on_close().unwrap();
        let mut command = long_child();
        prepare_command(&mut command);
        let mut child = command.stdout(Stdio::null()).spawn().unwrap();
        job.assign_pid(child.id()).unwrap();
        job.terminate().unwrap();
        assert!(wait_exit(&mut child, Duration::from_secs(10)), "terminate left the child running");
    }

    #[cfg(windows)]
    #[test]
    fn grandchildren_inherit_the_job() {
        let job = JobObject::new_kill_on_close().unwrap();
        // 둘째 ping 은 첫 ping 이 끝난 1초 뒤에 뜬다 — 그때 cmd 는 이미 job 안이라 손주가 job 을 물려받는지를 틈 없이 잰다.
        let mut child =
            Command::new("cmd").args(["/C", "ping -n 2 127.0.0.1 >NUL & ping -n 60 127.0.0.1 >NUL"]).stdout(Stdio::null()).spawn().unwrap();
        job.assign_child(&child).unwrap();
        let deadline = Instant::now() + Duration::from_secs(10);
        while job.active_processes().unwrap() < 2 && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(25));
        }
        assert!(job.active_processes().unwrap() >= 2, "ping started inside the job");
        drop(job);
        assert!(wait_exit(&mut child, Duration::from_secs(10)));
    }
}
