//! 비밀 파일의 폴더를 이 계정만 열 수 있게 한다 — 파이썬 `backend/private_paths.private_directory` 의 좁힌 판(그 폴더 자신만 좁힌다).
//!
//! POSIX 는 0700 으로 바꾼다(소유자가 아니면 바꿀 수 없어 그 실패가 소유자 검사다). Windows 는 소유자가 이 계정이거나 SYSTEM ·
//! Administrators 인지 보고, 상속을 끊은 DACL(이 계정 · SYSTEM · Administrators 만 모든 권한, 자식에게 상속)로 바꾼다 — 파이썬
//! `_windows_private` 와 같은 SDDL 이다. 그 뒤 안에 새로 쓰는 파일(원자적 쓰기의 tmp → 이름 바꾸기)은 이 DACL 만 물려받는다.
//! 파이썬 판처럼 안의 기존 항목을 하나하나 다시 쓰지는 않는다 — 상속받던 항목은 Windows 가 새 상속으로 바꾸고, 회전이 쓰는 두 파일은
//! 새로 만든 파일이다.

use std::io;
use std::path::Path;

pub fn private_directory(path: &Path) -> io::Result<()> {
    imp::private_directory(path)
}

#[cfg(unix)]
mod imp {
    use std::io;
    use std::os::unix::fs::PermissionsExt;
    use std::path::Path;

    pub fn private_directory(path: &Path) -> io::Result<()> {
        match std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700)) {
            Err(err) if err.kind() == io::ErrorKind::PermissionDenied => {
                Err(io::Error::other("Private storage must belong to this account"))
            }
            other => other,
        }
    }
}

