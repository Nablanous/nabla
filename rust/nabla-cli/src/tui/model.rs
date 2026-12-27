//! 채팅 TUI 의 순수한 부분 — 대상(엔진이 돌리는 에이전트 · 워크플로), 엔진 스레드의 읽기, Del 의 계획 카드 글, 팀 이벤트 한 줄,
//! 기억(`config/cli.json`). 화면과 떨어져 있어 그대로 잰다. 파이썬 `backend/tui/model.py` 와 같은 판정 · 같은 글이다.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value, json};

use crate::pystr::{get, head, py_str, squash, truthy};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Agent,
    Workflow,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Agent => "agent",
            Kind::Workflow => "workflow",
        }
    }

    pub fn parse(text: &str) -> Option<Kind> {
        match text {
            "agent" => Some(Kind::Agent),
            "workflow" => Some(Kind::Workflow),
            _ => None,
        }
    }
}

/// 엔진 대상의 종류(`GET /api/engine/targets` 의 `kind`) — 설계 어시스턴트 · 특화 에이전트 · 팀(리더의 줄)는 엔진이 모델 · 강도를 묶는다.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Assistant,
    Specialized,
    Team,
    Basic,
}

/// 대화 상대 — 엔진이 돌리는 에이전트 하나(설계 어시스턴트 포함) 또는 워크플로(Agent Teams 의 팀).
#[derive(Clone, Debug, PartialEq)]
pub struct Target {
    pub kind: Kind,
    pub id: String,
    pub name: String,
    pub platform: bool,
    pub detail: String,
    /// None = 아직 모름 · Some(false) 면 `reason` 이 까닭이다
    pub available: Option<bool>,
    pub reason: String,
    /// 팀 policy.workspace — required 면 /folder 가 먼저다
    pub workspace_policy: Option<String>,
    pub role: Role,
    pub bound_model: Option<String>,
    /// 묶인 모델의 사람이 읽는 이름(이 PC 의 모델 · Del). 없으면 id 를 보인다.
    pub bound_label: Option<String>,
    pub bound_effort: Option<String>,
}

impl Target {
    pub fn new(kind: Kind, id: &str, name: &str) -> Target {
        Target {
            kind,
            id: id.to_string(),
            name: name.to_string(),
            platform: false,
            detail: String::new(),
            available: None,
            reason: String::new(),
            workspace_policy: None,
            role: Role::Basic,
            bound_model: None,
            bound_label: None,
            bound_effort: None,
        }
    }

    /// 엔진이 모델 · 강도를 묶는 대상인가 — 특화 에이전트 · Del · 팀.
    pub fn locked(&self) -> bool {
        self.kind == Kind::Agent && matches!(self.role, Role::Assistant | Role::Specialized | Role::Team)
    }

    pub fn glyph(&self) -> &'static str {
        if self.kind == Kind::Agent { "∇" } else { "⧉" }
    }

    /// 화면에 쓰는 모델 이름 — 묶인 모델은 그 이름표로, 다른 모델은 id 그대로 보인다(Nabla Labs 의 id 는 사람이 읽을 수 없다).
    pub fn shown_model(&self, model: &str) -> String {
        match &self.bound_label {
            Some(label) if self.bound_model.as_deref() == Some(model) => label.clone(),
            _ => model.to_string(),
        }
    }
}

fn text_of(value: &Value) -> Option<String> {
    value.as_str().filter(|s| !s.is_empty()).map(str::to_string)
}

fn driver_name(driver: &str) -> String {
    match driver {
        "claudeAgent" => "Claude Code".to_string(),
        "codex" => "Codex".to_string(),
        "localModel" => "Local model".to_string(),
        other => other.to_string(),
    }
}

/// `GET /api/engine/targets` 의 줄 → 대상(서버의 순서 그대로). 엔진에서 돌 수 없는 줄은 까닭과 함께 남긴다.
pub fn targets_from(rows: &Value) -> Vec<Target> {
    let Some(rows) = rows.as_array() else { return Vec::new() };
    rows.iter()
        .filter_map(|row| {
            let id = row.get("id").and_then(Value::as_str).filter(|s| !s.is_empty())?;
            let role = match row.get("kind").and_then(Value::as_str) {
                Some("assistant") => Role::Assistant,
                Some("specialized") => Role::Specialized,
                Some("team") => Role::Team,
                _ => Role::Basic,
            };
            let refusal = row.get("refusal").filter(|r| r.is_object());
            let model = text_of(get(row, "model"));
            let label = text_of(get(row, "modelLabel"));
            let driver = driver_name(&py_str_or_empty(get(row, "driver")));
            let detail = if role == Role::Assistant {
                "design assistant".to_string()
            } else {
                let team = if role == Role::Team { "team" } else { "" };
                [team.to_string(), driver, label.clone().or_else(|| model.clone()).unwrap_or_default()]
                    .into_iter()
                    .filter(|s| !s.is_empty())
                    .collect::<Vec<_>>()
                    .join(" · ")
            };
            let name = text_of(get(row, "name")).unwrap_or_else(|| id.to_string());
            let mut target = Target::new(Kind::Agent, id, &name);
            target.platform = role == Role::Assistant;
            target.detail = detail;
            target.role = role;
            target.bound_model = model;
            target.bound_label = label;
            target.bound_effort = text_of(get(row, "effort"));
            target.available = Some(row.get("available") != Some(&Value::Bool(false)) && refusal.is_none());
            target.reason = refusal.map(|r| py_str_or_empty(get(r, "message"))).unwrap_or_default();
            Some(target)
        })
        .collect()
}

