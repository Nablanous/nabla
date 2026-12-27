//! 이름 → 경로의 경계(D117). `backend/safepath.py` 와 같은 두 겹이다.
//!
//! (1) 이름이 **한 조각**인가 — 구분자(`/` · `\`) · 드라이브(`C:`) · `.` · `..` · NUL 이 없다.
//! (2) 해석된 경로가 **자기 폴더 안**인가 — 링크 · 접합점(junction)을 따라가 푼 뒤에 잰다.
//!
//! 파이썬 판과 다른 점 하나: 아직 없는 경로를 풀 때 `..` 를 글자로 접지 않고 조각마다 링크를 푼 뒤에 올라간다(POSIX `realpath` 의
//! 순서). Windows 의 `ntpath.realpath` 는 먼저 글자로 접으므로 `링크/..` 꼴에서 답이 갈릴 수 있는데, 링크를 먼저 푸는 쪽이 더 엄격하다.

use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant};

use sha1::{Digest, Sha1};

/// 한 조각 이름에 올 수 없는 글자 — 구분자 둘 · 드라이브 표지 · NUL.
const BAD_CHARS: [char; 4] = ['/', '\\', ':', '\0'];
/// Windows 폴더 이름에 못 쓰는 나머지 글자 — 쓰기가 실패하거나 뜻이 바뀐다.
const WIN_BAD_CHARS: [char; 6] = ['<', '>', '"', '|', '?', '*'];
/// 확장자가 붙어도 장치로 풀리는 이름(Windows). `artifacts/CON` 은 폴더가 아니라 콘솔이다.
const WIN_DEVICES: [&str; 6] = ["con", "prn", "aux", "nul", "conin$", "conout$"];
/// 원자 쓰기가 Windows 공유 위반을 다시 시도하는 상한 — `atomic_io.RETRY_SECONDS` 와 같다.
pub const RETRY: Duration = Duration::from_secs(2);

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum PathError {
    #[error("the path is empty")]
    Empty,
    #[error("the path holds a NUL byte")]
    Nul,
    #[error("the path must be relative to its root")]
    NotRelative,
    #[error("the path holds a segment that is empty, '.', '..' or contains ':'")]
    BadSegment,
    #[error("the path holds a segment that ends with a space or a dot")]
    TrailingDotOrSpace,
    #[error("the path holds a reserved Windows device name")]
    ReservedName,
    #[error("the path resolves outside its root")]
    Escapes,
}

/// 폴더를 가로지르지 않는 한 조각짜리 파일 이름인가.
pub fn plain_name(name: &str) -> bool {
    !name.is_empty() && name != "." && name != ".." && !name.chars().any(|c| BAD_CHARS.contains(&c))
}

/// Windows 가 장치로 푸는 이름인가 — 확장자가 붙어도(`con.json`) 장치이고 대소문자를 가리지 않는다.
pub fn reserved_device_name(name: &str) -> bool {
    let stem = name.split('.').next().unwrap_or("").trim().to_lowercase();
    if WIN_DEVICES.contains(&stem.as_str()) {
        return true;
    }
    let mut chars = stem.chars();
    let head: String = chars.by_ref().take(3).collect();
    let rest: Vec<char> = chars.collect();
    (head == "com" || head == "lpt") && rest.len() == 1 && (rest[0].is_ascii_digit() || "¹²³".contains(rest[0]))
}

/// 노드 id 를 폴더 이름 한 조각으로 쓸 수 없으면 그 이유(영문 표시 문구), 쓸 수 있으면 None. 문구는 파이썬 판과 글자까지 같다.
pub fn node_id_problem(nid: &str) -> Option<&'static str> {
    if nid.trim().is_empty() {
        return Some("is empty");
    }
    if nid.chars().any(|c| (c as u32) < 32 || WIN_BAD_CHARS.contains(&c)) {
        return Some("contains a character that cannot be used in a folder name (< > \" | ? * or a control character)");
    }
    if nid != nid.trim() || nid.ends_with('.') {
        return Some("starts or ends with a space, or ends with a dot");
    }
    if !plain_name(&nid.replace('#', "_")) {
        return Some("contains a path separator (/ \\ :) or is '.' or '..'");
    }
    if reserved_device_name(nid) {
        return Some("is a reserved Windows device name");
    }
    None
}

/// 노드 id → 경로 **한 조각**. 검증을 지나는 id 는 `#` → `_` 만 바꾸고(옛 run 의 폴더 이름과 같다), 아니면 위험한 글자를
/// `_` 로 바꾸고 원래 id 의 SHA-1 앞 8자를 붙인다 — 정상 id 와 같은 폴더를 나눠 쓰지 않게. 결과는 언제나 `plain_name` 이다.
pub fn node_segment(nid: &str) -> String {
    if node_id_problem(nid).is_none() {
        return nid.replace('#', "_");
    }
    let digest = hex::encode(Sha1::digest(nid.as_bytes()));
    let digest = &digest[..8];
    let mapped: String = nid.chars().map(|c| if c.is_alphanumeric() || c == '-' || c == '_' { c } else { '_' }).collect();
    let safe: String = mapped.trim_matches('_').chars().take(48).collect();
    if safe.is_empty() { format!("node_{digest}") } else { format!("{safe}_{digest}") }
}

/// `base` 를 해석한 경로 안(또는 그 자체)에 `candidate` 가 있는가. 풀다가 실패하면 False — 모르는 것은 밖이다.
///
/// 비교는 글자 그대로다. 있는 조각은 둘 다 `canonicalize` 가 디스크의 실제 철자로 돌려주므로 대소문자를 접을 까닭이 없고, 접으면 대소문자를
/// 가리는 폴더(`fsutil file setCaseSensitiveInfo`) 안에서 `Root` 와 이웃 `root` 를 같은 자리로 읽는다. 파이썬 판은 접는다 — 이 판이 더 엄격하다.
pub fn inside(base: &Path, candidate: &Path) -> bool {
    match (resolve_lenient(base), resolve_lenient(candidate)) {
        (Ok(b), Ok(c)) => c.starts_with(&b),
        _ => false,
    }
}

/// 경로 한 조각으로 받을 수 있는가 — `plain_name` 에 더해 Windows 장치 이름(`CON` · `NUL` · `COM1` …, 확장자가 붙어도)과 끝의 공백 · 점을
/// 거절한다. Windows 는 끝의 공백 · 점을 떼고 열어서 `a.` 가 `a` 를, `CON ` 이 콘솔을 가리킨다. 어느 OS 에서나 같은 규칙을 건다.
pub fn segment_problem(segment: &str) -> Option<PathError> {
    if !plain_name(segment) {
        return Some(PathError::BadSegment);
    }
    if segment.ends_with([' ', '.']) {
        return Some(PathError::TrailingDotOrSpace);
    }
    if reserved_device_name(segment) {
        return Some(PathError::ReservedName);
    }
    None
}

