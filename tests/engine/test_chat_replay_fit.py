"""Chat 이 다시 실은 앞 대화(D535)가 Windows 명령줄을 넘기지 않는다 — `backend/chat_replay.py` 와 그것을 부르는 `cli_common.run_cli`, 범위를 나르는 러너.

PR #303 Codex 검토 P2: 앞 대화의 글자 상한(argv 16,000)으로는 명령줄 한도(`_winexec.CMDLINE_MAX`)를 지키지 못한다 — Windows 는 큰따옴표마다 역슬래시를 더하고
(`subprocess.list2cmdline`) 명령줄에는 시스템 프롬프트 · 역할 · 플래그도 든다. 큰따옴표 18,000개짜리 답 · 1,000자 시스템 프롬프트 · 질문 `next` 가 실제 Grok
argv 로 33,093 단위였다. 고친 뒤에는 띄우기 직전의 `run_cli` 가 명령줄 전체를 재고, 넘치면 앞 대화의 가운데만 줄여 한도에 맞춘다.

2차 검토 P2: 앞 대화를 표지 글로 찾으면 첫 질문에 붙여 넣은 글(머리 줄 · 꼬리를 품은 글)도 잘린다. 범위는 요청의 `question` 으로 서버가 재어 run 의
`replay_chars` 로 남기고(`chat_replay.history_chars`), 러너가 호출마다 그 글을 노드 사본에 싣는다(`REPLAY_KEY`). argv 어댑터는 새 세션을 여는 호출에서만
그 글을 `run_cli(replay=…)` 로 넘긴다 — 그 글이 없으면 아무것도 줄이지 않는다.

실 프로세스는 띄우지 않는다 — Windows 규칙을 켜고(`_winexec.WINDOWS`) 프로세스 만들기를 가로채 띄우려던 argv 만 받는다. 실행 파일 경로는 시험이 정한다(이 기계의
설치를 읽지 않는다).
"""
from __future__ import annotations

import asyncio
import subprocess

import pytest

from backend import _winexec, chat_permissions, chat_replay, hostpath
from backend.chat_replay import CUT, HEADER, QUESTION, REPLAY_KEY
from backend.executor.adapters import cli_common
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.mock import MockAdapter

EXE = "C:\\tools\\grok\\grok.exe"
SYSTEM = "S" * 1000
QUOTES = '"' * 15900          # 입력창이 짧은 상한(16,000)까지 실은, 큰따옴표만 든 앞 답 — 명령줄에서는 두 배다
TASK = "## 과제 (Task)\n### 원 질문(Query)\n"     # 러너가 질문 앞에 다는 과제 절 머리


class Spawned(Exception):
    def __init__(self, args):
        super().__init__("spawned")
        self.args_seen = list(args)


@pytest.fixture
def windows(monkeypatch):
    """Windows 명령줄 규칙을 켜고 프로세스 만들기를 가로챈다 — 띄우려 하면 `Spawned` 가 그 argv 를 들고 올라온다."""
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    monkeypatch.setattr(hostpath, "resolve_exe", lambda exe: exe)

    async def spawn(*args, **kwargs):
        raise Spawned(args)

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", spawn)


def _units(args):
    return len(subprocess.list2cmdline(args).encode("utf-16-le")) // 2


def _history(answer, first=("make a JSON of quotes", "Grok")):
    """입력창(`lib/chatReplay.js`)이 짓는 꼴의 앞 대화 — 머리 줄과 턴 둘."""
    ask, who = first
    return f"{HEADER}\n사용자: {ask}\n{who}: {answer}\n사용자: and again\n{who}: ok"


def _replayed(answer, question="next"):
    """앞 대화를 실은 질문 전문과 그 앞 대화."""
    history = _history(answer)
    return history + QUESTION + question, history


def _run(args, replay=None):
    async def go():
        try:
            res = await cli_common.run_cli(args, cwd=".", env={}, timeout=5, replay=replay)
        except Spawned as spawned:
            return spawned.args_seen, None
        return None, res
    return asyncio.run(go())


