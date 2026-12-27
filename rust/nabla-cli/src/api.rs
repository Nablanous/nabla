//! 로컬 Nabla 서버와 말하는 얇은 층 — 웹 화면이 부르는 것과 **같은 API** 만 부른다(파이썬 `backend/cli_api.py` 와 같은 규칙).
//!
//! - 토큰은 `/api/*` 요청에만 싣고 부를 때마다 다시 읽는다(회전한 토큰을 바로 쓴다). `/health` 는 토큰 없이 부른다.
//! - 토큰을 싣는 요청은 이 컴퓨터(루프백)에만 보낸다. 주소의 이름을 푼 자리가 하나라도 루프백 밖이면 잇기 전에 거절한다 — 이 판은
//!   평문 http 라 그 밖으로 가면 토큰이 길에 그대로 실리고, 서버도 루프백 밖에서 온 토큰을 받지 않는다(D473).
//! - `Origin` 머리를 붙이지 않는다 — 브라우저발 요청 차단(D117)은 CLI 를 통과시킨다.
//! - 주소는 `http://` 만 받는다. `localhost` 는 IPv4 부터 잇는다(Windows 는 `::1` 을 먼저 2초 기다린다).
//! - 응답 몸은 `BODY_LIMIT` 까지만 읽는다.

use std::fmt;
use std::net::{IpAddr, SocketAddr};
use std::path::PathBuf;
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body_util::{BodyExt, Full, LengthLimitError, Limited};
use hyper::Method;
use hyper::header::{ACCEPT, AUTHORIZATION, CONTENT_TYPE, HOST, HeaderValue, USER_AGENT};
use hyper_util::rt::TokioIo;
use serde_json::Value;
use tokio::net::TcpStream;
use tokio_tungstenite::WebSocketStream;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;

use crate::env::{self, Secret};

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
pub const REQUEST_TIMEOUT: Duration = Duration::from_secs(60);
const HEALTH_TIMEOUT: Duration = Duration::from_secs(3);
const DETAIL_CHARS: usize = 500;
/// 응답 몸 하나의 상한 — 가장 큰 응답(끝난 run 의 기록, 이벤트 2,000개 한 쪽)보다 넉넉하고, 끝없이 오는 몸에 메모리를 다 내주지 않는다
const BODY_LIMIT: usize = 64 * 1024 * 1024;
const REDACTED: &str = "[redacted]";

/// 서버의 자리 — `http://host[:port][/prefix]`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Base {
    host: String,
    port: u16,
    prefix: String,
    display: String,
}

impl Base {
    pub fn parse(url: &str) -> Result<Base, String> {
        let url = url.trim().trim_end_matches('/');
        let lower = url.to_ascii_lowercase();
        if lower.starts_with("https://") {
            return Err(format!("{url}: this client speaks plain http to the Nabla server on this computer — use an http:// address"));
        }
        let Some(rest) = lower.strip_prefix("http://").map(|_| &url["http://".len()..]) else {
            return Err(format!("{url}: the Nabla server address must start with http://"));
        };
        let (authority, path) = match rest.find('/') {
            Some(at) => (&rest[..at], &rest[at..]),
            None => (rest, ""),
        };
        if authority.is_empty() || authority.contains('@') {
            return Err(format!("{url}: the Nabla server address needs a host and no user name"));
        }
        let (host, port) = if let Some(inner) = authority.strip_prefix('[') {
            let (host, tail) = inner.split_once(']').ok_or_else(|| format!("{url}: unclosed IPv6 address"))?;
            let port = match tail.strip_prefix(':') {
                Some(p) => p.parse::<u16>().map_err(|_| format!("{url}: invalid port"))?,
                None if tail.is_empty() => 80,
                None => return Err(format!("{url}: invalid address")),
            };
            (host.to_string(), port)
        } else {
            match authority.rsplit_once(':') {
                Some((host, port)) => (host.to_string(), port.parse::<u16>().map_err(|_| format!("{url}: invalid port"))?),
                None => (authority.to_string(), 80),
            }
        };
        if host.is_empty() {
            return Err(format!("{url}: the Nabla server address needs a host"));
        }
        Ok(Base { host, port, prefix: path.trim_end_matches('/').to_string(), display: url.to_string() })
    }

