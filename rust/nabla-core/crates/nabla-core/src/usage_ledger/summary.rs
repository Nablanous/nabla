//! 에이전트별 API(종량) 사용량과 비용 — `backend/usage_api_cost.py` 의 `summarize` · `price_call` · `_attribute` · `resolve_period` 를
//! 줄마다 옮겼다. 비용 규칙은 하나다: 호출 한 건의 비용 = 그 호출의 토큰 × 모델 카탈로그 단가. 저장된 비용(`cost_usd`)은 읽지 않는다.
//! 모르는 것은 모른다고 센다(`unknown_reasons`: `no_tokens` · `estimated` · `no_price` · `no_time`) — 0 으로 치지 않는다.

use std::collections::HashMap;

use chrono::{DateTime, NaiveDate, Utc};
use serde_json::{Map, Value, json};

use super::catalog::{billing_class, pays_per_token};
use super::pricing::{Table, cost_with_table, table_for};
use super::pyval::{IsoMoment, LocalZone, fsum, number, parse_iso, py_str, round6, trunc_int, truthy};
use super::scan::{RecordEntry, RunRecord};

pub const PERIODS: [&str; 4] = ["today", "7d", "30d", "all"];
/// run 의 `platform_agent` → 사용량을 붙일 설계 어시스턴트(옛 `nabla` 는 Del 로 모은다, D136).
const ASSISTANT_OF: [(&str, &str); 2] = [("del", "del"), ("nabla", "del")];
const PLATFORM_IDS: [&str; 1] = ["del"];
const FREE_KINDS: [&str; 3] = ["subscription", "local", "other"];

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
#[error("{0}")]
pub struct PeriodError(pub String);

/// 기간 이름(또는 직접 준 날짜 범위) → `{id, start, end}`. 날짜는 run 의 로컬 달력일이고 양끝을 포함한다.
pub fn resolve_period(period: &str, start: Option<&str>, end: Option<&str>, today: NaiveDate) -> Result<Value, PeriodError> {
    let day = |value: &str, name: &str| -> Result<NaiveDate, PeriodError> {
        let b = value.as_bytes();
        let shaped =
            b.len() == 10 && b[4] == b'-' && b[7] == b'-' && b.iter().enumerate().all(|(i, c)| i == 4 || i == 7 || c.is_ascii_digit());
        shaped
            .then(|| NaiveDate::parse_from_str(value, "%Y-%m-%d").ok())
            .flatten()
            .ok_or_else(|| PeriodError(format!("{name} must be a date like 2026-10-21")))
    };
    let (start, end) = (start.filter(|s| !s.is_empty()), end.filter(|s| !s.is_empty()));
    if start.is_some() || end.is_some() {
        let lo = start.map(|s| day(s, "start")).transpose()?;
        let hi = end.map(|e| day(e, "end")).transpose()?;
        if let (Some(lo), Some(hi)) = (lo, hi)
            && lo > hi
        {
            return Err(PeriodError("start must not be after end".into()));
        }
        let iso = |d: Option<NaiveDate>| d.map(|d| Value::String(d.to_string())).unwrap_or(Value::Null);
        return Ok(json!({"id": "custom", "start": iso(lo), "end": iso(hi)}));
    }
    if !PERIODS.contains(&period) {
        return Err(PeriodError(format!("period must be one of: {}", PERIODS.join(", "))));
    }
    if period == "all" {
        return Ok(json!({"id": "all", "start": null, "end": null}));
    }
    let days = match period {
        "today" => 1,
        "7d" => 7,
        _ => 30,
    };
    let first = today - chrono::Duration::days(days - 1);
    Ok(json!({"id": period, "start": first.to_string(), "end": today.to_string()}))
}

/// 호출 한 건 — 파일 모드의 원료(`_from_entry`).
#[derive(Debug, Clone)]
pub struct Call {
    pub ts: String,
    pub date: String,
    pub agent_id: Option<String>,
    pub model: String,
    pub submodel: Option<String>,
    pub platform_agent: Option<String>,
    pub input: Option<i64>,
    pub output: Option<i64>,
    pub total: Option<i64>,
    pub cached: i64,
    pub requests: Option<i64>,
    pub per_request: Option<Vec<Value>>,
    pub estimated: bool,
}