fn py_str_or_empty(value: &Value) -> String {
    if value.is_null() { String::new() } else { py_str(value) }
}

/// 공개 카탈로그에서 숨기는 그룹 — `backend/storage.py` 의 `_INTERNAL_GROUPS`
const INTERNAL_GROUPS: &[&str] = &["Internal", "내부 구조"];

/// Agent Teams 와 같은 팀 목록(숨김 그룹 제외) → 대상.
pub fn workflows_from(structures: &Value) -> Vec<Target> {
    let Some(rows) = structures.as_array() else { return Vec::new() };
    rows.iter()
        .filter(|row| !get(get(row, "meta"), "group").as_str().is_some_and(|g| INTERNAL_GROUPS.contains(&g)))
        .filter_map(|row| {
            let meta = get(row, "meta");
            let id = meta.get("id").and_then(Value::as_str).filter(|s| !s.is_empty())?;
            let nodes = get(get(row, "graph"), "nodes").as_array().map_or(0, Vec::len);
            let name = text_of(get(meta, "name")).unwrap_or_else(|| id.to_string());
            let mut target = Target::new(Kind::Workflow, id, &name);
            target.detail = format!("{nodes} nodes");
            target.workspace_policy = text_of(get(get(row, "policy"), "workspace"));
            Some(target)
        })
        .collect()
}

// ── 채팅 엔진의 준비 ────────────────────────────────────────────────────────
/// 웹 Chat 탭의 준비 안내와 글자까지 같은 띄우는 명령(파이썬 `model.ENGINE_START` · `ENGINE_START_DEV`)
pub const PS_FILE: &str = "powershell -NoProfile -ExecutionPolicy Bypass -File ";

pub fn engine_start() -> String {
    format!("{PS_FILE}.\\scripts\\windows\\serve-engine.ps1 -Start")
}

pub fn engine_start_dev() -> String {
    format!(
        "{PS_FILE}.\\scripts\\windows\\serve-engine-dev.ps1 -DataRoot $env:USERPROFILE\\nabla-dev-data -EngineRepo $env:USERPROFILE\\nabla-chat-engine -Start"
    )
}

pub fn setup_hint() -> String {
    format!(
        "Run `nabla engine setup` once, then start the engine in PowerShell from the Nabla folder: {} (for development: {}). /workflows runs teams without it.",
        engine_start(),
        engine_start_dev()
    )
}

pub fn start_hint() -> String {
    format!(
        "Start it in PowerShell from the Nabla folder: {} (for development: {}), then /agents. /workflows runs teams without it.",
        engine_start(),
        engine_start_dev()
    )
}

/// `GET /api/engine/status` → (무엇이 문제인가, 고치는 법) — 준비됐거나 모르면 None.
pub fn engine_problem(status: &Value) -> Option<(String, String)> {
    let map = status.as_object().filter(|m| !m.is_empty())?;
    if map.get("configured") == Some(&Value::Bool(false)) {
        let problem = map
            .get("problems")
            .and_then(Value::as_array)
            .and_then(|ps| ps.iter().filter_map(Value::as_str).find(|p| !p.trim().is_empty()))
            .map(|p| format!(" ({})", head(&squash(p), 160)))
            .unwrap_or_default();
        return Some((format!("The chat engine isn't set up on this computer{problem}, and agent chats run in it."), setup_hint()));
    }
    if map.get("reachable") == Some(&Value::Bool(false)) {
        return Some(("The chat engine isn't running, and agent chats run in it.".to_string(), start_hint()));
    }
    None
}

// ── 엔진 스레드 읽기 ───────────────────────────────────────────────────────
/// 엔진 run 의 끝 낱말 — 그 밖(preparing · queued · starting · running · waiting)은 아직 돈다
pub const RUN_DONE: &[&str] = &["completed", "failed", "rolled_back", "interrupted", "cancelled"];
pub const RUN_FAILED: &[&str] = &["failed", "rolled_back"];
pub const RUN_STOPPED: &[&str] = &["interrupted", "cancelled"];
const ITEM_DONE: &[&str] = &["completed", "failed", "cancelled", "interrupted"];
pub const READ_LIMIT: u32 = 100;
pub const READ_CHARS: u32 = 20_000;

