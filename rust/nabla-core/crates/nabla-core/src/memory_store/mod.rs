//! Universal Memory 의 로컬 SQLite 저장소(`memory/memory.db`, D175 · D544). 파이썬 `backend/memory/store.py` 와 **같은 파일**을 읽고 쓴다 —
//! 표 꼴은 레포의 Alembic 마이그레이션이 지은 것을 그대로 옮긴 `schema.sql` 이고(`tests/parity/memory_schema.py` 가 다시 짓는다), 새 파일에는
//! 같은 판(`alembic_version`)을 찍어 파이썬이 열 때 마이그레이션을 다시 걸지 않는다. 이미 있는 파일의 꼴은 바꾸지 않는다 — 필요한 표 · 칸이
//! 없으면 거절하고 파이썬이 마이그레이션하게 둔다.
//!
//! 항목(`memory_entries`)은 논리 id 와 운영 칸, 본문 · 상태 · 꼬리표 · 중요도의 정본은 revision(`memory_revisions`)이다. 바꾸면 행을 고치지 않고
//! 닫고 새 행을 더한다. 시각은 SQLAlchemy 가 SQLite 에 적는 꼴(`YYYY-MM-DD HH:MM:SS.ffffff`, UTC)로 적는다.
//!
//! 옮긴 것: 쓰기(같은 원문은 합친다) · 교체 · 확정 · 폐기 · 되살리기 · 잊기 · 키워드 검색(FTS5 BM25, 범위 · 상태 · 과제 · 에이전트 · 꼬리표 · 기간
//! 거르기, 한국어 조사 변형) · 최근 목록 · core 블록 읽기. 옮기지 않은 것: 의미 검색(임베딩) · 근접 중복(메아리) 판정 · 쇠퇴 · 예산 · 멱등 키 ·
//! 공유 범위(Pro 의 Workspace · Organization).

mod query;

use std::path::Path;
use std::sync::Mutex;

use chrono::{DateTime, Duration, NaiveDateTime, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::{Connection, OptionalExtension, Row, Transaction, TransactionBehavior, params, params_from_iter};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use unicode_normalization::UnicodeNormalization;

pub use query::{fts_match, korean_recall_terms};

const SCHEMA: &str = include_str!("schema.sql");
pub const BODY_MAX: usize = 4000;
pub const TAGS_MAX: usize = 16;
pub const TAG_MAX: usize = 48;
pub const SEARCH_LIMIT_MAX: usize = 50;
const CANDIDATES: usize = 50;
const STALE_CONFIRMED_DAYS: i64 = 180;
const PURGE_RETIRED_DAYS: i64 = 30;
const BUSY_MS: u64 = 5000;
/// 이 판이 읽고 쓰는 표 · 칸 — 없으면 오래된 파일이라 파이썬의 마이그레이션이 먼저다.
const REQUIRED: [(&str, &[&str]); 5] = [
    ("memory_entries", &["id", "scope", "owner_id", "task_id", "owner_agent_id", "kind", "status", "body", "body_hash", "tags", "latest_revision_id"]),
    ("memory_revisions", &["revision_id", "memory_id", "valid_from", "valid_to", "recorded_at", "invalidated_at", "temporal_origin"]),
    ("memory_sources", &["memory_id", "origin", "session_id"]),
    ("memory_revision_fts", &["revision_id", "body"]),
    ("memory_core_blocks", &["block_id", "agent_id", "owner_id", "scope", "task_id", "position", "label", "body"]),
];

#[derive(Debug, thiserror::Error)]
pub enum MemoryError {
    #[error("{0}")]
    Invalid(String),
    #[error("{0}")]
    Denied(String),
    #[error("No such memory")]
    NotFound,
    /// 기대한 판이 아니다 — 지금 판을 싣는다(파이썬 `MemoryConflict`, HTTP 409). 부르는 쪽이 다시 읽고 판단한다.
    #[error("{detail}")]
    Conflict { detail: String, current_version: i64 },
    #[error("The memory database needs an upgrade by Nabla first: {0}")]
    Schema(String),
    #[error("The memory database is not available: {0}")]
    Db(#[from] rusqlite::Error),
}

type Result<T> = std::result::Result<T, MemoryError>;

fn invalid<T>(text: impl Into<String>) -> Result<T> {
    Err(MemoryError::Invalid(text.into()))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Scope {
    Personal,
    Task,
    Agent,
}

impl Scope {
    pub fn as_str(self) -> &'static str {
        match self {
            Scope::Personal => "personal",
            Scope::Task => "task",
            Scope::Agent => "agent",
        }
    }

    pub fn parse(text: &str) -> Result<Scope> {
        match text {
            "personal" => Ok(Scope::Personal),
            "task" => Ok(Scope::Task),
            "agent" => Ok(Scope::Agent),
            "workspace" | "org" => invalid("shared memory scopes are served by Nabla Pro, not by the native store"),
            _ => invalid("scope must be personal, task or agent"),
        }
    }
}

fn valid_owner_agent_id(value: &str) -> bool {
    let Some((prefix, ident)) = value.split_once(':') else { return false };
    if !matches!(prefix, "personal" | "roster") {
        return false;
    }
    if ident.is_empty() || ident.len() > 128 || ident.contains("..") {
        return false;
    }
    let mut chars = ident.chars();
    let Some(first) = chars.next() else { return false };
    first.is_ascii_alphanumeric() && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

fn check_owner_agent_id(value: Option<&str>, required: bool) -> Result<Option<String>> {
    match value {
        None | Some("") => {
            if required {
                invalid("owner_agent_id is required for agent memory (personal:<id> or roster:<id>)")
            } else {
                Ok(None)
            }
        }
        Some(raw) if valid_owner_agent_id(raw) => Ok(Some(raw.to_owned())),
        Some(_) => invalid("owner_agent_id must be personal:<id> or roster:<id>"),
    }
}

/// 부르는 쪽 — 사람(PC 주인)이거나 에이전트 세션이다. 서버가 출처로 찍는다.
#[derive(Debug, Clone, Default)]
pub struct Caller {
    pub agent: bool,
    pub owner_id: Option<String>,
    pub agent_id: Option<String>,
    /// 정규화된 소유 에이전트 식별자(`personal:<id>` · `roster:<id>`). 작성자 `agent_id`(`by_agent`)와 분리된다.
    pub owner_agent_id: Option<String>,
    pub connection: Option<String>,
    pub session_id: Option<String>,
    pub run_id: Option<String>,
    /// 에이전트 세션이 묶인 과제 — 과제 기억은 이 과제의 것만 읽고 쓴다. 사람은 모든 과제를 읽는다.
    pub task_ids: Vec<String>,
}

impl Caller {
    pub fn person(owner_id: Option<String>) -> Self {
        Caller { owner_id, ..Default::default() }
    }

    pub fn canonical_agent_id(&self) -> Option<&str> {
        self.owner_agent_id.as_deref().filter(|id| valid_owner_agent_id(id))
    }

    fn origin(&self) -> &'static str {
        if self.agent { "agent_api" } else { "human" }
    }

    fn primary_task(&self) -> Option<String> {
        for prefix in ["task_", "chat:", "run:", "engine:"] {
            let mut found: Vec<&String> = self.task_ids.iter().filter(|t| t.starts_with(prefix)).collect();
            found.sort();
            if !found.is_empty() {
                return (found.len() == 1).then(|| found[0].clone());
            }
        }
        None
    }
}

/// 위임 Task ID(`task_<32hex>`). 참여자 요청은 백엔드의 `/api/memory` 및
/// `/api/memory/tasks/{task_id}/context`에서만 처리한다. 네이티브 표면은 PC 주인의 기억 관리용이다.
fn is_delegated_task(id: &str) -> bool {
    id.len() == 37 && id.starts_with("task_") && id[5..].bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// 쓴 판의 상태(`policy.write_status`) — 사람이 쓰면 확정, 에이전트가 쓰면 후보(확정은 사람만).
fn write_status(caller: &Caller) -> &'static str {
    if caller.agent { "inferred" } else { "confirmed" }
}

#[derive(Debug, Clone)]
pub struct WriteRequest {
    pub scope: Scope,
    pub body: String,
    pub kind: Option<String>,
    pub tags: Vec<String>,
    pub importance: Option<f64>,
    pub task_id: Option<String>,
    pub owner_agent_id: Option<String>,
}

#[derive(Debug, Clone, Default)]
pub struct SearchQuery {
    pub text: String,
    pub scopes: Vec<Scope>,
    pub statuses: Vec<String>,
    pub kinds: Vec<String>,
    pub task_id: Option<String>,
    pub owner_agent_id: Option<String>,
    pub agent: Option<String>,
    pub tags: Vec<String>,
    pub since: Option<DateTime<Utc>>,
    pub until: Option<DateTime<Utc>>,
    pub limit: Option<usize>,
}

/// SQLAlchemy 가 SQLite 의 `DateTime(timezone=True)` 에 적는 꼴 — 시간대를 떼고 UTC 벽시계를 마이크로초까지.
pub fn db_time(at: DateTime<Utc>) -> String {
    at.format("%Y-%m-%d %H:%M:%S%.6f").to_string()
}

fn parse_db_time(text: &str) -> Option<DateTime<Utc>> {
    let text = text.trim_end_matches('Z');
    let text = text.split('+').next().unwrap_or(text);
    ["%Y-%m-%d %H:%M:%S%.f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%dT%H:%M:%S"]
        .iter()
        .find_map(|f| NaiveDateTime::parse_from_str(text, f).ok())
        .map(|n| n.and_utc())
}

fn iso_seconds(text: Option<&str>) -> Value {
    text.and_then(parse_db_time).map(|t| json!(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())).unwrap_or(Value::Null)
}

fn iso_exact(text: Option<&str>) -> Value {
    text.and_then(parse_db_time).map(|t| json!(t.format("%Y-%m-%dT%H:%M:%S%.6fZ").to_string())).unwrap_or(Value::Null)
}

/// 파이썬 `str.strip()` 이 걷는 공백 — 유니코드 공백에 정보 구분 문자(U+001C~U+001F)를 더한 것.
fn py_strip(text: &str) -> &str {
    text.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// 중복 합치기의 비교 꼴 — NFC, 줄 끝(CRLF · CR → LF), 앞뒤 공백. 그 밖은 원문 그대로다(`models.normalize`).
pub fn normalize(text: &str) -> String {
    let nfc: String = text.nfc().collect();
    py_strip(&nfc.replace("\r\n", "\n").replace('\r', "\n")).to_owned()
}

pub fn body_hash(text: &str) -> String {
    hex::encode(Sha256::digest(normalize(text).as_bytes()))
}

/// 파이썬 `json.dumps(list_of_str)` 와 같은 글 — `["a", "b"]`, ASCII 밖은 `\uXXXX`.
fn py_json_list(items: &[String]) -> String {
    let mut out = String::from("[");
    for (i, item) in items.iter().enumerate() {
        if i > 0 {
            out.push_str(", ");
        }
        out.push('"');
        for c in item.chars() {
            match c {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                '\u{8}' => out.push_str("\\b"),
                '\u{c}' => out.push_str("\\f"),
                c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                    let mut buf = [0u16; 2];
                    for unit in c.encode_utf16(&mut buf) {
                        out.push_str(&format!("\\u{unit:04x}"));
                    }
                }
                c => out.push(c),
            }
        }
        out.push('"');
    }
    out.push(']');
    out
}

fn parse_tags(text: &str) -> Vec<String> {
    serde_json::from_str::<Vec<Value>>(text)
        .map(|v| v.into_iter().filter_map(|t| t.as_str().map(str::to_owned)).collect())
        .unwrap_or_default()
}

fn check_body(body: &str) -> Result<String> {
    let body = py_strip(body).replace('\0', "");
    if body.is_empty() {
        return invalid("body must be non-empty text");
    }
    if body.chars().count() > BODY_MAX {
        return invalid(format!("body is longer than {BODY_MAX} characters — save one fact or decision per memory"));
    }
    Ok(body)
}

fn check_tags(tags: &[String]) -> Result<Vec<String>> {
    let mut out: Vec<String> = Vec::new();
    for raw in tags {
        let nfkc: String = raw.nfkc().collect();
        let tag = py_strip(&nfkc).to_lowercase();
        if tag.is_empty() {
            continue;
        }
        if tag.chars().count() > TAG_MAX || tag.chars().any(|c| c.is_whitespace() || c == ',') {
            return invalid(format!("each tag must be 1-{TAG_MAX} characters without spaces or commas"));
        }
        if !out.contains(&tag) {
            out.push(tag);
        }
    }
    if out.len() > TAGS_MAX {
        return invalid(format!("at most {TAGS_MAX} tags"));
    }
    Ok(out)
}

/// 판 하나의 값 — 본문 · 해시 · 상태 · 꼬리표 · 중요도(`revisions.PAYLOAD`).
struct Payload<'a> {
    body: &'a Option<String>,
    hash: &'a Option<String>,
    status: &'a str,
    tags: &'a [String],
    importance: f64,
}

/// 판을 적는 순간 — 시스템 시각 · 항목의 새 판 번호 · 연산 · 쓴 쪽(서버가 찍는 출처).
struct Stamp<'a> {
    at: DateTime<Utc>,
    version: i64,
    operation: &'a str,
    caller: &'a Caller,
}

