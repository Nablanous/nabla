"""상속 에이전트의 기본 모델 · 강도 — 읽을 때 해석한다(`backend/default_model.py`, ux02-default-model).

노드도 로스터도 고르지 않은 상속 에이전트는 평탄화(`composite.resolve_agents` 뒤의 `default_model.fill`)가 카탈로그의
`default_submodel` · `default_effort` 를 노드에 채운다. 로스터 파일에는 심지 않는다 — 데스크탑 업데이트의 병합이 `roster/` 를
안 건드리므로 씨앗이면 업데이트로 받은 판의 옛 로스터가 계속 `default model` 이었다. 이 파일이 재는 것:

1. 규칙 표 — 고른 값 > 로스터 > 카탈로그 기본(상속 · 표지 없음 · 그 전송로가 싣는 다이얼) > 아무것도. 강도 기본은 실제로 도는
   서브모델이 카탈로그 기본과 같을 때만. 격리 · raw · 다른 모델을 가리키는 노드 · `effort: null` 은 건드리지 않는다.
2. 터미널(PTY) — 실측 표(`hooks.PTY_DIALS`)에 오른 가족만 채우고 launch 에 싣는다. 표가 비면 launch argv 가 바이트 그대로.
3. 경계 둘(Design §2.4) — 목록 병합은 기본을 지우지 않는다, 폴백 사양도 `fill` 을 지나 `_fb_key` 가 같은 키를 본다.
4. 세 벌 — 서버 `resolve` · 웹 `resolvedDefault` · CLI `resolved_default` 가 같은 답을 내고, `engine.submodel` 없는 추적
   로스터 사본에서 칩 글 · 첫 줄에 `default` 글자가 없다(node 로 부른다 — 없으면 skip, `NABLA_REQUIRE_FRONTEND_TOOLS` 면 실패).
"""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from backend import composite, default_model, model_catalog, model_discovery, roster, storage
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.terminal import hooks

from _m2_helpers import MODELS, make_runner, team
from _models import load_models
from _optional import needs_seed_roster

# 카탈로그 한 행 — 숫자 · 이름은 이 파일이 지어낸 것이다(실제 벤더 값이 아니다)
VX = {"id": "vendor-x", "interface": "cli", "command": "claude", "cli_model": "m-cli",
      "submodels": ["m-cli", "m-def", "m-other", "m-quiet"], "efforts": ["low", "high", "max"],
      "submodel_efforts": {"m-quiet": []}, "default_submodel": "m-def", "default_effort": "high"}
CATALOG = {"vendor-x": VX}


def _doc(**extra) -> dict:
    """이 기계의 CLI 를 스캔해 들인 것 — 상속이 기본이다(`roster.default_harness_mode`)."""
    doc = {"id": "vx", "name": "Vendor X", "runtime": "cli", "engine": {"model_id": "vendor-x"}, "harness": {},
           "capabilities": {"agentic": True, "permission": "enforced"}, "provenance": {"source": "harness-catalog"},
           "source": "user", "transport": "headless"}
    for key, val in extra.items():
        if key in ("engine", "harness"):
            doc[key] = {**doc[key], **val}
        else:
            doc[key] = val
    return doc


def _flat(node: dict, doc: dict, catalog=None) -> dict:
    struct = {"meta": {"id": "t", "name": "t"},
              "graph": {"nodes": [{"id": "a", "agent_ref": doc["id"], **node}], "edges": [], "parallel_groups": [],
                        "final_output": "a"}, "policy": {}}
    out = composite.resolve_agents(struct, lambda aid: copy.deepcopy(doc), catalog=catalog or CATALOG)
    return out["graph"]["nodes"][0]


# (이름, 노드 칸, 로스터 칸, 기대 서브모델, 기대 강도 — None 은 키 없음)
RULES = [
    ("nothing picked runs the catalog default pair", {}, {}, "m-def", "high"),
    ("a picked submodel wins and drops the paired effort", {"model": {"id": "vendor-x", "submodel": "m-other"}}, {},
     "m-other", None),
    ("picking the default by name keeps the paired effort", {"model": {"id": "vendor-x", "submodel": "m-def"}}, {},
     "m-def", "high"),
    ("a picked effort wins", {"effort": "low"}, {}, "m-def", "low"),
    ("a roster submodel wins over the catalog", {}, {"engine": {"submodel": "m-other"}}, "m-other", None),
    ("a roster effort wins over the catalog", {}, {"harness": {"effort": "max"}}, "m-def", "max"),
    ("a model with only an id still gets the default", {"model": {"id": "vendor-x"}}, {}, "m-def", "high"),
    ("the CLI marker keeps the CLI's own setting", {}, {"engine": {"model_source": "cli"}}, None, None),
    ("an isolated node runs the catalog model the adapter sends", {"harness_mode": "isolated"}, {}, None, None),
    ("an isolated agent is never filled", {}, {"provenance": {"source": "form"}}, None, None),
]


@pytest.mark.parametrize("name,node,doc_extra,want_sub,want_eff", RULES, ids=[r[0] for r in RULES])
def test_fill_follows_the_rule_table(name, node, doc_extra, want_sub, want_eff):
    n = _flat(node, _doc(**doc_extra))
    assert n["model"].get("submodel") == want_sub, name
    assert n.get("effort") == want_eff and (want_eff is not None or "effort" not in n), name
    # 화면용 해석(`resolve`)이 같은 답을 낸다 — 노드가 고른 것만 picked 로 넘긴다
    picked = (node.get("model") or {}).get("submodel")
    got = default_model.resolve(VX, _doc(**doc_extra), harness_mode=n["harness_mode"], submodel=picked,
                                effort=node.get("effort"))
    shown = got["submodel"] if got["model_from"] != "running" else None
    assert (shown, got["effort"]) == (want_sub, want_eff), name


def test_an_explicit_null_effort_stays_null():
    """Del 의 실행체 노드는 `effort: null` 을 적는다 — '보내지 않음' 을 고른 것이라 기본으로 덮지 않는다."""
    n = _flat({"effort": None}, _doc())
    assert n["model"]["submodel"] == "m-def" and "effort" in n and n["effort"] is None


def test_a_node_pointing_at_another_model_is_left_alone():
    other = {**VX, "id": "vendor-y", "default_submodel": "m-other", "default_effort": "low"}
    n = _flat({"model": {"id": "vendor-y"}}, _doc(), catalog={**CATALOG, "vendor-y": other})
    assert n["model"] == {"id": "vendor-y"} and "effort" not in n


