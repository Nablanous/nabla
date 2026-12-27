//! 데몬을 실제 소켓에 띄워 바깥에서 잰다 — 경계(전송 · 토큰 · 교차 출처), `/health`, 화면 파일(`.br`), HTTP · WebSocket 넘기기(가짜 파이썬
//! 백엔드를 같은 시험 안에 띄운다 — 자격 판정은 파이썬 `ApiAuth` · `local_ui_verdict` 의 꼴을 흉내 낸다), 옮긴 길(비용 · 기억 · 엔진 층 · 터미널),
//! 그리고 실제 실행 파일이 흐름이 열린 채로도 stdin EOF 에 정해진 시간 안에 끝나는지.

use std::io::{BufRead, BufReader, Read as _, Write as _};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::State;
use axum::extract::ws::{Message as AxMessage, WebSocketUpgrade};
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get, post};
use futures_util::{SinkExt, StreamExt};
use nablad::{AppState, Config};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio_tungstenite::tungstenite::protocol::CloseFrame;
use tokio_tungstenite::tungstenite::protocol::frame::coding::CloseCode;
use tokio_tungstenite::tungstenite::{self, client::IntoClientRequest};

const TOKEN: &str = "test-instance-token-0123456789";
const SESSION: &str = "nabla_session=ok";

/// 가짜 파이썬 백엔드가 쥔 것 — 받은 요청 수, 허용 출처(데몬의 출처), 받은 닫기 틀의 코드.
#[derive(Clone, Default)]
struct Seen {
    hits: Arc<AtomicUsize>,
    allowed_origin: Arc<Mutex<String>>,
    own_host: Arc<Mutex<String>>,
    close_code: Arc<Mutex<Option<u16>>>,
}

struct Upstream {
    addr: SocketAddr,
    seen: Seen,
}

fn header(headers: &HeaderMap, name: &str) -> Option<String> {
    headers.get(name).and_then(|v| v.to_str().ok()).map(str::to_owned)
}

async fn echo(method: Method, uri: Uri, headers: HeaderMap, body: Bytes) -> Response {
    axum::Json(json!({
        "method": method.as_str(), "path": uri.path(), "query": uri.query(),
        "cookie": header(&headers, "cookie"), "host": header(&headers, "host"), "origin": header(&headers, "origin"),
        "authorization": header(&headers, "authorization").is_some(),
        "forwarded": header(&headers, "x-forwarded-for").is_some() || header(&headers, "forwarded").is_some(),
        "connection_token": header(&headers, "x-hop"),
        "body_len": body.len(), "body_sha256": hex::encode(Sha256::digest(&body)),
    }))
    .into_response()
}

/// 파이썬 `transport_verdict` 의 Host 꼴 — 위 백엔드가 자기 주소로 온 요청만 자기 PC 의 직접 요청으로 본다.
fn own_host(seen: &Seen, headers: &HeaderMap) -> bool {
    header(headers, "host").as_deref() == Some(seen.own_host.lock().unwrap().as_str())
}

/// 파이썬 `local_ui_verdict(bootstrap=True)` 의 꼴 — 허용 출처 · 같은 출처 · CORS fetch · 자기 Host · 프록시 흔적 없음.
async fn bootstrap(State(seen): State<Seen>, headers: HeaderMap) -> Response {
    let origin_ok = header(&headers, "origin").as_deref() == Some(seen.allowed_origin.lock().unwrap().as_str());
    let fetch_ok = header(&headers, "sec-fetch-site").as_deref() == Some("same-origin")
        && header(&headers, "sec-fetch-mode").as_deref() == Some("cors")
        && header(&headers, "sec-fetch-dest").as_deref() == Some("empty");
    if !(origin_ok && fetch_ok && own_host(&seen, &headers) && header(&headers, "x-forwarded-for").is_none()) {
        return (StatusCode::FORBIDDEN, axum::Json(json!({"detail": "Local UI Origin required"}))).into_response();
    }
    ([("set-cookie", format!("{SESSION}; HttpOnly; SameSite=Strict; Path=/"))], axum::Json(json!({"ok": true}))).into_response()
}

fn has_session(headers: &HeaderMap) -> bool {
    header(headers, "cookie").is_some_and(|c| c.split(';').any(|p| p.trim() == SESSION))
}

/// 파이썬 `ApiAuth` 의 꼴 — 세션 쿠키(자기 Host 로 온 것) 또는 실행 토큰이 있어야 한다.
async fn protected(State(seen): State<Seen>, headers: HeaderMap) -> Response {
    let token = header(&headers, "authorization").as_deref() == Some(&format!("Bearer {TOKEN}"));
    if (has_session(&headers) && own_host(&seen, &headers)) || token {
        return axum::Json(json!({"user": "owner"})).into_response();
    }
    (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "Authentication required"}))).into_response()
}

async fn start_upstream() -> Upstream {
    let seen = Seen::default();
    let counter = seen.hits.clone();
    let app = Router::new()
        .route("/api/echo", any(echo))
        .route("/api/auth/bootstrap", post(bootstrap))
        .route("/api/protected", get(protected))
        .route("/api/usage/api-cost", get(|uri: Uri| async move { axum::Json(json!({"source": "python", "query": uri.query()})) }))
        .route(
            "/api/teapot",
            get(|| async {
                (StatusCode::IM_A_TEAPOT, [("x-upstream", "yes"), ("connection", "x-hop"), ("x-hop", "drop-me")], "short and stout")
            }),
        )
        .route(
            "/api/stream",
            get(|| async {
                let chunks = futures_util::stream::iter(0..3).then(|i| async move {
                    tokio::time::sleep(Duration::from_millis(30)).await;
                    Ok::<_, std::io::Error>(Bytes::from(format!("chunk-{i};")))
                });
                Response::new(Body::from_stream(chunks))
            }),
        )
        .route(
            "/api/forever",
            get(|| async {
                let chunks = futures_util::stream::iter(0u64..).then(|i| async move {
                    tokio::time::sleep(Duration::from_millis(100)).await;
                    Ok::<_, std::io::Error>(Bytes::from(format!("data: {i}\n\n")))
                });
                ([("content-type", "text/event-stream")], Body::from_stream(chunks)).into_response()
            }),
        )
        .route(
            "/api/ws-echo",
            get(|State(seen): State<Seen>, upgrade: WebSocketUpgrade, headers: HeaderMap| async move {
                if !has_session(&headers) && header(&headers, "authorization").is_none() {
                    return (StatusCode::FORBIDDEN, "no session").into_response();
                }
                let cookie = header(&headers, "cookie").unwrap_or_default();
                let host_ok = own_host(&seen, &headers);
                upgrade.on_upgrade(move |mut socket| async move {
                    while let Some(Ok(msg)) = socket.recv().await {
                        match msg {
                            AxMessage::Text(t) if t.as_str() == "close-me" => {
                                let frame = axum::extract::ws::CloseFrame { code: 4100, reason: "server done".into() };
                                let _ = socket.send(AxMessage::Close(Some(frame))).await;
                            }
                            AxMessage::Text(t) => {
                                let reply = format!("echo:{}|cookie:{cookie}|host_ok:{host_ok}", t.as_str());
                                let _ = socket.send(AxMessage::Text(reply.into())).await;
                            }
                            AxMessage::Close(frame) => {
                                *seen.close_code.lock().unwrap() = frame.map(|f| f.code);
                                break;
                            }
                            _ => {}
                        }
                    }
                })
            }),
        )
        .route(
            "/api/ws-headers",
            get(|upgrade: WebSocketUpgrade, headers: HeaderMap| async move {
                // 받은 핸드셰이크 머리를 첫 메시지로 돌려준다 — 파이썬의 `local_ui_verdict` 가 WebSocket 에서 읽는 칸들이다
                let seen = json!({
                    "origin": header(&headers, "origin"), "sec_fetch_site": header(&headers, "sec-fetch-site"),
                    "sec_fetch_mode": header(&headers, "sec-fetch-mode"), "sec_fetch_dest": header(&headers, "sec-fetch-dest"),
                    "host": header(&headers, "host"),
                });
                upgrade.on_upgrade(move |mut socket| async move {
                    let _ = socket.send(AxMessage::Text(seen.to_string().into())).await;
                    let _ = socket.recv().await;
                })
            }),
        )
        .layer(axum::middleware::from_fn(move |req: axum::extract::Request, next: axum::middleware::Next| {
            let counter = counter.clone();
            async move {
                counter.fetch_add(1, Ordering::SeqCst);
                next.run(req).await
            }
        }))
        .with_state(seen.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    *seen.own_host.lock().unwrap() = addr.to_string();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    Upstream { addr, seen }
}

struct Daemon {
    base: String,
    addr: SocketAddr,
    stop: Option<tokio::sync::oneshot::Sender<()>>,
    /// `serve` 가 돌아오면 끝나는 일 — 종료가 상한 안에 끝나는지 재는 시험이 기다린다.
    done: Option<tokio::task::JoinHandle<()>>,
}

impl Drop for Daemon {
    fn drop(&mut self) {
        if let Some(stop) = self.stop.take() {
            let _ = stop.send(());
        }
    }
}

fn parity_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../nabla-core/tests/parity/usage")
}