/// `base/<name><suffix>` — 이름이 한 조각이고 해석된 경로가 `base` 안일 때만.
pub fn child(base: &Path, name: &str, suffix: &str) -> Option<PathBuf> {
    if !plain_name(name) {
        return None;
    }
    let path = base.join(format!("{name}{suffix}"));
    inside(base, &path).then_some(path)
}

/// 뿌리 아래의 상대 경로(`a/b/c.json` — `/` 와 `\` 둘 다 구분자로 본다)를 뿌리에 붙인다. 절대 경로 · 드라이브 · UNC · `..` · 빈 조각 ·
/// `:`(드라이브 · NTFS 대체 스트림) · NUL · 장치 이름 · 끝의 공백이나 점(`segment_problem`)은 받지 않고, 붙인 경로가 링크를 따라 뿌리 밖으로
/// 풀리면 `Escapes` 다.
pub fn join_inside(root: &Path, rel: &str) -> Result<PathBuf, PathError> {
    if rel.is_empty() {
        return Err(PathError::Empty);
    }
    if rel.contains('\0') {
        return Err(PathError::Nul);
    }
    if rel.starts_with('/') || rel.starts_with('\\') || Path::new(rel).is_absolute() {
        return Err(PathError::NotRelative);
    }
    let mut out = root.to_path_buf();
    for segment in rel.split(['/', '\\']) {
        if let Some(problem) = segment_problem(segment) {
            return Err(problem);
        }
        out.push(segment);
    }
    if inside(root, &out) { Ok(out) } else { Err(PathError::Escapes) }
}

/// 경로를 끝까지 푼다 — 있는 조각은 링크 · 접합점을 따라 실제 자리로, 없는 조각은 글자 그대로 잇는다. `..` 는 앞 조각을 푼 뒤에 올라간다.
pub fn resolve_lenient(path: &Path) -> io::Result<PathBuf> {
    let absolute = if path.is_absolute() { path.to_path_buf() } else { std::env::current_dir()?.join(path) };
    let mut out = PathBuf::new();
    for component in absolute.components() {
        match component {
            Component::Prefix(_) | Component::RootDir => out.push(component.as_os_str()),
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            Component::Normal(name) => {
                out.push(name);
                match fs::canonicalize(&out) {
                    Ok(real) => out = strip_verbatim(real),
                    Err(err) if err.kind() == io::ErrorKind::NotFound => {}
                    Err(err) => return Err(err),
                }
            }
        }
    }
    Ok(out)
}

/// `canonicalize` 가 붙이는 Windows 의 `\\?\` 확장 접두사를 걷는다 — 같은 위치가 늘 같은 모양이 되게(`safepath._resolved`).
/// 드라이브 꼴(`\\?\C:\`)과 UNC 꼴(`\\?\UNC\`)만 바꾸고 `\\?\Volume{…}` 같은 나머지는 그대로 둔다.
fn strip_verbatim(path: PathBuf) -> PathBuf {
    if !cfg!(windows) {
        return path;
    }
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix(r"\\?\")
        && rest.as_bytes().get(1) == Some(&b':')
    {
        return PathBuf::from(rest);
    }
    path
}

#[derive(Debug, thiserror::Error)]
pub enum OpenError {
    #[error("the path is a link or a reparse point")]
    Link,
    #[error("the path is not a regular file")]
    NotRegular,
    #[error("the opened file is outside its root")]
    Outside,
    #[error("the root is not a directory")]
    NotDirectory,
    #[error("this system cannot confine a file open to its root")]
    Unsupported,
    #[error(transparent)]
    Name(#[from] PathError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

#[cfg(windows)]
const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x400;

/// 재해석 지점(Windows 의 접합점 · 심볼릭 링크 · 그 밖의 재해석 태그)인가. 그 밖의 OS 는 링크를 `file_type().is_symlink()` 로 잰다.
pub fn is_reparse_point(meta: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
    }
    #[cfg(not(windows))]
    {
        let _ = meta;
        false
    }
}

/// 보통 파일만 연다 — 이름으로 먼저 재고(링크 · 재해석 지점이면 `Link`, 보통 파일이 아니면 `NotRegular`), 링크를 따라가지 않게 연 뒤(Windows
/// `FILE_FLAG_OPEN_REPARSE_POINT`, POSIX `O_NOFOLLOW` 와 FIFO 에서 멈추지 않게 `O_NONBLOCK`) 연 핸들로 다시 잰다. POSIX 는 잰 파일과 연 파일이
/// 같은지(장치 · inode)도 본다. 부르는 쪽은 돌려받은 핸들에서만 읽는다 — 이름으로 다시 열면 잰 것과 읽는 것이 갈릴 수 있다.
pub fn open_regular_file(path: &Path) -> Result<fs::File, OpenError> {
    let named = fs::symlink_metadata(path)?;
    if named.file_type().is_symlink() || is_reparse_point(&named) {
        return Err(OpenError::Link);
    }
    if !named.is_file() {
        return Err(OpenError::NotRegular);
    }
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_FLAG_OPEN_REPARSE_POINT: u32 = 0x0020_0000;
        options.custom_flags(FILE_FLAG_OPEN_REPARSE_POINT);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let file = options.open(path).map_err(|e| {
        #[cfg(unix)]
        if e.raw_os_error() == Some(libc::ELOOP) {
            return OpenError::Link;
        }
        OpenError::Io(e)
    })?;
    let opened = file.metadata()?;
    if opened.file_type().is_symlink() || is_reparse_point(&opened) {
        return Err(OpenError::Link);
    }
    if !opened.is_file() {
        return Err(OpenError::NotRegular);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if (named.dev(), named.ino()) != (opened.dev(), opened.ino()) {
            return Err(OpenError::Link);
        }
    }
    Ok(file)
}

/// 뿌리 아래 상대 경로(`a/b/c.js`)의 보통 파일을 연다 — `join_inside` 의 이름 규칙(장치 이름 · 끝의 공백 · 점까지)을 지나고, 연 **핸들의 위치**가
/// 뿌리 안이어야 한다(`open_regular_file_under`). 화면 파일처럼 바깥 입력이 이름을 정하는 자리가 쓴다.
pub fn open_regular_file_inside(root: &Path, rel: &str) -> Result<fs::File, OpenError> {
    join_inside(root, rel).map_err(|e| if e == PathError::Escapes { OpenError::Outside } else { OpenError::Name(e) })?;
    let segments: Vec<&str> = rel.split(['/', '\\']).collect();
    open_regular_file_under(root, &segments)
}

/// 파일의 정체 — 같은 볼륨의 같은 파일이면 같다. 그 파일을 어떤 이름(Windows 의 8.3 짧은 이름 · 하드 링크 · 대소문자)으로 열었든 같은 값이라,
/// 이름 규칙만으로는 막지 못하는 별명을 가린다.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct FileId {
    volume: u64,
    file: u128,
}

/// 연 파일의 정체 — Windows 는 `GetFileInformationByHandleEx(FileIdInfo)`(ReFS 의 128 비트 번호까지 담는다), POSIX 는 장치 · inode 다.
pub fn file_id(file: &fs::File) -> io::Result<FileId> {
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::{FILE_ID_128, FILE_ID_INFO, FileIdInfo, GetFileInformationByHandleEx};
        let mut info = FILE_ID_INFO { VolumeSerialNumber: 0, FileId: FILE_ID_128 { Identifier: [0; 16] } };
        // SAFETY: `file` 이 쥔 열린 핸들이고, 받는 칸은 FILE_ID_INFO 하나의 크기다
        let ok = unsafe {
            GetFileInformationByHandleEx(
                file.as_raw_handle() as windows_sys::Win32::Foundation::HANDLE,
                FileIdInfo,
                (&raw mut info).cast(),
                std::mem::size_of::<FILE_ID_INFO>() as u32,
            )
        };
        if ok == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(FileId { volume: info.VolumeSerialNumber, file: u128::from_le_bytes(info.FileId.Identifier) })
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let meta = file.metadata()?;
        Ok(FileId { volume: meta.dev(), file: u128::from(meta.ino()) })
    }
    #[cfg(not(any(windows, unix)))]
    {
        let _ = file;
        Err(io::Error::from(io::ErrorKind::Unsupported))
    }
}

