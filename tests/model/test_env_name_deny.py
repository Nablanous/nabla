"""자격증명 이름의 거부 목록(D146) — 모양이 맞아도 시스템 · 런타임 · Nabla 의 이름은 키로 받지 않는다.

등록 폼은 이름을 `<뿌리>/.env` 에 쓰고 곧바로 `os.environ` 에 올린다. `PATH` 를 받으면 서버와 그 자식의 실행 파일 탐색이 바뀌고,
`HTTPS_PROXY` 를 받으면 API 키가 실린 모든 요청이 그 프록시를 지난다. 판정은 한 곳(`credentials.env_name_problem`)이고 dotenv
쓰기가 그것을 지난다 — 자격증명 폼과 API 키 화면이 같은 판정을 받는다.
"""
from __future__ import annotations

import json
import os

import pytest

from backend import api_keys, credentials

from _paths import REPO_ROOT
from _models import load_models

RESERVED = ["PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "USERPROFILE", "APPDATA", "HOME", "NODE_OPTIONS",
            "HTTPS_PROXY", "REQUESTS_CA_BUNDLE", "SSLKEYLOGFILE", "NETRC", "PYTHONPATH", "PYTHONHOME", "NABLA_ROOT",
            "NABLA_DATABASE_URL", "ELECTRON_RUN_AS_NODE", "GIT_SSH_COMMAND", "CODEX_HOME", "CLAUDE_CODE_USE_BEDROCK",
            "NPM_CONFIG_PREFIX", "LD_AUDIT", "DYLD_FRAMEWORK_PATH", "PYTHON_COLORS", "PYTHONSTARTUP", "XDG_CONFIG_HOME",
            # 서버가 스스로 읽는 이름 — 노드 작업 폴더 뿌리, dsh · kimi 자격증명 자리, kimi 토큰 갱신 주소
            "PUBLIC", "DSH_HOME", "KIMI_CODE_HOME", "KIMI_CODE_OAUTH_HOST", "KIMI_OAUTH_HOST"]


def _known_key_names() -> list[str]:
    """지금 쓰이는 키 이름 — 추적 카탈로그(`api.api_key_env`)와 로스터(`auth` · `engine` 의 `api_key_env`) · 발급 링크 표 ·
    카탈로그 밖 슬롯 · 흔한 MCP 토큰."""
    models = load_models()
    catalog = {(r.get("api") or {}).get("api_key_env") for r in models if isinstance(r, dict)}
    roster = set()
    for f in (REPO_ROOT / "registry" / "roster").glob("*.json"):
        doc = json.loads(f.read_text(encoding="utf-8"))
        roster |= {(doc.get(k) or {}).get("api_key_env") for k in ("auth", "engine")}
    assert {"GEMINI_API_KEY", "DEEPSEEK_API_KEY"} <= catalog, catalog          # 읽는 칸이 맞는지 — 비면 이 시험이 헛돈다
    names = {n for n in catalog | roster if n}
    names |= set(api_keys.DOCS_URL) | {s["env"] for s in api_keys.EXTRA_SLOTS} | {"GITHUB_TOKEN", "MY_MCP_TOKEN"}
    names.add("PYTHONANYWHERE_API_TOKEN")          # 접두가 PYTHON 이어도 인터프리터의 이름이 아니다
    return sorted(names)


@pytest.mark.parametrize("name", RESERVED)
def test_reserved_names_are_refused(name):
    assert not credentials.is_env_name(name)
    assert "reserved" in credentials.env_name_problem(name)


@pytest.mark.parametrize("name", _known_key_names())
def test_existing_key_names_still_pass(name):
    assert credentials.is_env_name(name), credentials.env_name_problem(name)


def test_the_dotenv_writer_refuses_a_reserved_name_and_writes_nothing(tmp_path):
    p = tmp_path / ".env"
    with pytest.raises(credentials.CredentialError, match="reserved for the system or for Nabla"):
        credentials.edit_dotenv(p, {"DEEPSEEK_API_KEY": "sk-1", "PATH": r"C:\elsewhere"})
    assert not p.exists()                                     # 앞의 정상 이름도 쓰지 않는다 — 한 번에 다 거절
    with pytest.raises(credentials.CredentialError, match="not a usable environment variable name"):
        credentials.edit_dotenv(p, {"not a name": "x"})       # 모양 거절의 문장은 그대로(test_credentials_api)


def test_a_reserved_name_saved_before_the_list_can_still_be_removed(tmp_path, monkeypatch):
    """거부 목록은 쓰기만 막는다 — 목록이 생기기 전에 저장한 예약 이름 줄은 화면에서 지울 수 있고, 서버 환경은 건드리지 않는다."""
    p = tmp_path / ".env"
    p.write_text("HTTPS_PROXY=http://old-proxy:8080\nDEEPSEEK_API_KEY=sk-1\n", encoding="utf-8")
    monkeypatch.setattr(credentials, "store_path", lambda store: p)
    monkeypatch.setenv("HTTPS_PROXY", "http://the-users-own:3128")
    out = credentials.drop(credentials.STORE_NABLA, "HTTPS_PROXY")
    assert out["removed"] is True and p.read_text(encoding="utf-8") == "DEEPSEEK_API_KEY=sk-1\n"
    assert os.environ["HTTPS_PROXY"] == "http://the-users-own:3128"           # 서버 환경은 그대로