    fn authority(&self) -> String {
        if self.host.contains(':') { format!("[{}]:{}", self.host, self.port) } else { format!("{}:{}", self.host, self.port) }
    }

    pub fn display(&self) -> &str {
        &self.display
    }
}

/// 서버가 닿지 않거나(꺼짐 · 주소 틀림 · 끊김) 요청을 거절했거나, 이 클라이언트가 보내기를 거절했다.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApiError {
    Unreachable(String),
    Status {
        status: u16,
        detail: String,
    },
    /// 보내기 전에 멈췄다 — 토큰을 루프백 밖으로 싣지 않는다
    Refused(String),
}

impl ApiError {
    /// 사람이 읽을 까닭 — 거절이면 서버가 준 `detail`, 닿지 않으면 그 문장.
    pub fn detail(&self) -> &str {
        match self {
            ApiError::Status { detail, .. } => detail,
            ApiError::Unreachable(why) | ApiError::Refused(why) => why,
        }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ApiError::Unreachable(why) | ApiError::Refused(why) => f.write_str(why),
            ApiError::Status { status, detail } => write!(f, "{status}: {detail}"),
        }
    }
}

/// 토큰을 실어도 되는 자리 — `127.0.0.0/8` · `::1` · 그 IPv4 사상(`::ffff:127.0.0.1`).
pub fn loopback(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => v4.is_loopback(),
        IpAddr::V6(v6) => v6.is_loopback() || v6.to_ipv4_mapped().is_some_and(|v4| v4.is_loopback()),
    }
}

fn bearer(token: &Secret) -> Result<HeaderValue, ApiError> {
    let mut value = HeaderValue::from_str(&format!("Bearer {}", token.expose())).map_err(|_| ApiError::Status {
        status: 401,
        detail: "Nabla API token contains characters that cannot be sent in a header".to_string(),
    })?;
    value.set_sensitive(true);
    Ok(value)
}

/// 화면에 낼 글에서 토큰을 지운다 — 서버나 중간의 무엇이 요청을 되비춰도 토큰은 stderr · 화면에 나가지 않는다.
fn redact(text: &str, token: Option<&Secret>) -> String {
    match token.map(Secret::expose) {
        Some(secret) if !secret.is_empty() && text.contains(secret) => text.replace(secret, REDACTED),
        _ => text.to_string(),
    }
}

fn redact_error(err: ApiError, token: Option<&Secret>) -> ApiError {
    match err {
        ApiError::Unreachable(why) => ApiError::Unreachable(redact(&why, token)),
        ApiError::Refused(why) => ApiError::Refused(redact(&why, token)),
        ApiError::Status { status, detail } => ApiError::Status { status, detail: redact(&detail, token) },
    }
}

pub type WsStream = WebSocketStream<TcpStream>;

#[cfg(test)]
type ResolveFn = dyn Fn(&str, u16) -> std::io::Result<Vec<SocketAddr>> + Send + Sync;
#[cfg(test)]
type ConnectFn = dyn Fn(SocketAddr) -> std::pin::Pin<Box<dyn std::future::Future<Output = std::io::Result<TcpStream>> + Send>> + Send + Sync;

#[cfg(test)]
#[derive(Clone, Default)]
struct TestHooks {
    resolve: Option<std::sync::Arc<ResolveFn>>,
    connect: Option<std::sync::Arc<ConnectFn>>,
}

#[cfg(test)]
impl fmt::Debug for TestHooks {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("TestHooks")
            .field("resolve", &self.resolve.is_some())
            .field("connect", &self.connect.is_some())
            .finish()
    }
}

#[derive(Clone, Debug)]
pub struct Api {
    base: Base,
    root: Option<PathBuf>,
    #[cfg(test)]
    hooks: Option<TestHooks>,
}

impl Api {
    pub fn new(base: Base, root: Option<PathBuf>) -> Api {
        Api {
            base,
            root,
            #[cfg(test)]
            hooks: None,
        }
    }

    #[cfg(test)]
    fn with_test_hooks(mut self, hooks: TestHooks) -> Api {
        self.hooks = Some(hooks);
        self
    }