/// 같은 사건 구간 그대로 바꿀 값(`revisions.snapshot` 의 `changes`) — 비운 칸은 옛 판의 값이다.
#[derive(Default)]
struct Changes<'a> {
    status: Option<&'a str>,
    tags: Option<&'a [String]>,
    importance: Option<f64>,
}

/// 시스템에서 닫히지 않은 판 한 줄(`revisions.live`).
struct LiveRevision {
    id: String,
    status: String,
    valid_from: Option<String>,
    valid_to: Option<String>,
    supersedes: Option<String>,
}

/// 사건 구간의 두 끝 `[시작, 끝)` — None 은 모르는 과거 · 열린 끝이다.
type Bounds = (Option<DateTime<Utc>>, Option<DateTime<Utc>>);

/// 에이전트가 고칠 수 없는 항목에 대한 거절(`ScopePolicy.change_refusal`).
const CHANGE_REFUSAL: &str = "Agents can forget only the unconfirmed memories they wrote";

/// 사람이 새로 세우는 core 블록 — 에이전트 · 이름 · 본문 · 범위(Personal 이거나 과제 하나) · 자리.
#[derive(Debug, Clone, Copy)]
pub struct CoreBlock<'a> {
    pub agent_id: &'a str,
    pub label: &'a str,
    pub body: &'a str,
    pub scope: Scope,
    pub task_id: Option<&'a str>,
    pub position: i64,
}

/// 한 항목의 지금 모습(`store._shown`) — 머리 칸에 지금 유효한 판을 얹는다. 유효한 판이 없으면(효력이 끝났거나 아직 시작 전) 본문 · 판 칸이 비고
/// 상태 · 꼬리표 · 중요도는 머리의 것이다(`revision_id` 가 없으면 지금이 아니다).
struct Head {
    id: String,
    scope: String,
    owner_id: Option<String>,
    task_id: Option<String>,
    owner_agent_id: Option<String>,
    kind: String,
    status: String,
    head_status: String,
    body: Option<String>,
    body_hash: Option<String>,
    tags: Vec<String>,
    importance: f64,
    support: i64,
    origin: String,
    by_agent: Option<String>,
    by_user: Option<String>,
    connection: Option<String>,
    session_id: Option<String>,
    run_id: Option<String>,
    version: i64,
    created_at: String,
    updated_at: String,
    last_used_at: Option<String>,
    retired_at: Option<String>,
    retired_reason: Option<String>,
    purged_at: Option<String>,
    revision_id: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    recorded_at: Option<String>,
    temporal_origin: Option<String>,
    latest_revision_id: Option<String>,
    workspace_id: Option<String>,
    org_id: Option<String>,
    fts_rowid: Option<i64>,
}

/// 머리 + 판의 칸. 판(`R`)은 지금 유효한 판이고 왼쪽 결합(`head`)에서는 없을 수 있어 상태 · 꼬리표 · 중요도는 머리 칸으로 메운다.
const HEAD_COLUMNS: &str = "E.id, E.scope, E.owner_id, E.task_id, E.owner_agent_id, E.kind, coalesce(R.status, E.status), E.status, R.body, R.body_hash, \
coalesce(R.tags, E.tags), coalesce(R.importance, E.importance), \
E.support, E.origin, E.by_agent, E.by_user, E.connection, E.session_id, E.run_id, E.version, E.created_at, E.updated_at, E.last_used_at, \
E.retired_at, E.retired_reason, E.purged_at, R.revision_id, R.valid_from, R.valid_to, R.recorded_at, R.temporal_origin, \
E.latest_revision_id, E.workspace_id, E.org_id";

fn head_of(row: &Row, with_rowid: bool) -> rusqlite::Result<Head> {
    let tags: Option<String> = row.get(10)?;
    Ok(Head {
        id: row.get(0)?,
        scope: row.get(1)?,
        owner_id: row.get(2)?,
        task_id: row.get(3)?,
        owner_agent_id: row.get(4)?,
        kind: row.get(5)?,
        status: row.get(6)?,
        head_status: row.get(7)?,
        body: row.get(8)?,
        body_hash: row.get(9)?,
        tags: tags.as_deref().map(parse_tags).unwrap_or_default(),
        importance: row.get(11)?,
        support: row.get(12)?,
        origin: row.get(13)?,
        by_agent: row.get(14)?,
        by_user: row.get(15)?,
        connection: row.get(16)?,
        session_id: row.get(17)?,
        run_id: row.get(18)?,
        version: row.get(19)?,
        created_at: row.get(20)?,
        updated_at: row.get(21)?,
        last_used_at: row.get(22)?,
        retired_at: row.get(23)?,
        retired_reason: row.get(24)?,
        purged_at: row.get(25)?,
        revision_id: row.get(26)?,
        valid_from: row.get(27)?,
        valid_to: row.get(28)?,
        recorded_at: row.get(29)?,
        temporal_origin: row.get(30)?,
        latest_revision_id: row.get(31)?,
        workspace_id: row.get(32)?,
        org_id: row.get(33)?,
        fts_rowid: if with_rowid { row.get(34)? } else { None },
    })
}

/// 저장된 시각 → UTC. 저장소가 적는 꼴은 늘 읽히지만, 못 읽으면 열린 끝(None)이 아니라 `Invalid` 다 — 구간을 무한으로 잘못 읽지 않게.
fn stored_time(text: Option<&str>) -> Result<Option<DateTime<Utc>>> {
    match text {
        None => Ok(None),
        Some(t) => parse_db_time(t).map(Some).ok_or_else(|| MemoryError::Invalid(format!("unreadable time in the memory database: {t}"))),
    }
}

/// 지금 유효한 판(`revisions.current`) — 닫히지 않았고 사건 구간이 지금을 품는다. 항목의 지금은 `max(now, 마지막 recorded_at)` 이다.
const CURRENT: &str = "R.invalidated_at IS NULL \
AND (R.valid_from IS NULL OR R.valid_from <= :now OR R.valid_from <= (SELECT max(N.recorded_at) FROM memory_revisions N WHERE N.memory_id = R.memory_id)) \
AND (R.valid_to IS NULL OR (:now < R.valid_to AND (SELECT max(N.recorded_at) FROM memory_revisions N WHERE N.memory_id = R.memory_id) < R.valid_to))";

/// 같은 파일을 파이썬과 함께 쓰는 저장소. 연결 하나를 잠금으로 나눠 쓴다(쓰기는 `BEGIN IMMEDIATE`).
pub struct MemoryStore {
    conn: Mutex<Connection>,
    clock: Box<dyn Fn() -> DateTime<Utc> + Send + Sync>,
}

impl MemoryStore {
    pub fn open(path: &Path) -> Result<Self> {
        Self::open_with_clock(path, Box::new(Utc::now))
    }

