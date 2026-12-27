//! 파이썬 정본(`usage_api_cost.snapshot` · `storage.read_model_rows`)이 지은 골든과 Rust 판의 답이 같은가.
//! 골든은 `tests/parity/generate.py` 가 짓는다 — 얼려 둔 레지스트리 사본과 그 카탈로그에서 고른 모델의 run 기록이다.

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{FixedOffset, NaiveDate};
use nabla_core::usage_ledger::{LocalZone, PeriodQuery, UsageLedger, UsageSources, catalog};
use serde_json::Value;

fn parity_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests").join("parity")
}

fn read(path: &Path) -> Value {
    serde_json::from_slice(&fs::read(path).unwrap()).unwrap()
}

fn utc() -> LocalZone {
    LocalZone::Fixed(FixedOffset::east_opt(0).unwrap())
}

/// 다른 곳을 짚으며 같은지 잰다 — 다르면 첫 갈림길의 경로를 말한다.
fn diff(path: &str, want: &Value, got: &Value) -> Option<String> {
    match (want, got) {
        (Value::Object(a), Value::Object(b)) => {
            let keys_a: Vec<&String> = a.keys().collect();
            let keys_b: Vec<&String> = b.keys().collect();
            if keys_a != keys_b {
                return Some(format!("{path}: keys {keys_a:?} != {keys_b:?}"));
            }
            a.iter().find_map(|(k, v)| diff(&format!("{path}.{k}"), v, &b[k]))
        }
        (Value::Array(a), Value::Array(b)) => {
            if a.len() != b.len() {
                return Some(format!("{path}: length {} != {}", a.len(), b.len()));
            }
            a.iter().zip(b).enumerate().find_map(|(i, (x, y))| diff(&format!("{path}[{i}]"), x, y))
        }
        (Value::Number(a), Value::Number(b)) => {
            (a.as_f64() != b.as_f64() || a.is_f64() != b.is_f64()).then(|| format!("{path}: {a} != {b}"))
        }
        _ => (want != got).then(|| format!("{path}: {want} != {got}")),
    }
}

#[test]
fn snapshots_match_the_python_usage_api_cost() {
    let dir = parity_dir();
    let expected = read(&dir.join("expected_usage.json"));
    let ledger = UsageLedger::new(UsageSources::at_root(dir.join("usage")));
    let today = NaiveDate::from_ymd_opt(2026, 11, 27);
    for (name, case) in expected.as_object().unwrap() {
        let q = &case["query"];
        let query = PeriodQuery {
            period: q["period"].as_str().map(str::to_owned),
            start: q["start"].as_str().map(str::to_owned),
            end: q["end"].as_str().map(str::to_owned),
        };
        let mut got = ledger.snapshot(&query, utc(), today).unwrap();
        got.as_object_mut().unwrap().shift_remove("as_of");
        if let Some(where_) = diff(name, &case["snapshot"], &got) {
            panic!("{where_}\nfull answer: {}", serde_json::to_string_pretty(&got).unwrap());
        }
    }
}

#[test]
fn the_projection_matches_storage_read_model_rows() {
    let dir = parity_dir();
    let root = dir.join("usage");
    let expected = read(&dir.join("expected_models.json"));
    let cat = catalog::Catalog::load(&root.join("registry").join("model-catalog.json"));
    let rows = catalog::read_model_rows(&root.join("registry"), &cat).unwrap();
    let by_id: HashMap<&str, &serde_json::Map<String, Value>> =
        rows.iter().filter_map(|r| r.get("id").and_then(Value::as_str).map(|id| (id, r))).collect();
    assert_eq!(rows.len(), expected.as_array().unwrap().len(), "the same rows survive projection");
    for want in expected.as_array().unwrap() {
        let id = want["id"].as_str().unwrap();
        let row = by_id.get(id).unwrap_or_else(|| panic!("row {id} is missing"));
        let cat_view = row.get("catalog").and_then(Value::as_object).map(
            |c| serde_json::json!({"metered": c["metered"], "auth_type": c["auth_type"], "endpoint_unverified": c["endpoint_unverified"]}),
        );
        let got = serde_json::json!({
            "id": id,
            "submodels": row.get("submodels").cloned().unwrap_or(Value::Null),
            "pricing": row.get("pricing").cloned().unwrap_or(Value::Null),
            "billing_class": catalog::billing_class(row),
            "pays_per_token": catalog::pays_per_token(row),
            "catalog": cat_view,
        });
        if let Some(where_) = diff(id, want, &got) {
            panic!("{where_}");
        }
    }
}

#[test]
fn a_second_snapshot_reads_from_the_cache() {
    let ledger = UsageLedger::new(UsageSources::at_root(parity_dir().join("usage")));
    let first = ledger.scan();
    let second = ledger.scan();
    assert!(first.parsed > 0);
    assert_eq!(second.parsed, 0, "unchanged run.json files are not parsed again");
    assert_eq!(first.records.len(), second.records.len());
}