    pub fn from_env(root: Option<PathBuf>) -> Result<Api, String> {
        Ok(Api::new(Base::parse(&env::api_url())?, root))
    }

    pub fn base(&self) -> &Base {
        &self.base
    }

    fn token_for(&self, path: &str) -> Result<Option<Secret>, ApiError> {
        if path != "/api" && !path.starts_with("/api/") {
            return Ok(None);
        }
        env::read_token(self.root.as_deref()).map(|(token, _)| Some(token)).map_err(|detail| ApiError::Status { status: 401, detail })
    }

    async fn resolve_addrs(&self) -> std::io::Result<Vec<SocketAddr>> {
        #[cfg(test)]
        if let Some(resolve) = self.hooks.as_ref().and_then(|h| h.resolve.as_ref()) {
            return resolve(&self.base.host, self.base.port);
        }
        tokio::net::lookup_host((self.base.host.as_str(), self.base.port)).await.map(Iterator::collect)
    }

    async fn open_tcp(&self, addr: SocketAddr) -> std::io::Result<TcpStream> {
        #[cfg(test)]
        if let Some(connect) = self.hooks.as_ref().and_then(|h| h.connect.as_ref()) {
            return connect(addr).await;
        }
        TcpStream::connect(addr).await
    }

    /// 서버에 잇는다. `carries_token` 이면 이름을 푼 자리가 **전부** 루프백이어야 한다 — 하나라도 밖이면 잇지 않고 거절한다(그 자리로 다시
    /// 풀리는 이름에 토큰이 실리지 않게, 잰 그 주소들에만 잇는다). `start_by` 가 지났으면 새 연결을 열지 않는다. 이름 풀기가 그 뒤에 돌아와
    /// 같은 poll 안에서 잇게 되는 일이 없도록 주소마다 잇기 바로 앞에서 시계를 본다.
    async fn connect(&self, carries_token: bool, start_by: Option<Instant>) -> Result<TcpStream, ApiError> {
        let unreachable = || ApiError::Unreachable(format!("Nabla server is not reachable at {}", self.base.display));
        let mut addrs: Vec<SocketAddr> = self.resolve_addrs().await.map_err(|_| unreachable())?;
        if carries_token && addrs.iter().any(|addr| !loopback(addr.ip())) {
            return Err(ApiError::Refused(format!(
                "refusing to send the Nabla API token to {}: it is not this computer — the token only goes to http://127.0.0.1 or \
                 http://localhost (set NABLA_API_URL to the local server)",
                self.base.display
            )));
        }
        addrs.sort_by_key(|addr| !addr.is_ipv4());
        for addr in addrs {
            if start_by.is_some_and(|until| Instant::now() >= until) {
                return Err(ApiError::Unreachable(format!("{}: out of time to connect", self.base.display)));
            }
            if let Ok(Ok(stream)) = tokio::time::timeout(CONNECT_TIMEOUT, self.open_tcp(addr)).await {
                let _ = stream.set_nodelay(true);
                return Ok(stream);
            }
        }
        Err(unreachable())
    }

