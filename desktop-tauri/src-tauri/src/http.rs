//! 루프백 HTTP — 셸이 이 PC 의 백엔드에 묻는 길. 어떤 경우에도 상한 안에 정착하고, 프록시를 지나지 않으며, Origin 을 싣지 않는다(CLI · curl 과
//! 같은 갈래로 가드를 지난다, D117). 토큰은 `/api/` 경로에만 싣는다.
use std::time::Duration;

use serde_json::Value;

#[derive(Clone, Debug, PartialEq)]
pub struct Reply {
    pub status: u16,
    pub json: Option<Value>,
}

#[derive(Clone)]
pub struct Loopback {
    client: reqwest::Client,
}

impl Default for Loopback {
    fn default() -> Self {
        Loopback::new()
    }
}

impl Loopback {
    pub fn new() -> Loopback {
        let client = reqwest::Client::builder().no_proxy().build().expect("a plain HTTP client builds");
        Loopback { client }
    }

    async fn send(&self, method: reqwest::Method, port: u16, route: &str, timeout: Duration, token: Option<&str>) -> Result<Reply, String> {
        let mut req = self.client.request(method, format!("http://127.0.0.1:{port}{route}")).timeout(timeout);
        if let Some(token) = token.filter(|_| route.starts_with("/api/")) {
            req = req.bearer_auth(token);
        }
        let res = req.send().await.map_err(describe)?;
        let status = res.status().as_u16();
        let body = res.bytes().await.map_err(describe)?;
        let json = if body.is_empty() { None } else { Some(serde_json::from_slice(&body).map_err(|e| e.to_string())?) };
        Ok(Reply { status, json })
    }

    pub async fn get(&self, port: u16, route: &str, timeout: Duration, token: Option<&str>) -> Result<Reply, String> {
        self.send(reqwest::Method::GET, port, route, timeout, token).await
    }

    pub async fn post(&self, port: u16, route: &str, timeout: Duration, token: Option<&str>) -> Result<Reply, String> {
        self.send(reqwest::Method::POST, port, route, timeout, token).await
    }
}

/// 요청 실패를 한 줄로 — 주소 · 토큰은 싣지 않는다.
pub fn describe(e: reqwest::Error) -> String {
    if e.is_timeout() {
        "ETIMEDOUT: the request timed out".into()
    } else if e.is_connect() {
        "ECONNREFUSED: could not connect".into()
    } else {
        let e = e.without_url();
        let mut text = e.to_string();
        let mut source = std::error::Error::source(&e);
        while let Some(inner) = source {
            text.push_str(": ");
            text.push_str(&inner.to_string());
            source = inner.source();
        }
        text
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    fn serve_once(body: &'static str, status: &'static str) -> u16 {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut buf = [0u8; 4096];
            let n = stream.read(&mut buf).unwrap();
            let request = String::from_utf8_lossy(&buf[..n]).to_lowercase();
            let auth = if request.contains("authorization: bearer") { "yes" } else { "no" };
            let reply = format!(
                "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nX-Auth: {auth}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
            stream.write_all(reply.as_bytes()).unwrap();
        });
        port
    }

    #[tokio::test]
    async fn json_bodies_and_statuses_come_back() {
        let port = serve_once(r#"{"instance":"x"}"#, "200 OK");
        let reply = Loopback::new().get(port, "/health", Duration::from_secs(2), Some("t".repeat(30).as_str())).await.unwrap();
        assert_eq!(reply, Reply { status: 200, json: Some(serde_json::json!({"instance": "x"})) });
        let port = serve_once("", "503 Service Unavailable");
        assert_eq!(Loopback::new().get(port, "/api/x", Duration::from_secs(2), None).await.unwrap(), Reply { status: 503, json: None });
    }

    #[tokio::test]
    async fn refused_connections_are_named() {
        // 듣지 않는 채로 포트를 쥔다 — 놓은 포트는 Windows 가 곧 다른 bind(0) 에 다시 내주어, 연결을 되풀이하는 동안 나란히 도는 시험의 서버에
        // 닿을 수 있었다
        let held = tokio::net::TcpSocket::new_v4().unwrap();
        held.bind(([127, 0, 0, 1], 0).into()).unwrap();
        let port = held.local_addr().unwrap().port();
        let err = Loopback::new().get(port, "/health", Duration::from_millis(500), None).await.unwrap_err();
        assert!(err.starts_with("ECONNREFUSED") || err.starts_with("ETIMEDOUT"), "{err}");
    }
}
