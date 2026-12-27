//! 웹 탭의 프로필 폴더(D188 4 · D189 10) — 로그인 쿠키 · 저장소 · 캐시 · 탭 파일이 사는 자리를 이 계정 전용으로 준비한다.
//! `desktop/src/browser/profile.js` 의 Rust 판이다.
//!
//! 자리는 백엔드 데이터 뿌리 밖의 형제(`layout::Paths::browser_profile`)이고, 상속을 끊은 DACL 로 이 계정 · SYSTEM · Administrators 에만
//! 모든 권한을 준다. 새로 만들 때는 옆에 임시 이름으로 만들어 권한을 먼저 건 뒤 이름을 바꿔 넣는다. 이미 있으면 링크 · 정션 · 파일을 거절하고,
//! 상속이 살아 있거나 남의 허락 ACE 가 있으면 다시 좁힌다. 판정은 `icacls /save` 가 내는 SDDL 로 한다(SID 와 표지는 언어와 무관하다).
//! 도구를 띄우는 일이라 부르는 쪽이 막는 스레드에서 부른다.
use std::path::{Path, PathBuf};

const TRUSTED: [&str; 4] = ["SY", "S-1-5-18", "BA", "S-1-5-32-544"];
const ALIAS_SID: [(&str, &str); 16] = [
    ("WD", "S-1-1-0"),
    ("AU", "S-1-5-11"),
    ("BU", "S-1-5-32-545"),
    ("BG", "S-1-5-32-546"),
    ("PU", "S-1-5-32-547"),
    ("IU", "S-1-5-4"),
    ("NU", "S-1-5-2"),
    ("AN", "S-1-5-7"),
    ("CO", "S-1-3-0"),
    ("CG", "S-1-3-1"),
    ("OW", "S-1-3-4"),
    ("SU", "S-1-5-6"),
    ("LS", "S-1-5-19"),
    ("NS", "S-1-5-20"),
    ("RC", "S-1-5-12"),
    ("AC", "S-1-15-2-1"),
];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProfileError {
    Link,
    NotFolder,
    Acl,
}

impl ProfileError {
    pub fn code(self) -> &'static str {
        match self {
            ProfileError::Link => "profile-link",
            ProfileError::NotFolder => "profile-not-folder",
            ProfileError::Acl => "profile-acl",
        }
    }
}

/// SDDL 의 DACL 이 이 계정 전용인가 — 문제 목록(비었으면 전용이다).
pub fn dacl_problems(sddl: Option<&str>, sid: Option<&str>) -> Vec<String> {
    let (Some(sddl), Some(sid)) = (sddl, sid) else { return vec!["unreadable".into()] };
    let Some(start) = sddl.find("D:") else { return vec!["unreadable".into()] };
    let rest = &sddl[start + 2..];
    let flags_end = rest.find(|c: char| !c.is_ascii_uppercase()).unwrap_or(rest.len());
    let flags = &rest[..flags_end];
    let mut problems = Vec::new();
    if !flags.contains('P') {
        problems.push("inherits".to_owned());
    }
    let mut aces = &rest[flags_end..];
    while let Some(body) = aces.strip_prefix('(') {
        let Some(close) = body.find(')') else { break };
        let parts: Vec<&str> = body[..close].split(';').collect();
        let kind = parts.first().copied().unwrap_or("");
        let ace_flags = parts.get(1).copied().unwrap_or("");
        let who = parts.get(5).copied().unwrap_or("");
        let inherited = ace_flags.as_bytes().chunks(2).any(|pair| pair == b"ID");
        if inherited && !problems.iter().any(|p| p == "inherited-ace") {
            problems.push("inherited-ace".to_owned());
        }
        if kind != "D" && who != sid && !TRUSTED.contains(&who) {
            problems.push(format!("foreign:{who}"));
        }
        aces = &body[close + 1..];
    }
    problems
}

#[cfg(windows)]
mod imp {
    use super::*;
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    fn system32(exe: &str) -> PathBuf {
        let root = std::env::var("SystemRoot").or_else(|_| std::env::var("windir")).ok().map(PathBuf::from).filter(|p| p.is_absolute());
        root.unwrap_or_else(|| PathBuf::from(r"C:\Windows")).join("System32").join(exe)
    }