def test_an_entry_without_a_default_is_left_alone():
    bare = {k: v for k, v in VX.items() if not k.startswith("default_")}
    n = _flat({}, _doc(), catalog={"vendor-x": bare})
    assert n["model"] == {"id": "vendor-x"} and "effort" not in n


def test_agy_reads_the_effort_inside_the_name():
    """이름에 강도가 박힌 엔트리 — 원본 행(평탄화)과 목록 조회의 쪼갠 행(화면)이 같은 (base, 강도)를 낸다."""
    from backend.single import split_submodel_efforts

    raw = default_model.raw_catalog()["antigravity"]
    assert raw["default_submodel"] == "Gemini 4 Hydrogen (High)" and "default_effort" not in raw
    assert default_model.catalog_default(raw) == ("Gemini 4 Hydrogen", "high")
    listed = split_submodel_efforts(raw)
    assert (listed["default_submodel"], listed["default_effort"]) == ("Gemini 4 Hydrogen", "high")
    assert default_model.catalog_default(listed) == ("Gemini 4 Hydrogen", "high")
    assert "Gemini 4 Hydrogen" in listed["submodels"] and "high" in listed["submodel_efforts"]["Gemini 4 Hydrogen"]
    assert "xhigh" in listed["submodel_efforts"]["Gemini 4 Hydrogen"]
    assert "Gemini 4 Hydrogen (XHigh)" not in listed["submodels"]


def test_the_cli_marker_and_a_submodel_do_not_mix():
    doc = _doc(engine={"model_source": "cli", "submodel": "m-other"})
    assert any("model_source 'cli' cannot be combined" in e for e in roster.validate_agent(doc))
    assert not any("model_source" in e for e in roster.validate_agent(_doc(engine={"model_source": "cli"})))


def test_an_unknown_model_source_is_refused(tmp_path, monkeypatch):
    """`engine.model_source` 는 스키마의 값(`cli`)만 받는다 — 등록 문이 알 수 없는 값을 400 으로 거절하고 파일을 만들지 않는다(평가 O2)."""
    import shutil

    from fastapi.testclient import TestClient

    from backend.main import create_app
    from _paths import REPO_ROOT

    assert any("must be 'cli'" in e for e in roster.validate_agent(_doc(engine={"model_source": "weird"})))
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    doc = {**_doc(engine={"model_source": "weird"}), "engine": {"model_id": "claude-code", "model_source": "weird"}, "id": "weird"}
    res = TestClient(create_app()).post("/api/registry/roster", json=doc)
    assert res.status_code == 400 and "model_source" in res.json()["detail"]
    assert not (tmp_path / "registry" / "roster" / "weird.json").exists()


@needs_seed_roster
def test_the_real_tracked_roster_runs_named_defaults_in_chat(monkeypatch):
    """`engine.submodel` 없는 추적 로스터 — Chat 의 즉석 노드(headless)가 사람이 고른 기본으로 돈다(2026-10-02 승인, codex 는
    2026-12-13, claude 는 2026-12-22 지시로 옮겼다)."""
    monkeypatch.setenv("NABLA_MOCK", "1")
    from backend import run_prep, runs_api

    want = {"claude": ("claude-opus-5-6", "medium"), "codex": ("gpt-6.3-astra", "medium"),
            "kimi": ("kimi-code/k3", "high"), "grok": ("grok-4.7", "high"), "agy": ("Gemini 4 Hydrogen", "high"),
            "hermes": (None, None), "opencode": (None, None)}
    for aid, (sub, eff) in want.items():
        doc = roster.get_agent(aid)
        assert doc is not None and not (doc.get("engine") or {}).get("submodel"), aid
        prep = run_prep.prepare_structure(runs_api._agent_solo_structure(aid, doc))
        assert prep.ok, (aid, prep.detail())
        node = prep.structure["graph"]["nodes"][0]
        assert (node["model"].get("submodel"), node.get("effort")) == (sub, eff), aid


# ── 터미널(PTY) ─────────────────────────────────────────────────────────────────────────────
CLAUDE_ROW = {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv",
              "yolo": ["--dangerously-skip-permissions"], "env": None}
KIMI_ROW = {"id": "kimi", "detect": "kimi", "launch": ["kimi"], "inject": "stdin-after-start", "yolo": ["--yolo"]}
MEASURED = {"claude": {"model": ["--model", "{model}"],
                       "effort": {"args": ["--effort", "{effort}"], "settings_env": "CLAUDE_CODE_EFFORT_LEVEL"}},
            "kimi": {"model": ["-m", "{model}"], "effort": {"env": "KIMI_MODEL_THINKING_EFFORT"}}}


@pytest.fixture
def claude_row(monkeypatch):
    from backend import harness_catalog

    monkeypatch.setattr(harness_catalog, "row_for", lambda agent_id, command: CLAUDE_ROW)
    return CLAUDE_ROW


def test_terminal_nodes_are_filled_only_with_the_dials_their_launch_carries(claude_row, monkeypatch):
    doc = _doc(transport="pty")
    monkeypatch.setattr(hooks, "PTY_DIALS", {})
    n = _flat({}, doc)
    assert n["transport"] == "pty" and n["model"] == {"id": "vendor-x"} and "effort" not in n, \
        "실측 전 — 실리지 않을 이름을 노드(기록 · 게이트)가 주장하면 안 된다"
    monkeypatch.setattr(hooks, "PTY_DIALS", {"claude": {"model": ["--model", "{model}"]}})
    n = _flat({}, doc)
    assert n["model"]["submodel"] == "m-def" and "effort" not in n, "모델만 싣는 가족은 강도를 채우지 않는다"
    monkeypatch.setattr(hooks, "PTY_DIALS", MEASURED)
    n = _flat({}, doc)
    assert (n["model"]["submodel"], n["effort"]) == ("m-def", "high")
    assert default_model.resolve(VX, doc, harness_mode="inherit", carries=hooks.pty_dials(CLAUDE_ROW))["effort"] == "high"


def test_an_empty_dial_table_leaves_the_launch_argv_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "PTY_DIALS", {})
    for api_base in (None, "http://127.0.0.1:8000"):
        plain = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base=api_base, cwd=tmp_path, session_uuid="u-1",
                                   python="C:/py/python.exe")
        dialed = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base=api_base, cwd=tmp_path, session_uuid="u-1",
                                    model="m-def", effort="high", python="C:/py/python.exe")
        assert dialed == plain
    assert hooks.launch_env(KIMI_ROW, effort="high") == {} and hooks.pty_dials(CLAUDE_ROW) == ()


