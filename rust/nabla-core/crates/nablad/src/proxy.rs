//! 넘기는 길 — 아직 옮기지 않은 `/api/*` 를 파이썬 백엔드로 보낸다. HTTP 는 몸을 흘려 보내고(SSE · 큰 업로드도 버퍼에 다 담지 않는다)
//! WebSocket 은 양쪽 연결을 메시지 단위로 잇는다. 경계(`auth`)가 전송 검사를 먼저 했다.
//!
//! - Host 는 위 백엔드의 주소로 바꿔 보낸다(HTTP · WebSocket 모두) — 파이썬의 전송 검사가 Host 포트를 자기 포트와 맞대기 때문이다(`lib.rs` 머리).
//!   전달 흔적(`X-Forwarded-*` 따위)은 더하지 않는다. 홉 사이 머리(`Connection` · `Transfer-Encoding` …)만 걷는다.
//! - 끝내라는 신호(`shutdown`)가 오면 아직 오지 않은 위의 답은 기다리지 않고(503), 흐르는 몸은 거기서 끝내고, WebSocket 은 양쪽에 닫기 틀(1001)을 보낸다.
//! - WebSocket 은 위로의 핸드셰이크에 상한(`WS_CONNECT_TIMEOUT`)이 있고, 메시지 · 틀 크기는 양쪽 모두 32 MiB 다(`runtime_proxy.MAX_WS_MESSAGE_BYTES`, D685).
//!   한쪽이 닫기 틀을 보내면 다른 쪽으로 그 코드 · 까닭 그대로 옮기고, 다른 쪽의 답(닫기 틀)을 `CLOSE_GRACE` 동안 기다려 마저 옮긴다. 한쪽이 틀 없이
//!   끊기면 다른 쪽에 까닭을 단 닫기 틀을 보낸다.

use std::time::Duration;

use axum::body::Body;
use axum::extract::ws::{self, WebSocket, WebSocketUpgrade};
use axum::extract::{FromRequestParts, Request, State};
use axum::http::{HeaderMap, HeaderName, StatusCode, header};
use axum::response::{IntoResponse, Response};
use futures_util::{SinkExt, StreamExt, TryStreamExt};
use tokio_tungstenite::tungstenite::protocol::frame::coding::CloseCode;
use tokio_tungstenite::tungstenite::protocol::{CloseFrame, WebSocketConfig};
use tokio_tungstenite::tungstenite::{self, client::IntoClientRequest};
use tokio_util::sync::CancellationToken;

use crate::AppState;
use crate::auth::deny;

/// WebSocket 메시지 · 틀 크기의 상한 — 파이썬 판 중계(`runtime_proxy.MAX_WS_MESSAGE_BYTES`)와 같다.
pub const MAX_WS_MESSAGE_BYTES: usize = 32 * 1024 * 1024;
/// 위로의 WebSocket 핸드셰이크 상한 — `runtime_proxy.WS_CONNECT_TIMEOUT` 과 같다.
pub const WS_CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
/// 한쪽이 닫은 뒤 다른 쪽의 닫기 답을 기다리는 상한.
pub const CLOSE_GRACE: Duration = Duration::from_secs(2);

const HOP_BY_HOP: [&str; 8] =
    ["connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"];
/// WebSocket 핸드셰이크에서 위로 옮기는 머리 — 자격과 출처, 하위 프로토콜, 그리고 브라우저의 Fetch Metadata(`Sec-Fetch-*`). 파이썬의
/// `local_ui_verdict` 는 WebSocket 에서도 `Sec-Fetch-Site` 를 재므로 HTTP 와 같은 값을 받아야 한다(빠뜨리면 교차 사이트 핸드셰이크가 그 검사를
/// 건너뛴다). Host 를 비롯한 나머지 핸드셰이크 머리는 클라이언트 라이브러리가 위의 주소로 새로 짓는다.
const WS_FORWARDED: [&str; 10] = [
    "authorization",
    "cookie",
    "origin",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "sec-websocket-protocol",
    "x-nabla-approval-key",
    "x-nabla-memory-key",
    "x-nabla-connection-key",
];

