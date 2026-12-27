//! `nablad` — Nabla 의 로컬 데몬. 옮긴 길(`/api/native/*`)은 Rust 가 답하고, 나머지 `/api/*` 는 HTTP · WebSocket 그대로 파이썬
//! 백엔드(`--upstream`)로 넘긴다(Strangler Fig). 파이썬 라우트를 하나씩 옮기는 동안 화면은 주소 하나만 본다.
//!
//! 경계는 셋이다(`auth`). (1) 전송 — 루프백에만 묶이고, 상대가 정확히 이 PC 의 루프백이며 Host 가 루프백 이름과 **이 리스너의 포트**이고,
//! LAN 리스너의 표식 · 프록시 흔적 · 겹친 Host · Origin 이 없는 요청만 받는다(파이썬 `http_guard.transport_verdict` · `ingress.is_lan` 과 같은 선,
//! HTTP 와 WebSocket 모두). (2) 옮긴 길은 이 데몬의 실행 토큰(`Authorization: Bearer`, 상수 시간 비교)이 있어야 한다. 넘기는 길의 자격은
//! 파이썬이 판정한다 — 쿠키 없는 로그인 · 부트스트랩 · 콜백도 그대로 닿는다. (3) 이 PC 의 출처가 아닌 Origin 의 변경 요청과 WebSocket 은 거절한다.
//!
//! 넘기는 요청의 Host 는 위 백엔드의 주소로 바꿔 보낸다 — 파이썬의 전송 검사(Host 포트 = 서버 포트)가 이 데몬을 거친 요청도 같은 PC 의 직접 요청으로
//! 재게 하려는 것이고, 이 데몬이 먼저 같은 검사를 이 리스너에 대해 했다. Origin 은 바꾸지 않는다 — 이 데몬이 내는 화면의 출처
//! (`http://127.0.0.1:<포트>`)를 파이썬의 허용 출처(`NABLA_ALLOWED_ORIGINS`)에 더하는 것은 띄우는 쪽의 몫이다.
//!
//! 끝내라는 신호가 오면 새 연결을 받지 않고, 공유 취소 표지(`shutdown`)로 흐르는 HTTP 몸 · WebSocket 중계 · 터미널 흐름을 닫고, 정해진 시간
//! (`SHUTDOWN_GRACE`) 안에 끝나지 않은 연결은 놓고, 띄운 터미널을 거둔 뒤 돌아온다.

pub mod auth;
pub mod native;
pub mod proxy;
pub mod static_files;

use std::future::IntoFuture;
use std::net::{IpAddr, SocketAddr};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use axum::Router;
use axum::extract::connect_info::Connected;
use axum::routing::{any, get};
use axum::serve::IncomingStream;
use nabla_core::memory_store::MemoryStore;
use nabla_core::pty_manager::PtyManager;
use nabla_core::usage_ledger::{UsageLedger, UsageSources};
use tokio::net::TcpListener;
use tokio_util::sync::CancellationToken;
use tokio_util::task::TaskTracker;

/// 끝내라는 신호 뒤 연결 · 중계가 스스로 끝나기를 기다리는 상한. 그 뒤에 남은 것은 놓는다.
pub const SHUTDOWN_GRACE: Duration = Duration::from_secs(3);
/// 끝낼 때 터미널을 거두는 데 기다리는 상한 — `close_all` 의 거두기 기한(`REAP_GRACE`)에 여유를 더한 것.
pub const TERMINALS_GRACE: Duration = Duration::from_secs(nabla_core::pty_manager::REAP_GRACE.as_secs() + 2);

/// 데몬의 설정 — 명령줄(`main.rs`)과 시험이 짓는다.
#[derive(Debug, Clone)]
pub struct Config {
    pub host: IpAddr,
    pub port: u16,
    pub root: PathBuf,
    pub catalog: Option<PathBuf>,
    pub frontend_dist: Option<PathBuf>,
    pub upstream: Option<reqwest::Url>,
    pub instance_token: String,
    pub instance: String,
    /// 터미널의 자식에게 넘기지 않을 이름 — 띄운 쪽이 `.env` · 키링으로 올린 이름(`--strip-env` · `NABLAD_STRIP_ENV`). 이 데몬은 `.env` 를 읽지 않는다.
    pub private_env: Vec<String>,
    /// 미리보기가 다른 저장소의 기록을 함께 읽는 자리(`NABLA_USAGE_HISTORY_ROOT`).
    pub usage_history_root: Option<PathBuf>,
    /// 사용량 비용을 언제나 파이썬에 넘긴다(`--delegate-usage`) — 띄운 쪽이 인덱스 DB 모드를 아는데 이 데몬의 환경에 그 표지가 없을 때 쓴다.
    pub delegate_usage: bool,
}