/// 엔진 스레드의 시간선을 자리(`position`) 순서로 모은다. 끝난 항목까지 이어진 자리가 `cursor` 이고 다음 읽기는 그 뒤부터다 —
/// 아직 도는 항목(흘러 들어오는 답)은 끝날 때까지 다시 읽어 그 글을 갈아 끼운다.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ThreadReader {
    pub cursor: i64,
    pub items: BTreeMap<i64, Value>,
}

impl ThreadReader {
    pub fn new(cursor: i64) -> ThreadReader {
        ThreadReader { cursor, items: BTreeMap::new() }
    }

    /// 읽은 항목들을 얹는다 → 무엇이 바뀌었나. `cursor` 는 처음으로 끝나지 않은 항목 앞까지만 나간다.
    pub fn apply(&mut self, items: &Value) -> bool {
        let mut changed = false;
        for item in items.as_array().into_iter().flatten() {
            let Some(position) =
                item.get("position").and_then(Value::as_i64).filter(|_| item["position"].is_i64() || item["position"].is_u64())
            else {
                continue;
            };
            if self.items.get(&position) != Some(item) {
                self.items.insert(position, item.clone());
                changed = true;
            }
        }
        let ahead: Vec<i64> = self.items.range(self.cursor + 1..).map(|(p, _)| *p).collect();
        for position in ahead {
            let status = self.items[&position].get("status").and_then(Value::as_str).unwrap_or_default();
            if !ITEM_DONE.contains(&status) {
                break;
            }
            self.cursor = position;
        }
        changed
    }

    /// 끝난 항목(커서까지)을 버린다 — 다음 읽기는 커서 뒤부터라 필요 없다. 차례가 끝나 답을 옮긴 뒤 부른다.
    pub fn prune_done(&mut self) {
        self.items = self.items.split_off(&(self.cursor + 1));
    }

    fn of_run<'a>(&'a self, run_id: Option<&'a str>) -> impl Iterator<Item = &'a Value> + 'a {
        self.items.values().filter(move |item| run_id.is_some() && item.get("runId").and_then(Value::as_str) == run_id)
    }

    /// 그 run 의 어시스턴트 글 — 메시지가 여럿이면 빈 줄로 잇는다.
    pub fn answer(&self, run_id: Option<&str>) -> String {
        self.of_run(run_id)
            .filter(|item| item.get("type").and_then(Value::as_str) == Some("assistant_message"))
            .map(|item| py_str_or_empty(get(item, "text")))
            .filter(|t| !t.trim().is_empty())
            .collect::<Vec<_>>()
            .join("\n\n")
    }

    /// 그 run 에서 지금 도는 일 한 줄(생각 · 도구) — 메시지가 아닌 마지막 항목이 아직 돌 때만.
    pub fn activity(&self, run_id: Option<&str>) -> String {
        let items: Vec<&Value> = self.of_run(run_id).collect();
        for item in items.into_iter().rev() {
            let kind = item.get("type").and_then(Value::as_str).unwrap_or_default();
            if kind == "user_message" || kind == "assistant_message" {
                continue;
            }
            if item.get("status").and_then(Value::as_str).is_some_and(|s| ITEM_DONE.contains(&s)) {
                return String::new();
            }
            let text = squash(&py_str_or_empty(get(item, "text")));
            let verb = if kind == "reasoning" { "thinking".to_string() } else { kind.replace('_', " ") };
            return format!("{verb}  {}", head(&text, 90)).trim_end().to_string();
        }
        String::new()
    }
}

/// `ThreadView.runs` 에서 그 run — 없으면 None.
pub fn run_of<'a>(view: &'a Value, run_id: Option<&str>) -> Option<&'a Value> {
    let run_id = run_id?;
    view.get("runs")?.as_array()?.iter().find(|r| r.get("runId").and_then(Value::as_str) == Some(run_id))
}

/// `ThreadView.pendingRequests` 가운데 꼴이 맞는 것.
pub fn pending_requests(view: &Value) -> Vec<Value> {
    view.get("pendingRequests")
        .and_then(Value::as_array)
        .map(|rows| rows.iter().filter(|r| r.get("requestId").and_then(Value::as_str).is_some_and(|id| !id.is_empty())).cloned().collect())
        .unwrap_or_default()
}

/// 끝난 엔진 run → `completed · 4.2s · claude-sonnet-5-5 · turn 3`(있는 것만).
pub fn run_meta(run: &Value, seconds: Option<f64>, model: Option<&str>) -> String {
    let status = get(run, "status");
    let mut parts = vec![if truthy(status) { py_str(status) } else { "?".to_string() }];
    if let Some(seconds) = seconds {
        parts.push(format!("{seconds:.1}s"));
    }
    if let Some(model) = model.filter(|m| !m.is_empty()) {
        parts.push(model.to_string());
    }
    if let Some(ordinal) = run.get("ordinal").filter(|o| o.is_i64() || o.is_u64()) {
        parts.push(format!("turn {ordinal}"));
    }
    parts.join(" · ")
}

/// 새 대화의 작업 폴더 — 고른 폴더(`{path}`), 없으면 엔진의 Scratch 폴더(`{scratch: true}`).
pub fn workspace_of(folder: Option<&str>) -> Value {
    match folder.filter(|f| !f.trim().is_empty()) {
        Some(path) => json!({"path": path}),
        None => json!({"scratch": true}),
    }
}

