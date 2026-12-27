"""옛 패턴 블록(`kind: "method"`, 개명 전 이름 `"component"`) — 출하 패턴과 그 빌더를 지운 뒤(2026-10-11) 남은 옛 데이터.

빌더가 없으니 그 블록은 어디서도 전개할 수 없다. 저장 · 검증 · 실행(서버 · CLI) · 복제 · 번들 가져오기와 내보내기가 모두 그 노드마다
**한 줄**로 거절한다 — `Node '<id>': pattern blocks were removed — replace this node with agent nodes`. 앞의 `Node '<id>'` 는 캔버스가
그 노드를 짚는 데 읽는다. kind 열거 · 모르는 칸(method_id · params) · role_prompt 필수 같은 스키마 오류가 같이 나오면 무엇을 고칠지
묻히므로, 그 노드 자리의 스키마 소음은 없다. 옛 run 은 다르다 — 스냅샷이 이미 평탄해서 보기와 재개가 그대로 된다(불변식 5).
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import zipfile

import pytest
from httpx import ASGITransport, AsyncClient

from backend import cli, composite, storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _paths import REPO_ROOT
from _teams import solo

LEGACY = "pattern blocks were removed — replace this node with agent nodes"
# rocket-designer 의 노드 끝 줄 정규식(불변식 6, test_cli_contract 와 같은 글자) — 거절 줄이 노드 줄로 읽히면 안 된다
_RE_NODE_END = re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)")
# 번들이 새로 들이려는 모델 선언 — 거절이 쓰기보다 먼저인지 보려고 싣는다(쓰였다면 models.json 이 바뀐다)
NEW_MODEL = {"id": "ext-new", "interface": "cli", "adapter": "external", "command": "echo",
             "cli": {"args": ["{prompt}"]}, "cli_model": "m", "submodels": ["m"], "source": "builtin"}


def _line(node_id: str) -> str:
    return f"Node '{node_id}': {LEGACY}"


def _legacy_team(sid: str = "old_team", kind: str = "method", final: str = "panel") -> dict:
    """옛 Build 가 저장하던 모양 — 에이전트 노드 뒤에 패턴 블록 하나(기법 id 와 파라미터를 든다). 블록 밖은 지금도 유효하다."""
    return {"meta": {"id": sid, "name": "Old team", "version": 1, "status": "testing"},
            "graph": {"nodes": [{"id": "intro", "model": {"id": "claude-code"}, "role_prompt": "요청을 정리하라."},
                                {"id": "panel", "kind": kind, "method_id": "debate", "params": {"rounds": 2}}],
                      "edges": [{"from": "intro", "to": "panel", "transfer": {"mode": "relay"}}],
                      "parallel_groups": [], "final_output": final},
            "policy": {"max_parallel": 1}}


def _parent(org_ref: str = "old_team", sid: str = "parent") -> dict:
    """저장된 다른 팀을 블록 하나(`kind: org`)로 넣은 팀."""
    return {"meta": {"id": sid, "name": "Parent", "version": 1, "status": "testing"},
            "graph": {"nodes": [{"id": "start", "model": {"id": "claude-code"}, "role_prompt": "시작하라."},
                                {"id": "blk", "kind": "org", "org_ref": org_ref}],
                      "edges": [{"from": "start", "to": "blk", "transfer": {"mode": "relay"}}],
                      "parallel_groups": [], "final_output": "blk"},
            "policy": {"max_parallel": 1}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    (tmp_path / "structures").mkdir()
    return tmp_path


@pytest.fixture
def app(root):
    a = create_app()
    a.state.adapter_factory = lambda entry: MockAdapter(entry)
    return a


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _write_saved(root, doc: dict) -> None:
    """옛 판이 저장해 둔 팀 — 지금의 저장 검증을 거치지 않고 파일로 둔다(그때는 유효했다)."""
    (root / "structures" / f"{doc['meta']['id']}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _run_files(root) -> list:
    return list((root / "runs").rglob("run.json"))


async def _wait(c, run_id: str, timeout: float = 10.0) -> dict:
    for _ in range(int(timeout / 0.05)):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") in ("completed", "failed", "aborted_budget", "timeout", "stopped"):
            return r
        await asyncio.sleep(0.05)
    raise AssertionError("run 이 끝나지 않음")


# ── 저장 · 검증 ─────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["method", "component"])
async def test_saving_a_team_with_a_pattern_block_is_one_clear_400(app, root, kind):
    async with await _c(app) as c:
        r = await c.post("/api/structures", json=_legacy_team(kind=kind))
        checked = (await c.post("/api/structures/validate", json=_legacy_team(kind=kind))).json()
    assert r.status_code == 400 and r.json()["detail"] == _line("panel")
    assert checked["valid"] is False and checked["errors"] == [_line("panel")] and checked["warnings"] == []
    assert not (root / "structures" / "old_team.json").exists()


async def test_every_pattern_block_gets_its_own_line(app):
    team = _legacy_team()
    team["graph"]["nodes"].append({"id": "vote", "kind": "component", "method_id": "best_of_n"})
    async with await _c(app) as c:
        checked = (await c.post("/api/structures/validate", json=team)).json()
        r = await c.post("/api/structures", json=team)
    assert checked["errors"] == [_line("panel"), _line("vote")]
    assert r.status_code == 400 and r.json()["detail"] == f"{_line('panel')}; {_line('vote')}"


async def test_a_pattern_block_inside_a_nested_team_is_named_through_its_block(app, root):
    """옛 판이 저장한 하위 팀에 블록이 있으면 그 팀을 넣은 블록의 이름을 앞에 단다 — 저장도 실행도 같은 한 줄이다."""
    _write_saved(root, _legacy_team())
    expected = f"Organization block 'blk'→'old_team': {_line('panel')}"
    async with await _c(app) as c:
        saved = await c.post("/api/structures", json=_parent())
        run = await c.post("/api/runs", json={"query": "q", "structure": _parent()})
    assert saved.status_code == 400 and saved.json()["detail"] == expected
    assert run.status_code == 400 and run.json()["detail"] == expected
    assert not _run_files(root) and not (root / "structures" / "parent.json").exists()


def test_flattening_never_passes_a_pattern_block_through_as_an_agent(root):
    """검증을 건너뛴 직접 평탄화도 막는다 — 흘려보내면 model 없는 노드가 실행기까지 내려간다. 깊이와 무관하다."""
    _write_saved(root, _legacy_team())
    with pytest.raises(composite.CompositeError) as top:
        composite.flatten_structure(_legacy_team(), storage.get_structure)
    with pytest.raises(composite.CompositeError) as nested:
        composite.flatten_structure(_parent(), storage.get_structure)
    assert str(top.value) == _line("panel")
    assert str(nested.value) == f"Organization block 'blk'→'old_team': {_line('panel')}"


# ── 실행 ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_running_a_team_with_a_pattern_block_is_one_clear_400(app, root):
    """실행도 같은 한 줄로 막는다 — 인라인 구조(Build 의 미저장 편집본)든, 옛 판이 저장해 둔 팀의 id 든. run 은 시작하지 않는다."""
    _write_saved(root, _legacy_team())
    async with await _c(app) as c:
        inline = await c.post("/api/runs", json={"query": "q", "structure": _legacy_team(sid="draft_copy")})
        by_id = await c.post("/api/runs", json={"query": "q", "structure_id": "old_team"})
    for r in (inline, by_id):
        assert r.status_code == 400 and r.json()["detail"] == _line("panel"), r.text
    assert not _run_files(root)


def test_the_cli_refuses_a_pattern_block_before_running(root, capsys):
    """CLI 는 사전 거절 갈래(`✗ Validation error: …` · 종료 2 · stdout 비움)다 — 그 줄은 rocket-designer 의 노드 정규식에 걸리지 않는다."""
    path = root / "old.json"
    path.write_text(json.dumps(_legacy_team(), ensure_ascii=False), encoding="utf-8")
    code = cli.main(["run", str(path), "q", "--mock", "--json"])
    out = capsys.readouterr()
    assert code == 2 and out.out == ""
    lines = out.err.splitlines()
    assert f"✗ Validation error: {_line('panel')}" in lines, lines
    assert not any(_RE_NODE_END.match(ln) for ln in lines), lines
    assert not _run_files(root)


# ── 복제(Duplicate) ────────────────────────────────────────────────────────────────────────────────────────────


async def test_duplicating_an_invalid_saved_team_is_a_400_not_a_500(app, root):
    """Build 의 Duplicate(포크)는 사본을 저장 검증에 통과시킨다 — 원본이 지금 검증에 걸리면 그 문구 그대로 400 이다(예전엔 500).
    없는 루브릭을 가리키는 옛 팀(외부 설치기가 깔던 CAD 팀이 2026-10-11 에 지운 루브릭을 가리킨다)도 같다. 사본은 남지 않는다.
    없는 원본은 여전히 404 이다."""
    _write_saved(root, _legacy_team())
    stale = solo(sid="stale_rubric")
    stale["graph"]["nodes"][0]["rubric"] = "no_such_rubric.md"          # registry/rubrics 에 없는 이름
    _write_saved(root, stale)
    _write_saved(root, solo())
    async with await _c(app) as c:
        legacy = await c.post("/api/structures/old_team/fork", json={"name": "Copy"})
        rubric = await c.post("/api/structures/stale_rubric/fork", json={})
        ghost = await c.post("/api/structures/ghost/fork", json={})
        fine = await c.post("/api/structures/solo/fork", json={})
    assert legacy.status_code == 400 and legacy.json()["detail"] == _line("panel")
    assert rubric.status_code == 400, rubric.text
    assert rubric.json()["detail"] == "Node 'solver': rubric file 'no_such_rubric.md' not found"      # 검증기 문구 그대로
    assert ghost.status_code == 404
    assert fine.status_code == 200 and fine.json()["meta"]["parent_id"] == "solo"
    names = sorted(p.name for p in (root / "structures").glob("*.json"))
    assert not [n for n in names if n.startswith(("old_team-fork-", "stale_rubric-fork-"))], names


# ── 번들 ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _bundle(struct: dict, *, nested: dict | None = None, fv: int = 4) -> bytes:
    """옛 판의 번들 — fv 4 는 패턴 블록이 든 번들의 판이었다. 자산(영혼) 하나와 새 모델 선언 하나를 같이 싣는다."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": fv}))
        z.writestr("structure.json", json.dumps(struct, ensure_ascii=False))
        for sid, doc in (nested or {}).items():
            z.writestr(f"structures/{sid}.json", json.dumps(doc, ensure_ascii=False))
        z.writestr("models_required.json", json.dumps([NEW_MODEL]))
        z.writestr("registry/souls/bundle_soul.md", "# bundle soul\n")
    return bio.getvalue()


