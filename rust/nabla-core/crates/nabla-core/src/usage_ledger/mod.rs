//! `GET /api/usage/api-cost` 의 네이티브 판(D488 · D671) — run 기록을 병렬로 읽고 호출마다 모델 카탈로그 단가로 UTC 비용을 다시 센다.
//!
//! 읽기 전용이다. `runs/` · 레지스트리 · 설정을 고치지 않는다(불변식 5). 인덱스 DB 모드(`db.ledger_calls`)와 사용자 끝점
//! (`config/model-endpoints.json`)의 단가는 옮기지 않았다 — 이 판은 언제나 run 파일을 내장 카탈로그로 읽고 답의 `source` 는 `files` 다(파이썬
//! 판이 DB 가 없을 때 쓰는 길과 같다). 그 둘이 켜진 설치에서는 데몬이 이 길을 파이썬 백엔드로 넘긴다(`nablad` 의 `usage_delegation`).

pub mod catalog;
pub mod pricing;
pub mod pyval;
pub mod scan;
pub mod summary;

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use chrono::{NaiveDate, SecondsFormat, Utc};
use serde_json::{Value, json};

pub use pyval::LocalZone;
pub use scan::{RunScanner, ScanReport};
pub use summary::PeriodError;

/// 읽는 자리 — 데이터 뿌리(`NABLA_ROOT`: `registry/` · `runs/` · `config/`)와 앱의 내장 카탈로그(설치본에서는 앱 폴더에 있다).
#[derive(Debug, Clone)]
pub struct UsageSources {
    pub root: PathBuf,
    pub catalog: PathBuf,
    /// 미리보기가 다른 저장소의 기록을 함께 읽는 자리(`NABLA_USAGE_HISTORY_ROOT` 의 `runs`) — 같은 run 은 앞 뿌리가 이긴다.
    pub extra_runs: Vec<PathBuf>,
}

impl UsageSources {
    pub fn at_root(root: impl Into<PathBuf>) -> Self {
        let root = root.into();
        UsageSources { catalog: root.join("registry").join("model-catalog.json"), root, extra_runs: Vec::new() }
    }

    /// 미리보기의 기록 뿌리(`NABLA_USAGE_HISTORY_ROOT`)를 더한다 — `usage_ledger._run_files` 처럼 `~` 를 펴고 풀어 `runs` 를 붙이고, 데이터 뿌리의
    /// `runs` 와 같은 자리면 더하지 않는다. 같은 run 은 데이터 뿌리 쪽이 이긴다(앞 뿌리가 이긴다).
    pub fn add_history_root(&mut self, history_root: &Path) {
        let resolve = |p: &Path| crate::safepath::resolve_lenient(p).unwrap_or_else(|_| p.to_path_buf());
        let history = resolve(&expand_user(history_root)).join("runs");
        if history != resolve(&self.root.join("runs")) && !self.extra_runs.contains(&history) {
            self.extra_runs.push(history);
        }
    }

    fn run_roots(&self) -> Vec<PathBuf> {
        let mut roots = vec![self.root.join("runs")];
        roots.extend(self.extra_runs.iter().cloned());
        roots
    }
}

/// 파이썬 `Path.expanduser` — 맨 앞의 `~` 만 홈 폴더로 편다(`~user` 꼴은 그대로 둔다).
fn expand_user(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    let rest = match text.strip_prefix('~') {
        Some(rest) if rest.is_empty() || rest.starts_with(['/', '\\']) => rest.trim_start_matches(['/', '\\']).to_owned(),
        _ => return path.to_path_buf(),
    };
    let home = std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from);
    match home {
        Some(home) if rest.is_empty() => home,
        Some(home) => home.join(rest),
        None => path.to_path_buf(),
    }
}

