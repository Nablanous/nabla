//! 키워드 질의 → SQLite FTS5 `MATCH` 식. `backend/memory/store.py` 의 `_words` · `_phrase_words` · `_query_groups` · `fts_match` ·
//! `_korean_recall_terms` 를 그대로 옮겼다 — 불용어(Snowball 영어) · 구(따옴표) · 빼기(`-낱말`) · `or` 무리 · 한국어 조사 변형이 같다.

use std::collections::{BTreeSet, HashMap};
use std::sync::LazyLock;

use regex::Regex;

const STOPWORDS: &str = "i me my myself we our ours ourselves you your yours yourself yourselves he him his himself she her hers herself it its itself they them \
their theirs themselves what which who whom this that these those am is are was were be been being have has had having do does did doing \
a an the and but if or because as until while of at by for with about against between into through during before after above below to \
from up down in out on off over under again further then once here there when where why how all any both each few more most other some \
such no nor not only own same so than too very s t can will just don should now";

static STOP: LazyLock<BTreeSet<&'static str>> = LazyLock::new(|| STOPWORDS.split_whitespace().collect());
static WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\w+").unwrap());
static PART: LazyLock<Regex> = LazyLock::new(|| Regex::new(r#"(-?)"([^"]*)"?|(\S+)"#).unwrap());
static HANGUL_WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[가-힣]{2,32}$").unwrap());

const KOREAN_LOCATIVES: [&str; 6] = ["에", "에는", "에서", "에서는", "에게", "에게는"];
const KOREAN_EXPANDED_TERMS: usize = 8;

fn korean_suffixes() -> Vec<&'static str> {
    let mut all: Vec<&'static str> = KOREAN_LOCATIVES.to_vec();
    all.extend(["으로는", "로는", "으로", "로", "은", "는", "이", "가", "을", "를", "의"]);
    all.sort_by_key(|s| std::cmp::Reverse(s.chars().count()));
    all
}

pub fn words(text: &str) -> Vec<String> {
    WORD.find_iter(&text.to_lowercase()).map(|m| m.as_str().to_owned()).filter(|w| !STOP.contains(w.as_str())).collect()
}

fn phrase_words(text: &str) -> Vec<String> {
    let mut found: Vec<String> = WORD.find_iter(&text.to_lowercase()).map(|m| m.as_str().to_owned()).collect();
    while found.first().is_some_and(|w| STOP.contains(w.as_str())) {
        found.remove(0);
    }
    while found.last().is_some_and(|w| STOP.contains(w.as_str())) {
        found.pop();
    }
    found
}

/// 질의를 `or` 로 가른 무리마다 (양수 항, 음수 항).
fn query_groups(text: &str) -> Vec<(Vec<String>, Vec<String>)> {
    let mut groups: Vec<(Vec<String>, Vec<String>)> = vec![(Vec::new(), Vec::new())];
    for m in PART.captures_iter(text) {
        let (pos, neg) = groups.last_mut().unwrap();
        if let Some(phrase) = m.get(2) {
            let ws = phrase_words(phrase.as_str());
            if !ws.is_empty() {
                let q = format!("\"{}\"", ws.join(" "));
                if m.get(1).is_some_and(|n| !n.as_str().is_empty()) { neg.push(q) } else { pos.push(q) }
            }
            continue;
        }
        let bare = m.get(3).map(|b| b.as_str()).unwrap_or("");
        if bare.to_lowercase() == "or" {
            groups.push((Vec::new(), Vec::new()));
            continue;
        }
        let negated = bare.starts_with('-');
        let (pos, neg) = groups.last_mut().unwrap();
        for word in words(bare) {
            if negated { neg.push(format!("\"{word}\"")) } else { pos.push(format!("\"{word}\"")) }
        }
    }
    groups
}

fn dedup(items: &[String]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for item in items {
        if !out.contains(item) {
            out.push(item.clone());
        }
    }
    out
}

/// SQLite FTS5 의 MATCH 식 — 정제한 낱말을 OR 로 묶는다. 남는 양수 항이 없으면 None.
pub fn fts_match(text: &str) -> Option<String> {
    let mut parts = Vec::new();
    for (pos, neg) in query_groups(text) {
        if pos.is_empty() {
            continue;
        }
        let (pos, neg) = (dedup(&pos), dedup(&neg));
        let mut expr = pos.join(" OR ");
        if !neg.is_empty() {
            if pos.len() > 1 {
                expr = format!("({expr})");
            }
            for w in &neg {
                expr.push_str(&format!(" NOT {w}"));
            }
        }
        parts.push(format!("({expr})"));
    }
    (!parts.is_empty()).then(|| parts.join(" OR "))
}

fn final_consonant(stem: &str) -> u32 {
    let last = stem.chars().last().map(|c| c as u32).unwrap_or(0xAC00);
    (last.wrapping_sub(0xAC00)) % 28
}

fn korean_particles(stem: &str) -> Vec<String> {
    let fin = final_consonant(stem);
    let direction = if fin == 0 || fin == 8 { "로" } else { "으로" };
    let case: [&str; 3] = if fin != 0 { ["은", "이", "을"] } else { ["는", "가", "를"] };
    let mut out: Vec<String> = case.iter().map(|s| s.to_string()).collect();
    out.extend(KOREAN_LOCATIVES.iter().map(|s| s.to_string()));
    out.push(direction.to_owned());
    out.push(format!("{direction}는"));
    out.push("의".to_owned());
    out
}

fn korean_stem(word: &str) -> String {
    for suffix in korean_suffixes() {
        let (wl, sl) = (word.chars().count(), suffix.chars().count());
        if wl >= sl + 2 && word.ends_with(suffix) {
            let stem = &word[..word.len() - suffix.len()];
            if korean_particles(stem).iter().any(|p| p == suffix) {
                return stem.to_owned();
            }
        }
    }
    word.to_owned()
}

/// 일반 질의의 원형과 조사 변형 — `(그대로의 낱말, 변형까지 든 낱말)`. 따옴표 · 빼기 · `or` 를 쓴 질의는 변형하지 않는다.
pub fn korean_recall_terms(text: &str) -> Vec<(BTreeSet<String>, BTreeSet<String>)> {
    if text.contains('"') || text.split_whitespace().any(|p| p.starts_with('-') || p.to_lowercase() == "or") {
        return Vec::new();
    }
    let mut order: Vec<String> = Vec::new();
    let mut groups: HashMap<String, BTreeSet<String>> = HashMap::new();
    for word in words(text) {
        let stem = if HANGUL_WORD.is_match(&word) { korean_stem(&word) } else { word.clone() };
        if !groups.contains_key(&stem) {
            order.push(stem.clone());
        }
        groups.entry(stem).or_default().insert(word);
    }
    let mut terms = Vec::new();
    let mut expanded = 0;
    for stem in order {
        let exact = groups.remove(&stem).unwrap_or_default();
        let mut variants = exact.clone();
        if expanded < KOREAN_EXPANDED_TERMS && HANGUL_WORD.is_match(&stem) {
            let bases: BTreeSet<String> =
                if exact.len() == 1 { exact.iter().cloned().chain([stem.clone()]).collect() } else { [stem.clone()].into() };
            for base in bases {
                for particle in korean_particles(&base) {
                    variants.insert(format!("{base}{particle}"));
                }
                variants.insert(base);
            }
            expanded += 1;
        }
        terms.push((exact, variants));
    }
    terms
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn match_expressions_follow_the_python_rules() {
        assert_eq!(fts_match("when is the deploy window").as_deref(), Some("(\"deploy\" OR \"window\")"));
        assert_eq!(fts_match("\"launch is ready\" -beta").as_deref(), Some("(\"launch is ready\" NOT \"beta\")"));
        assert_eq!(fts_match("alpha gamma -beta").as_deref(), Some("((\"alpha\" OR \"gamma\") NOT \"beta\")"));
        assert_eq!(fts_match("alpha or -beta").as_deref(), Some("(\"alpha\")"));
        assert_eq!(fts_match("the and of"), None);
        assert_eq!(fts_match("Rust rust RUST").as_deref(), Some("(\"rust\")"));
    }

    #[test]
    fn korean_particles_expand_the_stem() {
        let terms = korean_recall_terms("고양이는 어디");
        let (exact, variants) = &terms[0];
        assert!(exact.contains("고양이는"));
        assert!(variants.contains("고양이") && variants.contains("고양이가") && variants.contains("고양이에서"));
        assert!(korean_recall_terms("\"정확한 구\"").is_empty());
    }
}
