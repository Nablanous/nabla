"""기반 · 커스텀 판정 한 곳(`roster.agent_class` — D172 §5.5 · §5.6 의 6, D195).

판정은 `schema` 판도 바인딩도 보지 않는다. 새 파일은 만든 길이 `provenance.made_as` 를 찍고(요청 본문이 적은 값은 버린다), 표지 없는 옛
파일은 다시 쓰지 않고 출처의 표로 읽는다 — 추적 파일 아홉은 모두 기반이다(D198 이 옛 dsh 시드 셋을 걷어 추적 커스텀 편이 없다).
고치기는 표지를 지킨다.
가져온 Hermes 프로필의 근거 둘(가져오기 기록 + 실행 정체성)은 `tests/surface/test_agent_class_imports.py` 가 잰다.
"""
from __future__ import annotations

import json
import traceback

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, harness, harness_catalog, repository_edit, roster, storage

from _agent_specs import base_doc, make_world
from _paths import REPO_ROOT
from backend.optional_modules import lazy
from _optional import needs, needs_seed_roster

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")


@needs_seed_roster
def test_tracked_manifests_classify_by_origin_without_rewrite():
    """추적 로스터 열하나 — 모두 기반(카탈로그 스캔 · 등록 폼, 열째는 Del 의 OpenRouter 길 `openrouter` D581, 열한째는 `devin` D696). 바이트 무변경.

    D198 이 옛 dsh 시드 셋(`delp` · `first-dsh-agent` · Del 의 `research_reviewer_demo`)을 걷어 추적 커스텀 편은 없다 — 표지 없는 옛
    Del 에이전트(`form` · `Del design assistant`)가 커스텀으로 읽히는 것은 아래 출처 표 시험이 잰다."""
    files = sorted((REPO_ROOT / "registry" / "roster").glob("*.json"))
    before = {p: p.read_bytes() for p in files}
    classes = {p.stem: roster.agent_class(json.loads(p.read_text(encoding="utf-8"))) for p in files}
    assert len(classes) == 11
    assert [aid for aid, c in classes.items() if c == roster.CUSTOM] == []
    assert sum(c == roster.BASE for c in classes.values()) == 11
    assert {p: p.read_bytes() for p in files} == before


@pytest.mark.parametrize("provenance, runtime, expected", [
    ({"source": "harness-catalog"}, "cli", roster.BASE),
    ({"source": "scan"}, "cli", roster.BASE),
    ({"source": "form", "origin": "claude"}, "cli", roster.BASE),                      # 등록 폼 — 출처가 그 모델 행의 명령
    ({"source": "form", "origin": "dsh headless · workspace-write"}, "dsh", roster.BASE),
    ({"source": "form", "origin": "Del platform assistant"}, "cli", roster.CUSTOM),
    ({"source": "form", "origin": "Del design assistant"}, "cli", roster.CUSTOM),
    ({"source": "form", "origin": "Builder Studio"}, "cli", roster.CUSTOM),
    ({"source": "form", "origin": "somewhere else"}, "cli", roster.CUSTOM),             # 표 밖은 닫힌 쪽
    ({"source": "bundle"}, "cli", roster.CUSTOM),
    ({"source": "file"}, "cli", roster.CUSTOM),
    ({}, "cli", roster.CUSTOM),
    ({"source": "harness-catalog", "made_as": "custom"}, "cli", roster.CUSTOM),         # 표지가 출처의 표보다 먼저다
    ({"source": "form", "origin": "Del design assistant", "made_as": "base"}, "cli", roster.BASE),
])
def test_the_origin_table(tmp_path, monkeypatch, provenance, runtime, expected):
    make_world(tmp_path, monkeypatch)
    doc = {**base_doc("x", "claude-code"), "runtime": runtime, "provenance": provenance}
    assert roster.agent_class(doc) == expected
    assert roster.agent_class({**doc, "schema": 2, "revision": 3}) == expected        # 형식 판은 판정에 들지 않는다


