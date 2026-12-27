//! 옮긴 길 — `/api/native/*` 는 이 데몬이 직접 답한다(경계에서 실행 토큰을 이미 쟀다). 무거운 일(run 기록 판독 · SQLite · 해시)은
//! `spawn_blocking` 으로 이벤트 루프 밖에서 돈다. 답의 오류는 `{"detail": …}` 이다(파이썬 판과 같은 꼴, 판 충돌은 `current_version` 도 싣는다).
//!
//! | 길 | 하는 일 |
//! |---|---|
//! | `GET /usage/api-cost` | 에이전트별 API 비용(D488 · D671) — `period` · `start` · `end`. 이 판이 옮기지 않은 길(인덱스 DB · 사용자 끝점)이 켜진 설치면 파이썬의 `/api/usage/api-cost` 로 넘긴다 |
//! | `GET /memory/search` · `POST /memory/entries` · `GET` · `PATCH` · `DELETE /memory/entries/{id}` | 기억(D175), 이 PC 주인으로 |
//! | `POST /engine/verify` | 채팅 엔진 층 대조 |
//! | `GET` · `POST /terminals`, `GET` · `DELETE /terminals/{id}`, `POST …/input` · `…/resize`, `GET …/stream`(WebSocket) | PTY 세션(D107) |

use std::path::PathBuf;
use std::sync::Arc;

use axum::Router;
use axum::extract::ws::{self, WebSocketUpgrade};
use axum::extract::{Path, Query, Request, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use serde::Deserialize;
use serde_json::json;

use nabla_core::engine_verify::{self, LayerError};
use nabla_core::memory_store::{Caller, MemoryError, MemoryStore, Scope, SearchQuery, WriteRequest};
use nabla_core::pty_manager::SpawnSpec;
use nabla_core::usage_ledger::{LocalZone, PeriodQuery, UsageError};

use crate::AppState;

fn detail(status: StatusCode, text: impl Into<String>) -> Response {
    (status, axum::Json(json!({"detail": text.into()}))).into_response()
}

/// 핸들러 밖으로 나가는 실패 — 상태와 영어 한 줄(`{"detail": …}`). `Response` 를 오류로 들고 다니지 않게 작게 둔다.
struct Failure(StatusCode, String);

impl IntoResponse for Failure {
    fn into_response(self) -> Response {
        detail(self.0, self.1)
    }
}

async fn blocking<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> Result<T, Failure> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|_| Failure(StatusCode::INTERNAL_SERVER_ERROR, "The native task stopped unexpectedly".into()))
}

pub async fn health(State(state): State<AppState>) -> Response {
    axum::Json(json!({
        "status": "ok",
        "daemon": "nablad",
        "instance": state.config().instance,
        "version": env!("CARGO_PKG_VERSION"),
        "upstream": state.config().upstream.is_some(),
        "uptime_seconds": state.0.started.elapsed().as_secs(),
    }))
    .into_response()
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/usage/api-cost", get(api_cost))
        .route("/memory/search", get(memory_search))
        .route("/memory/entries", post(memory_write))
        .route("/memory/entries/{id}", get(memory_read).patch(memory_change).delete(memory_forget))
        .route("/engine/verify", post(engine_verify))
        .route("/terminals", get(terminal_list).post(terminal_spawn))
        .route("/terminals/{id}", get(terminal_snapshot).delete(terminal_close))
        .route("/terminals/{id}/input", post(terminal_input))
        .route("/terminals/{id}/resize", post(terminal_resize))
        .route("/terminals/{id}/stream", get(terminal_stream))
        .fallback(|| async { detail(StatusCode::NOT_FOUND, "Not Found") })
}

#[derive(Debug, Deserialize, Default)]
pub struct CostQuery {
    period: Option<String>,
    start: Option<String>,
    end: Option<String>,
}