pub fn call_of(rec: &RunRecord, entry: &RecordEntry) -> Call {
    let empty = Map::new();
    let tokens = entry.tokens.as_ref().and_then(Value::as_object).unwrap_or(&empty);
    let (mut n_in, mut n_out) = (number(tokens.get("input")), number(tokens.get("output")));
    let mut total = number(tokens.get("total"));
    if total.is_none()
        && let (Some(i), Some(o)) = (n_in, n_out)
    {
        total = Some(i + o);
    }
    if total.is_none() {
        n_in = None;
        n_out = None;
    }
    let text = |v: &Option<Value>| v.as_ref().filter(|x| truthy(Some(x))).map(py_str);
    let requests = number(tokens.get("requests")).filter(|n| *n > 1.0).map(trunc_int);
    let per_request = tokens.get("per_request").and_then(Value::as_array).filter(|r| !r.is_empty()).cloned();
    Call {
        ts: rec.ts.clone(),
        date: rec.date.clone(),
        agent_id: text(&entry.agent_id),
        model: text(&entry.model).unwrap_or_else(|| "?".into()),
        submodel: text(&entry.submodel),
        platform_agent: rec.platform_agent.as_ref().and_then(Value::as_str).map(str::to_owned),
        input: n_in.map(trunc_int),
        output: n_out.map(trunc_int),
        total: total.map(trunc_int),
        cached: number(tokens.get("cached")).map(trunc_int).unwrap_or(0),
        requests,
        per_request,
        estimated: truthy(entry.tokens_estimated.as_ref()),
    }
}

/// 이 호출을 어느 표에 셀까 — `metered` · `subscription` · `local` · `other` · `unregistered`.
pub fn billing_kind(entry: Option<&Table>) -> &'static str {
    let Some(entry) = entry else { return "unregistered" };
    if pays_per_token(entry) {
        return "metered";
    }
    billing_class(entry).unwrap_or("other")
}

/// 러너의 `_tokens_measured` — 입력 · 출력이 둘 다 수이고 하나는 0 보다 크다.
fn measured(call: &Call) -> bool {
    match (call.input, call.output) {
        (Some(i), Some(o)) => i >= 0 && o >= 0 && (i > 0 || o > 0),
        _ => false,
    }
}

/// 기록의 시각 → UTC. 날짜만 있거나 읽을 수 없으면 None. 시간대가 없는 값은 이 컴퓨터의 시간대로 읽는다.
pub fn utc_of(ts: &str, zone: LocalZone) -> Option<DateTime<Utc>> {
    if ts.chars().count() <= 10 {
        return None;
    }
    match parse_iso(ts)? {
        IsoMoment::Aware(at) => Some(at.with_timezone(&Utc)),
        IsoMoment::Naive(naive) => zone.to_utc(naive),
    }
}

/// 그날의 단가표 — (모델, 서브모델, UTC 날짜) 마다 한 번 찾는다. 날짜 단계는 날짜로만 고르므로 같은 날의 호출은 같은 표를 쓴다.
pub type StepTables = HashMap<(String, Option<String>, NaiveDate), Option<Table>>;

/// 호출 하나의 비용 `(USD, None)` 또는 모르는 사유 `(None, reason)`. `table` 은 시각 없이 찾은 단가표(`table_for(entry, submodel, None)`)다.
pub fn price_call(
    entry: Option<&Table>,
    call: &Call,
    zone: LocalZone,
    table: Option<&Table>,
    steps: &mut StepTables,
) -> (Option<f64>, Option<&'static str>) {
    if call.total.is_none() {
        return (None, Some("no_tokens"));
    }
    if call.estimated {
        return (None, Some("estimated"));
    }
    if !measured(call) {
        return (None, Some("no_tokens"));
    }
    let mut tokens = Table::new();
    tokens.insert("input".into(), json!(call.input));
    tokens.insert("output".into(), json!(call.output));
    tokens.insert("cached".into(), json!(call.cached));
    if let Some(requests) = call.requests.filter(|r| *r != 0) {
        tokens.insert("requests".into(), json!(requests));
    }
    if let Some(rows) = &call.per_request {
        tokens.insert("per_request".into(), Value::Array(rows.clone()));
    }
    let (Some(entry), Some(table)) = (entry, table) else { return (None, Some("no_price")) };
    let at = utc_of(&call.ts, zone);
    if (truthy(table.get("peak")) || truthy(table.get("steps"))) && at.is_none() {
        return (None, Some("no_time"));
    }
    let cost = match at {
        None => cost_with_table(table, &tokens, None),
        Some(moment) => {
            let key = (call.model.clone(), call.submodel.clone(), moment.date_naive());
            let stepped = steps.entry(key).or_insert_with(|| table_for(entry, call.submodel.as_deref(), Some(moment)));
            stepped.as_ref().and_then(|t| cost_with_table(t, &tokens, Some(moment)))
        }
    };
    match cost {
        Some(cost) => (Some(cost), None),
        None => (None, Some("no_price")),
    }
}

