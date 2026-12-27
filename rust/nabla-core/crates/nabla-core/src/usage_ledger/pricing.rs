//! 단가표 → 호출 비용(USD). `backend/pricing.py` 를 줄마다 옮겼다 — 단가표는 느슨한 JSON 이라(`isinstance` 판정이 곧 규칙이다)
//! `serde_json::Map` 위에서 같은 판정을 쓴다.
//!
//! 세 겹이 이 순서로 겹친다. (1) 날짜 단계 — 호출 시각(UTC) 이하의 마지막 단계가 단가 셋과 구간을 통째로 갈아 끼운다. (2) 긴 프롬프트 구간 —
//! 요청 하나의 프롬프트 길이가 문턱에 닿으면 그 요청 전체를 그 구간의 단가로 센다. (3) 시간대 요금 — 센 값에 피크 배수를 곱한다.

use chrono::{DateTime, Datelike, NaiveDate, NaiveTime, Timelike, Utc};
use serde_json::{Map, Value};

use super::pyval::{fsum, is_num, py_str, round6};

pub type Table = Map<String, Value>;

const RATE_KEYS: [&str; 3] = ["input_per_mtok", "output_per_mtok", "cached_input_per_mtok"];
/// 단가 셋과 함께 행 · 단계가 통째로 갈아 끼우는 칸.
const PRICE_KEYS: [&str; 5] = ["input_per_mtok", "output_per_mtok", "cached_input_per_mtok", "tiers", "steps"];
const OVER: &str = "prompt_tokens_over";
const AT_LEAST: &str = "prompt_tokens_at_least";

/// 수가 아니면 0 — 단가표의 오타가 실행을 막으면 안 된다.
fn num(value: Option<&Value>) -> f64 {
    match value {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        _ => 0.0,
    }
}

fn count(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Number(n)) => n.as_f64().is_some_and(|f| f.is_finite() && f >= 0.0),
        _ => false,
    }
}

fn has_rates(table: &Table) -> bool {
    is_num(table.get("input_per_mtok")) && is_num(table.get("output_per_mtok"))
}

fn utc_date(at: DateTime<Utc>) -> NaiveDate {
    at.date_naive()
}

fn step_day(step: &Value) -> Option<NaiveDate> {
    let raw = step.as_object()?.get("from")?.as_str()?;
    let b = raw.as_bytes();
    let shaped = b.len() == 10 && b[4] == b'-' && b[7] == b'-' && b.iter().enumerate().all(|(i, c)| i == 4 || i == 7 || c.is_ascii_digit());
    if !shaped {
        return None;
    }
    NaiveDate::parse_from_str(raw, "%Y-%m-%d").ok()
}

/// 이 시각에 유효한 단가표 — 날짜 단계가 있으면 `at`(UTC 날짜) 이하인 마지막 단계의 단가 셋과 구간이 맨 위를 갈아 끼운 사본이다.
pub fn step_at(table: &Table, at: Option<DateTime<Utc>>) -> Table {
    let Some(at) = at else { return table.clone() };
    if !table.contains_key("steps") {
        return table.clone();
    }
    let day = utc_date(at);
    let mut current: Option<(NaiveDate, &Table)> = None;
    if let Some(Value::Array(steps)) = table.get("steps") {
        for step in steps {
            let Some(start) = step_day(step) else { continue };
            let Some(obj) = step.as_object() else { continue };
            if start > day || !has_rates(obj) {
                continue;
            }
            if current.is_none_or(|(d, _)| start >= d) {
                current = Some((start, obj));
            }
        }
    }
    let mut out: Table = table.iter().filter(|(k, _)| k.as_str() != "steps").map(|(k, v)| (k.clone(), v.clone())).collect();
    let Some((_, step)) = current else { return out };
    out.retain(|k, _| !PRICE_KEYS.contains(&k.as_str()));
    for key in RATE_KEYS.iter().chain(["tiers"].iter()) {
        if let Some(v) = step.get(*key) {
            out.insert((*key).to_owned(), v.clone());
        }
    }
    out
}