@needs("backend.platform_agents")
def test_registration_paths_stamp_base_and_building_paths_stamp_custom(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch)
    entry = {"id": "hermes-cmd", "interface": "cli", "adapter": "external", "command": "hermes",
             "cli": {"args": ["-z", "{prompt}"]}}
    assert roster.from_model_entry(entry)["provenance"]["made_as"] == roster.BASE
    row = harness_catalog.get("claude")
    assert harness_catalog._pty_manifest(row, {"command": "claude", "path": "/fake/claude"}, "x")["provenance"]["made_as"] == roster.BASE
    assert harness.manifest({"id": "dsh-one", "name": "Dsh one", "description": "Fixture"})["provenance"]["made_as"] == roster.BASE
    proposal = platform_agents.validate_proposal("del", {
        "kind": "agent", "instructions": "Review carefully.",
        "document": {"id": "reviewer", "name": "Reviewer", "runtime": "cli", "engine": {"model_id": "claude-code"}}})
    assert proposal["document"]["provenance"]["made_as"] == roster.CUSTOM


def test_a_request_body_cannot_claim_to_be_a_base(tmp_path, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    make_world(tmp_path, monkeypatch)
    client = TestClient(__import__("backend.main", fromlist=["create_app"]).create_app())
    claim = {"id": "claims-base", "name": "Claims base", "runtime": "cli", "engine": {"model_id": "claude-code"},
             "provenance": {"source": "harness-catalog", "made_as": "base"}, "source": "user"}
    made = client.post("/api/registry/roster", json=claim)
    assert made.status_code == 200, made.text
    saved = roster.get_agent("claims-base")
    assert saved["provenance"]["source"] == "file" and saved["provenance"]["made_as"] == roster.CUSTOM
    assert roster.agent_class(saved) == roster.CUSTOM and roster.default_harness_mode(saved) == "isolated"
    # 고치기는 저장된 출처를 그대로 쓴다 — 본문이 출처를 바꿔 기반이 되지 못한다
    again = client.post("/api/registry/roster", json={**claim, "name": "Renamed", "base_version": made.json()["base_version"]})
    assert again.status_code == 200, again.text
    assert roster.get_agent("claims-base")["provenance"] == saved["provenance"]
    # 응답의 파생 칸(`agent_class`, D705)도 주장이 되지 못한다 - 저장이 벗기고 판정은 저장된 출처로 한다
    claimed = client.post("/api/registry/roster", json={**claim, "id": "claims-class", "agent_class": roster.BASE})
    assert claimed.status_code == 200, claimed.text
    assert roster.agent_class(roster.get_agent("claims-class")) == roster.CUSTOM and "agent_class" not in roster.get_agent("claims-class")
    # 거꾸로 기반의 출처도 본문으로 지워지지 않는다
    base = roster.get_agent("claude")
    edit = client.post("/api/registry/roster", json={**roster.with_harness(base), "provenance": {"source": "file"}})
    assert edit.status_code == 200, edit.text
    assert roster.agent_class(roster.get_agent("claude")) == roster.BASE


def test_the_roster_response_names_each_agents_class_and_a_round_trip_never_saves_it(tmp_path, monkeypatch):
    """`agent_class`(D705)는 응답에만 있는 파생 칸이다 - 목록과 단건이 판정(`roster.agent_class`) 그대로 싣고, 받은 문서를 되돌려 저장해도 파일에 쓰이지 않는다
    (스키마가 `additionalProperties: false` 라 쓰이면 다음 저장부터 400 이다)."""
    make_world(tmp_path, monkeypatch)
    client = TestClient(__import__("backend.main", fromlist=["create_app"]).create_app())
    made = client.post("/api/registry/roster", json={"id": "writer", "name": "Writer", "runtime": "cli", "engine": {"model_id": "claude-code"}})
    assert made.status_code == 200, made.text
    listed = {row["id"]: row["agent_class"] for row in client.get("/api/registry/roster").json()}
    assert listed.pop("writer") == roster.CUSTOM and listed and set(listed.values()) == {roster.BASE}
    one = client.get("/api/registry/roster/writer").json()
    assert one["agent_class"] == roster.CUSTOM
    again = client.post("/api/registry/roster", json={**one, "description": "Edited"})
    assert again.status_code == 200, again.text
    stored = roster.get_agent("writer")
    assert "agent_class" not in stored and stored["description"] == "Edited"
    assert client.get("/api/registry/roster/writer").json()["agent_class"] == roster.CUSTOM


def test_a_list_address_on_a_form_agents_model_row_does_not_break_the_roster_listing(tmp_path, monkeypatch):
    """등록 폼 편의 판정은 그 모델 행의 명령 · 주소(`api.base_url`)를 표지로 잰다 - 손으로 고친 행의 주소가 목록이어도 목록은 200 이고 성한 편은
    그대로다(Codex 리뷰 #1 P1 - 표지를 집합에 넣다가 `TypeError` 로 `GET /api/registry/roster` 전체가 500 이었다). 문자열이 아닌 값은 표지가 아니다."""
    make_world(tmp_path, monkeypatch)
    reg = storage.registry_dir()
    rows = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    atomic_io.write_json(reg / "models.json", [*rows, {"id": "odd-api", "interface": "http", "adapter": "openai_compat",
                                                      "api": {"base_url": ["https://odd.example/v1"]}}])
    atomic_io.write_json(roster.roster_dir() / "odd.json", {"id": "odd", "name": "Odd", "runtime": "openai_compat",
                                                           "engine": {"model_id": "odd-api"},
                                                           "provenance": {"source": "form", "origin": "https://odd.example/v1"}})
    listed = TestClient(__import__("backend.main", fromlist=["create_app"]).create_app()).get("/api/registry/roster")
    assert listed.status_code == 200, listed.text
    classes = {row["id"]: row["agent_class"] for row in listed.json()}
    assert classes.pop("odd") == roster.CUSTOM
    assert classes and set(classes.values()) == {roster.BASE}


# 손으로 고친 파일에 올 수 있는 틀린 꼴 - 해시가 안 되는 목록 · 객체, 문자열 아닌 참값 둘, 비운 값
MALFORMED = ([], ["x"], {"x": 1}, 1, True, None)
# 로스터 편 둘 - 데스크톱 꼴(`harness_mode: inherit` · pty)과, 모드 · 전송로를 적지 않아 기본값을 출처에서 읽는 API 등록 편(Codex 재확인 #2 의 `provenance`)
ODD_AGENTS = {
    "odd": {"id": "odd", "name": "Odd", "runtime": "cli", "harness_mode": "inherit", "transport": "pty", "surface": "pty", "source": "user",
            "engine": {"model_id": "odd-cli", "command": "odd", "headless": False}, "provenance": {"source": "form", "origin": "odd"},
            "harness": {}, "capabilities": {"agentic": True}},
    "odd-api": {"id": "odd-api", "name": "Odd API", "runtime": "openai_compat", "source": "user", "engine": {"model_id": "odd-api"},
                "provenance": {"source": "form", "origin": "http://127.0.0.1:9/v1"}, "capabilities": {"agentic": True}},
}
# 모델 행 셋 - 어댑터를 적지 않은 CLI 행(명령이 곧 어댑터를 찾는 열쇠다), 깔린 것으로 보이는 범용 어댑터 CLI 행(명령 · 인증 파일까지 읽는다),
# 키 변수가 있는 OpenAI 호환 API 행(포트를 재지 않는다)
ODD_MODELS = {
    "odd-cli": {"id": "odd-cli", "interface": "cli", "command": "odd", "cli_model": "odd-1", "api": {"base_url": "https://odd.example/v1"}},
    "odd-ext": {"id": "odd-ext", "interface": "cli", "adapter": "external", "command": "odd", "cli_model": "odd-1"},
    "odd-api": {"id": "odd-api", "interface": "api",
                "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:9/v1", "api_key_env": "ODD_TEST_KEY", "model": "odd-1"}},
}
AGENT_FIELDS = ("name", "runtime", "harness_mode", "transport", "surface", "source", "engine", "engine.model_id", "engine.command",
                "engine.headless", "provenance", "provenance.source", "provenance.origin", "provenance.made_as", "harness", "capabilities", "id")
