//! `runs/<날짜>/run_<id>/run.json` 을 병렬로 읽어 계량에 쓰는 압축 기록으로 만든다 — `usage_ledger.record` · `_compress` · `_run_files` 와
//! 같은 규칙이고, 파일이 안 바뀌었으면(mtime · 크기) 캐시를 쓴다.
//!
//! **runs/ 는 읽기만 한다(불변식 5).** 파일을 열어 읽는 것 말고 아무것도 하지 않는다 — 고치지도 옮기지도 정렬하지도 않는다. 키 분포가 시대마다
//! 달라서 칸마다 꼴을 재고(`.get` 폴백), 프롬프트 · 답 같은 큰 글은 바이트 수만 잰다(값을 붙들지 않는다).

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::UNIX_EPOCH;

use rayon::prelude::*;
use serde::Deserialize;
use serde::de::{self, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor};
use serde_json::Value;

use super::pyval::{number, py_str, truthy};

/// run 하나의 압축 기록 — API 로 내보내도 되는 계량 칸만(프롬프트 · 답 · 자격 없음).
#[derive(Debug, Clone, Default)]
pub struct RunRecord {
    pub date: String,
    pub ts: String,
    pub mock: bool,
    pub platform_agent: Option<Value>,
    pub entries: Vec<RecordEntry>,
}

/// 호출 한 건의 계량 칸(`agent_id` · `model` · `submodel` · `tokens` · `tokens_estimated`)과 추정 표지.
#[derive(Debug, Clone, Default)]
pub struct RecordEntry {
    pub agent_id: Option<Value>,
    pub model: Option<Value>,
    pub submodel: Option<Value>,
    pub tokens: Option<Value>,
    pub tokens_estimated: Option<Value>,
    pub token_source: Option<&'static str>,
}

const VISIBLE_TEXT_ESTIMATE: &str = "visible_text_estimate";

/// 글이면 그 UTF-8 바이트 수, 글이 아니면 None — 큰 글을 붙들지 않고 길이만 잰다.
#[derive(Debug, Default)]
struct StrLen(Option<usize>);

impl<'de> Deserialize<'de> for StrLen {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = StrLen;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("any value")
            }
            fn visit_str<E: de::Error>(self, v: &str) -> Result<StrLen, E> {
                Ok(StrLen(Some(v.len())))
            }
            fn visit_bool<E: de::Error>(self, _: bool) -> Result<StrLen, E> {
                Ok(StrLen(None))
            }
            fn visit_i64<E: de::Error>(self, _: i64) -> Result<StrLen, E> {
                Ok(StrLen(None))
            }
            fn visit_u64<E: de::Error>(self, _: u64) -> Result<StrLen, E> {
                Ok(StrLen(None))
            }
            fn visit_f64<E: de::Error>(self, _: f64) -> Result<StrLen, E> {
                Ok(StrLen(None))
            }
            fn visit_unit<E: de::Error>(self) -> Result<StrLen, E> {
                Ok(StrLen(None))
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<StrLen, A::Error> {
                while seq.next_element::<IgnoredAny>()?.is_some() {}
                Ok(StrLen(None))
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<StrLen, A::Error> {
                while map.next_entry::<IgnoredAny, IgnoredAny>()?.is_some() {}
                Ok(StrLen(None))
            }
        }
        d.deserialize_any(V)
    }
}

/// 원장 한 줄 가운데 계량이 읽는 칸 — 나머지 칸은 읽지 않고 건너뛴다.
#[derive(Debug, Default, Deserialize)]
struct Row {
    #[serde(default)]
    agent_id: Option<Value>,
    #[serde(default)]
    model: Option<Value>,
    #[serde(default)]
    submodel: Option<Value>,
    #[serde(default)]
    tokens: Option<Value>,
    #[serde(default)]
    tokens_estimated: Option<Value>,
    #[serde(default)]
    visible_text_tokens: Option<Value>,
    #[serde(default)]
    prompt_composed: Option<StrLen>,
    #[serde(default)]
    output_raw: Option<StrLen>,
}

/// 원장 칸(`call_executions` · `node_executions`)의 꼴 — 파이썬이 그 값을 순회할 때의 뜻으로 가른다.
#[derive(Debug, Default)]
enum Rows {
    /// 목록 — 객체인 줄만 원장 줄이다.
    List(Vec<Option<Row>>),
    /// 거짓 값(`null` · `false` · `0` · `""` · `{}`).
    #[default]
    Falsy,
    /// 참인 글 · 객체 — 순회하면 글자 · 키라 원장 줄이 없다.
    IterableWithoutEntries,
    /// 참인 수 · `true` — 파이썬은 순회하다 `TypeError` 로 그 run 을 통째로 건너뛴다.
    NotIterable,
}