    /// 시계를 갈아 끼울 수 있는 열기 — 시험이 시간 축(사건 구간 · 시스템 시각)을 못 박는 자리다.
    pub fn open_with_clock(path: &Path, clock: Box<dyn Fn() -> DateTime<Utc> + Send + Sync>) -> Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|e| MemoryError::Schema(e.to_string()))?;
        }
        let conn = Connection::open(path)?;
        conn.busy_timeout(std::time::Duration::from_millis(BUSY_MS))?;
        conn.pragma_update(None, "foreign_keys", "ON")?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        let store = MemoryStore { conn: Mutex::new(conn), clock };
        store.ensure_schema()?;
        Ok(store)
    }

    fn now(&self) -> DateTime<Utc> {
        (self.clock)()
    }

    fn conn(&self) -> std::sync::MutexGuard<'_, Connection> {
        self.conn.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// 새 파일이면 마이그레이션이 지은 꼴을 그대로 세우고 판을 찍는다. 있는 파일이면 필요한 표 · 칸이 다 있는지만 잰다.
    fn ensure_schema(&self) -> Result<()> {
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let tables: i64 = tx.query_row(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name IN ('alembic_version', 'memory_entries')",
            [],
            |r| r.get(0),
        )?;
        if tables == 0 {
            tx.execute_batch(SCHEMA)?;
            let head = SCHEMA.lines().next().and_then(|l| l.strip_prefix("-- alembic head: ")).unwrap_or("").trim();
            tx.execute("INSERT INTO alembic_version (version_num) VALUES (?1)", [head])?;
            tx.commit()?;
            return Ok(());
        }
        for (table, columns) in REQUIRED {
            let mut stmt = tx.prepare(&format!("PRAGMA table_info({table})"))?;
            let have: Vec<String> = stmt.query_map([], |r| r.get::<_, String>(1))?.collect::<rusqlite::Result<_>>()?;
            if have.is_empty() {
                return Err(MemoryError::Schema(format!("table {table} is missing")));
            }
            if let Some(col) = columns.iter().find(|c| !have.iter().any(|h| h == *c)) {
                return Err(MemoryError::Schema(format!("column {table}.{col} is missing")));
            }
        }
        tx.commit()?;
        Ok(())
    }

    /// 이 파일의 마이그레이션 판(`alembic_version`).
    pub fn schema_version(&self) -> Result<Option<String>> {
        Ok(self.conn().query_row("SELECT version_num FROM alembic_version", [], |r| r.get(0)).optional()?)
    }

    fn keys(caller: &Caller, req: &WriteRequest) -> Result<(Option<String>, Option<String>, Option<String>)> {
        match req.scope {
            Scope::Personal => {
                if req.owner_agent_id.is_some() {
                    return invalid("owner_agent_id belongs to agent memory — use scope agent");
                }
                Ok((caller.owner_id.clone(), None, None))
            }
            Scope::Task => {
                if req.owner_agent_id.is_some() {
                    return invalid("owner_agent_id belongs to agent memory — use scope agent");
                }
                let task = req.task_id.clone().or_else(|| caller.primary_task());
                let Some(task) = task else { return invalid("task memory needs a task_id") };
                if caller.agent && is_delegated_task(&task) {
                    return Err(MemoryError::Denied("Use the Nabla backend for delegated Task memory access".into()));
                }
                if caller.agent && !caller.task_ids.contains(&task) {
                    return Err(MemoryError::Denied("This session is not bound to that task".into()));
                }
                Ok((None, Some(task), None))
            }
            Scope::Agent => {
                if req.task_id.is_some() {
                    return Err(MemoryError::Denied("task_id belongs to task memory — use scope task".into()));
                }
                let requested = check_owner_agent_id(req.owner_agent_id.as_deref(), !caller.agent)?;
                let owner_agent = if caller.agent {
                    let Some(mine) = caller.canonical_agent_id() else {
                        return Err(MemoryError::Denied("This agent has no canonical agent id for agent memory".into()));
                    };
                    if let Some(ref want) = requested
                        && want != mine
                    {
                        return Err(MemoryError::NotFound);
                    }
                    mine.to_owned()
                } else {
                    requested.ok_or_else(|| MemoryError::Invalid("owner_agent_id is required for agent memory".into()))?
                };
                Ok((caller.owner_id.clone(), None, Some(owner_agent)))
            }
        }
    }

    fn commit_time(tx: &Transaction, memory_id: &str, now: DateTime<Utc>) -> Result<DateTime<Utc>> {
        let last: Option<String> =
            tx.query_row("SELECT max(recorded_at) FROM memory_revisions WHERE memory_id = ?1", [memory_id], |r| r.get(0))?;
        Ok(match last.as_deref().and_then(parse_db_time) {
            Some(last) if now <= last => last + Duration::microseconds(1),
            _ => now,
        })
    }

    fn append_revision(
        tx: &Transaction,
        memory_id: &str,
        payload: Payload<'_>,
        valid: (Option<String>, Option<String>),
        stamp: &Stamp<'_>,
        origin: &str,
        supersedes: Option<&str>,
    ) -> Result<String> {
        let revision_id = format!("rev_{}", uuid::Uuid::new_v4().simple());
        let Payload { body, hash, status, tags, importance } = payload;
        let caller = stamp.caller;
        tx.execute(
            "INSERT INTO memory_revisions (revision_id, memory_id, version, body, body_hash, status, tags, importance, valid_from, valid_to, \
             recorded_at, invalidated_at, temporal_origin, operation, supersedes_revision_id, by_agent, by_user, connection, session_id, run_id) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, NULL, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19)",
            params![
                revision_id, memory_id, stamp.version, body, hash, status, py_json_list(tags), importance, valid.0, valid.1,
                db_time(stamp.at), origin, stamp.operation, supersedes,
                caller.agent.then(|| caller.agent_id.clone()).flatten(), caller.owner_id, caller.connection, caller.session_id, caller.run_id
            ],
        )?;
        Ok(revision_id)
    }

    /// 같은 사건 구간 그대로 값만 바꾼 새 판(`revisions.snapshot`) — 옛 판을 그 시각에 닫고 바꾼 값으로 새 판을 더한다.
    fn snapshot(tx: &Transaction, revision_id: &str, stamp: &Stamp<'_>, changes: Changes<'_>) -> Result<String> {
        type Old = (String, Option<String>, Option<String>, String, String, f64, Option<String>, Option<String>, String);
        let old: Old = tx.query_row(
            "SELECT memory_id, body, body_hash, status, tags, importance, valid_from, valid_to, temporal_origin FROM memory_revisions WHERE revision_id = ?1",
            [revision_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?, r.get(6)?, r.get(7)?, r.get(8)?)),
        )?;
        tx.execute(
            "UPDATE memory_revisions SET invalidated_at = ?1 WHERE revision_id = ?2 AND invalidated_at IS NULL",
            params![db_time(stamp.at), revision_id],
        )?;
        let old_tags = parse_tags(&old.4);
        let payload = Payload {
            body: &old.1,
            hash: &old.2,
            status: changes.status.unwrap_or(&old.3),
            tags: changes.tags.unwrap_or(&old_tags),
            importance: changes.importance.unwrap_or(old.5),
        };
        Self::append_revision(tx, &old.0, payload, (old.6, old.7), stamp, &old.8, Some(revision_id))
    }

    /// 시스템에서 닫히지 않은 판 — 사건 시작 순(시작을 모르면 맨 앞), 같으면 판 id 순(`revisions.live`).
    fn live_revisions(tx: &Transaction, memory_id: &str) -> Result<Vec<LiveRevision>> {
        let mut stmt = tx.prepare(
            "SELECT revision_id, status, valid_from, valid_to, supersedes_revision_id FROM memory_revisions WHERE memory_id = ?1 AND invalidated_at IS NULL \
             ORDER BY coalesce(valid_from, ''), revision_id",
        )?;
        let rows = stmt
            .query_map([memory_id], |r| {
                Ok(LiveRevision { id: r.get(0)?, status: r.get(1)?, valid_from: r.get(2)?, valid_to: r.get(3)?, supersedes: r.get(4)? })
            })?
            .collect::<rusqlite::Result<_>>()?;
        Ok(rows)
    }

    /// 지금 유효한 판의 id(`revisions.visible`) — 시스템 시각이 가장 늦은 것.
    fn visible(tx: &Transaction, memory_id: &str, now: DateTime<Utc>) -> Result<Option<String>> {
        let sql = format!(
            "SELECT R.revision_id FROM memory_revisions R WHERE R.memory_id = :id AND {CURRENT} ORDER BY R.recorded_at DESC LIMIT 1"
        );
        Ok(tx.query_row(&sql, rusqlite::named_params! {":id": memory_id, ":now": db_time(now)}, |r| r.get(0)).optional()?)
    }

    /// 항목 하나의 지금 모습(`store._shown`). 지금 유효한 판이 없으면 마지막에 낸 판으로 메우지 않는다 — 예약한 미래 판이 앞당겨 보이지 않게.
    fn head(tx: &Transaction, memory_id: &str, now: DateTime<Utc>) -> Result<Option<Head>> {
        let sql = format!(
            "SELECT {HEAD_COLUMNS} FROM memory_entries E LEFT JOIN memory_revisions R ON R.revision_id = \
             (SELECT R.revision_id FROM memory_revisions R WHERE R.memory_id = E.id AND {CURRENT} ORDER BY R.recorded_at DESC LIMIT 1) \
             WHERE E.id = :id"
        );
        Ok(tx.query_row(&sql, rusqlite::named_params! {":id": memory_id, ":now": db_time(now)}, |r| head_of(r, false)).optional()?)
    }

    /// 상태를 바꿀 판(`store._revision_to_change`) — 지금 유효한 판, 없으면 마지막에 낸 판.
    fn revision_to_change(head: &Head) -> Result<String> {
        head.revision_id.clone().or_else(|| head.latest_revision_id.clone()).ok_or(MemoryError::NotFound)
    }

    /// 읽기의 권리(`ScopePolicy.require_read`) — 개인 기억은 주인만, 과제 기억은 사람은 모두 · 에이전트는 묶인 과제의 자리 없는 행만,
    /// 에이전트 기억은 주인 또는 동일 `owner_agent_id` 만 읽으며 거절 시 존재를 숨긴다(404 `NotFound`).
    fn require_access(caller: &Caller, head: &Head) -> Result<()> {
        match head.scope.as_str() {
            "personal" if head.owner_id == caller.owner_id => Ok(()),
            "task" if caller.agent && head.task_id.as_deref().is_some_and(is_delegated_task) => Err(MemoryError::NotFound),
            "task" if !caller.agent
                || (head
                    .task_id
                    .as_ref()
                    .is_some_and(|t| caller.task_ids.contains(t))
                    && head.workspace_id.is_none()) =>
            {
                Ok(())
            }
            "agent" => {
                let ok = head.owner_id == caller.owner_id
                    && (!caller.agent
                        || (head.owner_agent_id.is_some()
                            && head.owner_agent_id.as_deref() == caller.canonical_agent_id()
                            && head.workspace_id.is_none()));
                if ok { Ok(()) } else { Err(MemoryError::NotFound) }
            }
            _ => Err(MemoryError::Denied("This caller cannot read that memory".into())),
        }
    }

    /// 교체 · 잊기의 권리(`store._may_change` · `ScopePolicy.can_forget`, D545) — 읽을 수 있는 사람은 고친다. 에이전트는 사람이 확정한 판이 하나도
    /// 살아 있지 않은(아직 발효되지 않은 예약도 센다) 자기 후보만 고친다. `agent` 범위는 하네스(`by_agent`)가 바뀌어도 같은 `owner_agent_id` 가 자기 미확정
    /// 항목을 고칠 수 있다.
    fn may_change(tx: &Transaction, caller: &Caller, head: &Head) -> Result<bool> {
        if !caller.agent {
            return Ok(true);
        }
        let confirmed: bool = tx.query_row(
            "SELECT EXISTS (SELECT 1 FROM memory_revisions WHERE memory_id = ?1 AND invalidated_at IS NULL AND status = 'confirmed')",
            [&head.id],
            |r| r.get(0),
        )?;
        if confirmed || head.head_status != "inferred" {
            return Ok(false);
        }
        if head.scope == "agent" {
            let owned = head.owner_agent_id.is_some()
                && head.owner_agent_id.as_deref() == caller.canonical_agent_id()
                && head.workspace_id.is_none();
            return Ok(owned);
        }
        let given = |v: &Option<String>| v.as_deref().filter(|s| !s.is_empty()).map(str::to_owned);
        let mine = match given(&caller.connection) {
            Some(connection) => head.connection.as_deref() == Some(connection.as_str()),
            None => given(&caller.agent_id).is_some() && head.by_agent == caller.agent_id && given(&head.connection).is_none(),
        };
        Ok(mine && (head.scope != "task" || head.workspace_id.is_none()))
    }

    /// `after` 뒤의 다음 사건 경계(`revisions.next_boundary`) — 날짜 없는 교체가 미래 예약을 건드리지 않게 그 앞에서 멈춘다.
    fn next_boundary(tx: &Transaction, memory_id: &str, after: DateTime<Utc>) -> Result<Option<DateTime<Utc>>> {
        let mut next: Option<DateTime<Utc>> = None;
        for row in Self::live_revisions(tx, memory_id)? {
            for edge in [stored_time(row.valid_from.as_deref())?, stored_time(row.valid_to.as_deref())?].into_iter().flatten() {
                if edge > after && next.is_none_or(|n| edge < n) {
                    next = Some(edge);
                }
            }
        }
        Ok(next)
    }

    /// 사건 구간 `[start, end)` 에 새 값을 넣는다(`revisions.splice`) — 겹치는 현재 판을 닫고, 겹치지 않는 앞 · 뒤 조각을 같은 값으로 다시 더한다.
    /// 겹치지 않는 판(미래 예약도 여기 든다)은 그대로 둔다. 새 판의 id 를 돌려준다.
    fn splice(
        tx: &Transaction,
        memory_id: &str,
        span: (DateTime<Utc>, Option<DateTime<Utc>>),
        payload: Payload<'_>,
        stamp: &Stamp<'_>,
        origin: &str,
    ) -> Result<String> {
        let (start, end) = span;
        let mut closed: Vec<String> = Vec::new();
        let mut pieces: Vec<(String, Bounds)> = Vec::new();
        for row in Self::live_revisions(tx, memory_id)? {
            let (left, right) = (stored_time(row.valid_from.as_deref())?, stored_time(row.valid_to.as_deref())?);
            let overlaps = right.is_none_or(|r| start < r) && (end.is_none() || left.is_none() || left < end);
            if !overlaps {
                continue;
            }
            closed.push(row.id.clone());
            if left.is_none_or(|l| l < start) {
                pieces.push((row.id.clone(), (left, Some(start))));
            }
            if let Some(end) = end
                && right.is_none_or(|r| end < r)
            {
                pieces.push((row.id, (Some(end), right)));
            }
        }
        for rid in &closed {
            tx.execute(
                "UPDATE memory_revisions SET invalidated_at = ?1 WHERE revision_id = ?2 AND invalidated_at IS NULL",
                params![db_time(stamp.at), rid],
            )?;
        }
        let split = Stamp { at: stamp.at, version: stamp.version, operation: "split", caller: stamp.caller };
        for (rid, (from, to)) in &pieces {
            let (b, h, s, t, i, o): (Option<String>, Option<String>, String, String, f64, String) = tx.query_row(
                "SELECT body, body_hash, status, tags, importance, temporal_origin FROM memory_revisions WHERE revision_id = ?1",
                [rid],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
            )?;
            let tags = parse_tags(&t);
            let piece = Payload { body: &b, hash: &h, status: &s, tags: &tags, importance: i };
            Self::append_revision(tx, memory_id, piece, (from.map(db_time), to.map(db_time)), &split, &o, Some(rid))?;
        }
        let valid = (Some(db_time(start)), end.map(db_time));
        Self::append_revision(tx, memory_id, payload, valid, stamp, origin, closed.last().map(String::as_str))
    }

    /// 항목의 머리 칸을 지금 유효한 판으로 맞춘다(`revisions.project`, 없으면 마지막에 낸 판). 머리는 관리 표시와 옛 독자의 자리이고 읽기의 정본은 판이다.
    fn project(tx: &Transaction, memory_id: &str, now: DateTime<Utc>, latest: &str, version: i64) -> Result<()> {
        let shown = Self::visible(tx, memory_id, now)?.unwrap_or_else(|| latest.to_owned());
        let (body, hash, status, tags, importance): (Option<String>, Option<String>, String, String, f64) =
            tx.query_row("SELECT body, body_hash, status, tags, importance FROM memory_revisions WHERE revision_id = ?1", [&shown], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
            })?;
        let at = db_time(now);
        if body.is_some() {
            tx.execute(
                "UPDATE memory_entries SET latest_revision_id = ?1, version = ?2, updated_at = ?3, last_used_at = ?3, body = ?4, body_hash = ?5, status = ?6, \
                 tags = ?7, importance = ?8 WHERE id = ?9",
                params![latest, version, at, body, hash, status, tags, importance, memory_id],
            )?;
        } else {
            tx.execute(
                "UPDATE memory_entries SET latest_revision_id = ?1, version = ?2, updated_at = ?3, last_used_at = ?3, status = ?4 WHERE id = ?5",
                params![latest, version, at, status, memory_id],
            )?;
        }
        Ok(())
    }

    /// 출처 한 줄(`store._provenance`) — 서버가 찍는다. 과제 칸은 그 쓰기가 일어난 과제(과제 범위면 열쇠, 아니면 호출자가 주로 삼는 과제)다.
    fn insert_source(tx: &Transaction, memory_id: &str, caller: &Caller, task_id: Option<String>, now: DateTime<Utc>) -> Result<()> {
        tx.execute(
            "INSERT INTO memory_sources (memory_id, origin, by_agent, by_user, connection, task_id, session_id, run_id, created_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                memory_id,
                caller.origin(),
                caller.agent.then(|| caller.agent_id.clone()).flatten(),
                caller.owner_id,
                caller.connection,
                task_id.or_else(|| caller.primary_task()),
                caller.session_id,
                caller.run_id,
                db_time(now)
            ],
        )?;
        Ok(())
    }

    /// 기억 하나를 쓴다 — 같은 자리(범위 · 열쇠 · 종류)에 원문 해시가 같은 살아 있는 항목이 있으면 합친다(출처 한 줄 · support · 꼬리표 · 중요도).
    pub fn write(&self, caller: &Caller, req: &WriteRequest) -> Result<Value> {
        let body = check_body(&req.body)?;
        let tags = check_tags(&req.tags)?;
        let kind = req.kind.clone().unwrap_or_else(|| "semantic".into());
        if kind != "semantic" && kind != "episodic" {
            return invalid("kind must be semantic or episodic");
        }
        let importance = req.importance.unwrap_or(0.5);
        if !(0.0..=1.0).contains(&importance) {
            return invalid("importance must be a number from 0 to 1");
        }
        let (owner_id, task_id, owner_agent_id) = Self::keys(caller, req)?;
        let digest = body_hash(&body);
        let now = self.now();
        let status = write_status(caller);
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let same = format!(
            "SELECT E.id FROM memory_entries E JOIN memory_revisions R ON R.memory_id = E.id \
             WHERE E.scope = :scope AND E.kind = :kind AND E.status != 'retired' AND E.purged_at IS NULL AND {CURRENT} \
             AND E.owner_id IS :owner AND E.task_id IS :task AND E.owner_agent_id IS :owner_agent AND E.workspace_id IS NULL AND E.org_id IS NULL AND R.body_hash = :hash \
             ORDER BY E.created_at, E.id LIMIT 1"
        );
        let found: Option<String> = tx
            .query_row(
                &same,
                rusqlite::named_params! {":scope": req.scope.as_str(), ":kind": kind, ":now": db_time(now), ":owner": owner_id,
                ":task": task_id, ":owner_agent": owner_agent_id, ":hash": digest},
                |r| r.get(0),
            )
            .optional()?;
        let result = if let Some(id) = found {
            let target = Self::head(&tx, &id, now)?.ok_or(MemoryError::NotFound)?;
            Self::insert_source(&tx, &id, caller, task_id.clone(), now)?;
            let support: i64 = tx.query_row(
                "SELECT count(DISTINCT coalesce(session_id, 'source:' || CAST(id AS TEXT))) FROM memory_sources WHERE memory_id = ?1",
                [&id],
                |r| r.get(0),
            )?;
            let new_status = if target.status == "inferred" && !caller.agent { "confirmed".to_owned() } else { target.status.clone() };
            let mut merged_tags = target.tags.clone();
            for t in &tags {
                if !merged_tags.contains(t) {
                    merged_tags.push(t.clone());
                }
            }
            merged_tags.truncate(TAGS_MAX);
            let new_importance = target.importance.max(importance);
            let version = target.version + 1;
            let mut revision = target.revision_id.clone().unwrap_or_default();
            if new_status != target.status || merged_tags != target.tags || new_importance != target.importance {
                let at = Self::commit_time(&tx, &id, now)?;
                let stamp = Stamp { at, version, operation: "merge", caller };
                let changes = Changes { status: Some(&new_status), tags: Some(&merged_tags), importance: Some(new_importance) };
                revision = Self::snapshot(&tx, &revision, &stamp, changes)?;
            }
            tx.execute(
                "UPDATE memory_entries SET support = ?1, status = ?2, tags = ?3, importance = ?4, updated_at = ?5, last_used_at = ?5, version = ?6, \
                 latest_revision_id = ?7 WHERE id = ?8",
                params![support, new_status, py_json_list(&merged_tags), new_importance, db_time(now), version, revision, id],
            )?;
            let mut out = json!({"id": id, "scope": target.scope, "status": new_status, "merged": true, "support": support, "task_id": target.task_id,
                                 "revision_id": revision});
            if let Some(oa) = target.owner_agent_id.as_deref() {
                out["owner_agent_id"] = json!(oa);
            }
            out
        } else {
            let id = format!("mem_{}", uuid::Uuid::new_v4().simple());
            tx.execute(
                "INSERT INTO memory_entries (id, scope, owner_id, task_id, owner_agent_id, workspace_id, org_id, kind, status, body, body_hash, tags, importance, support, \
                 origin, by_agent, by_user, connection, session_id, run_id, version, created_at, updated_at) \
                 VALUES (?1, ?2, ?3, ?4, ?5, NULL, NULL, ?6, ?7, ?8, ?9, ?10, ?11, 1, ?12, ?13, ?14, ?15, ?16, ?17, 1, ?18, ?18)",
                params![id, req.scope.as_str(), owner_id, task_id, owner_agent_id, kind, status, body, digest, py_json_list(&tags), importance,
                        caller.origin(), caller.agent.then(|| caller.agent_id.clone()).flatten(), caller.owner_id, caller.connection,
                        caller.session_id, caller.run_id, db_time(now)],
            )?;
            Self::insert_source(&tx, &id, caller, task_id.clone(), now)?;
            let (body, digest) = (Some(body.clone()), Some(digest.clone()));
            let payload = Payload { body: &body, hash: &digest, status, tags: &tags, importance };
            let stamp = Stamp { at: now, version: 1, operation: "add", caller };
            let revision = Self::append_revision(&tx, &id, payload, (Some(db_time(now)), None), &stamp, "write_time", None)?;
            tx.execute("UPDATE memory_entries SET latest_revision_id = ?1 WHERE id = ?2", params![revision, id])?;
            let mut out = json!({"id": id, "scope": req.scope.as_str(), "status": status, "merged": false, "support": 1, "task_id": task_id,
                                 "revision_id": revision});
            if let Some(oa) = owner_agent_id.as_deref() {
                out["owner_agent_id"] = json!(oa);
            }
            out
        };
        tx.commit()?;
        Ok(result)
    }

    /// 본문 바꾸기(`store._write_replace` 의 날짜 없는 `change`) — 저장한 때부터 다음 사건 경계까지 새 판을 넣는다(`revisions.splice`). 앞 구간은
    /// 옛 값으로 남아 그때의 관점이 지켜지고, 미래 예약은 그 경계에서 멈춰 그대로 남는다. 사람 또는 자기 후보만 바꾼다(`may_change`).
    /// `expected_version` 이 지금 판이 아니면 `Conflict`(409, 지금 판을 싣는다)다. 지금 보이는 본문과 같으면 아무것도 쓰지 않는다(`changed: false`).
    pub fn replace(&self, caller: &Caller, memory_id: &str, body: &str, expected_version: i64) -> Result<Value> {
        let body = check_body(body)?;
        let digest = body_hash(&body);
        let now = self.now();
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let head = Self::head(&tx, memory_id, now)?.ok_or(MemoryError::NotFound)?;
        Self::require_access(caller, &head)?;
        if !Self::may_change(&tx, caller, &head)? {
            return Err(MemoryError::Denied(CHANGE_REFUSAL.into()));
        }
        if head.purged_at.is_some() || head.head_status == "retired" {
            return invalid("A retired memory cannot be replaced. Restore it first");
        }
        if head.version != expected_version {
            return Err(MemoryError::Conflict {
                detail: "This memory has changed since you read it. Read it again".into(),
                current_version: head.version,
            });
        }
        let answer = |status: &str, changed: bool, version: i64, revision: &str| {
            let mut out = json!({"id": head.id, "scope": head.scope, "status": status, "merged": false, "changed": changed, "support": head.support,
                                 "task_id": head.task_id, "version": version, "revision_id": revision});
            if let Some(oa) = head.owner_agent_id.as_deref() {
                out["owner_agent_id"] = json!(oa);
            }
            out
        };
        if let Some(shown) = head.revision_id.as_deref().filter(|_| head.body_hash.as_deref() == Some(digest.as_str())) {
            return Ok(answer(&head.head_status, false, head.version, shown));
        }
        // 이어받는 꼬리표 · 중요도는 지금 보이는 판의 것이다 — 보이는 판이 없으면 마지막에 낸 판의 것
        let base = Self::revision_to_change(&head)?;
        let (tags, importance): (String, f64) =
            tx.query_row("SELECT tags, importance FROM memory_revisions WHERE revision_id = ?1", [&base], |r| Ok((r.get(0)?, r.get(1)?)))?;
        let tags = parse_tags(&tags);
        let at = Self::commit_time(&tx, memory_id, now)?;
        let version = head.version + 1;
        let status = write_status(caller);
        let end = Self::next_boundary(&tx, memory_id, at)?;
        let (new_body, new_hash) = (Some(body), Some(digest));
        let payload = Payload { body: &new_body, hash: &new_hash, status, tags: &tags, importance };
        let stamp = Stamp { at, version, operation: "replace", caller };
        let revision = Self::splice(&tx, memory_id, (at, end), payload, &stamp, "write_time")?;
        Self::project(&tx, memory_id, now, &revision, version)?;
        Self::insert_source(&tx, memory_id, caller, head.task_id.clone(), now)?;
        let out = answer(status, true, version, &revision);
        tx.commit()?;
        Ok(out)
    }

    /// 사람의 확정 · 폐기(소프트 삭제) · 되살리기. 에이전트는 상태를 바꾸지 못한다(D157).
    pub fn set_status(&self, caller: &Caller, memory_id: &str, status: &str) -> Result<Value> {
        if caller.agent {
            return Err(MemoryError::Denied("Only a person can confirm, retire or restore a memory".into()));
        }
        if !matches!(status, "confirmed" | "retired" | "inferred") {
            return invalid("status must be confirmed, retired or inferred (restore)");
        }
        let now = self.now();
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let head = Self::head(&tx, memory_id, now)?.ok_or(MemoryError::NotFound)?;
        Self::require_access(caller, &head)?;
        let retired_long_ago =
            head.retired_at.as_deref().and_then(parse_db_time).is_some_and(|t| now - t > Duration::days(PURGE_RETIRED_DAYS));
        if head.purged_at.is_some() || (head.head_status == "retired" && status == "inferred" && retired_long_ago) {
            return invalid("This memory was retired more than 30 days ago and can no longer be restored");
        }
        if head.head_status == status {
            let out = entry_json(&head, now);
            tx.commit()?;
            return Ok(out);
        }
        let allowed: &[&str] = match status {
            "confirmed" => &["inferred"],
            "retired" => &["inferred", "confirmed"],
            _ => &["retired"],
        };
        if !allowed.contains(&head.head_status.as_str()) {
            return invalid(format!("A {} memory cannot become {status}", head.head_status));
        }
        let version = head.version + 1;
        let target = Self::revision_to_change(&head)?;
        let at = Self::commit_time(&tx, memory_id, now)?;
        let stamp = Stamp { at, version, operation: "status", caller };
        let revision = Self::snapshot(&tx, &target, &stamp, Changes { status: Some(status), ..Default::default() })?;
        for row in Self::live_revisions(&tx, memory_id)? {
            if row.id == revision {
                continue;
            }
            let open_ended = row.valid_to.as_deref().and_then(parse_db_time).is_none_or(|t| t > at);
            if status == "retired" && row.status != "retired" && open_ended {
                Self::snapshot(&tx, &row.id, &stamp, Changes { status: Some("retired"), ..Default::default() })?;
            } else if head.head_status == "retired" && row.status == "retired" {
                let before: Option<String> = match row.supersedes {
                    Some(s) => tx.query_row("SELECT status FROM memory_revisions WHERE revision_id = ?1", [s], |r| r.get(0)).optional()?,
                    None => None,
                };
                let back = before.filter(|b| b == "inferred" || b == "confirmed").unwrap_or_else(|| status.to_owned());
                Self::snapshot(&tx, &row.id, &stamp, Changes { status: Some(&back), ..Default::default() })?;
            }
        }
        if status == "retired" {
            tx.execute(
                "UPDATE memory_entries SET status = 'retired', retired_at = ?1, retired_reason = 'person', updated_at = ?1, version = ?2, \
                 latest_revision_id = ?3 WHERE id = ?4",
                params![db_time(now), version, revision, memory_id],
            )?;
        } else {
            tx.execute(
                "UPDATE memory_entries SET status = ?1, retired_at = NULL, retired_reason = NULL, last_used_at = ?2, updated_at = ?2, version = ?3, \
                 latest_revision_id = ?4 WHERE id = ?5",
                params![status, db_time(now), version, revision, memory_id],
            )?;
        }
        let out = Self::head(&tx, memory_id, at)?.map(|h| entry_json(&h, now));
        tx.commit()?;
        out.ok_or(MemoryError::NotFound)
    }

    /// 잊기 — 항목을 지운다. 판 · 출처 · 색인은 외래 키 CASCADE 와 FTS 트리거가 함께 지운다. 교체와 같은 권리다(`may_change`).
    pub fn forget(&self, caller: &Caller, memory_id: &str) -> Result<Value> {
        let now = self.now();
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let head = Self::head(&tx, memory_id, now)?.ok_or(MemoryError::NotFound)?;
        Self::require_access(caller, &head)?;
        if !Self::may_change(&tx, caller, &head)? {
            return Err(MemoryError::Denied(CHANGE_REFUSAL.into()));
        }
        tx.execute("DELETE FROM memory_entries WHERE id = ?1", [memory_id])?;
        tx.commit()?;
        let mut out = json!({"id": head.id, "scope": head.scope, "status": head.head_status, "forgotten": true, "task_id": head.task_id});
        if let Some(oa) = head.owner_agent_id.as_deref() {
            out["owner_agent_id"] = json!(oa);
        }
        Ok(out)
    }

    pub fn read(&self, caller: &Caller, memory_id: &str) -> Result<Value> {
        let now = self.now();
        let mut conn = self.conn();
        let tx = conn.transaction()?;
        let head = Self::head(&tx, memory_id, now)?.ok_or(MemoryError::NotFound)?;
        Self::require_access(caller, &head)?;
        Ok(entry_json(&head, now))
    }

    fn filters(caller: &Caller, q: &SearchQuery, binds: &mut Vec<SqlValue>) -> Result<Vec<String>> {
        let scopes = if q.scopes.is_empty() { vec![Scope::Personal, Scope::Task, Scope::Agent] } else { q.scopes.clone() };
        let statuses: Vec<String> = if q.statuses.is_empty() { vec!["inferred".into(), "confirmed".into()] } else { q.statuses.clone() };
        if statuses.iter().any(|s| !matches!(s.as_str(), "inferred" | "confirmed" | "retired")) {
            return invalid("status filter takes inferred, confirmed and retired");
        }
        let push = |binds: &mut Vec<SqlValue>, v: SqlValue| {
            binds.push(v);
            format!("?{}", binds.len())
        };
        let mut access: Vec<String> = Vec::new();
        for scope in scopes {
            match scope {
                Scope::Personal => {
                    let owner = push(binds, caller.owner_id.clone().map(SqlValue::Text).unwrap_or(SqlValue::Null));
                    access.push(format!("(E.scope = 'personal' AND E.owner_id IS {owner})"));
                }
                Scope::Task if !caller.agent => access.push("(E.scope = 'task')".into()),
                Scope::Task => {
                    let allowed: Vec<&String> = caller.task_ids.iter().filter(|t| !is_delegated_task(t)).collect();
                    if !allowed.is_empty() {
                        let marks: Vec<String> = allowed.iter().map(|t| push(binds, SqlValue::Text((*t).clone()))).collect();
                        // 자리(Workspace)가 없는 세션은 자리 없는 행만 읽는다(`TaskPolicy.read_clause`). 위임 Task(`task_<32hex>`)는 fail-closed.
                        access.push(format!("(E.scope = 'task' AND E.task_id IN ({}) AND E.workspace_id IS NULL)", marks.join(", ")));
                    }
                }
                Scope::Agent if !caller.agent => {
                    let owner = push(binds, caller.owner_id.clone().map(SqlValue::Text).unwrap_or(SqlValue::Null));
                    access.push(format!("(E.scope = 'agent' AND E.owner_id IS {owner})"));
                }
                Scope::Agent => {
                    if let Some(mine) = caller.canonical_agent_id() {
                        let owner = push(binds, caller.owner_id.clone().map(SqlValue::Text).unwrap_or(SqlValue::Null));
                        let agent_mark = push(binds, SqlValue::Text(mine.to_owned()));
                        access.push(format!(
                            "(E.scope = 'agent' AND E.owner_id IS {owner} AND E.owner_agent_id = {agent_mark} AND E.workspace_id IS NULL)"
                        ));
                    }
                }
            }
        }
        let mut out = vec![if access.is_empty() { "0".to_owned() } else { format!("({})", access.join(" OR ")) }];
        let live: Vec<&String> = statuses.iter().filter(|s| *s != "retired").collect();
        let mut wanted: Vec<String> = Vec::new();
        if !live.is_empty() {
            let marks: Vec<String> = live.iter().map(|s| push(binds, SqlValue::Text((*s).clone()))).collect();
            wanted.push(format!("(E.status != 'retired' AND R.status IN ({}))", marks.join(", ")));
        }
        if statuses.iter().any(|s| s == "retired") {
            wanted.push("E.status = 'retired'".into());
        }
        out.push(format!("({})", wanted.join(" OR ")));
        out.push("E.purged_at IS NULL".into());
        out.push(CURRENT.replace(":now", "?1"));
        if !q.kinds.is_empty() {
            if q.kinds.iter().any(|k| k != "semantic" && k != "episodic") {
                return invalid("kind must be semantic or episodic");
            }
            let marks: Vec<String> = q.kinds.iter().map(|k| push(binds, SqlValue::Text(k.clone()))).collect();
            out.push(format!("E.kind IN ({})", marks.join(", ")));
        }
        if let Some(task) = &q.task_id {
            out.push(format!("E.task_id = {}", push(binds, SqlValue::Text(task.clone()))));
        }
        if let Some(owner_agent) = check_owner_agent_id(q.owner_agent_id.as_deref(), false)? {
            out.push(format!("E.owner_agent_id = {}", push(binds, SqlValue::Text(owner_agent))));
        }
        if let Some(agent) = &q.agent {
            let a = push(binds, SqlValue::Text(agent.clone()));
            out.push(format!(
                "(E.by_agent = {a} OR E.connection = {a} OR EXISTS (SELECT 1 FROM memory_sources S WHERE S.memory_id = E.id AND (S.by_agent = {a} OR S.connection = {a})))"
            ));
        }
        for tag in &q.tags {
            let t = push(binds, SqlValue::Text(tag.clone()));
            out.push(format!("EXISTS (SELECT 1 FROM json_each(R.tags) WHERE value = {t})"));
        }
        if let Some(since) = q.since {
            out.push(format!("E.created_at >= {}", push(binds, SqlValue::Text(db_time(since)))));
        }
        if let Some(until) = q.until {
            out.push(format!("E.created_at < {}", push(binds, SqlValue::Text(db_time(until)))));
        }
        Ok(out)
    }

    fn keyword(conn: &Connection, filters: &[String], binds: &[SqlValue], matched: &str, limit: usize) -> Result<Vec<Head>> {
        let mut all = binds.to_vec();
        all.push(SqlValue::Text(matched.to_owned()));
        let m = all.len();
        let sql = format!(
            "SELECT {HEAD_COLUMNS}, F.rowid FROM memory_entries E JOIN memory_revisions R ON R.memory_id = E.id \
             JOIN memory_revision_fts F ON F.revision_id = R.revision_id WHERE {} AND memory_revision_fts MATCH ?{m} \
             ORDER BY bm25(memory_revision_fts), E.updated_at DESC, E.id LIMIT {limit}",
            filters.join(" AND ")
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(all.iter()), |r| head_of(r, true))?.collect::<rusqlite::Result<_>>()?;
        Ok(rows)
    }

    /// 키워드(FTS5 BM25) 검색 — 검색어가 없으면 최근 순. 한국어 질의는 조사 변형으로 찾은 후보를 더해 맞은 낱말 수로 다시 줄 세운다.
    pub fn search(&self, caller: &Caller, q: &SearchQuery) -> Result<Value> {
        let limit = q.limit.unwrap_or(10).clamp(1, SEARCH_LIMIT_MAX);
        let now = self.now();
        let mut binds = vec![SqlValue::Text(db_time(now))];
        let filters = Self::filters(caller, q, &mut binds)?;
        let conn = self.conn();
        let text = py_strip(&q.text).to_owned();
        let (mode, rows) = if text.is_empty() {
            let sql = format!(
                "SELECT {HEAD_COLUMNS} FROM memory_entries E JOIN memory_revisions R ON R.memory_id = E.id WHERE {} ORDER BY E.updated_at DESC LIMIT {limit}",
                filters.join(" AND ")
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows: Vec<Head> =
                stmt.query_map(params_from_iter(binds.iter()), |r| head_of(r, false))?.collect::<rusqlite::Result<_>>()?;
            ("recent", rows)
        } else {
            ("keyword", Self::keyword_recall(&conn, &filters, &binds, &text, limit)?)
        };
        Ok(json!({"mode": mode, "semantic": null, "results": rows.iter().map(|h| entry_json(h, now)).collect::<Vec<_>>()}))
    }

    fn keyword_recall(conn: &Connection, filters: &[String], binds: &[SqlValue], text: &str, limit: usize) -> Result<Vec<Head>> {
        let terms = korean_recall_terms(text);
        let extra: std::collections::BTreeSet<String> =
            terms.iter().flat_map(|(exact, variants)| variants.difference(exact).cloned()).collect();
        let Some(matched) = fts_match(text) else { return Ok(Vec::new()) };
        if extra.is_empty() {
            return Self::keyword(conn, filters, binds, &matched, limit);
        }
        let mut rows = Self::keyword(conn, filters, binds, &matched, CANDIDATES)?;
        let extra_match = extra.iter().map(|w| format!("\"{w}\"")).collect::<Vec<_>>().join(" OR ");
        for row in Self::keyword(conn, filters, binds, &extra_match, CANDIDATES)? {
            if !rows.iter().any(|r| r.id == row.id) {
                rows.push(row);
            }
        }
        if rows.is_empty() {
            return Ok(rows);
        }
        let rowids: Vec<i64> = rows.iter().filter_map(|r| r.fts_rowid).collect();
        let hits = |words: &std::collections::BTreeSet<String>| -> Result<std::collections::HashSet<i64>> {
            let term = words.iter().map(|w| format!("\"{w}\"")).collect::<Vec<_>>().join(" OR ");
            let marks = (0..rowids.len()).map(|i| format!("?{}", i + 2)).collect::<Vec<_>>().join(", ");
            let sql = format!("SELECT rowid FROM memory_revision_fts WHERE memory_revision_fts MATCH ?1 AND +rowid IN ({marks})");
            let mut values: Vec<SqlValue> = vec![SqlValue::Text(term)];
            values.extend(rowids.iter().map(|r| SqlValue::Integer(*r)));
            let mut stmt = conn.prepare(&sql)?;
            let found = stmt.query_map(params_from_iter(values.iter()), |r| r.get::<_, i64>(0))?.collect::<rusqlite::Result<_>>()?;
            Ok(found)
        };
        let mut covered: std::collections::HashMap<i64, i64> = rowids.iter().map(|r| (*r, 0)).collect();
        let mut exactly = covered.clone();
        for (exact, variants) in &terms {
            let found = hits(variants)?;
            for r in &found {
                *covered.entry(*r).or_default() += 1;
            }
            let exact_found = if !found.is_empty() && variants != exact { hits(exact)? } else { found };
            for r in exact_found {
                *exactly.entry(r).or_default() += 1;
            }
        }
        let key = |h: &Head| {
            let r = h.fts_rowid.unwrap_or_default();
            (-covered.get(&r).copied().unwrap_or(0), -exactly.get(&r).copied().unwrap_or(0))
        };
        rows.sort_by_key(key);
        rows.truncate(limit);
        Ok(rows)
    }

    /// core 블록 쓰기(사람) — 같은 에이전트 · 이름의 블록이 없을 때 새로 만든다. 읽기 시험과 데몬의 씨앗 자리다.
    pub fn create_core_block(&self, caller: &Caller, block: &CoreBlock<'_>) -> Result<Value> {
        let CoreBlock { agent_id, label, body, scope, task_id, position } = *block;
        if caller.agent {
            return Err(MemoryError::Denied("Only a person can create a core block here".into()));
        }
        if label.is_empty() || label.chars().count() > 32 {
            return invalid("label must be 1-32 characters");
        }
        let limit = 2000i64;
        if body.chars().count() as i64 > limit {
            return invalid(format!("A core block holds at most {limit} characters"));
        }
        let task = if scope == Scope::Task { task_id } else { None };
        let key = [caller.owner_id.as_deref().unwrap_or(""), agent_id, scope.as_str(), task.unwrap_or("")].join("|");
        let now = db_time(self.now());
        let block_id = format!("blk_{}", uuid::Uuid::new_v4().simple());
        let mut conn = self.conn();
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        tx.execute(
            "INSERT INTO memory_core_blocks (block_id, partition_key, label, scope, owner_id, agent_id, task_id, mutability, char_limit, position, body, \
             version, written_by_person, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, 'agent_owned', ?8, ?9, ?10, 1, 1, ?11, ?11)",
            params![block_id, key, label, scope.as_str(), caller.owner_id, agent_id, task, limit, position, body, now],
        )?;
        tx.execute(
            "INSERT INTO memory_core_revisions (block_id, version, body, operation, by_user, recorded_at) VALUES (?1, 1, ?2, 'create', ?3, ?4)",
            params![block_id, body, caller.owner_id, now],
        )?;
        tx.commit()?;
        Ok(json!({"id": block_id, "label": label, "version": 1}))
    }

    /// 에이전트 세션이 읽을 core 블록 — 사람이 정한 순서(position · label). 주인이 같고, Personal 이거나 세션이 묶인 과제의 블록이다(`core._can_read`).
    pub fn core_blocks(&self, caller: &Caller) -> Result<Vec<Value>> {
        let Some(agent) = caller.agent_id.as_deref() else { return Ok(Vec::new()) };
        let conn = self.conn();
        let mut stmt = conn.prepare(
            "SELECT block_id, label, version, body, scope, owner_id, task_id, partition_key FROM memory_core_blocks WHERE agent_id = ?1 \
             ORDER BY position, label",
        )?;
        let rows = stmt.query_map([agent], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, Option<String>>(5)?,
                r.get::<_, Option<String>>(6)?,
                r.get::<_, String>(7)?,
            ))
        })?;
        let mut out = Vec::new();
        for row in rows {
            let (id, label, version, body, scope, owner, task, partition) = row?;
            let base = [owner.as_deref().unwrap_or(""), agent, scope.as_str(), task.as_deref().unwrap_or("")].join("|");
            let in_personal_place = partition == base;
            let readable = !caller.agent
                || (owner.as_deref().filter(|o| !o.is_empty()) == caller.owner_id.as_deref().filter(|o| !o.is_empty())
                    && in_personal_place
                    && (scope == "personal"
                        || task.as_ref().is_some_and(|t| !is_delegated_task(t) && caller.task_ids.contains(t))));
            if readable {
                out.push(json!({"id": id, "label": label, "version": version, "body": body}));
            }
        }
        Ok(out)
    }
}

