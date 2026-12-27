"""모델 행이 없는 pty 에이전트의 노드 (D153) — 평탄화가 채운 `model.id` 가 가상 항목으로 풀린다.

배경: `launch` 선언만으로 들인 에이전트(`harness_catalog._pty_manifest`, D110)는 `models.json` 행도 `engine.model_id` 도 없다.
노드의 `model.id` 는 에이전트 id 로 채워지는데, 그 행이 없어서 **행이 하나라도 있는 실제 레지스트리**에서는 평탄 결과의 재검증이
`model id '…' is not in models.json` 으로 거절했다(2026-10-05 데스크톱 시험판의 Hermes 채팅 400). 평탄화 **전** 구조만 검증하던
`test_agent_ref.py::test_the_same_agent_is_fine_on_a_pty_node` 는 이 틈을 못 봤다 — 여기는 평탄화 뒤까지 본다.
실기계를 안 읽는다(`shutil.which`·레지스트리 뿌리를 갈아끼운다).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import harness_catalog as hc
from backend import node_chat, roster, run_prep, storage
from backend.executor.model_resolver import with_virtual_models

from _m2_helpers import MODELS, edge, make_runner, node, team

GHOSTLY_ROW = {"id": "ghostly", "name": "Ghostly", "detect": "ghostly", "launch": ["ghostly", "--tui"],
               "inject": "stdin-after-start", "orca_hosted": False, "headless": None, "measured": False}
# 런타임이 아는 모델 행은 있되 `ghostly` 의 것은 없다 — 공개 씨앗의 모양(claude-code 는 있고 hermes·opencode 는 없다)
BUILTIN = {"id": "claude-code", "provider": "anthropic", "interface": "cli", "command": "claude",
           "cli_model": "claude-opus-5", "submodels": ["claude-opus-5"], "tier": "frontier", "agentic": True}


def _pty_agent(aid="ghostly", **over):
    """`harness_catalog._pty_manifest` 가 만드는 모양 — 명령만 있고 모델 행·argv 가 없다."""
    doc = {"id": aid, "name": "Ghostly", "runtime": "cli", "surface": "pty", "engine": {"command": aid},
           "harness": {}, "capabilities": {"agentic": True, "supports_session": True, "workspace": "optional",
                                           "permission": "unenforced"},
           "auth": {}, "provenance": {"source": "harness-catalog", "imported_at": "2026-10-05T00:00:00",
                                      "origin": f"/bin/{aid}", "checksum": None}, "source": "user"}
    doc.update(over)
    return doc


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text(json.dumps([BUILTIN]), encoding="utf-8")
    (d / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": [GHOSTLY_ROW]}), encoding="utf-8")
    (d / "roster" / "ghostly.json").write_text(json.dumps(_pty_agent()), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


def _solo(extra=None):
    """평탄화 **전** 의 한 노드 — 노드는 `agent_ref` 만 적는다(모델은 평탄화가 로스터에서 채운다)."""
    return {"meta": {"id": "t", "name": "t", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": "agent", "agent_ref": "ghostly", "role_prompt": "x", "output_contract": "prose",
                                 "transport": "pty", "harness_mode": "inherit", **(extra or {})}],
                      "edges": [], "parallel_groups": [], "final_output": "agent"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


# ── 가상 항목은 카탈로그 파일이 근거일 때만 ─────────────────────────────────
def test_the_virtual_entry_comes_from_the_catalog_not_from_a_claim(reg):
    entry = roster.virtual_model_entry(roster.get_agent("ghostly"))
    assert entry is not None and entry["id"] == "ghostly" and entry["virtual"] is True
    assert entry["command"] == "ghostly" and entry["adapter"] == "external" and entry["cli"] == {}
    assert entry["supports_session"] is True and entry["agentic"] is True


@pytest.mark.parametrize("change,why", [
    ({"surface": "headless"}, "headless 편은 모델 행이 있어야 한다(`validate_agent`)"),
    ({"engine": {"command": "ghostly", "model_id": "claude-code"}}, "행을 가리키는 에이전트는 그 행이 정본이다"),
    ({"runtime": "anthropic"}, "HTTP 런타임은 모델 행이 정본이다"),
    ({"engine": {}}, "명령이 없다"),
])
def test_no_virtual_entry_without_the_launch_only_shape(reg, change, why):
    assert roster.virtual_model_entry(_pty_agent(**change)) is None, why


def test_a_surface_claim_alone_does_not_make_one(reg):
    """`surface: "pty"` 만 적은 에이전트는 카탈로그에 띄울 행이 없으면 가상 항목이 없다 — `validate_agent` 의 면제와 같은 근거."""
    assert roster.virtual_model_entry(_pty_agent("unknown-cli")) is None
    assert roster.virtual_model_entry(None) is None and roster.virtual_model_entry("x") is None


# ── 검증 — 평탄화 뒤 재검증까지 ──────────────────────────────────────────
def test_the_flat_revalidation_accepts_a_pty_only_agent_beside_other_model_rows(reg):
    prep = run_prep.prepare_structure(_solo())
    assert prep.ok, prep.detail()
    flat = prep.structure["graph"]["nodes"][0]
    assert flat["model"] == {"id": "ghostly"} and flat["agent_ref"] == "ghostly"      # 노드 모양은 그대로 — 모델 id 만 가상으로 풀린다


def test_a_node_that_names_another_unknown_model_is_still_refused(reg):
    prep = run_prep.prepare_structure(_solo({"model": {"id": "no-such-model"}}))
    assert not prep.ok and "model id 'no-such-model' is not in models.json" in prep.detail()


def test_the_exemption_is_for_the_agents_own_id_only(reg):
    """다른 에이전트(`other`)를 가리키는 노드가 `model.id: ghostly` 를 적으면 면제가 아니다 — 면제는 그 노드의 `agent_ref` 로만 선다."""
    (reg / "roster" / "other.json").write_text(json.dumps(_pty_agent("other")), encoding="utf-8")
    struct = _solo({"agent_ref": "other", "model": {"id": "ghostly"}})
    prep = run_prep.prepare_structure(struct)
    assert not prep.ok and "model id 'ghostly' is not in models.json" in prep.detail()


# ── 러너 — 해석기가 같은 판정으로 가상 항목을 만든다 ──────────────────────────
def test_with_virtual_models_adds_only_what_is_missing_and_leaves_the_list_alone(reg):
    models = [dict(BUILTIN)]
    struct = {"graph": {"nodes": [{"id": "a", "agent_ref": "ghostly", "model": {"id": "ghostly"}}]}}
    out = with_virtual_models(struct, models)
    assert [m["id"] for m in out] == ["claude-code", "ghostly"] and out is not models
    assert models == [BUILTIN], "받은 목록이 바뀌었다"
    # 저장된 행이 있으면 그것이 정본이다 — 더하지 않고 같은 객체를 돌려준다
    stored = [dict(BUILTIN), {"id": "ghostly", "interface": "cli", "adapter": "external", "command": "ghostly",
                              "cli": {"args": ["{prompt}"]}}]
    assert with_virtual_models(struct, stored) is stored
    # 에이전트 없는 구조 · 모르는 에이전트 · 다른 id 는 건드리지 않는다
    plain = {"graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}}]}}
    assert with_virtual_models(plain, models) is models
    gone = {"graph": {"nodes": [{"id": "a", "agent_ref": "missing", "model": {"id": "missing"}}]}}
    assert with_virtual_models(gone, models) is models


def test_the_runner_runs_a_pty_only_agent_node_with_the_mock_adapter(reg, tmp_path):
    """러너까지 — mock 이라 pty 도 headless 로 돈다(`mock_headless`). 해석기가 가상 항목을 못 만들면 `Model id 'ghostly' is not in the
    registry` 로 노드가 실패한다."""
    struct = team([node("agent", agent_ref="ghostly", model={"id": "ghostly"}, transport="pty", harness_mode="inherit")],
                  [], "agent")
    runner = make_runner(struct, tmp_path / "runs", mock_headless=True)
    result = asyncio.run(runner.run())
    state = result["node_states"]["agent"]
    assert state["state"] == "done", state
    assert runner.resolver.resolve({"id": "ghostly"})["virtual"] is True
    assert "ghostly" not in {m["id"] for m in MODELS}, "시험 전제 — 실 카탈로그에는 이 id 가 없다"


def test_nothing_is_written_to_models_json(reg):
    before = (reg / "models.json").read_bytes()
    assert run_prep.prepare_structure(_solo()).ok
    list(storage.list_models())
    with_virtual_models({"graph": {"nodes": [{"id": "a", "agent_ref": "ghostly", "model": {"id": "ghostly"}}]}}, [BUILTIN])
    assert (reg / "models.json").read_bytes() == before
    assert "ghostly" not in {m["id"] for m in storage.list_models()}, "가상 항목이 목록에 새어 저장됐다"


# ── 옛 인라인 CLI manifest(D62) — `transport` 칸이 생기기 전의 headless 선언 ─────────────────
def _inline_agent(aid="inline", **over):
    """레포의 `registry/roster/cursor.json` 과 같은 꼴 — 모델 행 없이 명령 · argv 를 직접 들고 `transport` 칸이 없다."""
    doc = {"id": aid, "name": "Inline", "runtime": "cli", "surface": "headless",
           "engine": {"command": aid, "args": ["--print", "{prompt}"],
                      "headless": {"args": ["--print", "{prompt}"], "measured_on": "2026-10-11"}},
           "capabilities": {"agentic": True, "supports_session": True, "workspace": "optional", "permission": "unenforced"},
           "source": "user"}
    doc.update(over)
    return doc


def test_a_legacy_inline_cli_manifest_gets_a_virtual_entry_with_its_own_argv(reg):
    entry = roster.virtual_model_entry(_inline_agent())
    assert entry is not None and entry["virtual"] is True and entry["id"] == "inline"
    assert entry["command"] == "inline" and entry["adapter"] == "external"
    assert entry["cli"] == {"args": ["--print", "{prompt}"]}                     # manifest 의 argv 그대로 — 짐작해 채우지 않는다


@pytest.mark.parametrize("change,why", [
    ({"engine": {"command": "inline", "args": ["--print"]}}, "argv 에 {prompt} 도 stdin 도 없다 — validate_agent 가 받지 않는 꼴"),
    ({"engine": {"command": "inline", "args": "--print {prompt}"}}, "argv 가 목록이 아니다(D62)"),
    ({"surface": "pty"}, "터미널 편은 카탈로그 행이 근거다"),
    ({"transport": "pty"}, "터미널을 밝혔다"),
])
def test_a_legacy_inline_manifest_needs_the_shape_validate_agent_accepts(reg, change, why):
    assert roster.virtual_model_entry(_inline_agent(**change)) is None, why


def test_stdin_counts_as_the_prompt_slot_of_a_legacy_inline_manifest(reg):
    entry = roster.virtual_model_entry(_inline_agent(engine={"command": "inline", "args": ["--print"], "stdin": True}))
    assert entry is not None and entry["cli"] == {"args": ["--print"], "stdin": True}


def test_an_agent_run_with_a_legacy_inline_agent_passes_the_flat_revalidation(reg):
    """채팅의 즉석 solo 구조(`runs_api._agent_solo_structure` — headless 를 명시한다)가 평탄화 뒤 재검증까지 지난다.
    고치기 전에는 `model id 'inline' is not in models.json` 이었다(2026-10-29 실기 채팅 점검에서 Cursor 가 이 400 이었다)."""
    from backend import runs_api

    (reg / "roster" / "inline.json").write_text(json.dumps(_inline_agent()), encoding="utf-8")
    prep = run_prep.prepare_structure(runs_api._agent_solo_structure("inline", roster.get_agent("inline")))
    assert prep.ok, prep.detail()
    flat = prep.structure["graph"]["nodes"][0]
    assert flat["model"] == {"id": "inline"} and flat["transport"] == "headless"


def test_the_runner_runs_a_legacy_inline_agent_node(reg, tmp_path):
    (reg / "roster" / "inline.json").write_text(json.dumps(_inline_agent()), encoding="utf-8")
    struct = team([node("agent", agent_ref="inline", model={"id": "inline"}, transport="headless")], [], "agent")
    runner = make_runner(struct, tmp_path / "runs", mock_headless=True)
    result = asyncio.run(runner.run())
    assert result["node_states"]["agent"]["state"] == "done", result["node_states"]["agent"]
    assert runner.resolver.resolve({"id": "inline"})["cli"] == {"args": ["--print", "{prompt}"]}


# ── 사후 노드 대화 — 같은 가상 항목으로 선다 ───────────────────────────────
def test_node_chat_finds_the_virtual_entry_instead_of_reporting_a_missing_catalog_row(reg):
    spec = {"id": "agent", "agent_ref": "ghostly", "model": {"id": "ghostly"}}
    entry = node_chat._model_entry_for(spec)
    assert entry is not None and entry["id"] == "ghostly" and entry["virtual"] is True
    assert node_chat._model_entry_for({"id": "x", "model": {"id": "ghostly"}}) is None         # agent_ref 없이는 가상 항목이 없다
    assert node_chat._model_entry_for({"id": "x", "agent_ref": "ghostly", "model": {"id": "other"}}) is None
