//! 저장하지 않은 작업 보호(D492) — `desktop/src/unsaved-core.js` 의 판단과 `unsaved.js` 의 물음 한 쌍을 옮겼다.
//!
//! 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 앞에서 화면에 "지금 닫으면 잃는 것이 있나" 를 묻고, 있으면 Save / Discard / Cancel 로 사람에게
//! 되묻는다. 화면이 답하는 것은 평범한 자료뿐이다: 'query' → {items: [{id, label, canSave}]}, 'save' → {ok, failed: [{label, error}]},
//! 'discard' → {ok}. 셸은 그 모양을 다시 읽고, 읽을 수 없는 답은 "답이 없다" 와 같이 다룬다. Discard 는 그 자리에서 아무것도 지우지 않고
//! "버려도 된다" 만 돌려준다 — 정리(`finish`)는 부르는 쪽이 되돌릴 수 없는 단계에 들어설 때 부른다.
use std::collections::{HashMap, HashSet};
use std::future::Future;
use std::sync::Mutex;
use std::time::Duration;

use serde_json::{json, Value};
use tokio::sync::oneshot;

use crate::text::{collapse_spaces, js_trim_end, slice_utf16, utf16_len};

pub const QUERY_WAIT: Duration = Duration::from_millis(3_000);
pub const SAVE_WAIT: Duration = Duration::from_millis(20_000);
pub const DISCARD_WAIT: Duration = Duration::from_millis(2_000);
pub const MAX_ITEMS: usize = 24;
pub const SHOWN_ITEMS: usize = 8;
const MAX_ID: usize = 64;
const MAX_LABEL: usize = 80;
const MAX_ERROR: usize = 160;

pub const UNREACHABLE: &str = "Nabla could not check for unsaved work, so the update was not installed. Try again.";
pub const KEPT_OPEN: &str = "The update was not installed because you chose to keep your unsaved work open. Save it, then try again.";
pub const NOT_SAVED: &str = "Your unsaved work could not be saved, so the update was not installed. Save it yourself or discard it, then try again.";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Reason {
    Close,
    Quit,
    Reload,
    Update,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Kind {
    Query,
    Save,
    Discard,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Query => "query",
            Kind::Save => "save",
            Kind::Discard => "discard",
        }
    }

    pub fn parse(text: &str) -> Option<Kind> {
        match text {
            "query" => Some(Kind::Query),
            "save" => Some(Kind::Save),
            "discard" => Some(Kind::Discard),
            _ => None,
        }
    }

    fn wait(self) -> Duration {
        match self {
            Kind::Query => QUERY_WAIT,
            Kind::Save => SAVE_WAIT,
            Kind::Discard => DISCARD_WAIT,
        }
    }
}

/// 화면의 답 — 물을 앱 문서가 없으면(상태 창 · 창이 없음) `NoPage` 다. 화면이 답한 `null` 과 섞이지 않게 따로 둔 표지다.
#[derive(Clone, Debug, PartialEq)]
pub enum Answer {
    NoPage,
    Page(Value),
}

/// 대화상자 줄을 속일 수 있는 글자 — 제어 문자 · 줄 구분 · 방향 제어 · 폭 없는 글자.
fn strippable(c: char) -> bool {
    let code = c as u32;
    code <= 0x1f
        || (0x7f..=0x9f).contains(&code)
        || (0x200b..=0x200f).contains(&code)
        || (0x2028..=0x202e).contains(&code)
        || (0x2060..=0x2069).contains(&code)
        || code == 0xfeff
}