/// 구간의 문턱 `(토큰 수, 이상인가)` — 문턱 칸이 꼭 하나이고 양의 정수가 아니면 None(깨진 구간).
fn threshold(tier: &Table) -> Option<(i64, bool)> {
    let keys: Vec<&str> = [OVER, AT_LEAST].into_iter().filter(|k| tier.contains_key(*k)).collect();
    if keys.len() != 1 {
        return None;
    }
    let n = match tier.get(keys[0]) {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.as_i64()?,
        _ => return None,
    };
    (n > 0).then_some((n, keys[0] == AT_LEAST))
}

fn valid_tiers(table: &Table) -> Vec<((i64, bool), &Table)> {
    let Some(Value::Array(tiers)) = table.get("tiers") else { return Vec::new() };
    tiers.iter().filter_map(|t| t.as_object()).filter_map(|t| threshold(t).filter(|_| has_rates(t)).map(|limit| (limit, t))).collect()
}

fn reaches(limit: (i64, bool), prompt: f64) -> bool {
    let (n, inclusive) = limit;
    if inclusive { prompt >= n as f64 } else { prompt > n as f64 }
}

/// 이 프롬프트 길이의 단가 셋을 든 표 — 닿은 구간 가운데 문턱이 가장 높은 것, 없으면 맨 위 표. 단가 셋은 이 표의 `RATE_KEYS` 다.
fn tier_source(table: &Table, prompt: f64) -> &Table {
    let mut best: Option<((i64, bool), &Table)> = None;
    for (limit, tier) in valid_tiers(table) {
        if !reaches(limit, prompt) {
            continue;
        }
        let rank = (limit.0, !limit.1);
        if best.is_none_or(|(r, _)| rank > r) {
            best = Some((rank, tier));
        }
    }
    best.map(|(_, t)| t).unwrap_or(table)
}

/// 이 프롬프트 길이에 매기는 단가 셋 — 닿은 구간 가운데 문턱이 가장 높은 것, 없으면 맨 위 단가 셋.
pub fn tier_rates(table: &Table, prompt: f64) -> Table {
    let source = tier_source(table, prompt);
    RATE_KEYS.iter().filter_map(|k| source.get(*k).map(|v| ((*k).to_owned(), v.clone()))).collect()
}

/// 단가표나 그 날짜 단계 어느 하나에라도 긴 프롬프트 구간이 있는가.
pub fn tiered(table: &Table) -> bool {
    if !valid_tiers(table).is_empty() {
        return true;
    }
    match table.get("steps") {
        Some(Value::Array(steps)) => steps.iter().filter_map(|s| s.as_object()).any(|s| !valid_tiers(s).is_empty()),
        _ => false,
    }
}

fn close(a: f64, b: f64) -> bool {
    a == b || (a - b).abs() <= (1e-9 * a.abs().max(b.abs())).max(1e-9)
}

/// 요청별 사용량이 합계와 맞으면 그 줄들, 아니면 None.
fn breakdown(tokens: &Table) -> Option<Vec<&Table>> {
    let Some(Value::Array(rows)) = tokens.get("per_request") else { return None };
    if rows.is_empty() {
        return None;
    }
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        let r = row.as_object()?;
        let cached_ok = matches!(r.get("cached"), None | Some(Value::Null)) || count(r.get("cached"));
        if !(count(r.get("input")) && count(r.get("output")) && cached_ok) {
            return None;
        }
        out.push(r);
    }
    if let Some(Value::Number(n)) = tokens.get("requests")
        && (n.is_i64() || n.is_u64())
        && n.as_u64() != Some(out.len() as u64)
    {
        return None;
    }
    for key in ["input", "output", "cached"] {
        let total = tokens.get(key);
        if count(total) && !close(fsum(out.iter().map(|r| num(r.get(key)))), num(total)) {
            return None;
        }
    }
    Some(out)
}