    /// 시스템 도구는 이름으로 찾지 않고 System32 의 전체 경로로 부른다. 종료 코드가 0 이면 출력.
    fn run(exe: &str, args: &[&str]) -> Option<Vec<u8>> {
        let out = Command::new(system32(exe))
            .args(args)
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(crate::job_object::CREATE_NO_WINDOW)
            .output()
            .ok()?;
        out.status.success().then_some(out.stdout)
    }

    fn current_sid() -> Option<String> {
        let out = run("whoami.exe", &["/user", "/fo", "csv", "/nh"])?;
        let text = String::from_utf8_lossy(&out);
        let line = text.lines().rev().find(|l| !l.trim().is_empty())?.trim_end();
        let quoted = line.rsplit(',').next()?.trim().trim_matches('"');
        (quoted.starts_with("S-1-") && quoted[4..].bytes().all(|b| b.is_ascii_digit() || b == b'-')).then(|| quoted.to_owned())
    }

    fn read_dacl(dir: &Path) -> Option<String> {
        let mut random = [0u8; 4];
        getrandom::fill(&mut random).ok()?;
        let tmp = std::env::temp_dir().join(format!("nabla-acl-{}-{}.txt", std::process::id(), crate::layout::hex(&random)));
        let dir_text = dir.to_string_lossy().into_owned();
        let tmp_text = tmp.to_string_lossy().into_owned();
        let saved = run("icacls.exe", &[&dir_text, "/save", &tmp_text, "/Q"]);
        let bytes = std::fs::read(&tmp).ok();
        let _ = std::fs::remove_file(&tmp);
        saved?;
        let units: Vec<u16> = bytes?.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).collect();
        let text = String::from_utf16_lossy(&units);
        text.trim_start_matches('\u{feff}').lines().find(|l| l.starts_with("D:")).map(str::to_owned)
    }

    fn restrict(dir: &Path, sid: &str) -> bool {
        let dir_text = dir.to_string_lossy().into_owned();
        let grant = format!("*{sid}:(OI)(CI)F");
        run("icacls.exe", &[&dir_text, "/inheritance:r", "/grant:r", &grant, "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "/Q"]).is_some()
    }

    fn remove_foreign(dir: &Path, problems: &[String]) -> bool {
        let sids: Vec<Option<String>> = problems
            .iter()
            .filter_map(|p| p.strip_prefix("foreign:"))
            .map(|who| if who.starts_with("S-") { Some(who.to_owned()) } else { ALIAS_SID.iter().find(|(a, _)| *a == who).map(|(_, s)| (*s).to_owned()) })
            .collect();
        if sids.is_empty() {
            return true;
        }
        if sids.iter().any(Option::is_none) {
            return false;
        }
        let dir_text = dir.to_string_lossy().into_owned();
        let starred: Vec<String> = sids.into_iter().flatten().map(|s| format!("*{s}")).collect();
        let mut args = vec![dir_text.as_str(), "/remove:g"];
        args.extend(starred.iter().map(String::as_str));
        args.push("/Q");
        run("icacls.exe", &args).is_some()
    }

    fn make_private(dir: &Path, sid: &str) -> Result<(), ProfileError> {
        if dacl_problems(read_dacl(dir).as_deref(), Some(sid)).is_empty() {
            return Ok(());
        }
        if !restrict(dir, sid) {
            return Err(ProfileError::Acl);
        }
        let problems = dacl_problems(read_dacl(dir).as_deref(), Some(sid));
        if !problems.is_empty() && !remove_foreign(dir, &problems) {
            return Err(ProfileError::Acl);
        }
        if dacl_problems(read_dacl(dir).as_deref(), Some(sid)).is_empty() {
            Ok(())
        } else {
            Err(ProfileError::Acl)
        }
    }

    pub fn ensure_private_dir(dir: &Path) -> Result<PathBuf, ProfileError> {
        let sid = current_sid().ok_or(ProfileError::Acl)?;
        if std::fs::symlink_metadata(dir).is_err() {
            let parent = dir.parent().ok_or(ProfileError::Acl)?;
            std::fs::create_dir_all(parent).map_err(|_| ProfileError::Acl)?;
            let mut random = [0u8; 4];
            getrandom::fill(&mut random).map_err(|_| ProfileError::Acl)?;
            let fresh = PathBuf::from(format!("{}.new-{}", dir.to_string_lossy(), crate::layout::hex(&random)));
            std::fs::create_dir(&fresh).map_err(|_| ProfileError::Acl)?;
            let placed = make_private(&fresh, &sid).and_then(|()| std::fs::rename(&fresh, dir).map_err(|_| ProfileError::Acl));
            if let Err(err) = placed {
                let _ = std::fs::remove_dir_all(&fresh);
                if std::fs::symlink_metadata(dir).is_err() {
                    return Err(err);
                }
            }
        }
        let meta = std::fs::symlink_metadata(dir).map_err(|_| ProfileError::Acl)?;
        if meta.file_type().is_symlink() || is_reparse_point(&meta) {
            return Err(ProfileError::Link);
        }
        if !meta.is_dir() {
            return Err(ProfileError::NotFolder);
        }
        make_private(dir, &sid)?;
        Ok(dir.to_path_buf())
    }

    /// 정션도 링크다 — Rust 의 `is_symlink` 는 정션을 링크로 보지 않는다.
    fn is_reparse_point(meta: &std::fs::Metadata) -> bool {
        use std::os::windows::fs::MetadataExt;
        const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x400;
        meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
    }
}

#[cfg(windows)]
pub use imp::ensure_private_dir;

#[cfg(not(windows))]
pub fn ensure_private_dir(dir: &Path) -> Result<PathBuf, ProfileError> {
    use std::os::unix::fs::PermissionsExt;
    std::fs::create_dir_all(dir).map_err(|_| ProfileError::Acl)?;
    let meta = std::fs::symlink_metadata(dir).map_err(|_| ProfileError::Acl)?;
    if meta.file_type().is_symlink() {
        return Err(ProfileError::Link);
    }
    if !meta.is_dir() {
        return Err(ProfileError::NotFolder);
    }
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).map_err(|_| ProfileError::Acl)?;
    Ok(dir.to_path_buf())
}

