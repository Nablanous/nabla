//! 모델 카탈로그(`registry/model-catalog.json`) + `registry/models.json` → 비용 계산이 읽는 모델 행. `backend/model_catalog.py` 의
//! 투영(`project_rows` · `_project` · `_synthesize`) 가운데 **단가와 과금 분류**가 읽는 칸(`pricing` · `catalog.metered` · `auth_type` ·
//! `endpoint_unverified` · `submodels` · 기본 모델)을 같은 규칙으로 채운다. 모델 이름은 어디에도 박지 않는다(D487) — 전부 파일에서 온다.
//!
//! 옮기지 않은 것: 카탈로그 검증(`validate` — 내장 파일은 파이썬 시험이 잰다), 사용자 끝점(`config/model-endpoints.json`)의 합치기,
//! Hermes 에이전트의 표시 이름 다시 짓기(`normalize_hermes_agent`). 앞의 둘은 그 끝점의 호출이 레지스트리에 없는 모델(`no_price`)로 세어지고,
//! 마지막은 표시 이름만 다르다.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value};

use super::pricing::{Table, default_model};
use super::pyval::truthy;

#[derive(Debug, thiserror::Error)]
pub enum CatalogError {
    #[error("registry/models.json could not be read: {0}")]
    Read(String),
    #[error("registry/models.json format error (not a list)")]
    NotAList,
}

/// 카탈로그 문서 — 끝점 · 하네스(파일 순서) · 조합.
#[derive(Debug, Default, Clone)]
pub struct Catalog {
    endpoints: Map<String, Value>,
    harnesses: Map<String, Value>,
    combos: Vec<Value>,
    link: HashMap<String, (String, String)>,
}

/// 조합 한 줄의 해석본 가운데 투영이 읽는 칸.
struct Combo {
    model: String,
    status: Option<String>,
    price: Option<Table>,
}

const TEMPLATE_KEYS: [&str; 7] = ["interface", "adapter", "command", "tier", "strengths", "supports_session", "agentic"];
const RATE_FIELDS: [&str; 3] = ["input", "cached_input", "output"];
const PRICE_META: [&str; 4] = ["note", "sources", "verified", "verify_after"];
const TIER_LIMITS: [&str; 2] = ["prompt_tokens_over", "prompt_tokens_at_least"];

impl Catalog {
    /// 카탈로그를 읽는다 — 예외 없음. 없거나 깨졌으면 빈 카탈로그이고 행은 투영 없이 지나간다(파이썬 `load` 와 같다).
    pub fn load(path: &Path) -> Catalog {
        let doc = fs::read(path).ok().and_then(|raw| serde_json::from_slice::<Value>(&raw).ok());
        doc.map(|d| Catalog::from_doc(&d)).unwrap_or_default()
    }

    pub fn from_doc(doc: &Value) -> Catalog {
        let field = |k: &str| doc.get(k).and_then(Value::as_object).cloned().unwrap_or_default();
        let endpoints = field("endpoints");
        let harnesses = field("harnesses");
        let combos = doc.get("combos").and_then(Value::as_array).cloned().unwrap_or_default();
        let mut link = HashMap::new();
        for (hid, h) in &harnesses {
            if let Some(rows) = h.get("rows").and_then(Value::as_object) {
                for (rid, eid) in rows {
                    if let Some(eid) = eid.as_str() {
                        link.entry(rid.clone()).or_insert_with(|| (hid.clone(), eid.to_owned()));
                    }
                }
            }
        }
        Catalog { endpoints, harnesses, combos, link }
    }

    pub fn is_empty(&self) -> bool {
        self.harnesses.is_empty()
    }