/// 화면이 보낸 글 → 한 줄의 짧은 글. 비면 fallback.
pub fn clean_text(raw: Option<&Value>, max: usize, fallback: &str) -> String {
    let text = raw.and_then(Value::as_str).unwrap_or("");
    let replaced: String = text.chars().map(|c| if strippable(c) { ' ' } else { c }).collect();
    let mut out = collapse_spaces(&replaced);
    if utf16_len(&out) > max {
        out = format!("{}\u{2026}", js_trim_end(&slice_utf16(&out, max - 1)));
    }
    if out.is_empty() {
        fallback.to_owned()
    } else {
        out
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Item {
    pub id: String,
    pub label: String,
    pub can_save: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Report {
    pub items: Vec<Item>,
    pub extra: usize,
}

/// 'query' 의 답 → 보고 | None(읽을 수 없다). 앱 문서가 없으면 빈 목록이다.
pub fn read_report(raw: &Answer) -> Option<Report> {
    let Answer::Page(raw) = raw else { return Some(Report { items: Vec::new(), extra: 0 }) };
    let rows = raw.as_object()?.get("items")?.as_array()?;
    let mut items = Vec::new();
    let mut seen = HashSet::new();
    for row in rows.iter().take(MAX_ITEMS) {
        let Some(obj) = row.as_object() else { continue };
        let Some(id) = obj.get("id").and_then(Value::as_str).filter(|id| !id.is_empty() && utf16_len(id) <= MAX_ID) else { continue };
        if !seen.insert(id.to_owned()) {
            continue;
        }
        items.push(Item {
            id: id.to_owned(),
            label: clean_text(obj.get("label"), MAX_LABEL, "Unsaved work"),
            can_save: obj.get("canSave") == Some(&Value::Bool(true)),
        });
    }
    Some(Report { items, extra: rows.len().saturating_sub(MAX_ITEMS) })
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SaveResult {
    pub ok: bool,
    pub failed: Vec<(String, String)>,
}

/// 'save' 의 답 → 결과. 읽을 수 없으면 저장되지 않은 것으로 본다(떠나지 않는다).
pub fn read_save(raw: &Answer) -> SaveResult {
    let Answer::Page(raw) = raw else { return SaveResult { ok: true, failed: Vec::new() } };
    let Some(ok) = raw.as_object().and_then(|o| o.get("ok")).and_then(Value::as_bool) else { return SaveResult { ok: false, failed: Vec::new() } };
    let failed = raw
        .get("failed")
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .take(SHOWN_ITEMS)
                .map(|row| (clean_text(row.get("label"), MAX_LABEL, "Unsaved work"), clean_text(row.get("error"), MAX_ERROR, "")))
                .collect()
        })
        .unwrap_or_default();
    SaveResult { ok, failed }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Save,
    Discard,
    Cancel,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DialogKind {
    Warning,
    Error,
    Info,
    Question,
}

/// 네이티브 대화상자의 명세 — 버튼 순서와 그 뜻을 같이 쥔다. 기본 단추는 늘 안전한 쪽이다.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DialogSpec {
    pub kind: DialogKind,
    pub message: String,
    pub detail: String,
    pub buttons: Vec<String>,
    pub default_id: usize,
    pub cancel_id: usize,
}

fn effect(reason: Reason) -> &'static str {
    match reason {
        Reason::Close => "Closing Nabla now would lose it.",
        Reason::Quit => "Quitting Nabla now would lose it.",
        Reason::Reload => "Reloading now would lose it.",
        Reason::Update => "Installing the update restarts Nabla and would lose it.",
    }
}

/// 저장할 수 없는 항목이 하나라도 있으면 Save 를 내지 않는다(저장한다고 해 놓고 버리는 일이 없게).
pub fn dialog_for(reason: Reason, report: &Report) -> (DialogSpec, Vec<Action>) {
    let can_save = !report.items.is_empty() && report.items.iter().all(|i| i.can_save);
    let mut lines: Vec<String> = report.items.iter().take(SHOWN_ITEMS).map(|i| format!("\u{2022} {}", i.label)).collect();
    let hidden = report.items.len().saturating_sub(SHOWN_ITEMS) + report.extra;
    if hidden > 0 {
        lines.push(format!("\u{2022} and {hidden} more"));
    }
    let keeps = if reason == Reason::Update { "goes back to Nabla and the update stays ready" } else { "goes back to Nabla" };
    let tail = if can_save {
        format!("Save keeps it, Discard throws it away, and Cancel {keeps}.")
    } else {
        format!("Some of it cannot be saved from here. Discard throws it away; Cancel {keeps} so you can keep it.")
    };
    let actions = if can_save { vec![Action::Save, Action::Discard, Action::Cancel] } else { vec![Action::Discard, Action::Cancel] };
    let buttons: Vec<String> = actions
        .iter()
        .map(|a| match a {
            Action::Save => "Save",
            Action::Discard => "Discard",
            Action::Cancel => "Cancel",
        })
        .map(str::to_owned)
        .collect();
    let last = buttons.len() - 1;
    let spec = DialogSpec {
        kind: DialogKind::Warning,
        message: "Nabla has unsaved work".into(),
        detail: format!("{}\n\n{} {tail}", lines.join("\n"), effect(reason)),
        buttons,
        default_id: if can_save { 0 } else { last },
        cancel_id: last,
    };
    (spec, actions)
}

pub fn save_failed_spec(result: &SaveResult) -> DialogSpec {
    let lines: Vec<String> =
        result.failed.iter().map(|(label, error)| if error.is_empty() { format!("\u{2022} {label}") } else { format!("\u{2022} {label}: {error}") }).collect();
    let head = if lines.is_empty() { String::new() } else { format!("{}\n\n", lines.join("\n")) };
    DialogSpec {
        kind: DialogKind::Error,
        message: "Your unsaved work could not be saved".into(),
        detail: format!("{head}Nothing was closed. Fix the problem and try again, or discard the work when you leave."),
        buttons: vec!["OK".into()],
        default_id: 0,
        cancel_id: 0,
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Clean,
    Saved,
    Discarded,
    Unreachable,
    Cancelled,
    NotSaved,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Verdict {
    pub proceed: bool,
    pub outcome: Outcome,
    pub reason: Option<String>,
}

impl Verdict {
    fn go(outcome: Outcome) -> Verdict {
        Verdict { proceed: true, outcome, reason: None }
    }

    fn stop(outcome: Outcome, reason: &str) -> Verdict {
        Verdict { proceed: false, outcome, reason: Some(reason.to_owned()) }
    }

    /// Discard 를 골랐다 — 되돌릴 수 없는 단계 앞에서 `UnsavedGuard::finish` 를 부른다.
    pub fn discards(&self) -> bool {
        self.outcome == Outcome::Discarded
    }
}

/// 접착층이 주입하는 손 — 화면에 묻기, 대화상자 둘.
pub trait UnsavedDeps: Send + Sync {
    fn ask(&self, kind: Kind) -> impl Future<Output = Result<Answer, String>> + Send;
    fn choose(&self, spec: &DialogSpec) -> impl Future<Output = Result<usize, String>> + Send;
    fn alert(&self, spec: &DialogSpec) -> impl Future<Output = ()> + Send;
    fn log(&self, level: &str, message: &str);
}

pub struct UnsavedGuard<D: UnsavedDeps> {
    deps: D,
    gate: tokio::sync::Mutex<()>,
}

impl<D: UnsavedDeps> UnsavedGuard<D> {
    pub fn new(deps: D) -> UnsavedGuard<D> {
        UnsavedGuard { deps, gate: tokio::sync::Mutex::new(()) }
    }

    pub fn deps(&self) -> &D {
        &self.deps
    }

    /// 상한을 코어가 건다 — 화면이 멈춰도 끝내기가 영영 걸리지 않게.
    async fn call(&self, kind: Kind) -> Result<Answer, String> {
        match tokio::time::timeout(kind.wait(), self.deps.ask(kind)).await {
            Ok(answer) => answer,
            Err(_) => Err(format!("no answer to {} within {} ms", kind.as_str(), kind.wait().as_millis())),
        }
    }

    /// 한 번에 하나 — 창 닫기의 물음이 떠 있는 동안 업데이트나 새로고침이 둘째 대화상자를 겹쳐 띄우지 않는다.
    pub async fn check(&self, reason: Reason) -> Verdict {
        let _turn = self.gate.lock().await;
        let report = match self.call(Kind::Query).await {
            Ok(answer) => read_report(&answer),
            Err(err) => {
                self.deps.log("warn", &format!("could not read the unsaved work of the window: {err}"));
                None
            }
        };
        let Some(report) = report else {
            // 끝내기 · 새로고침은 멈추지 않는다. 업데이트는 미룰 수 있고 모르는 채 재시작하면 쓰던 작업이 사라지므로 설치하지 않는다.
            return if reason == Reason::Update { Verdict::stop(Outcome::Unreachable, UNREACHABLE) } else { Verdict::go(Outcome::Unreachable) };
        };
        if report.items.is_empty() {
            return Verdict::go(Outcome::Clean);
        }
        let (spec, actions) = dialog_for(reason, &report);
        let action = match self.deps.choose(&spec).await {
            Ok(picked) => actions.get(picked).copied().unwrap_or(Action::Cancel),
            Err(err) => {
                self.deps.log("warn", &format!("the unsaved-work dialog failed; keeping Nabla open: {err}"));
                return Verdict::stop(Outcome::Cancelled, KEPT_OPEN);
            }
        };
        self.deps.log("info", &format!("unsaved work: {} items, {:?}", report.items.len() + report.extra, action));
        match action {
            Action::Cancel => Verdict::stop(Outcome::Cancelled, KEPT_OPEN),
            Action::Discard => Verdict::go(Outcome::Discarded),
            Action::Save => {
                let saved = match self.call(Kind::Save).await {
                    Ok(answer) => read_save(&answer),
                    Err(err) => {
                        self.deps.log("warn", &format!("saving the unsaved work did not finish: {err}"));
                        SaveResult { ok: false, failed: Vec::new() }
                    }
                };
                if saved.ok {
                    return Verdict::go(Outcome::Saved);
                }
                self.deps.alert(&save_failed_spec(&saved)).await;
                Verdict::stop(Outcome::NotSaved, NOT_SAVED)
            }
        }
    }

    /// Discard 의 정리 — 화면에 버리기로 한 것을 거두게 한다. 상한이 지나도 그냥 떠난다.
    pub async fn finish(&self, verdict: &Verdict) {
        if !verdict.discards() {
            return;
        }
        if let Err(err) = self.call(Kind::Discard).await {
            self.deps.log("warn", &format!("could not tell the window to drop its unsaved work: {err}"));
        }
    }
}

/// 화면으로 보낸 물음의 대기 목록 — 답은 셸이 낸 물음의 id 와 종류가 맞을 때 한 번만 받는다.
#[derive(Default)]
pub struct Pending {
    waiting: Mutex<HashMap<String, (Kind, oneshot::Sender<Value>)>>,
}

/// 대기 항목 하나 — 기다림이 접히면(상한 · 취소) 떨어지며 목록에서 빠진다.
pub struct Waiter<'a> {
    pending: &'a Pending,
    id: String,
    rx: Option<oneshot::Receiver<Value>>,
}

impl Waiter<'_> {
    pub fn request(&self, kind: Kind) -> Value {
        json!({ "id": self.id, "kind": kind.as_str() })
    }

    pub async fn answer(mut self) -> Result<Value, String> {
        let rx = self.rx.take().ok_or("already answered")?;
        rx.await.map_err(|_| "withdrawn".to_owned())
    }
}

impl Drop for Waiter<'_> {
    fn drop(&mut self) {
        self.pending.waiting.lock().unwrap_or_else(|e| e.into_inner()).remove(&self.id);
    }
}