async def test_importing_a_bundle_with_pattern_blocks_writes_nothing(app, root, monkeypatch):
    """패턴 블록이 든 번들은 미리보기에서도, 자산 · 모델 · 팀을 쓰기 **전에** 거절한다 — 하위 팀에 든 블록은 그 하위 팀의 이름으로.
    쓰기 함수를 막아 두므로 거절이 뒤(구조 검증 · 롤백)에서 났다면 이 시험이 터진다."""
    def _no_write(*args, **kwargs):
        raise AssertionError("the bundle wrote something before refusing its pattern blocks")

    monkeypatch.setattr(storage, "save_registry", _no_write)
    monkeypatch.setattr(storage, "merge_models", _no_write)
    models_before = (root / "registry" / "models.json").read_bytes()
    main = _legacy_team(sid="imported")
    main["graph"]["nodes"][0]["soul"] = "bundle_soul.md"
    outer = _parent(org_ref="inner", sid="outer")
    cases = [(_bundle(main), "imported"), (_bundle(main, fv=3), "imported"),
             (_bundle(outer, nested={"inner": _legacy_team(sid="inner")}, fv=2), "inner")]
    async with await _c(app) as c:
        for raw, where in cases:
            # 문구는 저장 · 실행의 거절과 같은 한 줄 그대로다 — 하위 팀의 블록만 어느 팀인지 앞에 붙는다
            expected = ("Node 'panel': pattern blocks were removed — replace this node with agent nodes"
                        if where == "imported" else
                        f"Team '{where}': Node 'panel': pattern blocks were removed — replace this node with agent nodes")
            for dry in ("true", "false"):
                r = await c.post(f"/api/structures/import?dry_run={dry}",
                                 files={"file": ("old.nabla.zip", raw, "application/zip")})
                assert r.status_code == 400 and r.json()["detail"] == expected, (where, dry, r.text)
    assert (root / "registry" / "models.json").read_bytes() == models_before
    assert not (root / "registry" / "souls" / "bundle_soul.md").exists()
    assert list((root / "structures").glob("*.json")) == []