async fn api_cost(State(state): State<AppState>, req: Request) -> Response {
    if let Some(reason) = state.usage_delegation() {
        // 이 판의 답이 파이썬과 갈리는 설치다 — 같은 질의를 파이썬에 넘긴다(위가 없으면 까닭을 말하고 답하지 않는다)
        if state.config().upstream.is_none() {
            return detail(StatusCode::SERVICE_UNAVAILABLE, format!("{reason}, and no Nabla backend is connected to answer it"));
        }
        let path = format!("/api/usage/api-cost{}", req.uri().query().map(|q| format!("?{q}")).unwrap_or_default());
        return crate::proxy::forward_to(state, req, &path).await;
    }
    let q: CostQuery = match Query::try_from_uri(req.uri()) {
        Ok(Query(q)) => q,
        Err(e) => return detail(StatusCode::BAD_REQUEST, e.body_text()),
    };
    let query = PeriodQuery { period: q.period, start: q.start, end: q.end };
    let result = match blocking(move || state.0.usage.snapshot(&query, LocalZone::System, None)).await {
        Ok(r) => r,
        Err(resp) => return resp.into_response(),
    };
    match result {
        Ok(body) => axum::Json(body).into_response(),
        Err(UsageError::Period(e)) => detail(StatusCode::BAD_REQUEST, e.0),
        Err(UsageError::Registry(e)) => detail(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()),
    }
}

fn memory_store(state: &AppState) -> Result<Arc<MemoryStore>, Failure> {
    let mut slot = state.0.memory.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(store) = slot.as_ref() {
        return Ok(store.clone());
    }
    let path = state.config().root.join("memory").join("memory.db");
    match MemoryStore::open(&path) {
        Ok(store) => {
            let store = Arc::new(store);
            *slot = Some(store.clone());
            Ok(store)
        }
        Err(e) => Err(Failure(StatusCode::SERVICE_UNAVAILABLE, e.to_string())),
    }
}

fn memory_error(e: MemoryError) -> Response {
    match e {
        MemoryError::Invalid(t) => detail(StatusCode::BAD_REQUEST, t),
        MemoryError::Denied(t) => detail(StatusCode::FORBIDDEN, t),
        MemoryError::NotFound => detail(StatusCode::NOT_FOUND, "No such memory"),
        // 판 충돌 — 파이썬 `conflict_response` 와 같은 꼴(부르는 쪽이 다시 읽고 판단하도록 지금 판을 싣는다)
        MemoryError::Conflict { detail, current_version } => {
            (StatusCode::CONFLICT, axum::Json(json!({"detail": detail, "current_version": current_version}))).into_response()
        }
        other => detail(StatusCode::SERVICE_UNAVAILABLE, other.to_string()),
    }
}

/// 이 PC 의 주인 — 한 사람 설치의 사람 쪽 호출자(파이썬 `Caller(kind="human")`, 주인 칸 없음)와 같다.
fn owner() -> Caller {
    Caller::person(None)
}

fn split_list(value: Option<String>) -> Vec<String> {
    value.map(|v| v.split(',').map(|s| s.trim().to_owned()).filter(|s| !s.is_empty()).collect()).unwrap_or_default()
}

#[derive(Debug, Deserialize, Default)]
pub struct SearchParams {
    q: Option<String>,
    scope: Option<String>,
    status: Option<String>,
    kind: Option<String>,
    task_id: Option<String>,
    owner_agent_id: Option<String>,
    agent: Option<String>,
    tag: Option<String>,
    limit: Option<usize>,
}

async fn memory_search(State(state): State<AppState>, Query(p): Query<SearchParams>) -> Response {
    let store = match memory_store(&state) {
        Ok(s) => s,
        Err(r) => return r.into_response(),
    };
    let scopes = match split_list(p.scope).iter().map(|s| Scope::parse(s)).collect::<Result<Vec<_>, _>>() {
        Ok(s) => s,
        Err(e) => return memory_error(e),
    };
    let query = SearchQuery {
        text: p.q.unwrap_or_default(),
        scopes,
        statuses: split_list(p.status),
        kinds: split_list(p.kind),
        task_id: p.task_id,
        owner_agent_id: p.owner_agent_id,
        agent: p.agent,
        tags: split_list(p.tag),
        limit: p.limit,
        ..Default::default()
    };
    match blocking(move || store.search(&owner(), &query)).await {
        Ok(Ok(v)) => axum::Json(v).into_response(),
        Ok(Err(e)) => memory_error(e),
        Err(r) => r.into_response(),
    }
}

