//! `nabla list` · `nabla runs` — 서버의 목록(`GET /api/structures` · `GET /api/runs`), 서버가 없으면 데이터 뿌리의 파일을 읽는다.
//! 파이프에는 파이썬 판과 같은 글자의 줄을, 터미널에는 색 표를 낸다. 파일을 읽기만 한다(`runs/` 는 다시 쓰지 않는다 — 불변식 5).

use std::collections::HashMap;
use std::io::IsTerminal;
use std::path::Path;

use serde_json::{Map, Value, json};

use super::{Ctx, err_line, out};
use crate::api::{Api, ApiError};
use crate::cli::RunsArgs;
use crate::exit::Exit;
use crate::fsx::pretty_json;
use crate::pystr::{get, head, pad, pad_left, py_float, py_str, truthy};
use crate::style::{ACCENT, ERR, FAINT, INK, MUTED, OK, Table};

/// 공개 카탈로그에서 숨기는 그룹 — `backend/storage.py` 의 `_INTERNAL_GROUPS`
const INTERNAL_GROUPS: &[&str] = &["Internal", "내부 구조"];
const PAGE: i64 = 500;

fn text_or_empty(value: &Value) -> String {
    if value.is_null() { String::new() } else { py_str(value) }
}

fn read_json(path: &Path) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(path).ok()?).ok()
}

/// 데이터 뿌리의 구조 파일 — 옛 자동 생성(`structures/generated`) 다음 저장본(`structures/*.json`, 같은 id 면 저장본이 이긴다).
pub fn local_structures(root: &Path) -> Vec<Value> {
    let runs = run_counts(root);
    let mut by_id: Vec<(String, Value)> = Vec::new();
    for (folder, source) in [(root.join("structures").join("generated"), "generated"), (root.join("structures"), "saved")] {
        let Ok(entries) = std::fs::read_dir(&folder) else { continue };
        let mut files: Vec<_> = entries
            .filter_map(Result::ok)
            .map(|e| e.path())
            .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("json") && p.is_file())
            .collect();
        files.sort();
        for path in files {
            let Some(doc) = read_json(&path) else { continue };
            let Some(meta) = doc.get("meta").and_then(Value::as_object) else { continue };
            let Some(id) = meta.get("id").and_then(Value::as_str).filter(|id| !id.is_empty()) else { continue };
            let id = id.to_string();
            let mut meta = meta.clone();
            meta.entry("name").or_insert_with(|| Value::String(id.clone()));
            let stats = json!({"runs": runs.get(&id).copied().unwrap_or(0)});
            meta.insert("stats".into(), stats);
            let row = json!({"meta": meta, "source": source, "graph": doc.get("graph").cloned().unwrap_or(Value::Null)});
            by_id.retain(|(known, _)| known != &id);
            by_id.push((id, row));
        }
    }
    let mut rows: Vec<Value> = by_id
        .into_iter()
        .map(|(_, row)| row)
        .filter(|row| !get(get(row, "meta"), "group").as_str().is_some_and(|g| INTERNAL_GROUPS.contains(&g)))
        .collect();
    rows.sort_by_key(|a| py_str(get(get(a, "meta"), "name")));
    rows
}

/// `runs/<날짜>/run_<id>/run.json` 의 경로들.
fn run_files(root: &Path) -> Vec<std::path::PathBuf> {
    let mut out = Vec::new();
    let Ok(days) = std::fs::read_dir(root.join("runs")) else { return out };
    for day in days.filter_map(Result::ok).filter(|d| d.path().is_dir()) {
        let Ok(runs) = std::fs::read_dir(day.path()) else { continue };
        for run in runs.filter_map(Result::ok) {
            let name = run.file_name().to_string_lossy().to_lowercase();
            let file = run.path().join("run.json");
            if name.starts_with("run_") && file.is_file() {
                out.push(file);
            }
        }
    }
    out
}