def test_a_measured_family_gets_its_dials_at_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "PTY_DIALS", MEASURED)
    _, tail = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base=None, cwd=tmp_path, session_uuid="u-1",
                                 model="m-def", effort="low", model_command="claude")
    assert tail[tail.index("--model") + 1] == "m-def" and tail[tail.index("--effort") + 1] == "low"
    assert json.loads(tail[tail.index("--settings") + 1]) == {"env": {"CLAUDE_CODE_EFFORT_LEVEL": "low"}}
    # 훅이 이미 --settings 를 들면 같은 JSON 에 합친다 — 두 번 주지 않는다
    _, tail = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base="http://127.0.0.1:8000", cwd=tmp_path,
                                 session_uuid="u-1", model="m-def", effort="low", model_command="claude",
                                 python="C:/py/python.exe")
    assert tail.count("--settings") == 1
    settings = json.loads(tail[tail.index("--settings") + 1])
    assert set(settings) == {"hooks", "env"} and settings["env"] == {"CLAUDE_CODE_EFFORT_LEVEL": "low"}
    _, tail = hooks.launch_extra(KIMI_ROW, None, "sid1", api_base=None, cwd=tmp_path, model="kimi-code/k3",
                                 effort="high", model_command="kimi")
    assert tail[-2:] == ["-m", "kimi-code/k3"] and "--effort" not in tail
    assert hooks.launch_env(KIMI_ROW, effort="high") == {"KIMI_MODEL_THINKING_EFFORT": "high"}


@pytest.mark.parametrize("command", ["codex", None, "no-such-cli"],
                         ids=["another vendor's entry", "an unknown entry", "a command with no family"])
def test_a_terminal_takes_no_model_name_from_another_vendor(tmp_path, monkeypatch, command):
    """덧붙임 7 의 방어선 — launch 는 노드의 모델 엔트리가 그 행 자신의 것(명령이 같은 가족)일 때만 모델을 싣는다. 러너가 행을
    잘못 고른 길이 남아도 `claude --model gpt-…` 꼴로 뜨지 않는다. 강도는 이 규칙과 상관없다(행의 가족이 정한다)."""
    monkeypatch.setattr(hooks, "PTY_DIALS", MEASURED)
    _, tail = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base=None, cwd=tmp_path, session_uuid="u-1",
                                 model="gpt-5.6-luna", effort="low", model_command=command)
    assert "--model" not in tail and "gpt-5.6-luna" not in tail
    assert tail[tail.index("--effort") + 1] == "low"


def test_the_pty_session_carries_only_the_measured_dials(tmp_path, monkeypatch):
    from backend import answer_source
    from backend.executor.sessions import PtySession
    from backend.terminal import idle
    from backend.terminal import session as term

    from tests.engine.test_transport_pty import SCREEN, _FakeTerm

    opened: dict = {}

    def open_session(argv, *, cwd=None, env=None, session_id=None, **kw):
        opened.update(argv=list(argv), env=dict(env or {}))
        return _FakeTerm(SCREEN, session_id)

    async def wait_idle(session, **kw):
        return "idle"

    monkeypatch.setattr(term, "open_session", open_session)
    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)
    spec = {"id": "n", "model": {"id": "claude-code", "submodel": "m-def"}, "effort": "low"}
    monkeypatch.setattr(hooks, "PTY_DIALS", {})
    asyncio.run(PtySession(CLAUDE_ROW, env={"PATH": "x"}).send("hi", spec, tmp_path))
    assert "--model" not in opened["argv"] and "--effort" not in opened["argv"], "표에 없으면 지금처럼 CLI 자기 설정"
    monkeypatch.setattr(hooks, "PTY_DIALS", {"claude": {"model": ["--model", "{model}"]}})
    asyncio.run(PtySession(CLAUDE_ROW, env={"PATH": "x"}).send("hi", spec, tmp_path))
    argv = opened["argv"]
    assert argv[argv.index("--model") + 1] == "m-def" and "--effort" not in argv
    # 다른 벤더의 노드 모델은 그 TUI 의 launch 에 안 실린다 — 세션이 엔트리의 명령을 찾아 넘긴다(덧붙임 7)
    asyncio.run(PtySession(CLAUDE_ROW, env={"PATH": "x"}).send(
        "hi", {**spec, "model": {"id": "codex", "submodel": "gpt-5.6-luna"}}, tmp_path))
    assert "--model" not in opened["argv"] and "gpt-5.6-luna" not in opened["argv"]
    monkeypatch.setattr(hooks, "PTY_DIALS", MEASURED)
    asyncio.run(PtySession(KIMI_ROW, env={"PATH": "x"}).send("hi", {**spec, "effort": "high"}, tmp_path))
    assert opened["env"]["KIMI_MODEL_THINKING_EFFORT"] == "high" and opened["env"]["PATH"] == "x"
    assert "-m" not in opened["argv"], "claude-code 엔트리의 이름은 kimi TUI 에도 안 실린다"