#[derive(Debug, Deserialize)]
pub struct WriteBody {
    scope: Option<String>,
    body: String,
    kind: Option<String>,
    #[serde(default)]
    tags: Vec<String>,
    importance: Option<f64>,
    task_id: Option<String>,
    owner_agent_id: Option<String>,
}

async fn memory_write(State(state): State<AppState>, axum::Json(body): axum::Json<WriteBody>) -> Response {
    let store = match memory_store(&state) {
        Ok(s) => s,
        Err(r) => return r.into_response(),
    };
    let scope = match Scope::parse(body.scope.as_deref().unwrap_or("personal")) {
        Ok(s) => s,
        Err(e) => return memory_error(e),
    };
    let req = WriteRequest {
        scope,
        body: body.body,
        kind: body.kind,
        tags: body.tags,
        importance: body.importance,
        task_id: body.task_id,
        owner_agent_id: body.owner_agent_id,
    };
    match blocking(move || store.write(&owner(), &req)).await {
        Ok(Ok(v)) => axum::Json(v).into_response(),
        Ok(Err(e)) => memory_error(e),
        Err(r) => r.into_response(),
    }
}

async fn memory_read(State(state): State<AppState>, Path(id): Path<String>) -> Response {
    let store = match memory_store(&state) {
        Ok(s) => s,
        Err(r) => return r.into_response(),
    };
    match blocking(move || store.read(&owner(), &id)).await {
        Ok(Ok(v)) => axum::Json(v).into_response(),
        Ok(Err(e)) => memory_error(e),
        Err(r) => r.into_response(),
    }
}

#[derive(Debug, Deserialize)]
pub struct ChangeBody {
    status: Option<String>,
    body: Option<String>,
    expected_version: Option<i64>,
}

async fn memory_change(State(state): State<AppState>, Path(id): Path<String>, axum::Json(change): axum::Json<ChangeBody>) -> Response {
    let store = match memory_store(&state) {
        Ok(s) => s,
        Err(r) => return r.into_response(),
    };
    let outcome = blocking(move || match (change.status, change.body, change.expected_version) {
        (Some(status), None, _) => store.set_status(&owner(), &id, &status),
        (None, Some(body), Some(version)) => store.replace(&owner(), &id, &body, version),
        _ => Err(MemoryError::Invalid("send either status, or body with expected_version".into())),
    })
    .await;
    match outcome {
        Ok(Ok(v)) => axum::Json(v).into_response(),
        Ok(Err(e)) => memory_error(e),
        Err(r) => r.into_response(),
    }
}

async fn memory_forget(State(state): State<AppState>, Path(id): Path<String>) -> Response {
    let store = match memory_store(&state) {
        Ok(s) => s,
        Err(r) => return r.into_response(),
    };
    match blocking(move || store.forget(&owner(), &id)).await {
        Ok(Ok(v)) => axum::Json(v).into_response(),
        Ok(Err(e)) => memory_error(e),
        Err(r) => r.into_response(),
    }
}

#[derive(Debug, Deserialize)]
pub struct VerifyBody {
    layer: PathBuf,
    digest: String,
    node: Option<PathBuf>,
}

async fn engine_verify(axum::Json(body): axum::Json<VerifyBody>) -> Response {
    let result = blocking(move || engine_verify::read_layer(&body.layer, &body.digest, body.node.as_deref())).await;
    match result {
        Ok(Ok(layer)) => axum::Json(json!({"ok": true, "layer": layer})).into_response(),
        Ok(Err(e)) => {
            let kind = if e == LayerError::Altered { "altered" } else { "damaged" };
            (
                StatusCode::UNPROCESSABLE_ENTITY,
                axum::Json(json!({"ok": false, "code": LayerError::CODE, "kind": kind, "detail": e.to_string(), "hint": LayerError::HINT})),
            )
                .into_response()
        }
        Err(r) => r.into_response(),
    }
}

