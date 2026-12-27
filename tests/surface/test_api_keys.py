"""설정 › API 키 — .env 편집 경로의 안전 계약.

여기서 잠그는 것은 기능이 아니라 **새어 나가면 안 되는 것**이다:
키 값 자체, 임의 환경변수 쓰기, 다른 설정 줄의 파손.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import api_keys
from backend import availability, storage
from backend.main import create_app

from _paths import REPO_ROOT
from backend import hostpath


@pytest.fixture
def env_root(tmp_path, monkeypatch):
    """실 registry 를 그대로 쓰되 .env 만 tmp 로 돌린다(슬롯 목록은 진짜 카탈로그에서 나와야 한다).

    set_keys 는 os.environ 을 **직접** 민다 — monkeypatch 가 기록하지 않은 쓰기라 자동 복구되지 않는다.
    그대로 두면 테스트가 심은 가짜 키가 같은 세션의 availability 테스트에 새어 그 모델을
    '사용 가능'으로 만든다. 그래서 슬롯 환경변수 전체를 손으로 스냅샷·복구한다.
    """
    real_root = REPO_ROOT
    monkeypatch.setattr(api_keys, "env_path", lambda: tmp_path / ".env")
    monkeypatch.setattr(api_keys.storage, "root", lambda: real_root)
    names = [s["env"] for s in api_keys.slots()]
    saved = {n: os.environ.get(n) for n in names}
    for n in names:
        os.environ.pop(n, None)
    yield tmp_path / ".env"
    for n, v in saved.items():
        if v is None:
            os.environ.pop(n, None)
        else:
            os.environ[n] = v


def test_slots_come_from_registry(env_root):
    """슬롯은 카탈로그의 api_key_env 에서 파생 — 하드코딩 목록이 아니다."""
    envs = {s["env"] for s in api_keys.slots()}
    assert {"GEMINI_API_KEY", "DEEPSEEK_API_KEY", "XAI_API_KEY"} <= envs
    # CLI 구독 엔트리(claude-code·codex…)와 키 없는 로컬 서버(qwen-local)는 슬롯이 아니다
    assert not any(e.startswith("CLAUDE_CODE") or e.startswith("CODEX") for e in envs)
    for s in api_keys.slots():
        assert s["models"] or s["env"] in {e["env"] for e in api_keys.EXTRA_SLOTS}


def test_list_never_returns_the_key(env_root):
    """응답에 원문이 섞이면 스크린샷·화면 공유로 그대로 샌다."""
    api_keys.set_keys({"XAI_API_KEY": "xai-SUPERSECRET-abcd1234"})
    rows = api_keys.list_keys()
    blob = repr(rows)
    assert "SUPERSECRET" not in blob
    row = next(r for r in rows if r["env"] == "XAI_API_KEY")
    assert row["configured"] is True
    assert row["masked"] == "••••••••1234"  # 꼬리 4자만
    assert row["source"] == "file"


def test_short_key_does_not_leak_length(env_root):
    api_keys.set_keys({"XAI_API_KEY": "abc"})
    row = next(r for r in api_keys.list_keys() if r["env"] == "XAI_API_KEY")
    assert row["masked"] == "••••••••" and "abc" not in row["masked"]


def test_unknown_env_is_rejected(env_root):
    """카탈로그에 없는 이름을 받아주면 .env 가 임의 환경변수 주입 경로가 된다."""
    with pytest.raises(ValueError, match="Unknown key name"):
        api_keys.set_keys({"PATH": "/evil"})
    assert not env_root.exists()


def test_newline_in_key_is_rejected(env_root):
    """붙여넣기 사고로 개행이 들어오면 .env 가 통째로 깨진다 — 쓰기 전에 막는다."""
    with pytest.raises(ValueError, match="line break"):
        api_keys.set_keys({"XAI_API_KEY": "line1\nGEMINI_API_KEY=stolen"})


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"])
def test_unicode_line_separator_in_key_is_rejected(env_root, sep):
    """`env.load_env` 는 `str.splitlines` 로 줄을 나눈다 — CR · LF 만 막으면 U+2028 류로 값 안에 예약 이름 줄을 숨길 수 있었다(#55 검토)."""
    with pytest.raises(ValueError, match="line break"):
        api_keys.set_keys({"XAI_API_KEY": f"x{sep}NABLA_TRUST_TAILSCALE=1"})
    assert not env_root.exists()


def test_next_save_keeps_an_older_separator_inside_its_line(env_root):
    """검사 전에 저장된 값도 다음 저장이 줄로 풀지 않는다 — 풀면 숨긴 예약 이름이 serve-backend.ps1 이 읽는 진짜 줄이 됐다(#55 검토)."""
    legacy = "XAI_API_KEY=x\u2028NABLA_TRUST_TAILSCALE=1"
    env_root.write_text(f"# keep\n{legacy}\r\nDEEPSEEK_API_KEY=d\n", encoding="utf-8", newline="")
    api_keys.set_keys({"GEMINI_API_KEY": "g-second-save"})
    lines = env_root.read_bytes().decode("utf-8").split("\n")
    assert lines == ["# keep", legacy, "DEEPSEEK_API_KEY=d", "GEMINI_API_KEY=g-second-save", ""]
    assert not any(line.lstrip().startswith("NABLA_TRUST_TAILSCALE") for line in lines)


def test_other_lines_and_comments_survive(env_root):
    """줄 단위 수술 — 주석과 우리가 모르는 설정이 살아남아야 한다."""
    env_root.write_text(
        "# Nabla 로컬 비밀값\n"
        "AA_API_KEY=aa-keep-me\n"
        "\n"
        "# 아래는 우리가 관리하지 않는 값\n"
        "SOME_OTHER_SETTING=1\n",
        encoding="utf-8",
    )
    api_keys.set_keys({"XAI_API_KEY": "xai-new"})
    body = env_root.read_text(encoding="utf-8")
    assert "# Nabla 로컬 비밀값" in body
    assert "AA_API_KEY=aa-keep-me" in body
    assert "SOME_OTHER_SETTING=1" in body
    assert "XAI_API_KEY=xai-new" in body


def test_set_updates_process_env_immediately(env_root):
    """.env 만 고치면 재시작이 필요하다(load_env 1회 가드) — 그래서 os.environ 도 같이 민다."""
    api_keys.set_keys({"XAI_API_KEY": "xai-live"})
    assert os.environ.get("XAI_API_KEY") == "xai-live"
    api_keys.set_keys({"XAI_API_KEY": ""})
    assert "XAI_API_KEY" not in os.environ
    assert "XAI_API_KEY" not in env_root.read_text(encoding="utf-8")


def test_empty_value_deletes_only_that_key(env_root):
    api_keys.set_keys({"XAI_API_KEY": "a-key", "GEMINI_API_KEY": "g-key"})
    api_keys.set_keys({"XAI_API_KEY": None})
    body = env_root.read_text(encoding="utf-8")
    assert "XAI_API_KEY" not in body
    assert "GEMINI_API_KEY=g-key" in body


@pytest.mark.skipif(not hostpath.FILE_MODE_IS_ENFORCED,
                    reason="Windows 는 파일 모드가 ACL 이라 chmod 가 no-op 이다 — hostpath.harden_file 설명 참조")
def test_env_file_is_owner_only(env_root):
    api_keys.set_keys({"XAI_API_KEY": "xai-perm"})
    assert oct(env_root.stat().st_mode & 0o777) == "0o600"


def test_unchanged_value_is_not_reported_as_changed(env_root):
    api_keys.set_keys({"XAI_API_KEY": "same"})
    assert api_keys.set_keys({"XAI_API_KEY": "same"}) == []
    assert api_keys.set_keys({"GEMINI_API_KEY": ""}) == []  # 원래 없던 것 삭제


def test_shell_exported_key_is_reported_as_env_source(env_root, monkeypatch):
    """셸에서 export 한 키는 .env 에서 지워도 안 없어진다 — 출처를 알려줘야 오해가 없다."""
    monkeypatch.setenv("SAKANA_API_KEY", "from-shell-1234")
    row = next(r for r in api_keys.list_keys() if r["env"] == "SAKANA_API_KEY")
    assert row["configured"] is True
    assert row["source"] == "env"
    assert row["masked"] == "••••••••1234"
    assert row["via_alias"] is False


def test_the_artificial_analysis_key_shows_only_set_or_not_set(env_root, monkeypatch):
    """AA 키(참고 가격 · Benchmarks · Del)는 설정 여부만 보인다 — 마스킹 꼬리도 없다. 다른 이름(`ARTIFICIAL_ANALYSIS_API_KEY`)으로 셸 · `.env` 에
    적어도 설정됨이고(`via_alias` — 화면은 끊기 대신 "Settings 밖에서 정했다" 고 말한다), 그 이름은 칸이 아니라 쓰기는 받지 않는다."""
    from backend import aa_bench

    row = next(r for r in api_keys.list_keys() if r["env"] == "AA_API_KEY")
    assert row["configured"] is False and row["masked"] is None and row["via_alias"] is False
    api_keys.set_keys({"AA_API_KEY": "aa-file-key-qqqqqqqqqqqq"})
    row = next(r for r in api_keys.list_keys() if r["env"] == "AA_API_KEY")
    assert (row["configured"], row["source"], row["masked"], row["via_alias"]) == (True, "file", None, False)
    assert "qqqq" not in repr(api_keys.list_keys())
    api_keys.set_keys({"AA_API_KEY": ""})
    env_root.write_text("ARTIFICIAL_ANALYSIS_API_KEY=aa-dotenv-alias-nnnnnnnnnnnn\n", encoding="utf-8")
    row = next(r for r in api_keys.list_keys() if r["env"] == "AA_API_KEY")
    assert (row["configured"], row["source"], row["masked"], row["via_alias"]) == (True, "file", None, True)
    env_root.write_text("", encoding="utf-8")
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", "aa-shell-alias-mmmmmmmmmmmm")
    row = next(r for r in api_keys.list_keys() if r["env"] == "AA_API_KEY")
    assert (row["configured"], row["source"], row["masked"], row["via_alias"]) == (True, "env", None, True)
    assert "mmmm" not in repr(api_keys.list_keys()) and aa_bench.api_key() == "aa-shell-alias-mmmmmmmmmmmm"
    with pytest.raises(ValueError, match="Unknown key name"):
        api_keys.set_keys({"ARTIFICIAL_ANALYSIS_API_KEY": "x" * 12})


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t")


def test_slots_read_the_raw_catalog_rows(tmp_path, monkeypatch):
    """슬롯은 `models.json` 원본 행의 세 칸(`id` · `provider` · `api.api_key_env`)에서 나온다(S19) — 가용성 계산
    (`storage.list_models`)을 지나지 않는다. 모양이 어긋난 행은 건너뛰고, 목록이 아닌 파일은 예외다(허용 목록을 조용히 줄이지 않는다)."""
    reg = tmp_path / "registry"
    reg.mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)

    def _no_availability_pass():
        raise AssertionError("slots() must not go through the availability pass")

    monkeypatch.setattr(storage, "list_models", _no_availability_pass)
    (reg / "models.json").write_text(json.dumps([
        {"id": "x-api", "interface": "api", "provider": "xai",
         "api": {"format": "openai_compat", "api_key_env": "XAI_API_KEY"}},
        {"id": "x-cli", "interface": "cli", "provider": "xai", "command": "grok"},
        {"interface": "api", "api": {"api_key_env": "GHOST_API_KEY"}},      # id 없음
        "not a row",
    ]), encoding="utf-8")
    got = {s["env"]: s for s in api_keys.slots()}
    assert set(got) == {"XAI_API_KEY", "AA_API_KEY"}
    assert got["XAI_API_KEY"]["label"] == "xAI" and got["XAI_API_KEY"]["models"] == ["x-api"]
    (reg / "models.json").write_text(json.dumps({"x-api": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="not a list"):
        api_keys.slots()


async def test_saving_a_key_never_probes_the_clis(env_root, monkeypatch):
    """키 저장(`PUT /api/settings/api-keys` — `set_keys` 뒤 `list_keys`)은 CLI 를 판정하지 않는다(S19 — S17 에서 넘어온 새 설치의 저장 지연).

    예전 길은 `slots()` → `storage.list_models()`(CLI 판정 · 인증 프로브) → `clear_cache()`(프로브 캐시까지) → 라우트의 `list_keys()` →
    다시 전부였다 — 새 설치에서 10~30초. 시간이 아니라 "부르지 않는다" 로 잠근다. 저장 뒤에는 가용성 판정만 잊는다: 방금 넣은 키의
    모델은 15초짜리 판정을 기다리지 않고, 로그인 프로브 캐시와 그 세대는 남는다(프로브는 `clean_env` 로 돌아 키를 못 본다)."""
    calls: list[str] = []

    def _forbidden(name):
        def _call(*_args, **_kwargs):
            calls.append(name)
            raise AssertionError(f"the key save path must not call {name}")
        return _call

    monkeypatch.setattr(storage, "list_models", _forbidden("storage.list_models"))
    monkeypatch.setattr(availability, "enrich_models", _forbidden("availability.enrich_models"))
    monkeypatch.setattr(availability, "auth_probe_state", _forbidden("availability.auth_probe_state"))
    monkeypatch.setattr(availability, "_run_auth_probe", _forbidden("availability._run_auth_probe"))
    xai = {"id": "xai-key-test", "interface": "api", "provider": "xai",
           "api": {"format": "openai_compat", "base_url": "https://api.x.ai/v1", "model": "m", "api_key_env": "XAI_API_KEY"}}
    # 15초 판정 캐시에 든다 — 저장이 이것을 잊지 않으면 방금 넣은 키의 모델이 15초 동안 꺼져 보인다
    assert availability.check_availability(xai) == (False, "No API key (add XAI_API_KEY in Settings › API keys)")
    signed_in = (time.monotonic(), True, "")
    monkeypatch.setitem(availability._probe_cache, "grok-cli", signed_in)       # 카드가 채워 둔 로그인 캐시
    generation = availability._probe_generation

    async with _client() as c:
        r = await c.put("/api/settings/api-keys", json={"keys": {"XAI_API_KEY": "xai-saved-fixture-1234"}})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["XAI_API_KEY"]
    assert next(k for k in r.json()["keys"] if k["env"] == "XAI_API_KEY")["configured"] is True
    assert calls == []
    assert availability._probe_cache.get("grok-cli") == signed_in and availability._probe_generation == generation
    assert availability.check_availability(xai) == (True, "API available")


@pytest.mark.parametrize("enforced", [True, False])
async def test_the_key_list_says_whether_the_os_enforces_owner_only_files(env_root, monkeypatch, enforced):
    """`GET /api/settings/api-keys` 는 이 OS 가 파일 권한 600 을 실제로 강제하는지 싣는다(S19) — 화면은 그 값이 참일 때만
    `owner-read only (600)` 을 적는다. Windows 체크아웃(이 기계의 상주)에서는 chmod 가 ACL 을 안 바꿔 그 문구가 거짓이었다."""
    monkeypatch.setattr(hostpath, "FILE_MODE_IS_ENFORCED", enforced)
    async with _client() as c:
        r = await c.get("/api/settings/api-keys")
    assert r.status_code == 200
    body = r.json()
    assert body["file_mode_enforced"] is enforced
    assert body["env_path"] == str(env_root)
    assert {k["env"] for k in body["keys"]} >= {"XAI_API_KEY", "AA_API_KEY"}



def test_the_list_reads_each_value_and_its_source_as_one_pair(env_root, monkeypatch):
    """목록도 키마다 값과 출처를 `provider_keys.process_copy` 한 짝으로 읽는다(#293 리뷰) — 짝이 키링이라고 하면 출처는 `keyring` 이고 꼬리가 없다."""
    from backend import provider_keys

    real = provider_keys.process_copy
    monkeypatch.setattr(provider_keys, "process_copy",
                        lambda name, **kw: ("keyring-value-not-real-wxyz", True) if name == "SAKANA_API_KEY" else real(name, **kw))
    row = next(r for r in api_keys.list_keys() if r["env"] == "SAKANA_API_KEY")
    assert (row["configured"], row["source"], row["masked"]) == (True, "keyring", None)