/// 위로 보내는 WebSocket 핸드셰이크에 옮길 머리(`WS_FORWARDED`)만 그대로(겹친 값까지) 붙인다.
fn copy_ws_headers(from: &HeaderMap, into: &mut HeaderMap) {
    for name in WS_FORWARDED {
        for value in from.get_all(name) {
            into.append(name, value.clone());
        }
    }
}

fn strip_hop_by_hop(headers: &mut HeaderMap) {
    let listed: Vec<HeaderName> = headers
        .get_all(header::CONNECTION)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .filter_map(|name| HeaderName::from_bytes(name.trim().as_bytes()).ok())
        .collect();
    for name in HOP_BY_HOP.iter().copied() {
        headers.remove(name);
    }
    for name in listed {
        headers.remove(name);
    }
}

fn upstream_url(state: &AppState, path_and_query: &str, websocket: bool) -> Option<reqwest::Url> {
    let base = state.config().upstream.as_ref()?;
    let mut url = base.join(path_and_query).ok()?;
    if websocket {
        url.set_scheme("ws").ok()?;
    }
    Some(url)
}

fn is_websocket(headers: &HeaderMap) -> bool {
    headers.get(header::UPGRADE).and_then(|v| v.to_str().ok()).is_some_and(|v| v.eq_ignore_ascii_case("websocket"))
}

pub async fn forward(State(state): State<AppState>, req: Request) -> Response {
    let path_and_query = req.uri().path_and_query().map(|p| p.as_str().to_owned()).unwrap_or_else(|| "/".into());
    forward_to(state, req, &path_and_query).await
}

/// 요청을 위 백엔드의 `path_and_query` 로 넘긴다 — 넘기는 길과, 파이썬이 답해야 하는 옮긴 길(사용량 비용의 위임)이 같이 쓴다.
pub async fn forward_to(state: AppState, req: Request, path_and_query: &str) -> Response {
    if state.config().upstream.is_none() {
        return deny(StatusCode::BAD_GATEWAY, "No upstream backend is configured for this route");
    }
    if is_websocket(req.headers()) {
        return forward_websocket(state, req, path_and_query).await;
    }
    let Some(url) = upstream_url(&state, path_and_query, false) else {
        return deny(StatusCode::BAD_GATEWAY, "The upstream address could not be built");
    };
    let shutdown = state.shutdown_token();
    let (parts, body) = req.into_parts();
    let mut headers = parts.headers.clone();
    strip_hop_by_hop(&mut headers);
    // Host 는 위의 주소에서 다시 짓는다(reqwest 가 URL 로 채운다)
    headers.remove(header::HOST);
    let stream = body.into_data_stream().map_err(std::io::Error::other).take_until(shutdown.clone().cancelled_owned());
    let sent = state.0.client.request(parts.method.clone(), url).headers(headers).body(reqwest::Body::wrap_stream(stream)).send();
    let upstream = tokio::select! {
        sent = sent => match sent {
            Ok(resp) => resp,
            Err(_) => return deny(StatusCode::BAD_GATEWAY, "The Nabla backend did not answer"),
        },
        _ = shutdown.cancelled() => return deny(StatusCode::SERVICE_UNAVAILABLE, "Nabla is shutting down"),
    };
    let status = upstream.status();
    let mut headers = upstream.headers().clone();
    strip_hop_by_hop(&mut headers);
    let body = Body::from_stream(upstream.bytes_stream().take_until(shutdown.cancelled_owned()));
    let mut resp = Response::new(body);
    *resp.status_mut() = status;
    *resp.headers_mut() = headers;
    resp
}

fn ws_config() -> WebSocketConfig {
    WebSocketConfig::default().max_message_size(Some(MAX_WS_MESSAGE_BYTES)).max_frame_size(Some(MAX_WS_MESSAGE_BYTES))
}

