//! 채팅 화면의 상태와 그것을 바꾸는 한 함수(`App::handle`) — 입력(키 · 붙여 넣기 · 박자)과 네트워크 결과(`Msg`)를 받아 상태를
//! 고치고 할 일(`Effect`)을 돌려준다. 여기는 I/O 가 없다: 요청은 `net.rs` 가, 그리기는 `view.rs` 가 한다. 그래서 흐름 전체를 시험이 잰다.
//!
//! 흐름은 파이썬 `backend/tui/app.py` 와 같다: 입력 → (명령이면) 명령 → (사람의 답을 기다리는 엔진 요청 · 게이트 · 계획이 있고 짧은
//! 답이면) 답 → 대상에 따라 엔진 대화의 다음 말 또는 워크플로 실행. 판정은 전부 서버에 있다.

use std::collections::HashSet;
use std::time::{Duration, Instant};

use crossterm::event::{KeyCode, KeyEvent, KeyEventKind, KeyModifiers, MouseEvent, MouseEventKind};
use serde_json::Value;

use super::commands::{Cmd, match_commands, parse_command};
use super::composer::Composer;
use super::model::{
    BUILD_REQUEST, CliState, Kind, RUN_DONE, RUN_FAILED, RUN_STOPPED, Target, ThreadReader, Tone, default_target, event_line,
    execution_end, node_end_tail, pending_requests, run_meta, run_of, team_meta, thread_body,
};
use crate::follow::StopFlag;
use crate::pystr::{get, head, py_str, squash, truthy};

const SHORT_YES: &[&str] = &["y", "a", "yes"];
const SHORT_NO: &[&str] = &["n", "no"];
/// 대화 칸이 기억하는 항목 수의 상한 — 넘으면 오래된 것부터 버린다(답을 기다리는 카드는 남긴다)
const LOG_MAX: usize = 1500;
/// run 카드 하나의 흐름 줄 상한 — 넘으면 오래된 줄부터 버린다(기다리는 게이트 줄은 남긴다)
const RUN_ROWS_MAX: usize = 2000;
const DOUBLE_CTRL_C: Duration = Duration::from_secs(2);
const FOLDER_NONE: &str = "__none__";

/// 화면 글의 색 이름 — 그리는 쪽(`view.rs`)이 팔레트로 바꾼다.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ink {
    Accent,
    AccentBold,
    Ok,
    Err,
    Warn,
    Muted,
    Dim,
    Text,
    TextBold,
    White,
}