def _grok(prompt, tmp_path, **spec):
    adapter = GrokCLIAdapter({"id": "grok-cli", "command": EXE, "interface": "cli"})
    node = {"id": "agent", "harness_mode": "inherit", **spec}
    return asyncio.run(adapter.call(prompt, node, tmp_path, system_prompt=SYSTEM,
                                    **({"resume_token": "sess-1"} if node.get("memory") == "session" else {})))


def test_the_server_reads_the_replay_range_only_from_the_question_it_was_given():
    """범위는 입력창이 실은 사람의 질문이 꼬리 뒤에 그대로 있을 때만이다 — 질문을 안 싣거나 다르면 0 이다. 질문 속에 꼬리와 같은 글이 있어도 마지막 꼬리가
    아니라 실은 질문 그대로의 자리에서 가른다."""
    query, history = _replayed("hello", question="what next?")
    tricky = "keep this " + QUESTION + "literal"
    query2, history2 = _replayed("hello", question=tricky)
    assert chat_replay.history_chars(query, "what next?") == len(history)
    assert chat_replay.history_chars(query2, tricky) == len(history2)
    assert chat_replay.history_chars(query, None) == 0 and chat_replay.history_chars(query, "something else") == 0
    assert chat_replay.history_chars("what next?", "what next?") == 0                    # 앞 대화를 싣지 않은 턴
    assert chat_replay.history_chars(HEADER + "\n" + QUESTION + "q", "q") == 0           # 머리 줄뿐인 앞 대화


def test_the_reviewers_grok_turn_now_fits_the_command_line(windows, tmp_path):
    """검토가 잰 꼴 그대로 — 실제 Grok 어댑터가 짓는 argv(시스템 프롬프트를 프리앰블로 붙인 `-p`)가 띄우는 자리에서 한도 안이다. 앞 대화의 턴들의 가운데만
    줄었다: 시스템 프롬프트 · 앞 대화의 머리 줄과 처음 질문 · 현재 질문은 그대로이고, 줄인 자리를 한 줄로 알린다. 남긴 몫은 가장 크다(한 글자 더 남기면 넘친다)."""
    prompt, history = _replayed(QUOTES)
    assert _units([EXE, "--output-format", "json", "-p", SYSTEM + "\n\n" + prompt]) > _winexec.CMDLINE_MAX
    with pytest.raises(Spawned) as spawned:
        _grok(prompt, tmp_path, **{REPLAY_KEY: history})
    args = spawned.value.args_seen
    sent = args[args.index("-p") + 1]
    assert _winexec.command_line_problem(args) is None and _winexec.CMDLINE_MAX - 2 <= _units(args) <= _winexec.CMDLINE_MAX
    assert sent.startswith(SYSTEM + "\n\n" + HEADER + "\n사용자: make a JSON of quotes\nGrok: ")
    assert sent.endswith(QUESTION + "next") and CUT in sent
    assert 0 < sent.count('"') < len(QUOTES)


def test_a_first_question_with_pasted_marks_is_never_cut(windows, tmp_path):
    """PR #303 Codex 2차 검토 — 새 대화의 첫 질문으로 머리 줄 · 큰따옴표 17,000개 · 꼬리를 품은 글을 보냈더니(앞 대화가 없다) 표지 글로 앞 대화를 찾아 그 글을
    잘랐다. 범위가 없는 호출은 줄이지 않고 종전처럼 무엇이 몇 자인지 말하고 실패한다 — 과제 절 머리가 붙은 꼴(러너가 짓는 프롬프트)도 같다."""
    pasted = f"{HEADER}\n" + '"' * 17000 + QUESTION + "explain what this prompt does"
    res = _grok(pasted, tmp_path)
    assert not res.ok and "Command line too long for Windows" in (res.error or "")
    args, res = _run([EXE, "-p", SYSTEM + "\n\n" + TASK + pasted])
    assert args is None and res.stderr.startswith("Command line too long for Windows")