@pytest.mark.parametrize("kind", ["method", "component"])
async def test_a_nested_team_with_the_main_teams_id_cannot_hide_its_pattern_blocks(app, root, monkeypatch, kind):
    """하위 팀의 id 가 메인 팀과 같으면 번들을 받지 않는다 — 예전 사전 검사는 id 를 키로 한 dict 를 써서 같은 id 의 깨끗한 하위
    팀이 메인을 덮었고, 메인의 패턴 블록이 검사를 빠져나가 미리보기는 통과 · 실제 가져오기는 자산을 먼저 썼다(교차 검토 P2-1)."""
    def _no_write(*args, **kwargs):
        raise AssertionError("the bundle wrote something before refusing it")

    monkeypatch.setattr(storage, "save_registry", _no_write)
    monkeypatch.setattr(storage, "merge_models", _no_write)
    main = _legacy_team(sid="collision")
    main["graph"]["nodes"][1]["kind"] = kind
    clean = {"meta": {"id": "collision", "name": "Clean", "version": 1, "status": "draft"},
             "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "x"}], "edges": [],
                       "final_output": "a"}, "policy": {}}
    raw = _bundle(main, nested={"collision": clean})
    async with await _c(app) as c:
        for dry in ("true", "false"):
            r = await c.post(f"/api/structures/import?dry_run={dry}",
                             files={"file": ("collision.nabla.zip", raw, "application/zip")})
            assert r.status_code == 400, (dry, r.text)
            assert r.json()["detail"] == "Member 'structures/collision.json' has the same id as the bundle's main team"
    assert not (root / "registry" / "souls" / "bundle_soul.md").exists()
    assert list((root / "structures").glob("*.json")) == []