/// 새 대화(`POST /api/engine/threads`)의 본문 — 특화 에이전트 · Del · 팀은 엔진이 모델 · 강도를 묶으므로 싣지 않는다.
pub fn thread_body(target: &Target, text: &str, folder: Option<&str>, model: Option<&str>, effort: Option<&str>) -> Value {
    let mut body = Map::new();
    body.insert("agent".into(), Value::String(target.id.clone()));
    body.insert("workspace".into(), workspace_of(folder));
    body.insert("text".into(), Value::String(text.to_string()));
    if !target.locked() {
        if let Some(model) = model.filter(|m| !m.is_empty()) {
            body.insert("model".into(), Value::String(model.to_string()));
        }
        if let Some(effort) = effort.filter(|e| !e.is_empty()) {
            body.insert("effort".into(), Value::String(effort.to_string()));
        }
    }
    Value::Object(body)
}

// ── Del 의 계획(D652) ─────────────────────────────────────────────────────
/// 승인한 계획을 Del 에게 지으라고 보내는 말 — 사람의 말풍선에 보이는 글이다
pub const BUILD_REQUEST: &str = "I approved the plan in Nabla. Build it.";
/// 새 에이전트 계획이 말하는 설정 범위(D657) — 웹 계획 카드와 같은 글
pub const HARNESS_LINES: &[&str] = &["Uses your CLI settings"];
/// Claude Code 기반의 특화 세션만 채팅 엔진에서 주인의 사용자 설정 없이 돈다(D657 4). 둘째 줄이 무엇이 빠지는지다 — 웹은 접힌 Details 에 두고 터미널은 그대로 보인다
pub const HARNESS_LINES_NOT_IN_CHAT: &[&str] = &[
    "Uses your CLI settings, except in Chat",
    "In Chat it runs without your user-level Claude Code settings, hooks, plugins and MCP servers.",
];

/// 계획이 가리키는 저장 대상 — (`update` 인가, id).
pub fn plan_target(plan: &Value) -> (bool, Option<String>) {
    let Some(target) = plan.get("target").filter(|t| t.is_object()) else { return (false, None) };
    let update = target.get("mode").and_then(Value::as_str) == Some("update");
    let id = target.get("id").and_then(Value::as_str).filter(|s| !s.trim().is_empty()).map(str::to_string);
    (update, id)
}

/// 새 에이전트 계획의 설정 범위 — 에이전트가 아닌 계획과 고치는 계획은 비었다.
pub fn harness_lines(plan: &Value) -> &'static [&'static str] {
    if plan.get("kind").and_then(Value::as_str) != Some("agent") || plan_target(plan).0 {
        return &[];
    }
    let base = plan
        .get("steps")
        .and_then(Value::as_array)
        .and_then(|steps| steps.iter().find(|s| s.is_object()))
        .map(|s| py_str_or_empty(get(s, "model_id")))
        .unwrap_or_default();
    if base == "claude-code" { HARNESS_LINES_NOT_IN_CHAT } else { HARNESS_LINES }
}

/// 계획의 목록 칸(열린 질문 등) — 빈 글 · 불린을 뺀 글과 수.
pub fn listed(value: &Value) -> Vec<String> {
    value
        .as_array()
        .map(|items| items.iter().filter(|v| v.as_str().is_some_and(|s| !s.trim().is_empty()) || v.is_number()).map(py_str).collect())
        .unwrap_or_default()
}

/// `GET /api/engine/design/plans` 의 줄 가운데 이 대화의 것 — 사람의 승인을 기다리는 계획(판 · 지문이 있다)만.
pub fn plan_row_for(rows: &Value, thread_id: &str) -> Option<Value> {
    let rows = rows.get("plans").unwrap_or(rows).as_array()?;
    rows.iter()
        .find(|row| {
            row.get("threadId").and_then(Value::as_str) == Some(thread_id)
                && row.get("plan").is_some_and(Value::is_object)
                && row.get("revision").is_some_and(|r| r.is_i64() || r.is_u64())
                && row.get("planHash").and_then(Value::as_str).is_some_and(|h| !h.is_empty())
        })
        .cloned()
}

// ── 팀 run 의 이벤트 한 줄(화면용 — 불변식 6 과 무관) ─────────────────────────
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tone {
    Accent,
    Ok,
    Err,
    Warn,
    Muted,
    Dim,
}

