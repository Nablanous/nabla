"""로스터 상태·프로브 API — `/api/registry/roster/{id}/status` · `…/probe` (M1, D108).

여기서 잠그는 것은 셋이다. ① 경로가 `{agent_id}` 캐치올과 안 겹친다(세그먼트가 하나 더).
② 상태 셋(installed · logged_in · key)이 **따로** 나오고 값은 안 실린다.
③ 프로브 엔드포인트는 실 CLI 를 부르므로 여기서는 갈아끼운 것만 확인한다.
"""
from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from backend import roster_api
from backend.main import create_app


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from backend import storage

    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True,
         "auth_file": str(tmp_path / "claude-auth.json")},
        {"id": "delp", "interface": "cli", "adapter": "external", "command": "dsh",
         "cli": {"args": ["--profile", "headless", "{prompt}"], "output": "text"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    from backend import roster

    roster.save_agent({"id": "claude", "name": "Claude", "runtime": "cli",
                       "engine": {"model_id": "claude-code"}, "source": "user"})
    roster.save_agent({"id": "delp", "name": "Del", "runtime": "dsh",
                       "engine": {"model_id": "delp", "preset": "headless"}, "source": "user"})
    monkeypatch.setattr(roster_api.harness_catalog, "installed_path",
                        lambda c: f"/bin/{c}" if c == "claude" else None)
    return tmp_path


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_rename_in_place_refreshes_chat_and_rejects_bad_names(reg, client, monkeypatch):
    from backend import chat_engines, roster

    seen = []
    monkeypatch.setattr(chat_engines, "tell_engine", lambda: seen.append(roster.get_agent("claude")["name"]))
    path = "/api/registry/roster"
    original = (await client.get(path + "/claude")).json()
    saved = await client.post(path, json={**original, "name": "Reviewer", "description": "Checks changes"})
    assert saved.status_code == 200, saved.text
    assert seen == ["Reviewer"]
    assert roster.get_agent("claude")["description"] == "Checks changes"
    assert saved.json()["engine"] == original["engine"]
    for bad in ("  ", "x" * 81, "a\nb", "a\rb", "a\u2028b", "\u200b", "\u3164", "\u2800 \u115f"):
        invalid = await client.post(path, json={**saved.json(), "name": bad})
        assert invalid.status_code == 400 and "name" in invalid.text.lower()


async def test_registration_without_source_stays_editable_and_deletable(reg, client):
    """사용자 등록의 source 생략은 생성과 수정 모두 user다."""
    from backend import roster

    doc = {"id": "custom", "name": "Custom", "runtime": "cli",
           "engine": {"model_id": "claude-code"}}
    created = await client.post("/api/registry/roster", json=doc)
    assert created.status_code == 200, created.json()
    assert created.json()["source"] == "user"
    assert roster.get_agent("custom")["source"] == "user"

    updated = await client.post("/api/registry/roster", json={**doc, "name": "Updated"})
    assert updated.status_code == 200, updated.json()
    assert updated.json()["source"] == "user"
    assert roster.get_agent("custom")["name"] == "Updated"
    assert (await client.get("/api/registry/roster/custom")).json()["source"] == "user"

    deleted = await client.delete("/api/registry/roster/custom")
    assert deleted.status_code == 200, deleted.json()
    assert roster.get_agent("custom") is None


async def test_registration_cannot_claim_builtin_source(reg, client):
    """builtin은 출하 항목만 쓰며 사용자 요청으로 만들거나 승격할 수 없다."""
    from backend import roster

    doc = {"id": "custom", "name": "Custom", "runtime": "cli",
           "engine": {"model_id": "claude-code"}, "source": "builtin"}
    rejected = await client.post("/api/registry/roster", json=doc)
    assert rejected.status_code == 400, rejected.json()
    assert roster.get_agent("custom") is None

    created = await client.post("/api/registry/roster", json={**doc, "source": "user"})
    assert created.status_code == 200
    before = roster.get_agent("custom")
    rejected = await client.post("/api/registry/roster", json=doc)
    assert rejected.status_code == 400, rejected.json()
    assert roster.get_agent("custom") == before
    assert (await client.delete("/api/registry/roster/custom")).status_code == 200


@pytest.mark.parametrize("source", [None, "user", "builtin"])
async def test_registration_preserves_shipped_builtin_agents(reg, client, source):
    """API의 source 유무와 무관하게 출하 항목은 덮어쓰기·삭제를 거절한다."""
    shipped = {"id": "shipped", "name": "Shipped", "runtime": "cli",
               "engine": {"model_id": "claude-code"}, "source": "builtin"}
    path = reg / "registry" / "roster" / "shipped.json"
    path.write_text(json.dumps(shipped), encoding="utf-8", newline="\n")
    before = path.read_bytes()
    doc = {key: value for key, value in shipped.items() if key != "source"}
    doc["name"] = "Replacement"
    if source is not None:
        doc["source"] = source

    rejected = await client.post("/api/registry/roster", json=doc)
    assert rejected.status_code == 400, rejected.json()
    assert path.read_bytes() == before
    assert (await client.delete("/api/registry/roster/shipped")).status_code == 400
    assert path.read_bytes() == before
    fetched = await client.get("/api/registry/roster/shipped")
    assert fetched.status_code == 200
    assert fetched.json()["source"] == "builtin"
    assert fetched.json()["name"] == "Shipped"


async def test_status_is_three_separate_answers(reg, client):
    r = await client.get("/api/registry/roster/claude/status")
    assert r.status_code == 200, r.json()
    body = r.json()
    assert body["installed"] is True and body["path"] == "/bin/claude"
    # 화면의 읽기(D642 2차): 공식 상태 명령(conftest 가 봉인 - 실패)이 답을 못 받았으면 모름이다 - 파일 추측으로 로그아웃을 단정하지 않는다
    assert body["logged_in"] is None
    assert body["key"] == "not_needed", "구독 CLI 는 키를 안 쓴다"
    assert body["measured"] is False and body["last_probe"] is None
    # 그 자리에서 재는 확인(`?fresh=1`)도 같다(D864) - 자격을 OS 의 저장소에 둔 계정은 그 파일이 없다
    fresh = (await client.get("/api/registry/roster/claude/status?fresh=1")).json()
    assert fresh["logged_in"] is None


async def test_auth_file_alone_does_not_verify_account_uniqueness(reg, client):
    (reg / "claude-auth.json").write_text("{}", encoding="utf-8")
    r = await client.get("/api/registry/roster/claude/status?fresh=1")
    assert r.json()["snapshot"]["auth"]["status"] == "authenticated"
    assert r.json()["logged_in"] is None
    assert r.json()["uniqueness_verified"] is False
    assert r.json()["readiness"]["state"] != "ready"


async def test_a_dsh_agent_reports_its_key_by_name_never_by_value(reg, client):
    r = await client.get("/api/registry/roster/delp/status")
    body = r.json()
    assert body["installed"] is False
    assert body["key"] == "missing" and body["key_name"] == "DEEPSEEK_API_KEY"
    assert body["key_path"].endswith(".env")
    (reg / "dsh-home").mkdir(exist_ok=True)
    (reg / "dsh-home" / ".env").write_text("DEEPSEEK_API_KEY=sk-secret-value\n", encoding="utf-8")
    body = (await client.get("/api/registry/roster/delp/status")).json()
    assert body["key"] == "present"
    assert "sk-secret" not in json.dumps(body)


async def test_unknown_agent_is_404_on_both_routes(reg, client):
    assert (await client.get("/api/registry/roster/nope/status")).status_code == 404
    assert (await client.post("/api/registry/roster/nope/probe")).status_code == 404


async def test_probe_route_runs_the_probe_and_returns_its_verdict(reg, client, monkeypatch):
    from backend import harness_probe

    calls = []

    def fake(agent_id):
        calls.append(agent_id)
        return {"id": agent_id, "ok": True, "headless": {"args": ["-p", "{prompt}"]},
                "stream": None, "resume": None, "seconds": 1.0, "warnings": []}

    monkeypatch.setattr(harness_probe, "probe_agent", fake)
    r = await client.post("/api/registry/roster/claude/probe")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert calls == ["claude"]


async def test_probe_errors_become_400_not_500(reg, client, monkeypatch):
    from backend import harness_probe

    def boom(agent_id):
        raise harness_probe.ProbeError("Agent is unavailable. Install it and try again.")

    monkeypatch.setattr(harness_probe, "probe_agent", boom)
    r = await client.post("/api/registry/roster/claude/probe")
    assert r.status_code == 400 and "Agent is unavailable" in r.json()["detail"]

    def boom_path(agent_id):
        raise harness_probe.ProbeError("'C:/synthetic/missing-agent.exe' is not on PATH — install it first")

    monkeypatch.setattr(harness_probe, "probe_agent", boom_path)
    r2 = await client.post("/api/registry/roster/claude/probe")
    assert r2.status_code == 400
    assert r2.json()["detail"] == "Agent probe failed. Try again."
    assert "missing-agent.exe" not in r2.json()["detail"]


async def test_the_generic_roster_route_still_answers_the_plain_id(reg, client):
    """`/registry/roster/{agent_id}` 와 `…/{agent_id}/status` 는 세그먼트 수가 달라 안 겹친다."""
    r = await client.get("/api/registry/roster/claude")
    assert r.status_code == 200 and r.json()["id"] == "claude"


async def test_roster_list_carries_the_harness_join(reg, client):
    """`GET /registry/roster` 는 항목마다 `harness_id`·`harness_name` 을 얹는다(S1 node-edge-diet).

    조인은 pty 전송로의 `harness_row_for` 와 같다 — 로스터 id → 카탈로그 id → 명령 이름.
    카탈로그 행이 없는 dsh 에이전트는 둘 다 None 이다(화면이 폴백을 그린다).
    """
    (reg / "registry" / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude", "detect": "claude"},
    ]}), encoding="utf-8")
    r = await client.get("/api/registry/roster")
    assert r.status_code == 200, r.json()
    rows = {a["id"]: a for a in r.json()}
    assert rows["claude"]["harness_id"] == "claude" and rows["claude"]["harness_name"] == "Claude"
    assert rows["delp"]["harness_id"] is None and rows["delp"]["harness_name"] is None