fn config(root: &Path, dist: Option<&Path>, upstream: Option<SocketAddr>) -> Config {
    Config {
        frontend_dist: dist.map(Path::to_path_buf),
        upstream: upstream.map(|a| format!("http://{a}").parse().unwrap()),
        instance: "test-instance".into(),
        ..Config::local(root, TOKEN)
    }
}

async fn start(config: Config) -> Daemon {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let state = AppState::new(config);
    let (tx, rx) = tokio::sync::oneshot::channel::<()>();
    let done = tokio::spawn(async move {
        nablad::serve(state, listener, async {
            let _ = rx.await;
        })
        .await
        .unwrap()
    });
    Daemon { base: format!("http://{addr}"), addr, stop: Some(tx), done: Some(done) }
}

fn client() -> reqwest::Client {
    reqwest::Client::builder().no_proxy().build().unwrap()
}

async fn json_of(resp: reqwest::Response) -> Value {
    serde_json::from_str(&resp.text().await.unwrap()).unwrap()
}

/// 머리를 손으로 적은 HTTP/1.1 요청 하나의 상태 코드 — 겹친 Host · Origin 처럼 클라이언트 라이브러리가 짓지 않는 요청을 보낸다.
async fn raw_status(addr: SocketAddr, head: String) -> u16 {
    tokio::task::spawn_blocking(move || {
        let mut s = std::net::TcpStream::connect(addr).unwrap();
        s.write_all(head.as_bytes()).unwrap();
        let mut text = String::new();
        let _ = s.read_to_string(&mut text);
        text.split_whitespace().nth(1).and_then(|c| c.parse().ok()).unwrap_or(0)
    })
    .await
    .unwrap()
}

#[tokio::test]
async fn health_is_public_and_names_the_daemon() {
    let d = start(config(&parity_root(), None, None)).await;
    let resp = client().get(format!("{}/health", d.base)).send().await.unwrap();
    assert_eq!(resp.status(), 200);
    let body = json_of(resp).await;
    assert_eq!(
        (body["status"].as_str(), body["daemon"].as_str(), body["instance"].as_str()),
        (Some("ok"), Some("nablad"), Some("test-instance"))
    );
}

#[tokio::test]
async fn the_transport_boundary_refuses_rebinding_other_ports_traces_and_duplicates() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    let c = client();
    let echo = format!("{}/api/echo", d.base);
    let status = |r: reqwest::RequestBuilder| async move { r.bearer_auth(TOKEN).send().await.unwrap().status().as_u16() };
    assert_eq!(status(c.get(&echo).header("host", "evil.example")).await, 403, "DNS rebinding");
    assert_eq!(status(c.get(format!("{}/health", d.base)).header("host", "attacker.test:80")).await, 403);
    assert_eq!(status(c.get(&echo).header("host", "127.0.0.1:1")).await, 403, "another port pretending to be this listener");
    assert_eq!(status(c.get(&echo).header("host", "localhost")).await, 403, "no port means 80, not this listener");
    assert_eq!(status(c.get(&echo).header("x-forwarded-for", "10.0.0.5")).await, 403, "a proxy trace");
    assert_eq!(status(c.get(&echo).header("forwarded", "for=10.0.0.5")).await, 403);
    assert_eq!(status(c.get(&echo).header("tailscale-user-login", "someone@example.com")).await, 403);
    assert_eq!(status(c.get(&echo).header("x-nabla-ingress", "lan")).await, 403, "a request from the LAN listener");
    let host = d.addr.to_string();
    let twice =
        format!("GET /api/echo HTTP/1.1\r\nHost: {host}\r\nHost: {host}\r\nAuthorization: Bearer {TOKEN}\r\nConnection: close\r\n\r\n");
    assert_eq!(raw_status(d.addr, twice).await, 403, "a doubled Host");
    let origins = format!(
        "GET /api/echo HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\nOrigin: http://{host}\r\nAuthorization: Bearer {TOKEN}\r\nConnection: close\r\n\r\n"
    );
    assert_eq!(raw_status(d.addr, origins).await, 403, "a doubled Origin");
    // 보이는 ASCII 가 아닌 Origin — 없는 Origin 으로 읽으면 같은 출처 검사를 건너뛴다. GET 이어도 거절한다
    for odd in ["http://127.0.0.1\u{ff}", "http://\u{e9}vil.example", "\u{80}"] {
        let unreadable = format!(
            "GET /api/echo HTTP/1.1\r\nHost: {host}\r\nOrigin: {odd}\r\nAuthorization: Bearer {TOKEN}\r\nConnection: close\r\n\r\n"
        );
        assert_eq!(raw_status(d.addr, unreadable).await, 403, "an unreadable Origin {odd:?}");
    }
    // 출처를 적는 꼴이 아닌 ASCII Origin — 읽기 메서드(GET · HEAD · OPTIONS)여도 거절한다
    for method in ["GET", "HEAD", "OPTIONS"] {
        for malformed in ["not a url", "http://", "http://127.0.0.1:9000/path", "http://[:::1]", "http://[1::2::3]", "http://[]"] {
            let head = format!(
                "{method} /api/echo HTTP/1.1\r\nHost: {host}\r\nOrigin: {malformed}\r\nAuthorization: Bearer {TOKEN}\r\nConnection: close\r\n\r\n"
            );
            assert_eq!(raw_status(d.addr, head).await, 403, "{method} with the Origin {malformed:?}");
        }
    }
    let mut traced = format!("ws://{}/api/ws-echo", d.addr).into_client_request().unwrap();
    traced.headers_mut().insert("authorization", format!("Bearer {TOKEN}").parse().unwrap());
    traced.headers_mut().insert("x-forwarded-for", "10.0.0.5".parse().unwrap());
    assert!(
        matches!(tokio_tungstenite::connect_async(traced).await, Err(tungstenite::Error::Http(r)) if r.status() == 403),
        "WebSockets too"
    );
    assert_eq!(up.seen.hits.load(Ordering::SeqCst), 0, "no refused request reached the upstream");
    assert_eq!(status(c.get(&echo).header("host", host.as_str())).await, 200, "the listener's own Host passes");
}

#[tokio::test]
async fn native_routes_need_the_token_and_proxied_routes_leave_credentials_to_python() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    let c = client();
    let native = format!("{}/api/native/usage/api-cost", d.base);
    let missing = c.get(&native).send().await.unwrap();
    assert_eq!(missing.status(), 401);
    assert_eq!(missing.headers()["www-authenticate"], "Bearer");
    assert_eq!(c.get(&native).bearer_auth("wrong-token-wrong-token").send().await.unwrap().status(), 401);
    assert_eq!(c.get(&native).header("cookie", SESSION).send().await.unwrap().status(), 401, "a cookie is not a native credential");

    let protected = format!("{}/api/protected", d.base);
    let anonymous = c.get(&protected).send().await.unwrap();
    assert_eq!(
        (anonymous.status(), json_of(anonymous).await["detail"].clone()),
        (StatusCode::UNAUTHORIZED, json!("Authentication required")),
        "Python answers"
    );
    let relay_token = c.get(&protected).bearer_auth("ndr_engine_relay_token").send().await.unwrap();
    assert_eq!(relay_token.status(), 401, "a bearer this daemon does not know is Python's to judge");
    assert_eq!(c.get(&protected).bearer_auth(TOKEN).send().await.unwrap().status(), 200);
    let foreign = c.post(format!("{}/api/echo", d.base)).bearer_auth(TOKEN).header("origin", "https://evil.example").send().await.unwrap();
    assert_eq!(foreign.status(), 403, "cross-origin writes are refused even with the token");
    assert_eq!(up.seen.hits.load(Ordering::SeqCst), 3, "the three proxied requests reached Python, the refused one did not");
}

