"""비서의 목록이 한 벌인가(D772) - 서버의 `backend/assistants.py` 와 화면의 `lib/botServices.js` 가 같고, 그것을 그리는 표가 빠짐없이 싣는다.

비서를 하나 더할 때 고치는 목록은 그 둘뿐이다. 다른 곳은 이 둘에서 읽거나, 빠뜨리면 여기서 이름을 대고 떨어진다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _optional import needs
from _paths import REPO_ROOT
from backend import agent_trust, assistants, network_mail, reports, tasks

SRC = REPO_ROOT / "frontend" / "src"
READ = """
import { pathToFileURL } from 'node:url'
const out = {}
for (const [name, path, value] of JSON.parse(process.argv[2])) out[name] = (await import(pathToFileURL(path).href))[value]
process.stdout.write(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def screen(tmp_path_factory):
    """화면의 표들 - 순수 모듈이라 node 가 그대로 불러 읽는다."""
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다")
    script = tmp_path_factory.mktemp("lists") / "read.mjs"
    script.write_text(READ, encoding="utf-8")
    wanted = [("shared", "lib/botServices.js", "BOT_SERVICES"), ("hub", "features/agent-hub/personalServices.js", "CLOUD_SERVICES"),
              ("settings", "features/agent-hub/connect/connectModel.js", "BOTS"), ("quick", "components/mcp/mcpApps.js", "MCP_QUICK_APPS"),
              ("labels", "lib/personalAgent.js", "SERVICE_LABELS"), ("titles", "lib/personalAgent.js", "TITLES")]
    proc = subprocess.run([node, str(script), json.dumps([[name, str(SRC / path), value] for name, path, value in wanted])],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_screen_and_the_server_know_the_same_assistants(screen):
    want = {a.id: a.service for a in assistants.ASSISTANTS}
    assert {b["id"]: b["service"] for b in screen["shared"]} == want
    assert all(b["connection"] == b["id"] for b in screen["shared"])                     # 연결 id 는 서비스 id 다
    assert {b["id"] for b in screen["shared"] if b.get("pictures")} == assistants.WITH_PICTURES     # 제 사진을 보내는 봇의 앱(D873)
    assert [s["id"] for s in screen["hub"]] == list(assistants.IDS)                      # Agent Hub 의 차례가 서버의 차례다
    assert {b["id"] for b in screen["settings"]} == set(want)
    assert {s["id"]: s["name"] for s in screen["hub"]} == {a.id: a.name for a in assistants.ASSISTANTS} == {b["id"]: b["name"] for b in screen["settings"]}
    assert {i: screen["labels"][i] for i in want} == {a.id: a.name for a in assistants.ASSISTANTS}
    assert screen["titles"] == assistants.TITLES
    # 바로 잇는 창에도 길이 있다 - dot 은 ChatGPT 의 줄로 붙는다
    assert {a.service for a in assistants.ASSISTANTS} <= {app["id"] for app in screen["quick"]}


def test_every_server_side_list_comes_from_the_one_list():
    assert reports.FIXED_CLOUD_CONNECTIONS == assistants.IDS and agent_trust.OWNER_TENANTS == set(assistants.IDS)
    assert set(assistants.IDS) <= set(reports.SERVICES) and all(tasks.valid_connection_id(i) and tasks.valid_tenant(i) for i in assistants.IDS)
    assert network_mail.SERVICE_ALIASES is assistants.ALIASES
    # 한 이름이 두 비서를 가리키지 않는다
    names = [name for aliases in assistants.ALIASES.values() for name in aliases]
    assert len(names) == len(set(names)) and all(name == name.lower().strip() for name in names)
    # 다른 에이전트의 이름을 비서의 별명으로 쓰지 않는다 - `Gemini Spark` 는 Gemini 가 아니다
    assert not set(names) & {label.lower() for service, label in reports._SERVICE_LABELS.items() if service not in {*assistants.IDS, *assistants.ALIASES}}
    for a in assistants.ASSISTANTS:
        text = reports.setup_text({"id": a.id, "name": a.name, "service": a.id, "connection": a.id, "duties": []}, None)
        assert f"schedule in {a.name}," in text, a.id


@needs("backend.mcp")
def test_the_allow_page_offers_every_assistant_and_guesses_gemini():
    from backend import mcp_oauth_consent as consent

    offered = {p["service"]: p["label"] for p in consent.BOT_IDENTITY_PRESETS}
    assert {a.id: a.name for a in assistants.ASSISTANTS}.items() <= offered.items()
    assert consent._suggest_bot_identity("Google Gemini", "gemini.google.com") == ("Gemini", "gemini")
    assert consent._suggest_bot_identity("Nabla", "oauth-redirect.googleusercontent.com") == ("Gemini", "gemini")
    assert consent._suggest_bot_identity("Google Antigravity", "antigravity.google")[1] != "gemini"          # 다른 구글 앱이다
