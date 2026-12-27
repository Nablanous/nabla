//! 셸 → 백엔드 환경변수(D145). `desktop/src/env.js` 의 Rust 판이다.
//!
//! 바탕은 셸이 받은 사용자 환경 그대로다(상속 모드 D111 · clean_env D117 의 전제). 빼는 것은 둘뿐이다 — 상속된 `NABLA_*`(개발 상주의 DB URL ·
//! mock 스위치가 설치본으로 새지 않게)와 셸이 스스로 더한 이름. Windows 의 env 이름은 대소문자를 가리지 않으므로 빼기와 덮어쓰기도 대소문자를
//! 무시한다. 셸이 그 위에 싣는 `NABLA_*` 는 여기서만 짓는다 — 모든 판이 같은 것(`backend_extra`)과 판마다 다른 것(`flavor_env`).
use std::collections::BTreeMap;
use std::ffi::OsString;
use std::path::Path;

use crate::layout::Flavor;

/// 셸이 셸 프로세스에 더하는 이름 — Electron 판의 표를 그대로 둔다(켜져 있으면 파이썬이 아니라 다른 런타임이 뜨게 하는 스위치다).
pub const SHELL_ADDED: &[&str] = &["ELECTRON_RUN_AS_NODE"];

pub type Extra = BTreeMap<String, String>;

fn upper(name: &OsString) -> String {
    name.to_string_lossy().to_uppercase()
}

/// 백엔드에 넘길 환경 — 물려받은 `NABLA_*` 와 셸이 더한 이름을 빼고 `extra` 를 대소문자 무시로 덮어쓴다.
pub fn backend_env(base: impl IntoIterator<Item = (OsString, OsString)>, extra: &Extra) -> Vec<(OsString, OsString)> {
    let mut out: Vec<(OsString, OsString)> = base
        .into_iter()
        .filter(|(k, _)| {
            let up = upper(k);
            !up.starts_with("NABLA_") && !SHELL_ADDED.contains(&up.as_str())
        })
        .collect();
    for (k, v) in extra {
        let key = k.to_uppercase();
        out.retain(|(existing, _)| upper(existing) != key);
        out.push((OsString::from(k), OsString::from(v)));
    }
    out
}

/// 모든 판의 셸이 싣는 이름. 출처 · `NABLA_API_BASE` · `NABLA_INSTANCE_ID` 는 serve 가 스스로 올린다. 판마다 다른 이름은 `extra_env` 로 들어와
/// 같은 이름이면 이긴다.
pub fn backend_extra(root: &Path, dist: &Path, seed: Option<&Path>, extra_env: &Extra) -> Extra {
    let mut out = Extra::new();
    out.insert("NABLA_ROOT".into(), root.to_string_lossy().into_owned());
    out.insert("NABLA_CLI_HOME".into(), root.join(".cli-home").to_string_lossy().into_owned());
    out.insert("NABLA_UI_DIST".into(), dist.to_string_lossy().into_owned());
    out.insert("NABLA_DEV_ORIGINS".into(), "0".into());
    // 백엔드가 저장된 PATH 를 다시 읽게 하는 스위치(S19) — 셸은 PATH 자체를 고치지 않는다
    out.insert("NABLA_PATH_REFRESH".into(), "1".into());
    // 셸이 띄운 백엔드의 표지(D685 M2.5) — 엔진 층이 있든 없든 싣는다. 채팅 엔진은 셸의 몫이라, 층 · digest 가 빠진 설치본의 백엔드도 이 체크아웃의
    // 내장 런타임으로 물러나지 않고 엔진 없이 선다(`desktop/src/env.js` 와 같다)
    out.insert("NABLA_DESKTOP_SHELL".into(), "1".into());
    if let Some(seed) = seed {
        out.insert("NABLA_SEED_DIR".into(), seed.to_string_lossy().into_owned());
    }
    for (k, v) in extra_env {
        out.insert(k.clone(), v.clone());
    }
    out
}