impl Pending {
    pub fn open(&self, id: String, kind: Kind) -> Waiter<'_> {
        let (tx, rx) = oneshot::channel();
        self.waiting.lock().unwrap_or_else(|e| e.into_inner()).insert(id.clone(), (kind, tx));
        Waiter { pending: self, id, rx: Some(rx) }
    }

    /// 창의 답 — 모르는 id(이미 접은 물음 · 지어낸 것)와 종류가 다른 답은 false.
    pub fn answer(&self, payload: &Value) -> bool {
        let Some(id) = payload.get("id").and_then(Value::as_str) else { return false };
        let Some(kind) = payload.get("kind").and_then(Value::as_str).and_then(Kind::parse) else { return false };
        let mut waiting = self.waiting.lock().unwrap_or_else(|e| e.into_inner());
        if waiting.get(id).map(|(k, _)| *k) != Some(kind) {
            return false;
        }
        let Some((_, tx)) = waiting.remove(id) else { return false };
        let _ = tx.send(payload.get("answer").cloned().unwrap_or(Value::Null));
        true
    }

    #[cfg(test)]
    fn waiting(&self) -> usize {
        self.waiting.lock().unwrap_or_else(|e| e.into_inner()).len()
    }
}

/// 허락한 새로고침 하나가 막음 없이 지나갈 수 있는 시간(`unsaved.js` 의 ALLOW_RELOAD_MS).
pub const ALLOW_RELOAD: Duration = Duration::from_millis(5_000);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LeaveVerdict {
    /// 떠나게 둔다(끝내기 · 업데이트로 이미 떠나기로 했거나, 사람이 방금 허락한 새로고침)
    Leave,
    /// 막은 채로 두고 사람에게 묻는다(묻는 쪽이 허락하면 다시 새로고침한다)
    Ask,
    /// 이미 묻는 중이다 — 막은 채로 둔다
    Stay,
}