impl Config {
    /// 시험 · 띄우는 쪽의 기본 꼴 — 루프백 · 아무 포트 · 이 뿌리 · 이 토큰, 나머지는 비어 있다.
    pub fn local(root: impl Into<PathBuf>, instance_token: impl Into<String>) -> Self {
        Config {
            host: IpAddr::from([127, 0, 0, 1]),
            port: 0,
            root: root.into(),
            catalog: None,
            frontend_dist: None,
            upstream: None,
            instance_token: instance_token.into(),
            instance: "nablad".into(),
            private_env: Vec::new(),
            usage_history_root: None,
            delegate_usage: false,
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigError {
    #[error("--host must be a loopback address (127.0.0.1 or ::1)")]
    NotLoopback,
    #[error("--upstream must be an http:// address on this computer (127.0.0.1, ::1 or localhost)")]
    Upstream,
    #[error("the instance token must be at least 16 characters")]
    WeakToken,
}

impl Config {
    pub fn validate(&self) -> Result<(), ConfigError> {
        if !self.host.is_loopback() {
            return Err(ConfigError::NotLoopback);
        }
        if let Some(up) = &self.upstream {
            let host_ok = matches!(up.host_str(), Some("127.0.0.1" | "localhost" | "[::1]" | "::1"));
            if up.scheme() != "http" || !host_ok {
                return Err(ConfigError::Upstream);
            }
        }
        if self.instance_token.chars().count() < 16 {
            return Err(ConfigError::WeakToken);
        }
        Ok(())
    }
}

/// 연결 하나의 두 끝 — 상대(루프백인가)와 이 리스너의 주소(Host 포트를 이것과 맞댄다).
#[derive(Debug, Clone, Copy)]
pub struct Peer {
    pub remote: SocketAddr,
    pub local: Option<SocketAddr>,
}

impl Connected<IncomingStream<'_, TcpListener>> for Peer {
    fn connect_info(stream: IncomingStream<'_, TcpListener>) -> Self {
        Peer { remote: *stream.remote_addr(), local: stream.io().local_addr().ok() }
    }
}

pub(crate) struct Inner {
    pub config: Config,
    pub client: reqwest::Client,
    pub usage: UsageLedger,
    pub memory: Mutex<Option<Arc<MemoryStore>>>,
    pub ptys: PtyManager,
    /// 화면 묶음의 크기 표(`static_files::PRECOMPRESS_META`) — 데몬이 설 때 한 번 읽는다.
    pub size_table: static_files::SizeTable,
    pub started: Instant,
    /// 끝내라는 신호 — 흐르는 HTTP 몸 · WebSocket 중계 · 터미널 흐름이 모두 본다.
    pub shutdown: CancellationToken,
    /// 올린(upgrade) WebSocket 의 일 — 서버의 우아한 종료가 세지 않으므로 따로 세어 끝날 때 기다린다.
    pub tasks: TaskTracker,
}

/// 요청마다 나눠 쓰는 상태.
#[derive(Clone)]
pub struct AppState(pub(crate) Arc<Inner>);

impl AppState {
    pub fn new(config: Config) -> Self {
        let client = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .no_proxy()
            .connect_timeout(Duration::from_secs(10))
            .build()
            .expect("an HTTP client without TLS builds");
        let mut sources = UsageSources::at_root(&config.root);
        if let Some(catalog) = &config.catalog {
            sources.catalog = catalog.clone();
        }
        if let Some(history) = &config.usage_history_root {
            sources.add_history_root(history);
        }
        let size_table = config.frontend_dist.as_deref().map(static_files::SizeTable::read).unwrap_or_default();
        AppState(Arc::new(Inner {
            usage: UsageLedger::new(sources),
            memory: Mutex::new(None),
            ptys: PtyManager::new(config.private_env.clone()),
            size_table,
            client,
            config,
            started: Instant::now(),
            shutdown: CancellationToken::new(),
            tasks: TaskTracker::new(),
        }))
    }

    pub fn config(&self) -> &Config {
        &self.0.config
    }

    /// 끝내라는 표지 — 부르는 쪽(시험 · 띄우는 쪽)이 직접 당길 수도 있다.
    pub fn shutdown_token(&self) -> CancellationToken {
        self.0.shutdown.clone()
    }

    /// 사용량 비용을 파이썬이 답해야 하는 까닭 — 이 판이 옮기지 않은 길이 켜져 있으면 그 문장, 아니면 None. 인덱스 DB 모드는 파이썬처럼
    /// 기록 뿌리(`NABLA_USAGE_HISTORY_ROOT`)가 있으면 쓰지 않는다. DB 주소는 있는지만 본다(값을 읽어 쓰거나 적지 않는다).
    pub fn usage_delegation(&self) -> Option<&'static str> {
        let config = self.config();
        if config.delegate_usage {
            return Some("This install answers usage cost from the Nabla backend");
        }
        let database = std::env::var_os("NABLA_DATABASE_URL").is_some_and(|v| !v.is_empty());
        if database && config.usage_history_root.is_none() {
            return Some("Usage cost comes from the Nabla database index here");
        }
        if config.root.join("config").join("model-endpoints.json").exists() {
            return Some("Usage cost uses the custom model endpoints configured here");
        }
        None
    }

    /// 데몬을 닫기 전에 띄운 터미널을 모두 거둔다 — 한 기한 안에서(`PtyManager::close_all`).
    pub fn close_terminals(&self) {
        self.0.ptys.close_all();
    }
}

/// 라우터 — `/health`, 옮긴 길, 넘기는 길, 화면 파일. 경계(`auth::guard`)는 모든 요청에 걸린다.
pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(native::health))
        .nest("/api/native", native::router())
        .route("/api", any(proxy::forward))
        .route("/api/{*rest}", any(proxy::forward))
        .fallback(static_files::serve)
        .layer(axum::middleware::from_fn_with_state(state.clone(), auth::guard))
        .with_state(state)
}