/// 팀 실행 이벤트 → (글리프, 글, 색) — `nabla run` 의 stderr 글리프와 같은 모양이지만 화면용이다.
pub fn event_line(e: &Value) -> Option<(&'static str, String, Tone)> {
    let kind = e.get("event").and_then(Value::as_str).unwrap_or_default();
    let node = py_str_or_empty(get(e, "node"));
    let s = |key: &str| py_str(get(e, key));
    match kind {
        "node_skipped" => Some(("·", format!("{node} skipped"), Tone::Dim)),
        "loop" => Some(("↺", format!("loop {} #{}", s("edge"), s("iteration")), Tone::Muted)),
        "branch" => {
            let taken = get(e, "taken").as_array().map(|t| t.iter().map(py_str).collect::<Vec<_>>().join(", ")).unwrap_or_default();
            Some(("⋔", format!("{node} → {}", if taken.is_empty() { "none".to_string() } else { taken }), Tone::Muted))
        }
        "model_fallback" => Some(("⇄", format!("{node} {} → {} ({})", s("from"), s("to"), s("reason")), Tone::Warn)),
        "approval_required" => Some(("⚠", format!("{node} is waiting for you"), Tone::Warn)),
        "loop_exhausted" | "budget_abort" | "run_error" => {
            let detail = e
                .as_object()
                .map(|m| {
                    m.iter()
                        .filter(|(k, _)| *k != "ts" && *k != "event")
                        .map(|(k, v)| format!("{k}={}", py_str(v)))
                        .collect::<Vec<_>>()
                        .join(", ")
                })
                .unwrap_or_default();
            Some(("⚠", head(&format!("{kind}: {detail}"), 200).to_string(), Tone::Warn))
        }
        "network_notice" => {
            let verb = if truthy(get(e, "requested")) { "allowed" } else { "denied" };
            Some(("⚠", head(&format!("{node} network {verb} — {}", s("note")), 200).to_string(), Tone::Warn))
        }
        "permission_notice" => Some(("⚠", head(&format!("{node} read-only — {}", s("note")), 200).to_string(), Tone::Warn)),
        _ => None,
    }
}

/// 끝난 노드 줄의 꼬리 — 성공은 `1.2s`, 실패는 `failed  3.0s — 까닭`.
pub fn node_end_tail(e: &Value) -> String {
    let ok = e.get("status").and_then(Value::as_str) == Some("ok");
    let mut parts: Vec<String> = Vec::new();
    if !ok {
        let status = get(e, "status");
        parts.push(if truthy(status) { py_str(status) } else { "failed".to_string() });
    }
    if let Some(secs) = e.get("seconds").and_then(Value::as_f64) {
        parts.push(format!("{secs:.1}s"));
    }
    let mut tail = parts.join("  ");
    let err = squash(&py_str_or_empty(get(e, "error")));
    if !ok && !err.is_empty() {
        tail.push_str(&format!(" — {}", head(&err, 140)));
    }
    tail
}

/// 끝난 팀 run → `completed · 3 calls · 4.2s · 15.1k tokens · run 17379a13`.
pub fn team_meta(run: &Value) -> String {
    let totals = get(run, "totals");
    let status = get(run, "status");
    let mut parts = vec![if truthy(status) { py_str(status) } else { "?".to_string() }];
    if let Some(calls) = totals.get("calls").filter(|c| c.is_i64() || c.is_u64()).and_then(Value::as_i64) {
        parts.push(format!("{calls} call{}", if calls == 1 { "" } else { "s" }));
    }
    if let Some(secs) = totals.get("seconds").and_then(Value::as_f64) {
        parts.push(format!("{secs:.1}s"));
    }
    let tokens = match totals.get("tokens") {
        Some(Value::Object(t)) => t.get("total").and_then(Value::as_f64).filter(|v| *v != 0.0).or_else(|| {
            Some(t.get("input").and_then(Value::as_f64).unwrap_or(0.0) + t.get("output").and_then(Value::as_f64).unwrap_or(0.0))
        }),
        Some(Value::Number(n)) => n.as_f64(),
        _ => None,
    };
    if let Some(tokens) = tokens.filter(|t| *t != 0.0) {
        parts.push(if tokens >= 1000.0 { format!("{:.1}k tokens", tokens / 1000.0) } else { format!("{} tokens", tokens as i64) });
    }
    if let Some(run_id) = run.get("run_id").filter(|r| truthy(r)) {
        parts.push(format!("run {}", head(&py_str(run_id), 8)));
    }
    parts.join(" · ")
}

/// `node_executions` 한 칸 → 같은 뜻의 `node_end` 이벤트(모델 이름은 기록의 서브모델을 먼저).
pub fn execution_end(ex: &Value) -> Value {
    let label = get(get(ex, "model_ref"), "submodel");
    let label = if truthy(label) { label.clone() } else { get(ex, "model").clone() };
    json!({"event": "node_end", "node": get(ex, "node"), "status": get(ex, "status"), "seconds": get(ex, "seconds"),
           "model": get(ex, "model"), "model_label": label, "iteration": get(ex, "iteration"), "error": get(ex, "error")})
}

// ── 기억(config/cli.json — 데이터 뿌리 안, gitignore) ─────────────────────────
const PLATFORM_IDS: &[&str] = &["del"];
/// 옛 대상 이름 → 지금 이름(config/cli.json · 옛 대화가 기억한 것)
pub fn legacy_target(id: &str) -> &str {
    if id == "nabla" { "del" } else { id }
}

