"""터미널에서 제자리로 도는 실행의 비용 문 (D320 HARD RULE · D842, 모두 밀폐).

`nabla run` 을 실제로 부른다(`cli.main`). 종량 모델은 합성 단가의 `paid-test-api` 이고 전송은 `httpx.MockTransport` 라 몇 번 보냈는지를 센다(`Wire.sent`). 순서는 서버의 시작과 같다:
승인 없음 -> `✗` 한 줄 · 종료 2 · 전송 0 · run 0 -> 사람이 누름 -> 같은 명령이 한 번 돈다 -> 정산.
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest

pytestmark = pytest.mark.spend_gate

from backend import availability, cli, storage
from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import spend_terminal
from backend.executor.adapters.mock import MockAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from _spend_helpers import PAID_ID, PAID_MODEL, Wire, chat_ok, evidence_row, install, local_entry, paid_entry
from _surface_helpers import isolate_storage

ENTRY = paid_entry(max_tokens=300)
NO_CAP = paid_entry("no-cap-api", model="no-cap-model")                    # 단가는 있고 출력 상한의 증거가 없다
LOCAL = local_entry("local-test-api", model="local-model")
WAIT = "✗ This run uses a paid API. Approve the cost in Inbox > Cost approvals, then start it again"
# `tests/surface/test_cli_contract.py` 와 같은 rocket-designer 의 정규식(불변식 6)
NODE_END = re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)")


@pytest.fixture
def world(tmp_path, monkeypatch):
    isolate_storage(tmp_path, monkeypatch, set_root=True)
    install(tmp_path, entries=[ENTRY, NO_CAP, LOCAL], evidence=[evidence_row(ENTRY)])
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    wire = Wire(chat_ok("done", prompt=20, completion=10))

    def factory(entry):
        return OpenAICompatAdapter(entry, transport=wire.transport) if entry.get("id") in (PAID_ID, "no-cap-api") else MockAdapter(entry)

    real = cli._factory
    monkeypatch.setattr(cli, "_factory", lambda mock: real(mock) if mock else factory)
    monkeypatch.setattr(availability, "run_preflight", lambda struct, models: ([], []))                 # 로컬 모델 서버가 켜져 있는지는 여기서 재지 않는다
    return type("World", (), {"root": tmp_path, "wire": wire})()


def team(world, model=PAID_ID, name="solo", **node):
    path = world.root / f"{name}.json"
    path.write_text(json.dumps({"meta": {"id": name, "name": name, "status": "draft"},
                                "graph": {"nodes": [{"id": "solver", "model": {"id": model}, "role_prompt": "do", **node}], "edges": [], "final_output": "solver"},
                                "policy": {"workspace": "optional"}}), encoding="utf-8")
    return str(path)


def nabla(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err.splitlines()


def refusals(lines):
    return [line for line in lines if line.startswith("✗")]


def runs_on_disk(world):
    return sorted(p.name for p in (world.root / "runs").glob("*/run_*")) if (world.root / "runs").exists() else []


def pressed(usd=1.0):
    [waiting] = gate.list_approvals(states=("pending",))
    return gate.approve_simple(waiting["approval_id"], approved_milli=int(usd * 1000), session="a-browser-session")


def test_a_paid_run_waits_for_a_person_and_then_the_same_command_runs_once(world, capsys):
    path = team(world)
    code, out, err = nabla(capsys, "run", path, "q", "--json")
    assert (code, out, refusals(err)) == (2, "", [WAIT]) and not any(NODE_END.match(line) for line in err)
    assert world.wire.sent == 0 and runs_on_disk(world) == []
    assert nabla(capsys, "run", path, "q", "--json")[0] == 2 and len(gate.list_approvals()) == 1          # 다시 쳐도 같은 카드다

    aid = pressed()["approval_id"]
    code, out, err = nabla(capsys, "run", path, "q", "--json")
    run = json.loads(out)
    assert code == 0 and run["status"] == "completed" and world.wire.sent == 1
    assert world.wire.requests[0]["max_tokens"] == 300 and world.wire.requests[0]["model"] == PAID_MODEL    # 상한이 요청에 실려 갔다
    settled, today = gate.read_approval(aid), ledger.today_summary()
    assert settled["run_id"] == run["run_id"] and settled["state"] == "settled"
    assert today["reserved_usd_milli"] == 0 and today["spent_usd_milli"] == ledger.milli_ceil((20 * 1.0 + 10 * 4.0) / 1e6)

    assert nabla(capsys, "run", path, "q", "--json")[0] == 2 and world.wire.sent == 1                       # 승인 하나는 run 하나다
    assert [doc["state"] for doc in gate.list_approvals(states=("pending",))] == ["pending"]


def test_an_approval_for_one_team_does_not_start_another(world, capsys):
    assert nabla(capsys, "run", team(world), "q")[0] == 2
    pressed()
    code, _, err = nabla(capsys, "run", team(world, name="other"), "q")
    assert code == 2 and refusals(err) == [WAIT] and world.wire.sent == 0


def test_a_model_nabla_cannot_cap_is_refused_by_name_and_leaves_no_approval(world, capsys):
    code, out, err = nabla(capsys, "run", team(world, "no-cap-api"), "q")
    [line] = refusals(err)
    assert code == 2 and out == "" and world.wire.sent == 0 and gate.list_approvals() == []
    assert line.startswith("✗ Nabla cannot cap what no-cap-api would spend. ") and line.endswith("(no-cap-api · no-cap-model)")


def test_a_run_that_costs_nothing_starts_as_before(world, capsys):
    code, out, _ = nabla(capsys, "run", team(world, "local-test-api"), "q", "--json")
    assert code == 0 and json.loads(out)["status"] == "completed" and gate.list_approvals() == []


def test_a_mock_run_asks_for_nothing(world, capsys):
    code, out, _ = nabla(capsys, "run", team(world), "q", "--mock", "--json")
    assert code == 0 and json.loads(out)["status"] == "completed" and world.wire.sent == 0 and gate.list_approvals() == []


def test_the_question_comes_before_the_work_folder_is_touched(world, capsys):
    folder = world.root / "repo"
    folder.mkdir()
    for argv in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "--allow-empty", "-m", "first"]):
        subprocess.run(["git", *argv], cwd=folder, check=True, timeout=30)
    code, _, err = nabla(capsys, "run", team(world), "q", "--workspace", str(folder))
    branches = subprocess.run(["git", "branch", "--list", "nabla/*"], cwd=folder, capture_output=True, text=True, check=True, timeout=30).stdout
    assert code == 2 and refusals(err) == [WAIT] and branches == ""


def test_a_fallback_that_costs_money_is_not_used_without_an_approval(world, capsys, monkeypatch):
    """시작은 공짜 모델이라 열리지만, 그것이 실패해 갈아탈 후보가 종량이면 러너가 보내지 않는다."""
    from backend.executor.adapters.base import AdapterResult

    async def down(self, *args, **kwargs):
        return AdapterResult(text="", duration=0.0, ok=False, error="connection refused")

    monkeypatch.setattr(MockAdapter, "call", down)
    code, _, _ = nabla(capsys, "run", team(world, "local-test-api", fallback_models=[{"id": PAID_ID}]), "q")
    assert code == 1 and world.wire.sent == 0


def test_a_resumed_run_needs_its_own_approval(world, capsys, monkeypatch):
    path = team(world)
    assert nabla(capsys, "run", path, "q")[0] == 2
    pressed()
    _, out, _ = nabla(capsys, "run", path, "q", "--json")
    run_id = json.loads(out)["run_id"]
    storage.update_run(run_id, {"status": "stopped", "node_executions": []})
    code, out, err = nabla(capsys, "resume", run_id)
    assert (code, out, refusals(err)) == (2, "", [WAIT]) and world.wire.sent == 1


def test_an_unreadable_ledger_stops_the_start(world, capsys, monkeypatch):
    def broken(**kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(spend_terminal, "COST_DOOR", broken)
    code, out, err = nabla(capsys, "run", team(world), "q")
    assert (code, out) == (2, "") and refusals(err) == ["✗ Could not check what this run may spend (OSError: disk full)"] and runs_on_disk(world) == []


def test_a_run_that_breaks_gives_the_rest_of_its_approval_back(world, capsys, monkeypatch):
    from backend.executor.team_runner import TeamRunner

    async def broken(self):
        raise RuntimeError("boom")

    path = team(world)
    assert nabla(capsys, "run", path, "q")[0] == 2
    aid = pressed()["approval_id"]
    monkeypatch.setattr(TeamRunner, "run", broken)
    with pytest.raises(RuntimeError, match="boom"):
        cli.main(["run", path, "q"])
    assert gate.read_approval(aid)["state"] == "settled" and ledger.today_summary()["reserved_usd_milli"] == 0