/// 묶은 주소에서 종료 신호가 올 때까지 답한다. 신호가 오면 취소 표지를 당기고, 연결과 WebSocket 일을 `SHUTDOWN_GRACE` 안에서 기다린 뒤,
/// 띄운 터미널을 거두고 돌아온다 — 끝나지 않는 흐름이 있어도 돌아오는 시간에는 상한이 있다.
pub async fn serve(
    state: AppState,
    listener: TcpListener,
    shutdown: impl std::future::Future<Output = ()> + Send + 'static,
) -> std::io::Result<()> {
    let app = router(state.clone());
    let token = state.shutdown_token();
    let signal = {
        let token = token.clone();
        async move {
            tokio::select! {
                _ = shutdown => token.cancel(),
                _ = token.cancelled() => {},
            }
        }
    };
    let server = axum::serve(listener, app.into_make_service_with_connect_info::<Peer>()).with_graceful_shutdown(signal).into_future();
    tokio::pin!(server);
    let result = tokio::select! {
        r = &mut server => r,
        _ = async { token.cancelled().await; tokio::time::sleep(SHUTDOWN_GRACE).await } => Ok(()),
    };
    state.0.tasks.close();
    let _ = tokio::time::timeout(SHUTDOWN_GRACE, state.0.tasks.wait()).await;
    // 터미널 정리도 상한 안에서만 기다린다 — `close_all` 은 쓰기 잠금 없이 끝내고 한 기한 안에서 거두지만, 운영체제가 그보다 오래 붙잡아도
    // 데몬은 돌아온다(남은 자식은 프로세스가 끝날 때 Windows 의 job 이 끝낸다). 정리는 blocking 풀이 아니라 제 스레드에서 돈다 — 막힌 입력
    // 쓰기들이 그 풀을 채우고 있어도 곧바로 시작하고, 그 쓰기들을 푸는 것이 바로 이 정리다
    let closer = state.clone();
    let _ = tokio::time::timeout(TERMINALS_GRACE, on_own_thread("nablad-close-terminals", move || closer.close_terminals())).await;
    result
}

/// 제 스레드에서 돌리고 끝을 기다린다 — tokio 의 blocking 풀 밖이다. 터미널 닫기처럼 막힌 쓰기를 풀어 주는 일이 바로 그 쓰기들로 찬 풀 뒤에
/// 줄 서지 않게 한다. 스레드를 띄우지 못했거나 일이 도중에 멈췄으면 None 이다.
pub(crate) async fn on_own_thread<T: Send + 'static>(name: &str, work: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (done, finished) = tokio::sync::oneshot::channel();
    std::thread::Builder::new()
        .name(name.to_owned())
        .spawn(move || {
            let _ = done.send(work());
        })
        .ok()?;
    finished.await.ok()
}