@pytest.mark.parametrize("nodes", [1, True, 3.14, {"id": "a"}, "nodes"], ids=["int", "bool", "float", "object", "string"])
async def test_a_bundle_whose_graph_nodes_is_not_a_list_is_a_400_and_writes_nothing(app, root, monkeypatch, nodes):
    """뼈대가 틀린 팀 문서는 설명 있는 400 이다 — 예전에는 옛 패턴 블록 검사가 목록이 아닌 nodes 를 돌다 500 이 났다(교차 검토 P2-2).
    메인 팀과 하위 팀 모두, 미리보기와 실제 가져오기 모두."""
    def _no_write(*args, **kwargs):
        raise AssertionError("the bundle wrote something before refusing it")

    monkeypatch.setattr(storage, "save_registry", _no_write)
    monkeypatch.setattr(storage, "merge_models", _no_write)
    bad = {"meta": {"id": "bad", "name": "Bad"}, "graph": {"nodes": nodes}}
    cases = [(_bundle(bad), "structure.json malformed: graph.nodes must be a list"),
             (_bundle(_parent(org_ref="bad", sid="outer"), nested={"bad": bad}),
              "Member 'structures/bad.json' malformed: graph.nodes must be a list")]
    async with await _c(app) as c:
        for raw, expected in cases:
            for dry in ("true", "false"):
                r = await c.post(f"/api/structures/import?dry_run={dry}",
                                 files={"file": ("bad.nabla.zip", raw, "application/zip")})
                assert r.status_code == 400 and r.json()["detail"] == expected, (dry, r.status_code, r.text)
    assert list((root / "structures").glob("*.json")) == []


def test_the_legacy_helper_reads_a_malformed_document_as_having_no_blocks():
    """도우미는 모양이 틀린 문서에서 터지지 않는다 — 거절은 부르는 쪽(검증기 · 번들)의 일이다."""
    from backend.composite import legacy_pattern_nodes

    for doc in ({"graph": {"nodes": 1}}, {"graph": {"nodes": None}}, {"graph": []}, {"graph": {"nodes": "x"}}, [], None):
        assert legacy_pattern_nodes(doc) == []


