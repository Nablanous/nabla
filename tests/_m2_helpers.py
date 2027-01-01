"""M2 테스트 공용 — 작은 팀 구조와 러너 생성. 실기계는 읽지 않는다(mock 어댑터)."""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Optional

from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _models import load_models

REGISTRY = REPO_ROOT / "registry"
MODELS = load_models(REGISTRY)


def registry_with_claude(folder: Path) -> Path:
    """에이전트 `claude` 가 등록된 registry. 공개판에는 기본 에이전트가 없어(Q-54) `folder` 에 뜬 사본에 시험의 에이전트를 둔다."""
    if (REGISTRY / "roster" / "claude.json").is_file():
        return REGISTRY
    from _agent_specs import base_doc

    shutil.copytree(REGISTRY, folder)
    (folder / "roster" / "claude.json").write_text(json.dumps(base_doc("claude", "claude-code")), encoding="utf-8")
    return folder


def node(nid: str, prompt: str = "do the thing", **extra: Any) -> dict[str, Any]:
    n: dict[str, Any] = {"id": nid, "model": {"id": "claude-code"}, "role_prompt": prompt,
                         "output_contract": "prose"}
    n.update(extra)
    return n


def edge(a: str, b: str, **extra: Any) -> dict[str, Any]:
    e: dict[str, Any] = {"from": a, "to": b, "transfer": {"mode": "relay", "payload": "full"}}
    e.update(extra)
    return e


def team(nodes: list[dict[str, Any]], edges: list[dict[str, Any]], final: str,
         policy: Optional[dict[str, Any]] = None, groups: Optional[list] = None) -> dict[str, Any]:
    return {
        "meta": {"id": "t-m2", "name": "M2 team", "version": 1, "status": "draft"},
        "graph": {"nodes": nodes, "edges": edges, "parallel_groups": groups or [],
                  "final_output": final},
        "policy": {"max_parallel": 2, "on_node_failure": "abort", "retry_per_node": 0,
                   **(policy or {})},
    }


def make_runner(struct: dict[str, Any], tmp_path: Path, *, factory=None, query: str = "q",
                **kw: Any) -> TeamRunner:
    if factory is None:
        def factory(entry):
            return MockAdapter(entry)
    return TeamRunner(struct, query, registry_dir=REGISTRY, runs_root=tmp_path,
                      adapter_factory=factory, models=MODELS, timeout_grace=0.0, **kw)


def run(struct: dict[str, Any], tmp_path: Path, **kw: Any) -> tuple[dict[str, Any], TeamRunner]:
    r = make_runner(struct, tmp_path, **kw)
    return asyncio.run(r.run()), r


def events_of(runner: TeamRunner) -> list[dict[str, Any]]:
    p = Path(runner.run_dir) / "events.ndjson"
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