/// 이 사용량을 이루는 요청들. 여러 요청을 합쳤는데 내역이 없고 합계가 문턱에 닿으면 None — 정확한 비용을 셀 수 없다.
pub fn requests_of<'a>(table: &Table, tokens: &'a Table) -> Option<Vec<&'a Table>> {
    if let Some(rows) = breakdown(tokens) {
        return Some(rows);
    }
    let several = match tokens.get("requests") {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => match n.as_i64() {
            Some(v) => v > 1,
            None => true,
        },
        _ => false,
    };
    let prompt = num(tokens.get("input"));
    if several && valid_tiers(table).iter().any(|(limit, _)| reaches(*limit, prompt)) {
        return None;
    }
    Some(vec![tokens])
}

/// 요청 하나의 비용(반올림 · 피크 배수 전).
pub fn request_cost(table: &Table, usage: &Table) -> f64 {
    let total_in = num(usage.get("input"));
    let rates = tier_source(table, total_in);
    let rate_in = num(rates.get("input_per_mtok"));
    let cost_in = match rates.get("cached_input_per_mtok") {
        Some(Value::Number(cached_rate)) => {
            let cached = num(usage.get("cached")).max(0.0).min(total_in);
            (total_in - cached) / 1e6 * rate_in + cached / 1e6 * cached_rate.as_f64().unwrap_or(0.0)
        }
        _ => total_in / 1e6 * rate_in,
    };
    cost_in + num(usage.get("output")) / 1e6 * num(rates.get("output_per_mtok"))
}

/// 파이썬 `int(text)` 의 흔한 꼴 — 앞뒤 공백, 부호, 숫자 사이의 밑줄.
fn py_int(text: &str) -> Option<i64> {
    let t = text.trim();
    let (neg, body) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    if body.is_empty() || body.starts_with('_') || body.ends_with('_') || body.contains("__") {
        return None;
    }
    if !body.bytes().all(|b| b.is_ascii_digit() || b == b'_') {
        return None;
    }
    let v: i64 = body.replace('_', "").parse().ok()?;
    Some(if neg { -v } else { v })
}

fn clock(value: &Value) -> Option<NaiveTime> {
    let text = py_str(value);
    let (hh, mm) = text.split_once(':')?;
    let (h, m) = (py_int(hh)?, py_int(mm)?);
    NaiveTime::from_hms_opt(u32::try_from(h).ok()?, u32::try_from(m).ok()?, 0)
}

fn weekday_listed(days: &[Value], weekday: u32) -> bool {
    days.iter().any(|d| match d {
        Value::Number(n) => n.as_f64() == Some(f64::from(weekday)),
        Value::Bool(b) => u32::from(*b) == weekday,
        _ => false,
    })
}

/// `at` 이 피크 창 안인가. 창은 `[시작, 끝)` 이고 UTC 로 읽는다. 선언이 깨졌으면 False.
pub fn in_peak(peak: Option<&Value>, at: DateTime<Utc>) -> bool {
    let Some(Value::Object(peak)) = peak else { return false };
    if let Some(Value::Array(days)) = peak.get("weekdays")
        && !days.is_empty()
        && !weekday_listed(days, at.weekday().num_days_from_monday())
    {
        return false;
    }
    let now = NaiveTime::from_hms_nano_opt(at.hour(), at.minute(), at.second(), at.nanosecond() / 1000 * 1000).unwrap_or(NaiveTime::MIN);
    let Some(Value::Array(windows)) = peak.get("utc_windows") else { return false };
    for window in windows {
        let Value::Array(pair) = window else { continue };
        if pair.len() != 2 {
            continue;
        }
        let (Some(start), Some(end)) = (clock(&pair[0]), clock(&pair[1])) else { continue };
        if start <= now && now < end {
            return true;
        }
    }
    false
}

