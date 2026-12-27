"""로스터 가져오기의 신뢰 검토 — 번들(2차 감사 V2-S-5)과 같은 규칙(2026-09-27).

`POST /api/registry/roster/import`(Del › Agents › Add agent › Found on this machine 의 **Add**)와 자동 등록 `adopt-all` 은 하네스
카탈로그(`registry/harnesses.json`)의 실측 argv(`headless`)로 `models.json` 행을 새로 만든다 — 이 기계에 새로 생기는 실행 선언이다.
예전엔 미리보기가 없었고 그 행은 곧바로 켜져, 사람이 argv 를 한 번도 보지 않은 채 팀·채팅이 그 명령을 띄울 수 있었다(자동 등록은
화면이 탭에 들어올 때 사람 없이 돈다). 카탈로그는 Orca 번들에서 떠 온 것과 다른 기계의 프로브 기록이 git 으로 섞여 드는 파일이다.

지금: `dry_run` 이 `risks.models`(번들과 같은 모양 — `storage.model_declaration`)·`needs_review` 를 보여 주고 아무것도 안 쓴다.
`confirm` 없이 들이면 새 행은 꺼진 채(`available: false`·`harness_catalog.DISABLED_REASON`) 들어와 실행 프리플라이트가 막고,
폼 저장이 켠다. 이미 있는 실행 선언(내장 어댑터·폼 등록)을 가리키는 편과 `launch` 만의 pty 편은 새 선언이 없어 검토가 필요 없다.

실기계를 안 읽는다 — `shutil.which` 와 registry 뿌리를 갈아끼운다(`test_harness_catalog.py` 와 같은 틀).
"""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.human_api
from httpx import ASGITransport, AsyncClient

from backend import availability, roster, storage
from backend import harness_catalog as hc