impl From<Tone> for Ink {
    fn from(tone: Tone) -> Ink {
        match tone {
            Tone::Accent => Ink::Accent,
            Tone::Ok => Ink::Ok,
            Tone::Err => Ink::Err,
            Tone::Warn => Ink::Warn,
            Tone::Muted => Ink::Muted,
            Tone::Dim => Ink::Dim,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NoteKind {
    Info,
    Err,
    Warn,
}

pub type Spans = Vec<(String, Ink)>;

#[derive(Clone, Debug)]
pub struct Assistant {
    pub name: String,
    pub model: String,
    pub glyph: &'static str,
    pub text: String,
    pub activity: String,
    pub started: Instant,
    pub streamed: bool,
    pub done: bool,
    pub ok: bool,
    pub error: String,
    pub meta: String,
}

#[derive(Clone, Debug)]
pub enum RunRow {
    /// `skipped` 는 건너뛴 노드(`node_skipped`)의 줄이다 — 실행이 아니라 `node_executions` 에 짝이 없다
    Node {
        node: String,
        iter: Option<i64>,
        who: String,
        open: bool,
        t0: Instant,
        glyph: &'static str,
        tone: Tone,
        tail: String,
        skipped: bool,
    },
    Line {
        glyph: &'static str,
        text: String,
        tone: Tone,
        gate: Option<GateRef>,
        waiting: bool,
    },
}

/// 흐름 줄이 가리키는 게이트 질문 — 노드와 그 질문의 `ask_id`. 같은 노드가 다시 물어도 줄마다 제 질문만 바뀐다.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GateRef {
    pub node: String,
    pub ask_id: Option<String>,
}

#[derive(Clone, Debug)]
pub struct RunCard {
    pub name: String,
    pub detail: String,
    pub rows: Vec<RunRow>,
    pub output: String,
    pub started: Instant,
    pub done: bool,
    pub ok: bool,
    pub meta: String,
    /// 줄 상한으로 버린 노드 줄의 수(노드마다) — `reconcile` 이 버린 줄을 다시 세우지 않게
    pub dropped: Vec<(String, usize)>,
}

/// 사람을 기다리는 게이트 하나 — 답은 그 질문의 `ask_id` 로만 간다(D575). 같은 노드가 다시 물으면 옛 카드는 걷힌다.
#[derive(Clone, Debug)]
pub struct GateCard {
    pub event: Value,
    pub run_id: String,
    pub node: String,
    pub ask_id: Option<String>,
    pub run_card: u64,
    pub status: Option<String>,
}

#[derive(Clone, Debug)]
pub struct RequestCard {
    pub request: Value,
    pub request_id: String,
    pub who: String,
    pub thread_id: String,
    pub status: Option<String>,
}

impl RequestCard {
    /// 여기서 승인 · 거절로 답할 수 있는가 — 글 답(`questions`)과 엔진 화면 전용(`none`)은 아니다.
    pub fn answerable(&self) -> bool {
        self.request.get("answer").and_then(Value::as_str) == Some("approve")
    }
}

#[derive(Clone, Debug)]
pub struct PlanCard {
    pub row: Value,
    pub approvable: bool,
    pub status: Option<String>,
}

#[derive(Clone, Debug)]
pub enum Body {
    User { text: String, note: String },
    Assistant(Assistant),
    Note { kind: NoteKind, spans: Spans },
    Run(RunCard),
    Gate(GateCard),
    Request(RequestCard),
    Plan(PlanCard),
}

#[derive(Clone, Debug)]
pub struct Entry {
    pub id: u64,
    pub hidden: bool,
    pub body: Body,
}

#[derive(Clone, Debug)]
pub struct Thread {
    pub id: String,
    pub agent: String,
    pub title: String,
    pub model: String,
}

#[derive(Clone, Debug)]
pub struct Busy {
    pub turn: u64,
    pub label: &'static str,
    pub since: Instant,
    pub stop: StopFlag,
    pub live: u64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PickPurpose {
    Target,
    Folder,
    /// 게이트가 여럿 열려 있을 때 어느 것에 답할지 — 답(승인 · 거절)과 한마디는 고르기 전에 정해졌다
    Gate {
        approve: bool,
        note: String,
    },
}

#[derive(Clone, Debug)]
pub struct PickItem {
    pub id: String,
    pub glyph: String,
    pub name: String,
    pub detail: String,
    pub tail: String,
    pub tail_ink: Ink,
    pub search: String,
    pub disabled: bool,
}

#[derive(Clone, Debug)]
pub struct Picker {
    pub title: String,
    pub hint: String,
    pub items: Vec<PickItem>,
    pub query: String,
    pub highlighted: usize,
    pub purpose: PickPurpose,
    selected: Option<String>,
}

impl Picker {
    pub fn new(title: &str, hint: &str, items: Vec<PickItem>, selected: Option<String>, purpose: PickPurpose) -> Picker {
        let mut picker = Picker { title: title.into(), hint: hint.into(), items, query: String::new(), highlighted: 0, purpose, selected };
        picker.refilter();
        picker
    }

    /// 거른 줄들의 번호(`items` 안의 자리).
    pub fn shown(&self) -> Vec<usize> {
        let q = self.query.trim().to_lowercase();
        (0..self.items.len())
            .filter(|i| {
                let item = &self.items[*i];
                let hay = if item.search.is_empty() { format!("{} {}", item.name, item.detail) } else { item.search.clone() };
                q.is_empty() || hay.to_lowercase().contains(&q)
            })
            .collect()
    }

    fn refilter(&mut self) {
        let shown = self.shown();
        let start = self.selected.as_ref().and_then(|sel| shown.iter().position(|i| &self.items[*i].id == sel)).unwrap_or(0);
        self.highlighted = if shown.get(start).is_some_and(|i| self.items[*i].disabled) {
            shown.iter().position(|i| !self.items[*i].disabled).unwrap_or(start)
        } else {
            start
        };
    }

    fn step(&mut self, delta: isize) {
        let shown = self.shown();
        let n = shown.len() as isize;
        if n == 0 {
            return;
        }
        let i = self.highlighted as isize;
        let mut j = if delta.abs() > 1 { (i + delta).clamp(0, n - 1) } else { (i + delta).rem_euclid(n) };
        for _ in 0..n {
            if !self.items[shown[j as usize]].disabled {
                break;
            }
            j = (j + if delta > 0 { 1 } else { -1 }).rem_euclid(n);
        }
        self.highlighted = j as usize;
    }

    fn chosen(&self) -> Option<String> {
        let shown = self.shown();
        let item = &self.items[*shown.get(self.highlighted)?];
        (!item.disabled).then(|| item.id.clone())
    }
}

#[derive(Clone, Debug)]
pub enum Modal {
    Picker(Picker),
    Help { scroll: u16 },
}

/// 입력칸 위의 명령 창 — 지금 맞는 명령 이름들과 강조된 자리. Esc 로 닫으면 글이 바뀔 때까지 닫혀 있다.
#[derive(Clone, Debug, Default)]
pub struct Popup {
    pub names: Vec<&'static str>,
    pub index: usize,
    dismissed_for: Option<String>,
}

/// 네트워크 결과 · 입력 — `App::handle` 이 받는 것.
#[derive(Debug)]
pub enum Msg {
    Key(KeyEvent),
    Paste(String),
    Mouse(MouseEvent),
    Tick,
    Loaded {
        online: bool,
        settings: Value,
        engine: Option<bool>,
        problem: Option<(String, String)>,
        agents: Vec<Target>,
        workflows: Vec<Target>,
    },
    Agents {
        online: bool,
        engine: Option<bool>,
        problem: Option<(String, String)>,
        agents: Vec<Target>,
    },
    Workflows(Vec<Target>),
    Folders(Vec<String>),
    ThreadStarted {
        turn: u64,
        target: String,
        res: Value,
    },
    ThreadView {
        turn: u64,
        thread_id: String,
        run_id: Option<String>,
        view: Value,
    },
    TurnDone {
        turn: u64,
        thread_id: String,
        run_id: Option<String>,
        view: Value,
        seconds: f64,
    },
    TurnFailed {
        turn: u64,
        error: String,
    },
    RunEvent {
        turn: u64,
        run_id: String,
        event: Value,
    },
    RunDone {
        turn: u64,
        run: Value,
    },
    RunFailed {
        turn: u64,
        error: String,
    },
    RequestAnswered {
        card: u64,
        approve: bool,
        note: String,
        result: Answer,
    },
    GateAnswered {
        card: u64,
        ask_id: Option<String>,
        approve: bool,
        note: String,
        result: Answer,
    },
    PlanFound {
        thread_id: String,
        row: Value,
    },
    PlanDecided {
        card: u64,
        approve: bool,
        said: Option<String>,
        result: Result<(), String>,
    },
    FolderChecked {
        result: Result<String, (String, String)>,
    },
    /// 키를 읽던 스레드가 멈췄다(터미널이 사라졌다) — 화면을 되돌리고 끝낸다
    InputClosed(String),
}

/// 엔진 요청 · 게이트에 답한 결과 — 한마디가 실렸나, 다른 곳에서 먼저 답했거나 이미 지난 질문인가(404 · 409), 닿지 않았나.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Answer {
    Done { noted: bool },
    Gone,
    Failed(String),
}

/// 할 일 — `net.rs` 가 실행한다.
#[derive(Debug, Clone)]
pub enum Effect {
    Load,
    ListAgents,
    ListWorkflows,
    ListFolders,
    StartAgentTurn { turn: u64, body: Option<Value>, thread_id: Option<String>, text: String, cursor: i64, stop: StopFlag },
    StartWorkflow { turn: u64, team: String, query: String, workspace: Option<String>, stop: StopFlag },
    AnswerRequest { card: u64, thread_id: String, request_id: String, approve: bool, note: String },
    AnswerGate { card: u64, run_id: String, node: String, ask_id: Option<String>, approve: bool, note: String },
    LoadPlan { thread_id: String },
    DecidePlan { card: u64, approve: bool, said: Option<String>, thread_id: String, revision: i64, plan_hash: String },
    CheckFolder { path: String },
    OpenUrl(String),
    Save(CliState),
    Bell,
}

pub struct App {
    pub version: String,
    pub motion: bool,
    pub started: Instant,
    pub intro_skipped: bool,
    pub api_base: String,
    pub web: String,
    pub online: Option<bool>,
    pub engine: Option<bool>,
    pub engine_problem: Option<(String, String)>,
    engine_told: bool,
    pub agents: Vec<Target>,
    pub workflows: Vec<Target>,
    pub target: Option<Target>,
    pub thread: Option<Thread>,
    pub reader: ThreadReader,
    pub folder: Option<String>,
    pub state: CliState,
    pub persist: bool,
    pub log: Vec<Entry>,
    next_id: u64,
    pub has_content: bool,
    pub busy: Option<Busy>,
    next_turn: u64,
    /// 지금 도는 에이전트 차례의 상대 id — 끝난 뒤 Del 의 계획을 읽을지 가른다
    turn_target: String,
    pub pending_gates: Vec<u64>,
    pub pending_requests: Vec<u64>,
    pub pending_plan: Option<u64>,
    request_cards: HashSet<String>,
    pub composer: Composer,
    pub popup: Popup,
    pub modal: Option<Modal>,
    /// 맨 아래에서 위로 올린 줄 수(0 = 맨 아래에 붙어 있다)
    pub scroll: usize,
    /// 대화 칸에 보이는 줄 수 — 그리는 쪽이 적는다(쪽 넘김의 폭)
    pub page: usize,
    pub last_answer: String,
    ctrl_c_at: Option<Instant>,
    pub quit: bool,
}

fn spans(parts: &[(&str, Ink)]) -> Spans {
    parts.iter().map(|(t, i)| (t.to_string(), *i)).collect()
}

impl App {
    pub fn new(version: &str, motion: bool, api_base: &str, web: &str, state: CliState, persist: bool) -> App {
        let folder = state.folder.clone();
        App {
            version: version.to_string(),
            motion,
            started: Instant::now(),
            intro_skipped: !motion,
            api_base: api_base.to_string(),
            web: web.to_string(),
            online: None,
            engine: None,
            engine_problem: None,
            engine_told: false,
            agents: Vec::new(),
            workflows: Vec::new(),
            target: None,
            thread: None,
            reader: ThreadReader::new(-1),
            folder,
            state,
            persist,
            log: Vec::new(),
            next_id: 1,
            has_content: false,
            busy: None,
            next_turn: 1,
            turn_target: String::new(),
            pending_gates: Vec::new(),
            pending_requests: Vec::new(),
            pending_plan: None,
            request_cards: HashSet::new(),
            composer: Composer::default(),
            popup: Popup::default(),
            modal: None,
            scroll: 0,
            page: 20,
            last_answer: String::new(),
            ctrl_c_at: None,
            quit: false,
        }
    }

    /// 시작할 때의 할 일 — 대상 목록과 서버 · 엔진의 상태를 읽는다.
    pub fn start(&self) -> Vec<Effect> {
        vec![Effect::Load]
    }

    // ── 대화 칸 ────────────────────────────────────────────────────────
    fn push(&mut self, body: Body) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        self.log.push(Entry { id, hidden: false, body });
        self.trim_log();
        id
    }

    /// 대화 칸의 기록이 `LOG_MAX` 를 넘으면 가장 오래된 것부터 버린다 — 도는 차례와 답을 기다리는 카드(요청 · 게이트 · 계획)는 남긴다.
    fn trim_log(&mut self) {
        let mut excess = self.log.len().saturating_sub(LOG_MAX);
        if excess == 0 {
            return;
        }
        let mut live: Vec<u64> = self.pending_gates.iter().chain(&self.pending_requests).copied().collect();
        live.extend(self.pending_plan);
        live.extend(self.busy.as_ref().map(|b| b.live));
        self.log.retain(|e| {
            if excess > 0 && !live.contains(&e.id) {
                excess -= 1;
                false
            } else {
                true
            }
        });
    }

    pub fn entry_mut(&mut self, id: u64) -> Option<&mut Body> {
        self.log.iter_mut().find(|e| e.id == id).map(|e| &mut e.body)
    }

    pub fn entry(&self, id: u64) -> Option<&Body> {
        self.log.iter().find(|e| e.id == id).map(|e| &e.body)
    }

    pub fn visible(&self) -> impl Iterator<Item = &Entry> {
        self.log.iter().filter(|e| !e.hidden)
    }

    /// 첫 화면을 보이는가 — 보이는 줄이 없다.
    pub fn welcome(&self) -> bool {
        self.visible().next().is_none()
    }

    pub fn note(&mut self, kind: NoteKind, parts: Spans) {
        self.push(Body::Note { kind, spans: parts });
        self.scroll = 0;
    }

    fn say(&mut self, kind: NoteKind, text: &str) {
        let ink = match kind {
            NoteKind::Info => Ink::Dim,
            NoteKind::Err => Ink::Err,
            NoteKind::Warn => Ink::Warn,
        };
        self.note(kind, vec![(text.to_string(), ink)]);
    }

    fn engine_note(&mut self) {
        let (why, hint) = self
            .engine_problem
            .clone()
            .unwrap_or_else(|| ("The chat engine isn't ready, and agent chats run in it.".to_string(), super::model::start_hint()));
        self.note(NoteKind::Warn, vec![("● ".into(), Ink::Warn), (format!("{why} "), Ink::Text), (hint, Ink::Muted)]);
    }

    fn skip_intro(&mut self) {
        self.intro_skipped = true;
    }

    fn find(&self, kind: Kind, id: &str) -> Option<Target> {
        let pool = if kind == Kind::Agent { &self.agents } else { &self.workflows };
        pool.iter().find(|t| t.id == id).cloned()
    }

    /// 새 대화가 싣는 (모델, 강도) — 특화 에이전트 · Del · 팀은 엔진이 묶은 것. 기본 에이전트는 기억한 선택, 없으면 엔진이 그 대상에 거는 것.
    pub fn new_pick(&self, t: &Target) -> (Option<String>, Option<String>) {
        if t.locked() {
            return (t.bound_model.as_deref().map(|m| t.shown_model(m)), t.bound_effort.clone());
        }
        let (sub, effort) = self.state.pick_for(&t.id);
        let model = sub.clone().or_else(|| t.bound_model.clone());
        let effort = effort.or_else(|| if sub.is_some() { None } else { t.bound_effort.clone() });
        (model, effort)
    }

    /// 상태줄 · 첫 화면 · 말풍선 머리의 `모델 · 강도`.
    pub fn model_label(&self) -> String {
        let Some(t) = self.target.as_ref().filter(|t| t.kind == Kind::Agent) else { return String::new() };
        if let Some(thread) = self.thread.as_ref().filter(|th| th.agent == t.id && !th.model.is_empty()) {
            return t.shown_model(&thread.model);
        }
        let (model, effort) = self.new_pick(t);
        [model, effort].into_iter().flatten().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" · ")
    }

    /// 열린 대화의 모델 — 말풍선의 머리와 꼬리에 쓰는 이름.
    fn open_model(&self) -> String {
        let Some(thread) = self.thread.as_ref() else { return String::new() };
        self.find(Kind::Agent, &thread.agent).map_or_else(|| thread.model.clone(), |t| t.shown_model(&thread.model))
    }

    pub fn waiting_requests(&self) -> Vec<u64> {
        self.pending_requests
            .iter()
            .copied()
            .filter(|id| matches!(self.entry(*id), Some(Body::Request(card)) if card.answerable()))
            .collect()
    }