#[tokio::test]
async fn a_cookie_less_bootstrap_and_the_session_it_issues_work_through_the_daemon() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    // 띄우는 쪽은 이 데몬의 출처를 파이썬의 허용 출처에 더한다 — 가짜 백엔드에도 그 출처만 허용한다
    let origin = format!("http://{}", d.addr);
    *up.seen.allowed_origin.lock().unwrap() = origin.clone();
    let c = client();
    let browser = |r: reqwest::RequestBuilder| {
        r.header("origin", origin.as_str())
            .header("sec-fetch-site", "same-origin")
            .header("sec-fetch-mode", "cors")
            .header("sec-fetch-dest", "empty")
    };
    let boot = browser(c.post(format!("{}/api/auth/bootstrap", d.base))).send().await.unwrap();
    assert_eq!(boot.status(), 200, "the cookie-less bootstrap reaches Python and passes its local UI check through the daemon");
    let cookie = boot.headers()["set-cookie"].to_str().unwrap().to_owned();
    assert!(cookie.starts_with(SESSION), "{cookie}");
    let other_site = c.post(format!("{}/api/auth/bootstrap", d.base)).header("sec-fetch-site", "cross-site").send().await.unwrap();
    assert_eq!(other_site.status(), 403, "Python still refuses a bootstrap that is not the local UI");

    let session = SESSION;
    let me =
        c.get(format!("{}/api/protected", d.base)).header("cookie", session).header("sec-fetch-site", "same-origin").send().await.unwrap();
    assert_eq!(json_of(me).await["user"], "owner", "the session cookie works over HTTP");

    let mut req = format!("ws://{}/api/ws-echo", d.addr).into_client_request().unwrap();
    req.headers_mut().insert("cookie", session.parse().unwrap());
    req.headers_mut().insert("origin", origin.parse().unwrap());
    let (mut ws, _) = tokio_tungstenite::connect_async(req).await.unwrap();
    ws.send(tungstenite::Message::text("hello")).await.unwrap();
    let reply = tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().unwrap().unwrap();
    assert_eq!(
        reply.into_text().unwrap().as_str(),
        format!("echo:hello|cookie:{session}|host_ok:true"),
        "and over a WebSocket, with the upstream's own Host"
    );
}

#[tokio::test]
async fn websocket_handshakes_reach_python_with_the_browsers_fetch_metadata() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    let origin = format!("http://{}", d.addr);
    let mut req = format!("ws://{}/api/ws-headers", d.addr).into_client_request().unwrap();
    for (name, value) in
        [("origin", origin.as_str()), ("sec-fetch-site", "same-origin"), ("sec-fetch-mode", "websocket"), ("sec-fetch-dest", "websocket")]
    {
        req.headers_mut().insert(name, value.parse().unwrap());
    }
    let (mut ws, _) = tokio_tungstenite::connect_async(req).await.unwrap();
    let first = tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().unwrap().unwrap();
    let seen: Value = serde_json::from_str(first.into_text().unwrap().as_str()).unwrap();
    assert_eq!(
        seen,
        json!({"origin": origin, "sec_fetch_site": "same-origin", "sec_fetch_mode": "websocket", "sec_fetch_dest": "websocket",
               "host": up.addr.to_string()}),
        "Python judges the same Fetch Metadata on a WebSocket as on HTTP"
    );
}

