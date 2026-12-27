"""codex 의 최종 답 파일(`-o codex_last.txt`) — 옛 파일이 이번 답이 되지 않는다 (A-6, 2026-09-25 감사).

`codex exec resume` 는 `-o` 를 받지 않아 파일을 안 쓰는데, 판독은 파일 존재를 먼저 봤다. 그래서 같은
artifacts 폴더를 쓰는 노드 실행 안의 JSON 재요청(러너 `_call_with_policy`)·재시도가 **앞 턴의 답**을 다시
읽었다 — 재요청이 올바른 JSON 을 내도 결과는 늘 `parse_error` 였다. 노드 채팅은 artifacts 폴더 없이 불러
`codex_last.txt` 를 노드 cwd(워크스페이스 모드면 사용자 repo)에 남겼다. 실 codex 는 안 띄운다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.executor.adapters import codex_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.sessions import HeadlessSession

MANIFEST = {"engine": {"model_id": "codex",
                       "resume": {"args": ["exec", "resume", "{session}", "{prompt}"], "token_path": "thread_id"}}}
ENTRY = {"id": "codex", "command": "codex", "cli_model": "gpt-x", "supports_session": False}


def _jsonl(*texts: str) -> str:
    lines = [json.dumps({"type": "thread.started", "thread_id": "thr_1"})]
    lines += [json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": t}}) for t in texts]
    lines.append(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}))
    return "\n".join(lines)


@pytest.fixture(autouse=True)
def _hermetic_homes(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))


@pytest.fixture
def dirs(tmp_path):
    ws, art = tmp_path / "ws", tmp_path / "nodes" / "001_verifier"
    ws.mkdir()
    art.mkdir(parents=True)
    return ws, art


def _fake(monkeypatch, script):
    """script: 호출마다 (args) -> ProcResult. `-o` 가 있으면 첫 원소가 그 파일에 쓸 텍스트다."""
    calls: list[list[str]] = []

    async def _run(args, *, cwd, env, input_text=None, timeout=None, **_kw):
        calls.append(list(args))
        write, out = script[len(calls) - 1]
        if write is not None and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(write, encoding="utf-8")
        return ProcResult(0, out, "", 0.1)

    monkeypatch.setattr(codex_cli, "run_cli", _run)
    return calls


def test_resumed_call_reads_its_own_jsonl_not_the_previous_output_file(monkeypatch, dirs):
    ws, art = dirs
    calls = _fake(monkeypatch, [
        ("Here is my verdict: pass (not JSON)", _jsonl("Here is my verdict: pass (not JSON)")),
        (None, _jsonl('{"verdict": "pass"}')),
    ])
    sess = HeadlessSession(codex_cli.CodexCLIAdapter(ENTRY), manifest=MANIFEST)
    node = {"id": "verifier", "model": {"id": "codex"}, "output_contract": "structured_json"}
    r1 = asyncio.run(sess.send("judge", node, ws, artifacts_dir=art, use_session=True))
    # 러너의 JSON 재요청과 같은 모양: 같은 세션·같은 artifacts 폴더
    r2 = asyncio.run(sess.send("judge\n\n[재요청] JSON 하나만", node, ws, artifacts_dir=art, use_session=True))
    assert "-o" in calls[0] and calls[1][1:4] == ["exec", "resume", "thr_1"] and "-o" not in calls[1]
    assert r1.text.startswith("Here is my verdict")
    assert r2.ok and r2.text == '{"verdict": "pass"}'


def test_a_fresh_call_does_not_inherit_a_stale_output_file(monkeypatch, dirs):
    """재시도가 새 대화로 가도(재개 불가) 앞 시도의 파일이 남아 있으면 그게 답이 됐다 — 호출 전에 지운다."""
    ws, art = dirs
    (art / "codex_last.txt").write_text("stale answer from the previous attempt", encoding="utf-8")
    _fake(monkeypatch, [(None, "")])                    # 이번 호출은 -o 를 못 쓰고 죽었다
    res = asyncio.run(codex_cli.CodexCLIAdapter(ENTRY).call("q", {"id": "n"}, ws, artifacts_dir=art))
    assert not res.ok and res.text == ""
    assert "stale" not in (res.error or "")


def test_without_an_artifacts_dir_nothing_is_left_in_the_workspace(monkeypatch, dirs):
    """노드 채팅은 artifacts 폴더 없이 부른다 — cwd(사용자 repo 일 수 있다)에 부산물을 남기지 않는다."""
    ws, _art = dirs
    calls = _fake(monkeypatch, [("ANSWER", _jsonl("ANSWER"))])
    res = asyncio.run(codex_cli.CodexCLIAdapter(ENTRY).call("q", {"id": "n"}, ws))
    assert res.ok and res.text == "ANSWER"
    out_path = Path(calls[0][calls[0].index("-o") + 1])
    assert ws not in out_path.parents
    assert not out_path.exists()                         # 읽은 뒤 지웠다
    assert list(ws.iterdir()) == []


def test_the_temporary_output_file_is_removed_even_on_timeout(monkeypatch, dirs):
    ws, _art = dirs
    seen = {}

    async def _run(args, **_kw):
        seen["o"] = Path(args[args.index("-o") + 1])
        seen["o"].write_text("partial", encoding="utf-8")
        return ProcResult(-1, "", "timeout", 1.0, timed_out=True)

    monkeypatch.setattr(codex_cli, "run_cli", _run)
    res = asyncio.run(codex_cli.CodexCLIAdapter(ENTRY).call("q", {"id": "n"}, ws, timeout=1))
    assert res.error == "timeout"
    assert not seen["o"].exists()


@pytest.mark.parametrize("resume", [None, "thr_1"])
def test_pictures_do_not_swallow_the_mark_that_says_read_stdin(monkeypatch, dirs, resume):
    """`codex exec -i <FILE>...` 는 뒤따르는 값을 모두 그림으로 읽는다 — 그림 바로 뒤에 `-` 가 오면 `-` 도 그림 파일이 된다(2026-12-25 실측, 0.179.0)."""
    ws, art = dirs
    for name in ("b.png", "a.JPG", "notes.txt"):
        (ws / name).write_bytes(b"x")
    calls = _fake(monkeypatch, [("ANSWER", _jsonl("ANSWER"))] * 2)
    node = {"id": "n", "memory": "session", "_engine_hints": MANIFEST["engine"]}
    adapter = codex_cli.CodexCLIAdapter({**ENTRY, "supports_session": True})
    asyncio.run(adapter.call("q", node, ws, artifacts_dir=art, resume_token=resume))
    args = calls[0]
    last = max(at for at, one in enumerate(args) if one == "-i")
    assert [Path(args[at + 1]).name for at, one in enumerate(args) if one == "-i"] == ["a.JPG", "b.png"]
    assert args[-1] == "-" and args[last + 2].startswith("--")          # 그림 다음은 다른 플래그다
    asyncio.run(adapter.call("q", node, ws, artifacts_dir=art, resume_token=resume, shared_workspace=True))
    assert "-i" not in calls[1]                                         # 사람의 저장소에 있는 그림은 붙이지 않는다