def test_a_resumed_grok_turn_never_cuts_what_the_user_pasted(windows, tmp_path):
    """잇는 턴에는 입력창이 앞 대화를 싣지 않는다 — 그 호출은 범위가 사본에 있어도 넘기지 않는다(1차 독립 검토 P3 — 붙여 넣은 큰따옴표 1,250개가 말없이
    잘렸다). 명령줄이 넘치면 종전처럼 실패한다."""
    pasted, history = _replayed('"' * 17000, question="why did this fail?")
    # 로스터 grok 이 잇는 길 — 프로브가 잰 재개 인자(`engine.resume`)를 세션 층이 `_engine` 으로 넘긴다
    res = _grok(pasted, tmp_path, memory="session", _engine={"resume": {"args": ["--resume", "{session}", "-p", "{prompt}"]}},
                **{REPLAY_KEY: history})
    assert not res.ok and "Command line too long for Windows" in (res.error or "")


def test_the_cut_needs_the_exact_replay_the_runner_passed(windows):
    """`run_cli` 는 넘겨받은 글을 인자에서 그대로 찾을 때만 줄인다 — 범위가 없거나(프로브 · 가져오기 · stdin 어댑터) 그 글이 인자에 없으면 종전처럼 실패한다."""
    prompt, history = _replayed(QUOTES)
    args = [EXE, "-p", SYSTEM + "\n\n" + prompt]
    for replay in (None, history.replace("and again", "and once more")):
        seen, res = _run(args, replay=replay)
        assert seen is None and res.returncode == 1 and res.stderr.startswith("Command line too long for Windows")


class Capture(MockAdapter):
    """노드 사본을 받아 적는 mock — 러너가 호출마다 싣는 비공개 칸을 본다."""
    seen: list[dict] = []

    async def call(self, prompt, node_spec, workspace_dir, **kwargs):
        Capture.seen.append(dict(node_spec))
        return await super().call(prompt, node_spec, workspace_dir, **kwargs)


def _chat_run(tmp_path, query, replay_chars, role="Answer or carry out the request."):
    from backend.executor.team_runner import TeamRunner

    from _models import load_models
    from _paths import REPO_ROOT
    from _teams import solo

    struct = solo(sid="chat-replay-fit")
    struct["graph"]["nodes"][0]["role_prompt"] = role
    Capture.seen = []
    runner = TeamRunner(struct, query, registry_dir=REPO_ROOT / "registry", runs_root=tmp_path,
                         adapter_factory=Capture, models=load_models(REPO_ROOT / "registry"), mode="chat", timeout_grace=0.0)
    runner.replay_chars = replay_chars          # 서버가 러너를 만든 뒤 싣는다(`RunManager.start` → `RunBundle.replay_chars`)
    return asyncio.run(runner.run())


def test_the_runner_hands_each_call_the_replay_and_records_its_range(tmp_path):
    """러너는 run 의 `replay_chars` 로 질문 앞머리를 잘라 호출마다 노드 사본에 싣고(`REPLAY_KEY` — 구조 · 기록에는 남지 않는다) run.json 에 그 수를 남긴다.
    재개 · 복구가 같은 칸을 잇는다(`chat_permissions.carried`). 수가 질문과 어긋나면(앞 대화의 꼴이 아니다) 싣지도 남기지도 않는다."""
    query, history = _replayed("the first answer", question="and now?")
    run = _chat_run(tmp_path, query, len(history))
    assert [spec.get(REPLAY_KEY) for spec in Capture.seen] == [history]
    assert run["replay_chars"] == len(history) and REPLAY_KEY not in run["structure"]["graph"]["nodes"][0]
    assert chat_permissions.carried(run)["replay_chars"] == len(history)
    off = _chat_run(tmp_path, query, len(history) - 3)
    assert all(REPLAY_KEY not in spec for spec in Capture.seen) and "replay_chars" not in off
    assert "replay_chars" not in chat_permissions.carried({**off, "replay_chars": True})