/// 페이지의 beforeunload 가 떠남을 막았을 때의 중재(D492) — `unsaved.js` 의 `onPreventUnload` 와 같은 판정이다. 화면은 저장하지 않은 작업이
/// 있는 동안 늘 막고, 앱 창은 앱 문서 밖으로 이동하지 않으므로 셸이 묻지 않은 떠남은 새로고침뿐이다. 막은 채로 묻는 까닭은, 막힌 동안에도
/// 화면이 무엇이 저장되지 않았는지에 답할 수 있어야 하기 때문이다.
#[derive(Debug, Default)]
pub struct LeaveGate {
    allowed_until: Option<std::time::Instant>,
    asking: bool,
}

impl LeaveGate {
    pub fn on_prevent_unload(&mut self, leaving: bool, now: std::time::Instant) -> LeaveVerdict {
        if leaving {
            return LeaveVerdict::Leave;
        }
        if self.allowed_until.take().is_some_and(|until| now < until) {
            return LeaveVerdict::Leave;
        }
        if self.asking {
            return LeaveVerdict::Stay;
        }
        self.asking = true;
        LeaveVerdict::Ask
    }

    /// 물음이 끝났다 — 떠나기로 했으면 그 새로고침 하나를 허락한다(정리가 끝난 뒤에 부른다 — 정리가 길어져도 허락의 시간이 줄지 않게).
    pub fn asked(&mut self, proceed: bool, now: std::time::Instant) {
        self.asking = false;
        self.allowed_until = proceed.then_some(now + ALLOW_RELOAD);
    }