struct MaybeRow(Option<Row>);

impl<'de> Deserialize<'de> for MaybeRow {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = MaybeRow;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("any value")
            }
            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<MaybeRow, A::Error> {
                Row::deserialize(de::value::MapAccessDeserializer::new(map)).map(|r| MaybeRow(Some(r)))
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<MaybeRow, A::Error> {
                while seq.next_element::<IgnoredAny>()?.is_some() {}
                Ok(MaybeRow(None))
            }
            fn visit_str<E: de::Error>(self, _: &str) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
            fn visit_bool<E: de::Error>(self, _: bool) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
            fn visit_i64<E: de::Error>(self, _: i64) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
            fn visit_u64<E: de::Error>(self, _: u64) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
            fn visit_f64<E: de::Error>(self, _: f64) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
            fn visit_unit<E: de::Error>(self) -> Result<MaybeRow, E> {
                Ok(MaybeRow(None))
            }
        }
        d.deserialize_any(V)
    }
}

impl<'de> Deserialize<'de> for Rows {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = Rows;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("any value")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rows, A::Error> {
                let mut rows = Vec::new();
                while let Some(MaybeRow(row)) = seq.next_element()? {
                    rows.push(row);
                }
                Ok(Rows::List(rows))
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Rows, A::Error> {
                let mut any = false;
                while map.next_entry::<IgnoredAny, IgnoredAny>()?.is_some() {
                    any = true;
                }
                Ok(if any { Rows::IterableWithoutEntries } else { Rows::Falsy })
            }
            fn visit_str<E: de::Error>(self, v: &str) -> Result<Rows, E> {
                Ok(if v.is_empty() { Rows::Falsy } else { Rows::IterableWithoutEntries })
            }
            fn visit_bool<E: de::Error>(self, v: bool) -> Result<Rows, E> {
                Ok(if v { Rows::NotIterable } else { Rows::Falsy })
            }
            fn visit_i64<E: de::Error>(self, v: i64) -> Result<Rows, E> {
                Ok(if v == 0 { Rows::Falsy } else { Rows::NotIterable })
            }
            fn visit_u64<E: de::Error>(self, v: u64) -> Result<Rows, E> {
                Ok(if v == 0 { Rows::Falsy } else { Rows::NotIterable })
            }
            fn visit_f64<E: de::Error>(self, v: f64) -> Result<Rows, E> {
                Ok(if v == 0.0 { Rows::Falsy } else { Rows::NotIterable })
            }
            fn visit_unit<E: de::Error>(self) -> Result<Rows, E> {
                Ok(Rows::Falsy)
            }
        }
        d.deserialize_any(V)
    }
}

#[derive(Debug, Default, Deserialize)]
struct RunDoc {
    #[serde(default)]
    timestamp: Option<Value>,
    #[serde(default)]
    mock_run: Option<Value>,
    #[serde(default)]
    platform_agent: Option<Value>,
    #[serde(default)]
    call_executions: Option<Rows>,
    #[serde(default)]
    node_executions: Option<Rows>,
}

/// 파이썬의 `json.loads` 는 `NaN` · `Infinity` · `-Infinity` 를 받는다. 계량은 그 값을 모두 "수가 아님"(`number()` 의 None)으로 읽으므로
/// 글 밖의 그 낱말을 `null` 로 바꿔 다시 읽으면 같은 뜻이다.
fn without_nonfinite(raw: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(raw.len() + 16);
    let (mut i, mut in_str, mut changed) = (0, false, false);
    while i < raw.len() {
        let b = raw[i];
        if in_str {
            out.push(b);
            if b == b'\\' && i + 1 < raw.len() {
                out.push(raw[i + 1]);
                i += 2;
                continue;
            }
            in_str = b != b'"';
            i += 1;
            continue;
        }
        let rest = &raw[i..];
        let word = [&b"-Infinity"[..], b"Infinity", b"NaN"].into_iter().find(|w| rest.starts_with(w));
        if let Some(word) = word {
            out.extend_from_slice(b"null");
            i += word.len();
            changed = true;
            continue;
        }
        in_str = b == b'"';
        out.push(b);
        i += 1;
    }
    changed.then_some(out)
}

