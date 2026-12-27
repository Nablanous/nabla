//! 경계 — 모든 요청(HTTP · WebSocket 핸드셰이크)이 처음 지나는 자리. 파이썬의 `http_guard.transport_verdict` · `ingress.is_lan` · `ApiAuth` 가
//! 루프백 요청에 거는 선을 이 데몬의 앞문에 다시 긋는다. 어느 검사든 자격을 보기 전, 머리를 걷기 전에 한다.
//!
//! - **전송**(`transport_refusal`): 상대는 정확히 `127.0.0.1` · `::1` 이다(LAN 리스너의 출발 주소 `127.0.0.2` 는 받지 않는다). LAN · tailnet
//!   리스너의 표식(`X-Nabla-Ingress` · `X-Nabla-Tailnet-Login`)과 프록시 · 터널 흔적(`X-Forwarded-*` · `Forwarded` · `Via` · `CF-*` ·
//!   `Tailscale-*` …)이 있으면 거절한다 — 이 데몬을 지나면 파이썬은 그 요청을 같은 PC 의 루프백 요청으로 보므로 여기서 막아야 한다.
//!   Host · Origin 은 하나씩이어야 하고, Host 는 루프백 이름(`localhost` · `127.0.0.1` · `[::1]`)과 **이 연결을 받은 리스너의 포트**다(포트가
//!   없으면 80). DNS rebinding 과 다른 포트로 들어와 이 포트인 척하는 요청을 함께 막는다. 읽을 수 없는 바이트의 Origin 은 없는 Origin 으로
//!   읽지 않고 거절하고, 출처를 적는 꼴이 아닌 Origin(`origin_well_formed`)도 메서드와 상관없이 거절한다 — 파이썬은 GET · HEAD · OPTIONS 의
//!   Origin 을 보지 않으므로 이쪽이 더 엄격하다. 브라우저가 보내는 Origin 은 늘 그 꼴이다.
//! - **옮긴 길**(`/api/native/*`)은 실행 토큰(`Authorization: Bearer`)을 상수 시간으로 잰다. 없거나 틀리면 401 이다.
//! - **넘기는 길**의 자격은 파이썬이 판정한다 — 세션 쿠키 · 로그인 입구(`/api/auth/bootstrap` · `/api/auth/login` · 콜백) · 앱 · 계획 로그인 콜백 ·
//!   연결 열쇠 · 엔진의 짧은 토큰(`Bearer ndr_…`)이 모두 그대로 위로 간다. 여기서 401 을 내면 쿠키 없는 로그인과 파이썬이 스스로 재는 길이 막힌다.
//! - 이 PC 의 출처가 아닌 Origin 의 변경 메서드(POST · PUT · PATCH · DELETE)와 WebSocket 핸드셰이크는 자격과 상관없이 403 이다.

use axum::extract::{ConnectInfo, Request, State};
use axum::http::{HeaderMap, Method, StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use subtle::ConstantTimeEq;

use crate::{AppState, Peer};

/// 프록시 · 터널 흔적 — `http_guard.FORWARD_HEADERS` 와 같은 이름(소문자).
const FORWARD_HEADERS: [&str; 8] =
    ["x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip", "cf-connecting-ip", "cf-ray", "via"];
/// 흔적의 접두 — `http_guard.FORWARD_PREFIXES` 에 LAN 리스너가 더 막는 `cf-` 를 더했다(`ingress._FORBIDDEN_PREFIXES`).
const FORWARD_PREFIXES: [&str; 5] = ["ngrok-", "tailscale-", "x-original-", "x-forwarded-", "cf-"];
/// LAN · tailnet 리스너만 다는 머리(`ingress.MARKER` · `ingress.TAILNET_LOGIN`). 이 데몬에 닿는 요청에 있으면 그 리스너를 지난 것이다.
const LISTENER_MARKERS: [&str; 2] = ["x-nabla-ingress", "x-nabla-tailnet-login"];
/// 루프백의 Host 이름 — `transport_verdict` 의 정규식 `(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?` 와 같다.
const LOOPBACK_AUTHORITIES: [&str; 3] = ["localhost", "127.0.0.1", "[::1]"];

/// 경계를 지난 요청의 자격 — 핸들러가 요청 확장으로 읽는다.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Credential {
    /// 이 데몬의 실행 토큰.
    Token,
    /// 이 데몬의 토큰이 아니다 — 넘기는 길에서만 생기고, 자격은 파이썬이 판정한다.
    Delegated,
    /// `/api` 밖(화면 파일 · `/health`).
    Public,
}

pub fn deny(status: StatusCode, detail: &'static str) -> Response {
    let mut resp = (status, axum::Json(serde_json::json!({"detail": detail}))).into_response();
    if status == StatusCode::UNAUTHORIZED {
        resp.headers_mut().insert(header::WWW_AUTHENTICATE, header::HeaderValue::from_static("Bearer"));
    }
    resp
}