    async fn exchange(
        &self,
        method: Method,
        path: &str,
        body: Option<&Value>,
        token: Option<&Secret>,
        start_by: Option<Instant>,
    ) -> Result<(u16, Bytes), ApiError> {
        let broken = |why: String| ApiError::Unreachable(format!("{}: {why}", self.base.display));
        let stream = self.connect(token.is_some(), start_by).await?;
        let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream)).await.map_err(|e| broken(e.to_string()))?;
        let driver = tokio::spawn(async move {
            let _ = conn.await;
        });
        let mut request = hyper::Request::builder()
            .method(method)
            .uri(format!("{}{path}", self.base.prefix))
            .header(HOST, self.base.authority())
            .header(USER_AGENT, concat!("nabla-cli/", env!("NABLA_APP_VERSION")))
            .header(ACCEPT, "application/json");
        if let Some(token) = token {
            request = request.header(AUTHORIZATION, bearer(token)?);
        }
        let payload = match body {
            Some(value) => {
                request = request.header(CONTENT_TYPE, "application/json");
                Bytes::from(serde_json::to_vec(value).unwrap_or_default())
            }
            None => Bytes::new(),
        };
        let request = request.body(Full::new(payload)).map_err(|e| broken(e.to_string()))?;
        let response = sender.send_request(request).await.map_err(|e| broken(e.to_string()))?;
        let status = response.status().as_u16();
        let collected = Limited::new(response.into_body(), BODY_LIMIT).collect().await;
        driver.abort();
        let bytes = match collected {
            Ok(collected) => collected.to_bytes(),
            Err(err) if err.is::<LengthLimitError>() => {
                return Err(broken(format!("the answer is larger than {} MB", BODY_LIMIT / (1024 * 1024))));
            }
            Err(err) => return Err(broken(err.to_string())),
        };
        Ok((status, bytes))
    }

    /// 요청 하나를 보내고 답을 읽는다. `start_by` 를 주면 그때나 그 뒤에는 서버에 새로 잇지 않는다(요청을 그 시각에 끊는 것은 부른 쪽의 몫이다).
    pub async fn call(
        &self,
        method: Method,
        path: &str,
        body: Option<&Value>,
        timeout: Duration,
        start_by: Option<Instant>,
    ) -> Result<Value, ApiError> {
        let token = self.token_for(path)?;
        let (status, bytes) = match tokio::time::timeout(timeout, self.exchange(method, path, body, token.as_ref(), start_by)).await {
            Ok(result) => result.map_err(|err| redact_error(err, token.as_ref()))?,
            Err(_) => return Err(ApiError::Unreachable(format!("{}: timed out", self.base.display))),
        };
        let parsed: Option<Value> = serde_json::from_slice(&bytes).ok();
        if status >= 400 {
            return Err(ApiError::Status { status, detail: error_detail(status, parsed.as_ref(), &bytes, token.as_ref()) });
        }
        if bytes.is_empty() {
            return Ok(Value::Null);
        }
        Ok(parsed.unwrap_or_else(|| Value::String(String::from_utf8_lossy(&bytes).into_owned())))
    }

    pub async fn get(&self, path: &str) -> Result<Value, ApiError> {
        self.call(Method::GET, path, None, REQUEST_TIMEOUT, None).await
    }

    pub async fn post(&self, path: &str, body: &Value) -> Result<Value, ApiError> {
        self.call(Method::POST, path, Some(body), REQUEST_TIMEOUT, None).await
    }

    /// `/health` — 토큰 없이 부른다. 답한 시간을 함께 돌려준다.
    pub async fn health(&self) -> Result<(Value, Duration), ApiError> {
        let started = Instant::now();
        let doc = self.call(Method::GET, "/health", None, HEALTH_TIMEOUT, None).await?;
        Ok((doc, started.elapsed()))
    }

    pub async fn online(&self) -> bool {
        self.health().await.is_ok()
    }

    /// WebSocket 하나를 연다(같은 토큰 · 같은 주소 규칙).
    pub async fn websocket(&self, path: &str) -> Result<WsStream, ApiError> {
        let token = self.token_for(path)?;
        let url = format!("ws://{}{}{path}", self.base.authority(), self.base.prefix);
        let mut request = url.into_client_request().map_err(|e| ApiError::Unreachable(e.to_string()))?;
        if let Some(token) = &token {
            request.headers_mut().insert(AUTHORIZATION, bearer(token)?);
        }
        let stream = self.connect(token.is_some(), None).await?;
        let handshake = tokio_tungstenite::client_async(request, stream);
        let failed = |why: String| ApiError::Unreachable(redact(&format!("{}: {why}", self.base.display), token.as_ref()));
        match tokio::time::timeout(REQUEST_TIMEOUT, handshake).await {
            Ok(Ok((ws, _))) => Ok(ws),
            Ok(Err(e)) => Err(failed(e.to_string())),
            Err(_) => Err(failed("timed out".to_string())),
        }
    }
}

