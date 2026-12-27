//! 앱 판을 `pyproject.toml` 의 `[project].version` 에서 읽어 `NABLA_APP_VERSION` 으로 싣는다(D145 - 판의 정본은 한 곳이다).
//! 크레이트 밖에서 빌드해 그 파일이 없으면 크레이트 판으로 떨어진다.

use std::path::Path;

fn main() {
    let pyproject = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../pyproject.toml");
    println!("cargo:rerun-if-changed={}", pyproject.display());
    let version = std::fs::read_to_string(&pyproject)
        .ok()
        .and_then(|text| project_version(&text))
        .unwrap_or_else(|| env!("CARGO_PKG_VERSION").to_string());
    println!("cargo:rustc-env=NABLA_APP_VERSION={version}");
}

/// `[project]` 표의 `version = "…"` 한 줄 — TOML 전체를 읽지 않는다(판 한 칸만 필요하다).
fn project_version(text: &str) -> Option<String> {
    let mut in_project = false;
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_project = line == "[project]";
            continue;
        }
        if !in_project {
            continue;
        }
        let Some(rest) = line.strip_prefix("version") else {
            continue;
        };
        let rest = rest.trim_start();
        let Some(value) = rest.strip_prefix('=') else {
            continue;
        };
        let value = value.trim();
        let value = value.strip_prefix('"')?;
        let end = value.find('"')?;
        let found = &value[..end];
        if !found.is_empty() {
            return Some(found.to_string());
        }
    }
    None
}
