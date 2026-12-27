// 빌드 때 정체성(D145 · D146)을 굽는다 — `desktop/flavors.json` 의 판 하나(릴리스 · 시험)나 개발 실행의 고정값을 JSON 한 줄로 실행 파일에 넣는다.
// 판은 env `NABLA_DESKTOP_FLAVOR`(release | test | dev, 없으면 dev)로 고른다. 엔진 층을 믿는 값(D659 의 층 묶기)은 빌드가 층을 스테이징했을 때만
// `NABLA_ENGINE_MANIFEST_SHA256` 으로 들어온다 — 없으면 설치본은 엔진을 켜지 않는다(Electron 판의 `nablaDesktop.engineLayer` 와 같은 결).
use std::path::Path;

fn main() {
    println!("cargo:rerun-if-env-changed=NABLA_DESKTOP_FLAVOR");
    println!("cargo:rerun-if-env-changed=NABLA_ENGINE_MANIFEST_SHA256");
    let flavors = Path::new("../../desktop/flavors.json");
    println!("cargo:rerun-if-changed={}", flavors.display());

    let flavor = std::env::var("NABLA_DESKTOP_FLAVOR").unwrap_or_else(|_| "dev".to_owned());
    let mut identity = match flavor.as_str() {
        "dev" => serde_json::json!({
            "flavor": "dev",
            "productName": "Nabla Dev",
            "appId": null,
            "dataFolder": "Nabla Dev",
            "port": 47220,
            "enginePort": 47223,
            "publish": null,
        }),
        "release" | "test" => {
            let text = std::fs::read_to_string(flavors).expect("desktop/flavors.json is readable");
            let all: serde_json::Value = serde_json::from_str(&text).expect("desktop/flavors.json is JSON");
            let row = all.get(&flavor).expect("the flavor exists in desktop/flavors.json");
            serde_json::json!({
                "flavor": flavor,
                "productName": row["productName"],
                "appId": row["appId"],
                "dataFolder": row["dataFolder"],
                "port": row["port"],
                "enginePort": row["enginePort"],
                "publish": row["publish"],
            })
        }
        other => panic!("NABLA_DESKTOP_FLAVOR must be release, test or dev (got {other})"),
    };
    if let Ok(digest) = std::env::var("NABLA_ENGINE_MANIFEST_SHA256") {
        identity["engineLayer"] = serde_json::json!({ "manifestSha256": digest });
    }
    println!("cargo:rustc-env=NABLA_IDENTITY={identity}");

    // Common Controls v6(TaskDialog)를 쓰는 앱 매니페스트를 실행 파일만이 아니라 시험 실행 파일에도 넣는다 — tauri-build 의 리소스는 bin 에만
    // 붙어, 매니페스트 없는 시험 실행 파일은 comctl32 v5 에서 TaskDialogIndirect 를 못 찾고 뜨지도 못한다(STATUS_ENTRYPOINT_NOT_FOUND).
    let msvc_windows = std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") && std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc");
    let mut windows = tauri_build::WindowsAttributes::new().window_icon_path("../../desktop/assets/icon.ico");
    if msvc_windows {
        let manifest = std::path::absolute("windows-app-manifest.xml").expect("the manifest path resolves");
        println!("cargo:rerun-if-changed=windows-app-manifest.xml");
        println!("cargo:rustc-link-arg=/MANIFEST:EMBED");
        println!("cargo:rustc-link-arg=/MANIFESTINPUT:{}", manifest.display());
        windows = tauri_build::WindowsAttributes::new_without_app_manifest().window_icon_path("../../desktop/assets/icon.ico");
    }
    let attributes = tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(&["nabla_ipc"])).windows_attributes(windows);
    tauri_build::try_build(attributes).expect("tauri build step");
}