async def test_adopt_all_fills_an_empty_roster_without_calling_a_model(reg, client, monkeypatch):
    """자동 등록(D110) — 스캔이 아는 사실만으로 로스터를 채운다. 과금 0.

    ⚠️ 이 기계에서는 자동 등록이 눈에 안 보인다(CLI 8종이 이미 다 등록돼 있다). 그래서
    로스터를 비운 tmp 레지스트리로 그 효과를 재현한다 — 실 `registry/roster/` 는 안 건드린다.
    """
    from backend import harness_catalog, harness_probe, roster

    for p in (reg / "registry" / "roster").glob("*.json"):
        p.unlink()
    (reg / "registry" / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude", "detect": "claude", "launch": ["claude"]},
        {"id": "ghostly", "name": "Ghostly", "detect": "ghostly", "launch": ["ghostly"]},
        {"id": "teams", "name": "Teams", "detect": "orca", "launch": [], "orca_hosted": True},
        {"id": "absent", "name": "Absent", "detect": "absent", "launch": ["absent"]},
    ]}), encoding="utf-8")
    monkeypatch.setattr(harness_catalog, "installed_path",
                        lambda c: f"/bin/{c}" if c in ("claude", "ghostly", "orca") else None)

    def boom(*a, **k):
        raise AssertionError("자동 등록이 프로브를 불렀다 — 과금이 붙는다")

    monkeypatch.setattr(harness_probe, "probe_agent_async", boom)
    monkeypatch.setattr(harness_probe, "probe_agent", boom)

    assert (await client.get("/api/registry/roster")).json() == [], "흉내가 성립했나"
    r = await client.post("/api/registry/roster/adopt-all")
    assert r.status_code == 200, r.json()
    body = r.json()
    added = {a["id"]: a for a in body["added"]}
    assert set(added) == {"claude", "ghostly"}
    assert added["claude"]["engine"]["model_id"] == "claude-code"   # models.json 조인
    assert added["ghostly"]["surface"] == "pty"                     # launch 만 있는 것
    assert {s["id"] for s in body["skipped"]} == {"teams"}          # absent 는 스캔에 없다
    assert body["errors"] == []
    assert len(roster.list_agents()) == 2

    # 두 번째 호출은 아무것도 안 들인다 — 시작할 때마다 도는 경로라 멱등해야 한다
    again = (await client.post("/api/registry/roster/adopt-all")).json()
    assert again["added"] == []
    assert {s["id"] for s in again["skipped"]} == {"claude", "ghostly", "teams"}