#[derive(Debug, thiserror::Error)]
pub enum UsageError {
    #[error(transparent)]
    Period(#[from] PeriodError),
    #[error(transparent)]
    Registry(#[from] catalog::CatalogError),
}

/// 기간 요청 — `period` 이름(`today` · `7d` · `30d` · `all`) 또는 직접 준 날짜 범위.
#[derive(Debug, Clone, Default)]
pub struct PeriodQuery {
    pub period: Option<String>,
    pub start: Option<String>,
    pub end: Option<String>,
}

/// 캐시를 든 비용 조회기. 데몬은 하나를 두고 요청마다 `snapshot` 을 부른다.
pub struct UsageLedger {
    sources: UsageSources,
    scanner: RunScanner,
}

impl UsageLedger {
    pub fn new(sources: UsageSources) -> Self {
        UsageLedger { sources, scanner: RunScanner::new() }
    }

    pub fn sources(&self) -> &UsageSources {
        &self.sources
    }

    /// `usage_api_cost.snapshot` 의 몸. `today` 는 시험이 날짜를 못 박는 자리다(없으면 그 시간대의 오늘).
    pub fn snapshot(&self, query: &PeriodQuery, zone: LocalZone, today: Option<NaiveDate>) -> Result<Value, UsageError> {
        let period = query.period.as_deref().unwrap_or("7d");
        let window = summary::resolve_period(period, query.start.as_deref(), query.end.as_deref(), today.unwrap_or_else(|| zone.today()))?;
        let agents = catalog::list_agents(&self.sources.root);
        let mut names: HashMap<String, Value> = HashMap::new();
        for agent in &agents {
            if let Some(id) = agent.get("id").and_then(Value::as_str).filter(|i| !i.is_empty()) {
                let name = agent.get("name").filter(|n| pyval::truthy(Some(n))).cloned().unwrap_or_else(|| json!(id));
                names.insert(id.to_owned(), name);
            }
        }
        names.entry("del".into()).or_insert_with(|| json!("Del"));
        let cat = catalog::Catalog::load(&self.sources.catalog);
        let mut models: HashMap<String, pricing::Table> = HashMap::new();
        for row in catalog::read_model_rows(&self.sources.root.join("registry"), &cat)? {
            if let Some(id) = row.get("id").and_then(Value::as_str).map(str::to_owned) {
                models.insert(id, row);
            }
        }
        let harnesses = catalog::harness_rows(&self.sources.root);
        for doc in &agents {
            if let Some(virtual_row) = catalog::virtual_model_entry(doc, &harnesses, &agents) {
                let id = virtual_row["id"].as_str().unwrap_or_default().to_owned();
                models.entry(id).or_insert(virtual_row);
            }
        }
        let report = self.scanner.scan(&self.sources.run_roots());
        let calls = summary::calls_in(&report.records, window["start"].as_str(), window["end"].as_str());
        let out = summary::summarize(&calls, &models, &catalog::owners(&agents), &names, zone);
        let mut body = json!({
            "as_of": Utc::now().to_rfc3339_opts(SecondsFormat::Secs, true),
            "source": "files",
            "period": window,
            "basis": {"price": "model_catalog", "time": "run_finished", "cache_write": "counted_as_input"},
        });
        if let (Value::Object(body), Value::Object(out)) = (&mut body, out) {
            body.extend(out);
        }
        Ok(body)
    }

    /// 마지막 판독의 캐시 효과를 보려는 자리 — 벤치마크와 시험이 쓴다.
    pub fn scan(&self) -> ScanReport {
        self.scanner.scan(&self.sources.run_roots())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_history_root_adds_its_runs_unless_it_is_the_data_root() {
        let data = tempfile::tempdir().unwrap();
        let history = tempfile::tempdir().unwrap();
        let mut sources = UsageSources::at_root(data.path());
        sources.add_history_root(data.path());
        assert!(sources.extra_runs.is_empty(), "the data root's own runs are not read twice");
        sources.add_history_root(history.path());
        sources.add_history_root(history.path());
        let want = crate::safepath::resolve_lenient(history.path()).unwrap().join("runs");
        assert_eq!(sources.extra_runs, [want]);
        assert_eq!(sources.run_roots()[0], data.path().join("runs"), "the data root comes first and wins for the same run");
    }

    #[test]
    fn a_leading_tilde_is_the_home_folder() {
        let home = std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from).unwrap();
        assert_eq!(expand_user(Path::new("~")), home);
        assert_eq!(expand_user(Path::new("~/nabla")), home.join("nabla"));
        assert_eq!(expand_user(Path::new("~other/x")), PathBuf::from("~other/x"));
        assert_eq!(expand_user(Path::new("plain")), PathBuf::from("plain"));
    }
}