/// 이 시각의 요금 배수 — 피크 선언이 없거나 시각을 모르면 1.
pub fn peak_multiplier(pricing: &Table, at: Option<DateTime<Utc>>) -> f64 {
    let Some(at) = at else { return 1.0 };
    let peak = pricing.get("peak");
    if !in_peak(peak, at) {
        return 1.0;
    }
    let mult = num(peak.and_then(|p| p.get("multiplier")));
    if mult > 0.0 { mult } else { 1.0 }
}

/// 예약이 내다보는 거리 — 그 안에 시작하는 날짜 단계의 단가도 예약에 든다.
pub const BOUND_HORIZON_DAYS: i64 = 1;

/// 보내기 전 예약에 쓰는 가장 비싼 단가(입력 · 출력, USD / 1M). 정산(`cost_usd`)은 이 값을 넘지 않는다.
pub fn bound_rates(table: Option<&Table>, prompt: f64, at: Option<DateTime<Utc>>) -> (f64, f64) {
    let Some(table) = table else { return (0.0, 0.0) };
    let tables: Vec<Table> = match at {
        Some(at) => vec![step_at(table, Some(at)), step_at(table, Some(at + chrono::Duration::days(BOUND_HORIZON_DAYS)))],
        None => {
            let mut all = vec![table.iter().filter(|(k, _)| k.as_str() != "steps").map(|(k, v)| (k.clone(), v.clone())).collect()];
            if let Some(Value::Array(steps)) = table.get("steps") {
                for day in steps.iter().filter_map(step_day) {
                    all.push(step_at(table, Some(day.and_time(NaiveTime::MIN).and_utc())));
                }
            }
            all
        }
    };
    let (mut best_in, mut best_out) = (0.0f64, 0.0f64);
    for t in &tables {
        let mut sources: Vec<&Table> = vec![t];
        sources.extend(valid_tiers(t).into_iter().filter(|(limit, _)| reaches(*limit, prompt)).map(|(_, tier)| tier));
        for rates in sources {
            best_in = best_in.max(num(rates.get("input_per_mtok"))).max(num(rates.get("cached_input_per_mtok")));
            best_out = best_out.max(num(rates.get("output_per_mtok")));
        }
    }
    (best_in, best_out)
}

/// 행의 기본 모델 — API 행은 `api.model`, CLI 행은 `cli_model`.
pub fn default_model(entry: &Table) -> Option<&str> {
    let name = if entry.get("interface").and_then(Value::as_str) == Some("api") {
        entry.get("api").and_then(Value::as_object).and_then(|api| api.get("model"))
    } else {
        entry.get("cli_model")
    };
    name.and_then(Value::as_str).filter(|s| !s.is_empty())
}

/// 이 호출에 쓸 단가표 — 서브모델 행이 있으면 그 단가, 없으면 기본 모델 단가(카탈로그 단가표는 기본 모델일 때만). 모르면 None.
pub fn table_for(entry: &Table, submodel: Option<&str>, at: Option<DateTime<Utc>>) -> Option<Table> {
    let Some(Value::Object(pricing)) = entry.get("pricing") else { return None };
    if pricing.is_empty() {
        return None;
    }
    let row = match (submodel.filter(|s| !s.is_empty()), pricing.get("submodels")) {
        (Some(sub), Some(Value::Object(rows))) => rows.get(sub).and_then(Value::as_object),
        _ => None,
    };
    let table = match row {
        None => {
            let catalog = super::pyval::truthy(pricing.get("catalog"));
            if catalog && submodel.is_some_and(|s| !s.is_empty() && Some(s) != default_model(entry)) {
                return None;
            }
            has_rates(pricing).then(|| pricing.clone())
        }
        Some(row) => {
            let mut merged: Table = pricing
                .iter()
                .filter(|(k, _)| !PRICE_KEYS.contains(&k.as_str()) && k.as_str() != "submodels")
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect();
            for (k, v) in row {
                merged.insert(k.clone(), v.clone());
            }
            has_rates(&merged).then_some(merged)
        }
    }?;
    Some(if at.is_some() { step_at(&table, at) } else { table })
}