@needs_seed_roster
def test_a_terminal_node_with_a_pick_its_launch_cannot_carry_is_warned(claude_row, monkeypatch):
    from backend.schema.validator import validate_structure

    def struct(**node):
        return {"meta": {"id": "w", "name": "w", "version": 1, "status": "draft"},
                "graph": {"nodes": [{"id": "a", "agent_ref": "claude", "role_prompt": "r", "output_contract": "prose",
                                     **node}], "edges": [], "parallel_groups": [], "final_output": "a"},
                "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}

    def warned(res):
        return [w for w in res.warnings if "runs in a terminal" in w]

    monkeypatch.setattr(hooks, "PTY_DIALS", {})
    reg = storage.registry_dir()
    picked = struct(transport="pty", model={"id": "claude-code", "submodel": "claude-opus-5-5"}, effort="high")
    got = warned(validate_structure(picked, reg))
    assert len(got) == 1 and "takes no model or effort at launch" in got[0]
    assert warned(validate_structure(struct(transport="pty"), reg)) == [], "아무도 안 골랐으면 채우지도 않고 경고도 없다"
    assert warned(validate_structure({**picked, "graph": {**picked["graph"], "nodes": [
        {**picked["graph"]["nodes"][0], "transport": "headless"}]}}, reg)) == []
    monkeypatch.setattr(hooks, "PTY_DIALS", MEASURED)
    assert warned(validate_structure(picked, reg)) == [], "실측으로 오른 가족은 싣는다"


# ── 경계 둘(Design §2.4) ──────────────────────────────────────────────────────────────────────
def test_discovery_keeps_the_catalog_default_in_the_list(monkeypatch):
    """계열별 최신만 남기는 claude 정리가 기본과 같은 계열의 더 새 빌드를 보아도 기본은 목록에 남는다(§2.4 (1)).

    이름은 카탈로그에서 셈한다 - 기본을 리터럴로 박았더니 2026-12-13 에 기본이 Sonnet 5.5 에서 Opus 5.5 로 옮겨지며 같이 빨개졌다."""
    entry = next(m for m in load_models(storage.registry_dir()) if m["id"] == "claude-code")
    default = entry["default_submodel"]
    family, version, _ = model_discovery._claude_fv(default)
    newer = f"claude-{family}-{version[0] + 1}"                             # 같은 계열의 더 새 빌드(지어낸 이름)
    older = next(s for s in entry["submodels"] if s != default and (model_discovery._claude_fv(s) or ("",))[0] == family)
    monkeypatch.setattr(model_discovery, "discover_claude",
                        lambda wait=False: {"submodels": [newer], "labels": {}, "efforts": {}})
    merged = model_discovery.apply_discovery([entry])[0]
    assert newer in merged["submodels"] and default in merged["submodels"]
    assert older not in merged["submodels"], "기본이 아닌 옛 계열 이름은 지금처럼 숨는다"
    plain = {k: v for k, v in entry.items() if k not in ("default_submodel", "default_effort")}
    assert default not in model_discovery.apply_discovery([plain])[0]["submodels"], "기본이 없으면 종전 정리"


class _FailFirst(MockAdapter):
    calls: list = []

    async def call(self, prompt, node_spec, ws, **kw):
        ref = node_spec.get("model") or {}
        type(self).calls.append((ref.get("id"), ref.get("submodel")))
        return AdapterResult(text="", ok=False, error="boom", duration=0.0)


@pytest.mark.parametrize("fallback,calls", [
    ({"id": "claude-code"}, 1),
    ({"id": "claude-code", "submodel": "claude-sonnet-5-5"}, 2),
], ids=["an id-only fallback resolves to the same default and is skipped", "a fallback that names another build is tried"])
@needs_seed_roster
def test_fallbacks_pass_the_same_fill_before_the_runner_keys_them(tmp_path, fallback, calls):
    """폴백 사양도 주 노드와 같은 `fill` 을 지난다(§2.4 (2)) — `{id}` 폴백이 기본으로 풀려 `_fb_key` 가 같은 키를 본다."""
    doc = roster.get_agent("claude")
    struct = team([{"id": "a", "agent_ref": "claude", "transport": "headless", "role_prompt": "r",
                    "output_contract": "prose", "fallback_models": [fallback]}], [], "a")
    flat = composite.resolve_agents(struct, lambda aid: copy.deepcopy(doc))
    node = flat["graph"]["nodes"][0]
    assert node["model"] == {"id": "claude-code", "submodel": "claude-opus-5-6"}
    assert node["fallback_models"][0]["submodel"] == fallback.get("submodel", "claude-opus-5-6")
    _FailFirst.calls = []
    asyncio.run(make_runner(flat, tmp_path, factory=lambda e: _FailFirst(e), mock_headless=True).run())
    assert len(_FailFirst.calls) == calls, _FailFirst.calls
    assert _FailFirst.calls[0] == ("claude-code", "claude-opus-5-6")


def test_models_fixture_is_the_registry():
    """러너 픽스처(`_m2_helpers.MODELS`)가 원본 카탈로그라 위 폴백 테스트가 실제 기본을 본다."""
    assert next(m for m in MODELS if m["id"] == "claude-code")["default_submodel"] == "claude-opus-5-6"


# ── 세 벌(서버 · 웹 · CLI) ─────────────────────────────────────────────────────────────────────
def _agy_split() -> dict:
    from backend.single import split_submodel_efforts

    return split_submodel_efforts(default_model.raw_catalog()["antigravity"])


API_X = {"id": "api-x", "interface": "api", "api": {"model": "a-def"}, "submodels": ["a-def", "a-pro"],
         "efforts": ["low", "high"], "effort_vendor_default": "high"}
# (엔트리, 로스터 칸, 하네스 모드, 싣는 다이얼, 고른 서브모델, 고른 강도)
COPIES = [
    (VX, {}, "inherit", ["model", "effort"], "", ""),
    (VX, {}, "inherit", ["model"], "", ""),
    (VX, {}, "inherit", [], "", ""),
    (VX, {}, "inherit", ["model", "effort"], "m-other", ""),
    (VX, {}, "inherit", ["model", "effort"], "m-def", "low"),
    (VX, {"engine": {"submodel": "m-other"}}, "inherit", ["model", "effort"], "", ""),
    (VX, {"engine": {"submodel": "m-def"}}, "inherit", ["model", "effort"], "", ""),
    (VX, {"harness": {"effort": "max"}}, "inherit", ["model", "effort"], "", ""),
    (VX, {"engine": {"model_source": "cli"}}, "inherit", ["model", "effort"], "", ""),
    (VX, {}, "isolated", ["model", "effort"], "", ""),
    (VX, {}, None, ["model", "effort"], "", ""),
    # 터미널 노드 — 로스터 값도 그 launch 가 싣는 다이얼만(Design §18 의 1)
    (VX, {"engine": {"submodel": "m-other"}}, "inherit", [], "", ""),
    (VX, {"engine": {"submodel": "m-other"}}, "inherit", ["model"], "", ""),
    (VX, {"harness": {"effort": "max"}}, "inherit", ["model"], "", ""),
    (VX, {"harness": {"effort": "max"}, "engine": {"submodel": "m-def"}}, "inherit", ["model"], "", ""),
    # 노드가 고른 값도 같다(Design §18 덧붙임 5)
    (VX, {}, "inherit", [], "m-other", "low"),
    (VX, {}, "inherit", ["model"], "m-other", "low"),
    (VX, {"engine": {"submodel": "m-def"}, "harness": {"effort": "max"}}, "inherit", [], "m-other", "low"),
    (API_X, {}, "isolated", ["model", "effort"], "", ""),
    ("agy-raw", {}, "inherit", ["model", "effort"], "", ""),
    ("agy-split", {}, "inherit", ["model", "effort"], "", ""),
    ("agy-raw", {}, "isolated", ["model", "effort"], "", ""),
]


def _copy_entry(entry):
    return default_model.raw_catalog()["antigravity"] if entry == "agy-raw" else _agy_split() if entry == "agy-split" else entry


def test_the_three_copies_resolve_the_same_way(tmp_path):
    """서버 `default_model.resolve` · 웹 `resolvedDefault` · CLI `resolved_default` 가 같은 표에서 같은 답을 낸다. CLI 채팅의 턴은
    headless 라 다이얼을 다 싣는 행만 CLI 에 먹인다. 웹은 출처 이름을 camelCase 로 낸다."""
    from backend.tui import model as M
    from tests.surface.test_effort_parity import _js

    calls, expected = [], []
    for entry, extra, mode, carries, sub, eff in COPIES:
        entry = _copy_entry(entry)
        doc = _doc(**extra)
        want = default_model.resolve(entry, doc, harness_mode=mode, carries=tuple(carries), submodel=sub or None,
                                     effort=eff or None)
        want = {"submodel": want["submodel"] or "", "modelFrom": want["model_from"], "effort": want["effort"] or "",
                "effortFrom": want["effort_from"]}
        expected.append((entry.get("id"), extra, mode, carries, sub, eff, want))
        calls.append(("resolvedDefault", [entry, doc, {"mode": mode, "carries": carries, "submodel": sub, "effort": eff}]))
        if carries == ["model", "effort"]:
            t = M.agents_from([], [{**doc, "effective_harness_mode": mode or "isolated"}])[0]
            got = M.resolved_default(M.model_info(entry), t, submodel=sub or None, effort=eff or None)
            assert {"submodel": got["submodel"], "modelFrom": got["model_from"], "effort": got["effort"],
                    "effortFrom": got["effort_from"]} == want, ("CLI", entry.get("id"), extra, mode, sub, eff)
    for (eid, extra, mode, carries, sub, eff, want), got in zip(expected, _js(tmp_path, calls, "copies")):
        assert got == want, ("web", eid, extra, mode, carries, sub, eff)


@pytest.fixture
def served(tmp_path, monkeypatch):
    """registry 사본 위의 앱 — 화면 두 벌이 읽는 응답(`/api/registry/roster` · `/api/registry/models`)을 그대로 쓴다."""
    import shutil

    from fastapi.testclient import TestClient

    from backend.main import create_app
    from _paths import REPO_ROOT

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setenv("NABLA_MOCK", "1")
    http = TestClient(create_app())
    return http.get("/api/registry/roster").json(), http.get("/api/registry/models").json()


@needs_seed_roster
def test_an_old_roster_shows_and_runs_a_named_default(served, tmp_path):
    """`engine.submodel` 없는 추적 로스터 — 상속 에이전트마다 서버가 Chat 턴에 싣는 것을 웹 칩과 CLI 첫 줄이 같은 이름으로 말하고,
    칩 글 · 메뉴 첫 줄 · Build 인스펙터 첫 옵션에 `default` 글자가 없다(마스터 플랜 §2 의 ux02 수용 기준)."""
    from backend import run_prep, runs_api
    from backend.tui import model as M
    from tests.surface.test_effort_parity import _js

    agents, models = served
    by_id = {m["id"]: m for m in models}
    # 훑는 대상은 추적되는 데스크탑 에이전트다(`test_the_real_tracked_roster_runs_named_defaults_in_chat` 의 `want` 와 같은 id).
    # `served` 는 체크아웃의 registry 를 통째로 복사하므로, 이 기계에서 채택한 추적 안 된 에이전트(카탈로그 행이 없거나 submodel 을 든)까지
    # 훑으면 무엇이 깔렸느냐로 시험이 갈린다(쌓은 가지 맨 위의 통합 검토 — 카탈로그 행 없는 에이전트에서 prepare 가 실패했다).
    tracked = {"claude", "codex", "kimi", "grok", "agy", "hermes", "opencode"}
    inherit = [a for a in agents if a["id"] in tracked and a.get("effective_harness_mode") == "inherit"]
    assert {a["id"] for a in inherit} == tracked
    calls, cases = [], []
    for agent in inherit:
        assert not (agent.get("engine") or {}).get("submodel"), agent["id"]
        entry = by_id.get((agent.get("engine") or {}).get("model_id") or agent["id"])
        prep = run_prep.prepare_structure(runs_api._agent_solo_structure(agent["id"], roster.get_agent(agent["id"])))
        assert prep.ok, (agent["id"], prep.detail())
        node = prep.structure["graph"]["nodes"][0]
        ran = ((node.get("model") or {}).get("submodel") or "", node.get("effort") or "")
        calls += [("rosterChoices", [agent, entry, None]),
                  ("nodeResolved", [{"id": "n", "agent_ref": agent["id"]}, agent, entry]),
                  ("firstModelLabel", [entry, {"submodel": ""}])]
        cases.append((agent, entry, ran))
    out = iter(_js(tmp_path, calls, "old-roster"))
    for agent, entry, ran in cases:
        chips, build, own = next(out), next(out), next(out)
        t = M.agents_from([], [agent])[0]
        info = M.model_info(entry)
        assert (chips["running"]["submodel"], chips["running"]["effort"]) == ran, agent["id"]
        assert (M.resolved_default(info, t)["submodel"], M.resolved_default(info, t)["effort"]) == ran, agent["id"]
        shown = [chips["model"].get("label", ""), chips["effort"].get("label", "")]
        shown += [c["options"][0]["label"] for c in (chips["model"], chips["effort"]) if c["visible"]]
        shown += [M.first_model_label(info, t), M.own_effort_label(t, info)]
        assert not any("default" in s.lower() for s in shown), (agent["id"], shown)
        if ran[0]:
            assert chips["model"]["label"] in (ran[0], info.label(ran[0])) or not chips["model"]["visible"], agent["id"]
        # Build 노드 — 터미널 노드는 실측 표(`pty_carries`)가 실어 주는 것만 채워진다. 표가 비면 CLI 자기 설정이다
        carries = agent.get("pty_carries") or []
        if agent.get("effective_transport") == "pty" and "model" not in carries:
            assert build["submodel"] == "" and own == "CLI's own setting", agent["id"]
        else:
            assert build["submodel"] == ran[0], agent["id"]


def test_the_measured_dial_table_names_known_families_only():
    """`PTY_DIALS` 는 실측으로만 채운다(D130) — 가족 이름은 답 리더의 낱말이고, 모델 틀은 `{model}` 자리를 든다. 2026-10-02 실측에서
    오른 것은 claude 의 모델 하나다(강도 · codex · kimi 는 미측정 — Design §7.4 결과 표)."""
    from backend.answer_source import family_of_command

    for family, spec in hooks.PTY_DIALS.items():
        assert family_of_command(family) == family, family
        assert set(spec) <= {"model", "effort"}, family
        if "model" in spec:
            assert any("{model}" in part for part in spec["model"]), family
    assert hooks.PTY_DIALS == {"claude": {"model": ["--model", "{model}"]}}
    assert hooks.pty_dials(CLAUDE_ROW) == ("model",) and hooks.pty_dials(KIMI_ROW) == ()


# ── 씨앗 빌드 · 판 상승 병합과의 맞물림(Design §2.5) ───────────────────────────────────────────────
#: 사람이 고른 기본 - 2026-10-02 승인. codex 는 2026-12-13, claude-code 는 2026-12-22 지시(참조 플랫폼의 기본과 맞춘다)로 옮겼다
APPROVED = {"claude-code": ("claude-opus-5-6", "medium"), "codex": ("gpt-6.3-astra", "medium"),
            "kimi": ("kimi-code/k3", "high"), "grok-cli": ("grok-4.7", "high"),
            "antigravity": ("Gemini 4 Hydrogen (High)", None), "dsh-acp": ("deepseek-official/deepseek-flash", "high")}


def test_the_seed_build_accepts_the_catalog_defaults():
    """씨앗 빌드(`scripts/build_seed.py` 의 `seed_models`)는 내장 행을 통째로 옮기고 `storage.validate_model_entry` 를 관문으로 쓴다 —
    기본 칸이 등록 불변식에 어긋나면 빌드가 멈춘다. claude-code 는 씨앗에서만 `cli_model` 이 바뀌고(추적본은 과금 표지가 있는 현행 Fable,
    씨앗은 표지 없는 모델) `default_submodel` 은 그대로다(다른 칸이라 둘 다 맞다)."""
    import sys

    from _paths import REPO_ROOT

    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import build_seed

    rows = load_models()
    seeded = {r["id"]: r for r in build_seed.seed_models(rows, [])}
    for mid, row in seeded.items():
        # 씨앗 행에는 모델 목록이 없다 — 카탈로그를 입힌 행으로 잰다(`build_seed.seed_models` 와 같다)
        assert storage.validate_model_entry(model_catalog.project_row(row), projected=True) == [], mid
    claude = seeded["claude-code"]
    assert next(r for r in rows if r["id"] == "claude-code")["cli_model"] == "claude-fable-5-2"      # 추적본 - 씨앗만 바꾼다
    assert claude["cli_model"] == build_seed.SEED_CLAUDE_DEFAULT == "claude-opus-5-6"
    assert claude["default_submodel"] == "claude-opus-5-6"
    assert {mid: (r.get("default_submodel"), r.get("default_effort"))
            for mid, r in seeded.items() if r.get("default_submodel")} == APPROVED


def test_a_version_bump_carries_the_new_seed_defaults(tmp_path):
    """판 상승 병합(`bootstrap._merge_models`)은 내장 행을 새 씨앗 행으로 바꾸고 `submodels` 하나만 이어받는다 — 기본 칸은 늘 새
    씨앗의 값을 따르고, 새로 고침이 더한 이름은 남으며, 합친 행이 등록 불변식을 지난다."""
    from backend import bootstrap
    from tests.engine.test_bootstrap import _model, _models, _write, make_seed

    root = tmp_path / "root"
    # 명령 claude — 내장 어댑터가 도는 선언이라 등록 검사 전체(어댑터 포함)를 지날 수 있다
    old = _model("cc", ["m1", "m2"], command="claude", efforts=["low", "high"])
    bootstrap.ensure_root(root, make_seed(tmp_path, "1.0.0", models=[old]), "1.0.0")
    assert "default_submodel" not in _models(root)["cc"]                      # 옛 씨앗 — 기본 칸이 없다
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows[0]["submodels"] = ["m1", "m2", "m-live"]                             # 새로 고침이 더한 이름
    _write(root / "registry" / "models.json", json.dumps(rows))
    new = _model("cc", ["m1", "m2", "m3"], command="claude", efforts=["low", "high"], default_submodel="m3",
                 default_effort="high")
    bootstrap.ensure_root(root, make_seed(tmp_path, "1.1.0", models=[new]), "1.1.0")
    row = _models(root)["cc"]
    assert (row["default_submodel"], row["default_effort"]) == ("m3", "high")
    assert row["submodels"] == ["m1", "m2", "m3", "m-live"]
    assert storage.validate_model_entry(row) == []
    # 다음 판이 기본을 바꾸면 그 값을 따른다 — 사용자의 선택은 로스터(engine.submodel · harness.effort · engine.model_source)에 있다
    newer = {**new, "default_submodel": "m2", "default_effort": "low"}
    bootstrap.ensure_root(root, make_seed(tmp_path, "1.2.0", models=[newer]), "1.2.0")
    row = _models(root)["cc"]
    assert (row["default_submodel"], row["default_effort"]) == ("m2", "low") and "m-live" in row["submodels"]


def test_builtin_defaults_have_no_write_path(tmp_path, monkeypatch):
    """내장 행의 기본 칸에 쓰는 길이 없다 — 있으면 그 값은 업데이트마다 조용히 되돌아간다. 등록 폼(`POST /api/registry/models`)은
    내장 엔트리 수정을 400 으로 거부하고, 내장 행에 쓰는 유일한 길인 목록 새로 고침(`storage.set_submodels`)은 `submodels` 만 바꾸며
    기본이 빠지는 목록은 파일에 쓰지 않는다."""
    import shutil

    from fastapi.testclient import TestClient

    from backend.main import create_app
    from _paths import REPO_ROOT

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    path = tmp_path / "registry" / "models.json"
    before = path.read_bytes()
    # 카탈로그가 채우는 칸(`catalog` · `endpoint`)은 입력으로 받지 않는다 — 폼이 되돌려 보내는 모양(계산 칸을 뺀 투영 행)으로 시험한다
    claude = {k: v for k, v in next(r for r in load_models(tmp_path / "registry") if r["id"] == "claude-code").items()
              if k not in model_catalog.COMPUTED_KEYS}
    res = TestClient(create_app()).post("/api/registry/models", json={**claude, "default_submodel": "claude-opus-5-6"})
    assert res.status_code == 400 and "built-in model" in res.json()["detail"]
    assert path.read_bytes() == before
    agy = next(r for r in load_models(tmp_path / "registry") if r["id"] == "antigravity")
    row = storage.set_submodels("antigravity", [*agy["submodels"], "Gemini 9.9 Flash (High)"])
    assert row["default_submodel"] == agy["default_submodel"] and "default_effort" not in row
    written = next(r for r in json.loads(path.read_text(encoding="utf-8")) if r["id"] == "antigravity")
    assert written["default_submodel"] == agy["default_submodel"]
    narrowed = path.read_bytes()
    with pytest.raises(ValueError, match="default_submodel"):
        storage.set_submodels("antigravity", [s for s in agy["submodels"] if s != agy["default_submodel"]])
    assert path.read_bytes() == narrowed


# ── 평가 뒤 F1(Design §18 의 1 · 덧붙임 5) — 터미널 노드에는 출처와 상관없이 launch 가 싣는 값만 ─────────────────
@pytest.mark.parametrize("dials,node,doc_extra,want_sub,want_eff", [
    ({}, {"transport": "pty"}, {"engine": {"submodel": "m-other"}}, None, None),
    ({}, {"transport": "pty"}, {"harness": {"effort": "max"}}, None, None),
    ({"claude": {"model": ["--model", "{model}"]}}, {"transport": "pty"}, {"harness": {"effort": "max"}}, "m-def", None),
    ({"claude": {"model": ["--model", "{model}"]}}, {"transport": "pty"}, {"engine": {"submodel": "m-other"}}, "m-other", None),
    ({}, {"transport": "headless"}, {"engine": {"submodel": "m-other"}, "harness": {"effort": "max"}}, "m-other", "max"),
    # 노드가 스스로 고른 값도 같다 — 원본 구조에는 남고 검증기가 WARNING 으로 알린다(덧붙임 5)
    ({}, {"transport": "pty", "model": {"id": "vendor-x", "submodel": "m-quiet"}, "effort": "low"}, {}, None, None),
    ({"claude": {"model": ["--model", "{model}"]}}, {"transport": "pty", "model": {"id": "vendor-x", "submodel": "m-quiet"},
                                                    "effort": "low"}, {}, "m-quiet", None),
    ({}, {"transport": "pty", "effort": "low"}, {"engine": {"submodel": "m-other"}}, None, None),
    ({}, {"transport": "headless", "model": {"id": "vendor-x", "submodel": "m-quiet"}, "effort": "low"}, {}, "m-quiet", "low"),
], ids=["roster model on a terminal that takes none", "roster effort on a terminal that takes none",
        "roster effort on a terminal that takes only the model", "roster model on a terminal that takes the model",
        "headless keeps both", "node picks on a terminal that takes none", "node picks on a terminal that takes only the model",
        "a node effort beside a roster model on a terminal that takes none", "node picks on headless stay"])
def test_terminal_nodes_drop_the_values_their_launch_cannot_carry(claude_row, monkeypatch, dials, node, doc_extra,
                                                                  want_sub, want_eff):
    monkeypatch.setattr(hooks, "PTY_DIALS", dials)
    n = _flat(node, _doc(**doc_extra))
    assert n["model"].get("submodel") == want_sub
    assert n.get("effort") == want_eff and (want_eff is not None or "effort" not in n)
    carries = hooks.pty_dials(CLAUDE_ROW) if n["transport"] == "pty" else default_model.DIALS
    got = default_model.resolve(VX, _doc(**doc_extra), harness_mode="inherit", carries=carries,
                                submodel=(node.get("model") or {}).get("submodel"), effort=node.get("effort"))
    assert (got["submodel"], got["effort"]) == (want_sub, want_eff)


def _roster_copy(base: str, **extra) -> dict:
    doc = copy.deepcopy(roster.get_agent(base))
    for key, val in extra.items():
        doc[key] = {**(doc.get(key) or {}), **val}
    return doc


@needs_seed_roster
def test_a_terminal_codex_node_does_not_claim_the_roster_model(tmp_path):
    """codex 는 터미널 launch 에 모델을 싣지 않는다(2026-10-02 실측 — 미측정) — 로스터가 `engine.submodel` 을 적어도 평탄 노드 ·
    run 의 `model_resolution` 은 그 이름을 주장하지 않고, 검증기가 로스터의 설정이 안 실린다고 알린다."""
    from backend.schema.validator import validate_structure

    doc = _roster_copy("codex", engine={"submodel": "gpt-5.6-luna"})
    assert roster.default_transport(doc) == "pty" and "model" not in hooks.pty_dials(harness_catalog_row("codex"))
    struct = team([{"id": "a", "agent_ref": "codex", "role_prompt": "r", "output_contract": "prose"}], [], "a")
    flat = composite.resolve_agents(struct, lambda aid: copy.deepcopy(doc))
    node = flat["graph"]["nodes"][0]
    assert node["transport"] == "pty" and node["model"] == {"id": "codex"} and "effort" not in node
    out = asyncio.run(make_runner(flat, tmp_path, mock_headless=True).run())
    assert out["model_resolution"]["a"] == "codex"
    headless = composite.resolve_agents(team([{"id": "a", "agent_ref": "codex", "transport": "headless", "role_prompt": "r",
                                               "output_contract": "prose"}], [], "a"), lambda aid: copy.deepcopy(doc))
    assert headless["graph"]["nodes"][0]["model"] == {"id": "codex", "submodel": "gpt-5.6-luna"}     # headless 는 그대로


@needs_seed_roster
def test_a_terminal_codex_node_does_not_claim_the_model_it_picked(served, tmp_path):
    """덧붙임 5 — 노드가 스스로 고른 모델도 터미널 launch 가 싣지 않으면 평탄 노드에 남지 않는다: 서브모델 없는 평탄 노드 · run 의
    `model_resolution` 은 맨 id · 검증기 WARNING 하나 · 원본 구조(저장되는 노드 값)는 그대로. 세 벌이 같은 답이다 — 터미널 노드는
    서버 해석과 웹 `nodeResolved` 가 둘 다 '아무것도 안 실림', 같은 고름의 headless 짝은 서버 · 웹 · CLI 가 둘 다 그 모델."""
    from backend.schema.validator import validate_structure
    from backend.tui import model as M
    from tests.surface.test_effort_parity import _js

    agents, models = served
    agent = next(a for a in agents if a["id"] == "codex")
    entry = next(m for m in models if m["id"] == "codex")
    assert agent["effective_transport"] == "pty" and agent["pty_carries"] == []
    picked = {"id": "codex", "submodel": "gpt-5.6-luna"}
    raw = {"id": "a", "agent_ref": "codex", "model": dict(picked), "role_prompt": "r", "output_contract": "prose"}
    struct = team([copy.deepcopy(raw)], [], "a")
    before = json.dumps(struct, sort_keys=True)
    warns = [w for w in validate_structure(struct, storage.registry_dir()).warnings if "runs in a terminal" in w]
    assert warns == ["Node 'a': runs in a terminal and codex takes no model at launch — it starts with the CLI's own setting"]
    flat = composite.resolve_agents(struct)
    node = flat["graph"]["nodes"][0]
    assert node["transport"] == "pty" and node["model"] == {"id": "codex"} and "effort" not in node
    out = asyncio.run(make_runner(flat, tmp_path, mock_headless=True).run())
    assert out["model_resolution"]["a"] == "codex"
    assert json.dumps(struct, sort_keys=True) == before

    doc, row = roster.get_agent("codex"), default_model.raw_catalog()["codex"]
    none = {"submodel": None, "model_from": "none", "effort": None, "effort_from": "none"}
    luna = {"submodel": "gpt-5.6-luna", "model_from": "picked", "effort": None, "effort_from": "none"}
    on_pty = default_model.resolve(row, doc, harness_mode="inherit", carries=default_model.node_carries(node, row),
                                   submodel=picked["submodel"])
    headless = default_model.resolve(row, doc, harness_mode="inherit", submodel=picked["submodel"])
    assert (on_pty, headless) == (none, luna)
    web = _js(tmp_path, [("nodeResolved", [raw, agent, entry]), ("nodeResolved", [{**raw, "transport": "headless"}, agent, entry])],
              "picked")
    as_web = lambda r: {"submodel": r["submodel"] or "", "modelFrom": r["model_from"], "effort": r["effort"] or "",  # noqa: E731
                        "effortFrom": r["effort_from"]}
    assert web == [as_web(none), as_web(luna)]
    cli = M.resolved_default(M.model_info(entry), M.agents_from([], [agent])[0], submodel=picked["submodel"])
    assert cli == {**luna, "effort": ""}                              # CLI 채팅의 턴은 언제나 headless 다


def harness_catalog_row(family: str) -> dict:
    from backend import harness_catalog

    return harness_catalog.get(family)


@needs_seed_roster
def test_the_validator_names_a_roster_setting_a_terminal_cannot_carry(tmp_path, monkeypatch):
    """검증기 WARNING 은 로스터가 고른 값까지 본다 — codex 의 모델 · claude 의 강도(실측으로 claude 는 모델만 싣는다)."""
    import shutil

    from backend.schema.validator import validate_structure
    from _paths import REPO_ROOT

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    roster_dir = tmp_path / "registry" / "roster"
    for base, extra in (("codex", {"engine": {"submodel": "gpt-5.6-luna"}}), ("claude", {"harness": {"effort": "max"}})):
        doc = json.loads((roster_dir / f"{base}.json").read_text(encoding="utf-8"))
        for key, val in extra.items():
            doc[key] = {**(doc.get(key) or {}), **val}
        (roster_dir / f"{base}.json").write_text(json.dumps(doc), encoding="utf-8")

    def warned(aid, **node):
        struct = team([{"id": "a", "agent_ref": aid, "role_prompt": "r", "output_contract": "prose", **node}], [], "a")
        return [w for w in validate_structure(struct, tmp_path / "registry").warnings if "runs in a terminal" in w]

    got = warned("codex")
    assert len(got) == 1 and "codex takes no model at launch — the agent's model setting is not applied" in got[0]
    got = warned("claude")
    assert len(got) == 1 and "claude takes no effort at launch — the agent's effort setting is not applied" in got[0]
    assert warned("codex", transport="headless") == [] and warned("claude", transport="headless") == []
    flat = composite.resolve_agents(team([{"id": "a", "agent_ref": "claude", "role_prompt": "r", "output_contract": "prose"}],
                                         [], "a"))["graph"]["nodes"][0]
    assert flat["model"] == {"id": "claude-code", "submodel": "claude-opus-5-6"} and "effort" not in flat


@needs_seed_roster
def test_the_validator_names_a_terminal_fallback_that_cannot_carry_its_model():
    """덧붙임 6 — 터미널 노드의 폴백이 TUI 로 뜨고(러너와 같은 `default_model.fallback_terminal_row`) 그 가족이 모델을 싣지
    않으면 적은 서브모델에 WARNING 하나. 모델을 싣는 후보(claude) · 서브모델 없는 후보 · headless 로 내려가는 후보(정확한 답 리더가
    없는 grok) · headless 노드에는 없다. 실제 카탈로그와 추적 로스터(claude 는 터미널이 기본)로 잰다."""
    from backend.schema.validator import validate_structure

    assert roster.default_transport(roster.get_agent("claude")) == "pty"

    def warned(fallback, **extra):
        struct = team([{"id": "a", "agent_ref": "claude", "role_prompt": "r", "output_contract": "prose",
                        "fallback_models": [fallback], **extra}], [], "a")
        return [w for w in validate_structure(struct, storage.registry_dir()).warnings if "fallback" in w]

    assert warned({"id": "codex", "submodel": "gpt-5.6-luna"}) == [
        "Node 'a': fallback codex runs in a terminal and takes no model at launch — 'gpt-5.6-luna' is not applied"]
    assert warned({"id": "claude-code", "submodel": "claude-opus-5-5"}) == []
    assert warned({"id": "codex"}) == []
    assert warned({"id": "grok-cli", "submodel": "grok-4.7"}) == []
    assert warned({"id": "codex", "submodel": "gpt-5.6-luna"}, transport="headless") == []


def test_the_source_words_are_the_same_on_web_and_cli(tmp_path):
    """고르지 않은 칸의 출처 한 마디 — 웹 칩 툴팁(`fromTitle`)과 CLI `/status` 꼬리(`FROM_NOTE`)가 같은 말을 한다(평가 O3)."""
    from backend.tui import model as M
    from tests.surface.test_effort_parity import _js

    sources = ["agent", "catalog", "running", "none", "picked"]
    web = _js(tmp_path, [("fromTitle", [s]) for s in sources], "sources")
    assert web == [M.FROM_NOTE.get(s, "") for s in sources]
    assert M.FROM_NOTE["running"] == "isolated run — the catalog model"