    fn row_combos(&self, row_id: &str) -> Vec<Combo> {
        let Some((hid, eid)) = self.link.get(row_id) else { return Vec::new() };
        self.combos
            .iter()
            .filter(|c| {
                c.get("harness").and_then(Value::as_str) == Some(hid.as_str())
                    && c.get("endpoint").and_then(Value::as_str) == Some(eid.as_str())
                    && (!truthy(c.get("rows"))
                        || c.get("rows").and_then(Value::as_array).is_some_and(|r| r.iter().any(|x| x.as_str() == Some(row_id))))
            })
            .filter_map(|c| {
                Some(Combo {
                    model: c.get("model")?.as_str()?.to_owned(),
                    status: match c.get("status") {
                        None => Some("active".to_owned()),
                        Some(v) => v.as_str().map(str::to_owned),
                    },
                    price: price_of(c.get("price")),
                })
            })
            .collect()
    }

    /// 카탈로그가 합성하는 행 id — 끝점을 받는 하네스가 네이티브가 아닌 끝점에 붙인 행. 같은 id 의 물리 행은 버린다.
    fn synthesized_row_ids(&self) -> HashSet<String> {
        let mut out = HashSet::new();
        for h in self.harnesses.values() {
            if !truthy(h.get("custom_endpoints")) {
                continue;
            }
            for (rid, eid) in h.get("rows").and_then(Value::as_object).into_iter().flatten() {
                let protocol = eid.as_str().and_then(|e| self.endpoints.get(e)).and_then(|e| e.get("protocol"));
                if !matches!(protocol, None | Some(Value::Null)) && protocol.and_then(Value::as_str) != Some("native") {
                    out.insert(rid.clone());
                }
            }
        }
        out
    }
}

/// 조합 단가의 해석본(`_price`) — 단가 대신 까닭을 적은 표지(`status`)는 단가 칸이 없다.
fn price_of(raw: Option<&Value>) -> Option<Table> {
    let raw = raw?.as_object()?;
    let mut out = Table::new();
    if raw.contains_key("status") {
        for key in std::iter::once("status").chain(PRICE_META) {
            if let Some(v) = raw.get(key) {
                out.insert(key.to_owned(), v.clone());
            }
        }
        return Some(out);
    }
    for key in RATE_FIELDS {
        out.insert(key.to_owned(), raw.get(key).cloned().unwrap_or(Value::Null));
    }
    for key in ["tiers", "steps"].into_iter().chain(PRICE_META) {
        if let Some(v) = raw.get(key) {
            out.insert(key.to_owned(), v.clone());
        }
    }
    Some(out)
}

fn rates_of(src: &Map<String, Value>) -> Table {
    let mut out = Table::new();
    out.insert("input_per_mtok".into(), src.get("input").cloned().unwrap_or(Value::Null));
    out.insert("output_per_mtok".into(), src.get("output").cloned().unwrap_or(Value::Null));
    if let Some(cached) = src.get("cached_input").filter(|v| !v.is_null()) {
        out.insert("cached_input_per_mtok".into(), cached.clone());
    }
    out
}

fn tiers_of(tiers: &[Value]) -> Vec<Value> {
    tiers
        .iter()
        .filter_map(Value::as_object)
        .map(|t| {
            let mut out = Table::new();
            for key in TIER_LIMITS {
                if let Some(v) = t.get(key) {
                    out.insert(key.to_owned(), v.clone());
                }
            }
            out.extend(rates_of(t));
            Value::Object(out)
        })
        .collect()
}