fn parse_doc(raw: &[u8]) -> Option<RunDoc> {
    match serde_json::from_slice::<RunDoc>(raw) {
        Ok(doc) => Some(doc),
        Err(_) => serde_json::from_slice::<RunDoc>(&without_nonfinite(raw)?).ok(),
    }
}

fn ceil_quarter(bytes: usize) -> u64 {
    (bytes as u64).div_ceil(4)
}

/// `usage_ledger._compress` — 사람이 쓴 줄(`model: human`)은 빼고, 토큰을 못 받은 줄은 표시 글로 추정한다.
fn compress(doc: RunDoc) -> Option<RunRecord> {
    let rows = match doc.call_executions {
        Some(Rows::List(rows)) => rows,
        _ => match doc.node_executions.unwrap_or_default() {
            Rows::List(rows) => rows,
            Rows::Falsy | Rows::IterableWithoutEntries => Vec::new(),
            Rows::NotIterable => return None,
        },
    };
    let mut entries = Vec::new();
    for row in rows.into_iter().flatten() {
        if row.model.as_ref().and_then(Value::as_str) == Some("human") {
            continue;
        }
        let mut entry = RecordEntry {
            agent_id: row.agent_id,
            model: row.model,
            submodel: row.submodel,
            tokens: row.tokens,
            tokens_estimated: row.tokens_estimated,
            token_source: None,
        };
        let tokens = entry.tokens.as_ref().and_then(Value::as_object);
        let measured = tokens.is_some_and(|t| ["input", "output", "total"].iter().any(|k| number(t.get(*k)).is_some()));
        if !measured {
            let visible = row.visible_text_tokens.as_ref().and_then(Value::as_object);
            let prompt = row.prompt_composed.and_then(|s| s.0).filter(|n| *n > 0);
            let answer = row.output_raw.and_then(|s| s.0).filter(|n| *n > 0);
            if let Some(visible) = visible.filter(|v| number(v.get("total")).is_some()) {
                entry.tokens = Some(Value::Object(visible.clone()));
                entry.tokens_estimated = Some(Value::Bool(true));
                entry.token_source = Some(VISIBLE_TEXT_ESTIMATE);
            } else if let (Some(p), Some(a)) = (prompt, answer) {
                let (inp, out) = (ceil_quarter(p), ceil_quarter(a));
                entry.tokens = Some(serde_json::json!({"input": inp, "output": out, "total": inp + out}));
                entry.tokens_estimated = Some(Value::Bool(true));
                entry.token_source = Some(VISIBLE_TEXT_ESTIMATE);
            }
        }
        entries.push(entry);
    }
    let ts = if truthy(doc.timestamp.as_ref()) { py_str(doc.timestamp.as_ref().unwrap_or(&Value::Null)) } else { String::new() };
    Some(RunRecord {
        date: ts.chars().take(10).collect(),
        ts,
        mock: truthy(doc.mock_run.as_ref()),
        platform_agent: doc.platform_agent,
        entries,
    })
}

/// run.json 한 편의 압축 기록 — 못 읽으면 None.
pub fn read_record(path: &Path) -> Option<RunRecord> {
    let raw = fs::read(path).ok()?;
    compress(parse_doc(&raw)?)
}

/// 폴더 안의 하위 폴더 — 목록이 이미 준 종류(Windows 의 FindNextFile · POSIX 의 d_type)를 쓰고, 링크일 때만 대상을 따라 잰다
/// (파이썬 `os.scandir` 의 `entry.is_dir()` 와 같다). 항목마다 따로 묻지 않아 큰 `runs/` 에서 시스템 호출이 절반 아래로 준다.
fn subdirs(path: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(path) else { return Vec::new() };
    entries
        .filter_map(Result::ok)
        .filter(|e| match e.file_type() {
            Ok(t) if t.is_symlink() => e.path().is_dir(),
            Ok(t) => t.is_dir(),
            Err(_) => false,
        })
        .map(|e| e.path())
        .collect()
}

type Stamp = Option<(u128, u64)>;

fn stamp_of(meta: &fs::Metadata) -> (u128, u64) {
    let mtime = meta.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_nanos()).unwrap_or(0);
    (mtime, meta.len())
}

