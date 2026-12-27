//! Nabla 의 네이티브 코어. 파이썬 백엔드에서 가장 무거운 자리를 같은 계약으로 옮긴다 — 모듈마다 정본이 된 파이썬 모듈을 머리 주석에 적는다.
//!
//! | 모듈 | 파이썬 정본 |
//! |---|---|
//! | `safepath` | `backend/safepath.py` · `backend/atomic_io.py` (D117) |
//! | `job_object` | 데스크톱 셸의 프로세스 위생 (D146) |
//! | `engine_verify` | `backend/chat_engine_supervisor.py` 의 `read_layer` |
//! | `usage_ledger` | `backend/usage_api_cost.py` · `usage_ledger.py` · `pricing.py` · `model_catalog.py` (D487 · D488 · D671) |
//! | `memory_store` | `backend/memory/store.py` · `revisions.py` 와 `migrations/` 의 SQLite 꼴 (D175 · D544) |
//! | `pty_manager` | `backend/terminal/session.py` (D107) |
//! | `secrets_crypto` | `backend/app_secrets.py` · `backend/nostr_codec.py` (D500 · D589) |
//! | `spend_guard` | `backend/spend_guard.py` · `spend_ledger.py` (D320) |

pub mod engine_verify;
pub mod job_object;
pub mod memory_store;
pub mod pty_manager;
pub mod safepath;
pub mod secrets_crypto;
pub mod spend_guard;
pub mod usage_ledger;

#[cfg(test)]
pub(crate) mod test_support {
    use std::path::Path;

    /// 폴더 링크 하나 — POSIX 는 심볼릭 링크, Windows 는 권한 없이 만들 수 있는 접합점(junction)이다.
    pub fn dir_link(link: &Path, target: &Path) {
        #[cfg(unix)]
        std::os::unix::fs::symlink(target, link).unwrap();
        #[cfg(windows)]
        {
            let status = std::process::Command::new("cmd")
                .args(["/C", "mklink", "/J"])
                .arg(link)
                .arg(target)
                .stdout(std::process::Stdio::null())
                .status()
                .unwrap();
            assert!(status.success(), "mklink /J failed");
        }
    }

    /// 그 pid 의 프로세스가 아직 도는가(거두지 않은 좀비는 POSIX 에서 살아 있는 것으로 센다).
    pub fn process_alive(pid: u32) -> bool {
        #[cfg(unix)]
        {
            unsafe { libc::kill(pid as i32, 0) == 0 }
        }
        #[cfg(windows)]
        {
            use windows_sys::Win32::Foundation::{CloseHandle, STILL_ACTIVE};
            use windows_sys::Win32::System::Threading::{GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};
            let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
            if handle.is_null() {
                return false;
            }
            let mut code = 0u32;
            let ok = unsafe { GetExitCodeProcess(handle, &mut code) };
            unsafe { CloseHandle(handle) };
            ok != 0 && code == STILL_ACTIVE as u32
        }
    }

    /// 파일이 자라기를 멈췄는가 — 쓰는 프로세스가 끝났으면 `quiet` 동안 크기가 그대로다.
    pub fn stopped_growing(path: &Path, quiet: std::time::Duration) -> bool {
        let size = || std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
        let before = size();
        std::thread::sleep(quiet);
        size() == before
    }
}