async def test_derived_harness_fields_are_stripped_on_save(reg, client):
    """화면이 GET 으로 받은 문서를 그대로 되돌려 저장해도 400 이 아니고, 저장본에는 파생 필드가 없다."""
    doc = (await client.get("/api/registry/roster/claude")).json()
    doc.update({"harness_id": "claude", "harness_name": "Claude", "description": "edited",
                "effective_harness_mode": "inherit", "effective_transport": "pty", "transport": "headless"})
    r = await client.post("/api/registry/roster", json=doc)
    assert r.status_code == 200, r.json()
    saved = json.loads((reg / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    assert "harness_id" not in saved and "harness_name" not in saved
    # S10 — 파생 칸 넷 전부 벗겨진다. 이름을 manifest 칸과 갈라 둔 이유가 여기다: 사용자가 손으로 적은 `transport` 는 남는다.
    assert "effective_harness_mode" not in saved and "effective_transport" not in saved
    assert saved["transport"] == "headless", "manifest 칸은 남는다"
    assert saved["description"] == "edited"
    # D523 — `/` 목록의 파생 칸도 저장본에 남지 않는다(PR #292 리뷰 P1: 저장이 벗기는 표에 빠져 있어 왕복 저장이 그 칸을 파일에 썼다)
    assert "chat_commands" in doc and "chat_commands" not in saved


def test_every_derived_roster_field_is_stripped_by_the_save_path():
    """응답에만 있는 파생 칸(`roster.DERIVED_KEYS`)과 저장 · 판 계산이 벗기는 칸(`repository_edit._DERIVED`)은 한 벌이어야 한다 — 하나만 늘리면
    상세 화면의 GET → POST 왕복 저장이 그 칸을 로스터 파일에 쓰고 스키마(`additionalProperties: false`)를 어긴다(PR #292 리뷰 P1)."""
    from backend import repository_edit, roster

    assert set(roster.DERIVED_KEYS) <= set(repository_edit._DERIVED)


# ── S7 agy-status-fix (2026-09-07) — 로그인 판정은 파일이 아니라 CLI 의 말이 먼저다 ─────────────
def _with_agy(reg, monkeypatch):
    """antigravity 엔트리(`auth_probe` 만, `auth_file` 없음) + 로스터 `agy`. 실 CLI 는 안 띄운다."""
    from backend import roster

    p = reg / "registry" / "models.json"
    models = json.loads(p.read_text(encoding="utf-8"))
    models.append({"id": "antigravity", "interface": "cli", "command": "agy", "agentic": True,
                   "auth_probe": {"command": ["agy", "models"],
                                  "unauthenticated_marker": ["not logged into Antigravity", "Please sign in"],
                                  "reason": "Not logged into Antigravity"}})
    p.write_text(json.dumps(models), encoding="utf-8")
    roster.save_agent({"id": "agy", "name": "Antigravity", "runtime": "cli",
                       "engine": {"model_id": "antigravity"}, "source": "user"})
    monkeypatch.setattr(roster_api.harness_catalog, "installed_path",
                        lambda c: f"/bin/{c}" if c in ("claude", "agy") else None)


def _probe_says(monkeypatch, *, rc=0, out="gemini-3.8-flash-high\tGemini\n", err="", clear=True):
    import subprocess

    from backend import availability

    monkeypatch.setattr(availability, "_run_auth_probe",
                        lambda cmd, *, timeout=None: subprocess.CompletedProcess(cmd, rc, out, err))
    if clear:
        availability.clear_cache()


@pytest.mark.parametrize("error", ["You are not logged into Antigravity.",
                                  "Error: Please sign in to view available models. Launch the CLI without arguments to sign in."])
async def test_logged_in_is_false_when_the_auth_probe_prints_the_marker(reg, client, monkeypatch, error):
    _with_agy(reg, monkeypatch)
    _probe_says(monkeypatch, rc=1, out="", err=error)
    r = await client.get("/api/registry/roster/agy/status")
    assert r.status_code == 200, r.json()
    assert r.json()["logged_in"] is False


async def test_test_connection_does_not_run_a_signed_out_cli(reg, client, monkeypatch):
    from backend import harness_probe

    _with_agy(reg, monkeypatch)
    _probe_says(monkeypatch, rc=1, out="", err="Please sign in to continue.")
    ran = []
    monkeypatch.setattr(harness_probe, "probe_agent", ran.append)
    r = await client.post("/api/registry/roster/agy/probe")
    assert (r.status_code, r.json()["detail"], ran) == (400, "Sign in to this agent first", [])


async def test_logged_in_is_true_when_the_auth_probe_runs_clean_even_without_an_auth_file(reg, client, monkeypatch):
    _with_agy(reg, monkeypatch)
    _probe_says(monkeypatch)
    r = await client.get("/api/registry/roster/agy/status")
    body = r.json()
    assert body["installed"] is True and body["logged_in"] is True, body


async def test_logged_in_is_none_when_the_auth_probe_cannot_run(reg, client, monkeypatch):
    """봉인된 프로브(conftest 기본)는 예외를 낸다 — 파일 선언도 없으므로 회색이지 빨강이 아니다."""
    _with_agy(reg, monkeypatch)
    r = await client.get("/api/registry/roster/agy/status")
    assert r.json()["logged_in"] is None


async def test_fresh_bypasses_the_probe_cache_after_the_floor(reg, client, monkeypatch):
    from backend import availability

    _with_agy(reg, monkeypatch)
    _probe_says(monkeypatch)
    assert (await client.get("/api/registry/roster/agy/status")).json()["logged_in"] is True
    _probe_says(monkeypatch, rc=1, out="", err="not logged into Antigravity")
    # _probe_says 가 캐시를 비웠으므로 첫 읽기가 다시 잰다 — 그 뒤 캐시가 300초 산다
    availability.clear_cache()
    assert (await client.get("/api/registry/roster/agy/status")).json()["logged_in"] is False
    _probe_says(monkeypatch, clear=False)
    # 캐시가 젊다 — fresh 도 바닥(10초) 안에서는 옛 답을 준다
    assert (await client.get("/api/registry/roster/agy/status?fresh=1")).json()["logged_in"] is False
    monkeypatch.setattr(availability, "_AUTH_PROBE_FRESH_FLOOR", 0.0)
    assert (await client.get("/api/registry/roster/agy/status?fresh=1")).json()["logged_in"] is True
    assert (await client.get("/api/registry/roster/agy/status")).json()["logged_in"] is True, "fresh 가 잰 값이 캐시에 남는다"


@pytest.mark.parametrize("finish", ["exit", "close"])
async def test_login_session_rechecks_a_recent_signed_out_probe(reg, client, monkeypatch, finish):
    from backend import agent_login
    from backend.terminal import session as term

    _with_agy(reg, monkeypatch)
    url = "/api/registry/roster/agy/status?fresh=true"
    _probe_says(monkeypatch, rc=1, out="", err="Please sign in")
    assert (await client.get(url)).json()["logged_in"] is False
    _probe_says(monkeypatch, clear=False)
    assert (await client.get(url)).json()["logged_in"] is False

    class ExitedPty:
        exitstatus = 0

        def isalive(self):
            return False

        def read(self, _size):
            raise EOFError

    def fake_open(argv, **kwargs):
        session = term.TerminalSession(argv, **kwargs)
        session._pty = ExitedPty()
        return session

    refresh = roster_api._Refresh(0)
    monkeypatch.setitem(roster_api._status_refresh, "agy", refresh)
    monkeypatch.setattr(term, "open_session", fake_open)
    from backend import repository_edit, roster
    plan = agent_login.LoginPlan("agy", "antigravity", ("agy",), reg, {}, "Sign in",
                                 registration_version=repository_edit.version_of(roster.get_agent("agy")))
    session = agent_login.start(plan, on_finished=lambda: roster_api.invalidate_status_refresh("agy"))
    if finish == "exit":
        session._pump()
    else:
        session.close(wait=True)

    assert "agy" not in roster_api._status_refresh
    body = (await client.get(url)).json()
    assert body["logged_in"] is True and body["readiness"]["state"] == "ready"


# ── S10 build-canvas — 로스터 응답의 파생 칸 둘 ──────────────────────────────────────────
async def test_roster_list_carries_the_effective_mode_and_transport(reg, client):
    """`GET /registry/roster` 항목마다 `effective_harness_mode`·`effective_transport` — 기본은 함수가 내고(S8·S9) 화면은 다시
    계산하지 않는다. 카탈로그 launch 행이 있는 상속 에이전트는 pty, dsh 제작은 headless, manifest 명시가 이긴다."""
    from backend import roster

    (reg / "registry" / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude", "detect": "claude", "launch": ["claude"], "inject": "argv"},
    ]}), encoding="utf-8")
    roster.save_agent({"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"model_id": "claude-code"},
                       "provenance": {"source": "harness-catalog"}, "source": "user"})
    rows = {a["id"]: a for a in (await client.get("/api/registry/roster")).json()}
    assert rows["claude"]["effective_harness_mode"] == "inherit" and rows["claude"]["effective_transport"] == "pty"
    assert rows["delp"]["effective_harness_mode"] == "isolated" and rows["delp"]["effective_transport"] == "headless"
    roster.save_agent({**roster.get_agent("claude"), "transport": "headless"})
    one = (await client.get("/api/registry/roster/claude")).json()
    assert one["effective_transport"] == "headless" and one["transport"] == "headless"