#[derive(Debug, Deserialize, Default)]
pub struct SpawnBody {
    #[serde(default)]
    argv: Vec<String>,
    cwd: Option<PathBuf>,
    cols: Option<u16>,
    rows: Option<u16>,
}

async fn terminal_list(State(state): State<AppState>) -> Response {
    axum::Json(json!({"terminals": state.0.ptys.list()})).into_response()
}

async fn terminal_spawn(State(state): State<AppState>, body: Option<axum::Json<SpawnBody>>) -> Response {
    let body = body.map(|b| b.0).unwrap_or_default();
    let spec = SpawnSpec { argv: body.argv, cwd: body.cwd, cols: body.cols, rows: body.rows, ..Default::default() };
    let spawned = blocking(move || state.0.ptys.spawn(spec).map(|h| h.snapshot())).await;
    match spawned {
        Ok(Ok(snapshot)) => (StatusCode::CREATED, axum::Json(json!(snapshot))).into_response(),
        Ok(Err(e)) => detail(StatusCode::BAD_REQUEST, e.to_string()),
        Err(r) => r.into_response(),
    }
}

fn terminal(state: &AppState, id: &str) -> Result<Arc<nabla_core::pty_manager::PtySession>, Failure> {
    state.0.ptys.get(id).ok_or_else(|| Failure(StatusCode::NOT_FOUND, "No such terminal".into()))
}

/// 한 WebSocket 흐름에서 쓰기를 기다리는 입력의 수 — 차면 받기를 멈춘다(자식이 입력을 읽지 않는 동안).
const INPUT_QUEUE: usize = 64;

async fn terminal_snapshot(State(state): State<AppState>, Path(id): Path<String>) -> Response {
    match terminal(&state, &id) {
        Ok(t) => axum::Json(json!(t.snapshot())).into_response(),
        Err(r) => r.into_response(),
    }
}

/// 닫기는 blocking 풀이 아니라 제 스레드에서 한다 — 막힌 입력 쓰기들이 그 풀을 채우고 있어도 그 쓰기들을 푸는 닫기가 곧바로 시작한다.
async fn terminal_close(State(state): State<AppState>, Path(id): Path<String>) -> Response {
    match crate::on_own_thread("nablad-close-terminal", move || state.0.ptys.close(&id)).await {
        Some(Some(code)) => axum::Json(json!({"closed": true, "exit_code": code})).into_response(),
        Some(None) => detail(StatusCode::NOT_FOUND, "No such terminal"),
        None => detail(StatusCode::INTERNAL_SERVER_ERROR, "The native task stopped unexpectedly"),
    }
}

#[derive(Debug, Deserialize)]
pub struct InputBody {
    data: String,
}

/// 입력을 쓴다 — 자식이 입력을 읽지 않으면 쓰기가 막힐 수 있어 이벤트 루프 밖에서 쓰고, 데몬이 끝나는 동안에는 그 쓰기를 기다리지 않는다(503).
/// 막힌 쓰기는 터미널이 닫히면 오류로 돌아온다.
async fn terminal_input(State(state): State<AppState>, Path(id): Path<String>, axum::Json(body): axum::Json<InputBody>) -> Response {
    let t = match terminal(&state, &id) {
        Ok(t) => t,
        Err(r) => return r.into_response(),
    };
    let shutdown = state.shutdown_token();
    let written = body.data.len();
    tokio::select! {
        result = blocking(move || t.write(body.data.as_bytes())) => match result {
            Ok(Ok(())) => axum::Json(json!({"written": written})).into_response(),
            Ok(Err(e)) => detail(StatusCode::CONFLICT, e.to_string()),
            Err(r) => r.into_response(),
        },
        _ = shutdown.cancelled() => detail(StatusCode::SERVICE_UNAVAILABLE, "Nabla is shutting down"),
    }
}

#[derive(Debug, Deserialize)]
pub struct ResizeBody {
    cols: u16,
    rows: u16,
}

