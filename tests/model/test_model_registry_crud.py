"""사용자 등록 모델(D62) — 외부 에이전트를 화면에서 붙이는 경로.

핵심 계약:
  1) 내장 카탈로그는 API 로 못 고치고 못 지운다(폼 하나가 벤더 엔트리를 망가뜨리지 않게).
  2) 등록 시점 검증이 tests/test_registry_invariants.py 의 불변식을 미리 건다
     — 안 그러면 UI 로 넣은 엔트리 하나가 리포 테스트를 깨뜨린다.
  3) 저장은 원자적이다(레지스트리는 매 list_models 마다 읽힌다).
"""
from __future__ import annotations

import json
import os

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_seed_roster


HERMES = {
    "id": "hermes-test", "interface": "cli", "adapter": "external", "command": "hermes",
    "cli_model": "claude-sonnet-4-6", "submodels": ["claude-sonnet-4-6"],
    "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "output": "text"},
}
HTTP_ENTRY = {
    "id": "local-http", "interface": "api",
    "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:9/v1",
            "api_key_env": None, "model": "m1"},
    "submodels": ["m1"],
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path

    real = REPO_ROOT / "registry"
    shutil.copytree(real, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return create_app()


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


# ── 검증 ────────────────────────────────────────────────────────────
def test_validate_accepts_both_shapes():
    assert storage.validate_model_entry(HERMES) == []
    assert storage.validate_model_entry(HTTP_ENTRY) == []


@pytest.mark.parametrize("patch,expect", [
    ({"id": ""}, "id"),
    ({"interface": "grpc"}, "interface"),
    ({"adapter": "nope"}, "adapter"),
    ({"command": ""}, "command"),
    ({"cli": {"args": ["-p"], "output": "text"}}, "{prompt}"),
])
def test_validate_rejects_broken_declarations(patch, expect):
    errs = storage.validate_model_entry({**HERMES, **patch})
    assert errs and any(expect in e for e in errs), errs


def test_stdin_mode_does_not_need_prompt_placeholder():
    entry = {**HERMES, "cli": {"args": ["--profile", "personal", "-z", "-"], "stdin": True, "output": "text"}}
    assert storage.validate_model_entry(entry) == []


def test_default_model_is_required_and_must_be_in_submodels():
    """리포 불변식(test_default_model_is_in_submodels)을 등록 시점에 미리 건다."""
    no_default = {k: v for k, v in HERMES.items() if k != "cli_model"}
    assert any("no default model" in e for e in storage.validate_model_entry(no_default))
    mismatched = {**HERMES, "submodels": ["다른것"]}
    assert any("is not in submodels" in e for e in storage.validate_model_entry(mismatched))


# ── 저장·삭제 ───────────────────────────────────────────────────────
def test_save_marks_source_user_and_strips_computed_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "reg")
    (tmp_path / "reg").mkdir()
    (tmp_path / "reg" / "models.json").write_text("[]", encoding="utf-8")
    row = storage.save_model({**HERMES, "available": True, "availability_reason": "x"})
    assert row["source"] == "user"
    assert "available" not in row and "availability_reason" not in row
    # 공통 필드가 기본값으로 채워진다
    for k in ("provider", "tier", "strengths", "supports_session", "agentic", "submodels"):
        assert k in row


def test_builtin_entries_are_not_editable_or_deletable(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "reg")
    (tmp_path / "reg").mkdir()
    (tmp_path / "reg" / "models.json").write_text(
        json.dumps([{"id": "claude-code", "interface": "cli", "command": "claude"}]),
        encoding="utf-8")
    with pytest.raises(ValueError, match="built-in"):
        storage.save_model({**HERMES, "id": "claude-code"})
    with pytest.raises(ValueError, match="built-in"):
        storage.delete_model("claude-code")


def test_save_is_idempotent_update(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "reg")
    (tmp_path / "reg").mkdir()
    (tmp_path / "reg" / "models.json").write_text("[]", encoding="utf-8")
    storage.save_model(HERMES)
    storage.save_model({**HERMES, "notes": "두 번째"})
    models = json.loads((tmp_path / "reg" / "models.json").read_text(encoding="utf-8"))
    rows = [m for m in models if m["id"] == HERMES["id"]]
    assert len(rows) == 1 and rows[0]["notes"] == "두 번째"