/// 조합 단가 → `pricing` 이 읽는 한 벌(`_rate`). 입력 · 출력 중 하나라도 모르거나 표지를 적은 조합이면 None.
fn rate_of(price: Option<&Table>) -> Option<Table> {
    let price = price.filter(|p| !p.is_empty())?;
    if price.get("status").is_some_and(|s| !s.is_null()) {
        return None;
    }
    if price.get("input").is_none_or(Value::is_null) || price.get("output").is_none_or(Value::is_null) {
        return None;
    }
    let mut out = rates_of(price);
    if let Some(tiers) = price.get("tiers").filter(|t| truthy(Some(t))).and_then(Value::as_array) {
        out.insert("tiers".into(), Value::Array(tiers_of(tiers)));
    }
    if let Some(steps) = price.get("steps").filter(|s| truthy(Some(s))).and_then(Value::as_array) {
        let steps = steps
            .iter()
            .filter_map(Value::as_object)
            .map(|s| {
                let mut step = Table::new();
                step.insert("from".into(), s.get("from").cloned().unwrap_or(Value::Null));
                step.extend(rates_of(s));
                if let Some(tiers) = s.get("tiers") {
                    step.insert("tiers".into(), Value::Array(tiers.as_array().map(|t| tiers_of(t)).unwrap_or_default()));
                }
                Value::Object(step)
            })
            .collect();
        out.insert("steps".into(), Value::Array(steps));
    }
    Some(out)
}

fn project(row: &Table, cat: &Catalog, hid: &str, eid: &str) -> Table {
    let endpoint = cat.endpoints.get(eid).and_then(Value::as_object).cloned().unwrap_or_default();
    let combos = cat.row_combos(row.get("id").and_then(Value::as_str).unwrap_or(""));
    let live: Vec<&Combo> = combos.iter().filter(|c| c.status.as_deref() != Some("retired")).collect();
    let explicit: Vec<String> = row
        .get("submodels")
        .and_then(Value::as_array)
        .map(|s| s.iter().filter_map(|x| x.as_str().map(str::to_owned)).collect())
        .unwrap_or_default();
    let names: Vec<String> = if explicit.is_empty() { live.iter().map(|c| c.model.clone()).collect() } else { explicit };
    let in_list: HashSet<&str> = names.iter().map(String::as_str).collect();
    let mut out = row.clone();
    out.insert("submodels".into(), Value::Array(names.iter().cloned().map(Value::String).collect()));

    let row_priced = row.get("pricing").and_then(Value::as_object).is_some_and(|p| !p.is_empty());
    if !row_priced {
        let mut rates: Vec<(String, Table)> = Vec::new();
        for c in &live {
            if !in_list.contains(c.model.as_str()) {
                continue;
            }
            if let Some(rate) = rate_of(c.price.as_ref()) {
                match rates.iter_mut().find(|(m, _)| *m == c.model) {
                    Some(slot) => slot.1 = rate,
                    None => rates.push((c.model.clone(), rate)),
                }
            }
        }
        if rates.is_empty() {
            out.insert("pricing".into(), row.get("pricing").cloned().unwrap_or(Value::Null));
        } else {
            let default = default_model(&out).map(str::to_owned);
            let mut pricing = Table::new();
            pricing.insert("currency".into(), Value::String("USD".into()));
            pricing.insert("catalog".into(), Value::Bool(true));
            if let Some((_, rate)) = rates.iter().find(|(m, _)| Some(m) == default.as_ref()) {
                pricing.extend(rate.clone());
            }
            if let Some(peak) = endpoint.get("peak").filter(|p| truthy(Some(p))) {
                pricing.insert("peak".into(), peak.clone());
            }
            let others: Table =
                rates.into_iter().filter(|(m, _)| Some(m) != default.as_ref()).map(|(m, r)| (m, Value::Object(r))).collect();
            if !others.is_empty() {
                pricing.insert("submodels".into(), Value::Object(others));
            }
            out.insert("pricing".into(), Value::Object(pricing));
        }
    }

    let mut catalog = Table::new();
    catalog.insert("harness".into(), Value::String(hid.to_owned()));
    catalog.insert("endpoint".into(), Value::String(eid.to_owned()));
    catalog.insert("origin".into(), endpoint.get("origin").cloned().unwrap_or_else(|| Value::String("builtin".into())));
    for key in ["protocol", "auth_type", "metered", "unattended_ok"] {
        catalog.insert(key.into(), endpoint.get(key).cloned().unwrap_or(Value::Null));
    }
    let unverified = endpoint.get("unverified").and_then(Value::as_array).cloned().unwrap_or_default();
    catalog.insert("endpoint_unverified".into(), Value::Array(unverified));
    out.insert("catalog".into(), Value::Object(catalog));
    out
}