fn attribute(owners: &HashMap<String, Vec<String>>, call: &Call) -> Vec<Option<String>> {
    let mut owner = call.agent_id.clone();
    if owner.is_none()
        && let Some([only]) = owners.get(&call.model).map(Vec::as_slice)
    {
        owner = Some(only.clone());
    }
    let mut idents: Vec<Option<String>> = owner.iter().cloned().map(Some).collect();
    let platform = call.platform_agent.as_deref().and_then(|p| ASSISTANT_OF.iter().find(|(tag, _)| *tag == p)).map(|(_, id)| *id);
    if let Some(platform) = platform
        && owner.as_deref() != Some(platform)
    {
        idents.push(Some(platform.to_owned()));
    }
    if idents.is_empty() { vec![None] } else { idents }
}

/// 한 묶음의 종량 호출 합계. 토큰은 받은 토큰만 더하고 추정 토큰은 따로 센다.
#[derive(Default, Clone)]
struct Cost {
    calls: i64,
    costs: Vec<f64>,
    reasons: Vec<(&'static str, i64)>,
    inp: i64,
    cached: i64,
    out: i64,
    token_calls: i64,
    est_calls: i64,
    est_tokens: i64,
}

impl Cost {
    fn add(&mut self, call: &Call, cost: Option<f64>, reason: Option<&'static str>) {
        self.calls += 1;
        match cost {
            Some(c) => self.costs.push(c),
            None => {
                let key = reason.unwrap_or("no_price");
                match self.reasons.iter_mut().find(|(k, _)| *k == key) {
                    Some(slot) => slot.1 += 1,
                    None => self.reasons.push((key, 1)),
                }
            }
        }
        let Some(total) = call.total else { return };
        if call.estimated {
            self.est_calls += 1;
            self.est_tokens += total;
        } else if let (Some(input), Some(output)) = (call.input, call.output) {
            let cached = call.cached.min(input);
            self.inp += input - cached;
            self.cached += cached;
            self.out += output;
            self.token_calls += 1;
        }
    }

    fn cost_usd(&self) -> Option<f64> {
        (!self.costs.is_empty()).then(|| round6(fsum(self.costs.iter().copied())))
    }

    fn as_json(&self) -> Value {
        let mut reasons = self.reasons.clone();
        reasons.sort_by(|a, b| a.0.cmp(b.0));
        let reasons: Map<String, Value> = reasons.into_iter().map(|(k, v)| (k.to_owned(), json!(v))).collect();
        let priced = self.costs.len() as i64;
        json!({
            "calls": self.calls, "priced_calls": priced, "unknown_calls": self.calls - priced,
            "unknown_reasons": reasons,
            "cost_usd": self.cost_usd(),
            "tokens": {"input": self.inp, "cached_input": self.cached, "output": self.out, "calls": self.token_calls},
            "estimated": {"calls": self.est_calls, "tokens": self.est_tokens},
        })
    }
}

/// 비용이 없는 호출(구독 좌석 · 로컬 끝점)의 합계 — 호출 수와 토큰만 센다.
#[derive(Default, Clone)]
struct Free {
    calls: i64,
    kinds: Vec<(&'static str, i64)>,
    measured: i64,
    estimated: i64,
    unknown: i64,
}

impl Free {
    fn add(&mut self, call: &Call, kind: &'static str) {
        self.calls += 1;
        match self.kinds.iter_mut().find(|(k, _)| *k == kind) {
            Some(slot) => slot.1 += 1,
            None => self.kinds.push((kind, 1)),
        }
        match call.total {
            None => self.unknown += 1,
            Some(t) if call.estimated => self.estimated += t,
            Some(t) => self.measured += t,
        }
    }

