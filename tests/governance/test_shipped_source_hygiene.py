"""설치본과 공개 랜딩에 실리는 소스에 개인 식별자가 없는가(D145 · D127).

설치 파일은 백엔드 소스를 평문 `.py` 로 싣는다(마스터 플랜 4-3). 공개 릴리스에 한 번 실린 문자열은 거둘 수 없으므로,
출하 경로의 추적 파일에 개발 기계의 사용자명 · 소유자 실명 · tailnet 이름이 남지 않았는지를 테스트 단계에서 먼저 본다.
랜딩의 소스·산출물 위생 검사는 별도 저장소 Nablanous/nabla-web에 있다.
금지 목록과 출하 경로는 빌드 스크립트 · 릴리스 워크플로와 같은 한 벌을 읽고(`scripts/internal_skills.hygiene_rules` — `desktop/release-hygiene.json`
에 관리자가 `NABLA_RELEASE_FORBIDDEN_STRINGS` 로 더한 식별자), 비교도 빌드의 `hygieneScan` 과 같다 — UTF-8 바이트로, ASCII 글자만 대소문자를
무시한다(바이트를 latin-1 로 풀어 소문자화하면 한글 같은 비ASCII 금지어는 원리적으로 안 걸린다).

추적 파일의 목록은 아무의 이름도 담지 않는다 — 공개될 목록에 이름을 적으면 그것이 곧 새는 것이다. 그래서 비교 방식의 양성 대조는 지어낸
식별자로 하고, 출하 경로 검사는 그 환경변수가 있는 기계(관리자의 PC 와 그 러너)에서 이빨이 있다. 없으면 건너뛰었다고 말한다.

설치본에는 안 실리지만 소스와 함께 공개되는 런처(`launch_sources` — `scripts/windows` · dev 서버 설정)도 같은 식별자로 훑는다. 한 기계의 tailnet
이름을 런처에 박아 두었던 일(허용 출처 · Host)이 그 검사로 걸리게 하려는 것이다. 식별자가 없는 기계에서도 런처에 실제 `*.ts.net` 이름이 없는지는 잰다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess

import pytest

from _paths import REPO_ROOT
from _optional import withheld
from scripts import internal_skills

HYGIENE = internal_skills.hygiene_rules(REPO_ROOT)
TRACKED = json.loads((REPO_ROOT / "desktop" / "release-hygiene.json").read_text(encoding="utf-8"))
# 지어낸 식별자 — 계정 이름 · 홈 경로 · 공백 든 이름 · 한글 실명 꼴
SAMPLES = ["jdoe-sample", "/home/jdoe-sample", "jay doe sample", "홍길동"]
_ASCII_LOWER = bytes.maketrans(bytes(range(65, 91)), bytes(range(97, 123)))
_SKIP_PARTS = {"__pycache__", "node_modules"}
# 실제 tailnet 이름 — 자리표시(`<pc>.<tailnet>.ts.net`)는 `>` 다음이라 걸리지 않는다
_TAILNET_HOST = re.compile(rb"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net\b", re.I)


def _scan(data: bytes, names: list[str]) -> list[str]:
    hay = data.translate(_ASCII_LOWER)
    return [name for name in names if name.encode("utf-8").translate(_ASCII_LOWER) in hay]


def _tracked(paths: list[str]) -> list[str]:
    """경로들 아래의 추적 파일. git 작업 트리가 아니면(아카이브를 풀어 재현할 때) 파일 시스템을 직접 훑는다. 경로 목록이 겹쳐도 한 번씩만 돌려준다."""
    probe = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=REPO_ROOT, capture_output=True)
    if probe.returncode == 0:
        out = subprocess.run(["git", "ls-files", "-z", "--", *paths], cwd=REPO_ROOT, capture_output=True, check=True)
        return sorted({p for p in out.stdout.decode("utf-8").split("\0") if p and (REPO_ROOT / p).is_file()})
    found = set()
    for rel in paths:
        base = REPO_ROOT / rel
        if base.is_file():
            found.add(rel)
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_PARTS]
            found |= {str((REPO_ROOT / dirpath / f).relative_to(REPO_ROOT)).replace(os.sep, "/") for f in filenames}
    return sorted(found)


def _shipped_files() -> list[str]:
    """식별자를 훑을 추적 파일 — 설치본에 실리는 것(앱 층과 트리에 있으면 실리는 선택 앱 층 · 화면 · 셸, 랜딩이 읽는 로고 데이터는 앱 소스
    아래에 있다)과 소스로만 공개되는 런처."""
    return _tracked([*HYGIENE["app_layer"], *HYGIENE["optional_app_layer"], *HYGIENE["ui_sources"], *HYGIENE["shell_sources"],
                     *HYGIENE["launch_sources"]])


def test_the_shipped_path_list_is_not_empty():
    files = _shipped_files()
    assert any(f.startswith("backend/") for f in files) and any(f.startswith("desktop/src/") for f in files), \
        "출하 경로 목록이 추적 파일을 못 찾는다 — release-hygiene.json 의 경로가 낡았다"


def test_the_identifier_scan_covers_the_optional_app_layer():
    """Del 의 `agents` 는 선택 앱 층이다 — 트리에 있으면 설치본에 실리므로(stage-app) 그 프롬프트 · 스킬도 식별자 검사에 든다. 키를 바꾸거나
    `_shipped_files` 가 그 키를 놓쳐 목록에서 조용히 빠지면 빨갛다. Del 이 빠진 트리에서는 훑을 파일이 없을 뿐이다."""
    assert HYGIENE["optional_app_layer"] == ["agents"]
    assert not set(HYGIENE["optional_app_layer"]) & set(HYGIENE["app_layer"]), "선택 항목과 필수 항목이 겹친다"
    files = set(_shipped_files())
    optional = set(_tracked(HYGIENE["optional_app_layer"]))
    assert optional <= files, sorted(optional - files)
    if (REPO_ROOT / "agents").is_dir():
        assert any(f.startswith("agents/") and f.endswith(".md") for f in optional), "agents/ 의 프롬프트 · 스킬 글을 못 찾았다"


def test_the_identifier_scan_covers_the_launchers():
    """런처는 설치본에 안 실려도(앱 층과 겹치지 않는다) 소스와 함께 공개된다 — 상주 둘 · 리스너 · dev 서버 설정이 식별자 검사의 목록에 든다."""
    files = set(_shipped_files())
    launchers = {"scripts/windows/serve-backend.ps1", "scripts/windows/serve-frontend.ps1", "scripts/windows/serve-lan.ps1",
                 "scripts/windows/README.md", "frontend/vite.config.js", "frontend/vite.lan.config.js"}
    launchers = {path for path in launchers if not withheld(path)}     # 런처 폴더의 README 는 내부 문서라 공개판에 없다(F12, D663)
    assert launchers <= files, sorted(launchers - files)
    assert not set(HYGIENE["launch_sources"]) & {*HYGIENE["app_layer"], *HYGIENE["optional_app_layer"]}, \
        "런처는 설치본에 복사하지 않는다(stage-app 은 app_layer 와 optional_app_layer 를 복사한다)"


def test_launchers_name_no_real_tailnet_host():
    """식별자 환경변수가 없는 기계에서도 — 런처에 실제 `*.ts.net` 이름이 없다. 그 이름은 기계마다 다르고 `.env` 로만 들어온다(자리표시는 된다)."""
    files = _tracked(HYGIENE["launch_sources"])
    assert any(f.endswith(".ps1") for f in files)
    hits = [f"{rel}: {m.group().decode()}" for rel in files for m in _TAILNET_HOST.finditer((REPO_ROOT / rel).read_bytes())]
    assert not hits, "런처에 한 기계의 tailnet 이름이 있다 — .env 의 NABLA_ALLOWED_ORIGINS · NABLA_ALLOWED_HOSTS 로 옮겨라: " + "; ".join(hits)
    assert _TAILNET_HOST.search(b'$env:NABLA_ALLOWED_HOSTS = "my-pc,my-pc.tail0000.ts.net"')            # 양성 대조
    assert not _TAILNET_HOST.search(b"NABLA_PUBLIC_ORIGIN=https://<pc>.<tailnet>.ts.net")


def test_the_scan_catches_non_ascii_and_mixed_case_entries():
    """양성 대조 — 비교 방식이 한글 실명과 대문자로 쓴 계정 이름을 실제로 잡는다(지어낸 식별자로)."""
    assert any(not s.isascii() for s in SAMPLES)
    for name in SAMPLES:
        sample = f"# note about {name.upper()} here\n".encode("utf-8")
        assert name in _scan(sample, SAMPLES), f"{name!r} 를 대문자로 쓴 줄을 못 잡는다"


def test_identifiers_come_from_the_environment_and_never_from_the_tracked_list(monkeypatch):
    """관리자의 식별자는 환경변수로만 들어와 추적 목록에 합쳐진다 — 앞뒤 공백을 걷고 빈 항목 · 겹친 항목은 버린다. 이 기계에 그 값이 있으면
    그 값이 추적 파일에 다시 적히지 않았는지도 본다."""
    assert not set(internal_skills.extra_forbidden_strings()) & set(TRACKED["forbidden_strings"]), \
        "관리자의 식별자가 추적 파일에 다시 적혔다 — NABLA_RELEASE_FORBIDDEN_STRINGS 로만 둔다"
    monkeypatch.setenv(internal_skills.FORBIDDEN_STRINGS_ENV, " jdoe-sample , jay doe sample,,홍길동, jdoe-sample ")
    rules = internal_skills.hygiene_rules(REPO_ROOT)
    assert rules["forbidden_strings"] == list(dict.fromkeys([*TRACKED["forbidden_strings"], "jdoe-sample", "jay doe sample", "홍길동"]))
    assert {k: v for k, v in rules.items() if k != "forbidden_strings"} == {k: v for k, v in TRACKED.items() if k != "forbidden_strings"}
    monkeypatch.delenv(internal_skills.FORBIDDEN_STRINGS_ENV)
    assert internal_skills.hygiene_rules(REPO_ROOT) == TRACKED


def test_shipped_sources_carry_no_personal_identifiers():
    names = HYGIENE["forbidden_strings"]
    if not names:
        pytest.skip(f"no personal identifiers to look for: set {internal_skills.FORBIDDEN_STRINGS_ENV} (comma-separated) "
                    "on the maintainer's machine and its CI runners")
    hits = []
    for rel in _shipped_files():
        hits += [f"{rel}: {name}" for name in _scan((REPO_ROOT / rel).read_bytes(), names)]
    assert not hits, "설치본에 실릴 소스에 개인 식별자가 있다(중립 표현으로 바꿔라): " + "; ".join(hits)