fn synthesize(template: &Table, cat: &Catalog, rid: &str, eid: &str) -> Table {
    let endpoint = cat.endpoints.get(eid).and_then(Value::as_object).cloned().unwrap_or_default();
    let mut row = Table::new();
    for key in TEMPLATE_KEYS {
        if let Some(v) = template.get(key) {
            row.insert(key.to_owned(), v.clone());
        }
    }
    let live: Vec<Combo> = cat.row_combos(rid).into_iter().filter(|c| c.status.as_deref() != Some("retired")).collect();
    row.insert("id".into(), Value::String(rid.to_owned()));
    let vendor = endpoint.get("vendor").filter(|v| truthy(Some(v))).cloned();
    row.insert("provider".into(), vendor.unwrap_or_else(|| Value::String("external".into())));
    row.insert("interface".into(), template.get("interface").cloned().unwrap_or_else(|| Value::String("cli".into())));
    row.insert("submodels".into(), Value::Array(live.iter().map(|c| Value::String(c.model.clone())).collect()));
    if let Some(first) = live.first() {
        row.insert("cli_model".into(), Value::String(first.model.clone()));
    }
    if endpoint.get("origin").and_then(Value::as_str) == Some("user") {
        row.insert("source".into(), Value::String("user".into()));
    }
    row
}

/// `models.json` 행 목록 → 카탈로그를 채운 행 목록(원본 불변). 모르는 행 · 사용자 행은 그대로, 합성 행은 뒤에 붙는다.
pub fn project_rows(rows: Vec<Value>, cat: &Catalog) -> Vec<Value> {
    if cat.is_empty() {
        return rows;
    }
    let reserved = cat.synthesized_row_ids();
    let mut out = Vec::with_capacity(rows.len());
    let mut have: HashMap<String, Table> = HashMap::new();
    for row in rows {
        let Some(obj) = row.as_object() else {
            out.push(row);
            continue;
        };
        let Some(id) = obj.get("id").and_then(Value::as_str).map(str::to_owned) else {
            out.push(row);
            continue;
        };
        if reserved.contains(&id) {
            continue;
        }
        have.insert(id.clone(), obj.clone());
        let user = obj.get("source").and_then(Value::as_str) == Some("user");
        match cat.link.get(&id) {
            Some((hid, eid)) if !user => out.push(Value::Object(project(obj, cat, hid, eid))),
            _ => out.push(row),
        }
    }
    for (hid, h) in &cat.harnesses {
        let template = h.get("template").and_then(Value::as_str).unwrap_or("");
        let Some(tpl) = have.get(template) else { continue };
        for (rid, eid) in h.get("rows").and_then(Value::as_object).into_iter().flatten() {
            let Some(eid) = eid.as_str() else { continue };
            if have.contains_key(rid) {
                continue;
            }
            out.push(Value::Object(project(&synthesize(tpl, cat, rid, eid), cat, hid, eid)));
        }
    }
    out
}

/// `storage.read_model_rows` — 파일이 없으면 빈 목록, 못 읽거나 목록이 아니면 오류.
pub fn read_model_rows(registry: &Path, cat: &Catalog) -> Result<Vec<Table>, CatalogError> {
    let path = registry.join("models.json");
    if !path.exists() {
        return Ok(Vec::new());
    }
    let raw = fs::read(&path).map_err(|e| CatalogError::Read(e.to_string()))?;
    let doc: Value = serde_json::from_slice(&raw).map_err(|e| CatalogError::Read(e.to_string()))?;
    let Value::Array(rows) = doc else { return Err(CatalogError::NotAList) };
    Ok(project_rows(rows, cat).into_iter().filter_map(|r| r.as_object().cloned()).collect())
}