    fn persist_state(&mut self) -> Vec<Effect> {
        self.state.folder = self.folder.clone();
        if self.persist { vec![Effect::Save(self.state.clone())] } else { Vec::new() }
    }

    fn begin(&mut self, label: &'static str, live: u64) -> (u64, StopFlag) {
        let turn = self.next_turn;
        self.next_turn += 1;
        let stop = StopFlag::default();
        self.busy = Some(Busy { turn, label, since: Instant::now(), stop: stop.clone(), live });
        self.scroll = 0;
        (turn, stop)
    }

    fn end(&mut self) {
        self.busy = None;
    }

    fn current_turn(&self, turn: u64) -> Option<&Busy> {
        self.busy.as_ref().filter(|b| b.turn == turn)
    }

    fn reset_conversation(&mut self) {
        self.thread = None;
        self.reader = ThreadReader::new(-1);
        self.pending_plan = None;
        self.pending_gates.clear();
        self.pending_requests.clear();
        self.request_cards.clear();
        self.last_answer.clear();
        self.has_content = false;
    }

    // ── 한 번의 입력 ───────────────────────────────────────────────────
    pub fn handle(&mut self, msg: Msg) -> Vec<Effect> {
        match msg {
            Msg::Key(key) => self.key(key),
            Msg::Paste(text) => {
                self.skip_intro();
                if let Some(Modal::Picker(picker)) = &mut self.modal {
                    picker.query.push_str(&text.replace(['\r', '\n'], " "));
                    picker.refilter();
                } else if self.modal.is_none() {
                    self.composer.insert_str(&text);
                    self.popup_sync();
                }
                Vec::new()
            }
            Msg::Mouse(mouse) => {
                match mouse.kind {
                    MouseEventKind::ScrollUp => self.scroll = self.scroll.saturating_add(3),
                    MouseEventKind::ScrollDown => self.scroll = self.scroll.saturating_sub(3),
                    _ => {}
                }
                Vec::new()
            }
            Msg::Tick => Vec::new(),
            Msg::Loaded { online, settings, engine, problem, agents, workflows } => {
                self.loaded(online, settings, engine, problem, agents, workflows)
            }
            Msg::Agents { online, engine, problem, agents } => self.show_agents(online, engine, problem, agents),
            Msg::Workflows(workflows) => self.show_workflows(workflows),
            Msg::Folders(choices) => self.show_folders(choices),
            Msg::ThreadStarted { turn, target, res } => self.thread_started(turn, &target, res),
            Msg::ThreadView { turn, thread_id, run_id, view } => self.turn_view(turn, &thread_id, run_id.as_deref(), &view),
            Msg::TurnDone { turn, thread_id, run_id, view, seconds } => self.turn_done(turn, &thread_id, run_id.as_deref(), &view, seconds),
            Msg::TurnFailed { turn, error } => self.turn_failed(turn, &error),
            Msg::RunEvent { turn, run_id, event } => self.workflow_event(turn, &run_id, event),
            Msg::RunDone { turn, run } => self.workflow_done(turn, &run),
            Msg::RunFailed { turn, error } => self.workflow_failed(turn, &error),
            Msg::RequestAnswered { card, approve, note, result } => self.request_answered(card, approve, &note, result),
            Msg::GateAnswered { card, ask_id, approve, note, result } => {
                self.gate_answered(card, ask_id.as_deref(), approve, &note, result)
            }
            Msg::PlanFound { thread_id, row } => self.show_plan(&thread_id, row),
            Msg::PlanDecided { card, approve, said, result } => self.plan_decided(card, approve, said, result),
            Msg::InputClosed(_) => {
                self.quit = true;
                Vec::new()
            }
            Msg::FolderChecked { result } => match result {
                Ok(real) => self.set_folder(Some(real)),
                Err((real, why)) => {
                    self.say(NoteKind::Err, &format!("✗ {real}: {why}"));
                    Vec::new()
                }
            },
        }
    }

    fn loaded(
        &mut self,
        online: bool,
        settings: Value,
        engine: Option<bool>,
        problem: Option<(String, String)>,
        agents: Vec<Target>,
        workflows: Vec<Target>,
    ) -> Vec<Effect> {
        let was_online = self.online;
        self.online = Some(online);
        self.engine = engine;
        self.engine_problem = problem;
        self.agents = agents;
        self.workflows = workflows;
        self.target = match self.target.take() {
            None => default_target(&settings, &self.state, &self.agents, &self.workflows),
            Some(t) => Some(self.find(t.kind, &t.id).unwrap_or(t)),
        };
        if !online && was_online != Some(false) {
            self.note(
                NoteKind::Err,
                vec![
                    ("● ".into(), Ink::Err),
                    (format!("Nabla server is not reachable at {}. ", self.api_base), Ink::Text),
                    (
                        "Chats need it — start the resident server (or `python -m backend.serve --port 8000`). Saved teams still show in /workflows; run one with `nabla run <team> \"<prompt>\"`.".into(),
                        Ink::Muted,
                    ),
                ],
            );
        } else if online && engine == Some(false) && !self.engine_told {
            self.engine_told = true;
            self.engine_note();
        }
        Vec::new()
    }

    // ── 키 ─────────────────────────────────────────────────────────────
    fn key(&mut self, key: KeyEvent) -> Vec<Effect> {
        if key.kind == KeyEventKind::Release {
            return Vec::new();
        }
        self.skip_intro();
        if self.modal.is_some() {
            return self.modal_key(key);
        }
        let ctrl = key.modifiers.contains(KeyModifiers::CONTROL);
        let alt = key.modifiers.contains(KeyModifiers::ALT);
        let shift = key.modifiers.contains(KeyModifiers::SHIFT);
        match key.code {
            KeyCode::Char('c') if ctrl => return self.ctrl_c(),
            KeyCode::Char('n') if ctrl => return self.run_command(Cmd::New, ""),
            KeyCode::Char('l') if ctrl => return self.run_command(Cmd::Clear, ""),
            KeyCode::Esc => {
                if self.popup_active() {
                    self.popup.dismissed_for = Some(self.composer.text());
                    self.popup.names.clear();
                } else if self.busy.is_some() {
                    return self.run_command(Cmd::Stop, "");
                }
                return Vec::new();
            }
            KeyCode::PageUp => {
                self.scroll = self.scroll.saturating_add(self.page.max(2) - 1);
                return Vec::new();
            }
            KeyCode::PageDown => {
                self.scroll = self.scroll.saturating_sub(self.page.max(2) - 1);
                return Vec::new();
            }
            _ => {}
        }
        if self.popup_active() {
            match key.code {
                KeyCode::Up => {
                    self.popup_move(-1);
                    return Vec::new();
                }
                KeyCode::Down => {
                    self.popup_move(1);
                    return Vec::new();
                }
                KeyCode::Tab | KeyCode::Enter if !shift && !alt => {
                    let name = self.popup.names.get(self.popup.index).copied().unwrap_or_default();
                    let typed = self.composer.text().trim().trim_start_matches('/').to_string();
                    if key.code == KeyCode::Enter && typed == name {
                        self.popup.names.clear();
                        return self.submit();
                    }
                    self.composer.set(&format!("/{name} "));
                    self.popup_sync();
                    return Vec::new();
                }
                _ => {}
            }
        }
        match key.code {
            KeyCode::Enter if shift || alt => self.composer.insert('\n'),
            KeyCode::Char('j') if ctrl => self.composer.insert('\n'),
            KeyCode::Enter => return self.submit(),
            KeyCode::Up | KeyCode::Down => {
                let up = key.code == KeyCode::Up;
                if self.composer.walks_history() {
                    self.composer.history(if up { -1 } else { 1 });
                } else if !self.composer.vertical(up) && shift {
                    self.scroll = if up { self.scroll.saturating_add(1) } else { self.scroll.saturating_sub(1) };
                }
            }
            KeyCode::Left => self.composer.left(),
            KeyCode::Right => self.composer.right(),
            KeyCode::Home => self.composer.home(),
            KeyCode::End => self.composer.end(),
            KeyCode::Backspace if ctrl || alt => self.composer.delete_word(),
            KeyCode::Backspace => self.composer.backspace(),
            KeyCode::Delete => self.composer.delete(),
            KeyCode::Char('w') if ctrl => self.composer.delete_word(),
            KeyCode::Char('u') if ctrl => self.composer.delete_to_start(),
            KeyCode::Char('a') if ctrl => self.composer.home(),
            KeyCode::Char('e') if ctrl => self.composer.end(),
            KeyCode::Char(c) if !ctrl && !alt => self.composer.insert(c),
            _ => return Vec::new(),
        }
        self.popup_sync();
        Vec::new()
    }

    fn ctrl_c(&mut self) -> Vec<Effect> {
        if self.busy.is_some() {
            return self.run_command(Cmd::Stop, "");
        }
        let now = Instant::now();
        if self.ctrl_c_at.is_some_and(|at| now.duration_since(at) < DOUBLE_CTRL_C) {
            self.quit = true;
            return Vec::new();
        }
        self.ctrl_c_at = Some(now);
        self.say(NoteKind::Info, "press ctrl+c again to quit");
        Vec::new()
    }

    pub fn popup_active(&self) -> bool {
        !self.popup.names.is_empty()
    }