async fn terminal_resize(State(state): State<AppState>, Path(id): Path<String>, axum::Json(body): axum::Json<ResizeBody>) -> Response {
    let t = match terminal(&state, &id) {
        Ok(t) => t,
        Err(r) => return r.into_response(),
    };
    match blocking(move || t.resize(body.cols, body.rows)).await {
        Ok(Ok((cols, rows))) => axum::Json(json!({"cols": cols, "rows": rows})).into_response(),
        Ok(Err(e)) => detail(StatusCode::CONFLICT, e.to_string()),
        Err(r) => r.into_response(),
    }
}

/// 출력은 이진 메시지로 흘리고, 들어온 글 · 이진 메시지는 입력으로 쓴다. 시작할 때 지금 화면을 글 메시지 하나로 먼저 보낸다. 데몬이 끝날 때는
/// 닫기 틀(1001)을 보내고 끝낸다. 메시지 · 틀 크기 상한은 넘기는 길과 같다(32 MiB).
///
/// 입력은 흐름마다 쓰기 일꾼 하나가 받은 순서대로 이벤트 루프 밖(`spawn_blocking`)에서 쓴다 — 자식이 입력을 읽지 않아 쓰기가 막혀도 출력 중계와
/// 끝내기 신호는 멈추지 않는다. 기다리는 입력이 `INPUT_QUEUE` 만큼 쌓이면 받기를 멈춘다(그동안에도 끝내기 신호는 본다).
async fn terminal_stream(State(state): State<AppState>, Path(id): Path<String>, upgrade: WebSocketUpgrade) -> Response {
    let t = match terminal(&state, &id) {
        Ok(t) => t,
        Err(r) => return r.into_response(),
    };
    let shutdown = state.shutdown_token();
    let tasks = state.0.tasks.clone();
    let upgrade = upgrade.max_message_size(crate::proxy::MAX_WS_MESSAGE_BYTES).max_frame_size(crate::proxy::MAX_WS_MESSAGE_BYTES);
    upgrade.on_upgrade(move |socket| {
        tasks.track_future(async move {
            use futures_util::{SinkExt, StreamExt};
            let (snapshot, mut output) = (t.snapshot(), t.subscribe());
            let (mut tx, mut rx) = socket.split();
            if tx.send(ws::Message::Text(json!({"snapshot": snapshot}).to_string().into())).await.is_err() {
                return;
            }
            let (input, mut pending) = tokio::sync::mpsc::channel::<Vec<u8>>(INPUT_QUEUE);
            let session = t.clone();
            tokio::spawn(async move {
                while let Some(data) = pending.recv().await {
                    let session = session.clone();
                    if !matches!(tokio::task::spawn_blocking(move || session.write(&data)).await, Ok(Ok(()))) {
                        break;
                    }
                }
            });
            let going_away = ws::CloseFrame { code: 1001, reason: "Nabla is shutting down".into() };
            loop {
                let data = tokio::select! {
                    chunk = output.recv() => match chunk {
                        Ok(bytes) => if tx.send(ws::Message::Binary(bytes.to_vec().into())).await.is_err() { break } else { continue },
                        Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => continue,
                        Err(_) => break,
                    },
                    incoming = rx.next() => match incoming {
                        Some(Ok(ws::Message::Text(text))) => text.as_bytes().to_vec(),
                        Some(Ok(ws::Message::Binary(data))) => data.to_vec(),
                        Some(Ok(ws::Message::Close(_))) | None | Some(Err(_)) => break,
                        _ => continue,
                    },
                    _ = shutdown.cancelled() => {
                        let _ = tx.send(ws::Message::Close(Some(going_away.clone()))).await;
                        break;
                    }
                };
                tokio::select! {
                    sent = input.send(data) => if sent.is_err() { break },
                    _ = shutdown.cancelled() => {
                        let _ = tx.send(ws::Message::Close(Some(going_away.clone()))).await;
                        break;
                    }
                }
            }
            let _ = tx.flush().await;
        })
    })
}