/// `metered` | `subscription` | `local` | None(카탈로그가 모른다). 종량 여부를 확인하지 못한 끝점은 None 이다.
pub fn billing_class(entry: &Table) -> Option<&'static str> {
    let cat = entry.get("catalog")?.as_object()?;
    let unverified = cat.get("endpoint_unverified").and_then(Value::as_array);
    if unverified.is_some_and(|u| u.iter().any(|x| matches!(x.as_str(), Some("metered" | "auth_type")))) {
        return None;
    }
    if cat.get("metered") == Some(&Value::Bool(true)) {
        return Some("metered");
    }
    match cat.get("auth_type").and_then(Value::as_str) {
        Some("subscription") => Some("subscription"),
        Some("none") if cat.get("metered") == Some(&Value::Bool(false)) => Some("local"),
        _ => None,
    }
}

fn py_zero(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Number(n)) => n.as_f64() == Some(0.0),
        Some(Value::Bool(b)) => !*b,
        _ => false,
    }
}

/// 이 행의 호출이 토큰마다 돈이 나가는 길인가 — 카탈로그가 확인한 행은 그 답, 모르는 행은 종전 규칙(단가가 0 이 아닌 API 행).
pub fn pays_per_token(entry: &Table) -> bool {
    if let Some(class) = billing_class(entry) {
        return class == "metered";
    }
    if entry.get("interface").and_then(Value::as_str) == Some("api") {
        let free = entry
            .get("pricing")
            .and_then(Value::as_object)
            .is_some_and(|p| py_zero(p.get("input_per_mtok")) && py_zero(p.get("output_per_mtok")));
        return !free;
    }
    false
}

fn roster_id_ok(id: &str) -> bool {
    let b = id.as_bytes();
    !b.is_empty()
        && b.len() <= 32
        && b[0].is_ascii_lowercase()
        && b[1..].iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_' || *c == b'-')
}

fn json_files(dir: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(dir) else { return Vec::new() };
    let mut out: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x.eq_ignore_ascii_case("json")) && p.is_file())
        .collect();
    if cfg!(windows) {
        out.sort_by_key(|p| p.to_string_lossy().to_lowercase());
    } else {
        out.sort();
    }
    out
}

fn read_object(path: &Path) -> Option<Table> {
    serde_json::from_slice::<Value>(&fs::read(path).ok()?).ok()?.as_object().cloned()
}

/// `roster.list_agents` — 로스터 전량(깨진 편은 건너뛴다) 뒤에 계정 manifest(`config/agent-accounts`) 가운데 로스터에 없는 것.
pub fn list_agents(root: &Path) -> Vec<Table> {
    let mut out: Vec<Table> = json_files(&root.join("registry").join("roster"))
        .iter()
        .filter_map(|p| read_object(p))
        .filter(|doc| doc.get("id").and_then(Value::as_str).is_some_and(|id| !id.is_empty()))
        .collect();
    let ids: HashSet<String> = out.iter().filter_map(|d| d.get("id").and_then(Value::as_str).map(str::to_owned)).collect();
    for path in json_files(&root.join("config").join("agent-accounts")) {
        let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else { continue };
        if !roster_id_ok(stem) || ids.contains(stem) {
            continue;
        }
        let Some(doc) = read_object(&path) else { continue };
        if doc.get("id").and_then(Value::as_str) == Some(stem) && doc.get("account").is_some_and(Value::is_object) {
            out.push(doc);
        }
    }
    out
}

/// 하네스 카탈로그(`registry/harnesses.json`)의 행 — 없거나 깨졌으면 빈 표.
pub fn harness_rows(root: &Path) -> Vec<Table> {
    let doc = read_object(&root.join("registry").join("harnesses.json"));
    doc.and_then(|d| d.get("harnesses").and_then(Value::as_array).cloned())
        .unwrap_or_default()
        .into_iter()
        .filter_map(|r| r.as_object().cloned())
        .filter(|r| truthy(r.get("id")))
        .collect()
}

