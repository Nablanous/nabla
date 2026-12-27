"""노드 id 는 경로 한 조각이다(D117, 2차 감사 V2-S-1).

러너가 노드 id 로 `nodes/<seq>_<id>`·`artifacts/<id>`·스크래치 `<id>`·게이트 `gates/<id>-<회차>.md`, 워크스페이스
모드의 `<repo>/.nabla/artifacts|inputs/<run>/<id>` 를 만든다. 스키마에 id 패턴이 없고 validator 도 막지 않아서
`..\\..\\x` 같은 id 하나로 run 폴더와 사용자 레포 밖에 프롬프트·출력·인계 전문을 쓸 수 있었다 — 권한과 무관한 쓰기라
plan run 에서도 일어난다. 두 겹으로 막는다: validator 가 거절하고(저장·실행 전), 러너는 `safepath.node_segment` 만
쓴다(검증을 안 지난 id 도 한 조각으로).
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend import safepath
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, make_runner, node, team

GOOD = ["writer", "a.b", "worker#2", "리뷰어", "step-1_x", ".hidden", "Plan v2"]
BAD = ["", "  ", "..", ".", "../x", "..\\x", "a/b", "a\\b", "C:x", "x:y", " a", "a ", "a.", "CON", "con.txt",
       "LPT1", "a|b", "a?b", "a*b", 'a"b', "a<b", "tab\there", "nul\x00byte"]


@pytest.mark.parametrize("nid", GOOD)
def test_good_ids_keep_the_old_folder_names(nid):
    assert safepath.node_id_problem(nid) is None
    # 옛 run 의 nodes/·artifacts/ 폴더 이름과 새 run 이 같은 글자여야 한다
    assert safepath.node_segment(nid) == nid.replace("#", "_")


@pytest.mark.parametrize("nid", BAD)
def test_bad_ids_are_named_and_still_become_one_segment(nid, tmp_path):
    assert safepath.node_id_problem(nid), f"{nid!r} 가 폴더 이름으로 통과했다"
    seg = safepath.node_segment(nid)
    assert safepath.plain_name(seg) and safepath.node_id_problem(seg) is None
    assert safepath.inside(tmp_path, tmp_path / seg) and (tmp_path / seg).parent == tmp_path


def test_a_sanitized_bad_id_never_shares_a_good_ids_folder():
    assert safepath.node_segment("a/b") != safepath.node_segment("a_b")
    assert safepath.node_segment("a/b") != safepath.node_segment("a\\b")


def test_a_long_nested_id_becomes_a_short_folder_name_of_its_own():
    """중첩 팀의 id 는 200자도 넘는다 — 그대로 쓰면 Windows 의 260자를 넘어 그 단계의 폴더를 못 만든다. 끝만 다른 두 id 도 폴더가 갈린다."""
    outer = ".".join(["subsystem_design_review_and_verification"] * 4)
    names = {safepath.node_segment(f"{outer}.{inner}") for inner in ("writer", "reviewer", "worker#1", "worker#2")}
    assert len(names) == 4
    for name in names:
        assert len(name) <= safepath.SEGMENT_MAX and safepath.node_id_problem(name) is None
    longest = "s" * safepath.SEGMENT_MAX
    assert safepath.node_segment(longest) == longest != safepath.node_segment(longest + "s")


def _one_node(nid: str) -> dict:
    return team([node(nid)], [], nid)


@pytest.mark.parametrize("nid", ["../../escape", "..\\..\\escape", "a/b", "CON"])
def test_validator_rejects_ids_that_cannot_be_folder_names(nid):
    res = validate_structure(_one_node(nid), registry_dir=REGISTRY)
    assert not res.valid
    assert any("folder names" in e for e in res.errors), res.errors


def test_validator_accepts_the_id_shapes_in_use():
    for nid in GOOD:
        res = validate_structure(_one_node(nid), registry_dir=REGISTRY)
        assert not any("folder names" in e for e in res.errors), (nid, res.errors)


def test_the_runner_keeps_an_unvalidated_escaping_id_inside_the_run(tmp_path):
    """검증을 안 지난 인라인 구조(러너 직접 호출)여도 쓰기는 run 폴더 안에 머문다."""
    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    nid = "..\\..\\escape"
    runner = make_runner(_one_node(nid), runs_root)
    out = asyncio.run(runner.run())
    assert out["status"] == "completed", out.get("error")
    assert not (tmp_path / "escape").exists() and not (runs_root / "escape").exists()
    seg = safepath.node_segment(nid)
    run_dir = runner.run_dir
    assert any(p.name.endswith(f"_{seg}") for p in (run_dir / "nodes").iterdir())
    for p in run_dir.rglob("*"):
        assert safepath.inside(run_dir, p)


@pytest.mark.parametrize("nid", [r"..\..\escape", "../../escape"])
def test_every_runner_path_helper_stays_inside_its_base(tmp_path, nid):
    """러너가 노드 id 로 경로를 만드는 자리를 직접 부른다 — 옛 규칙(`#`→`_` 만)이면 여기서 run 폴더·레포 밖으로 나간다."""
    runner = make_runner(_one_node(nid), tmp_path / "runs")
    run_dir = runner.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    assert safepath.inside(run_dir / "artifacts", runner._node_artifacts_dir(nid))
    gate = runner._write_gate_context(nid, 1, "ask", "context")
    assert gate and safepath.inside(run_dir / "gates", Path(gate))
    ws = tmp_path / "repo"
    ws.mkdir()
    runner.workspace = ws                      # 워크스페이스 모드: <repo>/.nabla/{artifacts,inputs}/<run>/<id>
    assert safepath.inside(ws / ".nabla", runner._staging_dir(nid, ws))
    assert safepath.inside(ws / ".nabla", runner._inputs_dir(nid, ws))
    assert not (tmp_path / "escape").exists() and not (tmp_path / "escape-1.md").exists()