# 캐릭터 슬롯(`sprite_seq`)은 D118 에서 화면과 함께 걷혔다 — 서버가 번호를 매기지도, 폼 값을 저장하지도 않는다.
def test_save_model_no_longer_assigns_or_keeps_a_sprite_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "reg")
    (tmp_path / "reg").mkdir()
    (tmp_path / "reg" / "models.json").write_text("[]", encoding="utf-8")
    saved = storage.save_model({**HERMES, "id": "ext-0", "sprite_seq": 7})
    assert "sprite_seq" not in saved
    assert all("sprite_seq" not in m for m in storage.list_models() if m["id"] == "ext-0")


def test_delete_unknown_raises_keyerror(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "reg")
    (tmp_path / "reg").mkdir()
    (tmp_path / "reg" / "models.json").write_text("[]", encoding="utf-8")
    with pytest.raises(KeyError):
        storage.delete_model("nope")


# ── API ─────────────────────────────────────────────────────────────
async def test_register_then_appears_in_catalog_then_delete(app):
    async with await _c(app) as c:
        r = await c.post("/api/registry/models", json=HERMES)
        assert r.status_code == 200, r.text
        assert r.json()["source"] == "user"

        models = (await c.get("/api/registry/models")).json()
        row = next((m for m in models if m["id"] == HERMES["id"]), None)
        assert row is not None
        # 어댑터가 있으므로 '어댑터 미구현' 이 아니라 설치/인증 판정까지 간다
        assert "adapter not implemented" not in (row.get("availability_reason") or "")

        assert (await c.delete(f"/api/registry/models/{HERMES['id']}")).status_code == 200
        after = (await c.get("/api/registry/models")).json()
        assert all(m["id"] != HERMES["id"] for m in after)


async def test_register_rejects_broken_entry_with_400(app):
    async with await _c(app) as c:
        r = await c.post("/api/registry/models", json={**HERMES, "cli": {"args": ["-p"]}})
        assert r.status_code == 400 and "{prompt}" in r.json()["detail"]


async def test_delete_builtin_is_400(app):
    async with await _c(app) as c:
        r = await c.delete("/api/registry/models/claude-code")
        assert r.status_code == 400 and "built-in" in r.json()["detail"]


async def test_probe_reports_validation_errors_without_running(app):
    async with await _c(app) as c:
        r = await c.post("/api/registry/models/probe", json={**HERMES, "command": ""})
        body = r.json()
        assert r.status_code == 200 and body["ok"] is False and body["stage"] == "validate"


async def test_probe_surfaces_call_failure(app, monkeypatch):
    """붙지 않는 엔드포인트는 '연결 안 됨'으로 돌아와야 한다 — 저장 전에 알 수 있게."""
    async with await _c(app) as c:
        r = await c.post("/api/registry/models/probe", json=HTTP_ENTRY)
        body = r.json()
        assert r.status_code == 200 and body["ok"] is False and body["error"]