fn commands_of(row: &Table) -> Vec<String> {
    let mut seen: Vec<String> = Vec::new();
    let aliases = row.get("detect_aliases").and_then(Value::as_array).cloned().unwrap_or_default();
    let candidates = [row.get("command_override").cloned(), row.get("detect").cloned()].into_iter().flatten().chain(aliases);
    for c in candidates {
        let text = c.as_str().map(str::trim).unwrap_or("");
        if !text.is_empty() && !seen.iter().any(|s| s == text) {
            seen.push(text.to_owned());
        }
    }
    seen
}

/// `_launch_only` — `surface: pty` 이고 하네스 카탈로그에 띄울 argv 가 있는 행이 있다(D110).
fn launch_only(doc: &Table, engine: &Table, harnesses: &[Table], agents: &[Table]) -> bool {
    if doc.get("surface").and_then(Value::as_str) != Some("pty") {
        return false;
    }
    let id = doc.get("id").and_then(Value::as_str);
    let mut command = engine.get("command").and_then(Value::as_str).unwrap_or("").trim().to_owned();
    if let Some(id) = id.filter(|i| !i.is_empty()) {
        if let Some(row) = harnesses.iter().find(|r| r.get("id").and_then(Value::as_str) == Some(id)) {
            return truthy(row.get("launch"));
        }
        let roster = agents.iter().find(|a| a.get("id").and_then(Value::as_str) == Some(id));
        let wsl = roster.and_then(|a| a.get("engine")).and_then(Value::as_object);
        if let Some(e) = wsl.filter(|e| truthy(e.get("wsl_distro"))) {
            command = e.get("command").and_then(Value::as_str).unwrap_or("").to_owned();
        }
    }
    if command.is_empty() {
        return false;
    }
    harnesses.iter().find(|r| commands_of(r).contains(&command)).is_some_and(|r| truthy(r.get("launch")))
}

/// `roster.virtual_model_entry` — 모델 행이 없는 CLI 에이전트의 가상 항목(종량 표지가 없는 CLI 행).
pub fn virtual_model_entry(doc: &Table, harnesses: &[Table], agents: &[Table]) -> Option<Table> {
    if doc.get("runtime").and_then(Value::as_str) != Some("cli") {
        return None;
    }
    let engine = doc.get("engine").and_then(Value::as_object).cloned().unwrap_or_default();
    if truthy(engine.get("model_id")) {
        return None;
    }
    let aid = doc.get("id").map(super::pyval::py_str).filter(|_| truthy(doc.get("id"))).unwrap_or_default();
    let aid = aid.trim().to_owned();
    let command = engine.get("command").filter(|c| truthy(Some(c))).map(super::pyval::py_str).unwrap_or_default();
    let command = command.trim().to_owned();
    let args = engine.get("args").and_then(Value::as_array);
    let has_args = args.is_some_and(|a| !a.is_empty());
    let transport = doc.get("transport");
    let declared = transport.and_then(Value::as_str) == Some("headless") && has_args;
    let legacy = matches!(transport, None | Some(Value::Null))
        && doc.get("surface").and_then(Value::as_str) != Some("pty")
        && has_args
        && (args.is_some_and(|a| a.iter().any(|x| super::pyval::py_str(x).contains("{prompt}"))) || truthy(engine.get("stdin")));
    let headless = declared || legacy;
    if aid.is_empty() || command.is_empty() || !(launch_only(doc, &engine, harnesses, agents) || headless) {
        return None;
    }
    let mut row = Table::new();
    row.insert("id".into(), Value::String(aid));
    row.insert("provider".into(), Value::String("external".into()));
    row.insert("interface".into(), Value::String("cli".into()));
    row.insert("adapter".into(), Value::String("external".into()));
    row.insert("cli_model".into(), Value::String("agent-default".into()));
    row.insert("submodels".into(), Value::Array(vec![Value::String("agent-default".into())]));
    row.insert("pricing".into(), Value::Null);
    row.insert("source".into(), Value::String("roster".into()));
    row.insert("virtual".into(), Value::Bool(true));
    Some(row)
}