fn platform_key(agent_id: &str) -> bool {
    PLATFORM_IDS.contains(&agent_id) || agent_id == "nabla"
}

/// 마지막 대상 · 작업 폴더 · 기본 에이전트별 모델 선택(파이썬 TUI 가 고른 것 — 이 판은 읽고 그대로 남긴다) · 최근 대상.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct CliState {
    pub target: Option<(Kind, String)>,
    pub folder: Option<String>,
    pub models: Map<String, Value>,
    pub recent: Vec<(Kind, String)>,
}

impl CliState {
    pub fn path(root: &Path) -> PathBuf {
        root.join("config").join("cli.json")
    }

    fn pair(value: &Value) -> Option<(Kind, String)> {
        let kind = Kind::parse(value.get("kind")?.as_str()?)?;
        Some((kind, value.get("id")?.as_str()?.to_string()))
    }

    pub fn load(path: &Path) -> CliState {
        let Some(raw) = std::fs::read(path).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()) else {
            return CliState::default();
        };
        let Some(raw) = raw.as_object() else { return CliState::default() };
        let models = raw
            .get("models")
            .and_then(Value::as_object)
            .map(|m| m.iter().filter(|(k, v)| v.is_object() && !platform_key(k)).map(|(k, v)| (k.clone(), v.clone())).collect())
            .unwrap_or_default();
        let recent =
            raw.get("recent").and_then(Value::as_array).map(|r| r.iter().filter_map(Self::pair).take(8).collect()).unwrap_or_default();
        CliState {
            target: raw.get("target").and_then(Self::pair),
            folder: raw.get("folder").and_then(Value::as_str).filter(|f| !f.is_empty()).map(str::to_string),
            models,
            recent,
        }
    }

    pub fn remember(&mut self, target: &Target) {
        let key = (target.kind, target.id.clone());
        self.recent.retain(|r| r != &key);
        self.recent.insert(0, key.clone());
        self.recent.truncate(8);
        self.target = Some(key);
    }

    pub fn to_json(&self) -> Value {
        let pair = |(kind, id): &(Kind, String)| json!({"kind": kind.as_str(), "id": id});
        let models: Map<String, Value> =
            self.models.iter().filter(|(k, _)| !platform_key(k)).map(|(k, v)| (k.clone(), v.clone())).collect();
        json!({
            "target": self.target.as_ref().map(pair),
            "folder": self.folder,
            "models": models,
            "recent": self.recent.iter().map(pair).collect::<Vec<_>>(),
        })
    }

    /// 원자적으로 쓴다(파이썬 판과 같은 `indent=1` 꼴). 기억은 편의다 — 못 써도 대화는 계속된다.
    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        crate::fsx::write_atomic(path, crate::fsx::pretty_json(&self.to_json(), 1).as_bytes(), false)
    }

    /// 기본 에이전트에 기억한 선택(파이썬 TUI 의 /model · /effort) — (서브모델, 강도).
    pub fn pick_for(&self, agent_id: &str) -> (Option<String>, Option<String>) {
        let Some(pref) = self.models.get(agent_id) else { return (None, None) };
        let sub = get(get(pref, "model"), "submodel").as_str().filter(|s| !s.is_empty()).map(str::to_string);
        let effort = get(pref, "effort").as_str().filter(|s| !s.is_empty()).map(str::to_string);
        (sub, effort)
    }
}