/// 거절의 까닭 — JSON `detail`(글 · FastAPI 검증 목록), 없으면 본문, 없으면 상태 낱말. 토큰을 지운 뒤 500자까지.
fn error_detail(status: u16, parsed: Option<&Value>, bytes: &[u8], token: Option<&Secret>) -> String {
    let detail = parsed.and_then(|doc| doc.get("detail")).cloned().unwrap_or(Value::Null);
    let text = match &detail {
        Value::String(s) if !s.is_empty() => s.clone(),
        Value::Array(items) if !items.is_empty() => items
            .iter()
            .map(|item| match item.get("msg").and_then(Value::as_str) {
                Some(msg) => {
                    let place: Vec<String> = item
                        .get("loc")
                        .and_then(Value::as_array)
                        .map(|loc| loc.iter().filter(|p| p.as_str() != Some("body")).map(crate::pystr::py_str).collect())
                        .unwrap_or_default();
                    if place.is_empty() { msg.to_string() } else { format!("{}: {msg}", place.join(".")) }
                }
                None => crate::pystr::py_str(item),
            })
            .collect::<Vec<_>>()
            .join("; "),
        Value::Null => {
            let body = String::from_utf8_lossy(bytes).trim().to_string();
            if body.is_empty() { reason(status).to_string() } else { body }
        }
        other => crate::pystr::py_str(other),
    };
    crate::pystr::head(&redact(&text, token), DETAIL_CHARS).to_string()
}

fn reason(status: u16) -> &'static str {
    hyper::StatusCode::from_u16(status).ok().and_then(|s| s.canonical_reason()).unwrap_or("error")
}