    fn popup_sync(&mut self) {
        let text = self.composer.text();
        if self.popup.dismissed_for.as_deref() == Some(text.as_str()) {
            return;
        }
        self.popup.dismissed_for = None;
        let s = text.trim_start();
        let names: Vec<&'static str> = if !s.starts_with('/') || s.contains('\n') || s.contains(' ') {
            Vec::new()
        } else {
            match_commands(s).iter().map(|c| c.name).collect()
        };
        if names != self.popup.names {
            self.popup.index = 0;
        }
        self.popup.names = names;
    }

    fn popup_move(&mut self, delta: isize) {
        let n = self.popup.names.len() as isize;
        if n > 0 {
            self.popup.index = (self.popup.index as isize + delta).rem_euclid(n) as usize;
        }
    }

    fn modal_key(&mut self, key: KeyEvent) -> Vec<Effect> {
        let ctrl = key.modifiers.contains(KeyModifiers::CONTROL);
        match &mut self.modal {
            Some(Modal::Help { scroll }) => {
                match key.code {
                    KeyCode::Esc | KeyCode::Enter | KeyCode::Char('q') => self.modal = None,
                    KeyCode::Char('c') if ctrl => self.modal = None,
                    KeyCode::Up => *scroll = scroll.saturating_sub(1),
                    KeyCode::Down => *scroll = scroll.saturating_add(1),
                    KeyCode::PageUp => *scroll = scroll.saturating_sub(10),
                    KeyCode::PageDown => *scroll = scroll.saturating_add(10),
                    _ => {}
                }
                Vec::new()
            }
            Some(Modal::Picker(picker)) => {
                match key.code {
                    KeyCode::Esc => self.modal = None,
                    KeyCode::Char('c') if ctrl => self.modal = None,
                    KeyCode::Up => picker.step(-1),
                    KeyCode::Down => picker.step(1),
                    KeyCode::PageUp => picker.step(-8),
                    KeyCode::PageDown => picker.step(8),
                    KeyCode::Backspace => {
                        picker.query.pop();
                        picker.refilter();
                    }
                    KeyCode::Char(c) if !ctrl => {
                        picker.query.push(c);
                        picker.refilter();
                    }
                    KeyCode::Enter => {
                        let Some(choice) = picker.chosen() else { return Vec::new() };
                        let purpose = picker.purpose.clone();
                        self.modal = None;
                        return match purpose {
                            PickPurpose::Target => self.picked_target(&choice),
                            PickPurpose::Folder => self.picked_folder(&choice),
                            PickPurpose::Gate { approve, note } => self.picked_gate(&choice, approve, &note),
                        };
                    }
                    _ => {}
                }
                Vec::new()
            }
            None => Vec::new(),
        }
    }

    fn submit(&mut self) -> Vec<Effect> {
        let Some(text) = self.composer.submit() else { return Vec::new() };
        self.popup_sync();
        self.handle_input(&text)
    }

    /// 보낸 글 하나 — 명령 · 짧은 답 · 다음 말 · 워크플로 실행.
    pub fn handle_input(&mut self, text: &str) -> Vec<Effect> {
        let s = text.trim();
        if s.is_empty() {
            return Vec::new();
        }
        if let Some((cmd, arg)) = parse_command(s) {
            return self.run_command(cmd, &arg);
        }
        if s.starts_with('/') && !s.starts_with("//") {
            let head_word = s.split_whitespace().next().unwrap_or(s);
            self.say(NoteKind::Warn, &format!("unknown command {head_word} — /help lists them"));
            return Vec::new();
        }
        let s = if s.starts_with("//") { &s[1..] } else { s };
        let low = s.to_lowercase();
        let yes = SHORT_YES.contains(&low.as_str());
        let no = SHORT_NO.contains(&low.as_str());
        if !self.waiting_requests().is_empty() && (yes || no) {
            return self.answer_request(yes, "");
        }
        if !self.pending_gates.is_empty() && (yes || no) {
            return self.answer_gate(yes, "");
        }
        if self.pending_plan.is_some() && self.busy.is_none() && yes {
            return self.approve_plan(Some(s.to_string()));
        }
        if self.busy.is_some() {
            self.say(NoteKind::Warn, "a turn is still running — wait, or press esc to stop it");
            return Vec::new();
        }
        let Some(target) = self.target.clone() else {
            if self.engine == Some(false) {
                self.engine_note();
            } else {
                self.say(NoteKind::Warn, "no agent or workflow yet — pick one with /agents or /workflows");
            }
            return Vec::new();
        };
        match target.kind {
            Kind::Workflow => self.start_workflow(&target, s),
            Kind::Agent => self.start_agent_turn(s, None, "", false),
        }
    }

    fn refill(&mut self, text: &str) {
        let current = self.composer.text();
        let joined = [text, current.as_str()].iter().filter(|t| !t.trim().is_empty()).copied().collect::<Vec<_>>().join("\n\n");
        self.composer.set(&joined);
    }

    // ── 에이전트 대화(엔진 스레드) ─────────────────────────────────────
    fn start_agent_turn(&mut self, text: &str, said: Option<&str>, note: &str, same_thread: bool) -> Vec<Effect> {
        let Some(mut target) = self.target.clone() else { return Vec::new() };
        if same_thread && let Some(found) = self.thread.as_ref().and_then(|th| self.find(Kind::Agent, &th.agent)) {
            target = found;
        }
        let new = !self.thread.as_ref().is_some_and(|th| same_thread || th.agent == target.id);
        let shown = said.unwrap_or(text).to_string();
        if new && target.available == Some(false) {
            let reason =
                if target.reason.is_empty() { "it is not available in the chat engine".to_string() } else { target.reason.clone() };
            self.say(NoteKind::Warn, &format!("{} can't chat right now — {reason}", target.name));
            self.refill(&shown);
            return Vec::new();
        }
        if new && self.engine == Some(false) {
            self.engine_note();
            self.refill(&shown);
            return Vec::new();
        }
        let mut effects = Vec::new();
        if !same_thread && let Some(plan) = self.pending_plan.take() {
            self.settle(plan, "the conversation moved on");
        }
        let (model, effort) = self.new_pick(&target);
        let label = if new {
            [model.clone(), effort.clone()].into_iter().flatten().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" · ")
        } else {
            self.model_label()
        };
        self.push(Body::User { text: shown, note: note.to_string() });
        let live = self.push(Body::Assistant(Assistant {
            name: target.name.clone(),
            model: label,
            glyph: "∇",
            text: String::new(),
            activity: String::new(),
            started: Instant::now(),
            streamed: false,
            done: false,
            ok: false,
            error: String::new(),
            meta: String::new(),
        }));
        let (turn, stop) = self.begin("thinking", live);
        self.turn_target = target.id.clone();
        let body = new.then(|| thread_body(&target, text, self.folder.as_deref(), model.as_deref(), effort.as_deref()));
        let thread_id = if new { None } else { self.thread.as_ref().map(|th| th.id.clone()) };
        let cursor = if new { -1 } else { self.reader.cursor };
        effects.push(Effect::StartAgentTurn { turn, body, thread_id, text: text.to_string(), cursor, stop });
        effects
    }

    /// 새 대화가 엔진에 섰다 — 이 화면의 대화가 그 스레드가 된다(웹 Chat 의 사이드바에도 선다).
    fn thread_started(&mut self, turn: u64, target_id: &str, res: Value) -> Vec<Effect> {
        if self.current_turn(turn).is_none() {
            return Vec::new();
        }
        let Some(thread_id) = res.get("threadId").and_then(Value::as_str) else { return Vec::new() };
        self.thread = Some(Thread {
            id: thread_id.to_string(),
            agent: target_id.to_string(),
            title: py_str_or_empty(get(get(&res, "thread"), "title")),
            model: res.get("model").and_then(Value::as_str).unwrap_or_default().to_string(),
        });
        self.reader = ThreadReader::new(-1);
        self.request_cards.clear();
        if let Some(target) = self.find(Kind::Agent, target_id).or_else(|| self.target.clone()) {
            self.state.remember(&target);
        }
        self.persist_state()
    }

    /// 읽기 한 번 — 그 차례의 답을 갈아 끼우고, 진행 한 줄과 사람을 기다리는 요청 카드를 맞춘다.
    fn turn_view(&mut self, turn: u64, thread_id: &str, run_id: Option<&str>, view: &Value) -> Vec<Effect> {
        if self.thread.as_ref().map(|th| th.id.as_str()) != Some(thread_id) {
            return Vec::new();
        }
        self.reader.apply(get(view, "items"));
        if let Some(model) = get(get(view, "thread"), "model").as_str().filter(|m| !m.is_empty())
            && let Some(thread) = &mut self.thread
        {
            thread.model = model.to_string();
        }
        let answer = self.reader.answer(run_id);
        let activity = self.reader.activity(run_id);
        let thread_model = self.open_model();
        let mut who = String::new();
        if let Some(busy) = self.current_turn(turn).cloned()
            && let Some(Body::Assistant(msg)) = self.entry_mut(busy.live)
        {
            if answer != msg.text {
                msg.streamed |= !answer.is_empty();
                msg.text = answer;
            }
            // 새 대화의 머리는 보낼 때 아는 이름(고른 것 · 엔진이 거는 것)으로 섰다 — 비어 있었으면 엔진이 답한 그 대화의 모델로 채운다
            if msg.model.is_empty() {
                msg.model = thread_model;
            }
            msg.activity = activity;
            who = msg.name.clone();
        }
        self.sync_requests(thread_id, view, &who)
    }

    /// 기다리는 요청 카드를 엔진의 읽기에 맞춘다 — 새 요청은 카드로 세우고(벨), 읽기에서 사라진 요청은 카드를 걷는다.
    fn sync_requests(&mut self, thread_id: &str, view: &Value, who: &str) -> Vec<Effect> {
        let rows = pending_requests(view);
        let live: HashSet<String> = rows.iter().filter_map(|r| r.get("requestId").and_then(Value::as_str).map(str::to_string)).collect();
        let mut effects = Vec::new();
        for row in rows {
            let request_id = row.get("requestId").and_then(Value::as_str).unwrap_or_default().to_string();
            if !self.request_cards.insert(request_id.clone()) {
                continue;
            }
            let card = self.push(Body::Request(RequestCard {
                request: row,
                request_id,
                who: who.to_string(),
                thread_id: thread_id.to_string(),
                status: None,
            }));
            self.pending_requests.push(card);
            effects.push(Effect::Bell);
        }
        for card in self.pending_requests.clone() {
            let Some(Body::Request(request)) = self.entry(card) else { continue };
            if live.contains(&request.request_id) {
                continue;
            }
            let run_id = request.request.get("runId").and_then(Value::as_str).map(str::to_string);
            let ended = run_of(view, run_id.as_deref())
                .and_then(|r| r.get("status").and_then(Value::as_str))
                .is_some_and(|s| RUN_DONE.contains(&s));
            self.pending_requests.retain(|id| *id != card);
            self.settle(card, if ended { "not answered — the turn ended" } else { "answered elsewhere" });
        }
        effects
    }

    fn turn_done(&mut self, turn: u64, thread_id: &str, run_id: Option<&str>, view: &Value, seconds: f64) -> Vec<Effect> {
        let Some(busy) = self.current_turn(turn).cloned() else { return Vec::new() };
        let mut effects = self.turn_view(turn, thread_id, run_id, view);
        let run = run_of(view, run_id).cloned().unwrap_or(Value::Null);
        let status = py_str_or_empty(get(&run, "status"));
        let gave_up = get(view, "gaveUp") == &Value::Bool(true);
        let mut text = self.reader.answer(run_id);
        if text.is_empty() {
            text = py_str_or_empty(get(&run, "finalText"));
        }
        let ok = status == "completed";
        let error = if ok {
            String::new()
        } else if gave_up || RUN_STOPPED.contains(&status.as_str()) {
            "stopped".to_string()
        } else if RUN_FAILED.contains(&status.as_str()) {
            format!("{status} — open the conversation in the Chat tab to see why")
        } else if status.is_empty() {
            "the turn did not finish".to_string()
        } else {
            status.clone()
        };
        let meta_run = if run.as_object().is_some_and(|m| !m.is_empty()) {
            run.clone()
        } else {
            serde_json::json!({"status": if gave_up { "stopped".to_string() } else { status.clone() }})
        };
        let model = Some(self.open_model()).filter(|m| !m.is_empty());
        let meta = run_meta(&meta_run, Some(seconds), model.as_deref());
        if let Some(Body::Assistant(msg)) = self.entry_mut(busy.live) {
            msg.text = text.clone();
            msg.activity.clear();
            msg.done = true;
            msg.ok = ok;
            msg.error = error;
            msg.meta = meta;
        }
        if !text.is_empty() {
            self.last_answer = text;
        }
        // 이 차례의 답은 말풍선에 옮겼다 — 끝난 항목은 다음 차례의 읽기에 필요 없다(긴 대화에서 기억이 차례마다 쌓이지 않게)
        self.reader.prune_done();
        self.has_content = true;
        for card in self.pending_requests.clone() {
            let same_run = matches!(self.entry(card), Some(Body::Request(r)) if r.request.get("runId").and_then(Value::as_str) == run_id && run_id.is_some());
            if same_run {
                self.pending_requests.retain(|id| *id != card);
                self.settle(card, "not answered — the turn ended");
            }
        }
        self.end();
        let platform = self.find(Kind::Agent, &self.turn_target).is_some_and(|t| t.platform);
        if platform && ok {
            effects.push(Effect::LoadPlan { thread_id: thread_id.to_string() });
        }
        effects
    }

    fn turn_failed(&mut self, turn: u64, error: &str) -> Vec<Effect> {
        let Some(busy) = self.current_turn(turn).cloned() else { return Vec::new() };
        if let Some(Body::Assistant(msg)) = self.entry_mut(busy.live) {
            msg.done = true;
            msg.ok = false;
            msg.error = error.to_string();
            msg.activity.clear();
        }
        self.end();
        Vec::new()
    }

    /// 카드 하나를 결말 글로 닫는다(카드가 /clear 로 가려졌어도 상태는 남는다).
    fn settle(&mut self, card: u64, status: &str) {
        match self.entry_mut(card) {
            Some(Body::Request(c)) => c.status = Some(status.to_string()),
            Some(Body::Gate(c)) => c.status = Some(status.to_string()),
            Some(Body::Plan(c)) => c.status = Some(status.to_string()),
            _ => {}
        }
    }

    fn reopen(&mut self, card: u64) {
        match self.entry_mut(card) {
            Some(Body::Request(c)) => c.status = None,
            Some(Body::Gate(c)) => c.status = None,
            Some(Body::Plan(c)) => c.status = None,
            _ => {}
        }
    }

    // ── 엔진 요청(명령 · 파일 · 권한 승인) ─────────────────────────────
    fn answer_request(&mut self, approve: bool, note: &str) -> Vec<Effect> {
        let Some(card) = self.waiting_requests().first().copied() else {
            self.say(NoteKind::Warn, "nothing is waiting for an answer here");
            return Vec::new();
        };
        self.pending_requests.retain(|id| *id != card);
        self.settle(card, if approve { "approving …" } else { "declining …" });
        let Some(Body::Request(request)) = self.entry(card) else { return Vec::new() };
        vec![Effect::AnswerRequest {
            card,
            thread_id: request.thread_id.clone(),
            request_id: request.request_id.clone(),
            approve,
            note: note.to_string(),
        }]
    }

    fn request_answered(&mut self, card: u64, approve: bool, note: &str, result: Answer) -> Vec<Effect> {
        match result {
            Answer::Done { noted } => {
                let word = if approve { "approved" } else { "declined" };
                let mut status = word.to_string();
                if noted {
                    status.push_str(&format!(" — {}", note.trim()));
                }
                if !note.trim().is_empty() && !approve && !noted {
                    status.push_str(" — this request takes no note; tell the agent in your next message");
                }
                self.settle(card, &status);
            }
            Answer::Gone => self.settle(card, "answered elsewhere"),
            Answer::Failed(error) => {
                if self.entry(card).is_some() && !self.pending_requests.contains(&card) {
                    self.reopen(card);
                    self.pending_requests.insert(0, card);
                }
                self.say(NoteKind::Err, &format!("✗ could not answer the request — {error}"));
            }
        }
        Vec::new()
    }

    // ── 계획 승인(Del, D652) ──────────────────────────────────────────
    fn show_plan(&mut self, thread_id: &str, row: Value) -> Vec<Effect> {
        if self.thread.as_ref().map(|th| th.id.as_str()) != Some(thread_id) {
            return Vec::new();
        }
        if let Some(current) = self.pending_plan {
            let same = matches!(self.entry(current), Some(Body::Plan(p)) if p.row.get("planHash") == row.get("planHash"));
            if same {
                return Vec::new();
            }
            self.settle(current, "replaced by a newer plan");
            self.pending_plan = None;
        }
        let approvable = row.get("approved") != Some(&Value::Bool(true)) && !truthy(get(&row, "approved"));
        let card = self.push(Body::Plan(PlanCard { row, approvable, status: None }));
        if approvable {
            self.pending_plan = Some(card);
        }
        Vec::new()
    }

    fn plan_request(&self, card: u64, approve: bool, said: Option<String>) -> Option<Effect> {
        let Some(Body::Plan(plan)) = self.entry(card) else { return None };
        Some(Effect::DecidePlan {
            card,
            approve,
            said,
            thread_id: py_str_or_empty(get(&plan.row, "threadId")),
            revision: get(&plan.row, "revision").as_i64().unwrap_or(0),
            plan_hash: py_str_or_empty(get(&plan.row, "planHash")),
        })
    }

    fn approve_plan(&mut self, said: Option<String>) -> Vec<Effect> {
        let Some(card) = self.pending_plan else {
            self.say(NoteKind::Warn, "there is no plan waiting — ask Del to design something first");
            return Vec::new();
        };
        if self.busy.is_some() {
            self.say(NoteKind::Warn, "wait for the running turn to finish");
            return Vec::new();
        }
        self.pending_plan = None;
        self.settle(card, "approving …");
        self.plan_request(card, true, said).into_iter().collect()
    }

    fn reject_plan(&mut self) -> Vec<Effect> {
        let Some(card) = self.pending_plan.take() else {
            self.say(NoteKind::Warn, "nothing is waiting for an answer");
            return Vec::new();
        };
        self.settle(card, "sending it back …");
        self.plan_request(card, false, None).into_iter().collect()
    }

    fn plan_decided(&mut self, card: u64, approve: bool, said: Option<String>, result: Result<(), String>) -> Vec<Effect> {
        let thread_id = match self.entry(card) {
            Some(Body::Plan(plan)) => py_str_or_empty(get(&plan.row, "threadId")),
            _ => String::new(),
        };
        match result {
            Ok(()) if approve => {
                self.settle(card, "approved — building it now");
                if self.thread.as_ref().map(|th| th.id.as_str()) != Some(thread_id.as_str()) {
                    self.say(NoteKind::Info, "the plan is approved — open its conversation in the Chat tab and ask Del to build it");
                    return Vec::new();
                }
                if self.busy.is_some() {
                    self.say(NoteKind::Info, "the plan is approved — tell Del to build it when the running turn ends");
                    return Vec::new();
                }
                self.start_agent_turn(BUILD_REQUEST, said.as_deref(), "approved the plan above — building it now", true)
            }
            Ok(()) => {
                self.settle(card, "not built — reply to change the plan");
                Vec::new()
            }
            Err(error) => {
                if self.pending_plan.is_none() && self.entry(card).is_some() {
                    self.reopen(card);
                    self.pending_plan = Some(card);
                }
                let verb = if approve { "approve" } else { "send back" };
                self.say(NoteKind::Err, &format!("✗ could not {verb} the plan — {error}"));
                if self.thread.as_ref().map(|th| th.id.as_str()) == Some(thread_id.as_str()) {
                    return vec![Effect::LoadPlan { thread_id }];
                }
                Vec::new()
            }
        }
    }

    // ── 워크플로(팀 run — 엔진 없이) ──────────────────────────────
    fn start_workflow(&mut self, team: &Target, text: &str) -> Vec<Effect> {
        if self.online != Some(true) {
            self.note(
                NoteKind::Warn,
                vec![
                    ("the server is offline — run it here with  ".into(), Ink::Muted),
                    (format!("nabla run {} \"{text}\"", team.id), Ink::TextBold),
                ],
            );
            return Vec::new();
        }
        if team.workspace_policy.as_deref() == Some("required") && self.folder.is_none() {
            self.say(NoteKind::Warn, &format!("{} works in a git repo — pick one with /folder first", team.name));
            return Vec::new();
        }
        self.push(Body::User { text: text.to_string(), note: String::new() });
        let card = self.push(Body::Run(RunCard {
            name: team.name.clone(),
            detail: team.detail.clone(),
            rows: Vec::new(),
            output: String::new(),
            started: Instant::now(),
            done: false,
            ok: false,
            meta: String::new(),
            dropped: Vec::new(),
        }));
        let (turn, stop) = self.begin("running", card);
        let workspace = if team.workspace_policy.as_deref() == Some("none") { None } else { self.folder.clone() };
        vec![Effect::StartWorkflow { turn, team: team.id.clone(), query: text.to_string(), workspace, stop }]
    }

    fn run_card(&mut self, id: u64) -> Option<&mut RunCard> {
        match self.entry_mut(id) {
            Some(Body::Run(card)) => Some(card),
            _ => None,
        }
    }

    fn workflow_event(&mut self, turn: u64, run_id: &str, e: Value) -> Vec<Effect> {
        let Some(busy) = self.current_turn(turn).cloned() else { return Vec::new() };
        let kind = e.get("event").and_then(Value::as_str).unwrap_or_default().to_string();
        let mut effects = Vec::new();
        if kind == "approval_required" {
            let node = py_str_or_empty(get(&e, "node"));
            let ask_id = ask_of(&e);
            // 같은 run 의 같은 노드가 다시 물었다(거절 되돌리기 뒤의 재질문) — 옛 질문은 지났으니 그 카드는 기다리든 답이 가는 중이든 걷는다.
            // 가는 중이던 답이 늦게 돌아와도 카드가 없어 아무것도 바꾸지 않는다
            let stale: Vec<(u64, Option<String>)> = self
                .log
                .iter()
                .filter_map(|entry| match &entry.body {
                    Body::Gate(g) if g.node == node && g.run_id == run_id => Some((entry.id, g.ask_id.clone())),
                    _ => None,
                })
                .collect();
            for (card, old_ask) in stale {
                self.pending_gates.retain(|id| *id != card);
                self.gate_update(busy.live, &node, old_ask.as_deref(), "·", &format!("{node} asked again"), Tone::Dim);
                self.remove(card);
            }
            let gate = self.push(Body::Gate(GateCard {
                event: e.clone(),
                run_id: run_id.to_string(),
                node,
                ask_id,
                run_card: busy.live,
                status: None,
            }));
            self.pending_gates.push(gate);
            effects.push(Effect::Bell);
        } else if (kind == "node_end" || kind == "node_state") && !self.pending_gates.is_empty() {
            let node = py_str_or_empty(get(&e, "node"));
            let state = get(&e, "state").as_str().unwrap_or_default();
            if kind == "node_end" || ["running", "done", "failed", "stopped", "skipped"].contains(&state) {
                for gate in self.pending_gates.clone() {
                    let Some(Body::Gate(g)) = self.entry(gate) else { continue };
                    if g.node != node || g.run_id != run_id {
                        continue;
                    }
                    let ask = g.ask_id.clone();
                    self.pending_gates.retain(|id| *id != gate);
                    self.gate_update(busy.live, &node, ask.as_deref(), "·", &format!("{node} answered elsewhere"), Tone::Dim);
                    self.remove(gate);
                }
            }
        }
        if let Some(card) = self.run_card(busy.live) {
            add_event(card, &e);
        }
        effects
    }

    fn remove(&mut self, id: u64) {
        self.log.retain(|e| e.id != id);
    }

    /// 기다리던 게이트 줄(⚠ … is waiting for you)을 결말로 바꾼다 — 게이트 카드는 답이 서면 사라지므로 이 줄이 기록으로 남는다. 줄은 노드와
    /// 그 질문의 `ask_id` 로 찾는다(같은 노드의 새 질문 줄을 옛 질문의 결말로 덮지 않게).
    fn gate_update(&mut self, card: u64, node: &str, ask_id: Option<&str>, glyph: &'static str, text: &str, tone: Tone) {
        let Some(run) = self.run_card(card) else { return };
        let mine = |gate: &GateRef| gate.node == node && gate.ask_id.as_deref() == ask_id;
        if let Some(RunRow::Line { glyph: g, text: t, tone: tn, waiting, .. }) =
            run.rows.iter_mut().rev().find(|r| matches!(r, RunRow::Line { gate: Some(gate), waiting: true, .. } if mine(gate)))
        {
            *g = glyph;
            *t = text.to_string();
            *tn = tone;
            *waiting = false;
        }
    }

    fn workflow_done(&mut self, turn: u64, run: &Value) -> Vec<Effect> {
        let Some(busy) = self.current_turn(turn).cloned() else { return Vec::new() };
        let out = py_str_or_empty(get(run, "final_output"));
        let status = py_str_or_empty(get(run, "status"));
        let ok = status == "completed" || status == "done";
        let mut meta = team_meta(run);
        if !ok && truthy(get(run, "error")) {
            meta.push_str(&format!(" — {}", head(&squash(&py_str(get(run, "error"))), 160)));
        }
        let web = self.web.clone();
        if let Some(card) = self.run_card(busy.live) {
            card.output = out.clone();
            reconcile(card, get(run, "node_executions"));
            finish(card, &format!("{meta} · {web}"), ok);
        }
        for gate in std::mem::take(&mut self.pending_gates) {
            let (node, ask) = match self.entry(gate) {
                Some(Body::Gate(g)) => (g.node.clone(), g.ask_id.clone()),
                _ => continue,
            };
            self.gate_update(busy.live, &node, ask.as_deref(), "⚠", &format!("{node} was not answered"), Tone::Warn);
            self.remove(gate);
        }
        if !out.is_empty() {
            self.last_answer = out;
        }
        self.has_content = true;
        self.end();
        Vec::new()
    }

    fn workflow_failed(&mut self, turn: u64, error: &str) -> Vec<Effect> {
        let Some(busy) = self.current_turn(turn).cloned() else { return Vec::new() };
        if let Some(card) = self.run_card(busy.live) {
            finish(card, &format!("✗ {error}"), false);
        }
        self.end();
        Vec::new()
    }

    // ── 게이트(D109 · D121 · D575) ───────────────────────────────────────────
    /// `y` · `/approve` 의 답 — 기다리는 게이트가 하나면 그것에, 여럿이면 어느 것인지 고르게 한다(짐작해서 답하지 않는다).
    fn answer_gate(&mut self, approve: bool, note: &str) -> Vec<Effect> {
        match self.pending_gates.as_slice() {
            [] => {
                self.say(NoteKind::Warn, "nothing is waiting for an answer");
                Vec::new()
            }
            [gate] => self.answer_gate_card(*gate, approve, note),
            gates => {
                let items = gates
                    .iter()
                    .filter_map(|id| match self.entry(*id) {
                        Some(Body::Gate(g)) => Some(PickItem {
                            id: id.to_string(),
                            glyph: "⚠".into(),
                            name: g.node.clone(),
                            detail: head(&squash(&py_str_or_empty(get(&g.event, "prompt"))), 90).to_string(),
                            tail: format!("run {}", head(&g.run_id, 8)),
                            tail_ink: Ink::Dim,
                            search: format!("{} {}", g.node, g.run_id),
                            disabled: false,
                        }),
                        _ => None,
                    })
                    .collect();
                let verb = if approve { "Approve" } else { "Reject" };
                let title = format!("{verb} which gate?");
                let hint = format!("{} gates are waiting — pick the one to {}", gates.len(), verb.to_lowercase());
                self.modal =
                    Some(Modal::Picker(Picker::new(&title, &hint, items, None, PickPurpose::Gate { approve, note: note.to_string() })));
                Vec::new()
            }
        }
    }

    fn picked_gate(&mut self, choice: &str, approve: bool, note: &str) -> Vec<Effect> {
        match choice.parse::<u64>() {
            Ok(gate) if self.pending_gates.contains(&gate) => self.answer_gate_card(gate, approve, note),
            _ => {
                self.say(NoteKind::Warn, "that gate is no longer waiting");
                Vec::new()
            }
        }
    }

    fn answer_gate_card(&mut self, gate: u64, approve: bool, note: &str) -> Vec<Effect> {
        let Some(Body::Gate(card)) = self.entry(gate).cloned() else { return Vec::new() };
        self.pending_gates.retain(|id| *id != gate);
        let verb = if approve { "approving" } else { "rejecting" };
        let tail = if note.is_empty() { String::new() } else { format!(" — {note}") };
        self.settle(gate, &format!("{verb}{tail} …"));
        vec![Effect::AnswerGate { card: gate, run_id: card.run_id, node: card.node, ask_id: card.ask_id, approve, note: note.to_string() }]
    }

    /// 게이트 답의 결과 — 그 카드가 아직 있고 같은 질문(`ask_id`)일 때만 반영한다. 재질문으로 걷힌 카드의 늦은 답은 아무것도 바꾸지 않는다.
    fn gate_answered(&mut self, card: u64, ask_id: Option<&str>, approve: bool, note: &str, result: Answer) -> Vec<Effect> {
        let Some(Body::Gate(gate)) = self.entry(card).cloned() else { return Vec::new() };
        if gate.ask_id.as_deref() != ask_id {
            return Vec::new();
        }
        match result {
            Answer::Done { .. } => {
                let word = if approve { "approved" } else { "rejected" };
                let tail = if note.is_empty() { String::new() } else { format!(" — {note}") };
                let (glyph, tone) = if approve { ("✓", Tone::Ok) } else { ("✗", Tone::Err) };
                self.gate_update(gate.run_card, &gate.node, ask_id, glyph, &format!("{} {word}{tail}", gate.node), tone);
                self.remove(card);
            }
            // 그 질문은 이미 답을 받았거나 지났다(다른 곳의 답 · 재질문 · 끝난 run) — 다시 열지 않고 걷는다
            Answer::Gone => {
                self.pending_gates.retain(|id| *id != card);
                self.gate_update(
                    gate.run_card,
                    &gate.node,
                    ask_id,
                    "·",
                    &format!("{} was answered elsewhere or is no longer waiting", gate.node),
                    Tone::Dim,
                );
                self.remove(card);
            }
            Answer::Failed(error) => {
                if !self.pending_gates.contains(&card) {
                    self.reopen(card);
                    self.pending_gates.insert(0, card);
                }
                self.say(NoteKind::Err, &format!("✗ could not answer {} — {error}", gate.node));
            }
        }
        Vec::new()
    }

    // ── 명령 ──────────────────────────────────────────────────────────
    pub fn run_command(&mut self, cmd: Cmd, arg: &str) -> Vec<Effect> {
        match cmd {
            Cmd::Help => {
                self.modal = Some(Modal::Help { scroll: 0 });
                Vec::new()
            }
            Cmd::Exit => {
                self.quit = true;
                Vec::new()
            }
            Cmd::New => {
                if self.busy.is_some() {
                    self.say(NoteKind::Warn, "stop the running turn first (esc)");
                    return Vec::new();
                }
                self.reset_conversation();
                self.log.clear();
                self.scroll = 0;
                Vec::new()
            }
            Cmd::Clear => {
                let busy_live = self.busy.as_ref().map(|b| b.live);
                let keep: HashSet<u64> =
                    self.pending_gates.iter().chain(&self.pending_requests).chain(&self.pending_plan).chain(&busy_live).copied().collect();
                for entry in &mut self.log {
                    if !keep.contains(&entry.id) {
                        entry.hidden = true;
                    }
                }
                self.scroll = 0;
                if self.has_content {
                    self.say(NoteKind::Info, "cleared — the conversation continues (/new starts over)");
                }
                Vec::new()
            }
            Cmd::Stop => {
                match &self.busy {
                    None => self.say(NoteKind::Info, "nothing is running"),
                    Some(busy) => busy.stop.request(),
                }
                Vec::new()
            }
            Cmd::Approve => {
                if !self.waiting_requests().is_empty() {
                    self.answer_request(true, arg)
                } else if !self.pending_gates.is_empty() {
                    self.answer_gate(true, arg)
                } else if self.pending_plan.is_some() {
                    self.approve_plan((!arg.is_empty()).then(|| arg.to_string()))
                } else {
                    self.say(NoteKind::Warn, "nothing is waiting for approval");
                    Vec::new()
                }
            }
            Cmd::Reject => {
                if !self.waiting_requests().is_empty() {
                    self.answer_request(false, arg)
                } else if !self.pending_gates.is_empty() {
                    self.answer_gate(false, arg)
                } else if self.pending_plan.is_some() {
                    self.reject_plan()
                } else {
                    self.say(NoteKind::Warn, "nothing is waiting for an answer");
                    Vec::new()
                }
            }
            Cmd::Web => {
                let url = self.web.clone();
                self.note(NoteKind::Info, vec![("web  ".into(), Ink::Dim), (url.clone(), Ink::AccentBold)]);
                vec![Effect::OpenUrl(url)]
            }
            Cmd::Status => {
                self.show_status();
                Vec::new()
            }
            Cmd::Agents => vec![Effect::ListAgents],
            Cmd::Workflows => vec![Effect::ListWorkflows],
            Cmd::Folder => {
                if arg.is_empty() {
                    vec![Effect::ListFolders]
                } else {
                    vec![Effect::CheckFolder { path: arg.to_string() }]
                }
            }
        }
    }

    fn show_status(&mut self) {
        let t = self.target.clone();
        let mut model = self.model_label();
        match &t {
            Some(t) if t.kind == Kind::Agent && t.locked() => {
                if model.is_empty() {
                    model = "the chat engine's choice".into();
                }
                if !t.platform {
                    model.push_str(" (set for the agent)");
                }
            }
            Some(t) if t.kind == Kind::Agent => {
                if model.is_empty() {
                    model = "the chat engine's default".into();
                }
            }
            _ => {
                if model.is_empty() {
                    model = "none".into();
                }
            }
        }
        let engine = match self.engine {
            None => "unknown".to_string(),
            Some(true) => "ready".to_string(),
            Some(false) => self.engine_problem.as_ref().map(|p| p.0.clone()).unwrap_or_else(|| "not ready".into()),
        };
        let chat = match &self.thread {
            Some(th) => {
                format!("{} · {} (in the Chat tab too)", if th.title.is_empty() { "conversation" } else { &th.title }, head(&th.id, 8))
            }
            None => "new (starts with your next message)".to_string(),
        };
        let rows = [
            ("server", format!("{}  {}", self.api_base, if self.online == Some(true) { "online" } else { "offline" })),
            ("engine", engine),
            ("target", t.as_ref().map_or("none".to_string(), |t| format!("{} {} ({} · {})", t.glyph(), t.name, t.kind.as_str(), t.id))),
            ("model", model),
            ("access", "research — asks before it runs a command or edits a file (default)".to_string()),
            ("folder", self.folder.clone().unwrap_or_else(|| "none — agents work in the chat engine's scratch folder".into())),
            ("chat", chat),
            ("version", format!("v{}", self.version)),
        ];
        let mut parts: Spans = Vec::new();
        for (i, (k, v)) in rows.into_iter().enumerate() {
            if i > 0 {
                parts.push(("\n".into(), Ink::Text));
            }
            parts.push((format!("{k:9}"), Ink::Dim));
            parts.push((v, Ink::Text));
        }
        self.note(NoteKind::Info, parts);
    }

    fn show_agents(&mut self, online: bool, engine: Option<bool>, problem: Option<(String, String)>, agents: Vec<Target>) -> Vec<Effect> {
        self.online = Some(online);
        self.engine = engine;
        self.engine_problem = problem;
        self.agents = agents;
        self.target = match self.target.take() {
            None => default_target(&Value::Null, &self.state, &self.agents, &self.workflows),
            Some(t) if t.kind == Kind::Agent => Some(self.find(Kind::Agent, &t.id).unwrap_or(t)),
            other => other,
        };
        if self.agents.is_empty() {
            if !online {
                self.say(NoteKind::Err, &format!("✗ Nabla server is not reachable at {}", self.api_base));
            } else if engine == Some(false) {
                self.engine_note();
            } else {
                self.say(NoteKind::Warn, "no agents can chat in the chat engine yet — turn one on for Chat in Agent Hub");
            }
            return Vec::new();
        }
        let items = self
            .agents
            .iter()
            .map(|t| {
                let (tail, ink) = if t.available == Some(false) {
                    (if t.reason.is_empty() { "not available".to_string() } else { t.reason.clone() }, Ink::Err)
                } else if t.platform {
                    ("design assistant".to_string(), Ink::Accent)
                } else {
                    ("ready".to_string(), Ink::Ok)
                };
                PickItem {
                    id: format!("agent:{}", t.id),
                    glyph: t.glyph().into(),
                    name: t.name.clone(),
                    detail: if t.platform { String::new() } else { t.detail.clone() },
                    tail,
                    tail_ink: ink,
                    search: format!("{} {} {}", t.name, t.id, t.detail),
                    disabled: t.available == Some(false),
                }
            })
            .collect();
        let current = self.target.as_ref().filter(|t| t.kind == Kind::Agent).map(|t| format!("agent:{}", t.id));
        self.modal = Some(Modal::Picker(Picker::new(
            "Agents",
            "agents in the chat engine — Del designs agents and teams",
            items,
            current,
            PickPurpose::Target,
        )));
        Vec::new()
    }

    fn show_workflows(&mut self, workflows: Vec<Target>) -> Vec<Effect> {
        self.workflows = workflows;
        if self.workflows.is_empty() {
            self.say(NoteKind::Warn, "no teams yet — design one with Del (/agents → Del) or in the web app");
            return Vec::new();
        }
        let items = self
            .workflows
            .iter()
            .map(|t| PickItem {
                id: format!("workflow:{}", t.id),
                glyph: t.glyph().into(),
                name: t.name.clone(),
                detail: t.detail.clone(),
                tail: t.id.clone(),
                tail_ink: Ink::Dim,
                search: format!("{} {}", t.name, t.id),
                disabled: false,
            })
            .collect();
        let current = self.target.as_ref().filter(|t| t.kind == Kind::Workflow).map(|t| format!("workflow:{}", t.id));
        self.modal = Some(Modal::Picker(Picker::new(
            "Workflows",
            "teams from Agent Teams — after choosing, every prompt runs the team",
            items,
            current,
            PickPurpose::Target,
        )));
        Vec::new()
    }

    fn picked_target(&mut self, choice: &str) -> Vec<Effect> {
        let Some((kind, id)) = choice.split_once(':') else { return Vec::new() };
        let Some(kind) = Kind::parse(kind) else { return Vec::new() };
        let Some(t) = self.find(kind, id) else { return Vec::new() };
        let changed = self.target.as_ref().is_none_or(|cur| (cur.kind, cur.id.as_str()) != (t.kind, t.id.as_str()));
        self.target = Some(t.clone());
        if changed && let Some(plan) = self.pending_plan.take() {
            self.settle(plan, "the conversation moved to another target");
        }
        let ahead = kind == Kind::Agent && self.thread.as_ref().is_some_and(|th| th.agent != t.id);
        self.state.remember(&t);
        let effects = self.persist_state();
        if kind == Kind::Workflow {
            self.note(
                NoteKind::Info,
                vec![
                    ("now running  ".into(), Ink::Dim),
                    ("⧉ ".into(), Ink::Accent),
                    (t.name.clone(), Ink::White),
                    (format!("  {} — every prompt runs this team · /agents to go back to a chat", t.detail), Ink::Muted),
                ],
            );
        } else {
            let mut parts = vec![("now talking to  ".to_string(), Ink::Dim), ("∇ ".to_string(), Ink::Accent), (t.name.clone(), Ink::White)];
            if ahead {
                parts.push(("  — your next message starts a new conversation".into(), Ink::Muted));
            }
            self.note(NoteKind::Info, parts);
        }
        effects
    }

    // ── 작업 폴더 ────────────────────────────────────────────────────
    fn show_folders(&mut self, choices: Vec<String>) -> Vec<Effect> {
        let mut items = vec![PickItem {
            id: FOLDER_NONE.into(),
            glyph: String::new(),
            name: "No folder".into(),
            detail: "agents work in the chat engine's scratch folder".into(),
            tail: String::new(),
            tail_ink: Ink::Dim,
            search: "no folder scratch".into(),
            disabled: false,
        }];
        let folder_item = |path: &str, tail: &str| PickItem {
            id: path.to_string(),
            glyph: "⌂".into(),
            name: path.to_string(),
            detail: String::new(),
            tail: tail.to_string(),
            tail_ink: Ink::Dim,
            search: path.to_string(),
            disabled: false,
        };
        if let Some(folder) = &self.folder {
            items.push(folder_item(folder, "current"));
        }
        items.extend(choices.iter().filter(|p| Some(*p) != self.folder.as_ref()).map(|p| folder_item(p, "")));
        let selected = Some(self.folder.clone().unwrap_or_else(|| FOLDER_NONE.into()));
        self.modal =
            Some(Modal::Picker(Picker::new("Working folder", "a git repo — or type /folder <path>", items, selected, PickPurpose::Folder)));
        Vec::new()
    }

    fn picked_folder(&mut self, choice: &str) -> Vec<Effect> {
        if choice == FOLDER_NONE {
            return self.set_folder(None);
        }
        vec![Effect::CheckFolder { path: choice.to_string() }]
    }

    fn set_folder(&mut self, path: Option<String>) -> Vec<Effect> {
        self.folder = path.clone();
        let effects = self.persist_state();
        let tail = if self.thread.is_some() { " — for your next conversation (this one keeps its folder)" } else { "" };
        self.note(
            NoteKind::Info,
            vec![("folder  ".into(), Ink::Dim), (path.unwrap_or_else(|| "none — scratch".into()), Ink::TextBold), (tail.into(), Ink::Dim)],
        );
        effects
    }

    /// 첫 화면의 한 줄 — 누구와 말하는가(또는 어느 팀이 도는가).
    pub fn target_line(&self) -> Spans {
        let Some(t) = &self.target else {
            let empty = if self.online.is_none() {
                "connecting…"
            } else if self.engine == Some(false) {
                "chat engine off — /workflows runs teams"
            } else {
                "pick an agent with /agents or a team with /workflows"
            };
            return spans(&[(empty, Ink::Dim)]);
        };
        let verb = if t.kind == Kind::Workflow { "running" } else { "talking to" };
        let mut line = vec![(format!("{verb}  "), Ink::Dim), (format!("{} ", t.glyph()), Ink::Accent), (t.name.clone(), Ink::White)];
        let tail = if t.kind == Kind::Workflow { t.detail.clone() } else { self.model_label() };
        if !tail.is_empty() {
            line.push((format!("  {tail}"), Ink::Muted));
        }
        if t.kind == Kind::Agent && t.available == Some(false) {
            let reason = if t.reason.is_empty() { "not available in chat".to_string() } else { t.reason.clone() };
            line.push((format!("  — {reason}"), Ink::Warn));
        }
        line
    }
}