/// 뿌리 아래 `segments`(한 조각 이름들, `plain_name`)의 보통 파일을 연다. 이름으로 잰 자리가 아니라 **연 핸들의 자리**가 뿌리 안이어야 한다 —
/// 이름을 잰 뒤 여는 사이에 부모 폴더가 링크 · 접합점으로 바뀌거나 뿌리 밖으로 옮겨져도(TOCTOU) 뿌리 밖의 파일을 내지 않는다. 뿌리 이름은
/// 먼저 다듬는다(`tidy_root`).
///
/// - Windows: 이름이 뿌리 안으로 풀리는지 먼저 재고, 뿌리 폴더를 먼저 쥔 뒤(`open_root` — 링크 · 접합점이 아닌 폴더 그 자체, 쥔 동안 이름이
///   바뀌거나 지워지지 않는다) 그 핸들의 최종 경로를 기준으로 삼는다. 마지막 조각은 링크를 따라가지 않게 열고(`open_regular_file`), 연 핸들의
///   최종 경로(`GetFinalPathNameByHandleW`)가 그 기준 아래인지 잰다. 중간 조각이 그 사이 접합점으로 바뀌었거나 뿌리 밖으로 옮겨졌다면 핸들은
///   밖을 가리키고 `Outside` 다.
/// - POSIX: 뿌리를 링크를 따라가지 않는 폴더로 곧바로 쥐고(`hold_root` — 이름을 풀어 다시 열지 않는다) 그 fd 아래에서만, 커널이 가두어 연다.
///   Linux 는 `openat2` 의 `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS` 한 번이다(`open_confined`). 그 호출을 쓸 수 없는
///   Linux(오래된 커널 · 막는 샌드박스)와 그런 열기가 없는 다른 POSIX 는 닫힌 채로 실패한다(`Unsupported`) — 사용자 공간에서 조각마다 내려가며
///   재는 길은 이름 바꾸기와 겨루면 원자적이지 않아 두지 않는다. 열린 끝은 보통 파일이어야 한다.
/// - 뿌리 자체가 링크 · 접합점이면 `Link`, 폴더가 아니면 `NotDirectory`, `..` 로 끝나면 `Name(BadSegment)` 다.
pub fn open_regular_file_under(root: &Path, segments: &[&str]) -> Result<fs::File, OpenError> {
    open_under_with(root, segments, || {})
}

/// `open_regular_file_under` 의 몸 — `between` 은 이름을 재고 뿌리를 쥔 뒤 · 파일을 열기 전의 자리에서 돈다(시험이 그 틈에 뿌리 · 부모 폴더를
/// 바꿔치기하거나 옮긴다).
fn open_under_with(root: &Path, segments: &[&str], between: impl FnOnce()) -> Result<fs::File, OpenError> {
    if segments.is_empty() || !segments.iter().all(|s| plain_name(s)) {
        return Err(OpenError::Name(PathError::BadSegment));
    }
    let root = tidy_root(root)?;
    let root = root.as_path();
    #[cfg(windows)]
    {
        let mut path = root.to_path_buf();
        path.extend(segments);
        if !inside(root, &path) {
            return Err(OpenError::Outside);
        }
        // 뿌리를 먼저 쥐고 그 핸들의 최종 경로를 기준으로 삼는다 — 이름을 풀어 얻은 경로는 그 사이 바뀔 수 있다. 쥔 핸들은 비교가 끝날 때까지 둔다
        let anchor = open_root(root)?;
        let real_root = final_path(&anchor)?;
        between();
        let file = open_regular_file(&path)?;
        let opened = final_path(&file)?;
        // 쥔 뿌리가 그 사이 옮겨졌다면(그 핸들의 최종 경로가 달라졌다면) 같은 이름의 다른 폴더에서 열었을 수 있다
        if final_path(&anchor)? != real_root || opened == real_root || !opened.starts_with(&real_root) {
            return Err(OpenError::Outside);
        }
        drop(anchor);
        Ok(file)
    }
    #[cfg(unix)]
    {
        let held = hold_root(root)?;
        between();
        open_confined(&held, segments)
    }
    // 가두는 열기를 모르는 그 밖의 대상은 닫힌 채로 실패한다
    #[cfg(not(any(windows, unix)))]
    {
        let _ = (root, between);
        Err(OpenError::Unsupported)
    }
}

