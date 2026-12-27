"""실제 에이전트로 도는 기억 e2e(D175 · D796) — `NABLA_MEMORY_E2E=1` 일 때만. 실모델을 부르므로(구독 CLI 의 사용량) 기본 스위트 · CI 는 건너뛴다.

무엇을 재나: (1) 진짜 Claude Code 노드가 무엇이 있는지만 듣고 시작해, 기억 MCP 다리(`nabla mcp --agent-session`)로 스스로 찾아 답하고 `memory_write` 로 새 기억을 쓴다.
(2) 다른 계열인 진짜 Codex 노드가 다른 run 에서 그 기억을 찾는다. 두 프롬프트 어디에도 그 글이 없는데 답에 있으면 도구로 찾은 것이다. (1)의 말에는 찾으라는 말도, 도구의 이름도 없다 —
첫 프롬프트의 절이 일을 하는지는 그것으로 안다.

준비물: PATH 의 `claude` · `codex`(로그인됨), 비어 있는 포트 하나. 두 백엔드로 돈다 — SQLite(서버의 데이터 뿌리에 `memory/memory.db`, 설치
없음)와, `NABLA_TEST_DATABASE_URL` 이 있으면 PostgreSQL(pgvector 가 없어도 된다 — 키워드 검색으로 찾는다).
노드는 격리 모드 · headless 로 돈다 — 사용자의 개인 설정 · 훅을 싣지 않는다. 격리 홈(자격증명 사본)은 이 시험의 임시 폴더이고 끝나면 지운다.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import database as memory_database

from _paths import REPO_ROOT

pytestmark = [pytest.mark.no_api_auth,
              pytest.mark.skipif(os.environ.get("NABLA_MEMORY_E2E") != "1", reason="set NABLA_MEMORY_E2E=1 to run real agents")]
TOKEN = "nabla-e2e-token-" + uuid.uuid4().hex
FILLERS = ["The team's standup is at 09:30 KST.", "Pull requests need one approving review.",
           "The staging cluster is called blue.", "Use pnpm in every JavaScript repository.",
           "Release notes live in CHANGELOG.md.", "The primary region is Seoul.", "Logs are kept for 30 days.",
           "The design system uses 8px spacing.", "Customer data never leaves the EU bucket.",
           "Feature flags are named in kebab-case.", "The on-call rotation changes on Mondays."]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(memdb, tmp_path, allow_network):
    for tool in ("claude", "codex"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not on PATH")
    root = tmp_path                       # `memdb` 가 고른 데이터 뿌리 — SQLite 면 서버와 이 시험이 같은 `memory/memory.db` 를 본다
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    (root / "structures").mkdir()
    cli_home = Path(os.environ.get("TEMP", str(tmp_path))) / f"nabla-memory-e2e-{uuid.uuid4().hex[:8]}"
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    # NABLA_DATABASE_URL 은 `memdb` 가 이 프로세스에 둔 값 그대로 — Postgres 면 시험 DB, SQLite 면 빈 값(데이터 뿌리의 파일)
    env = {**os.environ, "NABLA_ROOT": str(root), "NABLA_API_TOKEN": TOKEN,
           "NABLA_API_BASE": base, "NABLA_CLI_HOME": str(cli_home), "PYTHONPATH": str(REPO_ROOT)}
    env.pop("NABLA_MOCK", None)
    log = open(tmp_path / "server.log", "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=str(REPO_ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            try:
                if httpx.get(f"{base}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        else:
            raise AssertionError("the server did not start:\n" + (tmp_path / "server.log").read_text(encoding="utf-8")[-3000:])
        client = httpx.Client(base_url=base, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30, trust_env=False)
        yield client, root
        client.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(cli_home, ignore_errors=True)          # 격리 홈의 자격증명 사본을 남기지 않는다


def _team(sid, agent):
    return {"meta": {"id": sid, "name": sid, "version": 1, "status": "testing"},
            "graph": {"nodes": [{"id": "agent", "agent_ref": agent, "role_prompt": "You are a careful assistant.",
                                 "transport": "headless", "harness_mode": "isolated", "permission": "edits",
                                 "timeout_seconds": 600}],
                      "edges": [], "parallel_groups": [], "final_output": "agent"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


def _run(client, root, sid, agent, query):
    assert client.post("/api/structures", json=_team(sid, agent)).status_code == 200
    started = client.post("/api/runs", json={"structure_id": sid, "query": query, "mode": "web"})
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    for _ in range(900):
        if client.get(f"/api/runs/{run_id}").json().get("status") != "running":
            break
        time.sleep(1)
    found = list((root / "runs").rglob(f"run_{run_id}/run.json"))
    assert found, f"run {run_id} left no run.json"
    return json.loads(found[0].read_text(encoding="utf-8"))


def test_claude_writes_back_through_mcp_and_codex_finds_it(server):
    client, root = server
    nonce = uuid.uuid4().hex[:6].upper()
    for text in ("The project codename is BLUE-HERON-7.", *FILLERS):
        assert client.post("/api/memory", json={"body": text}).json()["status"] == "confirmed"

    first = _run(client, root, "e2e-writer", "claude",
                 "What is the project codename? Then call your memory_write tool once with "
                 f"scope personal and body 'The release checkword is ZEBRA-{nonce}.' Reply with only the codename.")
    rec = first["node_executions"][0]
    assert first["status"] == "completed", rec.get("error")
    assert "## Memory" in rec["prompt_composed"] and "BLUE-HERON-7" not in rec["prompt_composed"]
    assert "memory" not in (rec.get("received") or {})
    assert "BLUE-HERON-7" in rec["output_raw"]                                       # 스스로 찾아 답했다
    with memory_database.engine().connect() as c:
        row = c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.body.contains(f"ZEBRA-{nonce}"))).first()
    assert row is not None, "claude did not save the memory through the MCP bridge"
    assert (row.origin, row.by_agent, row.status, row.scope, row.run_id) == (
        "agent_api", "claude", "inferred", "personal", first["run_id"])

    second = _run(client, root, "e2e-reader", "codex",
                  "Use your memory_search tool to find the release checkword. Reply with only the checkword.")
    rec2 = second["node_executions"][0]
    assert second["status"] == "completed", rec2.get("error")
    assert f"ZEBRA-{nonce}" not in rec2["prompt_composed"]
    assert f"ZEBRA-{nonce}" in rec2["output_raw"]                                     # 다른 계열이 MCP 로 찾았다
    print(json.dumps({"writer_run": first["run_id"], "reader_run": second["run_id"], "memory_id": row.id,
                      "writer_output": rec["output_raw"][:200], "reader_output": rec2["output_raw"][:200],
                      "writer_seconds": rec.get("seconds"), "reader_seconds": rec2.get("seconds")}, ensure_ascii=False))