fn py_str_or_empty(value: &Value) -> String {
    if value.is_null() { String::new() } else { py_str(value) }
}

fn open_row(card: &mut RunCard, node: &str) -> Option<usize> {
    card.rows.iter().rposition(|r| matches!(r, RunRow::Node { node: n, open: true, .. } if n == node))
}

fn close_row(row: &mut RunRow, e: &Value) {
    let RunRow::Node { open, glyph, tone, who, tail, skipped, .. } = row else { return };
    *open = false;
    if e.get("event").and_then(Value::as_str) == Some("node_skipped") {
        *glyph = "·";
        *tone = Tone::Dim;
        *tail = "skipped".into();
        *skipped = true;
        return;
    }
    let ok = e.get("status").and_then(Value::as_str) == Some("ok");
    *glyph = if ok { "✓" } else { "✗" };
    *tone = if ok { Tone::Ok } else { Tone::Err };
    let label = get(e, "model_label");
    let model = get(e, "model");
    if truthy(label) {
        *who = py_str(label);
    } else if who.is_empty() && truthy(model) {
        *who = py_str(model);
    }
    *tail = node_end_tail(e);
}

/// 실행 이벤트 하나를 흐름에 반영한다 — 노드의 시작 · 끝은 같은 줄을 고치고, 나머지는 `event_line` 한 줄을 붙인다.
pub fn add_event(card: &mut RunCard, e: &Value) {
    let kind = e.get("event").and_then(Value::as_str).unwrap_or_default();
    let node = py_str_or_empty(get(e, "node"));
    let iter = get(e, "iteration").as_i64().filter(|i| *i > 1);
    match kind {
        "node_start" if !node.is_empty() => {
            let label = get(e, "model_label");
            let who = if truthy(label) { py_str(label) } else { py_str_or_empty(get(e, "model")) };
            card.rows.push(RunRow::Node {
                node,
                iter,
                who,
                open: true,
                t0: Instant::now(),
                glyph: "▸",
                tone: Tone::Accent,
                tail: String::new(),
                skipped: false,
            });
        }
        "node_end" | "node_skipped" if !node.is_empty() => {
            let index = match open_row(card, &node) {
                Some(i) => i,
                None => {
                    card.rows.push(RunRow::Node {
                        node: node.clone(),
                        iter,
                        who: String::new(),
                        open: true,
                        t0: Instant::now(),
                        glyph: "▸",
                        tone: Tone::Accent,
                        tail: String::new(),
                        skipped: false,
                    });
                    card.rows.len() - 1
                }
            };
            close_row(&mut card.rows[index], e);
        }
        _ => {
            if let Some((glyph, text, tone)) = event_line(e) {
                let gate = (kind == "approval_required" && !node.is_empty()).then(|| GateRef { node: node.clone(), ask_id: ask_of(e) });
                card.rows.push(RunRow::Line { glyph, text, tone, gate, waiting: true });
            }
        }
    }
    trim_rows(card);
}