def test_import_detail_keeps_valid_member_reasons_and_sanitizes_technical_ones():
    """번들의 검증된 `structures/<sid>.json` 멤버 이름은 보존하되, 기술 오류 · 경로 탈출 · 비밀값은 폴백으로 가린다."""
    from backend.structures_api import _import_detail

    kept = "Member 'structures/bad.json' malformed: graph.nodes must be a list"
    assert _import_detail(ValueError(kept)) == kept
    for raw in (
        "Member 'structures/../secret.json' malformed",
        "Member 'structures/bad.json' unreadable: RuntimeError at /etc/passwd",
        "Member 'structures/bad.json' rejected: token=synthetic-secret-value",
        "Member 'structures/bad.json' failed\nTraceback (most recent call last):",
    ):
        assert _import_detail(ValueError(raw)) == "Could not import this bundle", raw


async def test_exporting_a_team_with_pattern_blocks_is_a_400(app, root):
    """내보내면 어디서도 가져올 수 없는 번들이 된다 — 내보내기도 거절한다. 중첩한 하위 팀의 블록은 그 팀의 이름으로."""
    _write_saved(root, _legacy_team())
    _write_saved(root, _parent())
    async with await _c(app) as c:
        direct = await c.get("/api/structures/old_team/export")
        nested = await c.get("/api/structures/parent/export")
    canonical = "Node 'panel': pattern blocks were removed — replace this node with agent nodes"
    assert direct.status_code == 400 and direct.json()["detail"] == canonical
    assert nested.status_code == 400 and nested.json()["detail"] == f"Team 'old_team': {canonical}"


# ── 옛 run(불변식 5) ──────────────────────────────────────────────────────────────────────────────────────────


async def test_an_old_run_from_the_pattern_era_still_opens_and_resumes(app, root):
    """옛 run 의 스냅샷은 이미 평탄하다 — 블록이 전개된 노드(`panel.debater_a` …)만 들고, 블록 원본은 `meta.expansion.source` 에
    기록으로만 남는다. 빌더가 없어도 보기와 재개가 되고, 옛 run.json 은 고쳐 쓰지 않는다."""
    rid = "0000oldrun01"
    debaters = ["panel.debater_a", "panel.debater_b"]
    flat = {"meta": {"id": "old_team", "name": "Old team", "version": 1, "status": "testing",
                     "expansion": {"source": _legacy_team(), "composites": {"panel": {"ref": "method:debate"}},
                                   "warnings": [], "expanded_at": "2026-09-01T10:00:00"}},
            "graph": {"nodes": [{"id": "intro", "model": {"id": "claude-code"}, "role_prompt": "요청을 정리하라."},
                                *[{"id": d, "model": {"id": "claude-code"}, "role_prompt": "논증하라."} for d in debaters],
                                {"id": "panel.synthesizer", "model": {"id": "claude-code"}, "role_prompt": "종합하라.",
                                 "inputs": list(debaters)}],
                      "edges": [*[{"from": "intro", "to": d, "transfer": {"mode": "relay"}} for d in debaters],
                                *[{"from": d, "to": "panel.synthesizer", "transfer": {"mode": "relay"}} for d in debaters]],
                      "parallel_groups": [], "final_output": "panel.synthesizer"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}
    run_dir = root / "runs" / "2026-09-01" / f"run_{rid}"
    run_dir.mkdir(parents=True)
    raw = json.dumps({"run_id": rid, "schema": 2, "timestamp": "2026-09-01T10:00:00", "status": "stopped",
                      "structure": flat, "query": "옛 질문", "mode": "manual", "node_executions": [],
                      "totals": {"calls": 0}}, ensure_ascii=False)
    (run_dir / "run.json").write_text(raw, encoding="utf-8")
    async with await _c(app) as c:
        opened = await c.get(f"/api/runs/{rid}")
        assert opened.status_code == 200
        assert opened.json()["structure"]["meta"]["expansion"]["source"]["graph"]["nodes"][1]["kind"] == "method"
        resumed = await c.post(f"/api/runs/{rid}/resume")
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["resumed_from"] == rid
        new = await _wait(c, resumed.json()["run_id"])
    assert new["status"] == "completed", new.get("error")
    assert {e["node"] for e in new["node_executions"]} == {"intro", *debaters, "panel.synthesizer"}
    assert (run_dir / "run.json").read_text(encoding="utf-8") == raw
