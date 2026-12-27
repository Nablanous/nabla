"""감사 수정(D21) 회귀 테스트 — 스케줄러·격리·보안·라우터·API 표면."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.availability import unavailable_models_in
from backend.executor.adapters.cli_common import clean_env
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _models import load_models
# 팀은 인라인 빌더가 짓는다(출하 프리셋은 없어졌다). 노드가 전부 인라인 model 이라 agent_ref 해소(D95)가 필요 없다.
from _teams import debate, hierarchy, llm_blender, pipeline, solo


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


def _run(struct, tmp_path, query="질문", **mock_kwargs):
    runner = TeamRunner(
        struct, query, registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, **mock_kwargs), models=MODELS,
        timeout_grace=0.0,
    )
    return asyncio.run(runner.run()), runner


# ── 스케줄러: 템플릿 하류 forward 엣지 순서 보장 ─────────────────────
def _spawn_downstream_struct():
    s = hierarchy()
    s["graph"]["nodes"].append({
        "id": "synth", "model": {"id": "claude-code"},
        "role_prompt": "worker 결과를 종합하라.", "output_contract": "prose",
    })
    s["graph"]["edges"].append({
        "from": "worker", "to": "synth",
        "transfer": {"mode": "relay", "payload": "full", "visibility": {"source_identity": True}},
    })
    s["graph"]["final_output"] = "synth"
    return s


def test_template_downstream_waits_for_spawn(tmp_path):
    run, runner = _run(_spawn_downstream_struct(), tmp_path)
    assert run["status"] == "completed"
    order = [e["node"] for e in run["node_executions"]]
    # synth 는 반드시 모든 worker 인스턴스 뒤 (이전엔 해시 순서에 따라 먼저 실행되는 오답)
    assert order.index("synth") > max(i for i, n in enumerate(order) if n.startswith("worker#"))
    synth_prompt = [e for e in run["node_executions"] if e["node"] == "synth"][0]["prompt_composed"]
    assert "worker" in synth_prompt and "결과" in synth_prompt  # spawn 결합 출력이 입력에 존재
    assert "worker" in runner._node_preds("synth")  # 템플릿도 선행자


# ── 스케줄러: 그룹 멤버의 나가는 재시도 루프 실행 ────────────────────
def test_group_member_retry_loop_fires(tmp_path):
    s = pipeline(max_it=3)
    s["graph"]["parallel_groups"] = [{"id": "vg", "nodes": ["verifier"], "rounds": 1}]
    run, _ = _run(s, tmp_path)
    assert run["status"] == "completed"
    # mock verifier: 1회차 fail → 루프 1회 → pass (이전엔 그룹 멤버 루프가 무음 무시)
    assert run["loop_counts"].get("verifier->worker") == 1


# ── 타임아웃 = 즉시 반영(재시도 없음) ────────────────────────────────
def test_timeout_no_retry(tmp_path):
    s = solo()
    # 재시도를 허락한 정책이어야 "타임아웃은 재시도하지 않는다" 를 잰다 — 0 이면 아래 calls == 1 이 아무것도 증명하지 않는다
    assert s["policy"]["retry_per_node"] == 1
    s["graph"]["nodes"][0]["timeout_seconds"] = 1
    run, _ = _run(s, tmp_path, hang_nodes={"solver"})
    assert run["totals"]["calls"] == 1          # 이전엔 2 (조용한 재시도로 벽시계 2배)
    assert run["node_executions"][-1]["status"] == "timeout"


# ── 익명 라벨: 결정적 고유 라벨 A/B/C ────────────────────────────────
def test_anonymous_labels_distinct(tmp_path):
    run, _ = _run(llm_blender(), tmp_path)
    ranker = [e for e in run["node_executions"] if e["node"] == "ranker"][0]["prompt_composed"]
    fuser = [e for e in run["node_executions"] if e["node"] == "fuser"][0]["prompt_composed"]
    for p in (ranker, fuser):
        assert "익명 참여자 A" in p and "익명 참여자 B" in p and "익명 참여자 C" in p
    # 정체(노드 id)는 여전히 감춰짐
    assert "candidate_a 의 출력" not in ranker


def test_group_cross_round_labels_distinct(tmp_path):
    run, _ = _run(debate(), tmp_path)
    r2 = [e for e in run["node_executions"] if e["iteration"] == 2][0]["prompt_composed"]
    assert "익명 참여자 A" in r2 or "익명 참여자 B" in r2  # 멤버 순서 기반 고유 라벨


# ── save_structure 경로 탈출 차단 ───────────────────────────────────
def test_save_structure_rejects_path_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    s = solo()
    s["meta"]["id"] = "../../../../tmp/pwn"
    with pytest.raises(ValueError):
        storage.save_structure(s)
    s["meta"]["id"] = "정상-id_1.2"
    storage.save_structure(s)  # 정상 id 는 통과


# ── clean_env: CLI 서브프로세스에 API 키 미상속 ──────────────────────
def test_clean_env_strips_api_keys(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-1")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok")
    monkeypatch.setenv("PATH", "/usr/bin")
    env = clean_env()
    assert "DEEPSEEK_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env.get("PATH") == "/usr/bin"


# ── 스크래치 격리: 라우팅·증류 CLI cwd 가 홈 트리 밖 + 정리됨 ────────
# ── 프리플라이트 ─────────────────────────────────────────────────────
def test_unavailable_models_preflight():
    s = solo()
    s["graph"]["nodes"][0]["model"] = {"id": "deepseek-api"}
    models = [{"id": "deepseek-api", "available": False, "availability_reason": "API 키 없음"}]
    bad = unavailable_models_in(s, models)
    assert bad and "deepseek-api" in bad[0] and "API 키 없음" in bad[0]
    assert solo()["graph"]["nodes"][0]["model"] == {"id": "claude-code"}
    assert unavailable_models_in(solo(), [{"id": "claude-code", "available": True}]) == []


# ── API 표면: resume·distill·memory·워크스페이스 동시 실행 가드 ──────
@pytest.fixture
def app(tmp_path, monkeypatch):
    import shutil as _sh

    _sh.copytree(REGISTRY, tmp_path / "registry")
    # 저장한 팀 하나(structures/solo.json) — structure_id 'solo' 로 run 을 띄운다. 출하 팀은 없으므로 이게 유일한 팀이다.
    (tmp_path / "structures").mkdir()
    (tmp_path / "structures" / "solo.json").write_text(json.dumps(solo(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)  # memory_dir 용
    from backend.main import create_app

    a = create_app()
    a.state.adapter_factory = lambda e: MockAdapter(e)
    return a


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _wait_done(c, run_id, tries=100):
    for _ in range(tries):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") != "running":
            return r
        await asyncio.sleep(0.05)
    raise AssertionError("run 미완료")


async def test_resume_endpoint(app):
    async with _c(app) as c:
        rid = (await c.post("/api/runs", json={"structure_id": "solo", "query": "q"})).json()["run_id"]
        run = await _wait_done(c, rid)
        assert run["status"] == "completed"
        # 완료 run 재개는 400
        assert (await c.post(f"/api/runs/{rid}/resume")).status_code == 400
        # stopped 로 조작 후 재개 → 새 run
        storage.update_run(rid, {"status": "stopped"})
        r2 = await c.post(f"/api/runs/{rid}/resume")
        assert r2.status_code == 200
        new_id = r2.json()["run_id"]
        run2 = await _wait_done(c, new_id)
        assert run2["resumed_from"] == rid and run2["status"] == "completed"


async def test_workspace_concurrent_guard(app, tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / "a").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "i"], check=True)

    app.state.adapter_factory = lambda e: MockAdapter(e, hang_nodes={"solver"})  # 1차 run 유지용
    # 노드 하나면 된다 — 첫 run 이 그 노드에서 멈춰 있는 동안 같은 repo 로 두 번째 run 을 띄운다
    struct = solo(sid="workspace_guard")
    struct["policy"]["workspace"] = "optional"
    struct["graph"]["nodes"][0]["timeout_seconds"] = 5
    async with _c(app) as c:
        body = {"structure": struct, "query": "q", "workspace": str(repo), "workspace_branch": False}
        r1 = await c.post("/api/runs", json=body)
        assert r1.status_code == 200
        r2 = await c.post("/api/runs", json=body)   # 같은 repo 동시 실행 → 409
        assert r2.status_code == 409
        await c.post(f"/api/runs/{r1.json()['run_id']}/stop")
        await _wait_done(c, r1.json()["run_id"], tries=300)