    fn as_json(&self) -> Value {
        let mut kinds = self.kinds.clone();
        kinds.sort_by(|a, b| a.0.cmp(b.0));
        let kinds: Map<String, Value> = kinds.into_iter().map(|(k, v)| (k.to_owned(), json!(v))).collect();
        json!({"calls": self.calls, "kinds": kinds, "measured_tokens": self.measured,
               "estimated_tokens": self.estimated, "token_unknown_calls": self.unknown})
    }
}

/// 모델 행에 보이는 적용 단가(USD / 1M 토큰) — 숫자가 어디서 왔는지 눈으로 대 볼 수 있게.
fn rates(entry: Option<&Table>, submodel: Option<&str>) -> Value {
    let Some(table) = entry.and_then(|e| table_for(e, submodel, None)).filter(|t| !t.is_empty()) else { return Value::Null };
    let mult = table.get("peak").and_then(Value::as_object).and_then(|p| p.get("multiplier"));
    let field = |k: &str| table.get(k).cloned().unwrap_or(Value::Null);
    json!({
        "input_per_mtok": field("input_per_mtok"),
        "cached_input_per_mtok": field("cached_input_per_mtok"),
        "output_per_mtok": field("output_per_mtok"),
        "peak_multiplier": match mult { Some(Value::Number(n)) => Value::Number(n.clone()), _ => Value::Null },
    })
}

struct Slot {
    ident: Option<String>,
    cost: Cost,
    models: Vec<((String, Option<String>), Cost)>,
    free: Free,
}

fn key_cmp_cost(a: Option<f64>, b: Option<f64>) -> std::cmp::Ordering {
    let (a, b) = (-a.unwrap_or(0.0), -b.unwrap_or(0.0));
    a.partial_cmp(&b).unwrap_or(std::cmp::Ordering::Equal)
}

/// 호출 목록 → 에이전트별 · 모델별 합계. 파일을 읽지 않는 순수 함수다.
pub fn summarize(
    calls: &[Call],
    models: &HashMap<String, Table>,
    owners: &HashMap<String, Vec<String>>,
    names: &HashMap<String, Value>,
    zone: LocalZone,
) -> Value {
    let mut slots: Vec<Slot> = Vec::new();
    let mut index: HashMap<Option<String>, usize> = HashMap::new();
    let (mut total_cost, mut total_free) = (Cost::default(), Free::default());
    let mut tables: HashMap<(String, Option<String>), Option<Table>> = HashMap::new();
    let mut steps = StepTables::new();

    let mut slot_of = |ident: &Option<String>, slots: &mut Vec<Slot>| -> usize {
        *index.entry(ident.clone()).or_insert_with(|| {
            slots.push(Slot { ident: ident.clone(), cost: Cost::default(), models: Vec::new(), free: Free::default() });
            slots.len() - 1
        })
    };

    for call in calls {
        let entry = models.get(&call.model);
        let kind = billing_kind(entry);
        let idents = attribute(owners, call);
        if FREE_KINDS.contains(&kind) {
            total_free.add(call, kind);
            for ident in &idents {
                let i = slot_of(ident, &mut slots);
                slots[i].free.add(call, kind);
            }
            continue;
        }
        let key = (call.model.clone(), call.submodel.clone());
        let table = tables.entry(key.clone()).or_insert_with(|| entry.and_then(|e| table_for(e, call.submodel.as_deref(), None))).clone();
        let (cost, reason) = price_call(entry, call, zone, table.as_ref(), &mut steps);
        total_cost.add(call, cost, reason);
        for ident in &idents {
            let i = slot_of(ident, &mut slots);
            let slot = &mut slots[i];
            slot.cost.add(call, cost, reason);
            match slot.models.iter_mut().find(|(k, _)| *k == key) {
                Some((_, acc)) => acc.add(call, cost, reason),
                None => {
                    let mut acc = Cost::default();
                    acc.add(call, cost, reason);
                    slot.models.push((key.clone(), acc));
                }
            }
        }
    }

    let mut rows: Vec<(Value, String)> = Vec::new();
    for slot in &slots {
        let mut model_rows: Vec<(Value, Option<f64>, i64, String, String)> = slot
            .models
            .iter()
            .map(|((model, submodel), acc)| {
                let entry = models.get(model);
                let mut row = json!({"model": model, "submodel": submodel, "registered": entry.is_some(),
                                     "rates": rates(entry, submodel.as_deref())});
                if let (Value::Object(row), Value::Object(acc)) = (&mut row, acc.as_json()) {
                    row.extend(acc);
                }
                (row, acc.cost_usd(), acc.calls, model.clone(), submodel.clone().unwrap_or_default())
            })
            .collect();
        model_rows.sort_by(|a, b| key_cmp_cost(a.1, b.1).then(b.2.cmp(&a.2)).then_with(|| a.3.cmp(&b.3)).then_with(|| a.4.cmp(&b.4)));
        let name = match &slot.ident {
            None => Value::String("Unattributed".into()),
            Some(id) => names.get(id).filter(|n| truthy(Some(n))).cloned().unwrap_or_else(|| Value::String(id.clone())),
        };
        let sort_name = py_str(&name).to_lowercase();
        let platform = slot.ident.as_deref().is_some_and(|id| PLATFORM_IDS.contains(&id));
        let row = json!({
            "id": slot.ident, "name": name, "platform": platform, "metered": slot.cost.as_json(),
            "models": model_rows.into_iter().map(|m| m.0).collect::<Vec<_>>(), "unmetered": slot.free.as_json(),
        });
        rows.push((row, sort_name));
    }
    let metered_calls = |r: &Value| r["metered"]["calls"].as_i64().unwrap_or(0);
    let metered_cost = |r: &Value| r["metered"]["cost_usd"].as_f64();
    rows.sort_by(|(a, an), (b, bn)| {
        let rank = |r: &Value| if metered_calls(r) != 0 { 0 } else { 1 };
        rank(a)
            .cmp(&rank(b))
            .then_with(|| key_cmp_cost(metered_cost(a), metered_cost(b)))
            .then_with(|| metered_calls(b).cmp(&metered_calls(a)))
            .then_with(|| an.cmp(bn))
    });
    json!({
        "totals": {"metered": total_cost.as_json(), "unmetered": total_free.as_json()},
        "agents": rows.into_iter().map(|(r, _)| r).collect::<Vec<_>>(),
    })
}

/// 파일 모드의 호출 목록 — mock run 은 섞지 않고, 기간(로컬 달력일, 양끝 포함) 밖의 run 은 건너뛴다.
pub fn calls_in(records: &[std::sync::Arc<RunRecord>], start: Option<&str>, end: Option<&str>) -> Vec<Call> {
    let mut out = Vec::new();
    for rec in records {
        if rec.mock {
            continue;
        }
        let day = rec.date.as_str();
        if start.is_some_and(|s| day < s) || end.is_some_and(|e| day > e) {
            continue;
        }
        out.extend(rec.entries.iter().map(|entry| call_of(rec, entry)));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn periods_include_both_ends_and_refuse_bad_input() {
        let today = NaiveDate::from_ymd_opt(2026, 11, 27).unwrap();
        assert_eq!(resolve_period("7d", None, None, today).unwrap(), json!({"id": "7d", "start": "2026-11-21", "end": "2026-11-27"}));
        assert_eq!(resolve_period("today", None, None, today).unwrap()["start"], "2026-11-27");
        assert_eq!(resolve_period("all", None, None, today).unwrap()["start"], Value::Null);
        assert_eq!(
            resolve_period("x", Some("2026-11-01"), None, today).unwrap(),
            json!({"id": "custom", "start": "2026-11-01", "end": null})
        );
        assert_eq!(resolve_period("bad", None, None, today).unwrap_err().0, "period must be one of: today, 7d, 30d, all");
        assert_eq!(resolve_period("7d", Some("2026-1-1"), None, today).unwrap_err().0, "start must be a date like 2026-10-21");
        assert_eq!(resolve_period("7d", Some("2026-11-02"), Some("2026-11-01"), today).unwrap_err().0, "start must not be after end");
    }

    #[test]
    fn naive_timestamps_read_in_the_given_zone() {
        let seoul = LocalZone::Fixed(chrono::FixedOffset::east_opt(9 * 3600).unwrap());
        let at = utc_of("2026-11-27T10:00:00", seoul).unwrap();
        assert_eq!(at.to_rfc3339(), "2026-11-27T01:00:00+00:00");
        assert!(utc_of("2026-11-27", seoul).is_none());
    }
}