MODEL_FIELDS = ("interface", "adapter", "command", "cli_model", "auth_file", "api", "api.format", "api.base_url", "api.api_key_env", "api.model")
# 그대로 실은 재현(Codex 재확인 #2) - 키 없는 로컬 API 행(포트로 판정)의 주소가 목록이면 그 주소를 풀다 목록 전체가 500 이었다
KEYLESS_LIST_ADDRESS = {"id": "odd-api", "interface": "api", "api": {"format": "openai_compat", "base_url": ["http://127.0.0.1:9/v1"]}}


def _with(doc, path, value):
    out = json.loads(json.dumps(doc))
    head, _, leaf = path.rpartition(".")
    (out.setdefault(head, {}) if head else out)[leaf] = value
    return out


@pytest.mark.parametrize("group", [
    ("agent", "odd"),
    ("agent", "odd-api"),
    ("model", "odd-cli"),
    ("model", "odd-ext"),
    ("model", "odd-api"),
], ids=lambda g: f"{g[0]}-{g[1]}")
def test_no_single_malformed_field_breaks_the_roster_listing(tmp_path, monkeypatch, group):
    """목록의 파생 칸(`with_harness` - D705 의 `agent_class` 포함)과 모델 행의 가용성 판정은 손으로 고친 로스터 편 · 모델 행의 어느 한 칸이 틀린 꼴이어도
    목록을 죽이지 않는다. 칸마다 틀린 값을 하나씩 넣어 매번 200 · 성한 편 · 그 편 자신을 잰다(실패는 모아 한 번에 보인다). id 가 문자열이 아닌 편은 부를 수
    없어 목록에서 빠진다. 가용성 판정은 15초 기억을 쓰므로 변이 대상 모델의 기억을 매 반복 비워 모든 꼴을 잰다."""
    import shutil

    from backend import availability

    make_world(tmp_path, monkeypatch)
    # 변이 대상(`ODD_MODELS`)은 매 반복 캐시를 지우고 제품의 `_check_cli` 를 직접 타게 하고, 손대지 않은 기본 레지스트리 모델은
    # conftest 봉인과 TTL 캐시를 그대로 써서 반복마다 불필요한 스레드풀·CLI 재판정을 피한다.
    sealed_check_cli = availability._check_cli
    real_check_cli = getattr(sealed_check_cli, "real", sealed_check_cli)

    def _targeted_check_cli(entry, agent=None):
        if isinstance(entry, dict) and entry.get("id") in ODD_MODELS:
            return real_check_cli(entry, agent)
        try:
            return sealed_check_cli(entry, agent)
        except TypeError:
            return real_check_cli(entry, agent)

    monkeypatch.setattr(availability, "_check_cli", _targeted_check_cli)
    which = shutil.which
    which_cache: dict[str, str | None] = {}

    def _cached_which(cmd, *a, **kw):
        if cmd == "odd":
            return "C:/fake/odd.exe"
        if isinstance(cmd, str) and not a and not kw:
            if cmd not in which_cache:
                which_cache[cmd] = which(cmd)
            return which_cache[cmd]
        return which(cmd, *a, **kw)

    monkeypatch.setattr(harness_catalog.shutil, "which", _cached_which)
    reg = storage.registry_dir()
    rows = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    base_models = [*rows, *ODD_MODELS.values()]
    atomic_io.write_json(reg / "models.json", base_models)
    for file, doc in ODD_AGENTS.items():
        atomic_io.write_json(roster.roster_dir() / f"{file}.json", doc)
    healthy = {"claude", "claude-work", "codex", "agy"}
    target_kind, target_name = group
    if target_kind == "agent":
        variants = [("agent", target_name, path, value) for path in AGENT_FIELDS for value in MALFORMED]
    else:
        variants = [("model", target_name, path, value) for path in MODEL_FIELDS for value in MALFORMED]
        if target_name == "odd-api":
            variants.append(("model", "odd-api", "", KEYLESS_LIST_ADDRESS))

    def _drop_model_cache(model_id: str) -> None:
        prefix = f"{model_id}|"
        for k in [k for k in availability._cache if k.startswith(prefix)]:
            availability._cache.pop(k, None)

    failures = []
    with TestClient(__import__("backend.main", fromlist=["create_app"]).create_app()) as client:
        for target, name, path, value in variants:
            mutated = _with(ODD_AGENTS[name] if target == "agent" else ODD_MODELS[name], path, value) if path else value
            if target == "model":
                _drop_model_cache(name)
                picked = [mutated if k == name else doc for k, doc in ODD_MODELS.items()]
                atomic_io.write_json(reg / "models.json", [*rows, *picked])
            else:
                atomic_io.write_json(roster.roster_dir() / f"{name}.json", mutated)
            label = f"{target}:{name}.{path or '(whole row)'}={value!r}"
            try:
                res = client.get("/api/registry/roster")
            except Exception as exc:  # noqa: BLE001 - 시험 클라이언트는 서버 예외를 그대로 올린다
                where = next((f"{f.filename.rsplit('backend', 1)[-1]}:{f.lineno}" for f in reversed(traceback.extract_tb(exc.__traceback__))
                              if "backend" in f.filename), "?")
                failures.append(f"{label}: {type(exc).__name__}: {exc} at backend{where}")
            else:
                ids = [row.get("id") for row in res.json()] if res.status_code == 200 else []
                strings = all(isinstance(i, str) for i in ids)
                dropped = name if (target, path) == ("agent", "id") else None
                listed = healthy | {k for k in ODD_AGENTS if k != dropped}
                if res.status_code != 200 or not strings or not listed <= set(ids) or (dropped is not None and dropped in ids):
                    failures.append(f"{label}: {res.status_code} {ids}")
            finally:
                if target == "model":
                    _drop_model_cache(name)
                    atomic_io.write_json(reg / "models.json", base_models)
                else:
                    atomic_io.write_json(roster.roster_dir() / f"{name}.json", ODD_AGENTS[name])
    assert failures == []


