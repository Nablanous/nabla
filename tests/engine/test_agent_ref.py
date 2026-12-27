"""`agent_ref` — 로스터 참조가 평탄화에서 해소되는가 (D94·D95).

**왜 여기가 잠금인가.** 해소를 실행기에 두면 검증기와 실행기가 다른 노드를 보게 되어
"저장은 되는데 실행이 다른" 구조가 생긴다(불변식 4 와 같은 병). 그래서 해소는
`composite` 가 실행 **전에** 하고, 실행기는 계속 `kind: "agent"` 원시형만 본다 —
엔진 변경 0건이 D95 의 성립 조건이었다. 이 파일이 그 성질을 지킨다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import roster, storage
from backend.composite import CompositeError, flatten_structure, resolve_agents
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _optional import needs_seed_roster

ROOT = REPO_ROOT


def _agent(aid="tester", **over):
    doc = {
        "id": aid,
        "name": "Tester",
        "runtime": "cli",
        "engine": {"model_id": "claude-code", "submodel": "claude-sonnet-5"},
        "harness": {"soul": "skeptic.md", "effort": "high"},
        "capabilities": {"agentic": True, "permission": "enforced"},
        "source": "builtin",
    }
    doc.update(over)
    return doc


def _struct(node_extra: dict) -> dict:
    return {
        "meta": {"id": "t", "name": "T", "status": "draft"},
        "graph": {
            "nodes": [{"id": "n1", "role_prompt": "answer", **node_extra}],
            "edges": [],
            "final_output": "n1",
        },
        "policy": {},
    }


def _registry(tmp_path: Path, *agents) -> Path:
    """로스터 + souls 만 있는 최소 레지스트리. models.json 은 실물을 복사한다
    (검증기가 model id 실재를 보므로 가짜를 넣으면 다른 이유로 반려된다)."""
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "souls").mkdir()
    (reg / "souls" / "skeptic.md").write_text("skeptic", encoding="utf-8")
    (reg / "models.json").write_bytes((ROOT / "registry" / "models.json").read_bytes())
    for a in agents:
        (reg / "roster" / f"{a['id']}.json").write_text(
            json.dumps(a, ensure_ascii=False), encoding="utf-8")
    return reg


def _lookup(*agents):
    by_id = {a["id"]: a for a in agents}
    return by_id.get


# ── 해소 ─────────────────────────────────────────────────────────────
def test_resolve_fills_model_and_harness():
    a = _agent()
    out = resolve_agents(_struct({"agent_ref": "tester"}), _lookup(a))
    n = out["graph"]["nodes"][0]
    assert n["model"] == {"id": "claude-code", "submodel": "claude-sonnet-5"}
    assert n["soul"] == "skeptic.md"
    assert n["effort"] == "high"


def test_agent_ref_survives_resolution():
    """해소 후에도 남는다 — 평탄 구조가 곧 `run.json` 스냅샷이라, 남아 있어야
    '이 노드를 어느 에이전트가 돌았나'가 실행 기록에 박힌다(로드맵 P2 의 비교 단위)."""
    out = resolve_agents(_struct({"agent_ref": "tester"}), _lookup(_agent()))
    assert out["graph"]["nodes"][0]["agent_ref"] == "tester"


def test_node_value_wins():
    a = _agent()
    out = resolve_agents(
        _struct({"agent_ref": "tester", "model": {"id": "codex"}, "soul": "explorer.md"}),
        _lookup(a))
    n = out["graph"]["nodes"][0]
    assert n["model"] == {"id": "codex"}
    assert n["soul"] == "explorer.md"
    assert n["effort"] == "high", "노드가 안 적은 칸은 로스터가 채운다"


def test_no_agent_ref_is_untouched():
    """`agent_ref` 가 없으면 원본 **객체 그대로** 돌려준다(멱등·무비용)."""
    s = _struct({"model": {"id": "claude-code"}})
    assert resolve_agents(s, _lookup()) is s


def test_unknown_agent_ref_raises():
    with pytest.raises(CompositeError, match="unknown agent_ref"):
        resolve_agents(_struct({"agent_ref": "ghost"}), _lookup())


def test_flatten_resolves_without_composites(tmp_path):
    """조직 블록이 없는 구조도 해소돼야 한다 — 조기 반환보다 앞에 있어야 하는 이유."""
    flat, _ = flatten_structure(_struct({"agent_ref": "tester"}), lambda _sid: None,
                                _lookup(_agent()))
    assert flat["graph"]["nodes"][0]["model"]["id"] == "claude-code"


def test_flatten_resolves_nodes_spliced_in_from_a_nested_team():
    """중첩 팀(org 블록)의 노드는 평탄화 **도중에** 이 그래프로 들어온다 — 하위 팀은 해소 없이 이어 붙는다.
    앞에서만 해소하면 그 노드들이 model 없이 실행기로 내려간다(평탄화 끝의 두 번째 해소가 그 자리다)."""
    inner = {
        "meta": {"id": "inner", "name": "Inner", "status": "testing"},
        "graph": {"nodes": [{"id": "x", "agent_ref": "tester", "role_prompt": "answer"}],
                  "edges": [], "final_output": "x"},
        "policy": {},
    }
    struct = {
        "meta": {"id": "t", "name": "T", "status": "draft"},
        "graph": {
            "nodes": [{"id": "blk", "kind": "org", "org_ref": "inner"}],
            "edges": [],
            "final_output": "blk",
        },
        "policy": {},
    }
    flat, _ = flatten_structure(struct, lambda sid: json.loads(json.dumps(inner)) if sid == "inner" else None,
                                _lookup(_agent()))
    n = next(n for n in flat["graph"]["nodes"] if n["id"] == "blk.x")
    assert n["model"] == {"id": "claude-code", "submodel": "claude-sonnet-5"}, "model 없이 남은 노드"
    assert n["soul"] == "skeptic.md" and n["effort"] == "high"
    assert n["agent_ref"] == "tester"


# ── 검증 ─────────────────────────────────────────────────────────────
def test_validator_rejects_unknown_agent_ref(tmp_path):
    reg = _registry(tmp_path)
    res = validate_structure(_struct({"agent_ref": "ghost"}), registry_dir=reg)
    assert not res.valid
    assert any("agent_ref 'ghost'" in e for e in res.errors)


def test_validator_silent_when_inline_agrees(tmp_path):
    """해소된 구조를 다시 검증해도 조용해야 한다 — 안 그러면 정상 경로가 시끄럽다."""
    a = _agent()
    reg = _registry(tmp_path, a)
    resolved = resolve_agents(_struct({"agent_ref": "tester"}), _lookup(a))
    res = validate_structure(resolved, registry_dir=reg)
    assert res.valid, res.errors
    assert not [w for w in res.warnings if "agent_ref" in w], res.warnings


def test_validator_warns_when_inline_disagrees(tmp_path):
    a = _agent()
    reg = _registry(tmp_path, a)
    res = validate_structure(
        _struct({"agent_ref": "tester", "model": {"id": "codex"}}), registry_dir=reg)
    assert res.valid, res.errors
    assert any("disagrees with agent_ref" in w for w in res.warnings), res.warnings


def test_model_not_required_when_agent_ref_present(tmp_path):
    """스키마 조건절 — `agent_ref` 가 있으면 `model` 은 필수가 아니다."""
    reg = _registry(tmp_path, _agent())
    res = validate_structure(_struct({"agent_ref": "tester"}), registry_dir=reg)
    assert res.valid, res.errors


# ── manifest ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("stray", ["rubric", "memory", "role_prompt"])
def test_harness_cannot_hold_role_assets(stray):
    """배역의 것을 에이전트에 담으려는 시도를 막는다(D95 실측 보완).

    `skills` 는 여기서 빠졌다 — D157 이 스킬을 에이전트에도 붙게 했다(`harness.skills`, 역할과 무관한 전문성). 그 칸은
    저장소의 파일 이름만 받는다(모양은 아래 시험, 새로 붙이는 편의 초안 거절은 `tests/surface/test_skills_api.py`).
    """
    doc = _agent()
    doc["harness"][stray] = "x"
    errs = roster.validate_agent(doc)
    assert any("belong to the node" in e for e in errs), errs


@needs_seed_roster
def test_harness_skills_take_library_file_names_only():
    doc = _agent()
    doc["harness"]["skills"] = "x"
    assert roster.validate_agent(doc) == ["harness.skills must list skill file names from the library (name.md)"]
    doc["harness"]["skills"] = ["numerical_check.md"]
    assert roster.validate_agent(doc) == []


def test_shipped_roster_is_valid():
    """로스터에 든 것이 있으면 전량이 검증을 통과해야 한다.

    ⚠️ **비어 있는 것이 정상이다.** 로스터는 사람이 Del 에서 만들거나 가져온 것만 담는다 —
    한때 프리셋의 하네스 조합을 세어 14편을 자동 생성해 두었는데, 그건 "내 에이전트"가
    아니라서 걷어냈다. 그러니 개수를 요구하지 않는다.
    """
    files = sorted((ROOT / "registry" / "roster").glob("*.json"))
    bad = []
    for p in files:
        doc = json.loads(p.read_text(encoding="utf-8"))
        errs = roster.validate_agent(doc)
        if p.stem != doc.get("id"):
            errs = errs + [f"파일명 '{p.stem}' != id '{doc.get('id')}'"]
        if errs:
            bad.append(f"{p.name}: {errs}")
    assert not bad, "\n".join(bad)


# ── 미측정 에이전트 × headless 노드 (S5 agent-registration, D110) ─────────
def _pty_agent(aid="ghostly"):
    """`surface: pty` 로 들어온 편 — 한 번 묻기 argv 가 없다(자동 등록의 산물)."""
    return {"id": aid, "name": "Ghostly", "runtime": "cli", "surface": "pty",
            "engine": {"command": aid}, "capabilities": {"agentic": True},
            "source": "user"}


def test_an_unmeasured_agent_cannot_sit_on_a_headless_node(tmp_path):
    """저장은 되는데 돌면 죽는 구조를 만들지 않는다 — `agent_ref` 실재 검사와 같은 이유."""
    reg = _registry(tmp_path, _pty_agent())
    res = validate_structure(_struct({"agent_ref": "ghostly"}), registry_dir=reg)
    assert not res.valid
    assert any("agent 'Ghostly' has not passed Test connection yet" in e for e in res.errors), res.errors
    assert any("transport: pty" in e for e in res.errors), res.errors


@pytest.fixture
def this_pc(tmp_path, monkeypatch):
    """이 PC 의 레지스트리 — 정의(`registry/roster`)와 상태(`config/agent-state`)를 로스터가 나눠 쓴다."""
    reg = _registry(tmp_path)
    (reg / "harnesses.json").write_text(json.dumps(
        {"harnesses": [{"id": "ghostly", "name": "Ghostly", "detect": ["ghostly"], "launch": ["ghostly"]}]}), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    roster.save_agent(_pty_agent() | {"provenance": {"source": "harness-catalog"}})
    return reg


def _passes_its_test(aid="ghostly"):
    """Test connection 이 통과했을 때 `harness_probe` 가 하는 저장."""
    doc = roster.get_agent(aid)
    doc["engine"]["headless"] = {"args": ["run", "{prompt}"], "measured_on": "2026-12-27"}
    roster.save_agent(doc)


def _checked(struct, reg):
    """저장할 때와 시작할 때 보는 두 모양 — 적은 그대로와, 로스터의 값을 채운 것."""
    return [validate_structure(s, registry_dir=reg) for s in (struct, resolve_agents(struct, roster.get_agent))]


def test_an_agent_that_passed_its_test_can_work_without_a_terminal(this_pc):
    """잰 인자는 정의가 아니라 이 PC 의 상태에 남는다. 정의 파일만 읽던 검사기는 시험을 통과한 에이전트에게 "먼저 시험하라" 고 했다."""
    struct = _struct({"agent_ref": "ghostly", "transport": "headless"})
    assert all("has not passed Test connection yet" in " ".join(r.errors) for r in _checked(struct, this_pc))

    _passes_its_test()
    assert "headless" not in json.loads((this_pc / "roster" / "ghostly.json").read_text(encoding="utf-8"))["engine"]
    assert [r.errors for r in _checked(struct, this_pc)] == [[], []]


def test_passing_the_test_does_not_lock_an_agent_out_of_its_team(this_pc):
    """답을 정확히 읽는 리더가 없는 프로그램은 시험 전에는 터미널에서, 통과한 뒤에는 창 없이 돈다. 통과한 것이 팀을 막으면 안 된다."""
    struct = _struct({"agent_ref": "ghostly"})
    assert resolve_agents(struct, roster.get_agent)["graph"]["nodes"][0]["transport"] == "pty"
    assert [r.errors for r in _checked(struct, this_pc)] == [[], []]

    _passes_its_test()
    assert resolve_agents(struct, roster.get_agent)["graph"]["nodes"][0]["transport"] == "headless"
    assert [r.errors for r in _checked(struct, this_pc)] == [[], []]


def test_a_pool_takes_an_agent_that_passed_its_test(this_pc):
    struct = _struct({"model": {"id": "claude-code"}, "is_template": True, "pool": ["ghostly"]})
    assert any("pool agent 'Ghostly' has not passed Test connection yet" in e for e in validate_structure(struct, registry_dir=this_pc).errors)

    _passes_its_test()
    assert not any("Ghostly" in e for e in validate_structure(struct, registry_dir=this_pc).errors)


def test_the_check_says_that_an_agent_is_switched_off(this_pc):
    """켜짐도 이 PC 의 상태다 — 정의만 읽으면 Studio 가 꺼 둔 에이전트를 말하지 않고, 시작할 때에야 거절한다."""
    struct = _struct({"agent_ref": "ghostly"})
    assert not any("is disabled" in w for w in validate_structure(struct, registry_dir=this_pc).warnings)
    roster.save_agent(roster.get_agent("ghostly") | {"enabled": False})
    assert any("'ghostly' is disabled" in w for w in validate_structure(struct, registry_dir=this_pc).warnings)


def test_the_same_agent_is_fine_on_a_pty_node(tmp_path):
    """전송로를 pty 로 두면 그 에이전트는 정확히 자기가 할 수 있는 일을 한다(D107)."""
    reg = _registry(tmp_path, _pty_agent())
    res = validate_structure(
        _struct({"agent_ref": "ghostly", "transport": "pty", "harness_mode": "inherit"}), registry_dir=reg)
    assert res.valid, res.errors


def test_a_probed_agent_goes_back_to_headless(tmp_path):
    """프로브가 argv 를 실측하면 `engine.headless` 가 생기고 제한이 풀린다."""
    doc = _pty_agent()
    doc["engine"]["headless"] = {"args": ["-p", "{prompt}"], "measured_on": "2026-09-04"}
    res = validate_structure(_struct({"agent_ref": "ghostly"}),
                             registry_dir=_registry(tmp_path, doc))
    assert res.valid, res.errors


def test_a_headless_agent_is_untouched(tmp_path):
    """`surface` 를 안 적은 편(내장 어댑터를 가리키는 보통 에이전트)은 아무 제한도 안 받는다."""
    res = validate_structure(_struct({"agent_ref": "tester"}),
                             registry_dir=_registry(tmp_path, _agent()))
    assert res.valid, res.errors


# ── S10 build-canvas — 세부 모델은 노드가 덮어쓰라고 있는 다이얼이다 ────────────────────────
def test_a_submodel_choice_on_an_agent_node_is_not_a_clash(tmp_path):
    """인스펙터가 `model: {id, submodel}` 을 쓴다(오버레이가 키 단위 setdefault 라 `submodel` 만 쓰면 `id` 없는 `model` 이
    실행기까지 내려간다). `id` 가 같으면 어긋남이 아니다 — 경고 0."""
    a = _agent()
    reg = _registry(tmp_path, a)
    res = validate_structure(
        _struct({"agent_ref": "tester", "model": {"id": "claude-code", "submodel": "claude-opus-5"}}), registry_dir=reg)
    assert res.valid, res.errors
    assert not [w for w in res.warnings if "disagrees with agent_ref" in w], res.warnings


def test_a_node_that_drops_the_agents_submodel_is_a_clash(tmp_path):
    """로스터가 세부 모델을 정했는데 노드가 `{id}` 만 들면 setdefault(최상위 키)가 그 submodel 을 통째로 버린다 — 선택이 아니라 탈락."""
    a = _agent()
    a["engine"]["submodel"] = "claude-opus-5"
    reg = _registry(tmp_path, a)
    res = validate_structure(_struct({"agent_ref": "tester", "model": {"id": "claude-code"}}), registry_dir=reg)
    assert any("disagrees with agent_ref" in w for w in res.warnings), res.warnings
    # 로스터가 submodel 을 안 정했으면 `{id}` 는 탈락시킬 것이 없다 — 경고 0
    plain = _registry(tmp_path / "plain", _agent(engine={"model_id": "claude-code"}))
    res2 = validate_structure(_struct({"agent_ref": "tester", "model": {"id": "claude-code"}}), registry_dir=plain)
    assert not [w for w in res2.warnings if "disagrees with agent_ref" in w], res2.warnings


def test_a_different_model_id_is_still_a_clash(tmp_path):
    a = _agent()
    reg = _registry(tmp_path, a)
    res = validate_structure(
        _struct({"agent_ref": "tester", "model": {"id": "codex", "submodel": "gpt-6"}}), registry_dir=reg)
    assert any("disagrees with agent_ref" in w for w in res.warnings), res.warnings


def test_a_submodel_choice_on_an_agent_node_runs_with_the_agents_model_id(tmp_path):
    """평탄화 뒤 노드의 `model.id` 는 에이전트의 것이고 `submodel` 은 노드의 선택이다 — 어댑터는 그 `submodel` 만 보낸다(S8)."""
    a = _agent()
    resolved = resolve_agents(
        _struct({"agent_ref": "tester", "model": {"id": "claude-code", "submodel": "claude-opus-5"}}), _lookup(a))
    n = resolved["graph"]["nodes"][0]
    assert n["model"] == {"id": "claude-code", "submodel": "claude-opus-5"}
    plain = resolve_agents(_struct({"agent_ref": "tester"}), _lookup(a))
    assert plain["graph"]["nodes"][0]["model"]["id"] == "claude-code", "비우면 오버레이가 심는다"