/// 시작 대상: 설정 `chat_defaults.agent` → 마지막으로 쓴 대상 → Del → 엔진에서 돌 수 있는 첫 에이전트.
pub fn default_target(settings: &Value, state: &CliState, agents: &[Target], workflows: &[Target]) -> Option<Target> {
    let find = |kind: Kind, id: &str| -> Option<&Target> {
        let pool = if kind == Kind::Agent { agents } else { workflows };
        pool.iter().find(|t| t.id == id)
    };
    let usable = |t: &&Target| t.kind == Kind::Workflow || t.available != Some(false);
    if let Some(pref) = get(get(settings, "chat_defaults"), "agent").as_str()
        && let Some(t) = find(Kind::Agent, legacy_target(pref)).filter(usable)
    {
        return Some(t.clone());
    }
    if let Some((kind, id)) = &state.target {
        let id = if *kind == Kind::Agent { legacy_target(id) } else { id.as_str() };
        if let Some(t) = find(*kind, id).filter(usable) {
            return Some(t.clone());
        }
    }
    if let Some(t) = find(Kind::Agent, "del").filter(usable) {
        return Some(t.clone());
    }
    agents.iter().find(|t| t.available != Some(false)).cloned()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn targets() -> Vec<Target> {
        targets_from(&json!([
            {"id": "del", "name": "Del", "kind": "assistant", "model": "gpt", "effort": "high"},
            {"id": "spec", "name": "Spec", "kind": "specialized", "driver": "codex", "model": "m1", "refusal": {"message": "turned off"}},
            {"id": "claude", "name": "Claude Code", "kind": "basic", "driver": "claudeAgent", "model": "sonnet"},
        ]))
    }

    #[test]
    fn engine_targets_keep_order_and_reasons() {
        let t = targets();
        assert_eq!(t.iter().map(|t| t.id.as_str()).collect::<Vec<_>>(), vec!["del", "spec", "claude"]);
        assert!(t[0].platform && t[0].locked());
        assert_eq!(t[0].detail, "design assistant");
        assert_eq!(t[1].available, Some(false));
        assert_eq!(t[1].reason, "turned off");
        assert_eq!(t[2].detail, "Claude Code · sonnet");
        assert!(!t[2].locked());
    }

    #[test]
    fn workflows_hide_internal_groups_and_count_nodes() {
        let rows = json!([
            {"meta": {"id": "a", "name": "Alpha"}, "graph": {"nodes": [{}, {}]}, "policy": {"workspace": "required"}},
            {"meta": {"id": "x", "group": "Internal"}},
        ]);
        let w = workflows_from(&rows);
        assert_eq!(w.len(), 1);
        assert_eq!(w[0].detail, "2 nodes");
        assert_eq!(w[0].workspace_policy.as_deref(), Some("required"));
    }

    #[test]
    fn engine_problem_reads_status() {
        assert_eq!(engine_problem(&json!({})), None);
        assert_eq!(engine_problem(&json!({"configured": true, "reachable": true})), None);
        let (why, hint) = engine_problem(&json!({"configured": false, "problems": ["no  key\nfile"]})).unwrap();
        assert_eq!(why, "The chat engine isn't set up on this computer (no key file), and agent chats run in it.");
        assert!(hint.starts_with("Run `nabla engine setup` once"));
        assert!(engine_problem(&json!({"configured": true, "reachable": false})).unwrap().0.contains("isn't running"));
    }

    #[test]
    fn pruning_drops_finished_items_and_keeps_the_cursor() {
        let mut reader = ThreadReader::new(-1);
        reader.apply(&json!([
            {"position": 0, "type": "user_message", "status": "completed", "runId": "r1", "text": "hi"},
            {"position": 1, "type": "assistant_message", "status": "completed", "runId": "r1", "text": "hello"},
            {"position": 2, "type": "assistant_message", "status": "running", "runId": "r2", "text": "wor"},
        ]));
        assert_eq!(reader.cursor, 1);
        reader.prune_done();
        assert_eq!(reader.items.keys().copied().collect::<Vec<_>>(), vec![2], "only the unfinished item stays");
        assert_eq!(reader.cursor, 1);
        reader.apply(&json!([{"position": 2, "type": "assistant_message", "status": "completed", "runId": "r2", "text": "world"}]));
        assert_eq!((reader.cursor, reader.answer(Some("r2"))), (2, "world".to_string()));
    }

    #[test]
    fn reader_advances_cursor_only_over_finished_items() {
        let mut reader = ThreadReader::new(-1);
        let changed = reader.apply(&json!([
            {"position": 0, "type": "user_message", "status": "completed", "runId": "r", "text": "hi"},
            {"position": 1, "type": "reasoning", "status": "running", "runId": "r", "text": "pondering  deeply"},
            {"position": 2, "type": "assistant_message", "status": "running", "runId": "r", "text": "Hel"},
        ]));
        assert!(changed);
        assert_eq!(reader.cursor, 0);
        assert_eq!(reader.activity(Some("r")), "thinking  pondering deeply");
        assert_eq!(reader.answer(Some("r")), "Hel");
        reader.apply(&json!([
            {"position": 1, "type": "reasoning", "status": "completed", "runId": "r", "text": "done"},
            {"position": 2, "type": "assistant_message", "status": "completed", "runId": "r", "text": "Hello"},
        ]));
        assert_eq!(reader.cursor, 2);
        assert_eq!(reader.answer(Some("r")), "Hello");
        assert_eq!(reader.activity(Some("r")), "");
        assert!(
            !reader.apply(&json!([{"position": 2, "type": "assistant_message", "status": "completed", "runId": "r", "text": "Hello"}]))
        );
    }

    #[test]
    fn team_leads_run_on_the_model_the_engine_binds() {
        let t = targets_from(&json!([
            {"id": "team--abc", "name": "Research", "kind": "team", "driver": "claudeAgent", "model": "sonnet", "effort": "high"},
        ]));
        assert!(t[0].locked() && !t[0].platform);
        assert_eq!(t[0].detail, "team · Claude Code · sonnet");
        assert_eq!(
            thread_body(&t[0], "hi", None, Some("sonnet"), Some("high")),
            json!({"agent": "team--abc", "workspace": {"scratch": true}, "text": "hi"}),
            "the engine binds the lead's model and effort, so the body leaves them out"
        );
    }

    #[test]
    fn an_agent_on_a_local_model_shows_its_name_not_its_id() {
        let t = targets_from(&json!([
            {"id": "sorter", "name": "Ticket helper", "kind": "specialized", "driver": "localModel",
             "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter"},
            {"id": "writer", "name": "Writer", "kind": "specialized", "driver": "localModel", "model": "qwen3:4b", "modelLabel": null},
        ]));
        assert_eq!((t[0].detail.as_str(), t[1].detail.as_str()), ("Local model · Ticket sorter", "Local model · qwen3:4b"));
        assert_eq!(t[0].bound_model.as_deref(), Some("ep_0123456789abcdef"));
        assert_eq!(t[0].shown_model("ep_0123456789abcdef"), "Ticket sorter");
        assert_eq!(t[0].shown_model("ep_fedcba9876543210"), "ep_fedcba9876543210", "a model it no longer runs on keeps its own id");
        assert_eq!(t[1].shown_model("qwen3:4b"), "qwen3:4b");
    }

    #[test]
    fn thread_body_omits_model_for_locked_targets() {
        let t = targets();
        assert_eq!(
            thread_body(&t[0], "hi", None, Some("x"), Some("high")),
            json!({"agent": "del", "workspace": {"scratch": true}, "text": "hi"})
        );
        assert_eq!(
            thread_body(&t[2], "hi", Some("C:/repo"), Some("sonnet"), None),
            json!({"agent": "claude", "workspace": {"path": "C:/repo"}, "text": "hi", "model": "sonnet"})
        );
    }

    #[test]
    fn plan_rows_need_revision_and_hash() {
        let rows = json!({"plans": [
            {"threadId": "t1", "plan": {"title": "x"}, "revision": 2, "planHash": "abc"},
            {"threadId": "t2", "plan": {"title": "y"}, "revision": 1},
        ]});
        assert_eq!(plan_row_for(&rows, "t1").unwrap()["revision"], 2);
        assert!(plan_row_for(&rows, "t2").is_none());
    }

    #[test]
    fn only_new_agent_plans_say_which_settings_they_use() {
        assert_eq!(harness_lines(&json!({"kind": "agent", "steps": [{"model_id": "codex"}]})), HARNESS_LINES);
        assert_eq!(harness_lines(&json!({"kind": "agent", "steps": [{"model_id": "claude-code"}]})), HARNESS_LINES_NOT_IN_CHAT);
        assert!(harness_lines(&json!({"kind": "agent", "target": {"mode": "update", "id": "a"}})).is_empty());
        assert!(harness_lines(&json!({"kind": "team", "steps": [{"model_id": "claude-code"}]})).is_empty());
    }

    #[test]
    fn team_meta_and_tails() {
        let run =
            json!({"status": "completed", "run_id": "17379a13ffff", "totals": {"calls": 3, "seconds": 4.25, "tokens": {"total": 15100}}});
        assert_eq!(team_meta(&run), "completed · 3 calls · 4.2s · 15.1k tokens · run 17379a13");
        assert_eq!(node_end_tail(&json!({"status": "ok", "seconds": 1.2})), "1.2s");
        assert_eq!(node_end_tail(&json!({"status": "failed", "seconds": 3.0, "error": "boom\nnow"})), "failed  3.0s — boom now");
        assert_eq!(event_line(&json!({"event": "approval_required", "node": "gate"})).unwrap().1, "gate is waiting for you");
    }

    #[test]
    fn cli_state_round_trips_and_keeps_python_picks() {
        let dir = std::env::temp_dir().join(format!("nabla-cli-state-{}", std::process::id()));
        let path = dir.join("config").join("cli.json");
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(
            &path,
            r#"{"target": {"kind": "agent", "id": "nabla"}, "folder": "C:/r", "models": {"claude": {"model": {"id": "claude", "submodel": "opus"}, "effort": "high"}, "del": {"x": 1}}, "recent": []}"#,
        )
        .unwrap();
        let mut state = CliState::load(&path);
        assert_eq!(state.pick_for("claude"), (Some("opus".into()), Some("high".into())));
        assert!(!state.models.contains_key("del"));
        let mut t = Target::new(Kind::Workflow, "team", "Team");
        t.detail = "1 nodes".into();
        state.remember(&t);
        state.save(&path).unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.starts_with("{\n \"target\": {\n  \"kind\": \"workflow\""));
        assert_eq!(CliState::load(&path).models["claude"]["effort"], "high");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn default_target_prefers_settings_then_memory_then_del() {
        let agents = targets();
        let workflows = workflows_from(&json!([{"meta": {"id": "w"}}]));
        let mut state = CliState::default();
        let pick = |settings: &Value, state: &CliState| default_target(settings, state, &agents, &workflows).map(|t| t.id);
        assert_eq!(pick(&json!({"chat_defaults": {"agent": "claude"}}), &state), Some("claude".into()));
        assert_eq!(pick(&json!({"chat_defaults": {"agent": "spec"}}), &state), Some("del".into()));
        state.target = Some((Kind::Workflow, "w".into()));
        assert_eq!(pick(&json!({}), &state), Some("w".into()));
        state.target = Some((Kind::Agent, "nabla".into()));
        assert_eq!(pick(&json!({}), &state), Some("del".into()));
    }
}