# ── S10 build-canvas — set_submodels 는 한 칸만 쓰고 불변식을 지킨다 ───────────────────────
def test_set_submodels_writes_one_key_and_keeps_the_invariants(tmp_path, monkeypatch):
    import json

    from backend import storage

    rd = tmp_path / "registry"
    rd.mkdir()
    entry = {"id": "antigravity", "interface": "cli", "command": "agy", "cli_model": "Gemini 3.6 Flash (High)",
             "submodels": ["Gemini 3.6 Flash (High)", "Gemini 3.6 Flash (Low)"], "source": "builtin",
             "notes": "keep", "retire_after": {"Gemini 3.5 Flash (High)": "2026-01-01"}}
    (rd / "models.json").write_text(json.dumps([entry]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    row = storage.set_submodels("antigravity", ["Gemini 3.8 Flash (High)", "Gemini 3.6 Flash (High)", "Gemini 3.6 Flash (High)"])
    assert row["submodels"] == ["Gemini 3.8 Flash (High)", "Gemini 3.6 Flash (High)"] and row["notes"] == "keep"
    assert row["source"] == "builtin", "내장 편의 다른 칸은 그대로다 — save_model 이 아니다"
    on_disk = json.loads((rd / "models.json").read_text(encoding="utf-8"))[0]
    assert on_disk["submodels"] == row["submodels"]
    # 기본 모델이 목록에 없으면 파일에 손대지 않는다
    import pytest

    with pytest.raises(ValueError):
        storage.set_submodels("antigravity", ["gemini-3.8-flash-high"])
    with pytest.raises(ValueError):
        storage.set_submodels("antigravity", ["Gemini 3.6 Flash (High)", "Gemini 3.5 Flash (High)"])   # 은퇴 모델이 다시 온다
    assert json.loads((rd / "models.json").read_text(encoding="utf-8"))[0]["submodels"] == row["submodels"]
    with pytest.raises(KeyError):
        storage.set_submodels("nowhere", ["x"])


def test_set_submodels_drops_successor_marks_for_names_the_cli_no_longer_lists(tmp_path, monkeypatch):
    """새로 고침은 벤더 CLI 가 말한 목록을 옮겨 적는다 - 목록은 플랜마다 달라 같은 이름이 어느 계정에는 없다. 사라진 이름이 낀 `superseded_by`
    행이 그 목록을 막아서면 안 된다(2026-10-19 agy 카탈로그가 이 계정의 13줄 목록을 거절당했다). 남은 이름끼리의 행은 그대로다."""
    import json

    from backend import storage

    rd = tmp_path / "registry"
    rd.mkdir()
    entry = {"id": "antigravity", "interface": "cli", "command": "agy", "cli_model": "B (High)", "source": "builtin",
             "submodels": ["A (High)", "B (High)", "C (High)", "D (High)"],
             "superseded_by": {"A (High)": "B (High)", "C (High)": "D (High)"}}
    (rd / "models.json").write_text(json.dumps([entry]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)

    row = storage.set_submodels("antigravity", ["B (High)", "C (High)", "D (High)"])      # A 가 사라졌다
    assert row["superseded_by"] == {"C (High)": "D (High)"}
    assert storage.validate_model_entry(row) == []
    assert json.loads((rd / "models.json").read_text(encoding="utf-8"))[0]["superseded_by"] == {"C (High)": "D (High)"}

    row = storage.set_submodels("antigravity", ["B (High)", "C (High)"])                  # 새 빌드 D 가 사라졌다 - 가리킬 곳이 없다
    assert "superseded_by" not in row and list(row)[:3] == ["id", "interface", "command"]
    assert "superseded_by" not in json.loads((rd / "models.json").read_text(encoding="utf-8"))[0]

    # 값이 있는 선언은 그대로 거절한다 - 표지만 정리한다
    kept = {**entry, "submodel_efforts": {"A (High)": ["high"]}}
    (rd / "models.json").write_text(json.dumps([kept]), encoding="utf-8")
    with pytest.raises(ValueError, match="submodel_efforts 'A \\(High\\)' is not in submodels"):
        storage.set_submodels("antigravity", ["B (High)", "C (High)", "D (High)"])
    assert json.loads((rd / "models.json").read_text(encoding="utf-8"))[0] == kept


def test_refresh_models_writes_the_rows_this_account_lists(app):
    """실제 카탈로그 사본의 agy 행 - 목록으로 새로 고치면 쓰여야 한다. 기본
    `Gemini 4 Hydrogen (High)` 는 그 안에 있고, 목록에 없는 이름(3.7 Flash)을 가리키던 대체 표지는 같이 빠진다.
    목록은 `agy models`(agy 1.5.21, 2026-12-13)가 낸 스무 줄이다. 은퇴한 이름을 아직 내는 옛 CLI 의 목록은 쓰지 않는다 - 파일은 그대로다."""
    listed = ["Gemini 4 Neon (High)", "Gemini 4 Neon (XHigh)", "Gemini 4 Neon (Medium)", "Gemini 4 Neon (Low)",
              "Gemini 4 Carbon (Medium)", "Gemini 4 Carbon (High)", "Gemini 4 Carbon (Low)",
              "Gemini 4 Hydrogen (High)", "Gemini 4 Hydrogen (XHigh)", "Gemini 4 Hydrogen (Medium)", "Gemini 4 Hydrogen (Low)",
              "Orchestrator (Neon)", "Orchestrator (Carbon)", "Orchestrator (Argon)",
              "Claude Opus 5.5 (Low)", "Claude Opus 5.5 (Medium)", "Claude Opus 5.5 (High)",
              "Claude Sonnet 5.5 (Low)", "Claude Sonnet 5.5 (Medium)", "Claude Sonnet 5.5 (High)"]
    row = storage.set_submodels("antigravity", listed)
    assert row["submodels"] == listed and row["cli_model"] == "Gemini 4 Hydrogen (High)"
    assert "superseded_by" not in row
    assert storage.validate_model_entry(row) == []
    with pytest.raises(ValueError, match=r"retiring model 'GPT-OSS 120B \(Medium\)' is still in submodels"):
        storage.set_submodels("antigravity", [*listed, "GPT-OSS 120B (Medium)"])
    assert next(r for r in storage.read_model_rows() if r["id"] == "antigravity")["submodels"] == listed


def test_set_submodels_on_codex_accepts_gpt_6_1_sol_and_blocks_retired_gpt_5_5(app):
    """실제 카탈로그 사본의 codex 행에서 gpt-6.1-sol 갱신은 통과하고, retire_after 로 옮긴 gpt-5.5 의 재유입은 막는다."""
    import pytest

    from backend import model_catalog

    raw = storage.set_submodels("codex", ["gpt-6.3-astra", "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6.1-terra"])
    assert raw["submodels"][:2] == ["gpt-6.3-astra", "gpt-6.1-sol"] and "submodel_efforts" not in raw      # 파일에는 고정한 목록만 — 강도는 카탈로그가 채운다
    updated = model_catalog.project_row(raw)
    assert updated["submodel_efforts"]["gpt-6.1-sol"] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    with pytest.raises(ValueError, match="retiring model 'gpt-5.5' is still in submodels"):
        storage.set_submodels("codex", ["gpt-6.3-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-5.5"])
    # 기본 모델(2026-12-13 부터 gpt-6.3-astra)이 빠진 목록은 쓰지 않는다 - 픽커의 기본 표시와 실제 실행이 갈라지기 때문이다
    with pytest.raises(ValueError, match="default model 'gpt-6.3-astra' is not in submodels"):
        storage.set_submodels("codex", ["gpt-6.1-sol", "gpt-6-astra"])



def test_validate_checks_the_per_submodel_marks_the_design_tool_reads():
    """`billing_notes`·`superseded_by` 는 서브모델 이름으로 읽힌다 — 목록 밖의 이름·빈 문구·사슬은 등록 시점에 막는다."""
    base = {**HERMES, "submodels": ["old", "new", "newer"], "cli_model": "new"}
    assert storage.validate_model_entry({**base, "billing_notes": {"new": "usage credits"}, "superseded_by": {"old": "new"}}) == []
    bad = storage.validate_model_entry({**base, "billing_notes": {"ghost": "x", "new": " "}, "superseded_by": {"ghost": "new"}})
    assert any("billing_notes 'ghost' is not in submodels" in e for e in bad)
    assert any("billing_notes 'new' must be a non-empty string" in e for e in bad)
    assert any("superseded_by 'ghost' is not in submodels" in e for e in bad)
    assert any("not in submodels" in e for e in storage.validate_model_entry({**base, "superseded_by": {"old": "gone"}}))
    for chain in ({"old": "new", "new": "newer"}, {"old": "old"}):
        assert any("no self reference, no chains" in e for e in storage.validate_model_entry({**base, "superseded_by": chain})), chain
    assert any("must be an object" in e for e in storage.validate_model_entry({**base, "billing_notes": ["x"]}))


@pytest.mark.parametrize("bad_args", [
    ["-z", "{prompt}"],
    ["--profile", "{prompt}"],
    ["--profile", "default", "-z", "{prompt}"],
    ["--profile=", "-z", "{prompt}"],
])
def test_hermes_command_requires_explicit_profile_no_silent_default(bad_args):
    entry = {**HERMES, "cli": {"args": bad_args, "output": "text"}}
    errs = storage.validate_model_entry(entry)
    assert any("explicit profile" in e for e in errs), errs


@pytest.mark.parametrize("good_cli", [
    {"args": ["--profile", "personal", "-z", "{prompt}"], "output": "text"},
    {"args": ["-p", "jason", "-z", "{prompt}"], "output": "text"},
    {"args": ["--profile=ops-bot", "-z", "{prompt}"], "output": "text"},
    {"args": ["-z", "{prompt}"], "env": {"HERMES_HOME": "/home/u/.hermes/profiles/personal"}, "output": "text"},
])
def test_hermes_command_accepts_explicit_profile_forms(good_cli):
    assert storage.validate_model_entry({**HERMES, "cli": good_cli}) == []


@needs_seed_roster
async def test_hermes_display_name_is_consistent_across_registration_paths(app):
    from backend import roster
    from backend.hermes_import import service as hermes_service

    # 1) 기존 로스터 항목(registry/roster/hermes.json — personal/Jason)
    existing = roster.get_agent("hermes")
    assert existing is not None and existing["name"] == "Hermes · personal"

    # 2) Hermes import 경로
    imported = hermes_service.manifest({
        "id": "abcdef0123456789abcdef01",
        "profile": "personal",
        "host": "native",
        "command": "hermes",
        "home": "/home/u/.hermes/profiles/personal",
    })
    assert imported["name"] == "Hermes · personal"

    # 3) Command 폼 등록 경로 (POST /api/registry/models)
    form_entry = {
        **HERMES,
        "id": "hermes-jason",
        "cli": {"args": ["--profile", "jason", "-z", "{prompt}"], "output": "text"},
    }
    async with await _c(app) as c:
        r = await c.post("/api/registry/models", json=form_entry)
        assert r.status_code == 200, r.text
        saved_model = r.json()
        assert saved_model["name"] == "Hermes · jason"

        roster_doc = roster.get_agent("hermes-jason")
        assert roster_doc is not None and roster_doc["name"] == "Hermes · jason"

        # 프로필 없이 저장 시 거절(400)
        no_prof = {**HERMES, "id": "hermes-noprof", "cli": {"args": ["-z", "{prompt}"], "output": "text"}}
        r_bad = await c.post("/api/registry/models", json=no_prof)
        assert r_bad.status_code == 400 and "explicit profile" in r_bad.json()["detail"]

    # 4) 의도적으로 사용자가 직접 붙인 별칭은 덮어쓰지 않는다
    assert roster.hermes_display_name("personal", "Hermes", "hermes") == "Hermes · personal"
    assert roster.hermes_display_name("personal", "Hermes (personal)", "hermes-personal") == "Hermes · personal"
    assert roster.hermes_display_name("personal", "Jason Custom", "hermes") == "Jason Custom"


async def test_hermes_health_check_verifies_binary_profile_config_and_gateway_without_paid_call(app, tmp_path, monkeypatch):
    from backend import roster
    import backend.executor.adapters as adapters_mod

    # 유료 모델 어댑터가 호출되면 즉시 실패시킨다
    monkeypatch.setattr(adapters_mod, "build_adapter", lambda *a, **kw: pytest.fail("Hermes probe must not build or call a paid model adapter"))

    fake_bin = tmp_path / "hermes.exe"
    fake_bin.write_text("binary", encoding="utf-8")
    hermes_root = tmp_path / "hermes_home"

    # 1) 바이너리 없음 -> stage == "binary"
    res = roster.check_hermes_health(HERMES, roots=[hermes_root], which=lambda _: None)
    assert res["ok"] is False and res["stage"] == "binary"

    # 2) 프로필 디렉터리 없음 -> stage == "profile"
    res = roster.check_hermes_health(HERMES, roots=[hermes_root], which=lambda _: str(fake_bin))
    assert res["ok"] is False and res["stage"] == "profile" and "personal" in res["error"]

    # 3) config.yaml 없음 -> stage == "config"
    prof_dir = hermes_root / "profiles" / "personal"
    prof_dir.mkdir(parents=True)
    res = roster.check_hermes_health(HERMES, roots=[hermes_root], which=lambda _: str(fake_bin))
    assert res["ok"] is False and res["stage"] == "config" and "config.yaml" in res["error"]

    # 4) 빈/깨진 config.yaml -> stage == "config"
    cfg_path = prof_dir / "config.yaml"
    cfg_path.write_text("# comment only\n", encoding="utf-8")
    res = roster.check_hermes_health(HERMES, roots=[hermes_root], which=lambda _: str(fake_bin))
    assert res["ok"] is False and res["stage"] == "config"

    # 5) 정상 config.yaml + 게이트웨이 미실행 -> stage == "gateway", ok == False
    cfg_path.write_text("model:\n  default: claude-sonnet-4-6\n  provider: anthropic\n", encoding="utf-8")
    res_down = roster.check_hermes_health(
        HERMES,
        roots=[hermes_root],
        which=lambda _: str(fake_bin),
        run_gateway=lambda b, p, d: {"ok": False, "returncode": 0, "output": "✗ Gateway is not running", "error": "✗ Gateway is not running"},
    )
    assert res_down["ok"] is False and res_down["stage"] == "gateway"
    assert "not running" in res_down["error"]

    # 6) 게이트웨이 정상 응답 -> ok == True, stage == "gateway", 모델 호출 0
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(hermes_root))
    monkeypatch.setattr(
        roster,
        "_run_hermes_gateway_status",
        lambda b, p, d, **kw: {"ok": True, "returncode": 0, "output": "✓ Gateway process running (PID: 12345)", "error": None},
    )
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda cmd: str(fake_bin))
    async with await _c(app) as c:
        r = await c.post("/api/registry/models/probe", json=HERMES)
        body = r.json()
        assert r.status_code == 200
        assert body["ok"] is True and body["stage"] == "gateway"
        assert "Hermes · personal" in body["text"]
        assert body["profile"] == "personal"
        assert body["command"] == "hermes --profile personal gateway status"


def test_external_agent_form_hermes_profile_helpers_and_markup():
    import os
    import shutil
    import subprocess
    from pathlib import Path

    form_jsx = (REPO_ROOT / "frontend" / "src" / "components" / "ExternalAgentForm.jsx").read_text(encoding="utf-8")
    assert 'data-testid="hermes-profile"' in form_jsx
    assert "withHermesProfileArgs" in form_jsx
    assert "Enter a Hermes profile" in form_jsx

    frontend = REPO_ROOT / "frontend"
    node_modules = frontend / "node_modules"
    if not (node_modules / "esbuild").exists() and len(REPO_ROOT.parents) >= 2:
        alt = REPO_ROOT.parents[1] / "nabla" / "frontend" / "node_modules"
        if (alt / "esbuild").exists():
            node_modules = alt
    if not shutil.which("node") or not (node_modules / "esbuild").exists():
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("frontend tools are not installed")

    script = r"""
const esbuild = require('esbuild')
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')
const Module = require('module')
const path = require('path')
const result = esbuild.buildSync({
  entryPoints: ['src/components/ExternalAgentForm.jsx'], bundle: true, write: false,
  platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react-dom'],
})
const filename = path.resolve('external-form-test.cjs')
const compiled = new Module(filename)
compiled.paths = Module._nodeModulePaths(process.env.NODE_PATH || process.cwd())
compiled._compile(result.outputFiles[0].text, filename)
const {
  default: ExternalAgentForm,
  isHermesCommand,
  hermesDisplayName,
  hermesProfileFromArgs,
  withHermesProfileArgs,
} = compiled.exports
const html = renderToStaticMarkup(React.createElement(ExternalAgentForm, { kind: 'cli' }))
process.stdout.write(JSON.stringify({
  html,
  isHermes: isHermesCommand('C:\\bin\\hermes.exe') && !isHermesCommand('openclaw'),
  displayName: hermesDisplayName('Personal'),
  argsSet: withHermesProfileArgs(['-z', '{prompt}'], 'personal'),
  argsReplaced: withHermesProfileArgs(['--profile', 'old', '-z', '{prompt}'], 'jason'),
  argsCleared: withHermesProfileArgs(['--profile', 'old', '-z', '{prompt}'], ''),
  parsed: hermesProfileFromArgs(['--profile', 'personal', '-z', '{prompt}']),
  parsedDefaultRejected: hermesProfileFromArgs(['--profile', 'default', '-z', '{prompt}']),
}))
"""
    env = dict(os.environ, NODE_PATH=str(node_modules))
    out = subprocess.run(["node", "-"], input=script, cwd=frontend, env=env,
                         capture_output=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    assert data["isHermes"] is True
    assert data["displayName"] == "Hermes · personal"
    assert data["argsSet"] == ["--profile", "personal", "-z", "{prompt}"]
    assert data["argsReplaced"] == ["--profile", "jason", "-z", "{prompt}"]
    assert data["argsCleared"] == ["-z", "{prompt}"]
    assert data["parsed"] == "personal"
    assert data["parsedDefaultRejected"] == ""
    assert 'data-testid="hermes-profile"' in data["html"]


def test_external_agent_form_keeps_only_what_the_chosen_model_can_do_and_drops_late_answers():
    """고른 모델의 능력만 싣고, 주소나 제공자를 바꾼 뒤 늦게 온 모델 목록은 버린다."""
    import json
    import os
    import shutil
    import subprocess

    frontend = REPO_ROOT / "frontend"
    node_modules = frontend / "node_modules"
    if not (node_modules / "esbuild").exists() and len(REPO_ROOT.parents) >= 2:
        alt = REPO_ROOT.parents[1] / "nabla" / "frontend" / "node_modules"
        if (alt / "esbuild").exists():
            node_modules = alt
    if not shutil.which("node") or not (node_modules / "esbuild").exists():
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("frontend tools are not installed")

    script = r"""
const esbuild = require('esbuild')
const Module = require('module')
const path = require('path')
const result = esbuild.buildSync({
  entryPoints: ['src/components/ExternalAgentForm.jsx'], bundle: true, write: false,
  platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react-dom'],
})
const filename = path.resolve('external-form-models-test.cjs')
const compiled = new Module(filename)
compiled.paths = Module._nodeModulePaths(process.env.NODE_PATH || process.cwd())
compiled._compile(result.outputFiles[0].text, filename)
const { applyModelSelection, isLoadResponseStale, canTriggerAutoLoad } = compiled.exports
const details = [
  { id: 'qwen3:8b', capabilities: ['completion', 'tools', 'thinking'], efforts: ['none', 'low', 'medium', 'high'] },
  { id: 'gemma3:4b', capabilities: ['completion', 'tools'], efforts: [] },
]
const list = ['qwen3:8b', 'gemma3:4b']
const e1 = { id: '', api: { base_url: 'http://127.0.0.1:11434/v1', model: '' }, submodels: [] }
applyModelSelection(e1, 'qwen3:8b', list, details)
const afterFirst = JSON.parse(JSON.stringify(e1))
applyModelSelection(e1, 'gemma3:4b', list, details, { idTouched: true })
const afterSecond = JSON.parse(JSON.stringify(e1))
const raceChecks = {
  freshSameAddress: isLoadResponseStale({
    askedPreset: 'local', currentPreset: 'local', startedSeq: 3, currentSeq: 3,
    requestedBaseUrl: 'http://127.0.0.1:11434/v1', currentBaseUrl: 'http://127.0.0.1:11434/v1',
  }),
  staleAddressChanged: isLoadResponseStale({
    askedPreset: 'local', currentPreset: 'local', startedSeq: 3, currentSeq: 3,
    requestedBaseUrl: 'http://127.0.0.1:11434/v1', currentBaseUrl: 'http://127.0.0.1:11435/v1',
  }),
  staleSeqChanged: isLoadResponseStale({
    askedPreset: 'local', currentPreset: 'local', startedSeq: 3, currentSeq: 4,
    requestedBaseUrl: 'http://127.0.0.1:11434/v1', currentBaseUrl: 'http://127.0.0.1:11434/v1',
  }),
  stalePresetSwitched: isLoadResponseStale({
    askedPreset: 'openai', currentPreset: 'local', startedSeq: 1, currentSeq: 1,
    requestedBaseUrl: 'https://api.openai.com/v1', currentBaseUrl: 'https://api.openai.com/v1',
  }),
  autoLoadAllowed: canTriggerAutoLoad({
    cancelled: false, askedPreset: 'openai', currentPreset: 'openai', startedSeq: 1, currentSeq: 1,
  }),
  autoLoadBlockedWhenCancelled: canTriggerAutoLoad({
    cancelled: true, askedPreset: 'openai', currentPreset: 'openai', startedSeq: 1, currentSeq: 1,
  }),
  autoLoadBlockedAfterPresetSwitch: canTriggerAutoLoad({
    cancelled: false, askedPreset: 'openai', currentPreset: 'local', startedSeq: 1, currentSeq: 2,
  }),
}
process.stdout.write(JSON.stringify({ afterFirst, afterSecond, raceChecks }))
"""
    env = dict(os.environ, NODE_PATH=str(node_modules))
    out = subprocess.run(["node", "-"], input=script, cwd=frontend, env=env,
                         capture_output=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    first, second = res["afterFirst"], res["afterSecond"]
    assert (first["id"], first["api"]["model"], first["submodels"]) == ("qwen3-8b", "qwen3:8b", ["qwen3:8b", "gemma3:4b"])
    assert first["efforts"] == ["none", "low", "medium", "high"]
    assert (second["id"], second["api"]["model"], second["capabilities"]) == ("qwen3-8b", "gemma3:4b", ["completion", "tools"])   # 손댄 id 는 따라가지 않는다
    assert "efforts" not in second
    assert res["raceChecks"] == {
        "freshSameAddress": False,
        "staleAddressChanged": True,
        "staleSeqChanged": True,
        "stalePresetSwitched": True,
        "autoLoadAllowed": True,
        "autoLoadBlockedWhenCancelled": False,
        "autoLoadBlockedAfterPresetSwitch": False,
    }
    form_src = (frontend / "src" / "components" / "ExternalAgentForm.jsx").read_text(encoding="utf-8")
    assert "queryAddressRef" in form_src and "baseUrlRef" not in form_src


def test_the_hermes_test_runs_the_typed_program_before_it_is_saved(tmp_path, monkeypatch):
    """저장하기 전에 되는지 보는 시험이다 - 경로를 적었으면 아직 등록하지 않았어도 바로 그 파일을, 이름만 적었으면 깔린 것을 잰다."""
    from backend import harness_catalog, roster

    installed, typed = tmp_path / "installed" / "hermes.exe", tmp_path / "custom" / "hermes.exe"
    typed.parent.mkdir()
    typed.write_text("program", encoding="utf-8")
    typed.chmod(0o755)
    found = harness_catalog.installed_path
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: str(installed) if cmd == "hermes" else found(cmd))
    monkeypatch.setattr(roster, "model_rows", lambda: [])

    def tested(command):
        answer = roster.check_hermes_health({**HERMES, "command": command}, roots=[tmp_path])
        return answer["stage"], answer["binary"]

    assert tested(str(typed)) == ("profile", str(typed))
    assert tested("hermes") == ("profile", str(installed))
    assert tested(str(tmp_path / "gone" / "hermes.exe")) == ("binary", None)            # 없는 자리를 깔린 다른 Hermes 로 재지 않는다


@pytest.mark.parametrize("place", ["share", "mapped drive"])
def test_the_hermes_test_never_opens_a_program_on_another_computer(tmp_path, monkeypatch, place):
    from backend import harness_catalog, roster
    from backend.accounts import store as accounts

    typed = tmp_path / "hermes.exe"
    typed.write_text("program", encoding="utf-8")
    monkeypatch.setattr(accounts, "_drive_is_remote", lambda path: place == "mapped drive")
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: pytest.fail(f"opened {cmd}"))
    command = str(typed) if place == "mapped drive" else r"\\server.example\tools\hermes.exe"
    assert roster.check_hermes_health({**HERMES, "command": command}, roots=[tmp_path])["stage"] == "binary"


@pytest.mark.skipif(os.name != "nt", reason="HERMES_HOME is looked up on this computer only when it is a Windows path")
def test_a_hermes_home_may_be_the_root_or_a_profile_folder(tmp_path):
    """`--profile` 로 고른 프로필은 `HERMES_HOME` 이 Hermes 의 집이든 어느 프로필 폴더든 그 집의 프로필 폴더다."""
    from backend import roster

    root, elsewhere = tmp_path / "Hermes", tmp_path / "usual"
    profile = root / "profiles" / "personal"
    profile.mkdir(parents=True)
    (elsewhere / "profiles" / "personal").mkdir(parents=True)
    for home in (root, profile, root / "profiles" / "other"):
        assert roster._resolve_hermes_profile_home("personal", env_home=str(home), roots=[elsewhere]) == (profile, profile)
    usual = elsewhere / "profiles" / "personal"
    for home in (str(tmp_path / "gone"), "~\\.hermes\\profiles\\personal"):             # 이 PC 에서 풀 수 없는 집은 늘 보던 자리에서 찾는다
        assert roster._resolve_hermes_profile_home("personal", env_home=home, roots=[elsewhere]) == (usual, usual)
    assert roster._resolve_hermes_profile_home("personal", env_home=r"\\server.example\Hermes", roots=[elsewhere])[0] is None


@pytest.mark.parametrize("stage", ["gateway", "config"])
def test_hermes_health_preserves_the_failure_stage_without_exception_details(tmp_path, monkeypatch, caplog, stage):
    from backend import roster

    profile = tmp_path / "profiles" / "personal"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("{}", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError("private diagnostic")

    if stage == "config":
        monkeypatch.setattr("backend.hermes_import.probe.config_summary", fail)
    monkeypatch.setattr("backend.executor.adapters.cli_common.run_sync", fail)
    with caplog.at_level("WARNING", logger="nabla.roster"):
        result = roster.check_hermes_health(HERMES, roots=[tmp_path], which=lambda _: "hermes")
    assert result["ok"] is False and result["stage"] == stage and result["error"]
    assert "private diagnostic" not in str(result) and "private diagnostic" in caplog.text      # 까닭은 서버 로그에 남는다


def test_hermes_gateway_probe_uses_the_shared_cli_launcher(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend import roster
    from backend.executor.adapters import cli_common

    def fake(args, *, timeout, env):
        assert args == ["hermes", "--profile", "personal", "gateway", "status"]
        assert env["HERMES_HOME"] == str(tmp_path)
        return SimpleNamespace(returncode=0, stdout="running", stderr="")

    monkeypatch.setattr(cli_common, "run_sync", fake)
    assert roster._run_hermes_gateway_status("hermes", "personal", tmp_path)["ok"]