/// 시험 mock 손잡이(시험 스위치가 있을 때만 생긴다).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TestMock {
    pub delay: String,
    pub from_env: bool,
}

/// 판마다 다른 이름(S19). 릴리스판은 아무것도 싣지 않고(뿌리의 설정을 따른다), 시험판 · 개발 실행은 사용량 폴링을 끈다.
pub fn flavor_env(flavor: Flavor, test_mock: Option<&TestMock>) -> Extra {
    let mut out = Extra::new();
    if flavor == Flavor::Release {
        return out;
    }
    out.insert("NABLA_USAGE_POLL".into(), "0".into());
    if let Some(mock) = test_mock {
        out.insert("NABLA_MOCK".into(), "1".into());
        out.insert("NABLA_MOCK_DELAY".into(), mock.delay.clone());
    }
    out
}

/// 채팅 엔진의 관리 모드(D659) — 층 · 홈 · 포트가 다 있을 때만 여섯 이름을 싣는다. 층을 믿는 값이 없거나 꼴이 틀리면 빈 값으로 싣는다
/// (감독은 엔진을 띄우지 않고 설정이 빠졌다고 Chat 탭에 보인다).
pub fn engine_env(layer: Option<&Path>, digest: Option<&str>, home: &Path, port: u16, windows: bool) -> Extra {
    let mut out = Extra::new();
    let Some(layer) = layer else { return out };
    if port == 0 || home.as_os_str().is_empty() {
        return out;
    }
    let digest_ok = digest.filter(|d| d.len() == 64 && d.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)));
    out.insert("NABLA_ENGINE_DIGEST".into(), digest_ok.unwrap_or("").to_owned());
    out.insert("NABLA_ENGINE_MANAGED".into(), "1".into());
    let node = layer.join("node").join(if windows { "node.exe" } else { "node" });
    out.insert("NABLA_ENGINE_NODE".into(), node.to_string_lossy().into_owned());
    out.insert("NABLA_ENGINE_DIR".into(), layer.to_string_lossy().into_owned());
    out.insert("NABLA_ENGINE_HOME".into(), home.to_string_lossy().into_owned());
    out.insert("NABLA_ENGINE_PORT".into(), port.to_string());
    out
}