fn run_counts(root: &Path) -> HashMap<String, u64> {
    let mut counts = HashMap::new();
    for row in local_runs(root) {
        if let Some(id) = row.get("structure_id").and_then(Value::as_str) {
            *counts.entry(id.to_string()).or_insert(0) += 1;
        }
    }
    counts
}

fn query_snippet(query: &str) -> String {
    let current = match query.split_once("[현재 질문]") {
        Some((_, rest)) => rest.trim_start_matches('\n'),
        None => query,
    };
    head(current, 80).to_string()
}

/// run.json 하나 → 목록 한 줄(`backend/storage.py` 의 `_summarize_run` 가운데 표시에 쓰는 칸).
fn summarize_run(run: &Value) -> Option<Value> {
    let run = run.as_object()?;
    let empty = Value::Object(Map::new());
    let structure = run.get("structure").filter(|v| v.is_object()).unwrap_or(&empty);
    let meta = structure.get("meta").filter(|v| v.is_object()).unwrap_or(&empty);
    let totals = run.get("totals").filter(|v| v.is_object()).unwrap_or(&empty);
    let tokens = totals.get("tokens").filter(|v| v.is_object()).unwrap_or(&empty);
    let workspace = match run.get("workspace") {
        Some(Value::Object(ws)) => ws.get("path").filter(|p| truthy(p)).map(py_str),
        Some(Value::String(path)) if !path.is_empty() => Some(path.clone()),
        _ => None,
    };
    let field = |map: &Value, key: &str| map.get(key).cloned().unwrap_or(Value::Null);
    let query = run.get("query").and_then(Value::as_str).unwrap_or_default();
    Some(json!({
        "run_id": run.get("run_id").cloned().unwrap_or(Value::Null),
        "timestamp": run.get("timestamp").cloned().unwrap_or(Value::Null),
        "mode": run.get("mode").cloned().unwrap_or(Value::Null),
        "structure_name": field(meta, "name"),
        "structure_id": field(meta, "id"),
        "status": run.get("status").cloned().unwrap_or(Value::Null),
        "query": query_snippet(query),
        "calls": field(totals, "calls"),
        "seconds": field(totals, "seconds"),
        "tokens": field(tokens, "total"),
        "cost_usd": field(totals, "cost_usd"),
        "rating": run.get("rating").cloned().unwrap_or(Value::Null),
        "workspace": workspace,
    }))
}

/// 데이터 뿌리의 실행 기록(최신순).
pub fn local_runs(root: &Path) -> Vec<Value> {
    let mut rows: Vec<Value> = run_files(root).iter().filter_map(|f| read_json(f)).filter_map(|r| summarize_run(&r)).collect();
    rows.sort_by_key(|row| std::cmp::Reverse(text_or_empty(get(row, "timestamp"))));
    rows
}

fn offline_note(api: &Api, what: &str, root: &Path) {
    err_line(&format!("⚠ Nabla server is not reachable at {} — {what} from {}", api.base().display(), root.display()));
}

pub async fn list(ctx: &Ctx) -> Exit {
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let rows = match api.get("/api/structures").await {
        Ok(Value::Array(rows)) => rows,
        Ok(other) => {
            err_line(&format!("✗ unexpected answer from the Nabla server: {}", head(&other.to_string(), 200)));
            return Exit::Failed;
        }
        Err(ApiError::Unreachable(_)) => {
            let Ok(root) = ctx.require_root() else { return Exit::Usage };
            offline_note(&api, "reading saved teams", root);
            local_structures(root)
        }
        Err(ApiError::Refused(why)) => {
            err_line(&format!("✗ {why}"));
            return Exit::Usage;
        }
        Err(err) => {
            err_line(&format!("✗ Could not list teams: {err}"));
            return Exit::Failed;
        }
    };
    if std::io::stdout().is_terminal() {
        let mut table = Table::new(vec!["structure", "status", "name", "tags"]);
        for row in &rows {
            let meta = get(row, "meta");
            let status = text_or_empty(get(meta, "status"));
            let color = if status == "verified" { OK } else { MUTED };
            table.row(vec![
                (text_or_empty(get(meta, "id")), ACCENT),
                (status, color),
                (text_or_empty(get(meta, "name")), INK),
                (tags(meta), FAINT),
            ]);
        }
        out(&table.render());
        return Exit::Ok;
    }
    let lines: Vec<String> = rows.iter().map(structure_line).collect();
    if !lines.is_empty() {
        out(&lines.join("\n"));
    }
    Exit::Ok
}

