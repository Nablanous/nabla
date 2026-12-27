//! 네이티브 확인 창 — Electron 의 `dialog.showMessageBox` 와 같은 칸(굵은 한 줄 · 본문 · 단추들 · 기본 단추 · 취소 단추 · 확인란)을 Windows 의
//! TaskDialog 로 띄운다. 기본 단추는 부르는 쪽이 고른다 — 되돌릴 수 없는 단추가 Enter 하나로 눌리지 않게(끝내기 확인의 기본은 Cancel 이다).
//! 창은 셸 창을 주인으로 삼아 모달로 뜨고, 주 스레드의 메시지 고리를 막지 않게 따로 된 스레드에서 돈다.
use crate::unsaved::{DialogKind, DialogSpec};

#[derive(Clone, Debug)]
pub struct MessageBox {
    pub title: String,
    pub spec: DialogSpec,
    pub checkbox: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Response {
    pub button: usize,
    pub checked: bool,
}

/// 주인 창(HWND 값)과 함께 띄우고 누른 단추를 기다린다. 창을 띄우지 못하면 취소 단추다.
pub async fn show(owner: Option<isize>, message: MessageBox) -> Response {
    let cancel = Response { button: message.spec.cancel_id, checked: false };
    tauri::async_runtime::spawn_blocking(move || show_blocking(owner, &message)).await.unwrap_or(cancel)
}

/// 이 스레드에서 띄운다 — 메시지 고리가 돌기 전 기동 실패(`run`)는 기다릴 비동기 실행기도 창도 없다.
#[cfg(windows)]
pub(crate) fn show_blocking(owner: Option<isize>, message: &MessageBox) -> Response {
    use windows::core::{BOOL, PCWSTR};
    use windows::Win32::Foundation::HWND;
    use windows::Win32::UI::Controls::{
        TaskDialogIndirect, TASKDIALOGCONFIG, TASKDIALOGCONFIG_0, TASKDIALOG_BUTTON, TDF_ALLOW_DIALOG_CANCELLATION, TDF_POSITION_RELATIVE_TO_WINDOW,
        TDF_SIZE_TO_CONTENT, TD_ERROR_ICON, TD_INFORMATION_ICON, TD_WARNING_ICON,
    };

    const IDCANCEL: i32 = 2;
    const FIRST_ID: i32 = 100;
    let wide = |s: &str| s.encode_utf16().chain(std::iter::once(0)).collect::<Vec<u16>>();
    let spec = &message.spec;
    let cancel = Response { button: spec.cancel_id, checked: false };
    let title = wide(&message.title);
    let instruction = wide(&spec.message);
    let content = wide(&spec.detail);
    let labels: Vec<Vec<u16>> = spec.buttons.iter().map(|b| wide(b)).collect();
    let buttons: Vec<TASKDIALOG_BUTTON> =
        labels.iter().enumerate().map(|(i, label)| TASKDIALOG_BUTTON { nButtonID: FIRST_ID + i as i32, pszButtonText: PCWSTR(label.as_ptr()) }).collect();
    let checkbox = message.checkbox.as_deref().map(wide);
    let icon = match spec.kind {
        DialogKind::Warning => TD_WARNING_ICON,
        DialogKind::Error => TD_ERROR_ICON,
        DialogKind::Info => TD_INFORMATION_ICON,
        DialogKind::Question => PCWSTR::null(),
    };
    let config = TASKDIALOGCONFIG {
        cbSize: std::mem::size_of::<TASKDIALOGCONFIG>() as u32,
        hwndParent: HWND(owner.unwrap_or(0) as *mut std::ffi::c_void),
        dwFlags: TDF_ALLOW_DIALOG_CANCELLATION | TDF_SIZE_TO_CONTENT | TDF_POSITION_RELATIVE_TO_WINDOW,
        pszWindowTitle: PCWSTR(title.as_ptr()),
        Anonymous1: TASKDIALOGCONFIG_0 { pszMainIcon: icon },
        pszMainInstruction: PCWSTR(instruction.as_ptr()),
        pszContent: PCWSTR(content.as_ptr()),
        cButtons: buttons.len() as u32,
        pButtons: buttons.as_ptr(),
        nDefaultButton: FIRST_ID + spec.default_id as i32,
        pszVerificationText: checkbox.as_ref().map_or(PCWSTR::null(), |c| PCWSTR(c.as_ptr())),
        ..Default::default()
    };
    let mut pressed = 0i32;
    let mut checked = BOOL(0);
    // SAFETY: 설정과 그 글자 · 단추 배열은 이 호출이 끝날 때까지 산다.
    let shown = unsafe { TaskDialogIndirect(&config, Some(&mut pressed), None, Some(&mut checked)) };
    if shown.is_err() {
        return cancel;
    }
    let button = if pressed == IDCANCEL {
        spec.cancel_id
    } else {
        usize::try_from(pressed - FIRST_ID).ok().filter(|i| *i < spec.buttons.len()).unwrap_or(spec.cancel_id)
    };
    Response { button, checked: checked.as_bool() }
}

#[cfg(not(windows))]
pub(crate) fn show_blocking(_owner: Option<isize>, message: &MessageBox) -> Response {
    Response { button: message.spec.cancel_id, checked: false }
}

/// 단추 하나짜리 알림.
pub fn notice(kind: DialogKind, message: &str, detail: &str) -> DialogSpec {
    DialogSpec { kind, message: message.to_owned(), detail: detail.to_owned(), buttons: vec!["OK".into()], default_id: 0, cancel_id: 0 }
}