def test_the_replay_in_a_prompt_the_runner_composed_is_cut_and_the_role_kept(windows, tmp_path):
    """러너가 실제로 짓는 프롬프트(mock 어댑터로 한 번 돈 chat run 의 `prompt_composed`)에 앞 대화가 그대로 든다 — 그 글을 범위로 넘기면 줄이는 것은 그 안의
    턴들뿐이다. 역할에 머리 줄과 꼬리와 같은 글이 있어도 그대로 간다."""
    role = f"Mind the format below.\n{HEADER}\nrole text that only looks like a replay{QUESTION}not a question"
    query, history = _replayed(QUOTES)
    run = _chat_run(tmp_path, query, len(history), role=role)
    prompt = run["node_executions"][0]["prompt_composed"]
    assert history in prompt
    args, res = _run([EXE, "-p", SYSTEM + "\n\n" + prompt], replay=history)
    assert res is None and _winexec.command_line_problem(args) is None and CUT in args[-1]
    assert role in args[-1] and args[-1].endswith(prompt[prompt.index(history) + len(history):])


def test_a_command_line_that_fits_is_sent_as_it_is(windows):
    prompt, history = _replayed('"' * 100)
    args, res = _run([EXE, "-p", SYSTEM + "\n\n" + prompt], replay=history)
    assert res is None and args == [EXE, "-p", SYSTEM + "\n\n" + prompt]


def test_a_long_prompt_without_a_replay_still_fails_and_says_why(windows):
    """앞 대화가 아닌 긴 프롬프트(팀의 인계 · 붙여 넣은 질문)는 줄일 수 있는 몫이 없다 — 종전처럼 띄우지 않고 무엇이 몇 자인지 말한다."""
    args, res = _run([EXE, "-p", "x" * 33000])
    assert args is None and res.returncode == 1 and res.stderr.startswith("Command line too long for Windows")


def test_a_preamble_that_overflows_alone_is_not_hidden_by_cutting_the_replay(windows):
    """앞 대화를 다 줄여도 넘으면(시스템 프롬프트 · 역할이 이미 넘는다) 줄이지 않고 종전의 실패다 — 앞 대화를 잘라 낸 채 실패를 감추지 않는다."""
    prompt, history = _replayed("hello")
    args, res = _run([EXE, "-p", "S" * 33000 + "\n\n" + prompt], replay=history)
    assert args is None and res.returncode == 1 and "Command line too long" in res.stderr


def test_the_cut_keeps_the_start_and_the_end_of_the_history(windows):
    """가운데를 줄인다 — 앞 대화의 처음(처음 요구)과 끝(가장 최근 턴)이 남는다. 이모지는 UTF-16 두 단위로 잰다."""
    history = f"{HEADER}\n사용자: the first request\nA: " + "😀" * 9000 + '"' * 9000 + "\n사용자: the latest question\nA: the latest answer"
    prompt = history + QUESTION + "now"
    assert len(prompt) < _winexec.CMDLINE_MAX < _units([EXE, "-p", prompt])    # 글자 수로는 들고 명령줄로는 넘친다
    args, res = _run([EXE, "-p", prompt], replay=history)
    assert res is None and _winexec.command_line_problem(args) is None
    sent = args[-1]
    kept = sent[len(HEADER) + 1:sent.index(QUESTION)]
    assert kept.startswith("사용자: the first request\nA: 😀") and kept.endswith("\n사용자: the latest question\nA: the latest answer")
    assert CUT in kept and sent.endswith(QUESTION + "now")


def test_without_windows_rules_nothing_is_measured_or_cut(monkeypatch):
    """POSIX 에는 이 한도가 없다(`command_line_problem` 이 None) — 줄이지 않고 그대로 띄운다."""
    monkeypatch.setattr(_winexec, "WINDOWS", False)
    monkeypatch.setattr(hostpath, "resolve_exe", lambda exe: exe)

    async def spawn(*args, **kwargs):
        raise Spawned(args)

    monkeypatch.setattr(cli_common.asyncio, "create_subprocess_exec", spawn)
    prompt, history = _replayed(QUOTES)
    args, res = _run([EXE, "-p", SYSTEM + "\n\n" + prompt], replay=history)
    assert res is None and args[-1] == SYSTEM + "\n\n" + prompt