fn loopback_peer(peer: &std::net::SocketAddr) -> bool {
    match peer.ip() {
        std::net::IpAddr::V4(v4) => v4.octets() == [127, 0, 0, 1],
        std::net::IpAddr::V6(v6) => v6.is_loopback() || v6.to_ipv4_mapped().is_some_and(|v4| v4.octets() == [127, 0, 0, 1]),
    }
}

/// Host 가 루프백 이름이면 그 포트(없으면 80), 아니면 None. 대소문자를 가리지 않고, 포트는 숫자 1 ~ 5 자다.
pub fn loopback_host_port(value: &str) -> Option<u32> {
    let lower = value.to_ascii_lowercase();
    let rest = LOOPBACK_AUTHORITIES.iter().find_map(|name| lower.strip_prefix(name))?;
    if rest.is_empty() {
        return Some(80);
    }
    let digits = rest.strip_prefix(':')?;
    ((1..=5).contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_digit())).then(|| digits.parse().ok()).flatten()
}

/// Origin 이 이 컴퓨터의 http(s) 출처인가.
pub fn loopback_origin(origin: &str) -> bool {
    let Some((scheme, rest)) = origin.split_once("://") else { return false };
    (scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https"))
        && !rest.contains('/')
        && loopback_host_port(rest).is_some()
}

/// Origin 이 출처를 적는 꼴인가 — 불투명 출처 `null` 이거나, `http(s)://` 와 비지 않은 호스트에 숫자 포트 하나까지다(경로 · 질의 · 사용자
/// 정보가 없다). 브라우저가 보내는 Origin 은 늘 이 꼴이다(RFC 6454 의 직렬화). IPv6 는 대괄호 안에 쓰고, 그 안은 IPv6 주소로 읽혀야 한다
/// (RFC 3986 §3.2.2 — 글자 종류만 맞는 `:::1` · `1::2::3` 은 주소가 아니다). 이 출처가 이 컴퓨터의 것인지는 `loopback_origin` 이 따로 잰다.
pub fn origin_well_formed(origin: &str) -> bool {
    if origin == "null" {
        return true;
    }
    let Some((scheme, authority)) = origin.split_once("://") else { return false };
    if !(scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https")) {
        return false;
    }
    let (host_ok, rest) = match authority.strip_prefix('[') {
        Some(inner) => match inner.split_once(']') {
            Some((v6, rest)) => (v6.parse::<std::net::Ipv6Addr>().is_ok(), rest),
            None => return false,
        },
        None => {
            let end = authority.find(':').unwrap_or(authority.len());
            let host = &authority[..end];
            (!host.is_empty() && host.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_')), &authority[end..])
        }
    };
    let port_ok = rest.is_empty()
        || rest.strip_prefix(':').is_some_and(|digits| {
            (1..=5).contains(&digits.len())
                && digits.bytes().all(|b| b.is_ascii_digit())
                && digits.parse::<u32>().is_ok_and(|p| p <= 65_535)
        });
    host_ok && port_ok
}

/// 전송 경계의 거절 문장(파이썬 `transport_verdict` 와 같은 글) — 통과하면 None.
pub fn transport_refusal(peer: &Peer, headers: &HeaderMap) -> Option<&'static str> {
    if !loopback_peer(&peer.remote) {
        return Some("This address accepts requests from this computer only");
    }
    for name in headers.keys() {
        let name = name.as_str();
        if LISTENER_MARKERS.contains(&name) {
            return Some("Requests through the shared network listener are not accepted here");
        }
        if FORWARD_HEADERS.contains(&name) || FORWARD_PREFIXES.iter().any(|p| name.starts_with(p)) {
            return Some("Direct local browser required");
        }
    }
    // 겹친 Host · Origin 은 프록시와 앱이 서로 다른 값을 고를 수 있다
    if headers.get_all(header::HOST).iter().count() != 1 || headers.get_all(header::ORIGIN).iter().count() > 1 {
        return Some("Local browser required");
    }
    // 읽을 수 없는 Origin(보이는 ASCII 가 아닌 바이트)은 없는 Origin 이 아니다 — 파이썬은 latin-1 로 읽어 허용 출처와 맞대므로 그 요청은 남의 출처다.
    // 출처를 적는 꼴이 아닌 Origin(`not a url` · `http://` · 경로가 붙은 값 …)도 GET · HEAD · OPTIONS 를 포함한 모든 메서드에서 거절한다
    if headers.get(header::ORIGIN).is_some_and(|o| o.to_str().map_or(true, |o| !origin_well_formed(o))) {
        return Some("Origin not allowed");
    }
    let port = headers.get(header::HOST).and_then(|h| h.to_str().ok()).and_then(loopback_host_port);
    match (port, peer.local) {
        (Some(port), Some(local)) if port == u32::from(local.port()) => None,
        _ => Some("Local browser required"),
    }
}

fn bearer(headers: &HeaderMap) -> Option<&str> {
    let value = headers.get(header::AUTHORIZATION)?.to_str().ok()?;
    let (scheme, token) = value.split_once(' ')?;
    scheme.eq_ignore_ascii_case("bearer").then(|| token.trim())
}

fn is_websocket(headers: &HeaderMap) -> bool {
    headers.get(header::UPGRADE).and_then(|v| v.to_str().ok()).is_some_and(|v| v.eq_ignore_ascii_case("websocket"))
}

fn token_matches(given: &str, expected: &str) -> bool {
    given.as_bytes().ct_eq(expected.as_bytes()).into()
}

pub async fn guard(State(state): State<AppState>, ConnectInfo(peer): ConnectInfo<Peer>, mut req: Request, next: Next) -> Response {
    if let Some(why) = transport_refusal(&peer, req.headers()) {
        return deny(StatusCode::FORBIDDEN, why);
    }
    let path = req.uri().path();
    let api = path == "/api" || path.starts_with("/api/");
    if !api {
        req.extensions_mut().insert(Credential::Public);
        return next.run(req).await;
    }
    let native = path == "/api/native" || path.starts_with("/api/native/");
    let headers = req.headers();
    // 읽을 수 없는 Origin 은 전송 경계가 이미 막았다 — 여기서도 없는 것으로 읽지 않고 남의 출처로 센다
    let foreign = headers.get(header::ORIGIN).is_some_and(|o| o.to_str().map_or(true, |o| !loopback_origin(o)));
    let mutating = !matches!(*req.method(), Method::GET | Method::HEAD | Method::OPTIONS);
    if foreign && (mutating || is_websocket(headers)) {
        return deny(StatusCode::FORBIDDEN, "Cross-origin request refused");
    }
    let ours = bearer(headers).is_some_and(|token| token_matches(token, &state.config().instance_token));
    let credential = match (native, ours) {
        (_, true) => Credential::Token,
        (true, false) if bearer(headers).is_some() => return deny(StatusCode::UNAUTHORIZED, "Invalid token"),
        (true, false) => return deny(StatusCode::UNAUTHORIZED, "Not authenticated"),
        (false, false) => Credential::Delegated,
    };
    req.extensions_mut().insert(credential);
    next.run(req).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    fn peer(remote: &str, local_port: u16) -> Peer {
        Peer { remote: remote.parse().unwrap(), local: Some(std::net::SocketAddr::from(([127, 0, 0, 1], local_port))) }
    }

    fn headers(pairs: &[(&str, &str)]) -> HeaderMap {
        let mut map = HeaderMap::new();
        for (k, v) in pairs {
            map.append(axum::http::HeaderName::from_bytes(k.as_bytes()).unwrap(), HeaderValue::from_str(v).unwrap());
        }
        map
    }

    #[test]
    fn loopback_hosts_and_origins() {
        assert_eq!(loopback_host_port("127.0.0.1:8787"), Some(8787));
        assert_eq!(loopback_host_port("LOCALHOST:5173"), Some(5173));
        assert_eq!(loopback_host_port("[::1]"), Some(80));
        assert_eq!(loopback_host_port("localhost:00080"), Some(80), "the port is read as a number like int()");
        for bad in [
            "evil.com",
            "127.0.0.1.evil.com",
            "127.0.0.2:80",
            "localhost.evil:80",
            "[::2]",
            "127.0.0.1:",
            "[::1]x",
            "127.0.0.10",
            "",
            "localhost:123456",
        ] {
            assert_eq!(loopback_host_port(bad), None, "{bad}");
        }
        assert!(loopback_origin("http://127.0.0.1:5173"));
        assert!(!loopback_origin("https://evil.example"));
        assert!(!loopback_origin("null"));
        assert!(!loopback_origin("http://127.0.0.1:5173/path"));
    }

    #[test]
    fn only_the_exact_loopback_peers_pass() {
        let ok = headers(&[("host", "127.0.0.1:9000")]);
        assert_eq!(transport_refusal(&peer("127.0.0.1:1", 9000), &ok), None);
        assert_eq!(transport_refusal(&peer("[::1]:1", 9000), &ok), None);
        assert!(transport_refusal(&peer("127.0.0.2:1", 9000), &ok).is_some(), "the LAN listener source is refused");
        assert!(transport_refusal(&peer("192.168.0.10:1", 9000), &ok).is_some());
    }

    #[test]
    fn the_transport_boundary_matches_the_python_verdict() {
        let p = peer("127.0.0.1:50000", 9000);
        assert_eq!(transport_refusal(&p, &headers(&[("host", "localhost:9000")])), None);
        let refused = |pairs: &[(&str, &str)]| transport_refusal(&p, &headers(pairs));
        assert_eq!(refused(&[("host", "127.0.0.1:9001")]), Some("Local browser required"), "another port pretending to be this one");
        assert_eq!(refused(&[("host", "127.0.0.1")]), Some("Local browser required"), "no port means 80");
        assert_eq!(refused(&[]), Some("Local browser required"), "no Host");
        assert_eq!(refused(&[("host", "127.0.0.1:9000"), ("host", "127.0.0.1:9000")]), Some("Local browser required"));
        assert_eq!(
            refused(&[("host", "127.0.0.1:9000"), ("origin", "http://127.0.0.1:9000"), ("origin", "http://127.0.0.1:9000")]),
            Some("Local browser required")
        );
        for trace in [
            "x-forwarded-for",
            "forwarded",
            "via",
            "x-real-ip",
            "cf-ray",
            "cf-ipcountry",
            "tailscale-user-login",
            "ngrok-trace-id",
            "x-original-url",
        ] {
            assert_eq!(refused(&[("host", "127.0.0.1:9000"), (trace, "x")]), Some("Direct local browser required"), "{trace}");
        }
        for marker in ["x-nabla-ingress", "x-nabla-tailnet-login"] {
            assert!(refused(&[("host", "127.0.0.1:9000"), (marker, "lan")]).is_some(), "{marker}");
        }
        assert_eq!(transport_refusal(&Peer { local: None, ..p }, &headers(&[("host", "127.0.0.1:9000")])), Some("Local browser required"));
    }

    #[test]
    fn an_unreadable_origin_is_refused_not_read_as_missing() {
        let p = peer("127.0.0.1:50000", 9000);
        for bytes in [&b"http://127.0.0.1:9000\xff"[..], b"http://127.0.0.\xc3\xa9:9000", b"\x80"] {
            let mut map = headers(&[("host", "127.0.0.1:9000")]);
            map.insert(header::ORIGIN, HeaderValue::from_bytes(bytes).unwrap());
            assert_eq!(transport_refusal(&p, &map), Some("Origin not allowed"), "{bytes:?}");
        }
        assert_eq!(transport_refusal(&p, &headers(&[("host", "127.0.0.1:9000"), ("origin", "http://127.0.0.1:9000")])), None);
        assert_eq!(transport_refusal(&p, &headers(&[("host", "127.0.0.1:9000")])), None, "no Origin at all is fine");
    }

    #[test]
    fn a_malformed_origin_is_refused_whatever_the_method() {
        for good in [
            "http://127.0.0.1:9000",
            "https://evil.example",
            "http://localhost",
            "http://[::1]:5173",
            "http://[::ffff:127.0.0.1]",
            "null",
            "HTTP://LOCALHOST:5173",
        ] {
            assert!(origin_well_formed(good), "{good}");
        }
        for bad in [
            "not a url",
            "http://",
            "https://",
            "http://127.0.0.1:",
            "http://127.0.0.1:9000/",
            "http://127.0.0.1:9000/path",
            "http://127.0.0.1:9000?x",
            "http://user@127.0.0.1",
            "ftp://127.0.0.1",
            "http://[::1",
            "http://[]:80",
            "http://[]",
            "http://[:::1]",
            "http://[1::2::3]",
            "http://[gggg::1]",
            "http://[1:2:3:4:5:6:7:8:9]",
            "http://[::1%25eth0]",
            "http://127.0.0.1:99999",
            " http://127.0.0.1:9000",
            "",
        ] {
            assert!(!origin_well_formed(bad), "{bad:?}");
        }
        // 전송 경계는 메서드를 보지 않는다 — GET · HEAD · OPTIONS 도 같은 머리로 거절된다(데몬 시험이 실제 메서드로 다시 잰다)
        let p = peer("127.0.0.1:50000", 9000);
        for bad in ["not a url", "http://", "http://127.0.0.1:9000/path"] {
            assert_eq!(
                transport_refusal(&p, &headers(&[("host", "127.0.0.1:9000"), ("origin", bad)])),
                Some("Origin not allowed"),
                "{bad}"
            );
        }
        assert_eq!(
            transport_refusal(&p, &headers(&[("host", "127.0.0.1:9000"), ("origin", "https://evil.example")])),
            None,
            "a foreign but well-formed Origin is left to the method rules"
        );
    }

    #[test]
    fn tokens_compare_whole() {
        assert!(token_matches("abcdefghijklmnop", "abcdefghijklmnop"));
        assert!(!token_matches("abcdefghijklmno", "abcdefghijklmnop"));
        assert!(!token_matches("", "abcdefghijklmnop"));
    }
}