ROWS = [
    # 내장 어댑터가 있는 벤더 CLI — models.json 의 `command` 로 조인된다(새 선언 없음)
    {"id": "claude", "name": "Claude", "detect": "claude", "launch": ["claude"],
     "inject": "argv", "orca_hosted": False, "headless": None, "measured": False},
    # 프로브가 argv 를 실측했다 — Add 하면 이 argv 로 models.json 행이 **새로** 생긴다
    {"id": "measured-one", "name": "Measured", "detect": "measured-one", "launch": ["measured-one"],
     "inject": "argv", "orca_hosted": False, "headless": ["measured-one", "run", "--yes", "{prompt}"],
     "measured": True, "measured_on": "2026-09-27"},
    # 실측 전 — pty 로만 들어온다(자동 등록)
    {"id": "ghostly", "name": "Ghostly", "detect": "ghostly", "launch": ["ghostly"],
     "inject": "stdin-after-start", "orca_hosted": False, "headless": None, "measured": False},
]
INSTALLED = {"claude": "/bin/claude", "measured-one": "/bin/measured-one", "ghostly": "/bin/ghostly"}
BUILTIN = {"id": "claude-code", "provider": "anthropic", "interface": "cli", "command": "claude",
           "cli_model": "claude-opus-5", "submodels": ["claude-opus-5"], "tier": "frontier", "agentic": True}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text(json.dumps([BUILTIN]), encoding="utf-8")
    (d / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": ROWS}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    monkeypatch.setattr(hc.shutil, "which", lambda n: INSTALLED.get(n))
    monkeypatch.setattr(hc.hostpath, "resolve_exe", lambda n: n)
    availability.clear_cache()
    return d


def _rows(reg) -> dict:
    return {m["id"]: m for m in json.loads((reg / "models.json").read_text(encoding="utf-8"))}


def _team_using(model_id: str) -> dict:
    return {"meta": {"id": "t", "name": "t", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": "n", "model": {"id": model_id}, "role_prompt": "x", "output_contract": "prose"}],
                      "edges": [], "parallel_groups": [], "final_output": "n"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


def test_dry_run_shows_the_command_it_would_register_and_writes_nothing(reg):
    before = (reg / "models.json").read_text(encoding="utf-8")
    probe = hc.import_harness("measured-one", dry_run=True)
    assert probe["dry_run"] is True and probe["needs_review"] is True and probe["confirmed"] is False
    [decl] = probe["risks"]["models"]
    assert decl["id"] == "measured-one" and decl["command"] == "measured-one"
    assert decl["cli"]["args"] == ["run", "--yes", "{prompt}"]            # 사람이 읽을 argv 그대로
    assert probe["agent"]["engine"] == {"model_id": "measured-one"}       # 들일 manifest 초안
    assert (reg / "models.json").read_text(encoding="utf-8") == before, "dry_run wrote models.json"
    assert roster.list_agents() == [], "dry_run wrote a roster manifest"


def test_an_unconfirmed_import_brings_the_new_model_in_disabled(reg):
    res = hc.import_harness("measured-one")
    assert res["confirmed"] is False and res["disabled_models"] == ["measured-one"]
    assert res["agent"]["id"] == "measured-one" and roster.exists("measured-one")
    row = _rows(reg)["measured-one"]
    assert row["available"] is False and row["unavailable_reason"] == hc.DISABLED_REASON
    assert row["cli"]["args"] == ["run", "--yes", "{prompt}"]               # 선언 자체는 검토할 수 있게 남는다
    assert any("added disabled" in w for w in res["warnings"])
    listed = {m["id"]: m for m in storage.list_models()}
    assert listed["measured-one"]["available"] is False
    assert listed["measured-one"]["availability_reason"] == hc.DISABLED_REASON
    # 실행 프리플라이트(runs_api·cli 가 부르는 같은 함수)가 그 모델을 쓰는 팀을 막는다
    blocked = availability.unavailable_models_in(_team_using("measured-one"), list(listed.values()))
    assert any("measured-one" in b for b in blocked)


def test_a_confirmed_import_keeps_the_declaration_on(reg):
    res = hc.import_harness("measured-one", confirm=True)
    assert res["confirmed"] is True and res["disabled_models"] == [] and res["needs_review"] is True
    row = _rows(reg)["measured-one"]
    assert "available" not in row and "unavailable_reason" not in row


def test_saving_the_model_in_the_form_is_what_enables_it(reg):
    hc.import_harness("measured-one")
    saved = storage.save_model(_rows(reg)["measured-one"])                 # 화면의 Review and enable 이 하는 저장
    assert "available" not in saved and "unavailable_reason" not in saved
    assert "available" not in _rows(reg)["measured-one"]


def test_pointing_at_an_existing_declaration_needs_no_review(reg):
    """내장 어댑터(`claude-code`)를 가리키는 Add 는 새 실행 선언이 없다 — 검토 창 없이 종전 그대로 들어온다."""
    probe = hc.import_harness("claude", dry_run=True)
    assert probe["needs_review"] is False and probe["risks"] == {"models": []}
    res = hc.import_harness("claude")
    assert res["disabled_models"] == [] and res["agent"]["engine"] == {"model_id": "claude-code"}
    assert _rows(reg)["claude-code"] == BUILTIN                              # 있던 행은 손대지 않는다


def test_auto_register_without_confirm_brings_new_declarations_in_disabled(reg):
    """자동 등록(D110)은 사람 없이 돈다 — 확인이 없으니 새로 만든 모델은 꺼진 채, 나머지(있던 선언·pty)는 종전 그대로."""
    out = hc.adopt_all()
    assert {a["id"] for a in out["added"]} == {"claude", "measured-one", "ghostly"}
    assert out["disabled_models"] == ["measured-one"] and out["errors"] == []
    assert _rows(reg)["measured-one"]["available"] is False
    assert "ghostly" not in _rows(reg)                                       # pty 편은 모델 행을 안 만든다


def test_auto_register_with_confirm_keeps_them_on(reg):
    out = hc.adopt_all(confirm=True)
    assert out["disabled_models"] == [] and "available" not in _rows(reg)["measured-one"]


# ── 라우트 — `dry_run`·`confirm` 이 그대로 닿는다(JSON 참만) ─────────────────────
@pytest.fixture
async def client(reg):
    from backend.main import create_app

    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c


async def test_the_route_previews_without_writing(client, reg):
    r = await client.post("/api/registry/roster/import", json={"id": "measured-one", "dry_run": True})
    assert r.status_code == 200 and r.json()["needs_review"] is True and r.json()["dry_run"] is True
    assert "measured-one" not in _rows(reg) and not roster.exists("measured-one")


async def test_the_route_imports_disabled_unless_confirm_is_json_true(client, reg):
    r = await client.post("/api/registry/roster/import", json={"id": "measured-one", "confirm": "true"})   # 문자열은 확인이 아니다
    body = r.json()
    assert r.status_code == 200 and body["confirmed"] is False and body["disabled_models"] == ["measured-one"]
    assert body["agent"]["id"] == "measured-one"
    assert _rows(reg)["measured-one"]["unavailable_reason"] == hc.DISABLED_REASON


async def test_the_route_keeps_it_on_with_confirm(client, reg):
    r = await client.post("/api/registry/roster/import", json={"id": "measured-one", "confirm": True})
    assert r.status_code == 200 and r.json()["confirmed"] is True and r.json()["disabled_models"] == []
    assert "available" not in _rows(reg)["measured-one"]


async def test_the_auto_register_route_reports_what_it_turned_off(client, reg):
    r = await client.post("/api/registry/roster/adopt-all", json={})
    assert r.status_code == 200 and r.json()["disabled_models"] == ["measured-one"]


async def test_the_old_command_body_still_resolves(client, reg):
    """옛 계약 `{command}` 도 같은 검토를 지난다."""
    r = await client.post("/api/registry/roster/import", json={"command": "measured-one", "dry_run": True})
    assert r.status_code == 200 and r.json()["harness_id"] == "measured-one" and r.json()["needs_review"] is True


# ── Add 한 번이 곧 등록이다(D518) ─────────────────────────────────────────────
async def test_add_brings_an_unmeasured_cli_in_as_a_terminal_agent_without_calling_a_model(client, reg, monkeypatch):
    """예전 Add 는 실측 argv 가 없으면 400 을 받고 카탈로그 프로브(모델 호출)부터 돌렸다. `allow_pty: true` 면 앱이 열릴 때의
    자동 등록과 같은 문으로 터미널 편이 된다 — 새 실행 선언이 없으니 검토도 없다. 참은 JSON `true` 하나뿐이다."""
    from backend import harness_probe

    def no_model(*a, **kw):
        pytest.fail("Add must not run a probe")

    monkeypatch.setattr(harness_probe, "probe_agent_async", no_model)                # 남은 프로브 입구(Test)와
    monkeypatch.setattr(harness_probe, "run_cli", no_model)                          # 프로브가 CLI 를 띄우는 이음매
    r = await client.post("/api/registry/roster/import", json={"id": "ghostly", "dry_run": True})
    assert r.status_code == 400 and "probe it first" in r.json()["detail"]             # 묻지 않으면 예전 그대로
    r = await client.post("/api/registry/roster/import", json={"id": "ghostly", "dry_run": True, "allow_pty": "true"})
    assert r.status_code == 400                                                         # 문자열은 참이 아니다
    r = await client.post("/api/registry/roster/import", json={"id": "ghostly", "dry_run": True, "allow_pty": True})
    assert r.status_code == 200 and r.json()["needs_review"] is False and r.json()["agent"]["surface"] == "pty"
    assert not roster.exists("ghostly")                                                 # 미리보기는 쓰지 않는다
    r = await client.post("/api/registry/roster/import", json={"id": "ghostly", "allow_pty": True})
    body = r.json()
    assert r.status_code == 200 and body["agent"]["id"] == "ghostly" and body["disabled_models"] == []
    assert roster.get_agent("ghostly")["engine"] == {"command": "ghostly"}             # argv 를 짓지 않는다
    assert "ghostly" not in _rows(reg)                                                  # models.json 에 행을 만들지 않는다


async def test_a_second_add_of_the_same_cli_is_409_and_makes_no_copy(client, reg):
    """들인 직후 몇 초 동안 행이 `Ready` + Add 그대로라 두 번째 누름이 `claude-2` 를 만들었다(2026-10-28 실측)."""
    first = await client.post("/api/registry/roster/import", json={"id": "claude", "allow_pty": True})
    assert first.status_code == 200 and first.json()["agent"]["id"] == "claude"
    again = await client.post("/api/registry/roster/import", json={"id": "claude", "allow_pty": True})
    assert again.status_code == 409 and again.json()["detail"] == "Claude Code is already in your agents"   # 표시명 표(DISPLAY_NAMES)를 따른다
    preview = await client.post("/api/registry/roster/import", json={"id": "claude", "dry_run": True})
    assert preview.status_code == 409
    assert not roster.exists("claude-2")
    # 다중 계정 제공자(claude)는 같은 기본 폴더를 공유하는 두 번째 등록을 409 로 막고, 일반 CLI(ghostly)는 id 를 밝혀 추가할 수 있다
    named_claude = await client.post("/api/registry/roster/import", json={"id": "claude", "agent_id": "claude-work"})
    assert named_claude.status_code == 409 and named_claude.json()["detail"] == "This account is already connected."
    g1 = await client.post("/api/registry/roster/import", json={"id": "ghostly", "allow_pty": True})
    assert g1.status_code == 200 and g1.json()["agent"]["id"] == "ghostly"
    named = await client.post("/api/registry/roster/import", json={"id": "ghostly", "agent_id": "ghostly-work", "allow_pty": True})
    assert named.status_code == 200 and named.json()["agent"]["id"] == "ghostly-work"