/// 단가 × 토큰 → USD. 단가표가 없거나 토큰이 비면 None. 요청 여럿을 합친 토큰이 내역 없이 구간 문턱에 닿아도 None 이다.
pub fn cost_usd(entry: &Table, tokens: &Table, at: Option<DateTime<Utc>>, submodel: Option<&str>) -> Option<f64> {
    cost_with_table(&table_for(entry, submodel, at)?, tokens, at)
}

/// `cost_usd` 의 몸 — 이미 찾은 그 시각의 단가표(`table_for(entry, submodel, at)`)로 센다. 날짜 단계는 UTC 날짜로만 고르므로 같은 날의 호출은
/// 같은 단가표를 나눠 쓸 수 있다(`summary::summarize` 가 모델 · 서브모델 · 날짜마다 한 번 찾는다). 피크 배수는 호출 시각마다 잰다.
pub fn cost_with_table(pricing: &Table, tokens: &Table, at: Option<DateTime<Utc>>) -> Option<f64> {
    if pricing.is_empty() || tokens.is_empty() {
        return None;
    }
    let parts = requests_of(pricing, tokens)?;
    let cost = fsum(parts.iter().map(|part| request_cost(pricing, part)));
    Some(round6(cost * peak_multiplier(pricing, at)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn obj(v: Value) -> Table {
        v.as_object().unwrap().clone()
    }

    fn at(text: &str) -> Option<DateTime<Utc>> {
        Some(DateTime::parse_from_rfc3339(text).unwrap().with_timezone(&Utc))
    }

    #[test]
    fn cached_input_is_a_subset_of_input() {
        let entry = obj(json!({"interface": "api", "api": {"model": "m"},
            "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0, "cached_input_per_mtok": 0.1}}));
        let tokens = obj(json!({"input": 1_000_000, "output": 500_000, "cached": 400_000}));
        assert_eq!(cost_usd(&entry, &tokens, None, None), Some(1.64));
        let over = obj(json!({"input": 100, "output": 0, "cached": 900}));
        assert_eq!(cost_usd(&entry, &over, None, None), Some(round6(100.0 / 1e6 * 0.1)));
    }

    #[test]
    fn tiers_steps_and_peak_stack_in_order() {
        let entry = obj(json!({"interface": "api", "api": {"model": "m"}, "pricing": {
            "input_per_mtok": 1.0, "output_per_mtok": 2.0,
            "tiers": [{"prompt_tokens_over": 1000, "input_per_mtok": 10.0, "output_per_mtok": 20.0}],
            "steps": [{"from": "2026-12-01", "input_per_mtok": 3.0, "output_per_mtok": 4.0}],
            "peak": {"multiplier": 2.0, "utc_windows": [["01:00", "04:00"]], "weekdays": [0, 1, 2, 3, 4]}}}));
        let small = obj(json!({"input": 1000, "output": 1000}));
        let large = obj(json!({"input": 1001, "output": 0}));
        assert_eq!(cost_usd(&entry, &small, at("2026-11-24T05:00:00Z"), None), Some(0.003));
        assert_eq!(cost_usd(&entry, &large, at("2026-11-24T05:00:00Z"), None), Some(round6(1001.0 / 1e6 * 10.0)));
        assert_eq!(cost_usd(&entry, &small, at("2026-11-24T02:00:00Z"), None), Some(0.006), "Tuesday peak doubles");
        assert_eq!(cost_usd(&entry, &small, at("2026-11-29T02:00:00Z"), None), Some(0.003), "Sunday is off peak");
        assert_eq!(
            cost_usd(&entry, &large, at("2026-12-02T05:00:00Z"), None),
            Some(round6(1001.0 / 1e6 * 3.0)),
            "a step without tiers drops the long prompt tier"
        );
    }

    #[test]
    fn merged_requests_without_a_breakdown_are_unknown_once_a_tier_is_reachable() {
        let entry = obj(json!({"interface": "api", "api": {"model": "m"}, "pricing": {
            "input_per_mtok": 1.0, "output_per_mtok": 2.0,
            "tiers": [{"prompt_tokens_at_least": 1000, "input_per_mtok": 10.0, "output_per_mtok": 20.0}]}}));
        let merged = obj(json!({"input": 1500, "output": 10, "cached": 0, "requests": 2}));
        assert_eq!(cost_usd(&entry, &merged, None, None), None);
        let detailed = obj(json!({"input": 1500, "output": 10, "cached": 0, "requests": 2,
            "per_request": [{"input": 1000, "output": 5}, {"input": 500, "output": 5}]}));
        let want = round6(fsum([1000.0 / 1e6 * 10.0 + 5.0 / 1e6 * 20.0, 500.0 / 1e6 * 1.0 + 5.0 / 1e6 * 2.0]));
        assert_eq!(cost_usd(&entry, &detailed, None, None), Some(want));
        let wrong = obj(json!({"input": 1500, "output": 10, "cached": 0, "requests": 3,
            "per_request": [{"input": 1000, "output": 5}, {"input": 500, "output": 5}]}));
        assert_eq!(cost_usd(&entry, &wrong, None, None), None, "a breakdown with the wrong count is ignored");
    }

    #[test]
    fn catalog_tables_never_borrow_another_models_price() {
        let entry = obj(json!({"interface": "cli", "cli_model": "base", "pricing": {
            "catalog": true, "input_per_mtok": 1.0, "output_per_mtok": 1.0,
            "submodels": {"pro": {"input_per_mtok": 5.0, "output_per_mtok": 5.0}}}}));
        let tokens = obj(json!({"input": 1_000_000, "output": 0}));
        assert_eq!(cost_usd(&entry, &tokens, None, Some("base")), Some(1.0));
        assert_eq!(cost_usd(&entry, &tokens, None, Some("pro")), Some(5.0));
        assert_eq!(cost_usd(&entry, &tokens, None, Some("unknown")), None);
        assert!(table_for(&obj(json!({"pricing": null})), None, None).is_none());
    }

    #[test]
    fn bound_rates_take_the_most_expensive_reachable_choice() {
        let table = obj(json!({"input_per_mtok": 1.0, "output_per_mtok": 2.0, "cached_input_per_mtok": 0.5,
            "tiers": [{"prompt_tokens_over": 100, "input_per_mtok": 4.0, "output_per_mtok": 8.0}],
            "steps": [{"from": "2026-12-01", "input_per_mtok": 6.0, "output_per_mtok": 1.0}]}));
        assert_eq!(bound_rates(Some(&table), 50.0, at("2026-11-29T00:00:00Z")), (1.0, 2.0));
        assert_eq!(bound_rates(Some(&table), 500.0, at("2026-11-29T00:00:00Z")), (4.0, 8.0));
        assert_eq!(bound_rates(Some(&table), 50.0, at("2026-11-30T12:00:00Z")), (6.0, 2.0), "tomorrow's step is inside the horizon");
        assert_eq!(bound_rates(None, 50.0, None), (0.0, 0.0));
    }

    #[test]
    fn clock_text_reads_like_python_int() {
        assert_eq!(clock(&json!("01:30")), NaiveTime::from_hms_opt(1, 30, 0));
        assert_eq!(clock(&json!(" 1: 05")), NaiveTime::from_hms_opt(1, 5, 0));
        assert_eq!(clock(&json!("24:00")), None);
        assert_eq!(clock(&json!(1)), None);
    }
}
