"""Phase 3 검증: FastAPI 엔드포인트(mock 어댑터로 실행)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import atomic_io, repository_edit, storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _paths import REPO_ROOT
from _teams import best_of_n, pipeline, solo
from _optional import needs_seed_roster

# 이 파일이 실행 · 복제하는 팀 — 출하 팀(패턴 프리셋)이 없어졌으므로(2026-10-11) 픽스처가 tmp 뿌리에 저장해 둔다.
# 모양은 지운 프리셋 그대로다(`tests/_teams.py`): solo 는 노드 하나, pipeline 은 verifier → worker 되돌림 루프, best_of_n 은 병렬 그룹.
SAVED = (solo, pipeline, best_of_n)


def _mock_factory(entry):
    return MockAdapter(entry)


# 오케스트레이터 입구(D93)에 먹일 설계 산출물. MockAdapter 는 스키마만 보고 채우므로
# structure 자리에 문자열이 들어가 normalize_plan 이 반려한다 — 그래서 직접 준다.
_CHI_DESIGN = '{"reason": "테스트 설계", "structure": {"meta": {"id": "t", "name": "t", "status": "draft"}, "graph": {"nodes": [{"id": "answer", "model": {"id": "claude-code"}, "role_prompt": "답하라"}], "edges": [], "final_output": "answer"}, "policy": {}}}'


@pytest.fixture
def app(tmp_path, monkeypatch):
    # runs·saved structures·registry 는 tmp 로 격리(레지스트리는 실제 것을 복제) → 레포 오염 방지
    import shutil

    real_registry = REPO_ROOT / "registry"
    shutil.copytree(real_registry, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    for team in SAVED:
        storage.save_structure(team())          # 저장 검증을 지난다 — 픽스처 팀이 지금 검증기로 유효하다는 것도 같이 잰다
    a = create_app()
    a.state.adapter_factory = _mock_factory
    return a


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_list_and_get_structures(app):
    async with await _c(app) as c:
        r = await c.get("/api/structures")
        assert r.status_code == 200
        rows = r.json()
        # 목록은 이 뿌리에 저장한 팀뿐이다 — 출하 팀(패턴 프리셋)은 2026-10-11 에 없어져 source 'preset' 줄도 없다
        assert {s["meta"]["id"] for s in rows} == {team()["meta"]["id"] for team in SAVED}
        assert {s["source"] for s in rows} == {"saved"}
        # 각 카드에 stats 포함
        assert all("stats" in s["meta"] for s in rows)

        r2 = await c.get("/api/structures/pipeline")
        assert r2.status_code == 200
        assert r2.json()["meta"]["id"] == "pipeline"

        assert (await c.get("/api/structures/nope")).status_code == 404


async def test_registry(app):
    async with await _c(app) as c:
        models = (await c.get("/api/registry/models")).json()
        assert {m["id"] for m in models} >= {"claude-code", "codex", "gemini-api"}
        # Knowledge 편집 라우트(`/api/registry/{kind}`)는 D108 에서 삭제됐다
        assert (await c.get("/api/registry/skills")).status_code == 404


async def test_team_history_filters_before_pagination(app, monkeypatch):
    rows = [{"run_id": f"other-{i}", "structure_id": "other"} for i in range(501)]
    rows += [{"run_id": f"team-{i}", "structure_id": "team"} for i in range(503)]
    monkeypatch.setattr(storage, "list_runs", lambda: rows)
    async with await _c(app) as c:
        first = (await c.get("/api/runs", params={"structure_id": "team", "limit": 500})).json()
        second = (await c.get("/api/runs", params={"structure_id": "team", "limit": 500, "offset": 500})).json()
        assert first["total"] == second["total"] == 503
        assert len(first["runs"]) == 500
        assert [row["run_id"] for row in second["runs"]] == ["team-500", "team-501", "team-502"]
        assert (await c.get("/api/runs", params={"structure_id": "missing"})).json() == {"total": 0, "runs": []}


async def test_validate_endpoint(app):
    async with await _c(app) as c:
        bad = {"meta": {"id": "x", "name": "x", "status": "draft"},
               "graph": {"nodes": [], "final_output": "z"},
               "policy": {"max_total_calls": 1, "max_parallel": 1}}
        r = await c.post("/api/structures/validate", json=bad)
        assert r.status_code == 200
        assert r.json()["valid"] is False


async def test_fork(app):
    async with await _c(app) as c:
        forked = (await c.post("/api/structures/solo/fork", json={"name": "내 솔로"})).json()
        assert forked["meta"]["parent_id"] == "solo"
        assert forked["meta"]["status"] == "draft"


@pytest.mark.parametrize("length", [70, 71, 80])
async def test_fork_keeps_the_full_parent_and_retries_a_taken_suffix(app, length, monkeypatch):
    sid = "s" * length
    parent = storage.save_structure(solo(sid=sid))
    taken = sid[:70] + "-fork-aaaa"
    original = storage.save_structure(solo(sid=taken))
    suffixes = iter(["aaaa", "bbbb"])
    monkeypatch.setattr(storage, "uuid", SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=next(suffixes))))
    async with await _c(app) as c:
        response = await c.post(f"/api/structures/{sid}/fork", json={"name": "Copy"})
    assert response.status_code == 200, response.text
    meta = response.json()["meta"]
    assert meta["id"] == sid[:70] + "-fork-bbbb"
    assert meta["parent_id"] == sid and meta["name"] == "Copy" and meta["status"] == "draft"
    assert storage.get_structure(taken) == original and storage.get_structure(sid) == parent


@pytest.mark.parametrize("generated", [False, True])
async def test_team_save_and_delete_preserve_occupied_paths(app, generated):
    folder = storage.structures_dir()
    if generated:
        folder /= "generated"
        folder.mkdir()
    async with await _c(app) as c:
        for sid, content in [("broken", b"\xff"), ("partial", b"{"), ("mismatch", b'{"meta":{"id":"elsewhere"}}')]:
            path = folder / f"{sid}.json"
            path.write_bytes(content)
            assert (await c.post("/api/structures", json=solo(sid=sid))).status_code == 409
            assert (await c.delete(f"/api/structures/{sid}")).status_code == 409
            assert path.read_bytes() == content
        # 대소문자를 접는 파일시스템에서는 두 철자가 같은 파일이다. 다른 환경에서도 실제 별칭을 만든다.
        upper = folder / "Alpha.json"
        lower = folder / "alpha.json"
        atomic_io.write_json(upper, solo(sid="Alpha"))
        if not lower.exists():
            lower.hardlink_to(upper)
        before = upper.read_bytes()
        assert (await c.post("/api/structures", json={**solo(sid="alpha"), "base_version": repository_edit.NEW_DOCUMENT_VERSION})).status_code == 409
        assert (await c.delete("/api/structures/alpha")).status_code == 409
        assert upper.read_bytes() == lower.read_bytes() == before


def test_new_team_never_replaces_a_file_created_after_validation(app, monkeypatch):
    target = storage.structures_dir() / "racing.json"
    write = atomic_io.write_bytes

    def race(path, data, **kwargs):
        if path == target:
            target.write_bytes(b"external")
        return write(path, data, **kwargs)

    monkeypatch.setattr(atomic_io, "write_bytes", race)
    with pytest.raises(repository_edit.DocumentConflict):
        storage.save_structure(solo(sid="racing"), base_version=repository_edit.NEW_DOCUMENT_VERSION)
    assert target.read_bytes() == b"external"
    assert not list(target.parent.glob("*.tmp"))


async def _wait_run(c, run_id, timeout=10.0):
    for _ in range(int(timeout / 0.1)):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") in ("completed", "failed", "aborted_budget", "timeout", "stopped"):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("run 미완료")


@pytest.mark.parametrize("rating", [-1, 0, 6, 100])
async def test_rating_rejects_out_of_range_without_changing_the_run(app, rating):
    """범위 밖 평점은 400이며 기존 평점·코멘트·실행 문서를 보존한다."""
    async with await _c(app) as c:
        created = await c.post("/api/runs", json={"query": "1+1?", "structure_id": "solo"})
        assert created.status_code == 200
        run_id = created.json()["run_id"]
        assert (await _wait_run(c, run_id))["status"] == "completed"
        rated = await c.post(f"/api/runs/{run_id}/rating", json={"rating": 4, "comment": "Keep this"})
        assert rated.status_code == 200
        before = storage.get_run(run_id)

        rejected = await c.post(f"/api/runs/{run_id}/rating", json={"rating": rating, "comment": "Replace this"})

        assert rejected.status_code == 400, rejected.json()
        assert storage.get_run(run_id) == before
        assert (await c.get(f"/api/runs/{run_id}")).json()["rating"] == 4


@pytest.mark.parametrize("rating", [1, 2, 3, 4, 5])
async def test_rating_accepts_the_scale_and_can_be_cleared(app, rating):
    """1-5 모두 저장하고 null 초기화 계약도 유지한다."""
    async with await _c(app) as c:
        created = await c.post("/api/runs", json={"query": "1+1?", "structure_id": "solo"})
        assert created.status_code == 200
        run_id = created.json()["run_id"]
        assert (await _wait_run(c, run_id))["status"] == "completed"

        rated = await c.post(f"/api/runs/{run_id}/rating", json={"rating": rating, "comment": "Good"})
        assert rated.status_code == 200
        assert storage.get_run(run_id)["rating"] == rating
        assert storage.get_run(run_id)["rating_comment"] == "Good"

        cleared = await c.post(f"/api/runs/{run_id}/rating", json={"rating": None, "comment": None})
        assert cleared.status_code == 200
        assert storage.get_run(run_id)["rating"] is None
        assert storage.get_run(run_id)["rating_comment"] is None


async def test_run_solo_end_to_end(app):
    async with await _c(app) as c:
        resp = await c.post("/api/runs", json={"query": "1+1?", "structure_id": "solo"})
        assert resp.status_code == 200
        run_id = resp.json()["run_id"]
        run = await _wait_run(c, run_id)
        assert run["status"] == "completed"
        assert run["final_output"].strip()
        # 목록에 등장(페이지 형태 {total, runs} + 질문 스니펫 컬럼)
        page = (await c.get("/api/runs")).json()
        assert page["total"] >= 1
        assert any(r["run_id"] == run_id and r.get("query") == "1+1?" for r in page["runs"])
        # 요약(스펜드 트래킹)
        summ = (await c.get("/api/runs/summary")).json()
        assert summ["total"]["runs"] >= 1 and "by_structure" in summ
        # rating
        rated = await c.post(f"/api/runs/{run_id}/rating", json={"rating": 4, "comment": "좋음"})
        assert rated.status_code == 200
        assert (await c.get(f"/api/runs/{run_id}")).json()["rating"] == 4
        # 삭제
        assert (await c.delete(f"/api/runs/{run_id}")).status_code == 200
        assert (await c.get(f"/api/runs/{run_id}")).status_code == 404
        assert (await c.delete(f"/api/runs/{run_id}")).status_code == 404


async def test_required_workspace_is_rejected_before_the_run_starts(app):
    """D55: `policy.workspace = "required"` 는 **런을 시작하기 전에** 400 으로 거절한다.

    D33 이 사전 400 을 폐기하고 노드 단위 fail-fast 로 대체한 것은, 한 그래프가
    workspace 없는 채팅과 workspace 필요한 설계를 동시에 담당해 정책을 required 로
    걸 수 없었기 때문이다. 분리했으니 사전 거절을 되살릴 수 있다 — 라우터 콜
    1회조차 태우지 않고 원인이 명확한 400 을 돌려준다.

    ⚠️ 예전에는 `chi_design`·`chi_refine` 프리셋을 대상으로 삼았다. D102 가 그 둘을
    지웠고, 출하 프리셋은 2026-10-11 에 전부 없어졌다. 그래서 대상을 테스트가 만든다 —
    여기서 잠그는 것은 정책 한 줄의 효력이지 어느 팀의 배선이 아니다.
    """
    async with await _c(app) as c:
        made = await c.post("/api/structures", json={
            "meta": {"id": "ws_required_probe", "name": "작업폴더 필수 탐침",
                     "description": "사전 거절 가드용", "status": "draft"},
            "policy": {"workspace": "required"},
            "graph": {
                "nodes": [{"id": "worker", "model": {"id": "claude-code"},
                           "role_prompt": "파일을 고쳐라", "output_contract": "prose"}],
                "edges": [], "final_output": "worker",
            },
        })
        assert made.status_code == 200, made.text

        resp = await c.post("/api/runs", json={
            "query": "필렛 반경만 2 mm로 수정해줘", "structure_id": "ws_required_probe",
        })
        assert resp.status_code == 400, resp.text
        assert "workspace" in resp.json()["detail"]


async def test_run_pipeline_loop(app):
    async with await _c(app) as c:
        run_id = (await c.post("/api/runs", json={"query": "물리 문제", "structure_id": "pipeline"})).json()["run_id"]
        run = await _wait_run(c, run_id)
        assert run["status"] == "completed"
        assert run["loop_counts"].get("verifier->worker") == 1


async def test_stop_unbounded_loop_run(app):
    # 항상 fail 인 verifier → 무제한 루프 → stop API 로 중지
    import json as _json
    from backend.executor.adapters.mock import default_responder

    fail = _json.dumps({"verdict": "fail", "failed_items": [], "feedback": "다시"}, ensure_ascii=False)
    loop_entered = asyncio.Event()

    def responder(prompt, node, index, model_id):
        if node["id"] == "verifier":
            if index >= 1:
                loop_entered.set()
            return fail
        return default_responder(prompt, node, index, model_id)

    app.state.adapter_factory = lambda entry: MockAdapter(entry, responder=responder)
    async with await _c(app) as c:
        structure = (await c.get("/api/structures/pipeline")).json()
        for edge in structure["graph"]["edges"]:
            if edge["from"] == "verifier" and edge["to"] == "worker":
                edge.pop("max_iterations", None)
        structure["policy"].pop("max_total_calls", None)
        run_id = (await c.post("/api/runs", json={"query": "q", "structure": structure})).json()["run_id"]
        await asyncio.wait_for(loop_entered.wait(), timeout=3)
        r = await c.post(f"/api/runs/{run_id}/stop")
        assert r.status_code == 200
        run = await _wait_run(c, run_id)
        assert run["status"] == "stopped"
        # 없는 run 은 404
        assert (await c.post("/api/runs/ghost/stop")).status_code == 404


async def test_run_bad_structure_rejected(app):
    async with await _c(app) as c:
        bad = {"meta": {"id": "x", "name": "x", "status": "draft"},
               "graph": {"nodes": [], "final_output": "z"},
               "policy": {"max_total_calls": 1, "max_parallel": 1}}
        r = await c.post("/api/runs", json={"query": "q", "structure": bad})
        assert r.status_code == 400


async def test_manual_run_with_structure_id(app):
    # Chat 의 Auto OFF 경로: structure_id 로 수동 실행
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"query": "1+1?", "structure_id": "best_of_n", "mode": "manual"})
        assert r.status_code == 200
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        assert run["mode"] == "manual"
        assert run["structure"]["meta"]["id"] == "best_of_n"


@needs_seed_roster
async def test_an_agent_run(app):
    """노드 하나 run(D651 3단계 - 채팅 턴의 후신) — `POST /api/runs` 의 `agent` 가 로스터 에이전트 하나를 즉석 solo 구조로 돌린다."""
    async with await _c(app) as c:
        # D108: 라우터가 없다. 팀 · 모델 · 에이전트 가운데 아무것도 고르지 않으면 400.
        assert (await c.post("/api/runs", json={"query": "x"})).status_code == 400
        r = await c.post("/api/runs", json={"query": "질량 2kg 물체의 운동에너지 계산", "agent": {"id": "claude"}, "source": "chat"})
        assert r.status_code == 200, r.text
        assert r.json()["agent_id"] == "claude"
        run = await _wait_run(c, r.json()["run_id"])
        # 모드를 고르지 않은 노드 하나 run 은 직접 대화(`chat`)이고 출처는 요청의 것이다
        assert run["mode"] == "chat" and run["source"] == "chat"
        # 토큰 합산이 run 에 기록됨(mock 어댑터도 토큰 생성)
        assert run["totals"]["tokens"]["total"] > 0


async def test_upload_size_boundary_and_worker_thread(app, tmp_path, monkeypatch):
    import threading

    from backend import atomic_io

    loop = threading.get_ident()
    replace = atomic_io.replace
    moved = []

    def check_replace(tmp, dest):
        if dest.parent.name == "uploads":
            assert threading.get_ident() != loop
            assert tmp.parent == dest.parent and not dest.exists()
            moved.append(tmp.stat().st_size)
        replace(tmp, dest)

    monkeypatch.setattr(atomic_io, "replace", check_replace)
    content = b"a" * (20 * 1024 * 1024)
    async with await _c(app) as c:
        ok = await c.post("/api/uploads", files={"file": ("한 글.bin", content)})
        large = await c.post("/api/uploads", files={"file": ("over.bin", content + b"!")})
    assert ok.status_code == 200 and ok.json()["name"] == "한_글.bin" and ok.json()["size"] == len(content)
    assert large.status_code == 400 and large.json() == {"detail": "File too large (20MB limit)"}
    assert moved == [len(content)]
    saved = tmp_path / "runs" / ok.json()["path"]
    assert list(saved.parent.iterdir()) == [saved] and saved.read_bytes() == content


async def test_upload_stops_at_one_extra_byte_even_with_unknown_size(tmp_path, monkeypatch):
    from fastapi import HTTPException, UploadFile

    from backend import files_api

    class Source:
        total = 0

        def read(self, size):
            assert 0 < size <= files_api._CHUNK_SIZE
            self.total += size
            assert self.total <= 20 * 1024 * 1024 + 1
            return b"x" * size

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    source = Source()
    with pytest.raises(HTTPException) as error:
        await files_api.upload_file(UploadFile(source))
    assert error.value.status_code == 400 and source.total == 20 * 1024 * 1024 + 1
    assert not list((tmp_path / "uploads").iterdir())


@pytest.mark.parametrize("failure", ["write", "replace"])
async def test_upload_failure_removes_the_partial_file(tmp_path, monkeypatch, failure):
    import io

    from fastapi import UploadFile

    from backend import files_api

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    make_tmp = files_api.tempfile.NamedTemporaryFile

    def broken_tmp(**kwargs):
        tmp = make_tmp(**kwargs)
        write = tmp.write

        def fail(data):
            write(data[:1])
            raise OSError("write failed")

        tmp.write = fail
        return tmp

    def broken_replace(tmp, dest):
        assert tmp.read_bytes() == b"data" and not dest.exists()
        raise OSError("replace failed")

    if failure == "write":
        monkeypatch.setattr(files_api.tempfile, "NamedTemporaryFile", broken_tmp)
    else:
        monkeypatch.setattr(files_api.atomic_io, "replace", broken_replace)
    with pytest.raises(OSError, match=failure):
        await files_api.upload_file(UploadFile(io.BytesIO(b"data")))
    assert not list((tmp_path / "uploads").iterdir())


async def test_upload_and_run_with_attachment(app, tmp_path):
    async with await _c(app) as c:
        # 업로드
        up = await c.post("/api/uploads", files={"file": ("문제.png", b"\x89PNG fake", "image/png")})
        assert up.status_code == 200
        rel = up.json()["path"]
        assert rel.startswith("uploads/")
        # 첨부와 함께 실행
        r = await c.post("/api/runs", json={"query": "이미지 문제 풀어줘", "structure_id": "solo", "attachments": [rel]})
        assert r.status_code == 200
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        assert run["attachments"] == [rel.split("_", 1)[1]] or run["attachments"][0].endswith(".png")
        # 프롬프트에 첨부 안내 포함 + 노드 워크스페이스에 파일 복사됨
        assert "첨부 파일" in run["node_executions"][0]["prompt_composed"]
        copied = list((tmp_path / "runs").glob(f"*/run_{run['run_id']}/nodes/*/*.png"))
        assert copied, "첨부가 노드 워크스페이스에 복사되어야 함"
        # 경로 탈출 거부
        bad = await c.post("/api/runs", json={"query": "q", "structure_id": "solo", "attachments": ["uploads/../../etc/passwd"]})
        assert bad.status_code == 400


async def test_structure_delete(app):
    async with await _c(app) as c:
        # 저장본(fork)은 삭제 가능 — 응답은 {"deleted": True} 하나다(출하 팀이 없어 `reverted_to_preset` 도 없다)
        forked = (await c.post("/api/structures/solo/fork", json={"name": "지울 것"})).json()
        fid = forked["meta"]["id"]
        r = await c.delete(f"/api/structures/{fid}")
        assert r.status_code == 200 and r.json() == {"deleted": True}
        assert (await c.get(f"/api/structures/{fid}")).status_code == 404
        # 없는 구조 404
        assert (await c.delete("/api/structures/ghost-xyz")).status_code == 404
        # 옛 프리셋과 같은 id 의 저장 팀도 그냥 지워진다 — 막지도 않고, 지운 뒤 되살아나는 출하본도 없다
        r2 = await c.delete("/api/structures/solo")
        assert r2.status_code == 200 and r2.json() == {"deleted": True}
        assert (await c.get("/api/structures/solo")).status_code == 404


async def test_list_includes_graph(app):
    async with await _c(app) as c:
        items = (await c.get("/api/structures")).json()
        assert len(items) == len(SAVED)          # 빈 목록이면 아래 all() 이 아무것도 안 재고 초록이 된다
        assert all("graph" in s and s["graph"].get("nodes") for s in items)


async def test_list_carries_only_the_orchestration_part_of_policy(app):
    """Studio › Workflows 는 고정 흐름만 늘어놓는다(D698 D16) - 목록 행이 도는 방식(D644)을 문서의 꼴 그대로 싣고, 나머지 policy 는 싣지 않는다."""
    async with await _c(app) as c:
        solo = (await c.get("/api/structures/solo")).json()
        solo.setdefault("policy", {})["orchestration"] = {"mode": "fixed"}
        solo["policy"]["network"] = True
        assert (await c.post("/api/structures", json=solo)).status_code == 200
        rows = {s["meta"]["id"]: s for s in (await c.get("/api/structures")).json()}
        assert rows["solo"]["policy"] == {"orchestration": {"mode": "workflow"}}
        assert "policy" not in rows["pipeline"] or set(rows["pipeline"]["policy"]) == {"orchestration"}


async def test_run_with_inline_structure(app):
    # 미저장 편집본을 인라인으로 실행
    async with await _c(app) as c:
        solo = (await c.get("/api/structures/solo")).json()
        solo["meta"]["name"] = "편집중 솔로"
        r = await c.post("/api/runs", json={"query": "1+1?", "structure": solo})
        assert r.status_code == 200
        run = await _wait_run(c, r.json()["run_id"])
        assert run["structure"]["meta"]["name"] == "편집중 솔로"