/// 항목 하나의 바깥 모양(`MemoryStore._entry`).
fn entry_json(h: &Head, now: DateTime<Utc>) -> Value {
    let used = h.last_used_at.as_deref().or(Some(h.updated_at.as_str())).and_then(parse_db_time);
    let stale = h.status == "confirmed" && used.is_some_and(|u| now - u > Duration::days(STALE_CONFIRMED_DAYS));
    let mut out = json!({
        "id": h.id, "scope": h.scope, "kind": h.kind, "status": h.status,
        "body": if h.purged_at.is_some() { Value::Null } else { json!(h.body) },
        "tags": h.tags, "importance": h.importance, "support": h.support, "task_id": h.task_id, "owner_id": h.owner_id,
        "provenance": {"origin": h.origin, "agent": h.by_agent, "person": h.by_user, "connection": h.connection, "task_id": h.task_id,
                       "session_id": h.session_id, "run_id": h.run_id, "created_at": iso_seconds(Some(&h.created_at))},
        "version": h.version, "created_at": iso_seconds(Some(&h.created_at)), "updated_at": iso_seconds(Some(&h.updated_at)),
        "last_used_at": iso_seconds(h.last_used_at.as_deref()), "stale": stale,
        "revision_id": h.revision_id, "valid_from": iso_exact(h.valid_from.as_deref()), "valid_to": iso_exact(h.valid_to.as_deref()),
        "recorded_at": iso_exact(h.recorded_at.as_deref()), "temporal_origin": h.temporal_origin,
    });
    if h.revision_id.is_none() {
        out["current"] = Value::Bool(false);
    }
    if h.status == "retired" {
        out["retired_at"] = iso_seconds(h.retired_at.as_deref());
        out["retired_reason"] = json!(h.retired_reason);
    }
    if let Some(owner_agent) = h.owner_agent_id.as_deref().filter(|a| !a.is_empty()) {
        out["owner_agent_id"] = json!(owner_agent);
    }
    if let Some(workspace) = h.workspace_id.as_deref().filter(|w| !w.is_empty()) {
        out["workspace_id"] = json!(workspace);
    }
    if let Some(org) = h.org_id.as_deref().filter(|o| !o.is_empty()) {
        out["org_id"] = json!(org);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicI64, Ordering};

    fn store_at(dir: &Path) -> (MemoryStore, Arc<AtomicI64>) {
        store_from(dir, DateTime::from_timestamp_micros(1_795_000_000_000_000).unwrap())
    }

    fn store_from(dir: &Path, start: DateTime<Utc>) -> (MemoryStore, Arc<AtomicI64>) {
        let clock = Arc::new(AtomicI64::new(start.timestamp_micros()));
        let c = clock.clone();
        let store = MemoryStore::open_with_clock(
            &dir.join("memory").join("memory.db"),
            Box::new(move || DateTime::from_timestamp_micros(c.load(Ordering::SeqCst)).unwrap()),
        )
        .unwrap();
        (store, clock)
    }

    fn tick(clock: &AtomicI64, seconds: i64) {
        clock.fetch_add(seconds * 1_000_000, Ordering::SeqCst);
    }

    fn owner() -> Caller {
        Caller::person(Some("owner".into()))
    }

    fn agent(tasks: &[&str]) -> Caller {
        Caller {
            agent: true,
            owner_id: Some("owner".into()),
            agent_id: Some("claude".into()),
            session_id: Some("s1".into()),
            task_ids: tasks.iter().map(|t| t.to_string()).collect(),
            ..Default::default()
        }
    }

    fn write(store: &MemoryStore, caller: &Caller, scope: Scope, body: &str, tags: &[&str], task: Option<&str>) -> Value {
        store
            .write(
                caller,
                &WriteRequest {
                    scope,
                    body: body.into(),
                    kind: None,
                    tags: tags.iter().map(|t| t.to_string()).collect(),
                    importance: None,
                    task_id: task.map(str::to_owned),
                    owner_agent_id: None,
                },
            )
            .unwrap()
    }

    fn search(store: &MemoryStore, caller: &Caller, text: &str) -> Vec<String> {
        let out = store.search(caller, &SearchQuery { text: text.into(), ..Default::default() }).unwrap();
        out["results"].as_array().unwrap().iter().map(|r| r["body"].as_str().unwrap_or("").to_owned()).collect()
    }

    #[test]
    fn a_new_file_gets_the_migrated_schema_and_its_version() {
        let dir = tempfile::tempdir().unwrap();
        let (store, _) = store_at(dir.path());
        let version = store.schema_version().unwrap();
        assert_eq!(version.as_deref(), SCHEMA.lines().next().unwrap().strip_prefix("-- alembic head: "));
        drop(store);
        let (again, _) = store_at(dir.path());
        assert_eq!(again.schema_version().unwrap(), version, "reopening does not rebuild the file");
    }

    #[test]
    fn an_old_file_without_revisions_is_refused_untouched() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("memory.db");
        let conn = Connection::open(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY); INSERT INTO alembic_version VALUES ('0002'); \
                            CREATE TABLE memory_entries (id TEXT PRIMARY KEY);",
        )
        .unwrap();
        drop(conn);
        assert!(matches!(MemoryStore::open(&path), Err(MemoryError::Schema(_))));
    }

    #[test]
    fn search_finds_by_keyword_and_respects_scopes() {
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_at(dir.path());
        write(&store, &owner(), Scope::Personal, "The deploy window opens on Friday at noon", &["ops"], None);
        tick(&clock, 1);
        write(&store, &owner(), Scope::Task, "Rocket nozzle uses ablative liner", &["cad"], Some("task_alpha"));
        tick(&clock, 1);
        write(&store, &owner(), Scope::Task, "Rocket fins are carbon fiber", &[], Some("task_beta"));
        let other = Caller::person(Some("someone-else".into()));
        write(&store, &other, Scope::Personal, "Their deploy notes", &[], None);

        assert_eq!(search(&store, &owner(), "when is the deploy window"), ["The deploy window opens on Friday at noon"]);
        assert_eq!(search(&store, &owner(), "rocket").len(), 2, "a person reads every task");
        assert_eq!(search(&store, &agent(&["task_alpha"]), "rocket"), ["Rocket nozzle uses ablative liner"]);
        assert_eq!(search(&store, &owner(), "rocket -fins"), ["Rocket nozzle uses ablative liner"]);
        let tagged =
            store.search(&owner(), &SearchQuery { text: "rocket".into(), tags: vec!["cad".into()], ..Default::default() }).unwrap();
        assert_eq!(tagged["results"].as_array().unwrap().len(), 1);
        let recent = store.search(&owner(), &SearchQuery { scopes: vec![Scope::Task], ..Default::default() }).unwrap();
        assert_eq!(recent["mode"], "recent");
        assert_eq!(recent["results"][0]["body"], "Rocket fins are carbon fiber");
    }

    #[test]
    fn korean_particles_find_the_same_word() {
        let dir = tempfile::tempdir().unwrap();
        let (store, _) = store_at(dir.path());
        write(&store, &owner(), Scope::Personal, "고양이가 창가에서 잔다", &[], None);
        assert_eq!(search(&store, &owner(), "고양이는"), ["고양이가 창가에서 잔다"]);
    }

    #[test]
    fn the_same_fact_merges_and_a_person_confirms_an_agent_candidate() {
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_at(dir.path());
        let first = write(&store, &agent(&["task_a"]), Scope::Personal, "Prefers metric units", &["units"], None);
        assert_eq!(first["status"], "inferred");
        tick(&clock, 5);
        let second = write(&store, &owner(), Scope::Personal, "  Prefers metric units\r\n", &["style"], None);
        assert_eq!(second["id"], first["id"]);
        assert_eq!(second["merged"], true);
        assert_eq!(second["status"], "confirmed");
        assert_eq!(second["support"], 2);
        let read = store.read(&owner(), first["id"].as_str().unwrap()).unwrap();
        assert_eq!(read["tags"], json!(["units", "style"]));
        assert_eq!(read["version"], 2);
    }

    #[test]
    fn replace_keeps_history_and_retire_hides_then_restore_shows() {
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_at(dir.path());
        let id = write(&store, &owner(), Scope::Personal, "Office is on floor 3", &[], None)["id"].as_str().unwrap().to_owned();
        tick(&clock, 10);
        let replaced = store.replace(&owner(), &id, "Office is on floor 5", 1).unwrap();
        assert_eq!((replaced["changed"].as_bool(), replaced["version"].as_i64()), (Some(true), Some(2)));
        assert_eq!(store.read(&owner(), &id).unwrap()["body"], "Office is on floor 5");
        let same = store.replace(&owner(), &id, "  Office is on floor 5\r\n", 2).unwrap();
        assert_eq!((same["changed"].as_bool(), same["version"].as_i64()), (Some(false), Some(2)), "the same text is no change");
        match store.replace(&owner(), &id, "stale write", 1) {
            Err(MemoryError::Conflict { current_version, .. }) => assert_eq!(current_version, 2, "the conflict names the current version"),
            other => panic!("a stale version is a conflict: {other:?}"),
        }
        assert_eq!(search(&store, &owner(), "floor"), ["Office is on floor 5"]);
        tick(&clock, 10);
        store.set_status(&owner(), &id, "retired").unwrap();
        assert!(search(&store, &owner(), "floor").is_empty(), "a retired memory leaves search");
        let retired =
            store.search(&owner(), &SearchQuery { text: "floor".into(), statuses: vec!["retired".into()], ..Default::default() }).unwrap();
        assert_eq!(retired["results"][0]["status"], "retired");
        tick(&clock, 10);
        store.set_status(&owner(), &id, "inferred").unwrap();
        assert_eq!(search(&store, &owner(), "floor"), ["Office is on floor 5"]);
        assert!(store.set_status(&agent(&[]), &id, "confirmed").is_err(), "an agent cannot confirm");
    }

    #[test]
    fn forget_removes_every_trace_including_the_index() {
        let dir = tempfile::tempdir().unwrap();
        let (store, _) = store_at(dir.path());
        let id = write(&store, &owner(), Scope::Personal, "Temporary secret plan", &[], None)["id"].as_str().unwrap().to_owned();
        store.forget(&owner(), &id).unwrap();
        assert!(search(&store, &owner(), "secret").is_empty());
        let conn = store.conn();
        let left: i64 = conn
            .query_row(
                "SELECT (SELECT count(*) FROM memory_revisions) + (SELECT count(*) FROM memory_sources) + \
                        (SELECT count(*) FROM memory_revision_fts)",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(left, 0);
    }

    #[test]
    fn core_blocks_follow_owner_and_task_binding() {
        let dir = tempfile::tempdir().unwrap();
        let (store, _) = store_at(dir.path());
        let block = |agent_id, label, body, scope, task_id, position| CoreBlock { agent_id, label, body, scope, task_id, position };
        store.create_core_block(&owner(), &block("claude", "persona", "Be concise.", Scope::Personal, None, 0)).unwrap();
        store.create_core_block(&owner(), &block("claude", "task-notes", "Use the CAD rig.", Scope::Task, Some("task_alpha"), 1)).unwrap();
        store.create_core_block(&owner(), &block("codex", "persona", "Other agent.", Scope::Personal, None, 0)).unwrap();
        let labels = |c: &Caller| store.core_blocks(c).unwrap().iter().map(|b| b["label"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
        assert_eq!(labels(&agent(&["task_alpha"])), ["persona", "task-notes"]);
        assert_eq!(labels(&agent(&["task_beta"])), ["persona"]);
        let stranger = Caller { owner_id: Some("someone-else".into()), ..agent(&["task_alpha"]) };
        assert!(labels(&stranger).is_empty());
    }

    /// 파이썬이 적은 행을 그대로 넣는다 — 칸 이름은 행의 열쇠다. FTS 색인은 판을 넣을 때 트리거가 짓는다.
    fn load_python_rows(store: &MemoryStore, tables: &Value) {
        let conn = store.conn();
        for table in ["memory_entries", "memory_revisions", "memory_sources"] {
            for row in tables[table].as_array().unwrap() {
                let row = row.as_object().unwrap();
                let names: Vec<&str> = row.keys().map(String::as_str).collect();
                let marks: Vec<String> = (1..=names.len()).map(|i| format!("?{i}")).collect();
                let values: Vec<SqlValue> = row
                    .values()
                    .map(|v| match v {
                        Value::Null => SqlValue::Null,
                        Value::String(s) => SqlValue::Text(s.clone()),
                        Value::Number(n) if n.is_i64() => SqlValue::Integer(n.as_i64().unwrap()),
                        Value::Number(n) => SqlValue::Real(n.as_f64().unwrap()),
                        other => panic!("unexpected value in the fixture: {other}"),
                    })
                    .collect();
                let sql = format!("INSERT INTO {table} ({}) VALUES ({})", names.join(", "), marks.join(", "));
                conn.execute(&sql, params_from_iter(values.iter())).unwrap();
            }
        }
    }

    fn python_fixture() -> (Value, DateTime<Utc>) {
        let doc: Value = serde_json::from_str(include_str!("../../tests/parity/memory_future.json")).unwrap();
        let t0 = DateTime::parse_from_rfc3339(doc["t0"].as_str().unwrap()).unwrap().with_timezone(&Utc);
        (doc, t0)
    }

    #[test]
    fn a_python_scheduled_version_survives_a_plain_replace_and_takes_effect_on_time() {
        // 파이썬이 T0 에 쓰고 T0+10일부터의 교체를 예약했다(`tests/parity/memory_future.py`). Rust 가 그 사이에 날짜 없이 바꾼다
        let (doc, t0) = python_fixture();
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_from(dir.path(), t0);
        load_python_rows(&store, &doc["tables"]);
        let id = doc["scheduled"]["id"].as_str().unwrap();
        let person = Caller::person(None);
        let body = |store: &MemoryStore| store.read(&person, id).unwrap()["body"].clone();
        assert_eq!(body(&store), "On call is Ada.", "the scheduled version does not show early");
        tick(&clock, 86_400);
        assert_eq!(search(&store, &person, "call"), ["On call is Ada."]);
        let out = store.replace(&person, id, "On call is Cara.", doc["scheduled"]["version"].as_i64().unwrap()).unwrap();
        assert_eq!((out["changed"].as_bool(), out["version"].as_i64()), (Some(true), Some(3)));
        assert_eq!(body(&store), "On call is Cara.");
        assert_eq!(search(&store, &person, "call"), ["On call is Cara."]);
        let scheduled_from =
            db_time(DateTime::parse_from_rfc3339(doc["scheduled"]["valid_from"].as_str().unwrap()).unwrap().with_timezone(&Utc));
        let live: Vec<(String, Option<String>, Option<String>)> = {
            let conn = store.conn();
            let mut stmt = conn
                .prepare("SELECT body, valid_from, valid_to FROM memory_revisions WHERE memory_id = ?1 AND invalidated_at IS NULL ORDER BY coalesce(valid_from, '')")
                .unwrap();
            stmt.query_map([id], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?))).unwrap().collect::<rusqlite::Result<_>>().unwrap()
        };
        let bodies: Vec<&str> = live.iter().map(|(b, _, _)| b.as_str()).collect();
        assert_eq!(bodies, ["On call is Ada.", "On call is Cara.", "On call is Bob."], "the past, the change and the schedule stay apart");
        assert_eq!(live[1].2.as_deref(), Some(scheduled_from.as_str()), "the plain replace stops at the scheduled start");
        assert_eq!(live[2], ("On call is Bob.".into(), Some(scheduled_from.clone()), None), "the scheduled version is untouched");
        tick(&clock, 10 * 86_400);
        assert_eq!(body(&store), "On call is Bob.", "the schedule takes effect on time");
        assert_eq!(search(&store, &person, "call"), ["On call is Bob."]);
    }

    #[test]
    fn a_memory_that_starts_later_has_no_current_body_until_then() {
        let (doc, t0) = python_fixture();
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_from(dir.path(), t0);
        load_python_rows(&store, &doc["tables"]);
        let id = doc["later"]["id"].as_str().unwrap();
        let person = Caller::person(None);
        let early = store.read(&person, id).unwrap();
        assert_eq!(
            (early["body"].clone(), early["current"].clone(), early["revision_id"].clone()),
            (Value::Null, json!(false), Value::Null)
        );
        assert!(search(&store, &person, "office").is_empty(), "search does not find it before it starts");
        tick(&clock, 8 * 86_400);
        let now = store.read(&person, id).unwrap();
        assert_eq!(now["body"], "The new office opens next week.");
        assert!(now.get("current").is_none(), "a current memory carries no current flag");
        assert_eq!(search(&store, &person, "office"), ["The new office opens next week."]);
    }

    #[test]
    fn agents_change_only_their_own_unconfirmed_candidates() {
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_at(dir.path());
        let claude = agent(&["task_a"]);
        let codex = Caller { agent_id: Some("codex".into()), ..agent(&["task_a"]) };
        let denied = |r: Result<Value>| matches!(r, Err(MemoryError::Denied(ref t)) if t == CHANGE_REFUSAL);
        let id = write(&store, &claude, Scope::Personal, "Draft plan A", &[], None)["id"].as_str().unwrap().to_owned();
        tick(&clock, 1);
        assert!(denied(store.replace(&codex, &id, "Codex rewrites it", 1)), "another agent's candidate");
        assert!(denied(store.forget(&codex, &id)));
        let edited = store.replace(&claude, &id, "Draft plan B", 1).unwrap();
        assert_eq!(
            (edited["status"].as_str(), edited["version"].as_i64()),
            (Some("inferred"), Some(2)),
            "an agent's edit stays a candidate"
        );
        tick(&clock, 1);
        let confirmed = store.replace(&owner(), &id, "Plan B, confirmed", 2).unwrap();
        assert_eq!(confirmed["status"], "confirmed", "a person's edit confirms");
        tick(&clock, 1);
        assert!(denied(store.replace(&claude, &id, "Back to a draft", 3)), "a confirmed memory is the person's");
        assert!(denied(store.forget(&claude, &id)));

        let via = Caller { connection: Some("conn_1".into()), ..agent(&["task_a"]) };
        let other = Caller { connection: Some("conn_2".into()), ..agent(&["task_a"]) };
        let noted = write(&store, &via, Scope::Personal, "A note through a connection", &[], None)["id"].as_str().unwrap().to_owned();
        assert!(denied(store.forget(&other, &noted)), "another connection");
        assert!(denied(store.forget(&claude, &noted)), "the same agent id without the connection");
        assert_eq!(store.forget(&via, &noted).unwrap()["forgotten"], true);
        assert_eq!(store.forget(&owner(), &id).unwrap()["status"], "confirmed", "a person forgets what they can read");
    }

    #[test]
    fn agent_scope_isolates_agents_conceals_presence_and_survives_harness_switch() {
        let dir = tempfile::tempdir().unwrap();
        let (store, clock) = store_at(dir.path());
        let grok_on_codex = Caller {
            agent: true,
            owner_id: Some("owner".into()),
            agent_id: Some("codex".into()),
            owner_agent_id: Some("personal:grok-bot".into()),
            session_id: Some("s-codex".into()),
            ..Default::default()
        };
        let grok_on_claude = Caller {
            agent: true,
            owner_id: Some("owner".into()),
            agent_id: Some("claude".into()),
            owner_agent_id: Some("personal:grok-bot".into()),
            session_id: Some("s-claude".into()),
            ..Default::default()
        };
        let codex_self = Caller {
            agent: true,
            owner_id: Some("owner".into()),
            agent_id: Some("codex".into()),
            owner_agent_id: Some("roster:codex".into()),
            session_id: Some("s-other".into()),
            ..Default::default()
        };

        let saved = write(&store, &grok_on_codex, Scope::Agent, "Grok prefers structured triage logs.", &["triage"], None);
        let id = saved["id"].as_str().unwrap().to_owned();
        assert_eq!(saved["owner_agent_id"], "personal:grok-bot");
        let read_by_owner = store.read(&owner(), &id).unwrap();
        assert_eq!(read_by_owner["owner_agent_id"], "personal:grok-bot");
        assert_eq!(read_by_owner["provenance"]["agent"], "codex");

        // Another agent (even the execution harness that wrote it) cannot read, search, replace, or forget it, and gets NotFound.
        assert!(matches!(store.read(&codex_self, &id), Err(MemoryError::NotFound)));
        assert!(matches!(store.replace(&codex_self, &id, "tampered", 1), Err(MemoryError::NotFound)));
        assert!(matches!(store.forget(&codex_self, &id), Err(MemoryError::NotFound)));
        assert!(search(&store, &codex_self, "triage").is_empty());

        // Same canonical agent identity after harness switch can read, search, replace, and forget its own unconfirmed entry.
        assert_eq!(search(&store, &grok_on_claude, "triage"), ["Grok prefers structured triage logs."]);
        tick(&clock, 5);
        let edited = store.replace(&grok_on_claude, &id, "Grok prefers concise triage logs.", 1).unwrap();
        assert_eq!(edited["version"], 2);
        assert_eq!(edited["owner_agent_id"], "personal:grok-bot");
        assert_eq!(store.forget(&grok_on_claude, &id).unwrap()["forgotten"], true);

        // Cross-agent write attempt is concealed as NotFound; agent_id never infers canonical_agent_id.
        let cross_write = WriteRequest {
            scope: Scope::Agent,
            body: "injected".into(),
            kind: None,
            tags: Vec::new(),
            importance: None,
            task_id: None,
            owner_agent_id: Some("personal:grok-bot".into()),
        };
        assert!(matches!(store.write(&codex_self, &cross_write), Err(MemoryError::NotFound)));
        let no_owner_caller = Caller { agent: true, agent_id: Some("personal:grok-bot".into()), ..Default::default() };
        assert!(no_owner_caller.canonical_agent_id().is_none());

        // Delegated task IDs (`task_<32hex>`) are fail-closed for agent callers even when present in `Caller.task_ids`.
        let delegated = format!("task_{}", "a".repeat(32));
        let owner_task_mem = write(&store, &owner(), Scope::Task, "Delegated task secret context", &[], Some(&delegated));
        let task_mem_id = owner_task_mem["id"].as_str().unwrap();
        let agent_with_task = Caller {
            agent: true,
            agent_id: Some("codex".into()),
            owner_agent_id: Some("roster:codex".into()),
            task_ids: vec![delegated.clone()],
            ..Default::default()
        };
        assert!(matches!(
            store.write(&agent_with_task, &WriteRequest {
                scope: Scope::Task,
                body: "nope".into(),
                kind: None,
                tags: Vec::new(),
                importance: None,
                task_id: Some(delegated.clone()),
                owner_agent_id: None,
            }),
            Err(MemoryError::Denied(ref message)) if message.contains("Nabla backend")
        ));
        assert!(matches!(store.read(&agent_with_task, task_mem_id), Err(MemoryError::NotFound)));
        assert!(matches!(store.forget(&agent_with_task, task_mem_id), Err(MemoryError::NotFound)));
        assert!(search(&store, &agent_with_task, "secret context").is_empty());
        store.create_core_block(&owner(), &CoreBlock {
            agent_id: "codex",
            label: "delegated_note",
            body: "Secret core note",
            scope: Scope::Task,
            task_id: Some(&delegated),
            position: 0,
        }).unwrap();
        assert!(store.core_blocks(&agent_with_task).unwrap().is_empty());
    }

    #[test]
    fn tags_and_bodies_are_checked_like_python() {
        assert_eq!(check_tags(&["  Ops ".into(), "ops".into(), "".into()]).unwrap(), ["ops"]);
        assert!(check_tags(&["two words".into()]).is_err());
        assert!(check_body("   ").is_err());
        assert_eq!(normalize(" a\r\nb\r "), "a\nb");
        assert_eq!(py_json_list(&["a".into(), "한".into()]), "[\"a\", \"\\ud55c\"]");
    }
}