#[tokio::test]
async fn http_requests_and_responses_pass_through_with_the_upstreams_host() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    let c = client();
    let payload: Vec<u8> = (0..1_500_000u32).map(|i| (i % 251) as u8).collect();
    let resp = c
        .put(format!("{}/api/echo?x=1&y=%ED%95%9C", d.base))
        .bearer_auth(TOKEN)
        .header("cookie", "a=1; b=2")
        .header("origin", format!("http://{}", d.addr))
        .body(payload.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let seen = json_of(resp).await;
    assert_eq!(seen["method"], "PUT");
    assert_eq!(seen["path"], "/api/echo");
    assert_eq!(seen["query"], "x=1&y=%ED%95%9C");
    assert_eq!(seen["cookie"], "a=1; b=2");
    assert_eq!(seen["host"].as_str(), Some(up.addr.to_string().as_str()), "Python sees its own address, so its port check holds");
    assert_eq!(seen["origin"].as_str(), Some(format!("http://{}", d.addr).as_str()), "the Origin is not rewritten");
    assert_eq!(seen["forwarded"], false, "nablad adds no forwarding trace");
    assert_eq!(seen["body_len"], payload.len());
    assert_eq!(seen["body_sha256"], hex::encode(Sha256::digest(&payload)));

    let teapot = c.get(format!("{}/api/teapot", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(teapot.status(), 418);
    assert_eq!(teapot.headers()["x-upstream"], "yes");
    assert!(teapot.headers().get("x-hop").is_none(), "headers named in Connection are hop-by-hop");
    assert_eq!(teapot.text().await.unwrap(), "short and stout");

    let mut stream = c.get(format!("{}/api/stream", d.base)).bearer_auth(TOKEN).send().await.unwrap().bytes_stream();
    let mut got = Vec::new();
    while let Some(chunk) = stream.next().await {
        got.extend_from_slice(&chunk.unwrap());
    }
    assert_eq!(String::from_utf8(got).unwrap(), "chunk-0;chunk-1;chunk-2;");

    let none = start(config(&parity_root(), None, None)).await;
    assert_eq!(c.get(format!("{}/api/echo", none.base)).bearer_auth(TOKEN).send().await.unwrap().status(), 502);
}

fn ws_request(d: &Daemon, path: &str) -> tungstenite::handshake::client::Request {
    let mut req = format!("ws://{}{path}", d.addr).into_client_request().unwrap();
    req.headers_mut().insert("authorization", format!("Bearer {TOKEN}").parse().unwrap());
    req
}

#[tokio::test]
async fn websockets_are_relayed_with_their_credentials_and_close_frames() {
    let up = start_upstream().await;
    let d = start(config(&parity_root(), None, Some(up.addr))).await;
    let mut req = ws_request(&d, "/api/ws-echo");
    req.headers_mut().insert("cookie", "nabla_session=xyz".parse().unwrap());
    let (mut ws, _) = tokio_tungstenite::connect_async(req).await.unwrap();
    ws.send(tungstenite::Message::text("ping-1")).await.unwrap();
    let reply = tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().unwrap().unwrap();
    assert_eq!(reply.into_text().unwrap().as_str(), "echo:ping-1|cookie:nabla_session=xyz|host_ok:true");
    // 클라이언트가 닫으면 그 코드가 위까지 간다
    ws.send(tungstenite::Message::Close(Some(CloseFrame { code: CloseCode::from(4321), reason: "done".into() }))).await.unwrap();
    while let Ok(Some(Ok(_))) = tokio::time::timeout(Duration::from_secs(5), ws.next()).await {}
    let deadline = Instant::now() + Duration::from_secs(5);
    while up.seen.close_code.lock().unwrap().is_none() && Instant::now() < deadline {
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!(*up.seen.close_code.lock().unwrap(), Some(4321), "the client's close code reached Python");

    // 위가 닫으면 그 코드가 클라이언트까지 온다
    let (mut ws, _) = tokio_tungstenite::connect_async(ws_request(&d, "/api/ws-echo")).await.unwrap();
    ws.send(tungstenite::Message::text("close-me")).await.unwrap();
    let closed = tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().unwrap().unwrap();
    match closed {
        tungstenite::Message::Close(Some(frame)) => assert_eq!((u16::from(frame.code), frame.reason.as_str()), (4100, "server done")),
        other => panic!("expected Python's close frame, got {other:?}"),
    }

    // 32 MiB 를 넘는 메시지는 위로 가지 않는다
    let (mut ws, _) = tokio_tungstenite::connect_async(ws_request(&d, "/api/ws-echo")).await.unwrap();
    let before = up.seen.hits.load(Ordering::SeqCst);
    let _ = ws.send(tungstenite::Message::binary(vec![0u8; nablad::proxy::MAX_WS_MESSAGE_BYTES + 1])).await;
    let ended = tokio::time::timeout(Duration::from_secs(10), async {
        loop {
            match ws.next().await {
                Some(Ok(tungstenite::Message::Close(_))) | Some(Err(_)) | None => break,
                _ => {}
            }
        }
    })
    .await;
    assert!(ended.is_ok(), "an oversized message ends the relay");
    assert_eq!(up.seen.hits.load(Ordering::SeqCst), before, "no new upstream request");

    let mut foreign = ws_request(&d, "/api/ws-echo");
    foreign.headers_mut().insert("origin", "https://evil.example".parse().unwrap());
    match tokio_tungstenite::connect_async(foreign).await {
        Err(tungstenite::Error::Http(resp)) => assert_eq!(resp.status(), 403, "cross-site WebSocket hijacking is refused"),
        other => panic!("expected a refusal, got {:?}", other.map(|_| ())),
    }
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn static_files_serve_brotli_decode_for_old_clients_and_fall_back_for_routes() {
    let dist = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(dist.path().join("assets")).unwrap();
    std::fs::write(dist.path().join("index.html"), "<html>nabla</html>").unwrap();
    let js = "console.log('nabla native');".repeat(50);
    let css = "body { color: black; }".repeat(80);
    let compress = |text: &str| {
        let mut out = Vec::new();
        brotli::BrotliCompress(&mut text.as_bytes(), &mut out, &brotli::enc::BrotliEncoderParams::default()).unwrap();
        out
    };
    std::fs::write(dist.path().join("assets/app.js"), &js).unwrap();
    std::fs::write(dist.path().join("assets/app.js.br"), compress(&js)).unwrap();
    std::fs::write(dist.path().join("assets/only.css.br"), compress(&css)).unwrap();
    // `.br` 짝 자리에 화면 폴더 밖을 가리키는 링크를 둔다 — 따라가면 폴더 밖의 파일이 압축본인 척 나간다
    std::fs::write(dist.path().join("assets/leak.js"), "plain leak.js").unwrap();
    let outside = tempfile::tempdir().unwrap();
    std::fs::write(outside.path().join("secret.txt"), "outside the frontend").unwrap();
    #[cfg(windows)]
    {
        let status = Command::new("cmd")
            .args(["/C", "mklink", "/J"])
            .arg(dist.path().join("assets").join("leak.js.br"))
            .arg(outside.path())
            .stdout(Stdio::null())
            .status()
            .unwrap();
        assert!(status.success());
    }
    #[cfg(unix)]
    std::os::unix::fs::symlink(outside.path().join("secret.txt"), dist.path().join("assets/leak.js.br")).unwrap();
    let d = start(config(&parity_root(), Some(dist.path()), None)).await;
    let c = client();
    let get = |path: &str, enc: Option<&str>, accept: Option<&str>| {
        let mut r = c.get(format!("{}{path}", d.base));
        if let Some(e) = enc {
            r = r.header("accept-encoding", e);
        }
        if let Some(a) = accept {
            r = r.header("accept", a);
        }
        r.send()
    };

    let br = get("/assets/app.js", Some("gzip, br"), None).await.unwrap();
    assert_eq!(br.headers()["content-encoding"], "br");
    assert_eq!(br.headers()["content-type"], "text/javascript");
    assert_eq!(br.headers()["cache-control"], "public, max-age=31536000, immutable");
    assert_eq!(br.bytes().await.unwrap().to_vec(), compress(&js));
    let plain = get("/assets/app.js", Some("gzip"), None).await.unwrap();
    assert!(plain.headers().get("content-encoding").is_none());
    assert_eq!(plain.text().await.unwrap(), js);
    let decoded = get("/assets/only.css", None, None).await.unwrap();
    assert_eq!(decoded.headers()["content-type"], "text/css");
    assert_eq!(decoded.text().await.unwrap(), css, "a .br-only asset is decoded for clients without brotli");
    assert_eq!(get("/assets/only.css", Some("br"), None).await.unwrap().headers()["content-encoding"], "br");
    let leak = get("/assets/leak.js", Some("br"), None).await.unwrap();
    assert!(leak.headers().get("content-encoding").is_none(), "the linked sidecar is not served");
    assert_eq!(leak.text().await.unwrap(), "plain leak.js");

    let page = get("/settings/memory", None, Some("text/html,application/xhtml+xml")).await.unwrap();
    assert_eq!(page.status(), 200);
    assert_eq!(page.headers()["cache-control"], "no-cache");
    assert_eq!(page.text().await.unwrap(), "<html>nabla</html>");
    assert_eq!(get("/", None, None).await.unwrap().text().await.unwrap(), "<html>nabla</html>");
    assert_eq!(get("/assets/missing.js", None, Some("text/html")).await.unwrap().status(), 404, "an asset path never gets index.html");
    assert_eq!(get("/settings/memory", None, Some("application/json")).await.unwrap().status(), 404);
    assert_eq!(get("/..%2f..%2fCargo.toml", None, None).await.unwrap().status(), 404);
    assert_eq!(get("/assets%5c..%5c..%5cindex.html", None, None).await.unwrap().status(), 404);
}

#[cfg(any(windows, target_os = "linux"))]
const ASSETS_CACHE: &str = "public, max-age=31536000, immutable";
#[cfg(any(windows, target_os = "linux"))]
const OVERLONG_ANNOUNCED: usize = 4 * 64 * 1024;

#[cfg(any(windows, target_os = "linux"))]
fn brotli_of(raw: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    brotli::BrotliCompress(&mut &raw[..], &mut out, &brotli::enc::BrotliEncoderParams::default()).unwrap();
    out
}

/// 압축 바이트가 꼭 `size` 인 Brotli 흐름과 그 원문 — 눌리지 않는 바이트라 압축 길이가 원문 길이를 따라 한 바이트씩 움직인다.
#[cfg(any(windows, target_os = "linux"))]
fn brotli_of_exact_size(size: usize) -> (Vec<u8>, Vec<u8>) {
    let mut state = 0x2545_f491_4f6c_dd1d_u64;
    let noise: Vec<u8> = (0..size)
        .map(|_| {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 24) as u8
        })
        .collect();
    let mut len = size;
    for _ in 0..16 {
        let stored = brotli_of(&noise[..len]);
        if stored.len() == size {
            return (noise[..len].to_vec(), stored);
        }
        len = (len + size)
            .checked_sub(stored.len())
            .filter(|&n| n <= size)
            .expect("incompressible bytes keep their stored size near their own");
    }
    panic!("found no Brotli stream of exactly {size} bytes");
}

/// 미리 압축한 화면 묶음(D685 M3) — `desktop/scripts/lib.mjs` 의 precompressBundle 처럼 원본 없이 `.br` 만 두고 뿌리에 크기 표를 쓴다.
/// 기대하는 응답은 백엔드의 같은 층(`backend/static_ui.py` 의 `_Precompressed`, `tests/surface/test_static_ui.py`)의 꼴이다.
#[cfg(any(windows, target_os = "linux"))]
struct Packed {
    dist: tempfile::TempDir,
    script: Vec<u8>,
    big: Vec<u8>,
}

#[cfg(any(windows, target_os = "linux"))]
impl Packed {
    fn new() -> Packed {
        let dist = tempfile::tempdir().unwrap();
        let root = dist.path();
        std::fs::create_dir_all(root.join("assets")).unwrap();
        std::fs::write(root.join("index.html"), "<html>nabla</html>").unwrap();
        std::fs::write(root.join("assets/plain.js"), "console.log('plain');").unwrap();
        let script = "export const value = 1;\n".repeat(400).into_bytes();
        let big = b"0123456789abcdef".repeat(64 * 1024);
        let store = |name: &str, raw: &[u8]| {
            let stored = brotli_of(raw);
            std::fs::write(root.join(name), &stored).unwrap();
            stored.len()
        };
        let packed = store("assets/packed.js.br", &script);
        let wasm = store("assets/big.wasm.br", &big);
        let stale = store("assets/stale.js.br", &script);
        let liar = store("assets/liar.js.br", &script);
        let overlong = store("assets/overlong.wasm.br", &big);
        store("assets/unlisted.js.br", &script);
        // 첫 바이트(창 크기 9 - 예약된 값)에서 풀기가 실패하는 `.br` — HEAD · 304 가 풀었다면 500 이 된다
        let damaged = b"\x11 is not brotli".to_vec();
        std::fs::write(root.join("assets/damaged.js.br"), &damaged).unwrap();
        let files = json!({
            "assets/packed.js": [packed, script.len()],
            "assets/big.wasm": [wasm, big.len()],
            "assets/stale.js": [stale + 1, script.len()],
            "assets/liar.js": [liar, script.len() + 10],
            // 해독기가 64 KiB 씩 내므로 넷째 조각에서 알린 길이에 꼭 닿고, 그 뒤로도 바이트가 남는다
            "assets/overlong.wasm": [overlong, OVERLONG_ANNOUNCED],
            "assets/damaged.js": [damaged.len(), 12345],
        });
        std::fs::write(root.join(".nabla-br-meta.json"), json!({"schema": 1, "files": files}).to_string()).unwrap();
        Packed { dist, script, big }
    }

    fn stored_len(&self, rel: &str) -> String {
        std::fs::metadata(self.dist.path().join(format!("{rel}.br"))).unwrap().len().to_string()
    }
}

#[cfg(any(windows, target_os = "linux"))]
fn header_of<'a>(resp: &'a reqwest::Response, name: &str) -> Option<&'a str> {
    resp.headers().get(name).map(|v| v.to_str().unwrap())
}

/// 답이 온전히 도착했는가. 데몬은 몸을 끝까지 낼 수 없으면 연결을 끊는데, PC 가 바쁘면 그 순간이 머리를 내보내기 전일 수 있다 — 그때는 `send` 부터
/// 실패하고, 그것도 온전히 온 것이 아니다. 데몬에 닿지 못한 실패는 여기서 말하는 끊김이 아니다. 머리가 왔으면 `announced` 와 같은 길이를 말해야 한다.
#[cfg(any(windows, target_os = "linux"))]
async fn arrives_whole(sent: reqwest::Result<reqwest::Response>, announced: Option<usize>) -> bool {
    match sent {
        Ok(resp) => {
            if let Some(len) = announced {
                assert_eq!(header_of(&resp, "content-length"), Some(len.to_string().as_str()));
            }
            resp.status() == 200 && resp.bytes().await.is_ok()
        }
        Err(err) => {
            assert!(err.is_request() && !err.is_connect() && !err.is_timeout(), "the daemon did not take the request: {err:?}");
            false
        }
    }
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn the_size_table_is_never_served() {
    let packed = Packed::new();
    let d = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let c = client();
    for path in [
        "/.nabla-br-meta.json",
        "/.NABLA-BR-META.JSON",
        "/.nabla-br-meta.json:x",
        "/.nabla-br-meta.json::$DATA",
        "/.nabla-br-meta.json.",
        "/.nabla-br-meta.json/",
        "/assets/..%5c.nabla-br-meta.json",
        "/assets/%2e%2e/.nabla-br-meta.json",
    ] {
        for method in [reqwest::Method::GET, reqwest::Method::HEAD] {
            let resp = c.request(method.clone(), format!("{}{path}", d.base)).header("accept", "text/html").send().await.unwrap();
            assert_eq!(resp.status(), 404, "{method} {path}");
            assert!(!resp.text().await.unwrap().contains("schema"), "{method} {path}");
        }
    }
    // 클라이언트 라이브러리는 `..` · `.` 조각을 접어 보낸다 — 바이트 그대로의 요청줄로도 잰다
    for path in ["/assets/../.nabla-br-meta.json", "/.nabla-br-meta.json/."] {
        let head = format!("GET {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\r\n", d.addr);
        assert_eq!(raw_status(d.addr, head).await, 404, "{path}");
    }
    // 이름이 아니라 파일로도 막는다 — 같은 파일을 가리키는 다른 이름(하드 링크, NTFS 가 만든 8.3 짧은 이름)
    let meta = packed.dist.path().join(".nabla-br-meta.json");
    std::fs::hard_link(&meta, packed.dist.path().join("assets/alias.json")).unwrap();
    let mut aliases = Vec::new();
    #[cfg(windows)]
    match short_name(&meta) {
        Some(short) => aliases.push(format!("/{short}")),
        None => eprintln!("this volume makes no 8.3 short names, so the short-name alias is not measured"),
    }
    aliases.push("/assets/alias.json".to_owned());
    for path in aliases {
        let resp = c.get(format!("{}{path}", d.base)).send().await.unwrap();
        assert_eq!(resp.status(), 404, "{path}");
        assert!(!resp.text().await.unwrap().contains("schema"), "{path}");
    }
}

/// NTFS 가 만든 8.3 짧은 파일 이름 — 볼륨이 짧은 이름을 만들지 않으면(긴 이름 그대로면) None.
#[cfg(windows)]
fn short_name(path: &Path) -> Option<String> {
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    let long: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    let mut buf = vec![0u16; 1024];
    // SAFETY: NUL 로 끝나는 긴 이름과, 쓸 수 있는 칸의 수를 그대로 넘긴다
    let n = unsafe { windows_sys::Win32::Storage::FileSystem::GetShortPathNameW(long.as_ptr(), buf.as_mut_ptr(), buf.len() as u32) };
    let n = usize::try_from(n).ok().filter(|&n| n > 0 && n < buf.len())?;
    let short = PathBuf::from(std::ffi::OsString::from_wide(&buf[..n]));
    let name = short.file_name()?.to_string_lossy().into_owned();
    (Some(name.as_str()) != path.file_name().and_then(|n| n.to_str())).then_some(name)
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn every_static_response_says_nosniff() {
    let packed = Packed::new();
    let d = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let c = client();
    let send = |method: reqwest::Method, path: &str, encoding: &str| {
        c.request(method, format!("{}{path}", d.base)).header("accept-encoding", encoding).send()
    };
    let decoded = send(reqwest::Method::GET, "/assets/packed.js", "identity").await.unwrap();
    for (name, resp) in [
        ("an original file", send(reqwest::Method::GET, "/assets/plain.js", "identity").await.unwrap()),
        ("the stored .br", send(reqwest::Method::GET, "/assets/packed.js", "br").await.unwrap()),
        ("the decoded .br", decoded),
        ("HEAD", send(reqwest::Method::HEAD, "/assets/packed.js", "identity").await.unwrap()),
        ("the page", send(reqwest::Method::GET, "/", "identity").await.unwrap()),
    ] {
        assert_eq!(resp.status(), 200, "{name}");
        assert_eq!(header_of(&resp, "x-content-type-options"), Some("nosniff"), "{name}");
    }
    let first = send(reqwest::Method::HEAD, "/assets/packed.js", "identity").await.unwrap();
    let etag = header_of(&first, "etag").expect("an ETag").to_owned();
    let again = c
        .get(format!("{}/assets/packed.js", d.base))
        .header("accept-encoding", "identity")
        .header("if-none-match", etag)
        .send()
        .await
        .unwrap();
    assert_eq!(again.status(), 304);
    assert_eq!(header_of(&again, "x-content-type-options"), Some("nosniff"), "the 304");
    let damaged = send(reqwest::Method::GET, "/assets/damaged.js", "identity").await.unwrap();
    assert_eq!(damaged.status(), 500);
    assert_eq!(header_of(&damaged, "x-content-type-options"), Some("nosniff"), "the damaged-asset 500");
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn a_head_answers_from_the_size_table_without_decoding() {
    let packed = Packed::new();
    let d = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let c = client();
    let head = |path: &str, encoding: &str| c.head(format!("{}{path}", d.base)).header("accept-encoding", encoding).send();

    let plain = head("/assets/packed.js", "identity").await.unwrap();
    assert_eq!(plain.status(), 200);
    assert_eq!(header_of(&plain, "content-length"), Some(packed.script.len().to_string().as_str()), "the decoded size from the table");
    assert_eq!(header_of(&plain, "content-encoding"), None);
    assert_eq!(header_of(&plain, "content-type"), Some("text/javascript"));
    assert_eq!(header_of(&plain, "accept-ranges"), Some("none"));
    assert_eq!(header_of(&plain, "vary"), Some("Accept-Encoding"));
    assert_eq!(header_of(&plain, "cache-control"), Some(ASSETS_CACHE));
    let etag = header_of(&plain, "etag").expect("an ETag");
    assert!(etag.starts_with("W/\"") && !etag.ends_with("-br\""), "{etag}");
    assert!(header_of(&plain, "last-modified").is_some_and(|v| v.ends_with(" GMT")));
    assert!(plain.bytes().await.unwrap().is_empty());

    let br = head("/assets/packed.js", "gzip, br").await.unwrap();
    assert_eq!(header_of(&br, "content-encoding"), Some("br"));
    assert_eq!(header_of(&br, "content-length"), Some(packed.stored_len("assets/packed.js").as_str()));
    assert!(header_of(&br, "etag").is_some_and(|e| e.ends_with("-br\"")), "the stored bytes are another representation");

    let damaged = head("/assets/damaged.js", "identity").await.unwrap();
    assert_eq!(damaged.status(), 200, "a HEAD does not decode");
    assert_eq!(header_of(&damaged, "content-length"), Some("12345"));
    let unlisted = head("/assets/unlisted.js", "identity").await.unwrap();
    assert_eq!(unlisted.status(), 200);
    assert_eq!(header_of(&unlisted, "content-length"), None, "without a recorded size there is no length to promise");
    let page = head("/", "identity").await.unwrap();
    assert_eq!(page.status(), 200);
    assert_eq!(header_of(&page, "content-length"), Some("18"));
    assert!(page.bytes().await.unwrap().is_empty());
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn a_revalidation_answers_304_without_decoding() {
    let packed = Packed::new();
    let d = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let c = client();
    let ask = |method: reqwest::Method, path: &str, encoding: &str, condition: Option<(&str, &str)>| {
        let mut req = c.request(method, format!("{}{path}", d.base)).header("accept-encoding", encoding);
        if let Some((name, value)) = condition {
            req = req.header(name, value);
        }
        req.send()
    };
    let first = ask(reqwest::Method::HEAD, "/assets/packed.js", "identity", None).await.unwrap();
    let etag = header_of(&first, "etag").expect("an ETag").to_owned();
    let modified = header_of(&first, "last-modified").expect("a Last-Modified").to_owned();
    for method in [reqwest::Method::GET, reqwest::Method::HEAD] {
        for condition in [("if-none-match", etag.as_str()), ("if-modified-since", modified.as_str()), ("if-none-match", "*")] {
            let again = ask(method.clone(), "/assets/packed.js", "identity", Some(condition)).await.unwrap();
            assert_eq!(again.status(), 304, "{method} {condition:?}");
            assert_eq!(header_of(&again, "etag"), Some(etag.as_str()));
            assert_eq!(header_of(&again, "vary"), Some("Accept-Encoding"));
            assert_eq!(header_of(&again, "cache-control"), Some(ASSETS_CACHE));
            assert_eq!((header_of(&again, "content-length"), header_of(&again, "content-encoding")), (None, None), "{condition:?}");
            assert_eq!(header_of(&again, "accept-ranges"), None, "a 304 keeps the backend's header set, which has no Accept-Ranges");
            assert!(again.bytes().await.unwrap().is_empty());
        }
    }
    let br = ask(reqwest::Method::HEAD, "/assets/packed.js", "br", None).await.unwrap();
    let br_etag = header_of(&br, "etag").expect("an ETag").to_owned();
    let other = ask(reqwest::Method::GET, "/assets/packed.js", "identity", Some(("if-none-match", br_etag.as_str()))).await.unwrap();
    assert_eq!(other.status(), 200, "another representation's ETag does not name this one");
    assert_eq!(other.bytes().await.unwrap().to_vec(), packed.script);
    let same = ask(reqwest::Method::GET, "/assets/packed.js", "br", Some(("if-none-match", br_etag.as_str()))).await.unwrap();
    assert_eq!(same.status(), 304, "each representation revalidates with its own ETag");

    let damaged = ask(reqwest::Method::HEAD, "/assets/damaged.js", "identity", None).await.unwrap();
    let damaged_etag = header_of(&damaged, "etag").expect("an ETag").to_owned();
    let unchanged =
        ask(reqwest::Method::GET, "/assets/damaged.js", "identity", Some(("if-none-match", damaged_etag.as_str()))).await.unwrap();
    assert_eq!(unchanged.status(), 304, "a revalidation does not decode");
    let decoded = ask(reqwest::Method::GET, "/assets/damaged.js", "identity", None).await.unwrap();
    assert_eq!(decoded.status(), 500, "without a condition the same file is decoded and fails");
    assert_eq!(decoded.text().await.unwrap(), "the precompressed asset is damaged");

    let plain = ask(reqwest::Method::GET, "/assets/plain.js", "identity", None).await.unwrap();
    let plain_etag = header_of(&plain, "etag").expect("an ETag").to_owned();
    let same = ask(reqwest::Method::GET, "/assets/plain.js", "identity", Some(("if-none-match", plain_etag.as_str()))).await.unwrap();
    assert_eq!(same.status(), 304, "an original file revalidates too");
    let page = ask(reqwest::Method::GET, "/", "identity", Some(("if-none-match", "*"))).await.unwrap();
    assert_eq!(page.status(), 200, "HTML is never 304");
    assert_eq!(header_of(&page, "etag"), None, "HTML carries no validators");
    assert_eq!(page.text().await.unwrap(), "<html>nabla</html>");
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn a_decoded_br_streams_its_exact_bytes() {
    let packed = Packed::new();
    let d = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let c = client();
    let get = |path: &str| c.get(format!("{}{path}", d.base)).header("accept-encoding", "identity").send();

    let wasm = get("/assets/big.wasm").await.unwrap();
    assert_eq!(wasm.status(), 200);
    assert_eq!(header_of(&wasm, "content-type"), Some("application/wasm"));
    assert_eq!(header_of(&wasm, "content-length"), Some(packed.big.len().to_string().as_str()));
    assert_eq!(header_of(&wasm, "vary"), Some("Accept-Encoding"));
    assert_eq!(header_of(&wasm, "x-content-type-options"), Some("nosniff"));
    assert_eq!(wasm.bytes().await.unwrap().to_vec(), packed.big);
    for path in ["/assets/unlisted.js", "/assets/stale.js"] {
        let resp = get(path).await.unwrap();
        assert_eq!(resp.status(), 200, "{path}");
        assert_eq!(header_of(&resp, "content-length"), None, "{path}: no trustworthy recorded size, so no length");
        assert_eq!(resp.bytes().await.unwrap().to_vec(), packed.script, "{path}");
    }
    let ranged = c.get(format!("{}/assets/packed.js", d.base)).header("accept-encoding", "identity").header("range", "bytes=0-9").send();
    let ranged = ranged.await.unwrap();
    assert_eq!(ranged.status(), 200, "a range request gets the whole file");
    assert_eq!((header_of(&ranged, "accept-ranges"), header_of(&ranged, "content-range")), (Some("none"), None));
    assert_eq!(ranged.bytes().await.unwrap().to_vec(), packed.script);
    let liar = arrives_whole(get("/assets/liar.js").await, Some(packed.script.len() + 10)).await;
    assert!(!liar, "the body stops short of the length it announced");
    let overlong = arrives_whole(get("/assets/overlong.wasm").await, Some(OVERLONG_ANNOUNCED)).await;
    assert!(!overlong, "a body that runs past its announced length at a chunk boundary is cut, not completed");
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn a_br_with_bytes_after_its_stream_is_never_served_whole() {
    let packed = Packed::new();
    let root = packed.dist.path();
    // 해독기는 입력을 64 KiB 씩 읽는다 — 흐름이 그 경계에서 끝나면 뒤의 바이트는 해독기의 버퍼에 들어오지도 않는다
    let (raw, stream) = brotli_of_exact_size(64 * 1024);
    let tail = [stream.as_slice(), b"junk"].concat();
    for name in ["tail.wasm.br", "tail-unlisted.wasm.br"] {
        std::fs::write(root.join("assets").join(name), &tail).unwrap();
    }
    let meta = root.join(".nabla-br-meta.json");
    let mut table: Value = serde_json::from_slice(&std::fs::read(&meta).unwrap()).unwrap();
    table["files"]["assets/tail.wasm"] = json!([tail.len(), raw.len()]);
    std::fs::write(&meta, table.to_string()).unwrap();
    let d = start(config(&parity_root(), Some(root), None)).await;
    let c = client();
    for path in ["/assets/tail.wasm", "/assets/tail-unlisted.wasm"] {
        let complete = arrives_whole(c.get(format!("{}{path}", d.base)).header("accept-encoding", "identity").send().await, None).await;
        assert!(!complete, "{path}: bytes after the end of the Brotli stream are damage, not a clean 200");
    }
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn a_size_table_written_after_startup_is_never_served() {
    let c = client();
    // 데몬이 선 뒤 표를 새 파일로 바꿔 넣는다 — 이름은 같고 정체는 다르다
    let packed = Packed::new();
    let swapped = start(config(&parity_root(), Some(packed.dist.path()), None)).await;
    let staged = packed.dist.path().join("table.tmp");
    std::fs::write(&staged, json!({"schema": 1, "files": {"assets/new.js": [1, 2]}}).to_string()).unwrap();
    std::fs::rename(&staged, packed.dist.path().join(".nabla-br-meta.json")).unwrap();
    // 데몬이 설 때 표가 없던 묶음에 나중에 표가 생긴다
    let bare = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(bare.path().join("assets")).unwrap();
    std::fs::write(bare.path().join("index.html"), "<html>nabla</html>").unwrap();
    let late = start(config(&parity_root(), Some(bare.path()), None)).await;
    std::fs::write(bare.path().join(".nabla-br-meta.json"), json!({"schema": 1, "files": {}}).to_string()).unwrap();
    for (d, dist) in [(&swapped, packed.dist.path()), (&late, bare.path())] {
        let meta = dist.join(".nabla-br-meta.json");
        std::fs::hard_link(&meta, dist.join("assets/alias.json")).unwrap();
        let mut aliases = vec!["/assets/alias.json".to_owned()];
        #[cfg(windows)]
        aliases.extend(short_name(&meta).map(|short| format!("/{short}")));
        for path in aliases {
            let resp = c.get(format!("{}{path}", d.base)).send().await.unwrap();
            assert_eq!(resp.status(), 404, "{path} under {}", dist.display());
            assert!(!resp.text().await.unwrap().contains("schema"), "{path}");
        }
    }
}

#[tokio::test]
async fn usage_cost_is_answered_natively_from_the_run_records() {
    let d = start(config(&parity_root(), None, None)).await;
    let c = client();
    let resp = c.get(format!("{}/api/native/usage/api-cost?period=all", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(resp.status(), 200);
    let body = json_of(resp).await;
    assert_eq!(body["source"], "files");
    assert_eq!(body["period"]["id"], "all");
    assert_eq!(body["totals"]["metered"]["calls"], 21);
    assert_eq!(body["totals"]["unmetered"]["calls"], 6);
    let bad = c.get(format!("{}/api/native/usage/api-cost?period=year", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(bad.status(), 400);
    assert_eq!(json_of(bad).await["detail"], "period must be one of: today, 7d, 30d, all");
}

#[tokio::test]
async fn usage_cost_goes_to_python_where_this_port_would_differ() {
    let up = start_upstream().await;
    let c = client();
    let root = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(root.path().join("config")).unwrap();
    std::fs::write(root.path().join("config/model-endpoints.json"), "{}").unwrap();
    let d = start(config(root.path(), None, Some(up.addr))).await;
    let resp = c.get(format!("{}/api/native/usage/api-cost?period=30d", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(json_of(resp).await, json!({"source": "python", "query": "period=30d"}), "custom endpoints price calls in Python");
    let alone = start(config(root.path(), None, None)).await;
    let refused = c.get(format!("{}/api/native/usage/api-cost", alone.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(refused.status(), 503, "without a backend it says why instead of answering differently");

    let flagged = start(Config { delegate_usage: true, ..config(&parity_root(), None, Some(up.addr)) }).await;
    let resp = c.get(format!("{}/api/native/usage/api-cost", flagged.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(json_of(resp).await["source"], "python", "the launcher can ask for it (database index)");
}

#[tokio::test]
async fn memory_entries_round_trip_through_the_native_routes() {
    let root = tempfile::tempdir().unwrap();
    let d = start(config(root.path(), None, None)).await;
    let c = client();
    let post = |body: Value| {
        c.post(format!("{}/api/native/memory/entries", d.base))
            .bearer_auth(TOKEN)
            .header("content-type", "application/json")
            .body(body.to_string())
            .send()
    };
    let patch = |id: &str, body: Value| {
        c.patch(format!("{}/api/native/memory/entries/{id}", d.base))
            .bearer_auth(TOKEN)
            .header("content-type", "application/json")
            .body(body.to_string())
            .send()
    };
    let written = json_of(post(json!({"body": "Launch window is Tuesday 09:00 KST", "tags": ["launch"]})).await.unwrap()).await;
    let id = written["id"].as_str().unwrap().to_owned();
    assert_eq!(written["status"], "confirmed");
    assert!(root.path().join("memory/memory.db").is_file());
    let found =
        json_of(c.get(format!("{}/api/native/memory/search?q=launch%20window", d.base)).bearer_auth(TOKEN).send().await.unwrap()).await;
    assert_eq!(found["results"][0]["id"].as_str(), Some(id.as_str()));
    let replaced = json_of(patch(&id, json!({"body": "Launch window is Wednesday 09:00 KST", "expected_version": 1})).await.unwrap()).await;
    assert_eq!((replaced["changed"].as_bool(), replaced["version"].as_i64()), (Some(true), Some(2)));
    let stale = patch(&id, json!({"body": "A stale edit", "expected_version": 1})).await.unwrap();
    assert_eq!(stale.status(), 409);
    let conflict = json_of(stale).await;
    assert_eq!(
        (conflict["current_version"].as_i64(), conflict["detail"].as_str()),
        (Some(2), Some("This memory has changed since you read it. Read it again"))
    );
    let retired = patch(&id, json!({"status": "retired"})).await.unwrap();
    assert_eq!(json_of(retired).await["status"], "retired");
    let after = json_of(c.get(format!("{}/api/native/memory/search?q=launch", d.base)).bearer_auth(TOKEN).send().await.unwrap()).await;
    assert!(after["results"].as_array().unwrap().is_empty());
    let gone = c.delete(format!("{}/api/native/memory/entries/{id}", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(json_of(gone).await["forgotten"], true);
    assert_eq!(c.get(format!("{}/api/native/memory/entries/{id}", d.base)).bearer_auth(TOKEN).send().await.unwrap().status(), 404);
    assert_eq!(json_of(post(json!({"body": " "})).await.unwrap()).await["detail"], "body must be non-empty text");
}

#[cfg(any(windows, target_os = "linux"))]
#[tokio::test]
async fn engine_layers_are_verified_natively() {
    let layer = tempfile::tempdir().unwrap();
    let bin = layer.path().join("server/apps/server/dist/bin.mjs");
    std::fs::create_dir_all(bin.parent().unwrap()).unwrap();
    std::fs::write(&bin, "export {};\n").unwrap();
    let raw = nabla_core::engine_verify::build_manifest(layer.path(), "0.4.2", "26.13.1", &"a".repeat(64)).unwrap();
    std::fs::write(layer.path().join(".nabla-engine.json"), &raw).unwrap();
    let digest = hex::encode(Sha256::digest(&raw));
    let d = start(config(&parity_root(), None, None)).await;
    let c = client();
    let verify = |digest: String| {
        c.post(format!("{}/api/native/engine/verify", d.base))
            .bearer_auth(TOKEN)
            .header("content-type", "application/json")
            .body(json!({"layer": layer.path(), "digest": digest}).to_string())
            .send()
    };
    let ok = verify(digest.clone()).await.unwrap();
    assert_eq!(ok.status(), 200);
    assert_eq!(json_of(ok).await["layer"]["version"], "0.4.2");
    std::fs::write(&bin, "export const changed = 1;\n").unwrap();
    let bad = verify(digest).await.unwrap();
    assert_eq!(bad.status(), 422);
    let body = json_of(bad).await;
    assert_eq!((body["code"].as_str(), body["kind"].as_str()), (Some("engine_layer"), Some("altered")));
}

#[cfg(not(any(windows, target_os = "linux")))]
#[tokio::test]
async fn static_files_and_engine_layers_fail_closed_where_opens_cannot_be_confined() {
    // 가두는 열기가 없는 시스템 — 화면 파일은 하나도 나가지 않고(경로 갈래의 index.html 도), 온전한 엔진 층도 믿지 않는다
    let dist = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(dist.path().join("assets")).unwrap();
    std::fs::write(dist.path().join("index.html"), "<html>nabla</html>").unwrap();
    std::fs::write(dist.path().join("assets/app.js"), "console.log('nabla');").unwrap();
    let d = start(config(&parity_root(), Some(dist.path()), None)).await;
    let c = client();
    assert_eq!(c.get(format!("{}/assets/app.js", d.base)).send().await.unwrap().status(), 404);
    assert_eq!(c.get(format!("{}/", d.base)).send().await.unwrap().status(), 404);
    let page = c.get(format!("{}/settings/memory", d.base)).header("accept", "text/html").send().await.unwrap();
    assert_eq!(page.status(), 404, "the route fallback cannot open index.html either");

    let layer = tempfile::tempdir().unwrap();
    let bin = layer.path().join("server/apps/server/dist/bin.mjs");
    std::fs::create_dir_all(bin.parent().unwrap()).unwrap();
    std::fs::write(&bin, "export {};\n").unwrap();
    let raw = nabla_core::engine_verify::build_manifest(layer.path(), "0.4.2", "26.13.1", &"a".repeat(64)).unwrap();
    std::fs::write(layer.path().join(".nabla-engine.json"), &raw).unwrap();
    let refused = c
        .post(format!("{}/api/native/engine/verify", d.base))
        .bearer_auth(TOKEN)
        .header("content-type", "application/json")
        .body(json!({"layer": layer.path(), "digest": hex::encode(Sha256::digest(&raw))}).to_string())
        .send()
        .await
        .unwrap();
    assert_eq!(refused.status(), 422);
    let body = json_of(refused).await;
    assert_eq!((body["code"].as_str(), body["kind"].as_str()), (Some("engine_layer"), Some("damaged")));
}

fn echo_argv(text: &str) -> Vec<String> {
    if cfg!(windows) {
        vec!["cmd.exe".into(), "/C".into(), format!("echo {text}")]
    } else {
        vec!["/bin/sh".into(), "-c".into(), format!("echo {text}")]
    }
}

#[tokio::test]
async fn terminals_spawn_stream_and_close() {
    let d = start(config(&parity_root(), None, None)).await;
    let c = client();
    let created = c
        .post(format!("{}/api/native/terminals", d.base))
        .bearer_auth(TOKEN)
        .header("content-type", "application/json")
        .body(json!({"cols": 100, "rows": 30}).to_string())
        .send()
        .await
        .unwrap();
    assert_eq!(created.status(), 201);
    let id = json_of(created).await["id"].as_str().unwrap().to_owned();
    let (mut ws, _) = tokio_tungstenite::connect_async(ws_request(&d, &format!("/api/native/terminals/{id}/stream"))).await.unwrap();
    let first = tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().unwrap().unwrap();
    assert!(first.into_text().unwrap().contains("snapshot"));
    ws.send(tungstenite::Message::text("echo streamed-77\r")).await.unwrap();
    let deadline = Instant::now() + Duration::from_secs(15);
    let mut seen = Vec::new();
    while Instant::now() < deadline && !String::from_utf8_lossy(&seen).contains("streamed-77") {
        if let Ok(Some(Ok(tungstenite::Message::Binary(b)))) = tokio::time::timeout(Duration::from_millis(500), ws.next()).await {
            seen.extend_from_slice(&b);
        }
    }
    assert!(String::from_utf8_lossy(&seen).contains("streamed-77"), "output streams over the WebSocket");
    let snap = json_of(c.get(format!("{}/api/native/terminals/{id}", d.base)).bearer_auth(TOKEN).send().await.unwrap()).await;
    assert_eq!((snap["cols"].as_u64(), snap["rows"].as_u64()), (Some(100), Some(30)));
    let closed = c.delete(format!("{}/api/native/terminals/{id}", d.base)).bearer_auth(TOKEN).send().await.unwrap();
    assert_eq!(json_of(closed).await["closed"], true);
    let listed = json_of(c.get(format!("{}/api/native/terminals", d.base)).bearer_auth(TOKEN).send().await.unwrap()).await;
    assert!(listed["terminals"].as_array().unwrap().is_empty());

    let once = c
        .post(format!("{}/api/native/terminals", d.base))
        .bearer_auth(TOKEN)
        .header("content-type", "application/json")
        .body(json!({"argv": echo_argv("one-shot-run")}).to_string())
        .send()
        .await
        .unwrap();
    assert_eq!(once.status(), 201);
}

fn process_alive(pid: u64) -> bool {
    if cfg!(windows) {
        let out = Command::new("tasklist").args(["/FI", &format!("PID eq {pid}"), "/NH", "/FO", "CSV"]).output().unwrap();
        String::from_utf8_lossy(&out.stdout).contains(&format!("\"{pid}\""))
    } else {
        Command::new("kill").args(["-0", &pid.to_string()]).stderr(Stdio::null()).status().is_ok_and(|s| s.success())
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn shutdown_is_bounded_while_a_terminal_write_is_stalled() {
    let mut d = start(config(&parity_root(), None, None)).await;
    let c = client();
    // 입력을 읽지 않는 자식 — POSIX 는 터미널을 raw 로 바꾼 뒤 표지를 찍어 1 MiB 쓰기가 tty 버퍼에서 막히게 한다(정규 모드는 넘치는 입력을
    // 버려 막히지 않는다)
    let never_reads: Vec<String> = if cfg!(windows) {
        vec!["ping".into(), "-n".into(), "60".into(), "127.0.0.1".into()]
    } else {
        vec!["/bin/sh".into(), "-c".into(), "stty raw -echo; printf raw-ready; exec sleep 60".into()]
    };
    let created = c
        .post(format!("{}/api/native/terminals", d.base))
        .bearer_auth(TOKEN)
        .header("content-type", "application/json")
        .body(json!({"argv": never_reads}).to_string())
        .send()
        .await
        .unwrap();
    let terminal = json_of(created).await;
    let (id, pid) = (terminal["id"].as_str().unwrap().to_owned(), terminal["pid"].as_u64().unwrap());
    if cfg!(unix) {
        let ready = Instant::now() + Duration::from_secs(10);
        let mut text = String::new();
        while !text.contains("raw-ready") && Instant::now() < ready {
            let snap = json_of(c.get(format!("{}/api/native/terminals/{id}", d.base)).bearer_auth(TOKEN).send().await.unwrap()).await;
            text = snap["text"].as_str().unwrap_or_default().to_owned();
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        assert!(text.contains("raw-ready"), "the terminal is raw before the input: {text}");
    }
    let input = {
        let (c, url) = (c.clone(), format!("{}/api/native/terminals/{id}/input", d.base));
        tokio::spawn(async move {
            let body = json!({"data": "x".repeat(1 << 20)}).to_string();
            c.post(url).bearer_auth(TOKEN).header("content-type", "application/json").body(body).send().await.map(|r| r.status().as_u16())
        })
    };
    tokio::time::sleep(Duration::from_millis(500)).await;
    if cfg!(unix) {
        assert!(!input.is_finished(), "the input request is really stalled before stopping (otherwise this test proves nothing)");
    }
    let started = Instant::now();
    let _ = d.stop.take().unwrap().send(());
    let bound = nablad::SHUTDOWN_GRACE + nablad::TERMINALS_GRACE + Duration::from_secs(3);
    let served = tokio::time::timeout(bound, d.done.take().unwrap()).await;
    assert!(served.is_ok(), "serve returned within {bound:?} although a terminal write was stalled (took {:?})", started.elapsed());
    assert!(!process_alive(pid), "the terminal's child ended with the daemon");
    let answered = tokio::time::timeout(Duration::from_secs(5), input).await;
    assert!(answered.is_ok(), "the stalled input request was answered or dropped, not left hanging");
}

#[test]
fn terminals_close_on_shutdown_even_when_the_blocking_pool_is_full() {
    // blocking 풀에 자리가 하나뿐인 런타임 — 막힌 입력 쓰기들이 풀을 채운 것과 같다. 닫기가 그 풀에 줄 서면 `TERMINALS_GRACE` 안에 시작하지 못한다
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(2).max_blocking_threads(1).enable_all().build().unwrap();
    let (release, held) = std::sync::mpsc::channel::<()>();
    runtime.block_on(async move {
        let mut d = start(config(&parity_root(), None, None)).await;
        let long: Vec<String> = if cfg!(windows) {
            vec!["ping".into(), "-n".into(), "60".into(), "127.0.0.1".into()]
        } else {
            vec!["sleep".into(), "60".into()]
        };
        let created = client()
            .post(format!("{}/api/native/terminals", d.base))
            .bearer_auth(TOKEN)
            .header("content-type", "application/json")
            .body(json!({"argv": long}).to_string())
            .send()
            .await
            .unwrap();
        let pid = json_of(created).await["pid"].as_u64().unwrap();
        // 터미널을 띄운 뒤(띄우기도 그 풀을 쓴다) 하나뿐인 자리를 붙든다
        let occupied = tokio::task::spawn_blocking(move || {
            let _ = held.recv();
        });
        tokio::time::sleep(Duration::from_millis(100)).await;
        let started = Instant::now();
        let _ = d.stop.take().unwrap().send(());
        let bound = nablad::SHUTDOWN_GRACE + nablad::TERMINALS_GRACE + Duration::from_secs(3);
        assert!(tokio::time::timeout(bound, d.done.take().unwrap()).await.is_ok(), "serve returned within {bound:?}");
        assert!(!process_alive(pid), "the terminal closed although the blocking pool was full (took {:?})", started.elapsed());
        release.send(()).unwrap();
        occupied.await.unwrap();
    });
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn the_binary_stops_within_bounds_with_streams_open_when_stdin_closes() {
    let up = start_upstream().await;
    let root = tempfile::tempdir().unwrap();
    let started = Instant::now();
    // Job Object 를 켠 채로(`--no-job` 없이) 띄운다 — 핸들을 일찍 놓으면 이 프로세스가 스스로 끝나 마지막 줄 · 종료 코드가 사라진다
    let mut child = Command::new(env!("CARGO_BIN_EXE_nablad"))
        .args(["--port", "0", "--exit-on-stdin-eof", "--upstream", &format!("http://{}", up.addr), "--root"])
        .arg(root.path())
        .env("NABLAD_INSTANCE_TOKEN", TOKEN)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut line = String::new();
    BufReader::new(child.stdout.take().unwrap()).read_line(&mut line).unwrap();
    let event: Value = serde_json::from_str(&line).unwrap();
    assert_eq!(event["event"], "listening");
    let addr: SocketAddr = event["addr"].as_str().unwrap().parse().unwrap();
    let base = format!("http://{addr}");
    let c = client();
    assert_eq!(c.get(format!("{base}/health")).send().await.unwrap().status(), 200);
    let ready = started.elapsed();

    // 열린 흐름 셋 — 끝나지 않는 SSE(넘기는 길), 터미널 WebSocket, 그 터미널의 셸
    let mut sse = c.get(format!("{base}/api/forever")).bearer_auth(TOKEN).send().await.unwrap().bytes_stream();
    assert!(tokio::time::timeout(Duration::from_secs(10), sse.next()).await.unwrap().is_some(), "the endless stream flows");
    let created = c
        .post(format!("{base}/api/native/terminals"))
        .bearer_auth(TOKEN)
        .header("content-type", "application/json")
        .body("{}")
        .send()
        .await
        .unwrap();
    let terminal = json_of(created).await;
    let (id, shell) = (terminal["id"].as_str().unwrap().to_owned(), terminal["pid"].as_u64());
    let mut req = format!("ws://{addr}/api/native/terminals/{id}/stream").into_client_request().unwrap();
    req.headers_mut().insert("authorization", format!("Bearer {TOKEN}").parse().unwrap());
    let (mut ws, _) = tokio_tungstenite::connect_async(req).await.unwrap();
    assert!(tokio::time::timeout(Duration::from_secs(10), ws.next()).await.unwrap().is_some());

    let stopping = Instant::now();
    drop(child.stdin.take());
    let deadline = Instant::now() + Duration::from_secs(20);
    let status = loop {
        if let Some(status) = child.try_wait().unwrap() {
            break status;
        }
        assert!(Instant::now() < deadline, "nablad did not exit after stdin closed");
        tokio::time::sleep(Duration::from_millis(20)).await;
    };
    let took = stopping.elapsed();
    let mut stderr = String::new();
    child.stderr.take().unwrap().read_to_string(&mut stderr).unwrap();
    assert!(status.success(), "{status:?} {stderr}");
    assert!(stderr.contains("nablad: stopped"), "the last line is written before the process ends: {stderr}");
    assert!(took < Duration::from_secs(12), "shutdown is bounded even with streams open: {took:?}");
    let closed = tokio::time::timeout(Duration::from_secs(5), async {
        loop {
            match ws.next().await {
                Some(Ok(tungstenite::Message::Close(frame))) => return frame.map(|f| u16::from(f.code)),
                Some(Ok(_)) => continue,
                _ => return None,
            }
        }
    })
    .await
    .unwrap();
    assert_eq!(closed, Some(1001), "the terminal stream is told the daemon is going away");
    if let Some(pid) = shell {
        assert!(!process_alive(pid), "the terminal's shell ended with the daemon");
    }
    eprintln!("nablad answered /health {ready:?} after spawn and stopped {took:?} after stdin closed");
}