/// 게이트 질문의 id(`approval_required` 의 `ask_id`, D575) — 없거나 비었으면 None.
fn ask_of(e: &Value) -> Option<String> {
    get(e, "ask_id").as_str().filter(|id| !id.is_empty()).map(str::to_string)
}

/// 흐름 줄이 `RUN_ROWS_MAX` 를 넘으면 가장 오래된 닫힌 줄부터 버린다 — 열린 노드 줄(끝 이벤트가 찾는다)과 답을 기다리는 게이트 줄은 남긴다.
/// 버린 실행 줄은 노드마다 센다(`RunCard::dropped`) — 건너뛴 노드의 줄은 `node_executions` 에 짝이 없어 세지 않는다.
fn trim_rows(card: &mut RunCard) {
    let mut excess = card.rows.len().saturating_sub(RUN_ROWS_MAX);
    if excess == 0 {
        return;
    }
    let mut dropped: Vec<String> = Vec::new();
    card.rows.retain(|row| {
        let keep = matches!(row, RunRow::Node { open: true, .. } | RunRow::Line { gate: Some(_), waiting: true, .. });
        if excess > 0 && !keep {
            excess -= 1;
            if let RunRow::Node { node, skipped: false, .. } = row {
                dropped.push(node.clone());
            }
            false
        } else {
            true
        }
    });
    for node in dropped {
        match card.dropped.iter_mut().find(|(n, _)| *n == node) {
            Some((_, count)) => *count += 1,
            None => card.dropped.push((node, 1)),
        }
    }
}