/// serve 의 `--nabla-names` — 셸이 싣는 `NABLA_*` 키 전부(D146). 손 목록이 아니라 키에서 만든다.
pub fn nabla_names(extra: &Extra) -> Vec<String> {
    let mut names: Vec<String> = extra.keys().filter(|k| k.to_uppercase().starts_with("NABLA_")).cloned().collect();
    names.sort();
    names
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn os(pairs: &[(&str, &str)]) -> Vec<(OsString, OsString)> {
        pairs.iter().map(|(k, v)| (OsString::from(k), OsString::from(v))).collect()
    }

    fn get<'a>(env: &'a [(OsString, OsString)], key: &str) -> Vec<&'a OsString> {
        env.iter().filter(|(k, _)| k.to_string_lossy().eq_ignore_ascii_case(key)).map(|(_, v)| v).collect()
    }

    #[test]
    fn inherited_nabla_names_and_shell_switches_are_dropped() {
        let base = os(&[("Path", "C:\\bin"), ("NABLA_DATABASE_URL", "x"), ("nabla_mock", "1"), ("ELECTRON_RUN_AS_NODE", "1"), ("HTTPS_PROXY", "p")]);
        let out = backend_env(base, &Extra::new());
        assert_eq!(get(&out, "NABLA_DATABASE_URL").len(), 0);
        assert_eq!(get(&out, "NABLA_MOCK").len(), 0);
        assert_eq!(get(&out, "ELECTRON_RUN_AS_NODE").len(), 0);
        assert_eq!(get(&out, "HTTPS_PROXY"), vec![&OsString::from("p")]);
    }

    #[test]
    fn extra_names_override_case_insensitively_without_duplicates() {
        let mut extra = Extra::new();
        extra.insert("PATH".into(), "C:\\new".into());
        let out = backend_env(os(&[("Path", "C:\\old")]), &extra);
        assert_eq!(get(&out, "PATH"), vec![&OsString::from("C:\\new")]);
    }

    #[test]
    fn the_shell_names_are_listed_from_the_keys() {
        let mut flavor = flavor_env(Flavor::Test, Some(&TestMock { delay: "20".into(), from_env: true }));
        flavor.insert("NABLA_ENGINE_PORT".into(), "47222".into());
        let extra = backend_extra(&PathBuf::from("R"), &PathBuf::from("D"), Some(&PathBuf::from("S")), &flavor);
        assert_eq!(extra["NABLA_PATH_REFRESH"], "1");
        assert_eq!(extra["NABLA_DEV_ORIGINS"], "0");
        assert_eq!(extra["NABLA_MOCK_DELAY"], "20");
        assert_eq!(
            nabla_names(&extra),
            vec![
                "NABLA_CLI_HOME",
                "NABLA_DESKTOP_SHELL",
                "NABLA_DEV_ORIGINS",
                "NABLA_ENGINE_PORT",
                "NABLA_MOCK",
                "NABLA_MOCK_DELAY",
                "NABLA_PATH_REFRESH",
                "NABLA_ROOT",
                "NABLA_SEED_DIR",
                "NABLA_UI_DIST",
                "NABLA_USAGE_POLL",
            ]
        );
    }

    #[test]
    fn every_shell_marks_its_backend_as_shell_launched_with_or_without_an_engine_layer() {
        for flavor in [Flavor::Release, Flavor::Test, Flavor::Dev] {
            let extra = backend_extra(&PathBuf::from("R"), &PathBuf::from("D"), None, &flavor_env(flavor, None));
            assert_eq!(extra["NABLA_DESKTOP_SHELL"], "1", "{flavor:?}");
            assert!(nabla_names(&extra).contains(&"NABLA_DESKTOP_SHELL".to_owned()), "{flavor:?}");
            assert!(!extra.contains_key("NABLA_ENGINE_MANAGED"), "{flavor:?}: no engine layer was found");
            // 부모 환경에 남은 다른 값도 셸의 값이 이긴다
            let env = backend_env(os(&[("nabla_desktop_shell", "0")]), &extra);
            assert_eq!(get(&env, "NABLA_DESKTOP_SHELL"), vec![&OsString::from("1")], "{flavor:?}");
        }
    }

    #[test]
    fn release_builds_add_no_flavor_names() {
        assert!(flavor_env(Flavor::Release, Some(&TestMock { delay: "1".into(), from_env: true })).is_empty());
        assert_eq!(flavor_env(Flavor::Dev, None).get("NABLA_USAGE_POLL").map(String::as_str), Some("0"));
        assert!(!flavor_env(Flavor::Dev, None).contains_key("NABLA_MOCK"));
    }

    #[test]
    fn the_engine_names_need_a_layer_and_carry_only_a_well_formed_digest() {
        let home = PathBuf::from("H");
        assert!(engine_env(None, Some(&"a".repeat(64)), &home, 47221, true).is_empty());
        let layer = PathBuf::from("L");
        assert!(engine_env(Some(&layer), None, &home, 0, true).is_empty());
        let on = engine_env(Some(&layer), Some(&"b".repeat(64)), &home, 47221, true);
        assert_eq!(on["NABLA_ENGINE_DIGEST"], "b".repeat(64));
        assert_eq!(on["NABLA_ENGINE_MANAGED"], "1");
        assert_eq!(on["NABLA_ENGINE_PORT"], "47221");
        assert!(on["NABLA_ENGINE_NODE"].ends_with("node.exe"));
        let bad = engine_env(Some(&layer), Some("NOT-HEX"), &home, 47221, false);
        assert_eq!(bad["NABLA_ENGINE_DIGEST"], "");
        assert!(bad["NABLA_ENGINE_NODE"].ends_with("node"));
    }
}