#[cfg(windows)]
mod imp {
    use std::io;
    use std::os::windows::ffi::OsStrExt;
    use std::path::Path;
    use std::ptr::null_mut;

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, LocalFree};
    use windows_sys::Win32::Security::Authorization::{
        ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW, GetNamedSecurityInfoW, SDDL_REVISION_1,
        SE_FILE_OBJECT, SetNamedSecurityInfoW,
    };
    use windows_sys::Win32::Security::{
        ACL, DACL_SECURITY_INFORMATION, GetSecurityDescriptorDacl, GetTokenInformation, OWNER_SECURITY_INFORMATION,
        PROTECTED_DACL_SECURITY_INFORMATION, PSECURITY_DESCRIPTOR, PSID, TOKEN_QUERY, TOKEN_USER, TokenUser,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};

    /// SYSTEM · Administrators — 관리자 권한 프로세스가 만든 폴더의 소유자(파이썬 `hostpath._TRUSTED_OWNERS`)
    pub const TRUSTED: [&str; 2] = ["S-1-5-18", "S-1-5-32-544"];

    fn wide(text: &std::ffi::OsStr) -> Vec<u16> {
        text.encode_wide().chain(Some(0)).collect()
    }

    /// SID → `S-1-…` 글. 실패하면 None.
    ///
    /// # Safety
    /// `sid` 는 살아 있는 SID 를 가리켜야 한다.
    unsafe fn sid_string(sid: PSID) -> Option<String> {
        let mut text = null_mut();
        if unsafe { ConvertSidToStringSidW(sid, &mut text) } == 0 || text.is_null() {
            return None;
        }
        let len = (0..).take_while(|&i| unsafe { *text.add(i) } != 0).count();
        let out = String::from_utf16_lossy(unsafe { std::slice::from_raw_parts(text, len) });
        unsafe { LocalFree(text.cast()) };
        Some(out)
    }

    /// 이 프로세스 토큰의 사용자 SID — 프로그램을 이름으로 찾지 않는다(파이썬 `hostpath._current_sid`).
    pub fn current_sid() -> io::Result<String> {
        let unknown = || io::Error::other("Cannot identify the account for private storage");
        let mut token: HANDLE = null_mut();
        if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) } == 0 {
            return Err(io::Error::last_os_error());
        }
        let mut needed = 0u32;
        unsafe { GetTokenInformation(token, TokenUser, null_mut(), 0, &mut needed) };
        // TOKEN_USER 는 포인터를 품는다 — 8바이트로 맞춘 칸에 받는다
        let mut buf = vec![0u64; (needed as usize).div_ceil(8).max(1)];
        let ok = unsafe { GetTokenInformation(token, TokenUser, buf.as_mut_ptr().cast(), needed, &mut needed) };
        let error = io::Error::last_os_error();
        unsafe { CloseHandle(token) };
        if ok == 0 {
            return Err(error);
        }
        let user = unsafe { &*buf.as_ptr().cast::<TOKEN_USER>() };
        unsafe { sid_string(user.User.Sid) }.ok_or_else(unknown)
    }

    fn owner_of(path: &Path) -> io::Result<String> {
        let name = wide(path.as_os_str());
        let mut owner: PSID = null_mut();
        let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
        let error = unsafe {
            GetNamedSecurityInfoW(
                name.as_ptr(),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION,
                &mut owner,
                null_mut(),
                null_mut(),
                null_mut(),
                &mut descriptor,
            )
        };
        if error != 0 {
            return Err(io::Error::from_raw_os_error(error as i32));
        }
        let sid = unsafe { sid_string(owner) };
        unsafe { LocalFree(descriptor) };
        sid.ok_or_else(|| io::Error::other("Cannot read who owns the private storage"))
    }

    /// 상속을 끊은 DACL 로 바꾼다 — 이 계정 · SYSTEM · Administrators 만 모든 권한(폴더면 자식에게 상속).
    fn protect(path: &Path, me: &str, directory: bool) -> io::Result<()> {
        let flags = if directory { "OICI" } else { "" };
        let sddl = format!("D:P{}", [me, TRUSTED[0], TRUSTED[1]].iter().map(|who| format!("(A;{flags};FA;;;{who})")).collect::<String>());
        let sddl = wide(std::ffi::OsStr::new(&sddl));
        let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
        if unsafe { ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.as_ptr(), SDDL_REVISION_1, &mut descriptor, null_mut()) } == 0
        {
            return Err(io::Error::last_os_error());
        }
        let applied = (|| {
            let (mut present, mut defaulted) = (0, 0);
            let mut dacl: *mut ACL = null_mut();
            if unsafe { GetSecurityDescriptorDacl(descriptor, &mut present, &mut dacl, &mut defaulted) } == 0 {
                return Err(io::Error::last_os_error());
            }
            let name = wide(path.as_os_str());
            let what = DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION;
            match unsafe { SetNamedSecurityInfoW(name.as_ptr(), SE_FILE_OBJECT, what, null_mut(), null_mut(), dacl, null_mut()) } {
                0 => Ok(()),
                error => Err(io::Error::from_raw_os_error(error as i32)),
            }
        })();
        unsafe { LocalFree(descriptor) };
        applied
    }

    pub fn private_directory(path: &Path) -> io::Result<()> {
        let me = current_sid()?;
        let owner = owner_of(path)?;
        if owner != me && !TRUSTED.contains(&owner.as_str()) {
            return Err(io::Error::other("Private storage must belong to this account"));
        }
        protect(path, &me, true)
    }

    #[cfg(test)]
    pub fn dacl_sddl(path: &Path) -> String {
        use windows_sys::Win32::Security::Authorization::ConvertSecurityDescriptorToStringSecurityDescriptorW;
        let name = wide(path.as_os_str());
        let mut descriptor: PSECURITY_DESCRIPTOR = null_mut();
        let error = unsafe {
            GetNamedSecurityInfoW(
                name.as_ptr(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                null_mut(),
                null_mut(),
                null_mut(),
                null_mut(),
                &mut descriptor,
            )
        };
        assert_eq!(error, 0, "read the DACL of {}", path.display());
        let mut text = null_mut();
        let ok = unsafe {
            ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor,
                SDDL_REVISION_1,
                DACL_SECURITY_INFORMATION,
                &mut text,
                null_mut(),
            )
        };
        assert_ne!(ok, 0);
        let len = (0..).take_while(|&i| unsafe { *text.add(i) } != 0).count();
        let out = String::from_utf16_lossy(unsafe { std::slice::from_raw_parts(text, len) });
        unsafe {
            LocalFree(text.cast());
            LocalFree(descriptor);
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("nabla-cli-private-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[cfg(windows)]
    #[test]
    fn the_folder_and_new_files_open_only_for_this_account_system_and_admins() {
        let dir = scratch("acl");
        private_directory(&dir).unwrap();
        let me = imp::current_sid().unwrap();
        let folder = imp::dacl_sddl(&dir);
        assert!(folder.starts_with("D:P"), "inheritance from the parent is cut: {folder}");
        assert_eq!(folder.matches("(A;").count(), 3, "{folder}");
        for who in [me.as_str(), "SY", "BA"] {
            assert!(folder.contains(&format!("(A;OICI;FA;;;{who})")), "{who} in {folder}");
        }
        let file = dir.join("api-token");
        crate::fsx::write_atomic(&file, b"x\n", true).unwrap();
        let inherited = imp::dacl_sddl(&file);
        assert_eq!(inherited.matches("(A;").count(), 3, "{inherited}");
        for who in [me.as_str(), "SY", "BA"] {
            assert!(inherited.contains(&format!("(A;ID;FA;;;{who})")), "{who} in {inherited}");
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn the_folder_becomes_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let dir = scratch("mode");
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        private_directory(&dir).unwrap();
        assert_eq!(std::fs::metadata(&dir).unwrap().permissions().mode() & 0o777, 0o700);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