/// `usage_ledger._owners` — 모델 → 그 모델을 쓰는 에이전트 id 목록(로스터 순서).
pub fn owners(agents: &[Table]) -> HashMap<String, Vec<String>> {
    let mut out: HashMap<String, Vec<String>> = HashMap::new();
    for agent in agents {
        // 호출의 `model` 은 늘 글이라 글이 아닌 `model_id` 는 어떤 호출과도 맞지 않는다 — 열쇠로 두지 않는다
        let model = agent.get("engine").and_then(Value::as_object).and_then(|e| e.get("model_id")).and_then(Value::as_str);
        let (Some(model), Some(id)) = (model.filter(|m| !m.is_empty()), agent.get("id").and_then(Value::as_str)) else {
            continue;
        };
        out.entry(model.to_owned()).or_default().push(id.to_owned());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_real_catalog_prices_every_metered_combo_it_lists() {
        // 모델 이름을 박지 않는다(D487) — 레포의 카탈로그에서 단가가 있는 종량 조합을 골라 투영이 그 단가를 싣는지 잰다.
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
        let cat = Catalog::load(&repo.join("registry/model-catalog.json"));
        assert!(!cat.is_empty(), "the repository catalog loads");
        let rows = read_model_rows(&repo.join("registry"), &cat).unwrap();
        assert!(!rows.is_empty());
        let raw: Value = serde_json::from_slice(&fs::read(repo.join("registry/model-catalog.json")).unwrap()).unwrap();
        let mut checked = 0;
        for row in &rows {
            let Some(pricing) = row.get("pricing").and_then(Value::as_object) else { continue };
            if pricing.get("catalog") != Some(&Value::Bool(true)) {
                continue;
            }
            let (Some(model), Some(c)) = (default_model(row), row.get("catalog")) else { continue };
            let combo =
                raw["combos"].as_array().unwrap().iter().find(|x| {
                    x["harness"] == c["harness"] && x["endpoint"] == c["endpoint"] && x["model"] == model && x["price"].is_object()
                });
            let Some(combo) = combo.filter(|x| x["price"]["input"].is_number()) else { continue };
            assert_eq!(pricing.get("input_per_mtok"), Some(&combo["price"]["input"]), "{}", row["id"]);
            assert_eq!(pricing.get("output_per_mtok"), Some(&combo["price"]["output"]), "{}", row["id"]);
            checked += 1;
        }
        assert!(checked > 0, "at least one row carries its default model's catalog price");
        let subs = rows.iter().filter(|r| billing_class(r) == Some("subscription")).count();
        let metered = rows.iter().filter(|r| billing_class(r) == Some("metered")).count();
        assert!(subs > 0 && metered > 0, "subscription and metered rows are both classified");
    }

    #[test]
    fn billing_follows_the_catalog_and_falls_back_for_unknown_rows() {
        let row = |v: Value| v.as_object().unwrap().clone();
        assert_eq!(billing_class(&row(json!({"catalog": {"metered": true}}))), Some("metered"));
        assert_eq!(billing_class(&row(json!({"catalog": {"metered": true, "endpoint_unverified": ["metered"]}}))), None);
        assert_eq!(billing_class(&row(json!({"catalog": {"auth_type": "none", "metered": false}}))), Some("local"));
        assert!(pays_per_token(&row(json!({"interface": "api", "pricing": {"input_per_mtok": 1, "output_per_mtok": 0}}))));
        assert!(!pays_per_token(&row(json!({"interface": "api", "pricing": {"input_per_mtok": 0, "output_per_mtok": 0.0}}))));
        assert!(!pays_per_token(&row(json!({"interface": "cli"}))));
    }
}
