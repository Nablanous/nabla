"""노드 대화의 어댑터 부산물은 run 폴더로 간다(어댑터 감사 인계).

`node_chat` 이 `artifacts_dir` 을 안 넘겨서 codex 는 `-o codex_last.txt` 를, claude 는 역할 파일·MCP 설정을 노드 cwd 에
남겼다 — 워크스페이스 모드면 그 cwd 가 사용자 레포다. 러너의 `nodes/<seq>_<node>` 와 같은 층에 턴마다 새 폴더를 준다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend import node_chat, storage
from backend.executor.adapters.base import AdapterResult


def _run(tmp_path: Path, repo: Path) -> dict:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    return {"run_id": "r1", "status": "completed", "permission": "edits", "run_dir": str(run_dir),
            "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": "fake"}, "role_prompt": "x"}]}},
            "node_executions": [{"node": "a", "model": "fake", "cwd": str(repo),
                                 "output_raw": "prev", "prompt_composed": "q"}]}


class _Fake:
    supports_session = False

    def __init__(self, seen: dict, write: bool):
        self.seen, self.write = seen, write

    async def call(self, prompt, spec, ws, **kw):
        self.seen.update(cwd=Path(ws), artifacts_dir=kw.get("artifacts_dir"))
        if self.write:
            Path(kw["artifacts_dir"], "codex_last.txt").write_text("answer", encoding="utf-8")
        return AdapterResult(text="ok", duration=0.01, ok=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "list_models", lambda: [{"id": "fake", "interface": "cli"}])
    r = tmp_path / "user-repo"
    r.mkdir()
    return r


def test_byproducts_land_in_the_run_folder_not_the_node_cwd(tmp_path, repo):
    seen: dict = {}
    run = _run(tmp_path, repo)
    out = asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True,
                                           adapter_factory=lambda e: _Fake(seen, write=True)))
    assert out["ok"] and seen["cwd"] == repo
    art = Path(seen["artifacts_dir"])
    assert art.parent == tmp_path / "run" / "nodes" and art.name.startswith("chat_a_")
    assert (art / "codex_last.txt").is_file()
    assert not any(repo.iterdir()), "사용자 레포(노드 cwd)에 부산물이 남았다"


def test_each_turn_gets_its_own_folder_and_empty_ones_are_removed(tmp_path, repo):
    seen: dict = {}
    run = _run(tmp_path, repo)
    for _ in range(2):
        asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True,
                                         adapter_factory=lambda e: _Fake(seen, write=False)))
    nodes = tmp_path / "run" / "nodes"
    assert not nodes.exists() or not any(nodes.iterdir()), "아무것도 안 쓴 턴의 빈 폴더가 남았다"


def test_no_run_folder_means_no_artifacts_dir(tmp_path):
    assert node_chat.chat_artifacts_dir(tmp_path / "missing", "a") is None
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("recorded", [None, "gone"])
def test_a_missing_node_cwd_runs_in_fresh_scratch_not_the_run_folder(tmp_path, repo, recorded):
    """기록 cwd 가 없거나 지워졌으면(스크래치 모드 노드는 러너가 run 끝에 지운다) 홈 밖 새 스크래치에서 돈다(V2-S-2).

    예전 폴백은 run 폴더였다 — 실제 설치에서는 `<home>/nabla/runs/…` 로 홈·Nabla 레포 안이라, 상속 노드가 레포
    조상의 CLAUDE.md·AGENTS.md 를 읽었다(불변식 7).
    """
    from backend import hostpath

    seen: dict = {}
    run = _run(tmp_path, repo)
    rec = run["node_executions"][0]
    if recorded is None:
        rec.pop("cwd")
    else:
        rec["cwd"] = str(tmp_path / "scratch-node-that-was-removed")
    out = asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True,
                                           adapter_factory=lambda e: _Fake(seen, write=False)))
    assert out["ok"]
    cwd = Path(seen["cwd"]).resolve()
    run_dir = (tmp_path / "run").resolve()
    assert cwd != run_dir and run_dir not in cwd.parents, "the node chat ran inside the run folder"
    assert Path(hostpath.scratch_root()).resolve() in cwd.parents
    assert not cwd.exists(), "the per-turn scratch is removed after the turn"


def test_missing_run_cannot_pick_a_directory_outside_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(node_chat.storage, "run_dir", lambda _: None)
    monkeypatch.setattr(node_chat.storage, "runs_dir", lambda: tmp_path)
    assert node_chat.run_dir_of({}, "legacy") == tmp_path / "run_legacy"
    with pytest.raises(node_chat.NodeChatError):
        node_chat.run_dir_of({}, "legacy/../../other")
