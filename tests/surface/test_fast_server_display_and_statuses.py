"""Fast Tabs Stage 2 SERVER - 표시 읽기(원인 2) · 묶음 상태 라우트(원인 1) · 요청 범위 재사용(원인 5)의 계수 시험(D927).

시간 임계치로 재지 않고 호출 횟수와 스레드 이름으로 증명한다. 실제 CLI · 자격 · 네트워크는 쓰지 않는다.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import (
    account_dependencies,
    agent_profiles,
    atomic_io,
    availability,
    away_agents,
    chat_engine,
    chat_engine_leads,
    harness_catalog,
    http_guard,
    model_catalog,
    read_scope,
    registry_api,
    roster,
    roster_api,
    route_capabilities,
    storage,
    usage,
)
from _chat_engine_world import account
from backend.accounts import identity, store as accounts
from backend.main import create_app

WAIT = 10.0
MARKER = "not logged into Antigravity"


def _join_bg() -> None:
    prefixes = ("nabla-status:", "nabla-auth-probe:")
    for t in [t for t in threading.enumerate() if t.name.startswith(prefixes)]:
        t.join(WAIT)
        assert not t.is_alive(), f"{t.name} did not finish"


class _OfficialGate:
    """가짜 공식 상태 명령 - 호출 스레드 이름을 기록하고 문이 열릴 때까지 붙잡는다."""

    def __init__(self, logged: bool = True) -> None:
        self.logged = logged
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, vendor, exe, folder):
        self.calls.append(threading.current_thread().name)
        self.started.set()
        self.release.wait(WAIT)
        doc = {"loggedIn": self.logged, "authMethod": "claude.ai" if self.logged else "none"}
        if self.logged:
            doc.update(email="owner@example.test", subscriptionType="pro")
        return subprocess.CompletedProcess([exe], 0 if self.logged else 1, json.dumps(doc), "")


class _ProbeGate:
    """가짜 선언 인증 프로브(`agy models`) - 호출 스레드 이름을 기록하고 문이 열릴 때까지 붙잡는다."""

    def __init__(self, logged: bool = True) -> None:
        self.logged = logged
        self.calls: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, cmd, *, timeout=None):
        self.calls.append(threading.current_thread().name)
        self.started.set()
        self.release.wait(WAIT)
        if self.logged:
            return subprocess.CompletedProcess(cmd, 0, "gemini-3\tGemini 3\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", f"error: You are {MARKER}.\n")


def _owner_req() -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(nabla_auth={"kind": "session"}))


def _agent_req() -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(nabla_auth={"kind": "token"}))


@pytest.fixture
def display_world(tmp_path, monkeypatch):
    root = tmp_path / "nabla"
    rd = root / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "runs").mkdir(parents=True)
    (root / "structures").mkdir(parents=True)
    models = [
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "cli_model": "claude-sonnet-4-6",
         "submodels": ["claude-sonnet-4-6"], "auth_file": str(tmp_path / "missing" / "claude-cred")},
        {"id": "antigravity", "interface": "cli", "command": "agy", "agentic": True, "cli_model": "gemini-3",
         "submodels": ["gemini-3"],
         "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": MARKER, "reason": "Not logged into Antigravity"}},
    ]
    (rd / "models.json").write_text(json.dumps(models), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: root / "runs")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    (tmp_path / "claude-config").mkdir()
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(availability, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    monkeypatch.setattr(roster_api, "_sharing", set())
    monkeypatch.setattr(availability, "_bg_probes", {})
    monkeypatch.setattr(availability, "_probe_locks", {})
    identity.clear_cache()
    availability.clear_cache()

    roster.save_agent({
        "id": "claude", "name": "Claude Code", "runtime": "cli",
        "engine": {"model_id": "claude-code", "command": "claude"},
        "capabilities": {}, "source": "user",
        "provenance": {"made_as": "base", "source": "harness-catalog"},
    })
    roster.save_agent({
        "id": "agy", "name": "Antigravity", "runtime": "cli",
        "engine": {"model_id": "antigravity", "command": "agy"},
        "capabilities": {}, "source": "user",
        "provenance": {"made_as": "base", "source": "harness-catalog"},
    })
    roster.save_agent({
        "id": "reviewer", "name": "Reviewer", "runtime": "cli",
        "engine": {"model_id": "antigravity", "command": "agy", "submodel": "gemini-3"},
        "capabilities": {}, "source": "user",
        "provenance": {"made_as": "custom", "origin": "Builder Studio"},
    })

    official = _OfficialGate(logged=True)
    probe = _ProbeGate(logged=True)
    monkeypatch.setattr(identity, "_run_status", official)
    monkeypatch.setattr(availability, "_run_auth_probe", probe)
    yield SimpleNamespace(root=root, rd=rd, official=official, probe=probe)
    official.release.set()
    probe.release.set()
    _join_bg()
    identity.clear_cache()
    availability.clear_cache()


def _expire_probe(state: bool = False) -> None:
    availability._cache.clear()
    availability._display_cache.clear()
    at = time.monotonic() - availability._AUTH_PROBE_TTL - 5.0
    shared = availability._shared_key(["agy", "models"], MARKER)
    availability._probe_cache["antigravity"] = (at, state, "" if state else "Not logged into Antigravity")
    availability._probe_cache[shared] = (at, state, "")


# ── Point 1: 화면 읽기는 프로브를 기다리지 않고 뒤 확인을 한 번만 깨운다 ───────────────────
def test_registry_models_owner_uses_display_read_and_warms_once_while_agent_audience_reads_real(display_world):
    _expire_probe(False)
    display_world.probe.logged = True
    display_world.official.release.set()

    # 주인 화면 읽기는 호출자 스레드에서 프로브를 돌리지 않고 낡은 값을 즉시 돌려주며 뒤 확인을 한 번만 띄운다
    caller = threading.current_thread().name
    first = registry_api.registry_models(_owner_req())
    second = registry_api.registry_models(_owner_req())
    assert next(m for m in first if m["id"] == "antigravity")["available"] is False
    assert next(m for m in second if m["id"] == "antigravity")["available"] is False
    assert display_world.probe.started.wait(WAIT), "stale display read must wake background check"
    assert caller not in display_world.probe.calls
    assert len(display_world.probe.calls) == 1

    # 뒤 확인이 끝나면 다음 화면 읽기가 15초 표시 캐시를 기다리지 않고 새 답을 바로 본다
    display_world.probe.release.set()
    _join_bg()
    refreshed = registry_api.registry_models(_owner_req())
    assert next(m for m in refreshed if m["id"] == "antigravity")["available"] is True

    # 비-owner 청중(토큰 · 에이전트 도구)은 만료된 캐시에서 표시 읽기를 쓰지 않고 호출자 스레드에서 진짜 확인을 한다
    _expire_probe(False)
    display_world.probe.calls.clear()
    real = registry_api.registry_models(_agent_req())
    assert next(m for m in real if m["id"] == "antigravity")["available"] is True
    assert caller in display_world.probe.calls


def test_registry_roster_owner_uses_display_read_and_non_owner_keeps_real_read(display_world):
    _expire_probe(False)
    display_world.probe.logged = True
    display_world.official.release.set()
    caller = threading.current_thread().name

    shown = registry_api.registry_roster(_owner_req())
    assert any(a["id"] == "agy" for a in shown)
    assert display_world.probe.started.wait(WAIT)
    assert caller not in display_world.probe.calls
    assert len(display_world.probe.calls) == 1

    display_world.probe.release.set()
    _join_bg()

    _expire_probe(False)
    display_world.probe.calls.clear()
    registry_api.registry_roster(_agent_req())
    assert caller in display_world.probe.calls


def test_hub_cards_and_detail_never_wait_for_probes_and_cards_skip_saved_team_engine_rows(display_world, monkeypatch):
    _expire_probe(False)
    display_world.official.release.set()
    team_calls: list[int] = []
    real_team_items = chat_engine_leads.team_items

    def spy_team_items(*args, **kwargs):
        team_calls.append(1)
        return real_team_items(*args, **kwargs)

    monkeypatch.setattr(chat_engine_leads, "team_items", spy_team_items)
    atomic_io.write_json(display_world.root / "structures" / "review_team.json", {
        "meta": {"id": "review_team", "name": "Review team"},
        "graph": {
            "nodes": [{"id": "lead", "kind": "agent", "agent_ref": "reviewer"}],
            "edges": [],
        },
    })

    caller = threading.current_thread().name
    hub, docs = away_agents._hub_cards()
    assert len(team_calls) == 0, "_hub_cards must not build saved teams' engine rows it throws away"
    assert any(a["id"] == "reviewer" for a in hub["agents"])
    assert any(t["name"] == "Review team" for t in hub["teams"])
    assert caller not in display_world.probe.calls
    assert display_world.probe.started.wait(WAIT)
    assert len(display_world.probe.calls) == 1

    detail, doc = away_agents._hub_agent_detail("reviewer")
    assert detail["agent"]["id"] == "reviewer" and doc is not None
    assert len(team_calls) == 0
    assert caller not in display_world.probe.calls

    # 기본 `engine_agents()` 는 팀 행을 그대로 짓는다
    chat_engine.engine_agents()
    assert len(team_calls) == 1

    display_world.probe.release.set()
    _join_bg()


def test_inspect_orphans_never_waits_for_cli_probes_and_warms_once(display_world):
    _expire_probe(False)
    display_world.official.release.set()
    # 고아 채팅 기본 설정을 만들어 지연 판정(`chat_usable`)이 실제로 돌게 한다
    atomic_io.write_json(display_world.rd / "settings.json", {
        "chat_defaults": {"mode": "agent", "agent": "deleted_account"},
    })

    caller = threading.current_thread().name
    report = account_dependencies.inspect_orphans()
    assert report["total"] == 1
    assert caller not in display_world.probe.calls
    assert display_world.probe.started.wait(WAIT)
    assert len(display_world.probe.calls) == 1
    display_world.probe.release.set()
    _join_bg()


# ── Point 2: GET /api/registry/roster/statuses ──────────────────────────────────────────
def test_bulk_statuses_route_contract_parity_isolation_bounds_and_single_scope(display_world, monkeypatch):
    from backend import agent_status as agent_status_mod

    # 따뜻한 캐시 상태로 단건 라우트와 1:1 동등성을 먼저 확인한다(시각 고정이 없으면 1초 경계에서 checked_at 이 갈린다)
    monkeypatch.setattr(agent_status_mod, "_now", lambda: "2027-01-01T00:00:00Z")
    display_world.official.release.set()
    display_world.probe.release.set()
    app = create_app()
    client = TestClient(app)

    # 보안 경계: HOST 능력표와 SENSITIVE_PATHS 에 등록돼 있다
    assert route_capabilities.ROUTE_CAPABILITIES[("GET", "/api/registry/roster/statuses")] == route_capabilities.HOST
    assert http_guard.sensitive("/api/registry/roster/statuses") is True

    # 먼저 단건으로 캐시를 채운 뒤 묶음과 단건의 답이 완전히 같은지 견준다
    single_claude = client.get("/api/registry/roster/claude/status").json()
    single_agy = client.get("/api/registry/roster/agy/status").json()
    _join_bg()
    single_claude = client.get("/api/registry/roster/claude/status?cached_only=1").json()
    single_agy = client.get("/api/registry/roster/agy/status?cached_only=1").json()

    bulk = client.get("/api/registry/roster/statuses?ids=claude,agy,claude,ghost&cached_only=1")
    assert bulk.status_code == 200
    body = bulk.json()
    assert set(body) == {"statuses", "missing", "failed"}
    assert body["missing"] == ["ghost"]
    assert body["failed"] == []
    assert body["statuses"]["claude"] == single_claude
    assert body["statuses"]["agy"] == single_agy

    # 빈 ids 는 빈 결과, 200개 초과는 400
    assert client.get("/api/registry/roster/statuses?ids=").json() == {"statuses": {}, "missing": [], "failed": []}
    over = ",".join(f"a{i}" for i in range(201))
    assert client.get(f"/api/registry/roster/statuses?ids={over}").status_code == 400

    # 한 편이 예외를 던져도 `failed` 로만 빠지고 나머지 편은 온전히 돌아온다
    real_bulk_one = roster_api._bulk_status_one

    def flaky_one(doc, *, cached_only, opened):
        if doc["id"] == "agy":
            raise RuntimeError("broken agent status")
        return real_bulk_one(doc, cached_only=cached_only, opened=opened)

    with monkeypatch.context() as patch:
        patch.setattr(roster_api, "_bulk_status_one", flaky_one)
        isolated = client.get("/api/registry/roster/statuses?ids=claude,agy,ghost&cached_only=1").json()
    assert isolated["failed"] == ["agy"]
    assert isolated["missing"] == ["ghost"]
    assert isolated["statuses"]["claude"] == single_claude

    # 차가운 상태에서도 기다리지 않고 `checking: true`, `logged_in: null` 을 즉시 돌려준다(`fresh=1` 을 넘겨도 기다리지 않는다)
    identity.clear_cache()
    availability.clear_cache()
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    display_world.official.release.clear()
    display_world.official.started.clear()
    display_world.probe.release.clear()
    display_world.probe.started.clear()

    # cached_only=1(opened 없음) 은 뒤 확인을 띄우지 않는다
    cold_cached = client.get("/api/registry/roster/statuses?ids=claude,agy&cached_only=1").json()
    assert cold_cached["statuses"]["claude"]["logged_in"] is None
    assert "checking" not in cold_cached["statuses"]["claude"]
    assert not display_world.official.started.is_set()

    # 일반 읽기(및 fresh=1 무시)는 기다리지 않고 checking=True 를 낸다
    cold = client.get("/api/registry/roster/statuses?ids=claude,agy&fresh=1").json()
    assert cold["statuses"]["claude"]["logged_in"] is None and cold["statuses"]["claude"].get("checking") is True
    assert cold["statuses"]["agy"]["logged_in"] is None and cold["statuses"]["agy"].get("checking") is True
    assert display_world.official.started.wait(WAIT)
    assert display_world.probe.started.wait(WAIT)

    display_world.official.release.set()
    display_world.probe.release.set()
    _join_bg()

    # 여러 편을 한 번에 물을 때 `read_scope` 하나에서 `storage.list_models` 를 한 번만 짓는다
    for i in range(8):
        roster.save_agent({
            "id": f"worker_{i:02d}", "name": f"Worker {i}", "runtime": "cli",
            "engine": {"model_id": "claude-code", "command": "claude"},
            "capabilities": {}, "source": "user",
            "provenance": {"made_as": "custom", "origin": "Builder Studio"},
        })
    ids = ",".join(["claude", "agy", *(f"worker_{i:02d}" for i in range(8))])
    model_builds: list[int] = []
    real_enrich = availability.enrich_models

    def count_enrich(rows):
        model_builds.append(1)
        return real_enrich(rows)

    with monkeypatch.context() as patch:
        patch.setattr(availability, "enrich_models", count_enrich)
        res = client.get(f"/api/registry/roster/statuses?ids={ids}&cached_only=1")
    assert res.status_code == 200
    assert len(res.json()["statuses"]) == 10
    assert len(model_builds) == 1, f"expected 1 model build per bulk request, got {len(model_builds)}"


# ── Point 5: 요청 범위 재사용(모델 카탈로그 투영 · 로스터 조회 · 프로젝트 등록부) ─────────────
def test_bulk_statuses_open_no_manifest_they_were_not_asked_for(display_world, monkeypatch):
    """여럿을 물어도 목록을 먼저 읽지 않는다 - 묻지 않은 에이전트와 계정의 등록 문서는 열리지 않는다."""
    account("other-account", display_world.root)
    manifests = {p.resolve(): p.stem for folder in (roster.roster_dir(), accounts.directory()) for p in folder.glob("*.json")}
    assert {"claude", "agy", "reviewer", "other-account"} <= set(manifests.values())
    opened: list[str] = []
    real_read_text = Path.read_text

    def spy_read_text(self, *args, **kwargs):
        name = manifests.get(self.resolve())
        if name:
            opened.append(name)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    client = TestClient(create_app())
    opened.clear()
    body = client.get("/api/registry/roster/statuses?ids=ghost-a,ghost-b,ghost-c&cached_only=1").json()
    assert body == {"statuses": {}, "missing": ["ghost-a", "ghost-b", "ghost-c"], "failed": []}
    assert opened == []
    accounts.get("other-account")
    assert opened == ["other-account"]              # 세는 눈이 떠 있다


def test_model_row_is_the_first_of_two_with_one_id(display_world):
    """같은 id 가 두 줄이면 저장이 고치는 첫 줄을 읽는다 - 요청 범위 안에서도 밖에서도."""
    row = {"id": "twice", "interface": "cli", "command": "twice", "cli_model": "m1", "submodels": ["m1"]}
    path = display_world.rd / "models.json"
    path.write_text(json.dumps([{**row, "name": "First"}, {**row, "name": "Second"}]), encoding="utf-8")
    assert [r["name"] for r in roster.model_rows() if r["id"] == "twice"] == ["First", "Second"]
    assert roster.model_row("twice")["name"] == "First"
    with read_scope.scope():
        assert roster.model_row("twice")["name"] == "First"


def test_read_scope_reuses_model_projection_and_roster_index_once(display_world, monkeypatch):
    project_calls: list[int] = []
    real_project = model_catalog.project_rows

    def spy_project(rows, catalog=None):
        project_calls.append(1)
        return real_project(rows, catalog=catalog)

    monkeypatch.setattr(model_catalog, "project_rows", spy_project)
    display_world.official.release.set()
    display_world.probe.release.set()

    with read_scope.scope(), availability.display_reads():
        storage.read_model_rows()
        storage.list_models()
        roster.model_rows()
        agent_profiles.model_catalog()
        usage._catalog()
    assert len(project_calls) == 1, f"expected 1 project_rows call across all readers, got {len(project_calls)}"

    # `roster.list_agents()` 뒤 같은 `read_scope` 의 `agent_in_scope()` 는 디스크를 다시 열지 않는다
    disk_reads: list[str] = []
    real_read_agent = roster._read_agent

    def spy_read_agent(p):
        disk_reads.append(p.name)
        return real_read_agent(p)

    monkeypatch.setattr(roster, "_read_agent", spy_read_agent)
    with read_scope.scope():
        all_docs = roster.list_agents()
        after_list = len(disk_reads)
        for doc in all_docs:
            assert roster.agent_in_scope(doc["id"]) is doc
    assert len(disk_reads) == after_list


def test_agent_in_scope_matches_get_agent_for_mismatched_filename_link_and_duplicate_id(display_world, tmp_path, monkeypatch):
    """`agent_in_scope` 단축은 파일 이름이 id 이고 보통 파일인 경우만 써서 `get_agent` 와 늘 같은 답을 낸다(D927)."""
    import os
    from backend.accounts import store as account_store

    rdir = roster.roster_dir()
    base_doc = {
        "runtime": "cli",
        "engine": {"model_id": "claude-code", "command": "claude"},
        "capabilities": {},
        "source": "user",
    }

    # 1) 파일 이름(`foo.json`)과 내부 id(`bar`)가 다른 경우: `get_agent("bar")` 는 `bar.json` 만 보므로 None 이다
    atomic_io.write_json(rdir / "foo.json", {**base_doc, "id": "bar", "name": "Misnamed Bar"})

    # 2) 같은 id(`dup`)를 가진 파일 둘(`dup.json`, `zzz_dup.json`)과 id 이름 파일이 없는 중복(`aaa_ghost.json`, `zzz_ghost.json`)
    atomic_io.write_json(rdir / "dup.json", {**base_doc, "id": "dup", "name": "Canonical Dup"})
    atomic_io.write_json(rdir / "zzz_dup.json", {**base_doc, "id": "dup", "name": "Shadow Dup"})
    atomic_io.write_json(rdir / "aaa_ghost.json", {**base_doc, "id": "ghost_dup", "name": "Ghost A"})
    atomic_io.write_json(rdir / "zzz_ghost.json", {**base_doc, "id": "ghost_dup", "name": "Ghost Z"})

    # 3) 링크 파일(`linked.json`): 가능하면 실제 심볼릭 링크를 쓰고, 권한이 막히면 reparse 판정으로 같은 경로를 검증한다
    outside = tmp_path / "outside-linked.json"
    atomic_io.write_json(outside, {**base_doc, "id": "linked", "name": "Outside Linked"})
    linked_path = rdir / "linked.json"
    symlink_made = False
    try:
        os.symlink(outside, linked_path)
        symlink_made = True
    except OSError:
        atomic_io.write_json(linked_path, {**base_doc, "id": "linked", "name": "Simulated Link"})
        real_is_link = account_store._is_reparse_or_link
        monkeypatch.setattr(
            account_store,
            "_is_reparse_or_link",
            lambda p: True if Path(p) == linked_path else real_is_link(p),
        )

    expected = {aid: roster.get_agent(aid) for aid in ("bar", "foo", "dup", "ghost_dup", "linked", "claude")}
    assert expected["bar"] is None
    assert expected["foo"] is not None and expected["foo"]["name"] == "Misnamed Bar"
    assert expected["dup"] is not None and expected["dup"]["name"] == "Canonical Dup"
    assert expected["ghost_dup"] is None
    assert expected["linked"] is None

    with read_scope.scope():
        listed = roster.list_agents()
        listed_ids = [d["id"] for d in listed]
        assert "bar" in listed_ids and "dup" in listed_ids and "linked" in listed_ids
        for aid, want in expected.items():
            assert roster.agent_in_scope(aid) == want, f"mismatch for {aid!r} (symlink_made={symlink_made})"