/// 경로 조각 하나의 퍼센트 인코딩(`quote(value, safe="")`).
pub fn seg(value: &str) -> String {
    env::quote(value)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn parses_http_bases() {
        let base = Base::parse("http://127.0.0.1:8000/").unwrap();
        assert_eq!(base.authority(), "127.0.0.1:8000");
        assert_eq!(base.display(), "http://127.0.0.1:8000");
        let v6 = Base::parse("http://[::1]:9000/nabla").unwrap();
        assert_eq!(v6.authority(), "[::1]:9000");
        assert_eq!(v6.prefix, "/nabla");
        assert_eq!(Base::parse("http://localhost").unwrap().port, 80);
        assert!(Base::parse("https://example.com").is_err());
        assert!(Base::parse("ftp://x").is_err());
        assert!(Base::parse("http://user@host").is_err());
    }

    #[test]
    fn error_detail_prefers_the_server_reason() {
        assert_eq!(error_detail(404, Some(&json!({"detail": "Run not found"})), b"", None), "Run not found");
        let fastapi = json!({"detail": [{"loc": ["body", "query"], "msg": "Field required"}]});
        assert_eq!(error_detail(422, Some(&fastapi), b"", None), "query: Field required");
        assert_eq!(error_detail(502, None, b"", None), "Bad Gateway");
        assert_eq!(error_detail(500, None, b"oops", None), "oops");
    }

    #[test]
    fn only_loopback_addresses_may_carry_the_token() {
        for ip in ["127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"] {
            assert!(loopback(ip.parse().unwrap()), "{ip}");
        }
        for ip in ["10.0.0.1", "192.0.2.1", "100.64.0.1", "0.0.0.0", "::", "fe80::1", "::ffff:10.0.0.1", "2001:db8::1"] {
            assert!(!loopback(ip.parse().unwrap()), "{ip}");
        }
    }

    #[test]
    fn echoed_tokens_are_redacted_before_the_detail_is_cut() {
        let token = env::valid_token("echoed-test-token-not-a-secret-01".to_string()).unwrap();
        let echoed = json!({"detail": format!("bad header Bearer {}", token.expose())});
        let detail = error_detail(400, Some(&echoed), b"", Some(&token));
        assert_eq!(detail, "bad header Bearer [redacted]");
        let long = format!("{}{}", "x".repeat(DETAIL_CHARS - 5), token.expose());
        let cut = error_detail(500, None, long.as_bytes(), Some(&token));
        assert!(!cut.contains(&token.expose()[..5]), "no piece of the token survives the cut: {cut}");
        let err = redact_error(ApiError::Unreachable(format!("x {} y", token.expose())), Some(&token));
        assert_eq!(err.to_string(), "x [redacted] y");
        assert_eq!(redact("no token here", Some(&token)), "no token here");
    }

    #[test]
    fn bearer_headers_are_marked_sensitive() {
        let token = env::valid_token("sensitive-test-token-not-secret-1".to_string()).unwrap();
        assert!(bearer(&token).unwrap().is_sensitive());
    }

    #[derive(Clone, Default)]
    struct CountingConnector {
        calls: std::sync::Arc<std::sync::atomic::AtomicUsize>,
        targets: std::sync::Arc<std::sync::Mutex<Vec<SocketAddr>>>,
    }

    impl CountingConnector {
        fn hook(&self) -> std::sync::Arc<ConnectFn> {
            let calls = std::sync::Arc::clone(&self.calls);
            let targets = std::sync::Arc::clone(&self.targets);
            std::sync::Arc::new(move |addr: SocketAddr| {
                calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                targets.lock().unwrap().push(addr);
                Box::pin(async move {
                    if loopback(addr.ip()) {
                        TcpStream::connect(addr).await
                    } else {
                        Err(std::io::Error::new(std::io::ErrorKind::ConnectionRefused, "non-loopback connect blocked in test"))
                    }
                })
            })
        }

        fn calls(&self) -> usize {
            self.calls.load(std::sync::atomic::Ordering::SeqCst)
        }

        fn targets(&self) -> Vec<SocketAddr> {
            self.targets.lock().unwrap().clone()
        }
    }

    fn fixed_resolver(expected_host: &'static str, expected_port: u16, addrs: Vec<SocketAddr>) -> std::sync::Arc<ResolveFn> {
        std::sync::Arc::new(move |host, port| {
            assert_eq!(host, expected_host, "resolver received unexpected host");
            assert_eq!(port, expected_port, "resolver received unexpected port");
            Ok(addrs.clone())
        })
    }

    #[tokio::test(flavor = "current_thread")]
    async fn a_remote_address_never_gets_a_connection_when_a_token_rides() {
        // 1) 결정적 무연결 증명: 원격 IPv4/IPv6 에 토큰이 실리면 connect 호출 0회로 거절된다.
        let remote_connector = CountingConnector::default();
        let remote = Api::new(Base::parse("http://192.0.2.1:9").unwrap(), None)
            .with_test_hooks(TestHooks { resolve: None, connect: Some(remote_connector.hook()) });
        let err = remote.connect(true, None).await.unwrap_err();
        assert_eq!(remote_connector.calls(), 0, "remote IPv4 must never attempt a TCP connection");
        assert!(matches!(&err, ApiError::Refused(why) if why.contains("not this computer")), "{err}");

        let v6_connector = CountingConnector::default();
        let remote_v6 = Api::new(Base::parse("http://[2001:db8::1]:9").unwrap(), None)
            .with_test_hooks(TestHooks { resolve: None, connect: Some(v6_connector.hook()) });
        let err = remote_v6.connect(true, None).await.unwrap_err();
        assert_eq!(v6_connector.calls(), 0, "remote IPv6 must never attempt a TCP connection");
        assert!(matches!(&err, ApiError::Refused(why) if why.contains("not this computer")), "{err}");

        // 2) 실 루프백 TCP 검증: 허용된 127.0.0.1 은 CountingConnector 를 1회 경유해 실제 로컬 리스너에 연결된다.
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let local_connector = CountingConnector::default();
        let local = Api::new(Base::parse(&format!("http://{addr}")).unwrap(), None)
            .with_test_hooks(TestHooks { resolve: None, connect: Some(local_connector.hook()) });
        let stream = local.connect(true, None).await.expect("loopback is allowed");
        drop(stream);
        assert_eq!(local_connector.calls(), 1, "loopback must invoke TCP connect");
        assert_eq!(local_connector.targets(), vec![addr]);

        // 3) 훅 없는 기본 Api::new 생산 경로: 원격 거절과 실 루프백 TcpStream::connect 를 모두 유지한다.
        let default_remote = Api::new(Base::parse("http://192.0.2.1:9").unwrap(), None);
        assert!(matches!(default_remote.connect(true, None).await, Err(ApiError::Refused(_))));
        let default_local = Api::new(Base::parse(&format!("http://{addr}")).unwrap(), None);
        assert!(default_local.connect(true, None).await.is_ok(), "default production path connects to loopback");
    }

    #[tokio::test(flavor = "current_thread")]
    async fn hostname_resolving_to_remote_or_mixed_addresses_never_connects_with_token() {
        let remote_ip: SocketAddr = "192.0.2.10:8000".parse().unwrap();
        let local_ip: SocketAddr = "127.0.0.1:8000".parse().unwrap();
        let local_v6: SocketAddr = "[::1]:8000".parse().unwrap();

        // 1) 호스트명 -> 원격 IP: 토큰이 실리면 거절, connect 0회
        let c_remote = CountingConnector::default();
        let api_remote = Api::new(Base::parse("http://remote.example:8000").unwrap(), None).with_test_hooks(TestHooks {
            resolve: Some(fixed_resolver("remote.example", 8000, vec![remote_ip])),
            connect: Some(c_remote.hook()),
        });
        let res = api_remote.connect(true, None).await;
        assert_eq!(c_remote.calls(), 0, "hostname resolving to remote IP must not connect");
        assert!(matches!(res, Err(ApiError::Refused(_))));

        // 2) 혼합 주소(루프백이 앞에 와도 원격이 섞여 있으면 거절, connect 0회)
        for addrs in [vec![local_ip, remote_ip], vec![local_v6, remote_ip]] {
            let c_mixed = CountingConnector::default();
            let api_mixed = Api::new(Base::parse("http://dual.example:8000").unwrap(), None).with_test_hooks(TestHooks {
                resolve: Some(fixed_resolver("dual.example", 8000, addrs.clone())),
                connect: Some(c_mixed.hook()),
            });
            let res = api_mixed.connect(true, None).await;
            assert_eq!(c_mixed.calls(), 0, "mixed loopback+remote resolution {addrs:?} must not connect");
            assert!(matches!(res, Err(ApiError::Refused(_))), "{addrs:?}");
        }

        // 3) 루프백만으로 풀리는 호스트명: 실 루프백 리스너에 IPv4 우선 연결, connect 1회
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let v6_same_port = SocketAddr::new(IpAddr::V6(std::net::Ipv6Addr::LOCALHOST), addr.port());
        let c_local = CountingConnector::default();
        let api_local = Api::new(Base::parse(&format!("http://local.example:{}", addr.port())).unwrap(), None).with_test_hooks(TestHooks {
            resolve: Some(fixed_resolver("local.example", addr.port(), vec![v6_same_port, addr])),
            connect: Some(c_local.hook()),
        });
        let stream = api_local.connect(true, None).await.expect("loopback-only hostname is allowed");
        drop(stream);
        assert_eq!(c_local.calls(), 1);
        assert_eq!(c_local.targets(), vec![addr]);

        // 4) 토큰이 실리지 않는 요청(/health 등)은 원격 주소에서도 거절되지 않고 connect 를 시도한다
        let c_notoken = CountingConnector::default();
        let api_notoken = Api::new(Base::parse("http://remote.example:8000").unwrap(), None).with_test_hooks(TestHooks {
            resolve: Some(fixed_resolver("remote.example", 8000, vec![remote_ip])),
            connect: Some(c_notoken.hook()),
        });
        assert!(matches!(api_notoken.connect(false, None).await, Err(ApiError::Unreachable(_))));
        assert_eq!(c_notoken.calls(), 1, "tokenless request is not refused before connect");
    }

    #[tokio::test(flavor = "current_thread")]
    async fn no_connection_opens_once_the_start_by_has_passed() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let api = Api::new(Base::parse(&format!("http://{}", listener.local_addr().unwrap())).unwrap(), None);
        let err = api.call(Method::GET, "/health", None, HEALTH_TIMEOUT, Some(Instant::now())).await.unwrap_err();
        assert!(err.to_string().contains("out of time to connect"), "{err}");
        let reached = tokio::time::timeout(Duration::from_millis(200), listener.accept()).await;
        assert!(reached.is_err(), "the server never saw a connection");
    }

    #[test]
    fn display_matches_python_str() {
        let err = ApiError::Status { status: 409, detail: "busy".into() };
        assert_eq!(err.to_string(), "409: busy");
        assert_eq!(err.detail(), "busy");
    }
}