def test_edits_keep_the_mark(tmp_path, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    make_world(tmp_path, monkeypatch)
    stamped = {**base_doc("stamped", "claude-code", engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(tmp_path / "stamped-claude")}}),
               "provenance": {"source": "harness-catalog", "made_as": roster.BASE}}
    roster.save_agent(stamped)
    current = roster.get_agent("stamped")
    roster.save_agent({**current, "provenance": {"source": "harness-catalog"}, "name": "Renamed"},
                      base_version=repository_edit.version_of(current))
    assert roster.get_agent("stamped")["provenance"]["made_as"] == roster.BASE       # 빠뜨린 표지를 잇는다
    current = roster.get_agent("stamped")
    with pytest.raises(ValueError, match="can't switch between an installed agent and one built in Studio"):
        roster.save_agent({**current, "provenance": {"source": "form", "origin": "Del design assistant",
                                                     "made_as": roster.CUSTOM}},
                          base_version=repository_edit.version_of(current))


@needs("backend.platform_agents")
def test_del_does_not_rewrite_installed_agents(tmp_path, monkeypatch):
    """Del 의 고치기는 Del 의 출처를 찍는다 — 기반 편에 쓰면 커스텀이 되므로 기반은 Agents 에서만 고친다(D172 §5.5)."""
    make_world(tmp_path, monkeypatch)
    assert platform_agents.agent_edit_problem("claude") == "is an installed agent — change it in Agent Hub"
    (storage.registry_dir() / "souls" / "mine.md").write_text("Mine.\n", encoding="utf-8")
    roster.save_agent({"id": "mine", "name": "Mine", "runtime": "cli", "engine": {"model_id": "claude-code"},
                       "harness": {"soul": "mine.md"}, "source": "user",
                       "provenance": {"source": "form", "origin": "Del design assistant"}})
    assert platform_agents.agent_edit_problem("mine") is None                        # Del 이 지은 편은 그대로 고친다