async def test_status_carries_the_models_source(reg, client):
    """`/status` 의 `models_source` — 버튼이 누르기 전에 비활성 여부와 이유를 안다(죽은 버튼 0). claude 는 discovery 캐시,
    dsh 제작은 None, 측정된 목록 명령이 있으면 command."""
    assert (await client.get("/api/registry/roster/claude/status")).json()["models_source"] == "cache"
    assert (await client.get("/api/registry/roster/delp/status")).json()["models_source"] is None
    p = reg / "registry" / "models.json"
    models = json.loads(p.read_text(encoding="utf-8"))
    models[0]["models_command"] = {"command": ["claude", "models"], "format": "lines"}
    p.write_text(json.dumps(models), encoding="utf-8")
    assert (await client.get("/api/registry/roster/claude/status")).json()["models_source"] == "command"



async def test_status_names_a_registration_whose_run_setup_is_gone(reg, client):
    """등록이 가리키는 models.json 행이 없으면 상태가 `model_missing` 과 다시 만드는 길을 낸다(D526).
    2026-10-29 채팅 점검의 dsh 가 그 꼴이었다 — 하네스 카탈로그 들이기가 그때 있던 옛 dsh 씨앗 행 `delp` 를 가리켰고 그 행은 뒤에 지워졌다.
    명령을 몰라 `installed` 가 거짓이어도 Install 이 아니라 다시 만들기가 맞으므로, 채팅의 고칠 단추(lib/chatFix.js)가 이 칸을 먼저 본다."""
    from backend import roster

    roster.save_agent({"id": "dsh", "name": "DeepSeek Harness", "runtime": "cli", "engine": {"model_id": "gone-seed"},
                       "provenance": {"source": "harness-catalog", "origin": r"C:\Users\someone\AppData\Roaming\npm\dsh.CMD"},
                       "source": "user"})
    roster.save_agent({"id": "old-api", "name": "Old API", "runtime": "openai_compat", "engine": {"model_id": "gone-api"}, "source": "user"})
    roster.save_agent({"id": "posix-dsh", "name": "dsh", "runtime": "cli", "engine": {"model_id": "gone-seed"},
                       "provenance": {"source": "harness-catalog", "origin": "/usr/local/bin/dsh"}, "source": "user"})
    # 터미널 편은 들이기(`harness_catalog._pty_manifest`)가 쓴 파일 그대로 — `engine.command` 만 있고 `model_id` 가 없다
    (reg / "registry" / "roster" / "devin.json").write_text(json.dumps(
        {"id": "devin", "name": "Devin", "runtime": "cli", "surface": "pty", "engine": {"command": "devin"}, "harness": {}, "source": "user"}),
        encoding="utf-8")
    body = (await client.get("/api/registry/roster/dsh/status")).json()
    assert body["model_missing"] is True and body["rebuild"] == "dsh"
    assert body["installed"] is False                                    # 명령을 모른다 — 그래서 이 칸만으로는 Install 을 세우면 안 된다
    other = (await client.get("/api/registry/roster/old-api/status")).json()
    assert other["model_missing"] is True and other["rebuild"] == "agent"
    assert (await client.get("/api/registry/roster/posix-dsh/status")).json()["rebuild"] == "dsh"
    for aid in ("claude", "delp", "devin"):                              # 행이 있는 등록 · 빌더가 만든 dsh · 터미널 편(`model_id` 없음)은 해당하지 않는다
        st = (await client.get(f"/api/registry/roster/{aid}/status")).json()
        assert st["model_missing"] is False and st["rebuild"] is None, aid