async fn forward_websocket(state: AppState, req: Request, path_and_query: &str) -> Response {
    let Some(url) = upstream_url(&state, path_and_query, true) else {
        return deny(StatusCode::BAD_GATEWAY, "The upstream address could not be built");
    };
    let (mut parts, _body) = req.into_parts();
    let upgrade = match WebSocketUpgrade::from_request_parts(&mut parts, &state).await {
        Ok(u) => u.max_message_size(MAX_WS_MESSAGE_BYTES).max_frame_size(MAX_WS_MESSAGE_BYTES),
        Err(rejection) => return rejection.into_response(),
    };
    let Ok(mut client_req) = url.as_str().into_client_request() else {
        return deny(StatusCode::BAD_GATEWAY, "The upstream address could not be built");
    };
    copy_ws_headers(&parts.headers, client_req.headers_mut());
    let protocol = parts.headers.get(header::SEC_WEBSOCKET_PROTOCOL).and_then(|p| p.to_str().ok()).map(str::to_owned);
    let shutdown = state.shutdown_token();
    let connect =
        tokio::time::timeout(WS_CONNECT_TIMEOUT, tokio_tungstenite::connect_async_with_config(client_req, Some(ws_config()), false));
    let connected = tokio::select! {
        c = connect => c,
        _ = shutdown.cancelled() => return deny(StatusCode::SERVICE_UNAVAILABLE, "Nabla is shutting down"),
    };
    let (upstream, response) = match connected {
        Ok(Ok(pair)) => pair,
        Ok(Err(tungstenite::Error::Http(resp))) => {
            let status = StatusCode::from_u16(resp.status().as_u16()).unwrap_or(StatusCode::BAD_GATEWAY);
            return (status, axum::Json(serde_json::json!({"detail": "The Nabla backend refused the WebSocket"}))).into_response();
        }
        Ok(Err(_)) => return deny(StatusCode::BAD_GATEWAY, "The Nabla backend did not answer the WebSocket"),
        Err(_) => return deny(StatusCode::GATEWAY_TIMEOUT, "The Nabla backend did not answer the WebSocket in time"),
    };
    let chosen = response.headers().get(header::SEC_WEBSOCKET_PROTOCOL).and_then(|p| p.to_str().ok()).map(str::to_owned);
    let upgrade = match (chosen, protocol) {
        (Some(chosen), Some(_)) => upgrade.protocols([chosen]),
        _ => upgrade,
    };
    let tasks = state.0.tasks.clone();
    upgrade.on_upgrade(move |socket| tasks.track_future(relay(socket, upstream, shutdown)))
}

fn to_upstream(msg: ws::Message) -> tungstenite::Message {
    match msg {
        ws::Message::Text(t) => tungstenite::Message::text(t.as_str()),
        ws::Message::Binary(b) => tungstenite::Message::Binary(b),
        ws::Message::Ping(b) => tungstenite::Message::Ping(b),
        ws::Message::Pong(b) => tungstenite::Message::Pong(b),
        ws::Message::Close(frame) => {
            tungstenite::Message::Close(frame.map(|f| CloseFrame { code: CloseCode::from(f.code), reason: f.reason.as_str().into() }))
        }
    }
}

fn to_client(msg: tungstenite::Message) -> Option<ws::Message> {
    Some(match msg {
        tungstenite::Message::Text(t) => ws::Message::Text(t.as_str().into()),
        tungstenite::Message::Binary(b) => ws::Message::Binary(b),
        tungstenite::Message::Ping(b) => ws::Message::Ping(b),
        tungstenite::Message::Pong(b) => ws::Message::Pong(b),
        tungstenite::Message::Close(frame) => {
            ws::Message::Close(frame.map(|f| ws::CloseFrame { code: u16::from(f.code), reason: f.reason.as_str().into() }))
        }
        tungstenite::Message::Frame(_) => return None,
    })
}