/// 뿌리 이름을 다듬는다 — 끝의 구분자와 `.` 을 걷는다(`a/b/` · `a/b//` · `a/b/.` 은 `a/b`). POSIX 는 `/` 로 끝나는 이름의 마지막 조각을
/// `O_NOFOLLOW` 와 상관없이 따라가므로(path_resolution(7)) 걷지 않으면 링크인 뿌리가 열린다. `..` 로 끝나는 뿌리는 앞 조각을 따라가야만 풀리므로
/// 받지 않는다.
fn tidy_root(root: &Path) -> Result<PathBuf, OpenError> {
    if matches!(root.components().next_back(), Some(Component::ParentDir)) {
        return Err(OpenError::Name(PathError::BadSegment));
    }
    Ok(root.components().collect())
}

/// 뿌리 폴더를 쥔다(Windows) — 링크 · 접합점을 따라가지 않게 열고(`FILE_FLAG_OPEN_REPARSE_POINT`, 폴더는 `FILE_FLAG_BACKUP_SEMANTICS` 로만
/// 열린다) 지우기 공유를 주지 않으므로 쥔 동안 이 폴더는 이름이 바뀌거나 지워지지 않는다. 공유 검사는 데이터 접근으로 연 핸들에만 걸리므로
/// 속성 읽기만으로는 쥐지 못한다 — 목록 읽기(`FILE_LIST_DIRECTORY`)로 연다. 재해석 지점이면 `Link`, 폴더가 아니면 `NotDirectory`.
#[cfg(windows)]
fn open_root(root: &Path) -> Result<fs::File, OpenError> {
    use std::os::windows::fs::OpenOptionsExt;
    use windows_sys::Win32::Storage::FileSystem::{
        FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_LIST_DIRECTORY, FILE_READ_ATTRIBUTES, FILE_SHARE_READ,
        FILE_SHARE_WRITE,
    };
    let dir = OpenOptions::new()
        .access_mode(FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES)
        .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        .open(root)?;
    let meta = dir.metadata()?;
    if meta.file_type().is_symlink() || is_reparse_point(&meta) {
        return Err(OpenError::Link);
    }
    if !meta.is_dir() {
        return Err(OpenError::NotDirectory);
    }
    Ok(dir)
}

/// 연 핸들의 최종 경로(Windows) — `canonicalize` 와 같은 API · 같은 꼴(`\\?\` 를 걷은 드라이브 · UNC 경로)이라 `resolve_lenient` 의 답과 맞댈 수 있다.
#[cfg(windows)]
fn final_path(file: &fs::File) -> io::Result<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::{FILE_NAME_NORMALIZED, GetFinalPathNameByHandleW, VOLUME_NAME_DOS};
    let handle = file.as_raw_handle() as windows_sys::Win32::Foundation::HANDLE;
    let mut buf = vec![0u16; 512];
    loop {
        let len = buf.len() as u32;
        let n = unsafe { GetFinalPathNameByHandleW(handle, buf.as_mut_ptr(), len, FILE_NAME_NORMALIZED | VOLUME_NAME_DOS) } as usize;
        if n == 0 {
            return Err(io::Error::last_os_error());
        }
        // 성공이면 끝의 NUL 을 뺀 길이, 칸이 모자라면 NUL 을 넣은 필요 길이다
        if n < buf.len() {
            return Ok(strip_verbatim(PathBuf::from(std::ffi::OsString::from_wide(&buf[..n]))));
        }
        buf.resize(n + 1, 0);
    }
}