/// `storage.iter_run_json` — `runs/<날짜>/run_<id>/run.json` 과 그 mtime · 크기(있는지 재는 호출 하나로 함께 읽는다). 날짜 폴더는 나눠 훑고
/// 순서는 목록 순서 그대로 모은다. 이름 비교는 Windows 에서만 대소문자를 가리지 않는다.
fn iter_run_json(runs: &Path) -> Vec<(PathBuf, Stamp)> {
    let days = subdirs(runs);
    let per_day: Vec<Vec<(PathBuf, Stamp)>> = days
        .par_iter()
        .map(|day| {
            let mut found = Vec::new();
            for row in subdirs(day) {
                let name = row.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
                let folded = if cfg!(windows) { name.to_lowercase() } else { name };
                if folded.starts_with("run_") {
                    let path = row.join("run.json");
                    if let Ok(meta) = fs::metadata(&path) {
                        found.push((path, Some(stamp_of(&meta))));
                    }
                }
            }
            found
        })
        .collect();
    per_day.into_iter().flatten().collect()
}

/// `storage._run_id_of` — 폴더 이름이 run 의 유일한 신원이다(접두사 비교는 대소문자를 가린다).
fn run_id_of(path: &Path) -> String {
    let name = path.parent().and_then(|p| p.file_name()).map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    name.strip_prefix("run_").map(str::to_owned).unwrap_or_default()
}

/// `usage_ledger._run_files` — 뿌리를 차례로, 같은 run 은 앞 뿌리가 이긴다.
fn run_entries(roots: &[PathBuf]) -> Vec<(PathBuf, Stamp)> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for root in roots {
        for (path, stamp) in iter_run_json(root) {
            if seen.insert(run_id_of(&path)) {
                out.push((path, stamp));
            }
        }
    }
    out
}

pub fn run_files(roots: &[PathBuf]) -> Vec<PathBuf> {
    run_entries(roots).into_iter().map(|(p, _)| p).collect()
}

#[derive(Clone)]
struct Slot {
    mtime_ns: u128,
    size: u64,
    record: Option<Arc<RunRecord>>,
}

/// 읽은 기록과 그 가운데 새로 연 파일 수.
pub struct ScanReport {
    pub records: Vec<Arc<RunRecord>>,
    pub parsed: usize,
    pub cached: usize,
}

/// mtime · 크기 캐시를 든 병렬 판독기. 여러 요청이 함께 써도 된다.
#[derive(Default)]
pub struct RunScanner {
    cache: Mutex<HashMap<PathBuf, Slot>>,
}

impl RunScanner {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn scan(&self, roots: &[PathBuf]) -> ScanReport {
        let (paths, stamps): (Vec<PathBuf>, Vec<Stamp>) = run_entries(roots).into_iter().unzip();
        let mut slots: Vec<Option<Slot>> = vec![None; paths.len()];
        let mut misses: Vec<usize> = Vec::new();
        {
            let cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
            for (i, (path, st)) in paths.iter().zip(&stamps).enumerate() {
                let Some((mtime_ns, size)) = *st else { continue };
                match cache.get(path) {
                    Some(slot) if slot.mtime_ns == mtime_ns && slot.size == size => slots[i] = Some(slot.clone()),
                    _ => misses.push(i),
                }
            }
        }
        let fresh: Vec<(usize, Slot)> = misses
            .par_iter()
            .map(|&i| {
                let (mtime_ns, size) = stamps[i].unwrap_or_default();
                (i, Slot { mtime_ns, size, record: read_record(&paths[i]).map(Arc::new) })
            })
            .collect();
        let parsed = fresh.len();
        {
            let mut cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
            for (i, slot) in &fresh {
                cache.insert(paths[*i].clone(), slot.clone());
            }
            let live: HashSet<&PathBuf> = paths.iter().collect();
            cache.retain(|k, _| live.contains(k));
        }
        for (i, slot) in fresh {
            slots[i] = Some(slot);
        }
        let records: Vec<Arc<RunRecord>> = slots.into_iter().flatten().filter_map(|s| s.record).collect();
        let cached = records.len().saturating_sub(parsed);
        ScanReport { records, parsed, cached }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn write_run(root: &Path, day: &str, id: &str, doc: &Value) -> PathBuf {
        let dir = root.join(day).join(format!("run_{id}"));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("run.json");
        fs::write(&path, serde_json::to_vec(doc).unwrap()).unwrap();
        path
    }