/// 닫기 틀 — 끝낼 때(1001)와 한쪽이 틀 없이 끊겼을 때 다른 쪽에 보낸다.
fn client_close(code: u16, reason: &'static str) -> ws::Message {
    ws::Message::Close(Some(ws::CloseFrame { code, reason: reason.into() }))
}

fn upstream_close(code: CloseCode, reason: &'static str) -> tungstenite::Message {
    tungstenite::Message::Close(Some(CloseFrame { code, reason: reason.into() }))
}

async fn relay<S>(client: WebSocket, upstream: tokio_tungstenite::WebSocketStream<S>, shutdown: CancellationToken)
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
{
    let (mut client_tx, mut client_rx) = client.split();
    let (mut up_tx, mut up_rx) = upstream.split();
    let to_up = async {
        loop {
            tokio::select! {
                incoming = client_rx.next() => match incoming {
                    Some(Ok(msg)) => {
                        let closing = matches!(msg, ws::Message::Close(_));
                        if up_tx.send(to_upstream(msg)).await.is_err() || closing {
                            break;
                        }
                    }
                    Some(Err(_)) | None => {
                        let _ = up_tx.send(upstream_close(CloseCode::Away, "The client went away")).await;
                        break;
                    }
                },
                _ = shutdown.cancelled() => {
                    let _ = up_tx.send(upstream_close(CloseCode::Away, "Nabla is shutting down")).await;
                    break;
                }
            }
        }
        let _ = up_tx.flush().await;
    };
    let to_client_side = async {
        loop {
            tokio::select! {
                incoming = up_rx.next() => match incoming {
                    Some(Ok(msg)) => {
                        let Some(msg) = to_client(msg) else { continue };
                        let closing = matches!(msg, ws::Message::Close(_));
                        if client_tx.send(msg).await.is_err() || closing {
                            break;
                        }
                    }
                    Some(Err(_)) | None => {
                        let _ = client_tx.send(client_close(1011, "The Nabla backend closed the connection")).await;
                        break;
                    }
                },
                _ = shutdown.cancelled() => {
                    let _ = client_tx.send(client_close(1001, "Nabla is shutting down")).await;
                    break;
                }
            }
        }
        let _ = client_tx.flush().await;
    };
    tokio::pin!(to_up, to_client_side);
    // 먼저 끝난 쪽이 닫기 틀을 옮겼다 — 다른 쪽이 답(닫기 틀)을 마저 옮기도록 잠깐 더 둔다
    tokio::select! {
        _ = &mut to_up => { let _ = tokio::time::timeout(CLOSE_GRACE, &mut to_client_side).await; }
        _ = &mut to_client_side => { let _ = tokio::time::timeout(CLOSE_GRACE, &mut to_up).await; }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn websocket_handshakes_carry_the_fetch_metadata_python_judges() {
        let mut from = HeaderMap::new();
        for (name, value) in [
            ("origin", "http://127.0.0.1:9000"),
            ("sec-fetch-site", "cross-site"),
            ("sec-fetch-mode", "websocket"),
            ("sec-fetch-dest", "websocket"),
            ("cookie", "a=1"),
            ("cookie", "b=2"),
            ("host", "127.0.0.1:9000"),
            ("x-unrelated", "dropped"),
        ] {
            from.append(HeaderName::from_static(name), value.parse().unwrap());
        }
        let mut into = HeaderMap::new();
        copy_ws_headers(&from, &mut into);
        assert_eq!(into["sec-fetch-site"], "cross-site", "Python's local_ui_verdict reads this on WebSockets too");
        assert_eq!((into["sec-fetch-mode"].to_str().unwrap(), into["sec-fetch-dest"].to_str().unwrap()), ("websocket", "websocket"));
        assert_eq!(into["origin"], "http://127.0.0.1:9000");
        assert_eq!(into.get_all("cookie").iter().count(), 2, "repeated values are kept");
        assert!(into.get("host").is_none(), "the client library writes the upstream's Host");
        assert!(into.get("x-unrelated").is_none());
    }
}