/// 뿌리를 링크를 따라가지 않는 폴더로 곧바로 쥔다(POSIX) — 이름을 풀어(`canonicalize`) 다시 열면 그 사이 바뀔 수 있다.
#[cfg(unix)]
fn hold_root(root: &Path) -> Result<std::os::fd::OwnedFd, OpenError> {
    use std::os::fd::{FromRawFd, OwnedFd};
    use std::os::unix::ffi::OsStrExt;
    let name = std::ffi::CString::new(root.as_os_str().as_bytes()).map_err(|_| OpenError::Name(PathError::Nul))?;
    // SAFETY: NUL 로 끝나는 이름을 넘긴다
    let fd = unsafe { libc::open(name.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if fd < 0 {
        return Err(root_refusal(root, io::Error::last_os_error()));
    }
    // SAFETY: 커널이 막 돌려준 새 fd 다
    Ok(unsafe { OwnedFd::from_raw_fd(fd) })
}

/// `openat2` 가 `EAGAIN`(커널이 `..` 가 벗어나지 않았음을 장담하지 못한 경합)을 낼 때 다시 해 보는 횟수 — 넘기면 닫힌 채로 실패한다.
#[cfg(target_os = "linux")]
const OPENAT2_TRIES: usize = 3;

/// 쥔 뿌리 아래의 파일을 커널이 가두어 연다(Linux 5.6 의 `openat2`) — 뿌리 아래를 벗어나지 않고(`RESOLVE_BENEATH`) 어떤 링크도 따라가지 않는다
/// (`RESOLVE_NO_SYMLINKS` · `RESOLVE_NO_MAGICLINKS`). 풀이 전체가 시스템 호출 하나 안이다. 그 호출을 쓸 수 없으면(`ENOSYS` · seccomp 의
/// `EPERM` · `EINVAL` · `E2BIG`) 닫힌 채로 실패한다(`Unsupported`) — 사용자 공간에서 조각마다 내려가며 재는 길은 이름 바꾸기와 겨루면
/// 원자적이지 않아 두지 않는다.
#[cfg(target_os = "linux")]
fn open_confined(root: &std::os::fd::OwnedFd, segments: &[&str]) -> Result<fs::File, OpenError> {
    open_confined_by(root, segments, sys_openat2)
}

/// `open_confined` 의 몸 — `openat2` 를 넘겨받아 시험이 그 호출의 실패(없는 커널 · 막는 샌드박스)를 흉내 낼 수 있다.
#[cfg(target_os = "linux")]
fn open_confined_by(
    root: &std::os::fd::OwnedFd,
    segments: &[&str],
    openat2: impl Fn(&std::os::fd::OwnedFd, &std::ffi::CStr, &libc::open_how) -> io::Result<std::os::fd::OwnedFd>,
) -> Result<fs::File, OpenError> {
    let rel = std::ffi::CString::new(segments.join("/")).map_err(|_| OpenError::Name(PathError::Nul))?;
    // SAFETY: 모든 칸이 정수인 구조체라 0 으로 채운 값이 올바르다
    let mut how: libc::open_how = unsafe { std::mem::zeroed() };
    how.flags = (libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC) as u64;
    how.resolve = libc::RESOLVE_BENEATH | libc::RESOLVE_NO_SYMLINKS | libc::RESOLVE_NO_MAGICLINKS;
    for _ in 0..OPENAT2_TRIES {
        match openat2(root, &rel, &how) {
            Ok(fd) => return regular_file(fd),
            Err(e) => match e.raw_os_error() {
                Some(libc::EAGAIN) => {}
                Some(libc::ENOSYS | libc::EPERM | libc::EINVAL | libc::E2BIG) => return Err(OpenError::Unsupported),
                Some(libc::ELOOP | libc::ENOTDIR) => return Err(OpenError::Link),
                Some(libc::EXDEV) => return Err(OpenError::Outside),
                _ => return Err(OpenError::Io(e)),
            },
        }
    }
    Err(OpenError::Outside)
}

/// `openat2` 시스템 호출(Linux) — 크기를 맞춘 `open_how` 를 넘기고 새 fd 를 돌려받는다.
#[cfg(target_os = "linux")]
fn sys_openat2(root: &std::os::fd::OwnedFd, rel: &std::ffi::CStr, how: &libc::open_how) -> io::Result<std::os::fd::OwnedFd> {
    use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
    // SAFETY: 쥔 뿌리 fd · NUL 로 끝나는 이름 · 크기를 맞춘 `open_how` 를 넘긴다
    let fd = unsafe {
        libc::syscall(
            libc::SYS_openat2,
            root.as_raw_fd(),
            rel.as_ptr(),
            how as *const libc::open_how,
            std::mem::size_of::<libc::open_how>(),
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: 커널이 막 돌려준 새 fd 다
    Ok(unsafe { OwnedFd::from_raw_fd(fd as RawFd) })
}

/// 커널이 가두는 열기가 없는 POSIX(macOS · BSD) — 닫힌 채로 실패한다(`Unsupported`). 사용자 공간의 조각 걷기는 이름 바꾸기와 겨루면
/// 원자적이지 않다.
#[cfg(all(unix, not(target_os = "linux")))]
fn open_confined(_root: &std::os::fd::OwnedFd, _segments: &[&str]) -> Result<fs::File, OpenError> {
    Err(OpenError::Unsupported)
}

#[cfg(target_os = "linux")]
fn regular_file(fd: std::os::fd::OwnedFd) -> Result<fs::File, OpenError> {
    let file = fs::File::from(fd);
    if !file.metadata()?.is_file() {
        return Err(OpenError::NotRegular);
    }
    Ok(file)
}

/// 뿌리를 열지 못한 까닭(POSIX) — 링크인 뿌리는 `Link`, 폴더가 아닌 뿌리는 `NotDirectory`. 이름으로 다시 재는 것은 거절의 이름을 붙일 때뿐이다.
#[cfg(unix)]
fn root_refusal(root: &Path, e: io::Error) -> OpenError {
    if !matches!(e.raw_os_error(), Some(libc::ELOOP | libc::ENOTDIR)) {
        return OpenError::Io(e);
    }
    match fs::symlink_metadata(root) {
        Ok(meta) if meta.file_type().is_symlink() => OpenError::Link,
        Ok(meta) if !meta.is_dir() => OpenError::NotDirectory,
        _ => OpenError::Io(e),
    }
}

/// 원자 쓰기 — 같은 폴더의 작성자별 유일한 tmp(`<이름>.<pid>.<6자>.tmp`)에 쓰고 `sync_all` 한 뒤 이름을 바꾼다. 바이트를 바꾸지 않으므로
/// LF 는 LF 로 남는다. Windows 에서 대상 파일을 다른 핸들이 쥐고 있으면(공유 위반) `RETRY` 동안 짧은 백오프로 다시 시도하고, 실패하면 tmp 를 지운다.
pub fn write_atomic(path: &Path, data: &[u8]) -> io::Result<()> {
    let tag = uuid::Uuid::new_v4().simple().to_string();
    write_atomic_tagged(path, data, &tag[..6])
}

fn write_atomic_tagged(path: &Path, data: &[u8], tag: &str) -> io::Result<()> {
    let parent = path.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or(Path::new("."));
    let name = path.file_name().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "the target has no file name"))?;
    fs::create_dir_all(parent)?;
    let tmp = parent.join(tmp_name(name, tag));
    // tmp 를 이 호출이 만들었을 때만 지운다 — `create_new` 가 실패했다면 그 이름은 다른 작성자의 것이다
    let mut created = false;
    let written = (|| {
        let mut file = OpenOptions::new().write(true).create_new(true).open(&tmp)?;
        created = true;
        file.write_all(data)?;
        file.sync_all()?;
        drop(file);
        retrying(|| fs::rename(&tmp, path))?;
        sync_dir(parent)
    })();
    if written.is_err() && created {
        let _ = fs::remove_file(&tmp);
    }
    written
}

fn tmp_name(name: &std::ffi::OsStr, tag: &str) -> String {
    format!("{}.{}.{tag}.tmp", name.to_string_lossy(), std::process::id())
}

/// Windows 의 PermissionDenied(공유 위반)를 짧은 백오프로 다시 시도한다. 그 밖의 OS 의 PermissionDenied 는 진짜 권한 문제라 한 번이다.
pub fn retrying<T>(mut op: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    let deadline = Instant::now() + RETRY;
    let mut delay = Duration::from_millis(10);
    loop {
        match op() {
            Err(err) if cfg!(windows) && err.kind() == io::ErrorKind::PermissionDenied && Instant::now() < deadline => {
                std::thread::sleep(delay);
                delay = (delay * 2).min(Duration::from_millis(200));
            }
            other => return other,
        }
    }
}

#[cfg(unix)]
fn sync_dir(dir: &Path) -> io::Result<()> {
    fs::File::open(dir)?.sync_all()
}

#[cfg(not(unix))]
fn sync_dir(_dir: &Path) -> io::Result<()> {
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    use crate::test_support::dir_link;

    #[test]
    fn plain_names_are_single_segments() {
        for ok in ["a", "a.json", "worker_2", "노드", "a b"] {
            assert!(plain_name(ok), "{ok}");
        }
        for bad in ["", ".", "..", "a/b", "a\\b", "C:", "a\0b"] {
            assert!(!plain_name(bad), "{bad:?}");
        }
    }

    #[test]
    fn device_names_are_reserved_with_any_extension() {
        for name in ["con", "CON.json", "nul", "com1", "LPT9.txt", "com¹", "conin$"] {
            assert!(reserved_device_name(name), "{name}");
        }
        for name in ["console", "com10", "lpt", "a.con"] {
            assert!(!reserved_device_name(name), "{name}");
        }
    }

    #[test]
    fn node_segments_match_the_python_rule() {
        // 기대값은 `backend.safepath.node_segment` 를 같은 입력으로 돌린 값이다.
        let cases = [
            ("writer", "writer"),
            ("worker#2", "worker_2"),
            ("a/b", "a_b_3ec69c85"),
            ("..\\..\\x", "x_83bf7971"),
            ("CON", "CON_7679a072"),
            ("", "node_da39a3ee"),
            ("한글/노드", "한글_노드_9ad35ca7"),
        ];
        for (nid, want) in cases {
            assert_eq!(node_segment(nid), want, "{nid:?}");
            assert!(plain_name(&node_segment(nid)));
        }
    }

    #[test]
    fn node_id_problems_name_the_reason() {
        assert_eq!(node_id_problem("ok-id"), None);
        assert_eq!(node_id_problem("   "), Some("is empty"));
        assert_eq!(node_id_problem(" a"), Some("starts or ends with a space, or ends with a dot"));
        assert_eq!(node_id_problem("a."), Some("starts or ends with a space, or ends with a dot"));
        assert_eq!(node_id_problem("a|b"), node_id_problem("a?b"));
        assert_eq!(node_id_problem("a/b"), Some("contains a path separator (/ \\ :) or is '.' or '..'"));
        assert_eq!(node_id_problem("nul"), Some("is a reserved Windows device name"));
    }

    #[test]
    fn join_inside_refuses_every_escape_by_name() {
        let root = tempfile::tempdir().unwrap();
        let r = root.path();
        assert_eq!(join_inside(r, "a/b.json").unwrap(), r.join("a").join("b.json"));
        assert_eq!(join_inside(r, "a\\b.json").unwrap(), r.join("a").join("b.json"));
        assert_eq!(join_inside(r, ""), Err(PathError::Empty));
        assert_eq!(join_inside(r, "a\0b"), Err(PathError::Nul));
        assert_eq!(join_inside(r, "/etc/passwd"), Err(PathError::NotRelative));
        assert_eq!(join_inside(r, "\\\\server\\share\\x"), Err(PathError::NotRelative));
        assert_eq!(join_inside(r, "../x"), Err(PathError::BadSegment));
        assert_eq!(join_inside(r, "a/../../x"), Err(PathError::BadSegment));
        assert_eq!(join_inside(r, "C:x"), Err(PathError::BadSegment));
        assert_eq!(join_inside(r, "a//b"), Err(PathError::BadSegment));
        assert_eq!(join_inside(r, "file.txt:stream"), Err(PathError::BadSegment));
        if cfg!(windows) {
            assert_eq!(join_inside(r, "C:\\Windows"), Err(PathError::NotRelative));
        }
    }

    #[test]
    fn join_inside_refuses_device_names_and_trailing_dots_or_spaces_in_any_segment() {
        let root = tempfile::tempdir().unwrap();
        let r = root.path();
        for rel in ["CON", "nul.txt", "a/COM1/b.json", "LPT9.log", "aux", "prn.tar.gz", "conin$", "a\\com¹"] {
            assert_eq!(join_inside(r, rel), Err(PathError::ReservedName), "{rel}");
        }
        for rel in ["a./b", "a /b", "b.", "b ", "dir/name.json. ", "x\\y."] {
            assert_eq!(join_inside(r, rel), Err(PathError::TrailingDotOrSpace), "{rel:?}");
        }
        for rel in ["console/x", "com10.json", "lpt", "a.b/c", " lead", "a.con"] {
            assert!(join_inside(r, rel).is_ok(), "{rel:?}");
        }
    }

    #[test]
    fn inside_compares_resolved_paths_component_by_component() {
        let parent = tempfile::tempdir().unwrap();
        let root = parent.path().join("Root");
        fs::create_dir(&root).unwrap();
        fs::create_dir(parent.path().join("Root2")).unwrap();
        assert!(!inside(&root, &parent.path().join("Root2").join("x")), "a sibling with a longer name is outside");
        assert!(inside(&root, &root.join("new").join("deeper")), "paths that do not exist yet stay inside");
        if cfg!(windows) {
            // 있는 조각은 디스크 철자로 풀리므로 다르게 적은 대소문자도 같은 자리다 — 비교 자체는 글자 그대로다
            let respelled = parent.path().join("ROOT").join("x");
            assert!(inside(&root, &respelled));
        }
    }

    #[test]
    fn write_atomic_never_removes_a_temp_name_it_did_not_create() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("run.json");
        let theirs = dir.path().join(tmp_name(target.file_name().unwrap(), "abcdef"));
        fs::write(&theirs, b"another writer").unwrap();
        let err = write_atomic_tagged(&target, b"mine", "abcdef").unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::AlreadyExists);
        assert_eq!(fs::read(&theirs).unwrap(), b"another writer");
        assert!(!target.exists());
    }

    #[test]
    fn a_link_that_leaves_the_root_is_an_escape() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        fs::write(outside.path().join("secret.txt"), b"x").unwrap();
        dir_link(&root.path().join("door"), outside.path());
        fs::create_dir(root.path().join("room")).unwrap();
        dir_link(&root.path().join("room").join("back"), root.path());

        assert_eq!(join_inside(root.path(), "door/secret.txt"), Err(PathError::Escapes));
        assert_eq!(join_inside(root.path(), "door/not-yet/new.txt"), Err(PathError::Escapes));
        assert!(join_inside(root.path(), "room/back/room").is_ok(), "a link that stays inside is fine");
        assert!(!inside(root.path(), &root.path().join("door")));
        assert!(child(root.path(), "door", "").is_none());
        assert!(child(root.path(), "room", "").is_some());
        assert!(inside(root.path(), root.path()));
        assert!(!inside(&root.path().join("room"), root.path()));
    }

    fn read_all(file: fs::File) -> String {
        let mut text = String::new();
        io::Read::read_to_string(&mut &file, &mut text).unwrap();
        text
    }

    #[cfg(any(windows, unix))]
    #[test]
    fn a_file_id_names_the_file_not_the_name() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("a.txt"), b"a").unwrap();
        fs::write(dir.path().join("b.txt"), b"b").unwrap();
        fs::hard_link(dir.path().join("a.txt"), dir.path().join("link.txt")).unwrap();
        let id = |name: &str| file_id(&fs::File::open(dir.path().join(name)).unwrap()).unwrap();
        assert_eq!(id("a.txt"), id("link.txt"), "a hard link is the same file");
        assert_ne!(id("a.txt"), id("b.txt"));
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn the_opened_handle_must_be_inside_even_if_a_parent_is_swapped_after_the_name_check() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        for (base, body) in [(root.path(), "inside"), (outside.path(), "outside")] {
            fs::create_dir(base.join("dir")).unwrap();
            fs::write(base.join("dir").join("file.txt"), body).unwrap();
        }
        assert_eq!(read_all(open_under_with(root.path(), &["dir", "file.txt"], || {}).unwrap()), "inside");
        // 이름 검사가 끝나고 뿌리를 쥔 뒤 · 열기 전에 부모 폴더를 뿌리 밖을 가리키는 링크로 바꿔치기한다
        let swapped = open_under_with(root.path(), &["dir", "file.txt"], || {
            fs::rename(root.path().join("dir"), root.path().join("dir-moved")).unwrap();
            dir_link(&root.path().join("dir"), &outside.path().join("dir"));
        });
        match swapped {
            Err(OpenError::Outside | OpenError::Link) => {}
            Ok(file) => panic!("opened a file outside the root: {:?}", read_all(file)),
            Err(other) => panic!("expected a containment refusal, got {other:?}"),
        }
        assert!(open_regular_file_under(root.path(), &["dir-moved", "file.txt"]).is_ok(), "the real folder under its new name still opens");
        assert!(matches!(open_regular_file_under(root.path(), &[]), Err(OpenError::Name(_))));
        assert!(matches!(open_regular_file_under(root.path(), &["..", "x"]), Err(OpenError::Name(_))));
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn open_inside_applies_the_name_rules_and_the_handle_check() {
        let root = tempfile::tempdir().unwrap();
        fs::create_dir(root.path().join("assets")).unwrap();
        fs::write(root.path().join("assets").join("app.js"), "js").unwrap();
        assert_eq!(read_all(open_regular_file_inside(root.path(), "assets/app.js").unwrap()), "js");
        assert_eq!(read_all(open_regular_file_inside(root.path(), "assets\\app.js").unwrap()), "js");
        assert!(matches!(open_regular_file_inside(root.path(), "../x"), Err(OpenError::Name(PathError::BadSegment))));
        assert!(matches!(open_regular_file_inside(root.path(), "assets/CON"), Err(OpenError::Name(PathError::ReservedName))));
        assert!(matches!(open_regular_file_inside(root.path(), "assets"), Err(OpenError::NotRegular | OpenError::Io(_))));
        let outside = tempfile::tempdir().unwrap();
        fs::write(outside.path().join("secret.txt"), "secret").unwrap();
        dir_link(&root.path().join("door"), outside.path());
        assert!(matches!(open_regular_file_inside(root.path(), "door/secret.txt"), Err(OpenError::Outside | OpenError::Link)));
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn the_root_is_held_before_anything_under_it_opens() {
        let holder = tempfile::tempdir().unwrap();
        let root = holder.path().join("root");
        fs::create_dir(&root).unwrap();
        fs::write(root.join("file.txt"), "inside").unwrap();
        // 뿌리를 쥔 뒤 · 파일을 열기 전에 뿌리를 옮기고 그 자리에 다른 폴더를 둔다. POSIX 는 쥔 폴더(fd) 아래에서 열므로 옮겨진 진짜 뿌리의 파일을
        // 연다. Windows 는 지우기 공유 없이 쥐었으므로 옮기기 자체가 막힌다
        let mut moved = None;
        let file = open_under_with(&root, &["file.txt"], || {
            let result = fs::rename(&root, holder.path().join("moved"));
            if result.is_ok() {
                fs::create_dir(&root).unwrap();
                fs::write(root.join("file.txt"), "decoy").unwrap();
            }
            moved = Some(result.is_ok());
        });
        assert_eq!(read_all(file.unwrap()), "inside", "the file comes from the root that was held, not from the name");
        assert_eq!(moved, Some(!cfg!(windows)), "Windows: the held root cannot be renamed; POSIX: the open does not follow the name");
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_root_that_is_a_link_or_not_a_folder_is_refused() {
        let real = tempfile::tempdir().unwrap();
        fs::write(real.path().join("file.txt"), "inside").unwrap();
        assert_eq!(read_all(open_regular_file_under(real.path(), &["file.txt"]).unwrap()), "inside");
        let holder = tempfile::tempdir().unwrap();
        let linked = holder.path().join("linked-root");
        dir_link(&linked, real.path());
        assert!(matches!(open_regular_file_under(&linked, &["file.txt"]), Err(OpenError::Link)), "a linked root is not followed");
        let plain = holder.path().join("plain.txt");
        fs::write(&plain, "x").unwrap();
        assert!(matches!(open_regular_file_under(&plain, &["file.txt"]), Err(OpenError::NotDirectory)), "a file is not a root");
        assert!(matches!(open_regular_file_under(&holder.path().join("missing"), &["file.txt"]), Err(OpenError::Io(_))));
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_linked_root_is_refused_however_its_name_ends() {
        let real = tempfile::tempdir().unwrap();
        fs::write(real.path().join("file.txt"), "inside").unwrap();
        let holder = tempfile::tempdir().unwrap();
        let linked = holder.path().join("linked-root");
        dir_link(&linked, real.path());
        // POSIX 는 `/` 로 끝나는 이름의 마지막 조각을 `O_NOFOLLOW` 와 상관없이 따라간다 — 이름을 다듬지 않으면 이 꼴들은 링크 너머를 연다
        let sep = std::path::MAIN_SEPARATOR;
        let shown = linked.display();
        for spelled in [format!("{shown}{sep}"), format!("{shown}{sep}{sep}"), format!("{shown}{sep}."), format!("{shown}{sep}.{sep}")] {
            match open_regular_file_under(Path::new(&spelled), &["file.txt"]) {
                Err(OpenError::Link) => {}
                Ok(file) => panic!("{spelled:?} opened the linked root's file {:?}", read_all(file)),
                Err(other) => panic!("{spelled:?}: expected a link refusal, got {other:?}"),
            }
        }
        assert!(matches!(open_regular_file_under(&linked.join(".."), &["file.txt"]), Err(OpenError::Name(PathError::BadSegment))));
        let real_with_slash = format!("{}{sep}", real.path().display());
        assert_eq!(
            read_all(open_regular_file_under(Path::new(&real_with_slash), &["file.txt"]).unwrap()),
            "inside",
            "a real root still opens"
        );
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn the_kernel_open_refuses_every_link_even_one_that_stays_inside() {
        let root = tempfile::tempdir().unwrap();
        fs::create_dir(root.path().join("real")).unwrap();
        fs::write(root.path().join("real").join("file.txt"), "inside").unwrap();
        std::os::unix::fs::symlink("real", root.path().join("alias")).unwrap();
        let held = hold_root(root.path()).unwrap();
        // openat2 가 있는 커널이어야 한다 — 없으면 이 열기들은 모두 닫힌 채로 실패한다(`Unsupported`)
        assert_eq!(read_all(open_confined(&held, &["real", "file.txt"]).unwrap()), "inside");
        assert!(
            matches!(open_confined(&held, &["alias", "file.txt"]), Err(OpenError::Link)),
            "a link that stays inside is still not followed"
        );
        assert!(matches!(open_confined(&held, &["missing.txt"]), Err(OpenError::Io(_))));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_folder_moved_out_of_the_root_is_not_reached() {
        let holder = tempfile::tempdir().unwrap();
        let root = holder.path().join("root");
        fs::create_dir_all(root.join("a").join("b")).unwrap();
        fs::write(root.join("a").join("b").join("file.txt"), "inside").unwrap();
        let away = holder.path().join("away");
        // 뿌리를 쥔 뒤 · 열기 전에 `a` 를 뿌리 밖으로 옮긴다 — 커널은 쥔 뿌리 아래에서만 이름을 풀므로 옮겨진 폴더에 닿지 않는다
        let moved = open_under_with(&root, &["a", "b", "file.txt"], || fs::rename(root.join("a"), &away).unwrap());
        match moved {
            Err(OpenError::Io(e)) if e.kind() == io::ErrorKind::NotFound => {}
            Ok(file) => panic!("opened a file that had left the root: {:?}", read_all(file)),
            Err(other) => panic!("expected the moved folder to be out of reach, got {other:?}"),
        }
        fs::rename(&away, root.join("a")).unwrap();
        let back = open_regular_file_under(&root, &["a", "b", "file.txt"]).unwrap();
        assert_eq!(read_all(back), "inside", "the same file opens once its folder is back under the root");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn without_a_usable_openat2_the_open_fails_closed() {
        let root = tempfile::tempdir().unwrap();
        fs::write(root.path().join("file.txt"), "inside").unwrap();
        let held = hold_root(root.path()).unwrap();
        // 없는 커널(ENOSYS) · 막는 샌드박스(EPERM) · 모르는 표지(EINVAL) · 다른 구조체 크기(E2BIG) — 다른 길로 물러서지 않고 닫힌 채로 실패한다
        for errno in [libc::ENOSYS, libc::EPERM, libc::EINVAL, libc::E2BIG] {
            match open_confined_by(&held, &["file.txt"], |_, _, _| Err(io::Error::from_raw_os_error(errno))) {
                Err(OpenError::Unsupported) => {}
                Ok(file) => panic!("errno {errno}: the file was read anyway: {:?}", read_all(file)),
                Err(other) => panic!("errno {errno}: expected Unsupported, got {other:?}"),
            }
        }
        // 경합(EAGAIN)이 그치지 않으면 몇 번만 다시 해 보고 닫힌 채로 실패한다
        let tries = std::cell::Cell::new(0);
        let raced = open_confined_by(&held, &["file.txt"], |_, _, _| {
            tries.set(tries.get() + 1);
            Err(io::Error::from_raw_os_error(libc::EAGAIN))
        });
        assert!(matches!(raced, Err(OpenError::Outside)), "a race that never settles is refused");
        assert_eq!(tries.get(), OPENAT2_TRIES);
    }

    #[cfg(not(any(windows, target_os = "linux")))]
    #[test]
    fn where_the_kernel_cannot_confine_an_open_it_fails_closed() {
        let root = tempfile::tempdir().unwrap();
        fs::write(root.path().join("file.txt"), "inside").unwrap();
        // 가두는 열기가 없으면 어떤 파일도 내주지 않는다 — 다른 길로 물러서지 않는다
        for opened in [open_regular_file_under(root.path(), &["file.txt"]), open_regular_file_inside(root.path(), "file.txt")] {
            match opened {
                Err(OpenError::Unsupported) => {}
                Ok(file) => panic!("the file was read anyway: {:?}", read_all(file)),
                Err(other) => panic!("expected Unsupported, got {other:?}"),
            }
        }
        // 이름 규칙과 뿌리 검사는 여전히 먼저 걸린다
        let holder = tempfile::tempdir().unwrap();
        let linked = holder.path().join("linked-root");
        dir_link(&linked, root.path());
        assert!(matches!(open_regular_file_under(&linked, &["file.txt"]), Err(OpenError::Link)));
        assert!(matches!(open_regular_file_inside(root.path(), "../x"), Err(OpenError::Name(PathError::BadSegment))));
    }

    #[test]
    fn only_regular_files_open_and_links_are_named_as_links() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("plain.txt");
        fs::write(&file, b"body").unwrap();
        let mut text = String::new();
        io::Read::read_to_string(&mut open_regular_file(&file).unwrap(), &mut text).unwrap();
        assert_eq!(text, "body");
        assert!(matches!(open_regular_file(dir.path()), Err(OpenError::NotRegular)), "a folder is not a file");
        assert!(matches!(open_regular_file(&dir.path().join("missing")), Err(OpenError::Io(_))));
        let target = tempfile::tempdir().unwrap();
        dir_link(&dir.path().join("linked"), target.path());
        assert!(matches!(open_regular_file(&dir.path().join("linked")), Err(OpenError::Link)), "a junction or link is not followed");
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(&file, dir.path().join("file-link")).unwrap();
            assert!(matches!(open_regular_file(&dir.path().join("file-link")), Err(OpenError::Link)));
        }
    }

    #[test]
    fn write_atomic_replaces_in_place_and_leaves_no_temp_file() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("deep").join("run.json");
        write_atomic(&target, b"{\"a\": 1}\n").unwrap();
        write_atomic(&target, b"{\"a\": 2}\n").unwrap();
        assert_eq!(fs::read(&target).unwrap(), b"{\"a\": 2}\n");
        let names: Vec<_> = fs::read_dir(target.parent().unwrap()).unwrap().map(|e| e.unwrap().file_name()).collect();
        assert_eq!(names.len(), 1, "only the target remains: {names:?}");
    }

    #[test]
    fn write_atomic_cleans_its_temp_file_when_the_rename_fails() {
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("taken");
        fs::create_dir(&target).unwrap();
        fs::write(target.join("inside"), b"x").unwrap();
        assert!(write_atomic(&target, b"data").is_err());
        let leftovers: Vec<_> = fs::read_dir(dir.path())
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .filter(|n| n.ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty(), "{leftovers:?}");
    }
}