    #[test]
    fn records_read_old_and_new_ledgers_without_touching_the_file() {
        let runs = tempfile::tempdir().unwrap();
        let doc = json!({"timestamp": "2026-11-20T09:30:00", "platform_agent": "nabla", "call_executions": [
            {"agent_id": "a", "model": "m", "tokens": {"input": 10, "output": 5}, "prompt_composed": "x".repeat(400)},
            {"model": "human", "tokens": {"input": 99}},
            "not a row",
            {"model": "m", "prompt_composed": "가나다라", "output_raw": "abcde"},
            {"model": "m", "visible_text_tokens": {"input": 3, "output": 4, "total": 7}},
        ], "node_executions": [{"model": "ignored"}]});
        let path = write_run(runs.path(), "2026-11-20", "one", &doc);
        let before = fs::read(&path).unwrap();
        let rec = read_record(&path).unwrap();
        assert_eq!(fs::read(&path).unwrap(), before, "runs/ is read only");
        assert_eq!(rec.date, "2026-11-20");
        assert_eq!(rec.entries.len(), 3);
        assert_eq!(rec.entries[1].tokens, Some(json!({"input": 3, "output": 2, "total": 5})), "ceil(12/4) and ceil(5/4)");
        assert_eq!(rec.entries[1].token_source, Some(VISIBLE_TEXT_ESTIMATE));
        assert_eq!(rec.entries[2].tokens, Some(json!({"input": 3, "output": 4, "total": 7})));
        assert_eq!(rec.entries[0].token_source, None);
    }

    #[test]
    fn node_ledgers_follow_python_iteration_rules() {
        let compressed = |doc: Value| compress(serde_json::from_value::<RunDoc>(doc).unwrap());
        assert_eq!(compressed(json!({"node_executions": [{"model": "m"}]})).unwrap().entries.len(), 1);
        assert_eq!(compressed(json!({"node_executions": "text"})).unwrap().entries.len(), 0);
        assert!(compressed(json!({"node_executions": 3})).is_none(), "iterating a number is a TypeError");
        assert!(compressed(json!({"call_executions": {"a": 1}, "node_executions": true})).is_none());
        assert_eq!(compressed(json!({"timestamp": 20261120})).unwrap().date, "20261120");
    }

    #[test]
    fn nan_and_infinity_literals_read_as_missing_numbers() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("run.json");
        fs::write(&path, br#"{"timestamp": "2026-11-20T01:00:00", "call_executions": [{"model": "NaN", "tokens": {"input": NaN, "output": -Infinity, "total": Infinity}}]}"#).unwrap();
        let rec = read_record(&path).unwrap();
        assert_eq!(rec.entries[0].model, Some(json!("NaN")), "a string that reads NaN stays a string");
        assert_eq!(rec.entries[0].tokens, Some(json!({"input": null, "output": null, "total": null})));
    }

    #[test]
    fn the_cache_reuses_unchanged_files_and_rereads_changed_ones() {
        let runs = tempfile::tempdir().unwrap();
        let doc =
            |n: u64| json!({"timestamp": "2026-11-20T01:00:00", "call_executions": [{"model": "m", "tokens": {"input": n, "output": 1}}]});
        for i in 0..20 {
            write_run(runs.path(), "2026-11-20", &format!("r{i}"), &doc(i));
        }
        let scanner = RunScanner::new();
        let roots = vec![runs.path().to_path_buf()];
        let first = scanner.scan(&roots);
        assert_eq!((first.records.len(), first.parsed), (20, 20));
        let second = scanner.scan(&roots);
        assert_eq!((second.records.len(), second.parsed, second.cached), (20, 0, 20));
        write_run(runs.path(), "2026-11-20", "r3", &doc(12345));
        let third = scanner.scan(&roots);
        assert_eq!(third.parsed, 1);
        let tokens: Vec<_> = third.records.iter().map(|r| r.entries[0].tokens.clone().unwrap()["input"].clone()).collect();
        assert!(tokens.contains(&json!(12345)));
    }

    #[test]
    fn the_first_root_wins_for_the_same_run_id() {
        let a = tempfile::tempdir().unwrap();
        let b = tempfile::tempdir().unwrap();
        write_run(a.path(), "2026-11-20", "same", &json!({"timestamp": "2026-11-20T01:00:00"}));
        write_run(b.path(), "2026-11-21", "same", &json!({"timestamp": "2026-11-21T01:00:00"}));
        write_run(b.path(), "2026-11-21", "other", &json!({"timestamp": "2026-11-21T02:00:00"}));
        fs::create_dir_all(b.path().join("2026-11-21").join("not_a_run")).unwrap();
        let files = run_files(&[a.path().to_path_buf(), b.path().to_path_buf()]);
        assert_eq!(files.len(), 2);
        assert!(files[0].starts_with(a.path()));
    }
}
