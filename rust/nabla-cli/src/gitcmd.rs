//! 사용자 레포에서 도는 이 프로그램 자신의 git — 파이썬 `workspace._git` 와 같은 규칙.
//! `git -C <폴더> -c core.fsmonitor=false …` 로 부르고(레포 설정이 fsmonitor 로 명령을 걸어 두지 못하게), 환경에서 키 · 토큰 · 실행 중
//! git 설정을 벗기고(`childenv::scrub`), 30초 상한을 두고, Windows 에서는 콘솔 창을 띄우지 않는다.

use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub const GIT_MISSING_REFUSAL: &str = "This folder needs git, but git is not installed (or not on PATH) — install git, then try again";
const TIMEOUT: Duration = Duration::from_secs(30);

pub struct GitOutput {
    pub ok: bool,
    pub stdout: String,
}

#[derive(Debug)]
pub enum GitError {
    Missing,
    Failed,
}

pub fn git(path: &Path, args: &[&str]) -> Result<GitOutput, GitError> {
    let mut command = Command::new("git");
    command.arg("-C").arg(path).args(["-c", "core.fsmonitor=false"]).args(args);
    crate::childenv::scrub(&mut command);
    run(&mut command, TIMEOUT)
}

fn run(command: &mut Command, timeout: Duration) -> Result<GitOutput, GitError> {
    command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    let deadline = Instant::now() + timeout;
    let (mut child, group) = platform::spawn(command).map_err(|err| match err.kind() {
        std::io::ErrorKind::NotFound => GitError::Missing,
        _ => GitError::Failed,
    })?;
    let result = collect(&mut child, deadline);
    if result.is_err() {
        group.terminate();
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

// 출력이 닫히기 전에는 그룹 리더를 회수하지 않는다. 부모만 먼저 끝나도 Unix 그룹 번호가 재사용되지 않는다.
fn collect(child: &mut std::process::Child, deadline: Instant) -> Result<GitOutput, GitError> {
    let mut pipe = child.stdout.take().ok_or(GitError::Failed)?;
    platform::prepare(&pipe).map_err(|_| GitError::Failed)?;
    let mut bytes = Vec::new();
    let mut buf = [0; 16384];
    let mut eof = false;
    while Instant::now() < deadline {
        if !eof {
            match platform::read(&mut pipe, &mut buf) {
                Ok(0) => eof = true,
                Ok(n) => {
                    bytes.extend_from_slice(&buf[..n]);
                    continue;
                }
                Err(err) if err.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {}
                Err(_) => return Err(GitError::Failed),
            }
        }
        if eof && let Some(status) = child.try_wait().map_err(|_| GitError::Failed)? {
            return Ok(GitOutput { ok: status.success(), stdout: String::from_utf8_lossy(&bytes).into_owned() });
        }
        std::thread::sleep(deadline.saturating_duration_since(Instant::now()).min(Duration::from_millis(10)));
    }
    Err(GitError::Failed)
}

#[cfg(unix)]
mod platform {
    use std::io::{self, Read};
    use std::os::fd::AsRawFd;
    use std::os::unix::process::CommandExt;
    use std::process::{Child, ChildStdout, Command};

    pub struct Group(libc::pid_t);

    pub fn spawn(command: &mut Command) -> io::Result<(Child, Group)> {
        let child = command.process_group(0).spawn()?;
        let group = Group(child.id() as libc::pid_t);
        Ok((child, group))
    }

    impl Group {
        pub fn terminate(&self) {
            // 이 자식 전용 그룹이며 리더는 아직 회수하지 않았다.
            unsafe { libc::killpg(self.0, libc::SIGKILL) };
        }
    }

    pub fn prepare(pipe: &ChildStdout) -> io::Result<()> {
        let fd = pipe.as_raw_fd();
        let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
        if flags == -1 || unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) } == -1 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    pub fn read(pipe: &mut ChildStdout, buf: &mut [u8]) -> io::Result<usize> {
        pipe.read(buf)
    }
}

#[cfg(windows)]
mod platform {
    use std::io::{self, Read};
    use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
    use std::os::windows::process::CommandExt;
    use std::process::{Child, ChildStdout, Command};
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::Foundation::{HANDLE, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, TH32CS_SNAPTHREAD, THREADENTRY32, Thread32First, Thread32Next,
    };
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JobObjectExtendedLimitInformation, SetInformationJobObject, TerminateJobObject,
    };
    use windows_sys::Win32::System::Pipes::PeekNamedPipe;
    use windows_sys::Win32::System::Threading::{CREATE_NO_WINDOW, CREATE_SUSPENDED, OpenThread, ResumeThread, THREAD_SUSPEND_RESUME};

    pub struct Group(OwnedHandle);

    fn owned(handle: HANDLE) -> io::Result<OwnedHandle> {
        if handle.is_null() || handle == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        Ok(unsafe { OwnedHandle::from_raw_handle(handle) })
    }

    impl Group {
        fn new_kill_on_close() -> io::Result<Self> {
            let job = owned(unsafe { CreateJobObjectW(null(), null()) })?;
            let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = unsafe {
                SetInformationJobObject(
                    job.as_raw_handle(),
                    JobObjectExtendedLimitInformation,
                    (&raw const info).cast(),
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                )
            };
            if ok == 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(Self(job))
        }

        pub fn terminate(&self) {
            unsafe { TerminateJobObject(self.0.as_raw_handle(), 1) };
        }
    }

    // 최소 지원판 Rust 1.89 의 Child 는 주 스레드 핸들을 공개하지 않는다. 시작 전이라 이 프로세스의 스레드는 하나다.
    fn resume(pid: u32) -> io::Result<()> {
        let snapshot = owned(unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0) })?;
        let mut entry = THREADENTRY32 { dwSize: size_of::<THREADENTRY32>() as u32, ..Default::default() };
        let mut ok = unsafe { Thread32First(snapshot.as_raw_handle(), &mut entry) };
        while ok != 0 {
            if entry.th32OwnerProcessID == pid {
                let thread = owned(unsafe { OpenThread(THREAD_SUSPEND_RESUME, 0, entry.th32ThreadID) })?;
                if unsafe { ResumeThread(thread.as_raw_handle()) } == u32::MAX {
                    return Err(io::Error::last_os_error());
                }
                return Ok(());
            }
            ok = unsafe { Thread32Next(snapshot.as_raw_handle(), &mut entry) };
        }
        Err(io::Error::last_os_error())
    }

    pub(super) fn spawn_suspended(command: &mut Command) -> io::Result<(Child, Group)> {
        let group = Group::new_kill_on_close()?;
        // Rust 1.89 의 Command 는 생성 시 Job 목록을 받지 못한다. 배정 전까지 부모의 강제 종료는 막을 수 없으므로
        // Job 설정을 먼저 마치고, 자식이 코드를 한 줄도 실행하기 전에 곧바로 배정한다.
        let mut child = command.creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED).spawn()?;
        if unsafe { AssignProcessToJobObject(group.0.as_raw_handle(), child.as_raw_handle()) } == 0 {
            // 아직 Job 밖이므로 핸들을 닫아도 끝나지 않는다. 직접 종료한 경우에만 기다린다.
            let err = io::Error::last_os_error();
            child.kill()?;
            child.wait()?;
            return Err(err);
        }
        Ok((child, group))
    }

    pub fn spawn(command: &mut Command) -> io::Result<(Child, Group)> {
        let (mut child, group) = spawn_suspended(command)?;
        if let Err(err) = resume(child.id()) {
            // 마지막 Job 핸들을 먼저 닫아 정지된 자식도 종료한 뒤 회수한다.
            drop(group);
            child.wait()?;
            return Err(err);
        }
        Ok((child, group))
    }

    pub fn prepare(_: &ChildStdout) -> io::Result<()> {
        Ok(())
    }

    pub fn read(pipe: &mut ChildStdout, buf: &mut [u8]) -> io::Result<usize> {
        // 읽는 쪽은 이 스레드 하나다. 이미 들어온 바이트만 읽으면 자손이 파이프를 쥐고 있어도 막히지 않는다.
        let mut available = 0;
        if unsafe { PeekNamedPipe(pipe.as_raw_handle(), null_mut(), 0, null_mut(), &mut available, null_mut()) } == 0 {
            let err = io::Error::last_os_error();
            return if err.kind() == io::ErrorKind::BrokenPipe { Ok(0) } else { Err(err) };
        }
        if available == 0 {
            return Err(io::ErrorKind::WouldBlock.into());
        }
        let len = buf.len().min(available as usize);
        pipe.read(&mut buf[..len])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;
    use std::net::{TcpListener, TcpStream};

    fn helper(mode: &str) -> Command {
        let mut cmd = Command::new(std::env::current_exe().unwrap());
        cmd.args(["--exact", "gitcmd::tests::pipe_helper", "--nocapture"]).env("NABLA_TEST_GIT_PIPE", mode);
        cmd
    }

    #[test]
    fn pipe_helper() {
        match std::env::var("NABLA_TEST_GIT_PIPE").as_deref() {
            Ok("parent") => {
                #[expect(clippy::zombie_processes, reason = "파이프를 물려받은 손주보다 부모가 먼저 끝나야 하는 회귀 시험")]
                let _holder = helper("holder").spawn().unwrap();
            }
            Ok("holder") => {
                let mut socket = TcpStream::connect(std::env::var("NABLA_TEST_GIT_ADDR").unwrap()).unwrap();
                socket.set_read_timeout(Some(Duration::from_secs(20))).unwrap();
                let _ = socket.read(&mut [0]);
            }
            Ok("output") => print!("{}", "x".repeat(256 * 1024)),
            _ => {}
        }
    }

    #[test]
    fn drains_more_than_a_pipe_buffer() {
        let output = run(&mut helper("output"), Duration::from_secs(10)).unwrap();
        assert!(output.ok && output.stdout.contains(&"x".repeat(256 * 1024)));
    }

    #[cfg(windows)]
    #[test]
    fn closing_job_before_resume_terminates_suspended_child() {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT};
        use windows_sys::Win32::System::Threading::WaitForSingleObject;

        let (mut child, group) = platform::spawn_suspended(&mut helper("output")).unwrap();
        let before = unsafe { WaitForSingleObject(child.as_raw_handle(), 0) };
        drop(group);
        let after = unsafe { WaitForSingleObject(child.as_raw_handle(), 3000) };
        // 설정이 빠져도 시험이 정지된 프로세스를 남기거나 끝없이 기다리지 않게 한다.
        if after != WAIT_OBJECT_0 {
            let _ = child.kill();
        }
        assert_eq!(before, WAIT_TIMEOUT);
        assert_eq!(after, WAIT_OBJECT_0);
        child.wait().unwrap();
    }

    #[test]
    fn times_out_and_kills_a_descendant_holding_stdout_after_parent_exit() {
        check_timeout("parent");
    }

    #[test]
    fn times_out_while_the_direct_child_is_alive() {
        check_timeout("holder");
    }

    fn check_timeout(mode: &str) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let mut cmd = helper(mode);
        cmd.env("NABLA_TEST_GIT_ADDR", listener.local_addr().unwrap().to_string());
        let start = Instant::now();
        assert!(matches!(run(&mut cmd, Duration::from_secs(3)), Err(GitError::Failed)));
        assert!(start.elapsed() < Duration::from_secs(8));
        listener.set_nonblocking(true).unwrap();
        let (mut socket, _) = listener.accept().expect("pipe holder started");
        socket.set_nonblocking(false).unwrap();
        socket.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
        match socket.read(&mut [0]) {
            Ok(0) => {}
            Err(e) if e.kind() == std::io::ErrorKind::ConnectionReset => {}
            other => panic!("pipe holder still running: {other:?}"),
        }
    }
}
