//! `nabla status [--json]` — 서버(`/health`, 답한 시간), 채팅 엔진(`/api/engine/status`), 토큰이 어디서 오는가(값은 싣지 않는다),
//! 데이터 뿌리. 서버가 답하면 0, 아니면 1.

use serde_json::{Value, json};

use super::{Ctx, out};
use crate::cli::StatusArgs;
use crate::env::{self, TokenSource};
use crate::exit::Exit;
use crate::fsx::pretty_json;
use crate::pystr::{get, py_str, truthy};
use crate::tui::model::engine_problem;

pub async fn status(args: StatusArgs, ctx: &Ctx) -> Exit {
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let health = api.health().await;
    let token = match env::read_token(ctx.root.as_deref()) {
        Ok((_, TokenSource::Env)) => "NABLA_API_TOKEN".to_string(),
        Ok((_, TokenSource::File)) => "config/api-token".to_string(),
        Err(_) => "missing".to_string(),
    };
    let engine = match &health {
        Ok(_) if token != "missing" => api.get("/api/engine/status").await.ok(),
        _ => None,
    };
    let engine_line = match &engine {
        None => "unknown".to_string(),
        Some(doc) => match engine_problem(doc) {
            Some((why, _)) => why,
            // 문제가 없다고 답한 상태(빈 답은 모른다) — TUI 의 `engine_problem` 과 같은 판정
            None if doc.as_object().is_some_and(|m| !m.is_empty()) => "ready".to_string(),
            None => "unknown".to_string(),
        },
    };
    let local_root = ctx.root.as_ref().map(|r| r.display().to_string());
    let online = health.is_ok();
    if args.json {
        let (doc, ms) = match &health {
            Ok((doc, elapsed)) => (doc.clone(), Some(elapsed.as_millis() as u64)),
            Err(_) => (Value::Null, None),
        };
        out(&pretty_json(
            &json!({
                "server": {"url": api.base().display(), "online": online, "latency_ms": ms,
                           "version": get(&doc, "version"), "commit": get(&doc, "commit"), "root": get(&doc, "root")},
                "engine": engine.unwrap_or(Value::Null),
                "token": token,
                "root": local_root,
                "cli": {"version": env!("NABLA_APP_VERSION"), "implementation": "rust"},
            }),
            2,
        ));
        return if online { Exit::Ok } else { Exit::Failed };
    }
    let server = match &health {
        Ok((doc, elapsed)) => {
            let mut line = format!("{}  online · {} ms", api.base().display(), elapsed.as_millis());
            if truthy(get(doc, "version")) {
                line.push_str(&format!(" · v{}", py_str(get(doc, "version"))));
            }
            if truthy(get(doc, "commit")) {
                line.push_str(&format!(" · commit {}", py_str(get(doc, "commit"))));
            }
            line
        }
        Err(err) => format!("{}  offline — {err}", api.base().display()),
    };
    let server_root = health.as_ref().ok().map(|(doc, _)| get(doc, "root")).filter(|r| truthy(r)).map(py_str);
    let mut rows = vec![("server", server), ("engine", engine_line), ("token", token)];
    rows.push(("root", local_root.clone().unwrap_or_else(|| "not found — set NABLA_ROOT".to_string())));
    // 서버가 다른 데이터 뿌리를 쓰면 말한다 — 이 셸의 토큰 · 프로젝트 파일이 그 서버의 것이 아니다. 같은 자리의 다른 표기(`/` · `\`, 대소문자)는 같다
    let same = |a: &str, b: &str| {
        let norm = |p: &str| {
            let p = p.replace('\\', "/").trim_end_matches('/').to_string();
            if cfg!(windows) { p.to_lowercase() } else { p }
        };
        norm(a) == norm(b)
    };
    if let Some(server_root) = server_root.filter(|r| !local_root.as_deref().is_some_and(|l| same(l, r))) {
        rows.push(("served", server_root));
    }
    rows.push(("cli", format!("v{} (rust)", env!("NABLA_APP_VERSION"))));
    out(&rows.iter().map(|(k, v)| format!("{k:9}{v}")).collect::<Vec<_>>().join("\n"));
    if online { Exit::Ok } else { Exit::Failed }
}
