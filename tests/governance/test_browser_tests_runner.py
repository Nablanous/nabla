"""`scripts/browser_tests.py` 와 화면 시험의 준비(`frontend/tests/global-setup.js`) - 사람이 켜 둔 Nabla 를 만나지 않고, 고른 시험을 알맞은 서버에서 돌린다."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from _paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import browser_tests as runner  # noqa: E402

SETUP = REPO_ROOT / "frontend" / "tests" / "global-setup.js"


def test_it_never_picks_a_port_a_person_uses():
    from conftest import _RESIDENT_PORTS

    assert not _RESIDENT_PORTS & set(runner.PORTS), "the runner looks for ports where the app a person uses may listen"
    picked = runner.free_ports(6, free=lambda port: port % 2 == 0)
    assert len(set(picked)) == 6 and all(port in runner.PORTS and port % 2 == 0 for port in picked)
    with pytest.raises(runner.CannotRun, match="only 3 free ports"):
        runner.free_ports(4, free=lambda port: port < runner.PORTS.start + 3)


def test_two_runs_started_together_look_for_ports_far_apart(monkeypatch):
    def first(pid):
        monkeypatch.setattr(runner.os, "getpid", lambda: pid)
        return runner.free_ports(12, free=lambda port: True)

    assert not set(first(4100)) & set(first(4101))


def test_a_server_whose_port_another_run_took_first_is_not_up(tmp_path):
    """남의 서버가 그 주소에서 답해도, 우리가 띄운 것이 끝났으면 시작하지 못한 것이다."""
    server = object.__new__(runner.Server)
    alive, dead = SimpleNamespace(poll=lambda: None), SimpleNamespace(poll=lambda: 1)
    server.servers = {"api1.log": alive, "web1.log": alive}
    assert server.went_down() == []
    server.servers = {"api1.log": alive, "web1.log": dead}
    assert server.went_down() == ["web1.log"]


def test_the_servers_inherit_no_settings_keys_or_agents_of_this_shell():
    mine = {"NABLA_ROOT": "C:/data", "NABLA_DATABASE_URL": "postgres://", "Deepseek_Api_Key": "k", "CLAUDE_CONFIG_DIR": "x", "CLAUDECODE": "1", "CODEX_HOME": "x",
            "ANTHROPIC_BASE_URL": "x", "OPENAI_ORG_ID": "x"}
    assert runner.clean_environment({**mine, "PATH": "/bin", "LANG": "C"}) == {"PATH": "/bin", "LANG": "C"}


@pytest.fixture
def specs(tmp_path):
    """작은 시험 폴더 - 소스를 스스로 읽는 것, 도우미를 거쳐 읽는 것, 지은 앱이면 되는 것."""
    files = {
        "plain.spec.js": "import { open } from './frame.js'\n", "own.spec.js": "await page.evaluate(() => import('/src/api.js'))\n",
        "through.spec.js": "import { other, deep as d } from './frame.js'\n", "looks-capture.spec.js": "", "first-run.spec.js": "",
        "routed.spec.js": "await page.route('**/src/lib/x.js', h)\n", "speaks.spec.js": "// lives in frontend/src/lib\nimport { api } from '../src/api.js'\n",
        "frame.js": "export const open = (page) => page.goto('/')\nconst near = (page) => page.evaluate(\"import('/src/a.js')\")\n"
                    "export async function deep(page) {\n  return near(page)\n}\n",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_each_test_gets_the_server_it_needs(specs):
    helpers = runner.helpers_that_read_source(specs)
    assert helpers == {"near", "deep"}
    every = runner.chosen_specs([], specs)
    assert every == ["first-run.spec.js", "own.spec.js", "plain.spec.js", "routed.spec.js", "speaks.spec.js", "through.spec.js"]
    plan = runner.plan_of(every, 4, helpers, specs)
    built, source, first = ["tests/plain.spec.js", "tests/speaks.spec.js"], ["tests/own.spec.js", "tests/routed.spec.js", "tests/through.spec.js"], ["tests/first-run.spec.js"]
    assert plan == [*((runner.BUILT, [*built, f"--shard={n}/3"]) for n in (1, 2, 3)), (runner.SOURCE, source), (runner.FIRST_RUN, first)]
    assert runner.plan_of(["plain.spec.js:7"], 4, helpers, specs) == [(runner.BUILT, ["tests/plain.spec.js:7"])]
    assert runner.plan_of(["own.spec.js", "through.spec.js"], 2, helpers, specs) == [
        (runner.SOURCE, ["tests/own.spec.js", "tests/through.spec.js", f"--shard={n}/2"]) for n in (1, 2)]
    assert runner.plan_of(["first-run.spec.js"], 4, helpers, specs) == [(runner.FIRST_RUN, first)]


def test_a_test_is_named_by_its_file_with_or_without_a_folder(specs):
    asked = ["plain.spec.js", "frontend\\tests\\own.spec.js:12", "tests/looks-capture.spec.js"]
    assert runner.chosen_specs(asked, specs) == ["plain.spec.js", "own.spec.js:12", "looks-capture.spec.js"]
    for wrong in ("gone.spec.js", "frame.js", "plain.spec.js:name", "plain"):
        with pytest.raises(runner.CannotRun, match="no such browser test"):
            runner.chosen_specs([wrong], specs)


def test_the_words_after_two_dashes_go_to_playwright():
    options = runner.parse(["a.spec.js", "--servers", "2", "--env", "NABLA_SPEND_GATE=on", "--", "--repeat-each=3", "--trace", "on"])
    assert (options.specs, options.servers, options.playwright) == (["a.spec.js"], 2, ["--repeat-each=3", "--trace", "on"])
    assert options.env == [("NABLA_SPEND_GATE", "on")] and runner.parse([]).playwright == []


@pytest.mark.parametrize("statuses, code, words", [
    ([["expected", "flaky", "skipped"]], 0, "1 passed, 0 failed, 1 passed on a second try, 1 skipped"),
    ([["expected"], ["unexpected"]], 1, "FAILED a.spec.js:1 | group > case | it broke"),
    ([["expected"], None], 1, "no result from server 2"),
    ([[]], 1, "0 passed"),
])
def test_the_summary_says_what_failed_and_what_never_ran(tmp_path, capsys, statuses, code, words):
    servers = []
    for number, found in enumerate(statuses, 1):
        servers.append(SimpleNamespace(number=number, ended=[]))
        if found is not None:
            rows = [{"file": "a.spec.js", "line": n, "title": "case", "tests": [
                {"status": status, "results": [{"errors": [{"message": "it broke\nat line 3"}] if status == "unexpected" else []}]}]} for n, status in enumerate(found, 1)]
            (tmp_path / f"result{number}.json").write_text(json.dumps({"suites": [
                {"title": "a.spec.js", "file": "a.spec.js", "suites": [{"title": "group", "specs": rows}]}]}), encoding="utf-8")
    assert runner.report(tmp_path, servers, 3.0) == code
    assert words in capsys.readouterr().out and words in (tmp_path / "summary.txt").read_text("utf-8")


@pytest.mark.parametrize("errors, ended, words", [
    ([{"message": "Error: Could not authenticate the browser\nat setup"}], [], "server 2 stopped outside a test"),
    ([], ["web2.log"], "server 2 went down before its tests were over"),
])
def test_a_server_without_its_tests_is_not_a_pass(tmp_path, capsys, errors, ended, words):
    """준비에서 멈춘 것과 서버를 잃은 것은 시험이 하나도 실패하지 않아도 통과가 아니다(2027-01-02: 시험 파일 열셋이 돌지 않고 초록이었다)."""
    row = {"file": "a.spec.js", "line": 1, "title": "case", "tests": [{"status": "expected", "results": [{"errors": []}]}]}
    for number, told in ((1, {"suites": [{"title": "a.spec.js", "file": "a.spec.js", "specs": [row]}], "errors": []}), (2, {"suites": [], "errors": errors})):
        (tmp_path / f"result{number}.json").write_text(json.dumps(told), encoding="utf-8")
    assert runner.report(tmp_path, [SimpleNamespace(number=1, ended=[]), SimpleNamespace(number=2, ended=ended)], 3.0) == 1
    assert words in capsys.readouterr().out


def test_playwright_alone_stops_before_it_meets_a_running_nabla(tmp_path):
    """주소를 주지 않으면 기본값이 사람이 켜 둔 Nabla 다 - 요청을 보내기 전에 멈추고 실행기의 이름을 말한다."""
    text = SETUP.read_text(encoding="utf-8")
    body = text[text.index("export default async function globalSetup"):]
    assert body.index("browser_tests.py") < body.index("probe(")
    node = shutil.which("node")
    if not node:
        assert not os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"), "node is missing"
        pytest.skip("node is not on the PATH")
    # `@playwright/test` 를 깔지 않은 곳에서도 돌도록 그 import 만 뺀다. fetch 가 불리면 실패한다
    (tmp_path / "auth.js").write_text("export const AUTH_STATE = '', apiFetch = () => { throw new Error('sent a request') }, readToken = apiFetch, withApprovalAdmin = apiFetch\n", "utf-8")
    (tmp_path / "setup.mjs").write_text(re.sub(r"import \{ request \} from '@playwright/test'", "const request = null", text).replace("'./auth.js'", "'./auth.mjs'"), "utf-8")
    (tmp_path / "auth.js").rename(tmp_path / "auth.mjs")
    env = {key: value for key, value in os.environ.items() if not key.startswith("NABLA_")}
    for given in ({}, {"NABLA_BASE_URL": "http://127.0.0.1:8100"}):
        done = subprocess.run([node, "--input-type=module", "-e", "import setup from './setup.mjs'; await setup()"], cwd=tmp_path, env={**env, **given},
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert done.returncode and "python scripts/browser_tests.py" in done.stderr and "sent a request" not in done.stderr