/// 프로필 자리가 링크 · 정션 · 파일이 아닌 보통 폴더인가(없으면 거짓) — 그 밖이면 읽지도 지우지도 않는다.
pub fn plain_profile(dir: &Path) -> bool {
    let Ok(meta) = std::fs::symlink_metadata(dir) else { return false };
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return false;
        }
    }
    !meta.file_type().is_symlink() && meta.is_dir()
}

#[cfg(test)]
mod tests {
    use super::*;

    const ME: &str = "S-1-5-21-1-2-3-1001";

    #[test]
    fn a_protected_dacl_for_this_account_has_no_problems() {
        let sddl = format!("D:PAI(A;OICI;FA;;;{ME})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)");
        assert!(dacl_problems(Some(&sddl), Some(ME)).is_empty());
    }

    #[test]
    fn inheritance_inherited_aces_and_strangers_are_problems() {
        let sddl = format!("D:AI(A;OICIID;FA;;;{ME})(A;OICI;0x1200a9;;;WD)(D;;FA;;;S-1-5-7)");
        assert_eq!(dacl_problems(Some(&sddl), Some(ME)), vec!["inherits", "inherited-ace", "foreign:WD"]);
        assert_eq!(dacl_problems(None, Some(ME)), vec!["unreadable"]);
        assert_eq!(dacl_problems(Some("O:BA"), Some(ME)), vec!["unreadable"]);
        assert_eq!(dacl_problems(Some("D:P"), None), vec!["unreadable"]);
    }

    #[test]
    fn profile_errors_keep_the_electron_codes() {
        assert_eq!(ProfileError::Link.code(), "profile-link");
        assert_eq!(ProfileError::NotFolder.code(), "profile-not-folder");
        assert_eq!(ProfileError::Acl.code(), "profile-acl");
        assert!(!plain_profile(Path::new("definitely-missing-folder-xyz")));
    }

    #[cfg(windows)]
    #[test]
    fn a_fresh_profile_folder_is_private_to_this_account() {
        let dir = std::env::temp_dir().join(format!("nabla-profile-{}", std::process::id())).join("browser");
        let made = ensure_private_dir(&dir).expect("the profile folder is prepared");
        assert!(plain_profile(&made));
        assert_eq!(ensure_private_dir(&dir).unwrap(), made, "idempotent");
        let _ = std::fs::remove_dir_all(dir.parent().unwrap());
    }
}