/// 끝난 run.json 의 `node_executions` 로 흐름을 맞춘다 — 마지막 폴링 뒤에 난 노드 끝은 run.json 에만 있다.
pub fn reconcile(card: &mut RunCard, executions: &Value) {
    let mut seen: Vec<(String, usize)> = Vec::new();
    for ex in executions.as_array().into_iter().flatten() {
        let node = py_str_or_empty(get(ex, "node"));
        if node.is_empty() {
            continue;
        }
        let k = match seen.iter_mut().find(|(n, _)| *n == node) {
            Some((_, count)) => {
                *count += 1;
                *count - 1
            }
            None => {
                seen.push((node.clone(), 1));
                0
            }
        };
        // 상한으로 버린 그 노드의 줄(언제나 닫힌 앞의 줄)은 이미 끝을 받았다 — 다시 세우지 않고 남은 줄 가운데 그만큼 앞으로 당겨 맞춘다
        let skipped = card.dropped.iter().find(|(n, _)| *n == node).map_or(0, |(_, count)| *count);
        let Some(k) = k.checked_sub(skipped) else { continue };
        let rows: Vec<usize> = card
            .rows
            .iter()
            .enumerate()
            .filter(|(_, r)| matches!(r, RunRow::Node { node: n, skipped: false, .. } if *n == node))
            .map(|(i, _)| i)
            .collect();
        let index = match rows.get(k) {
            Some(i) => *i,
            None => {
                card.rows.push(RunRow::Node {
                    node: node.clone(),
                    iter: None,
                    who: String::new(),
                    open: true,
                    t0: Instant::now(),
                    glyph: "▸",
                    tone: Tone::Accent,
                    tail: String::new(),
                    skipped: false,
                });
                card.rows.len() - 1
            }
        };
        if matches!(card.rows[index], RunRow::Node { open: true, .. }) {
            close_row(&mut card.rows[index], &execution_end(ex));
        }
    }
    trim_rows(card);
}

/// 끝 — 열린 줄(멈춤 · 서버 사라짐)은 멈춘 채로 닫는다.
pub fn finish(card: &mut RunCard, meta: &str, ok: bool) {
    card.done = true;
    card.ok = ok;
    card.meta = meta.to_string();
    for row in &mut card.rows {
        if let RunRow::Node { open, glyph, tone, tail, .. } = row
            && *open
        {
            *open = false;
            *glyph = "■";
            *tone = Tone::Dim;
            *tail = "stopped".into();
        }
    }
}

#[cfg(test)]
#[path = "app_tests.rs"]
mod tests;