fn tags(meta: &Value) -> String {
    match get(meta, "task_tags") {
        Value::Array(items) => items.iter().map(py_str).collect::<Vec<_>>().join(","),
        _ => String::new(),
    }
}

/// 파이썬 `_cmd_list` 의 줄 — `id:24 status:9 source:7 runs=N:<4 name  [tags]`.
fn structure_line(row: &Value) -> String {
    let meta = get(row, "meta");
    let runs = get(get(meta, "stats"), "runs");
    let runs = if runs.is_null() { "0".to_string() } else { py_str(runs) };
    format!(
        "{} {} {} runs={} {}  [{}]",
        pad(&text_or_empty(get(meta, "id")), 24),
        pad(&text_or_empty(get(meta, "status")), 9),
        pad(&text_or_empty(get(row, "source")), 7),
        pad(&runs, 4),
        text_or_empty(get(meta, "name")),
        tags(meta)
    )
}

/// 파이썬 `_cmd_runs` 의 줄.
fn run_line(row: &Value) -> String {
    let int_or_zero = |v: &Value| if truthy(v) { py_str(v) } else { "0".to_string() };
    let cost = get(row, "cost_usd");
    let cost = if truthy(cost) { format!(" ${}", py_str(cost)) } else { String::new() };
    let rating = get(row, "rating");
    let rating = if truthy(rating) { py_str(rating) } else { "-".to_string() };
    format!(
        "{} {} {} {} {} {} calls {}tok{cost} ★{rating}",
        py_str(get(row, "run_id")),
        head(&py_str(get(row, "timestamp")), 16),
        pad(&text_or_empty(get(row, "mode")), 6),
        pad(&text_or_empty(get(row, "structure_id")), 20),
        pad(&text_or_empty(get(row, "status")), 19),
        pad_left(&int_or_zero(get(row, "calls")), 3),
        pad_left(&int_or_zero(get(row, "tokens")), 8),
    )
}

/// 서버의 실행 목록을 `want` 개까지(없으면 전부) 쪽마다 읽는다.
async fn server_runs(api: &Api, want: Option<i64>) -> Result<Vec<Value>, ApiError> {
    let mut rows: Vec<Value> = Vec::new();
    loop {
        let limit = match want {
            Some(want) => (want - rows.len() as i64).clamp(1, PAGE),
            None => PAGE,
        };
        let doc = api.get(&format!("/api/runs?limit={limit}&offset={}", rows.len())).await?;
        let (page, total) = match &doc {
            Value::Object(map) => {
                (map.get("runs").and_then(Value::as_array).cloned().unwrap_or_default(), map.get("total").and_then(Value::as_i64))
            }
            Value::Array(items) => (items.clone(), None),
            _ => (Vec::new(), None),
        };
        let got = page.len();
        rows.extend(page.into_iter().filter(|r| r.is_object()));
        let enough = want.is_some_and(|want| rows.len() as i64 >= want);
        let exhausted = got == 0 || total.is_some_and(|total| rows.len() as i64 >= total) || total.is_none();
        if enough || exhausted {
            break;
        }
    }
    if let Some(want) = want {
        rows.truncate(want.max(0) as usize);
    }
    Ok(rows)
}

