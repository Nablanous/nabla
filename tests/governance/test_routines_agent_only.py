"""Routines 는 Nabla 에 등록된 에이전트와 에이전트 팀의 정의만 보여 준다.
Hermes 원본 cron 은 Routines 에 서지 않는다 - Hermes Import 로 가져와 Nabla 가 돌리는 Routine 만 선다(D745)."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"


def test_routines_uses_nabla_definitions_instead_of_os_or_hermes_inventory():
    tab = (SRC / "tabs" / "Automations.jsx").read_text(encoding="utf-8")
    store = (SRC / "lib" / "liveData.js").read_text(encoding="utf-8")
    rows = (SRC / "components" / "automations" / "RoutineList.jsx").read_text(encoding="utf-8")
    assert "const rows = agentRoutineRows(data.definitions)" in tab
    assert "Promise.allSettled([api.routines(), api.hermesRoutines()])" in store
    for source in ("windows_task_scheduler", "startup", "wsl_", "automationInventory"):
        assert source not in tab
    # #910 이 세운 Hermes 원본 cron 줄(인벤토리 읽기 · 읽기 전용 줄 · 그 줄의 머리와 메뉴)이 돌아오지 않는다(D745)
    for needle in ("liveHermesRoutineRows", "hermesLive", "api.automations(", "source: 'hermes'"):
        assert needle not in tab, needle
        assert needle not in store, needle
    for needle in ("current.readOnly", "row.readOnly", "row?.readOnly", "On in Hermes", "Paused in Hermes", "Managed in Hermes"):
        assert needle not in tab, needle
        assert needle not in rows, needle


def test_agent_routine_rows_require_agent_ownership_and_a_supported_runner():
    agent = {"kind": "routine", "owner": {"agent_id": "codex"}, "runner": "agent"}
    team = {"kind": "routine", "owner": {"team_id": "nightly-review"}, "runner": "team"}
    imported = {"kind": "routine", "owner": {"agent_id": "hermes-agent"},
                "source": {"job_id": "job"}, "run": {"profile": "work"}}
    definitions = [
        {**agent, "id": "agent"},
        {**team, "id": "team-ok"},
        {**imported, "id": "imported"},
        {**agent, "id": "unowned", "owner": {}},
        {**agent, "id": "team", "owner": {"agent_id": "codex", "team_id": "team"}},
        {**team, "id": "team-mixed", "owner": {"agent_id": "codex", "team_id": "team"}},
        {**team, "id": "team-agent-owner", "owner": {"agent_id": "codex"}},
        {**agent, "id": "unknown-runner", "runner": "other"},
        {"id": "startup", "kind": "service", "source": "startup"},
        {"id": "windows", "kind": "routine", "source": "windows_task_scheduler", "owner": agent["owner"]},
        {"id": "wsl", "kind": "routine", "source": "wsl_crontab", "owner": agent["owner"]},
        # Hermes 원본 cron 인벤토리 꼴의 줄 - runner · 가져온 짝(`source.job_id` + `run`) 이 없으니 서지 않는다(D745)
        {"id": "hermes-live", "kind": "routine", "source": "hermes", "enabled": True,
         "owner": {"agent_id": "hermes-agent"}, "details": {"job_id": "job", "profile": "work"}},
    ]
    script = """
import { agentRoutineRows } from './frontend/src/lib/routinesCopy.js'
const rows = agentRoutineRows(JSON.parse(process.argv[1]))
console.log(JSON.stringify(rows.map(({ id, owner }) => [id, owner.kind, owner.id])))
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(definitions)], cwd=ROOT,
                            check=True, capture_output=True, text=True)
    assert json.loads(result.stdout) == [
        ["agent", "agent", "codex"],
        ["team-ok", "team", "nightly-review"],
        ["imported", "agent", "hermes-agent"],
    ]