    /// 탐색이 확정됐다 — 쓰지 않은 허락을 닫는다.
    pub fn navigated(&mut self) {
        self.allowed_until = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Fake {
        answers: Mutex<HashMap<Kind, Result<Answer, String>>>,
        picked: usize,
        asked: Mutex<Vec<Kind>>,
        alerts: AtomicUsize,
        hang: Option<Kind>,
    }

    impl Fake {
        fn new(query: Value) -> Fake {
            let mut answers = HashMap::new();
            answers.insert(Kind::Query, Ok(Answer::Page(query)));
            answers.insert(Kind::Save, Ok(Answer::Page(json!({"ok": true}))));
            answers.insert(Kind::Discard, Ok(Answer::Page(json!({"ok": true}))));
            Fake { answers: Mutex::new(answers), picked: 0, asked: Mutex::new(Vec::new()), alerts: AtomicUsize::new(0), hang: None }
        }
    }

    impl UnsavedDeps for Fake {
        async fn ask(&self, kind: Kind) -> Result<Answer, String> {
            self.asked.lock().unwrap().push(kind);
            if self.hang == Some(kind) {
                std::future::pending::<()>().await;
            }
            self.answers.lock().unwrap().get(&kind).cloned().unwrap_or(Err("no answer".into()))
        }
        async fn choose(&self, _spec: &DialogSpec) -> Result<usize, String> {
            Ok(self.picked)
        }
        async fn alert(&self, _spec: &DialogSpec) {
            self.alerts.fetch_add(1, Ordering::SeqCst);
        }
        fn log(&self, _level: &str, _message: &str) {}
    }

    fn dirty(can_save: bool) -> Value {
        json!({"items": [{"id": "draft", "label": "Draft\u{202e} note\nline", "canSave": can_save}]})
    }

    #[test]
    fn page_text_is_one_safe_line() {
        assert_eq!(clean_text(Some(&json!("a\u{202e}b\u{0}\nc")), 80, "x"), "a b c");
        assert_eq!(clean_text(Some(&json!("   ")), 80, "fallback"), "fallback");
        assert_eq!(clean_text(Some(&json!(5)), 80, "fallback"), "fallback");
        let long = clean_text(Some(&json!("w".repeat(100))), 10, "x");
        assert_eq!(utf16_len(&long), 10);
        assert!(long.ends_with('\u{2026}'));
    }

    #[test]
    fn reports_are_bounded_and_deduplicated() {
        let rows: Vec<Value> = (0..30).map(|i| json!({"id": format!("i{}", i % 25), "label": "L", "canSave": true})).collect();
        let report = read_report(&Answer::Page(json!({"items": rows}))).unwrap();
        assert_eq!(report.items.len(), 24);
        assert_eq!(report.extra, 6);
        assert_eq!(read_report(&Answer::Page(json!({"nope": 1}))), None);
        assert_eq!(read_report(&Answer::NoPage), Some(Report { items: vec![], extra: 0 }));
        let bad_ids = read_report(&Answer::Page(json!({"items": [{"id": ""}, {"id": "x".repeat(65)}, 3, {"id": "ok"}]}))).unwrap();
        assert_eq!(bad_ids.items.iter().map(|i| i.id.as_str()).collect::<Vec<_>>(), vec!["ok"]);
    }

    #[test]
    fn the_dialog_offers_save_only_when_everything_can_be_saved() {
        let report = read_report(&Answer::Page(dirty(true))).unwrap();
        let (spec, actions) = dialog_for(Reason::Update, &report);
        assert_eq!(spec.buttons, vec!["Save", "Discard", "Cancel"]);
        assert_eq!((spec.default_id, spec.cancel_id), (0, 2));
        assert!(spec.detail.contains("Installing the update restarts Nabla"));
        assert!(spec.detail.contains("the update stays ready"));
        assert_eq!(actions, vec![Action::Save, Action::Discard, Action::Cancel]);
        let unsavable = read_report(&Answer::Page(dirty(false))).unwrap();
        let (spec, _) = dialog_for(Reason::Close, &unsavable);
        assert_eq!(spec.buttons, vec!["Discard", "Cancel"]);
        assert_eq!((spec.default_id, spec.cancel_id), (1, 1), "the default is the safe button");
    }

    #[tokio::test]
    async fn clean_windows_proceed_without_a_dialog() {
        let guard = UnsavedGuard::new(Fake::new(json!({"items": []})));
        assert_eq!(guard.check(Reason::Quit).await, Verdict::go(Outcome::Clean));
    }

    #[tokio::test]
    async fn discard_defers_the_cleanup_until_finish() {
        let mut fake = Fake::new(dirty(true));
        fake.picked = 1;
        let guard = UnsavedGuard::new(fake);
        let verdict = guard.check(Reason::Close).await;
        assert!(verdict.proceed && verdict.discards());
        assert_eq!(*guard.deps().asked.lock().unwrap(), vec![Kind::Query]);
        guard.finish(&verdict).await;
        assert_eq!(*guard.deps().asked.lock().unwrap(), vec![Kind::Query, Kind::Discard]);
    }

    #[tokio::test]
    async fn a_failed_save_keeps_nabla_open_and_says_so() {
        let fake = Fake::new(dirty(true));
        fake.answers.lock().unwrap().insert(Kind::Save, Ok(Answer::Page(json!({"ok": false, "failed": [{"label": "Draft", "error": "disk full"}]}))));
        let guard = UnsavedGuard::new(fake);
        assert_eq!(guard.check(Reason::Quit).await, Verdict::stop(Outcome::NotSaved, NOT_SAVED));
        assert_eq!(guard.deps().alerts.load(Ordering::SeqCst), 1);
    }

    #[tokio::test(start_paused = true)]
    async fn a_silent_window_lets_quit_go_but_holds_an_update() {
        let mut fake = Fake::new(json!({}));
        fake.hang = Some(Kind::Query);
        let guard = UnsavedGuard::new(fake);
        assert_eq!(guard.check(Reason::Quit).await, Verdict::go(Outcome::Unreachable));
        assert_eq!(guard.check(Reason::Update).await, Verdict::stop(Outcome::Unreachable, UNREACHABLE));
    }

    #[tokio::test]
    async fn answers_match_the_question_id_and_kind_once() {
        let pending = Pending::default();
        let waiter = pending.open("q1".into(), Kind::Query);
        assert_eq!(waiter.request(Kind::Query), json!({"id": "q1", "kind": "query"}));
        assert!(!pending.answer(&json!({"id": "q1", "kind": "save", "answer": 1})));
        assert!(!pending.answer(&json!({"id": "nope", "kind": "query"})));
        assert!(pending.answer(&json!({"id": "q1", "kind": "query", "answer": {"items": []}})));
        assert!(!pending.answer(&json!({"id": "q1", "kind": "query"})), "only once");
        assert_eq!(waiter.answer().await.unwrap(), json!({"items": []}));
        let dropped = pending.open("q2".into(), Kind::Save);
        assert_eq!(pending.waiting(), 1);
        drop(dropped);
        assert_eq!(pending.waiting(), 0, "a withdrawn question leaves no entry");
    }

    #[test]
    fn a_blocked_reload_is_asked_once_and_the_approved_reload_leaves() {
        let mut gate = LeaveGate::default();
        let now = std::time::Instant::now();
        assert_eq!(gate.on_prevent_unload(true, now), LeaveVerdict::Leave, "quitting or updating leaves without asking");
        assert_eq!(gate.on_prevent_unload(false, now), LeaveVerdict::Ask);
        assert_eq!(gate.on_prevent_unload(false, now), LeaveVerdict::Stay, "a second block while asking does not ask again");
        gate.asked(true, now);
        assert_eq!(gate.on_prevent_unload(false, now + Duration::from_millis(100)), LeaveVerdict::Leave, "the approved reload goes through");
        assert_eq!(gate.on_prevent_unload(false, now + Duration::from_millis(200)), LeaveVerdict::Ask, "the approval is used once");
        gate.asked(false, now);
        assert_eq!(gate.on_prevent_unload(false, now), LeaveVerdict::Ask, "Cancel allows nothing");
    }

    #[test]
    fn an_unused_reload_approval_closes_on_navigation_or_after_its_window() {
        let mut gate = LeaveGate::default();
        let now = std::time::Instant::now();
        assert_eq!(gate.on_prevent_unload(false, now), LeaveVerdict::Ask);
        gate.asked(true, now);
        gate.navigated();
        assert_eq!(gate.on_prevent_unload(false, now), LeaveVerdict::Ask, "a committed navigation closed the approval");
        gate.asked(true, now);
        assert_eq!(gate.on_prevent_unload(false, now + ALLOW_RELOAD + Duration::from_millis(1)), LeaveVerdict::Ask, "an approval expires");
    }
}