fn thousands(n: u64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// 모든 실행의 합 — 호출 · 토큰 · 비용(소수 넷째 자리) · 팀별 실행 수(많은 것부터, 같으면 먼저 나온 것부터).
struct Totals {
    runs: usize,
    calls: u64,
    tokens: u64,
    cost: Option<f64>,
    by_structure: Vec<(String, u64)>,
}

fn totals(rows: &[Value]) -> Totals {
    let num = |row: &Value, key: &str| get(row, key).as_f64().unwrap_or(0.0);
    let cost: f64 = rows.iter().map(|r| num(r, "cost_usd")).sum();
    let mut by_structure: Vec<(String, u64)> = Vec::new();
    for row in rows {
        let sid = get(row, "structure_id");
        let sid = if truthy(sid) { py_str(sid) } else { "?".to_string() };
        match by_structure.iter_mut().find(|(known, _)| *known == sid) {
            Some((_, n)) => *n += 1,
            None => by_structure.push((sid, 1)),
        }
    }
    by_structure.sort_by_key(|(_, n)| std::cmp::Reverse(*n));
    Totals {
        runs: rows.len(),
        calls: rows.iter().map(|r| num(r, "calls") as u64).sum(),
        tokens: rows.iter().map(|r| num(r, "tokens") as u64).sum(),
        cost: (cost != 0.0).then(|| format!("{cost:.4}").parse().unwrap_or(cost)),
        by_structure,
    }
}

/// `--total` — 파이썬 판과 같은 두 꼴의 줄.
fn total_lines(rows: &[Value]) -> Vec<String> {
    let t = totals(rows);
    let mut head_line = format!("{} runs total · {} calls · {}tok", t.runs, t.calls, thousands(t.tokens));
    if let Some(cost) = t.cost {
        head_line.push_str(&format!(" · ${}", py_float(cost)));
    }
    let mut lines = vec![head_line];
    lines.extend(t.by_structure.iter().map(|(sid, n)| format!("  {} {n} runs", pad(sid, 24))));
    lines
}

fn total_json(rows: &[Value]) -> Value {
    let t = totals(rows);
    let by: Map<String, Value> = t.by_structure.into_iter().map(|(sid, n)| (sid, json!(n))).collect();
    json!({"runs": t.runs, "calls": t.calls, "tokens": t.tokens, "cost_usd": t.cost, "by_structure": by})
}

pub async fn runs(args: RunsArgs, ctx: &Ctx) -> Exit {
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let want = if args.total { None } else { Some(args.last.max(0)) };
    let rows = if want == Some(0) {
        Vec::new()
    } else {
        match server_runs(&api, want).await {
            Ok(rows) => rows,
            Err(ApiError::Unreachable(_)) => {
                let Ok(root) = ctx.require_root() else { return Exit::Usage };
                offline_note(&api, "reading run history", root);
                let mut rows = local_runs(root);
                if let Some(want) = want {
                    rows.truncate(want as usize);
                }
                rows
            }
            Err(ApiError::Refused(why)) => {
                err_line(&format!("✗ {why}"));
                return Exit::Usage;
            }
            Err(err) => {
                err_line(&format!("✗ Could not list runs: {err}"));
                return Exit::Failed;
            }
        }
    };
    if args.total {
        out(&if args.json { pretty_json(&total_json(&rows), 2) } else { total_lines(&rows).join("\n") });
        return Exit::Ok;
    }
    if args.json {
        out(&pretty_json(&Value::Array(rows), 2));
        return Exit::Ok;
    }
    if std::io::stdout().is_terminal() {
        let mut table = Table::new(vec!["run_id", "time", "structure", "status", "calls", "rating"]);
        for row in &rows {
            let status = text_or_empty(get(row, "status"));
            let color = if status == "completed" { OK } else { ERR };
            let calls = get(row, "calls");
            let stars = get(row, "rating").as_u64().unwrap_or(0) as usize;
            table.row(vec![
                (text_or_empty(get(row, "run_id")), ACCENT),
                (head(&text_or_empty(get(row, "timestamp")), 16).to_string(), MUTED),
                (text_or_empty(get(row, "structure_id")), MUTED),
                (status, color),
                (if truthy(calls) { py_str(calls) } else { "0".into() }, MUTED),
                (if stars > 0 { "★".repeat(stars) } else { "—".into() }, MUTED),
            ]);
        }
        out(&table.render());
        return Exit::Ok;
    }
    let lines: Vec<String> = rows.iter().map(run_line).collect();
    if !lines.is_empty() {
        out(&lines.join("\n"));
    }
    Exit::Ok
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn structure_line_matches_python_format() {
        let row = json!({"meta": {"id": "alpha", "status": "verified", "name": "Alpha", "task_tags": ["code", "web"], "stats": {"runs": 3}}, "source": "saved"});
        assert_eq!(structure_line(&row), format!("{:24} {:9} {:7} runs={:<4} Alpha  [code,web]", "alpha", "verified", "saved", 3));
    }

    #[test]
    fn run_line_matches_python_format() {
        let row = json!({"run_id": "abc123", "timestamp": "2026-11-27T10:11:12.345Z", "mode": "cli", "structure_id": "alpha",
                         "status": "completed", "calls": 4, "tokens": 15100, "cost_usd": 0.42, "rating": 5});
        assert_eq!(
            run_line(&row),
            format!("abc123 2026-11-27T10:11 {:6} {:20} {:19} {:>3} calls {:>8}tok $0.42 ★5", "cli", "alpha", "completed", 4, 15100)
        );
        let bare = json!({"run_id": "x", "timestamp": "2026", "status": "failed"});
        assert_eq!(run_line(&bare), format!("x 2026 {:6} {:20} {:19} {:>3} calls {:>8}tok ★-", "", "", "failed", 0, 0));
    }

    #[test]
    fn total_lines_sum_and_group() {
        let rows = vec![
            json!({"structure_id": "a", "calls": 2, "tokens": 1500, "cost_usd": 0.1}),
            json!({"structure_id": "b", "calls": 1, "tokens": 500}),
            json!({"structure_id": "a", "calls": 3, "tokens": 1000000, "cost_usd": 0.02345}),
        ];
        let lines = total_lines(&rows);
        assert_eq!(lines[0], "3 runs total · 6 calls · 1,002,000tok · $0.1235");
        assert_eq!(lines[1], format!("  {:24} 2 runs", "a"));
        assert_eq!(lines[2], format!("  {:24} 1 runs", "b"));
    }

    #[test]
    fn local_files_are_listed_like_the_server() {
        let root = std::env::temp_dir().join(format!("nabla-cli-list-{}", std::process::id()));
        let structures = root.join("structures");
        std::fs::create_dir_all(structures.join("generated")).unwrap();
        std::fs::write(structures.join("generated").join("b.json"), r#"{"meta": {"id": "b", "name": "Old B"}}"#).unwrap();
        std::fs::write(structures.join("b.json"), r#"{"meta": {"id": "b", "name": "Bee"}}"#).unwrap();
        std::fs::write(structures.join("a.json"), r#"{"meta": {"id": "a", "name": "Ant"}}"#).unwrap();
        std::fs::write(structures.join("hidden.json"), r#"{"meta": {"id": "h", "name": "H", "group": "Internal"}}"#).unwrap();
        let run_dir = root.join("runs").join("2026-11-27").join("run_r1");
        std::fs::create_dir_all(&run_dir).unwrap();
        std::fs::write(
            run_dir.join("run.json"),
            r#"{"run_id": "r1", "timestamp": "2026-11-27T01:00:00Z", "status": "completed", "structure": {"meta": {"id": "a", "name": "Ant"}}, "totals": {"calls": 2, "tokens": {"total": 9}}}"#,
        )
        .unwrap();
        let rows = local_structures(&root);
        let names: Vec<_> = rows.iter().map(|r| r["meta"]["name"].as_str().unwrap().to_string()).collect();
        assert_eq!(names, vec!["Ant", "Bee"]);
        assert_eq!(rows[0]["meta"]["stats"]["runs"], 1);
        assert_eq!(rows[1]["source"], "saved");
        let runs = local_runs(&root);
        assert_eq!(runs[0]["tokens"], 9);
        assert_eq!(runs[0]["structure_id"], "a");
        std::fs::remove_dir_all(&root).unwrap();
    }
}
