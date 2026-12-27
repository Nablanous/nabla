"""격리 폴더를 호출마다 새로 만들지 않는다(D853) — 같은 일꾼 · 같은 역할의 호출은 폴더 하나를 나눠 쓴다. 나눠 쓰므로 옆에서 켜지는 CLI 에게 빈 자리나 반쯤 쓴 파일이 보이면 안 되고,
한 폴더의 두 호출이 서로의 말을 듣거나 서로의 토큰을 제 것으로 세면 안 된다(토큰은 `test_answer_source_share.py`).

실 서브프로세스는 띄우지 않는다 — 각 어댑터의 `run_cli` 를 갈아끼워 argv · env 만 본다.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path

import pytest

from backend.accounts import store as accounts
from backend.executor.adapters import claude_cli, codex_cli, isolation, kimi_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.isolation import home_name

ENTRIES = {"claude": (claude_cli, claude_cli.ClaudeCLIAdapter, "isolated_claude_config", json.dumps({"result": "x", "usage": {}})),
           "codex": (codex_cli, codex_cli.CodexCLIAdapter, "isolated_codex_home", ""),
           "kimi": (kimi_cli, kimi_cli.KimiCLIAdapter, "isolated_kimi_code_home",
                    json.dumps({"role": "assistant", "content": [{"type": "text", "text": "x"}]}))}


@pytest.fixture(autouse=True)
def _own_folders(monkeypatch, tmp_path, sealed_home):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))


def _call(monkeypatch, vendor, ws, spec, role="Write short answers."):
    """어댑터 하나를 부르고 CLI 가 받을 argv · env 와 그 폴더(격리일 때)를 돌려준다."""
    module, adapter, maker, stdout = ENTRIES[vendor]
    got: dict = {}

    async def run(args, *, env, **_kw):
        got.update(args=list(args), env=dict(env))
        if "-o" in args:
            answer = Path(args[args.index("-o") + 1])
            answer.parent.mkdir(parents=True, exist_ok=True)
            answer.write_text("x", encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    real = getattr(isolation, maker)

    def make(*args, **kw):
        got["home"] = real(*args, **kw)
        return got["home"]

    monkeypatch.setattr(module, "run_cli", run)
    monkeypatch.setattr(module, maker, make)
    ws.mkdir(exist_ok=True)
    entry = {"id": vendor, "interface": "cli", "command": vendor}
    answer = asyncio.run(adapter(entry).call("P", spec, ws, artifacts_dir=ws / "art", context_md=role, permission="edits"))
    assert answer.ok, answer.error
    return got


# ── 폴더의 이름 ───────────────────────────────────────────────────────
@pytest.mark.parametrize("vendor", list(ENTRIES))
def test_a_workers_pieces_share_one_folder_and_other_roles_and_workers_do_not(monkeypatch, tmp_path, vendor):
    home = lambda piece, worker, role="R": _call(monkeypatch, vendor, tmp_path / "ws", {"id": piece, "_home": worker}, role)["home"]     # noqa: E731
    one = home("alpha#p1", "alpha")
    assert home("alpha#p2", "alpha") == one and home("alpha#p2.1", "alpha") == one
    assert len({one, home("beta#p3", "beta"), home("alpha#p4", "alpha", "Another role")}) == 3
    # 일꾼을 싣지 않은 호출은 종전대로 제 노드의 폴더다
    plain = _call(monkeypatch, vendor, tmp_path / "ws", {"id": "writer"})["home"]
    assert plain.name.endswith("-writer") and plain != one


def test_a_long_name_and_an_account_leave_the_role_in_the_folders_name(tmp_path):
    """폴더 이름은 40자에서 잘린다 — 역할의 지문이 잘려 나가면 역할이 다른 둘이 서로의 CLAUDE.md 를 바꾼다."""
    names = {isolation._safe_instance(accounts.isolated_instance({"id": home_name({"id": "p", "_home": "w" * 80}, role)}, folder))
             for role in ("one", "two") for folder in (None, tmp_path / "work", tmp_path / "home")}
    assert len(names) == 6 and all(len(name) <= 41 for name in names)
    assert home_name({"id": "n"}, "role") == "n" and home_name({}, "role") is None
    assert home_name({"id": "a", "_home": "w"}, None) == home_name({"id": "b", "_home": "w"}, "") != home_name({"id": "b", "_home": "w"}, "x")


# ── 켤 때마다 하던 일을 하지 않는다 ───────────────────────────────────
def test_an_isolated_codex_does_not_fetch_plugins_and_the_persons_own_one_is_left_alone(monkeypatch, tmp_path):
    ours, theirs = (_call(monkeypatch, "codex", tmp_path / "ws", {"id": "n", "harness_mode": mode})["args"] for mode in ("isolated", "inherit"))
    assert ("-c", "features.plugins=false") in list(zip(ours, ours[1:])) and "features.plugins=false" not in theirs


def test_an_isolated_claude_keeps_no_memory_of_its_own_and_makes_no_title(monkeypatch, tmp_path):
    for name in isolation.CLAUDE_ISOLATION_ENV:
        monkeypatch.delenv(name, raising=False)
    ours, theirs = (_call(monkeypatch, "claude", tmp_path / "ws", {"id": "n", "harness_mode": mode})["env"] for mode in ("isolated", "inherit"))
    assert {k: ours.get(k) for k in isolation.CLAUDE_ISOLATION_ENV} == {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1"}
    assert not set(isolation.CLAUDE_ISOLATION_ENV) & set(theirs)


@pytest.mark.parametrize("folder", ["subscription", "endpoint"])
def test_a_new_claude_folder_says_it_was_cleaned_and_an_old_mark_is_not_touched(tmp_path, folder):
    """표지가 없는 폴더에서 Claude Code 는 켤 때마다 옛 기록을 치우는 일을 한다. 있는 표지는 Claude Code 가 적은 때다."""
    (tmp_path / "real").mkdir()
    make = {"subscription": lambda: isolation.isolated_claude_config(tmp_path / "real", instance="w", context_md="R"),
            "endpoint": lambda: isolation.endpoint_claude_config(tmp_path / "base", instance="w", context_md="R")}[folder]
    mark = make() / ".last-cleanup"
    assert mark.read_text(encoding="utf-8").startswith("20")
    mark.write_text("2026-01-02T03:04:05.000Z", encoding="utf-8")
    assert make() == mark.parent and mark.read_text(encoding="utf-8") == "2026-01-02T03:04:05.000Z"


@pytest.mark.parametrize("folder", ["subscription", "endpoint"])
def test_workers_in_one_claude_folder_do_not_talk_to_each_other(tmp_path, folder):
    """한 설정 폴더로 도는 claude 둘은 서로를 보고(`ListAgents`) 말을 넣을 수 있다(`SendMessage`) — 옆 일꾼의 글이 이 일꾼의 요청에 들어왔다(실측). 받지 않게 한다."""
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "settings.json").write_text(json.dumps({"hooks": {"Stop": []}, "statusLine": {}}), encoding="utf-8")
    d = isolation.isolated_claude_config(tmp_path / "real", instance="w") if folder == "subscription" else isolation.endpoint_claude_config(tmp_path / "base")
    assert json.loads((d / "settings.json").read_text(encoding="utf-8")) == {"crossSessionInbound": "refuse", "permissions": {"deny": ["ListAgents"]}}


# ── 옆에서 읽는 중에 바꾼다 ───────────────────────────────────────────
class _Watcher:
    """바꾸는 동안 그 파일을 쉬지 않고 읽는다 — 없던 때와 온전하지 않던 때를 적는다."""

    def __init__(self, path: Path, whole: set[str]):
        self.path, self.whole, self.missing, self.torn, self.reads = path, whole, 0, 0, 0
        self._stop, self._thread = threading.Event(), threading.Thread(target=self._read)

    def _read(self):
        while not self._stop.is_set():
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                self.missing += 1
            except PermissionError:                     # Windows — 이름이 바뀌는 그 순간. 여는 쪽이 다시 하면 된다
                continue
            else:
                self.reads += 1
                self.torn += text not in self.whole

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self._stop.set()
        self._thread.join()


@pytest.mark.parametrize("links", [True, False], ids=["links", "no-link-privilege"])
@pytest.mark.parametrize("write_back", [True, False])
def test_a_shared_sign_in_is_never_missing_or_half_written(monkeypatch, tmp_path, links, write_back):
    if not links:
        def refuse(self, *_a, **_kw):
            raise OSError(1314, "A required privilege is not held by the client")
        monkeypatch.setattr(Path, "symlink_to", refuse)
    real, dst = tmp_path / "real.json", tmp_path / "worker" / "auth.json"
    texts = [json.dumps({"n": n, "pad": "x" * 60_000}) for n in range(24)]
    real.write_text(texts[0], encoding="utf-8")
    isolation._share_file(real, dst, write_back=write_back)
    with _Watcher(dst, set(texts)) as seen:
        for n, text in enumerate(texts[1:], 1):
            isolation.atomic_io.write_text(real, text)          # 사람의 CLI 가 로그인을 갱신한다
            os.utime(real, (1_700_000_000 + n, 1_700_000_000 + n))
            if not dst.is_symlink():
                os.utime(dst, (1_600_000_000, 1_600_000_000))
            isolation._share_file(real, dst, write_back=write_back)
            assert dst.read_text(encoding="utf-8") == text
    assert (seen.missing, seen.torn) == (0, 0) and seen.reads
    assert [p.name for p in dst.parent.iterdir()] == ["auth.json"]      # 임시 파일이 남지 않는다


def test_a_stale_link_is_pointed_back_and_a_file_the_person_removed_goes_away(tmp_path):
    real, dst = tmp_path / "real.json", tmp_path / "worker" / "auth.json"
    real.write_text("now", encoding="utf-8")
    dst.parent.mkdir()
    (tmp_path / "old.json").write_text("old", encoding="utf-8")
    try:
        dst.symlink_to(tmp_path / "old.json")
    except OSError:
        dst.write_text("old", encoding="utf-8")                 # 링크를 걸 수 없는 PC — 옛 사본으로 잰다
        os.utime(dst, (1, 1))
    isolation._share_file(real, dst)
    assert dst.read_text(encoding="utf-8") == "now" and (tmp_path / "old.json").read_text(encoding="utf-8") == "old"
    real.unlink()
    isolation._share_file(real, dst, write_back=False)
    assert not dst.exists()


def test_a_copy_that_may_not_be_written_back_follows_the_persons_file(tmp_path, monkeypatch):
    """되쓰지 않는 파일(Hermes 의 `.env`)은 사본이 새것이어도 사람의 것이 이긴다."""
    monkeypatch.setattr(Path, "symlink_to", lambda self, *_a, **_kw: (_ for _ in ()).throw(OSError(1314, "no privilege")))
    real, dst = tmp_path / ".env", tmp_path / "worker" / ".env"
    real.write_text("A=1", encoding="utf-8")
    dst.parent.mkdir()
    dst.write_text("A=changed", encoding="utf-8")
    os.utime(real, (1, 1))
    isolation._share_file(real, dst, write_back=False)
    assert dst.read_text(encoding="utf-8") == real.read_text(encoding="utf-8") == "A=1"


def test_the_same_role_is_not_written_again_and_no_role_removes_the_old_one(tmp_path):
    (tmp_path / "real").mkdir()
    make = lambda role: isolation.isolated_claude_config(tmp_path / "real", instance="w", context_md=role) / "CLAUDE.md"      # noqa: E731
    page = make("Role")
    os.utime(page, (1, 1))
    assert make("Role").stat().st_mtime == 1                    # 옆의 호출이 읽는 중일 수 있다 — 같으면 건드리지 않는다
    assert make("Another").read_text(encoding="utf-8") == "Another"
    assert not make(None).exists()
