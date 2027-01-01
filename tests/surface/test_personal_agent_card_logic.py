"""Agent Hub `Personal Agents` 구역의 순수 판정 - `frontend/src/lib/personalAgent.js` 와 `features/agent-hub/personalServices.js` 를 node 로 불러 표로 잰다.

서버의 개요(`reports.agent_overview`)가 주는 줄을 카드 · 상세가 그릴 값으로 바꾸는 규칙이다: 모양이 틀린 줄은 버린다(옛 서버가 개요 대신 문서 목록을 줘도 등록된 줄만 숨는다),
상세의 권한 상한 · 마지막 보고 문구, 이름 · 종류 폴백, 객체 프로토타입과 겹치는 서비스 이름(`constructor`)이 함수로 그려지지 않는 것, 서버의 서비스 선택지와 화면의 이름표가
어긋나지 않는 것. D634 부터 카드는 얼굴 · 이름 · 상태 등 하나다 - 등의 판정(`connectionState`)과 줄의 순서(클라우드 셋이 먼저)도 여기서 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from backend import reports
from _paths import REPO_ROOT
from _optional import needs, withheld

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "personalAgent.js"

# 함수면 부르고 상수면 값을 돌려준다 - `SERVICE_LABELS` 같은 표도 같은 길로 읽는다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  const value = mod[name]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=MODULE):
    runner = tmp_path / "personal-agent.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(module), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _row(**changes):
    return {"id": "grok-bot-ops", "name": "Grok Bot", "service": "grok-bot", "connection": "grok-bot", "status": "active",
            "max_permission": "plan", "last_report_at": None, **changes}


def _stamp(**ago):
    """지금보다 `ago` 만큼 전 - 노드가 몇 초 뒤에 읽어도 같은 단위가 나오게 30초 더 옛날로 잡는다."""
    return (datetime.now(timezone.utc) - timedelta(**ago) - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_rows_with_a_bad_shape_or_an_unknown_status_are_dropped(tmp_path):
    good = _row()
    out = _js(
        tmp_path,
        ("personalRows", [{"personal_agents": [good, _row(connection="b", status="revoked")]}]),
        ("personalRows", [{"personal_agents": [good, None, "x", 7, [], {}, _row(connection=""), _row(connection=5),
                                               _row(connection="c", status="paused"), _row(connection="d", status=None),
                                               _row(connection="e", status="constructor")]}]),
        ("personalRows", [{"personal_agents": [{"id": "grok-bot-ops", "name": "Grok Bot", "connection": "grok-bot", "duties": []}]}]),
        ("personalRows", [None]),
        ("personalRows", [[]]),
        ("personalRows", [{"personal_agents": "nope"}]),
        ("personalRows", [{}]),
    )
    assert [r["connection"] for r in out[0]] == ["grok-bot", "b"]
    assert [r["connection"] for r in out[1]] == ["grok-bot"]        # 모르는 상태 · 연결 id 없음 · 객체가 아닌 줄은 모두 버려진다
    assert out[2] == [] and out[3] == [] and out[4] == [] and out[5] == [] and out[6] == []          # 옛 서버의 문서 목록 · 이상한 응답 -> 구역이 숨는다


def test_rows_carry_whether_they_are_registered_and_what_runs_them(tmp_path):
    """D634 - 개요의 `registered` · `runtime_agent`. 칸이 없는 옛 줄은 등록된 것으로 읽고, 런타임은 글일 때만이다."""
    out = _js(
        tmp_path,
        ("personalCard", [_row(registered=True, runtime_agent="hermes")]),
        ("personalCard", [_row(registered=False, runtime_agent=None)]),
        ("personalCard", [_row()]),
        ("personalCard", [_row(runtime_agent=7)]),
    )
    assert [(c["registered"], c["runtimeAgent"]) for c in out] == [(True, "hermes"), (False, None), (True, None), (True, None)]
    assert all("status" not in c for c in out)                         # 상태 글은 카드에 없다 - 등은 personalServices.connectionState 가 정한다


def test_cap_chip_and_last_report_text(tmp_path):
    out = _js(
        tmp_path,
        ("personalCard", [_row(max_permission="plan")]),
        ("personalCard", [_row(max_permission="edits", last_report_at=_stamp(hours=3))]),
        ("personalCard", [_row(max_permission=None, last_report_at=_stamp(minutes=12))]),
        ("personalCard", [_row(max_permission="full", last_report_at=_stamp(days=2))]),
        ("personalCard", [_row(last_report_at="not a time")]),
    )
    # 표지의 글은 사람 말이다(S28) - 풀이(툴팁)는 서버 어휘 그대로 남는다. 상세의 `Permission` · `Last report` 줄이 쓴다(카드에는 없다, D634)
    assert out[0]["cap"]["text"] == "Read-only" and "can only read" in out[0]["cap"]["title"]
    assert out[1]["cap"]["text"] == "Can edit files" and "change files" in out[1]["cap"]["title"]
    assert "cap: plan" in out[0]["cap"]["title"] and "cap: edits" in out[1]["cap"]["title"]
    assert out[2]["cap"] is None and out[3]["cap"] is None            # 모르는 값(`full` 은 어떤 연결도 못 받는다)은 표지를 만들지 않는다
    assert out[0]["last"]["text"] == "No reports yet"
    assert out[1]["last"]["text"] == "3h ago" and out[1]["last"]["title"].startswith("Last report received ")    # 줄 이름이 `Last report` 다
    assert out[2]["last"]["text"] == "12m ago"
    assert out[3]["last"]["text"] == "2d ago"
    assert out[4]["last"]["text"] == "No reports yet"                 # 읽을 수 없는 시각은 지어내지 않는다


def test_name_kind_and_face_fall_back_without_inventing(tmp_path):
    out = _js(
        tmp_path,
        ("personalCard", [_row(name="  Jason  ", service="hermes", connection="hermes-jason")]),
        ("personalCard", [_row(name="", service="chatgpt", connection="chat-one")]),
        ("personalCard", [_row(name=None, service="some-new-thing", connection="new-one")]),
        ("personalCard", [_row(service="constructor")]),
        ("personalCard", [_row(service="__proto__")]),
        ("personalCard", [_row(service=None)]),
        *[("personalCard", [_row(service=s)]) for s in ("claude-scheduled", "spark", "dot", "grok-bot", "other")],
    )
    jason, chat, new, ctor, proto, none = out[:6]
    assert (jason["name"], jason["kind"], jason["face"], jason["key"]) == ("Jason", "Hermes", "hermes", "hermes-jason")
    assert (chat["name"], chat["kind"], chat["face"], chat["key"]) == ("Personal agent", "ChatGPT", None, "chat-one")   # 이름이 비면 `Personal agent` - 연결 id 는 이름이 아니다
    assert (new["name"], new["kind"], new["key"]) == ("Personal agent", "Some New Thing", "new-one")                   # 모르는 서비스는 id 를 읽기 좋게
    for odd in (ctor, proto):
        assert isinstance(odd["kind"], str) and odd["face"] is None                                 # 상속 속성이 함수로 그려지지 않는다
    assert ctor["kind"] == "Constructor" and none["kind"] == "Other service"
    assert [c["face"] for c in out[6:]] == ["claude", "gemini", None, None, None]                  # 벤더 마크가 분명한 서비스만 얼굴이 있다


def test_a_blank_or_missing_name_never_shows_the_connection_id(tmp_path):
    out = _js(
        tmp_path,
        ("personalCard", [_row(name="   ", connection="conn-blank")]),
        ("personalCard", [_row(name=None, connection="conn-none")]),
        ("personalCard", [_row(name=7, connection="conn-number")]),
        ("personalCard", [_row(name=" Ops bot ", connection="conn-ops")]),
        ("FALLBACK_NAME", []),
        # 서버(`reports.agent_overview`)는 에이전트 문서가 없는 연결의 이름을 연결 id 로 채워 보낸다 - 그 글은 이름이 아니다
        ("personalCard", [_row(name="conn-filled", connection="conn-filled")]),
        ("personalCard", [_row(name="  conn-padded ", connection="conn-padded")]),
        ("personalCard", [_row(name="Grok Bot", connection="grok-bot")]),
    )
    assert [c["name"] for c in out[:3]] == ["Personal agent"] * 3
    assert [c["key"] for c in out[:3]] == ["conn-blank", "conn-none", "conn-number"]          # 카드의 key 는 연결 id 그대로
    assert out[3]["name"] == "Ops bot" and out[4] == "Personal agent"
    assert [c["name"] for c in out[5:7]] == ["Personal agent"] * 2                              # 이름 자리에 든 연결 id 도 그리지 않는다
    assert [c["key"] for c in out[5:7]] == ["conn-filled", "conn-padded"]
    assert out[7]["name"] == "Grok Bot"                                                         # 연결 id 와 다른 진짜 이름은 그대로


def test_every_service_the_server_accepts_has_a_label(tmp_path):
    [labels] = _js(tmp_path, ("SERVICE_LABELS", []))
    assert set(reports.SERVICES) <= set(labels), sorted(set(reports.SERVICES) - set(labels))
    assert all(isinstance(text, str) and text for text in labels.values())
    [face] = _js(tmp_path, ("SERVICE_FACE", []))
    assert set(face) <= set(labels)                                  # 얼굴이 있는 서비스는 이름표도 있다


# ── 클라우드 개인 에이전트의 연결 모델(`features/agent-hub/personalServices.js`) ────────────────────────
# 고정 비서(`CLOUD_IDS`)를 늘 세우고(등록과 상관없이, 등록된 줄보다 먼저), 연결 문서 · 열쇠 상태(원문 · 해시 없음) · 등록에서 등을 읽는다.
# 서버 쪽 규칙(서비스의 이름 · 게이트웨이의 공개 이름 · 고정 연결)과 어긋나지 않는 것을 서버 모듈을 불러 맞대 본다.

SERVICES = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "personalServices.js"
CLOUD_IDS = ["grok-bot", "dot", "muse", "claude-duet", "gemini"]        # owner 원문의 차례 - Grok Bot · dot · Muse · Claude Duet(D634), 뒤에 Gemini(D772)


def _svc(tmp_path, *calls):
    return _js(tmp_path, *calls, module=SERVICES)


def _conn(conn_id, **changes):
    return {"id": conn_id, "kind": "personal", "service": conn_id, "tenant": conn_id, "can": {"report": True}, "allow": {"max_permission": "plan"},
            "revoked_at": None, **changes}


def test_the_cloud_agents_are_listed_in_the_order_of_the_task(tmp_path):
    [services, by_id] = _svc(tmp_path, ("CLOUD_SERVICES", []), ("CLOUD_BY_ID", []))
    assert [s["id"] for s in services] == CLOUD_IDS
    assert [s["connection"] for s in services] == CLOUD_IDS               # 문서 · 가이드의 관례 그대로 - 연결 id 는 서비스 id 다
    assert {s["id"] for s in services if s["oauth"]} == set(CLOUD_IDS)    # 클라우드 개인 에이전트는 모두 열쇠 없이 OAuth 로 붙는다
    assert set(by_id) == set(CLOUD_IDS)
    assert all(s["name"] and s["maker"] and s["connectionService"] for s in services)
    assert len({s["name"] for s in services}) == len(CLOUD_IDS)
    assert set(CLOUD_IDS) <= set(reports.SERVICES)                        # `nabla personal add --service` 가 받는 값이다 - 서비스 id 그대로다
    # 연결 안내 문서가 같은 연결 id 를 쓴다(`nabla connections add <id>` · `--connection <id>`). 원격 MCP 안내는 MCP 와 함께 공개판에 없다(D663)
    if withheld("docs/guide/remote-mcp.md"):
        return
    guide = (REPO_ROOT / "docs" / "guide" / "remote-mcp.md").read_text(encoding="utf-8")
    for conn_id in CLOUD_IDS:
        assert f"--connection {conn_id}" in guide or f"connections add {conn_id}" in guide, conn_id


# ── 두 봇 표의 공유 값(`lib/botServices.js`) ─────────────────────────────────────────────────────────────
# Agent Hub 의 `CLOUD_SERVICES` 와 Settings › Connections 의 `BOTS` 가 함께 기대는 네 값(id · 연결 id · 연결의 `service` · 붙는 방식)과 OAuth 준비 판정은
# 한 모듈에 한 벌이다. 표의 순서와 칸 이름은 각 표의 것이라 그대로다(`oauth` · `connectionService` 대 `auth` · `service`).

LIB = REPO_ROOT / "frontend" / "src" / "lib"
BOT_SERVICES = LIB / "botServices.js"
CONNECT = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "connectModel.js"
# connectModel 이 Other providers 의 판정에 부른다(D705) - 사본에도 같은 자리에 둔다
CHAT_ENGINES = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "chatEngines.js"
# 계정 줄의 명령(D884)이 계정마다의 환경 변수 이름을 여기서 읽는다
ACCOUNT_DRAFT = REPO_ROOT / "frontend" / "src" / "features" / "accounts" / "accountDraft.js"
BOT_IDS = ["grok-bot", "muse", "claude-duet", "dot", "gemini"]            # Settings 의 순서 - Agent Hub(CLOUD_IDS)와 다르다(Settings 는 muse 가 dot 앞이다)


def _shared_view(cloud, bots):
    """두 표를 공유 값의 꼴 `{id: (연결 id, service, auth)}` 로 - 칸 이름이 다른 것은 여기서 맞춘다."""
    from_cloud = {s["id"]: (s["connection"], s["connectionService"], "oauth" if s["oauth"] else "key") for s in cloud}
    from_bots = {b["id"]: (b["connection"], b["service"], b["auth"]) for b in bots}
    return from_cloud, from_bots


def test_both_bot_tables_take_their_shared_values_from_one_module(tmp_path):
    [shared] = _js(tmp_path, ("BOT_SERVICES", []), module=BOT_SERVICES)
    [cloud] = _svc(tmp_path, ("CLOUD_SERVICES", []))
    [bots] = _js(tmp_path, ("BOTS", []), module=CONNECT)
    assert [s["id"] for s in cloud] == CLOUD_IDS and [b["id"] for b in bots] == BOT_IDS      # 행 순서는 표마다 그대로다
    assert {b["id"] for b in shared} == set(CLOUD_IDS) == set(BOT_IDS)
    assert all(set(b) - {"pictures"} == {"id", "connection", "service", "auth"} for b in shared)      # 공유하는 것은 네 값과, 봇의 사진을 받는 앱의 표지뿐이다
    want = {b["id"]: (b["connection"], b["service"], b["auth"]) for b in shared}
    from_cloud, from_bots = _shared_view(cloud, bots)
    assert from_cloud == want and from_bots == want

    # 값이 같은 것만으로는 한 벌인지 모른다 - 공유 모듈을 바꾼 사본을 불러 두 표가 함께 바뀌는지 본다. 한쪽 표가 값을 다시 적고 있으면 그 표만 옛 값이다
    copy = tmp_path / "src"
    shutil.copytree(LIB, copy / "lib")
    for model in (SERVICES, CONNECT, CHAT_ENGINES, ACCOUNT_DRAFT):
        target = copy / model.relative_to(REPO_ROOT / "frontend" / "src")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(model, target)
    text = BOT_SERVICES.read_text(encoding="utf-8")
    head = "export const BOT_SERVICES = Object.freeze([\n"
    start = text.index(head) + len(head)
    end = text.index("\n])", start)
    flipped = {"dot": "key", "grok-bot": "oauth", "muse": "oauth", "claude-duet": "key", "gemini": "key"}     # 붙는 방식도 뒤집는다 - `oauth` 칸이 이 값을 따르는지
    rows = "\n".join(f"  Object.freeze({{ id: '{i}', connection: '{i}-moved', service: 'svc-{i}', auth: '{flipped[i]}' }})," for i in CLOUD_IDS)
    probe = "export function oauthReady(bot, remote) {\n"
    assert text.count(probe) == 1
    changed = text[:start] + rows + text[end:]
    # 판정도 이 모듈의 것인지 - 'shared' 표지는 늘 답하고, 연결 id 를 단 표지는 넘어온 줄의 연결 id 가 그것일 때만 답한다(공유 줄이 판정까지 가는지)
    changed = changed.replace(probe, probe + "  if (remote?.probe === 'shared' || (typeof remote?.probe === 'string' && remote.probe === bot?.connection)) return 'from the shared module'\n")
    (copy / "lib" / "botServices.js").write_text(changed, encoding="utf-8")

    moved = {i: (f"{i}-moved", f"svc-{i}", flipped[i]) for i in CLOUD_IDS}
    [cloud2] = _js(tmp_path, ("CLOUD_SERVICES", []), module=copy / "features" / "agent-hub" / "personalServices.js")
    [bots2, rows2] = _js(tmp_path, ("BOTS", []), ("botRows", [[], {}, {"probe": "shared"}]), module=copy / "features" / "agent-hub" / "connect" / "connectModel.js")
    from_cloud, from_bots = _shared_view(cloud2, bots2)
    assert from_cloud == moved and from_bots == moved
    assert [s["id"] for s in cloud2] == CLOUD_IDS and [b["id"] for b in bots2] == BOT_IDS
    assert [r["oauthReady"] for r in rows2[:-1]] == ["from the shared module"] * len(BOT_IDS)
    assert rows2[-1]["id"] == "other" and rows2[-1]["oauthReady"] is False              # `Another bot` 줄은 연결이 없어 판정하지 않는다
    # Settings 의 봇 줄마다 자기 공유 줄이 판정까지 간다 - 연결 id 를 단 표지는 그 봇의 줄에서만 답한다
    per_bot = _js(tmp_path, *[("botRows", [[], {}, {"probe": f"{i}-moved"}]) for i in BOT_IDS], module=copy / "features" / "agent-hub" / "connect" / "connectModel.js")
    for i, rows_i in zip(BOT_IDS, per_bot):
        assert {r["id"]: r["oauthReady"] for r in rows_i} == {**{b: False for b in BOT_IDS}, "other": False, i: "from the shared module"}, i
    # Agent Hub 의 등도 같은 판정이다 - 사본의 표지가 `connectionState` 의 OAuth 갈래(사본에서는 붙는 방식을 뒤집어 grok-bot · muse)에 그 서비스의 공유 줄로
    # 닿고, 연결 id 로 부르는 한 줄짜리 `oauthReady` 에도 그 연결 id 로 닿는다. 등이 자기 식을 다시 가지거나 공유 판정에 다른 줄을 넘기면 `no_sign_in` 에 머문다
    on = {"status": "active", "registered": True}
    cases = [(s, remote) for s in cloud2 for remote in ({"probe": s["connection"]}, {"probe": "another-id"}, None)]
    *states, wrapped, other = _js(
        tmp_path,
        *[("connectionState", [s, {"row": on, "connection": _conn(s["connection"]), "key": None, "remote": remote}]) for s, remote in cases],
        ("oauthReady", [{"probe": "custom-id"}, "custom-id"]),
        ("oauthReady", [{"probe": "custom-id"}, "another-id"]),
        module=copy / "features" / "agent-hub" / "personalServices.js",
    )
    assert states == [
        ("connected" if remote and remote["probe"] == s["connection"] else "no_sign_in") if flipped[s["id"]] == "oauth" else "no_key" for s, remote in cases]
    assert wrapped == "from the shared module" and other is False


def test_oauth_ready_means_only_that_this_pc_set_up_oauth_for_that_connection(tmp_path):
    dot, grok = {"auth": "oauth", "connection": "dot"}, {"auth": "key", "connection": "grok-bot"}
    ready = {"configured": True, "url": "https://mcp.example.test/mcp", "oauth_connections": ["dot"]}
    shared_source_dot_only = {**ready, "source": "oauth"}
    both = {**shared_source_dot_only, "oauth_connections": ["dot", "grok-bot"]}
    out = _js(
        tmp_path,
        ("oauthReady", [dot, ready]),
        ("oauthReady", [dot, {**ready, "configured": False}]),                         # 원격 MCP 가 설정되지 않았다
        ("oauthReady", [dot, {**ready, "oauth_connections": ["grok-bot"]}]),           # 다른 연결의 OAuth
        ("oauthReady", [dot, {"configured": True}]),
        ("oauthReady", [dot, None]),
        ("oauthReady", [grok, {**ready, "oauth_connections": ["grok-bot"]}]),          # 열쇠로 붙는 봇은 언제나 아니다
        ("oauthReady", [None, ready]),
        ("oauthReady", [dot, {**ready, "oauth_connections": "xdotx"}]),               # 목록일 때만 읽는다 - 글자 값의 부분 일치로 참이 되지 않는다
        ("oauthReady", [dot, {**ready, "oauth_connections": {}}]),                    # 목록이 아닌 참값에서 던지지 않는다
        ("oauthReady", [{"auth": "oauth", "connection": "grok-bot"}, shared_source_dot_only]),  # 다른 연결(dot)의 OAuth 설정으로 grok-bot 이 참이 되지 않는다
        ("oauthReady", [{"auth": "oauth", "connection": "grok-bot"}, both]),                    # 자기 연결이 목록에 있을 때만 참이다
        module=BOT_SERVICES,
    )
    assert out == [True, False, False, False, False, False, False, False, False, False, True]
    # Settings 의 봇 줄이 같은 판정을 싣는다
    [rows, both_rows] = _js(tmp_path, ("botRows", [[], {}, shared_source_dot_only]), ("botRows", [[], {}, both]), module=CONNECT)
    none = {i: False for i in [*BOT_IDS, "other"]}
    assert {r["id"]: r["oauthReady"] for r in rows} == {**none, "dot": True}
    assert {r["id"]: r["oauthReady"] for r in both_rows} == {**none, "grok-bot": True, "dot": True}
    # Agent Hub 가 연결 id 로 부르는 한 줄도 같은 판정이다
    hub = _svc(tmp_path, ("oauthReady", [ready, "dot"]), ("oauthReady", [{**ready, "oauth_connections": "xdotx"}, "dot"]), ("oauthReady", [shared_source_dot_only, "grok-bot"]), ("oauthReady", [both, "grok-bot"]))
    assert hub == [True, False, False, True]


def test_every_visible_sentence_of_the_window_is_short_enough(tmp_path):
    """D634 - 창의 글은 짧은 상태 줄뿐이다(붙이는 곳의 안내 · 단계 힌트는 걷었다). 모두 한 줄 안이다."""
    [lines, lamp] = _svc(tmp_path, ("STATE_LINES", []), ("LAMP", []))
    assert set(lines) == {"revoked", "unavailable", "no_tenant", "no_sign_in", "unknown", "not_registered", "reporting_off"}     # 단추가 말하는 상태(연결 · 열쇠 없음)와 연결됨에는 줄이 없다
    sentences = [*lines.values(), lamp["on"]["label"], lamp["waiting"]["label"], lamp["off"]["label"]]
    assert all(len(text) <= 100 for text in sentences), [t for t in sentences if len(t) > 100]
    assert (lamp["on"]["label"], lamp["waiting"]["label"], lamp["off"]["label"]) == ("Connected", "No contact yet", "Not connected")


def test_the_lamp_is_on_only_when_this_pcs_side_is_set_up(tmp_path):
    """D634 - 등은 초록(연결됨) 아니면 꺼짐이다. 연결됨 = 연결이 살아 있고(철회 안 됨 · 보고 켜짐) · 등록돼 있고 · 클라우드 셋이면 자격(OAuth, 또는 dot 외 기존 정적 열쇠)이 있다.
    새 추적은 없다 - 에이전트가 방금 통신했는지는 모른다. 철회가 언제나 먼저다."""
    key = {"issued_at": "2026-10-23T01:00:00Z", "rotated_at": None}
    revoked_at = "2026-10-22T00:00:00Z"
    on = {"status": "active", "registered": True}
    oauth = {"configured": True, "url": "https://mcp.nablanous.com/mcp", "oauth_connections": ["dot"]}
    muse_oauth = {**oauth, "source": "oauth", "oauth_connections": ["muse"]}
    duet_oauth = {**oauth, "source": "oauth", "oauth_connections": ["claude-duet"]}
    gemini_oauth = {**oauth, "source": "oauth", "oauth_connections": ["gemini"]}
    dot_only_oauth = {**oauth, "source": "oauth", "oauth_connections": ["dot"]}
    [by_id] = _svc(tmp_path, ("CLOUD_BY_ID", []))
    muse, dot, duet, gemini = (by_id[i] for i in ("muse", "dot", "claude-duet", "gemini"))
    cases = [
        (muse, {"row": on, "connection": _conn("muse"), "key": None, "remote": muse_oauth}, "connected"),                       # 열쇠 없이 자기 연결의 OAuth 로 연결된다
        (muse, {"row": on, "connection": _conn("muse"), "key": None, "remote": dot_only_oauth}, "no_sign_in"),                  # dot 만 OAuth 설정돼 있으면 muse 는 연결됨이 아니다
        (muse, {"row": on, "connection": _conn("muse"), "key": key}, "connected"),                                              # 예전 정적 열쇠도 호환된다
        (muse, {"row": None, "connection": None, "key": None}, "not_connected"),
        (muse, {"row": on, "connection": _conn("muse"), "key": None}, "no_sign_in"),                                            # OAuth 도 기존 열쇠도 없으면 OAuth 안내
        (muse, {"row": {"status": "active", "registered": False}, "connection": _conn("muse"), "key": None, "remote": muse_oauth}, "not_registered"),
        (muse, {"row": None, "connection": _conn("muse"), "key": key}, "not_registered"),                                       # 개요를 못 읽었다 = 모름 -> 꺼짐
        (muse, {"row": {"status": "reporting_off", "registered": True}, "connection": _conn("muse"), "key": key}, "reporting_off"),
        (muse, {"row": on, "connection": _conn("muse", revoked_at=revoked_at), "key": key}, "revoked"),
        (muse, {"row": on, "connection": _conn("muse", tenant=None), "key": key}, "no_tenant"),                                 # 공개 입구가 구역 없는 연결을 거절한다(D553)
        (dot, {"row": on, "connection": _conn("dot", tenant=None), "key": None, "remote": oauth}, "no_tenant"),
        (muse, {"row": {"status": "revoked", "registered": True}, "connection": None, "key": None}, "revoked"),
        (muse, {"row": on, "connection": _conn("muse"), "key": None, "known": False}, "unavailable"),
        (muse, {"row": on, "connection": _conn("muse")}, "no_sign_in"),                                                         # OAuth 봇은 열쇠 읽기가 없어도 OAuth 미설정이면 no_sign_in
        (dot, {"row": on, "connection": _conn("dot"), "key": None, "remote": oauth}, "connected"),                              # dot 은 열쇠가 아니라 OAuth 다
        (dot, {"row": on, "connection": _conn("dot"), "key": key, "remote": None}, "no_sign_in"),                              # 열쇠가 있어도 dot 은 그것을 못 싣는다
        (dot, {"row": on, "connection": _conn("dot"), "key": None, "remote": {**oauth, "configured": False}}, "no_sign_in"),
        (dot, {"row": on, "connection": _conn("dot"), "key": None, "remote": {**oauth, "oauth_connections": ["dot-2"]}}, "no_sign_in"),
        (duet, {"row": on, "connection": _conn("claude-duet"), "key": None, "remote": duet_oauth}, "connected"),                # Claude Duet 도 OAuth 전용이다
        (duet, {"row": on, "connection": _conn("claude-duet"), "key": key, "remote": None}, "no_sign_in"),                      # 예전 정적 열쇠가 있어도 Claude Duet 은 연결됨이 아니다
        (duet, {"row": on, "connection": _conn("claude-duet"), "key": key, "remote": dot_only_oauth}, "no_sign_in"),            # 다른 연결의 OAuth + 정적 열쇠로도 연결됨이 아니다
        (gemini, {"row": on, "connection": _conn("gemini"), "key": None, "remote": gemini_oauth}, "connected"),                 # Gemini 도 OAuth 전용이다(D772)
        (gemini, {"row": on, "connection": _conn("gemini"), "key": key, "remote": None}, "no_sign_in"),
        # 등록된 줄(클라우드 셋이 아닌 - 하네스로 만든 에이전트)은 개요의 상태와 등록만 본다
        (None, {"row": on}, "connected"),
        (None, {"row": {"status": "reporting_off", "registered": True}}, "reporting_off"),
        (None, {"row": {"status": "revoked", "registered": True}}, "revoked"),
        (None, {"row": {"status": "active", "registered": False}}, "not_registered"),
        (None, {"row": on, "connection": _conn("hermes-jason", revoked_at=revoked_at)}, "revoked"),
        (None, {"row": {"status": "active"}}, "connected"),                                                                   # `registered` 칸이 없는 옛 줄
        # 개요를 못 읽었으면(읽는 중 · 실패) 등록을 모른다 - "등록 없음" 도 "연결됨" 도 아니다(PR #531 검토 P0 · P1)
        (muse, {"row": None, "connection": _conn("muse"), "key": key, "rowsKnown": False}, "unknown"),
        (None, {"row": on, "rowsKnown": False}, "unknown"),
        (muse, {"row": None, "connection": None, "key": None, "rowsKnown": False}, "not_connected"),                          # 연결이 없다는 것은 개요 없이도 안다
    ]
    out = _svc(tmp_path, *[("connectionState", [service, args]) for service, args, _ in cases])
    assert out == [want for *_, want in cases]
    lamps_uncontacted = _svc(tmp_path, *[("lampOf", [state]) for state in out])
    assert [(lamp["on"], lamp["label"], lamp["tone"]) for lamp in lamps_uncontacted] == [
        (False, "No contact yet", "idle") if state == "connected" else (False, "Not connected", "unknown") for state in out]
    lamps_contacted = _svc(tmp_path, *[("lampOf", [state, False, None, True]) for state in out])
    assert [(lamp["on"], lamp["label"], lamp["tone"]) for lamp in lamps_contacted] == [
        (True, "Connected", "ok") if state == "connected" else (False, "Not connected", "unknown") for state in out]


def test_a_cloud_agent_that_is_not_set_up_is_an_unlit_lamp_and_no_text(tmp_path):
    """D634 - 카드에는 글이 없다: 얼굴 · 이름 · 등뿐이고 등의 이름은 접근 이름이다. 줄의 카드에 상태 글 · 마지막 보고 · 권한 상한 · 만든 곳 · Connect 단추가 없다."""
    [entries] = _svc(tmp_path, ("personalEntries", [[], {"connections": {"muse": _conn("muse")}, "keys": {"muse": None}}]))
    cards = {e["key"]: e["card"] for e in entries}
    assert {k: (c["state"], c["lamp"]["on"]) for k, c in cards.items()} == {
        **{i: ("not_connected", False) for i in CLOUD_IDS}, "muse": ("no_sign_in", False)}
    assert all(set(card) == {"key", "name", "face", "logo", "state", "lastContactAt", "lamp"} for card in cards.values())


def test_entries_put_the_cloud_agents_first_and_registered_rows_after(tmp_path):
    """D634 - MCP 로 잇는 고정 서비스(표의 순서)가 먼저이고 사람이 하네스로 만든 등록된 줄이 서버의 순서 그대로 뒤에 선다."""
    jason = _row(id="jason", name="Jason", service="hermes", connection="hermes-jason", max_permission="edits", last_report_at=_stamp(hours=3), registered=True)
    grok = _row(id="grok-ops", name="Grok Bot (ops)", connection="grok-bot", last_report_at=_stamp(minutes=12), registered=True)
    stray = _row(id="quiet", name="Quiet", service="dot", connection="quiet", status="reporting_off", registered=True)
    key = {"issued_at": _stamp(hours=2), "rotated_at": None}
    live = {"connections": {"grok-bot": _conn("grok-bot"), "muse": _conn("muse", allow={"max_permission": "edits"})}, "keys": {"grok-bot": key, "muse": key}}
    nothing, with_rows, unknown, loading, loading_rows = _svc(
        tmp_path,
        ("personalEntries", [[], {"connections": {}, "keys": {}}]),
        ("personalEntries", [[jason, grok, stray], live]),
        ("personalEntries", [[], None]),
        ("personalEntries", [[], None, {"cloud": False}]),
        ("personalEntries", [[jason, grok], None, {"cloud": False}]),
    )
    assert [e["key"] for e in nothing] == CLOUD_IDS                       # 아무것도 등록되지 않아도 모두 선다
    assert all(e["service"] and e["row"] is None and e["card"]["logo"] == e["service"]["id"] for e in nothing)
    # 고정 비서가 먼저(표의 순서) - 그다음 등록된 줄(Jason · Quiet, 서버의 순서 그대로). Grok Bot 줄은 그 연결의 에이전트가 대신 채운다
    assert [e["key"] for e in with_rows] == [*CLOUD_IDS, "hermes-jason", "quiet"]
    assert with_rows[-2]["service"] is None and with_rows[-1]["service"] is None
    by_key = {e["key"]: e["card"] for e in with_rows}
    assert (by_key["grok-bot"]["name"], by_key["grok-bot"]["state"], by_key["grok-bot"]["lamp"]["on"]) == ("Grok Bot (ops)", "connected", True)
    assert (by_key["muse"]["name"], by_key["muse"]["state"]) == ("Muse", "not_registered")                 # 열쇠가 있어도 등록 전에는 꺼짐
    assert (by_key["hermes-jason"]["state"], by_key["hermes-jason"]["face"]) == ("connected", "hermes")
    assert by_key["quiet"]["state"] == "reporting_off"
    assert [e["card"]["state"] for e in unknown] == ["unavailable"] * len(CLOUD_IDS)   # 못 읽었으면 연결이 없다고 말하지 않는다(등은 꺼짐)
    # 연결을 읽는 중에는 고정 비서를 세우지 않는다(읽기 전의 꺼진 등이 사실처럼 번쩍이지 않게). 그 연결에 묶인 개요의 줄(grok-bot)도 세우지 않는다 - 등록된 줄
    # (`service: null`)로 서면 자격을 보지 않은 초록이 켜지고 하네스 상세의 Remove 가 고정 연결을 철회한다(PR #531 검토 P1). 하네스 에이전트의 줄은 그대로다
    assert loading == [] and [e["key"] for e in loading_rows] == ["hermes-jason"]
    assert not any(e["service"] is None and e["key"] in CLOUD_IDS for entries in (with_rows, loading_rows) for e in entries)


def test_entries_never_carry_secrets_or_unlisted_fields(tmp_path):
    secret = "nck_FAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEY"
    live = {"connections": {"muse": _conn("muse", sha256="deadbeef" * 8, secret="TOKEN-ABC123", allow={"max_permission": "plan", "workspace_roots": [{"path": "C:\\Secret"}]})},
            "keys": {"muse": {"issued_at": _stamp(hours=1), "rotated_at": None, "sha256": "deadbeef" * 8, "key": secret}}}
    [entries] = _svc(tmp_path, ("personalEntries", [[_row(key=secret, api_token="TOKEN-ABC123")], live]))
    # 화면이 그리는 것은 카드뿐이다(`row` 는 서버의 개요 줄 그대로이고 그 계약에 비밀이 없다) - 카드에 남의 칸이 새지 않는다
    text = json.dumps([e["card"] for e in entries])
    for leaked in (secret, "deadbeef", "TOKEN-ABC123", "Secret"):
        assert leaked not in text, leaked


@needs("backend.mcp")
def test_the_address_is_the_one_public_name_the_gateway_takes(tmp_path):
    """원격 MCP 의 입구는 공개 이름 하나다(owner 결정 2026-11-02) - 게이트웨이가 기동에서 받는 이름이고, 그 이름에 켠 OAuth 가 알리는 자원 주소가 창의 주소다."""
    from urllib.parse import urlsplit

    from backend.mcp import http_transport, oauth_transport, remote_gateway

    [url] = _svc(tmp_path, ("MCP_URL", []))
    host = urlsplit(url).hostname
    assert (host, url) == ("mcp.nablanous.com", "https://mcp.nablanous.com/mcp")
    assert remote_gateway.public_name(host) == host
    assert url == oauth_transport.issuer_value(f"https://{host}", host) + http_transport.ENDPOINT


def test_leftover_cue_settings_and_connections_fall_back_safely(tmp_path):
    """Cue 제거 후에도 예전에 저장된 `cue` 연결 · 개인 에이전트가 앱을 깨뜨리지 않고 일반(비고정) 연결로 풀린다."""
    key = {"issued_at": _stamp(hours=1), "rotated_at": None}
    cue_row = _row(id="cue", name="Cue", service="other", connection="cue", status="active", registered=True)
    live = {
        "connections": {"cue": _conn("cue"), "grok-bot": _conn("grok-bot")},
        "keys": {"cue": key, "grok-bot": key},
    }
    entries, is_cloud = _svc(tmp_path, ("personalEntries", [[cue_row], live]), ("isCloudConnection", ["cue"]))
    assert is_cloud is False
    # leftover cue 는 고정 클라우드 줄이 아니라 일반 등록 줄(`service: None`)로 서므로 상세에서 제거할 수 있다
    assert [e["key"] for e in entries] == [*CLOUD_IDS, "cue"]
    assert entries[-1]["service"] is None and entries[-1]["card"]["logo"] is None and entries[-1]["card"]["name"] == "Cue"
    # Settings 봇 표에서도 살아 있는 `cue` 연결은 사용자 지정 `conn:cue` 줄로 풀리고 철회된 `cue` 연결은 조용히 빠진다
    [bot_rows_live, bot_rows_revoked] = _js(
        tmp_path,
        ("botRows", [[_conn("cue")], {"cue": key}, None]),
        ("botRows", [[_conn("cue", revoked_at="2026-10-22T00:00:00Z")], {}, None]),
        module=CONNECT,
    )
    assert [r["id"] for r in bot_rows_live] == [*BOT_IDS, "conn:cue", "other"]
    assert [r["id"] for r in bot_rows_revoked] == [*BOT_IDS, "other"]


def test_a_harness_agent_reaches_nabla_with_the_bridge_command_the_setup_text_names(tmp_path):
    """하네스 에이전트 상세의 `MCP command` 는 설정 문안(`reports.setup_text`)이 말하는 이 PC 의 다리 명령과 같다."""
    [command] = _svc(tmp_path, ("localMcpCommand", ["hermes-jason"]))
    assert command == "nabla mcp --connection hermes-jason"
    text = reports.setup_text({"id": "jason", "name": "Jason", "service": "other", "connection": "hermes-jason", "duties": []}, None)
    assert f"`{command}`" in text


def test_the_fixed_cloud_connections_are_the_same_on_both_sides(tmp_path):
    """D634 - 고정 클라우드 서비스의 연결 id 는 화면(`CLOUD_SERVICES`)과 서버(`reports.FIXED_CLOUD_CONNECTIONS` - 지우기를 거절한다)에 한 벌씩 있다. 두 벌이 갈리면 화면에는 Remove 가
    없는데 서버가 지우거나, 그 반대가 된다."""
    services, *flags = _svc(tmp_path, ("CLOUD_SERVICES", []), *[("isCloudConnection", [i]) for i in [*CLOUD_IDS, "muse-2", "grok-ops", "constructor", None]])
    assert [s["connection"] for s in services] == list(reports.FIXED_CLOUD_CONNECTIONS)
    assert flags == [True] * len(CLOUD_IDS) + [False, False, False, False]


# ── 원격 비서와 그 봇들(D775) ───────────────────────────────────────────
def _caller(cid, name, service, *bots):
    return {"id": cid, "name": name, "service": service, "last_seen_at": None, "bots": [{"id": bot_id, "name": bot} for bot_id, bot in bots]}


def test_every_bot_of_one_connection_stands_in_the_place_of_its_app(tmp_path):
    callers = [_caller("seat-d", "Claude Duet 1", "claude-duet"),
               _caller("seat-g", "Grok Bot", "grok-bot", ("class", "수업 PM"), ("nabla", "Nablanous PM")),
               _caller("seat-c", "ChatGPT 1", "chatgpt")]
    [templates] = _svc(tmp_path, ("personalEntries", [[], {"connections": {}}]))
    assert [e["card"]["name"] for e in templates] == ["Grok Bot", "Dots", "Muse", "Duet", "Gemini"]
    [joined, plain] = _svc(tmp_path, ("pcHomeCallerEntries", [callers, templates, {"bots": True}]), ("pcHomeCallerEntries", [callers]))
    assert [e["card"]["name"] for e in plain] == ["Claude Duet 1", "Grok Bot", "ChatGPT 1"]            # Connect providers 는 연결마다 한 줄이다
    assert [(e["key"], e["card"]["name"], e["card"]["logo"]) for e in joined] == [
        ("pc-caller:seat-d", "Claude Duet 1", "claude-duet"), ("pc-caller:seat-g", "Grok Bot", "grok-bot"),
        ("pc-caller:seat-g:class", "수업 PM", "grok-bot"), ("pc-caller:seat-g:nabla", "Nablanous PM", "grok-bot"), ("pc-caller:seat-c", "ChatGPT 1", "chatgpt")]
    [shown] = _svc(tmp_path, ("shownPersonal", [[*joined, *templates]]))
    assert [e["card"]["name"] for e in shown] == ["수업 PM", "Nablanous PM", "ChatGPT 1", "Muse", "Claude Duet 1", "Gemini"]      # 자리의 차례는 늘 같다(D873)
    # 둘째 줄은 이름이 말하지 않는 앱이다
    assert _svc(tmp_path, *[("appBehindName", [e]) for e in shown]) == ["Grok Bot", "Grok Bot", "", "", "", ""]


def test_a_connected_assistant_takes_its_place_and_old_answers_have_no_bots(tmp_path):
    [entries] = _svc(tmp_path, ("personalEntries", [[_row(connection="claude-duet", service="claude-duet", name="My Duet", status="revoked")], {"connections": {}}]))
    old = [{"id": "seat-d", "name": "Claude", "service": "claude-duet"}, {"id": "seat-x", "name": "Bot", "bots": [{"id": 3, "name": "x"}, {"id": "a", "name": " "}, None]}]
    [callers] = _svc(tmp_path, ("pcHomeCallerEntries", [old, entries, {"bots": True}]))
    [shown] = _svc(tmp_path, ("shownPersonal", [[*callers, *entries]]))
    assert [e["card"]["name"] for e in shown] == ["Grok Bot", "Dots", "Muse", "Claude", "Gemini", "Bot"]                # 자리가 없는 앱은 뒤에 선다


def test_what_a_person_connected_here_fills_the_place_too_unless_it_was_revoked(tmp_path):
    rows = [_row(connection="my-dot", service="dot", name="Mina", status="reporting_off"), _row(connection="old-muse", service="muse", name="Old muse", status="revoked"),
            _row(connection="jason", service="hermes", name="Jason")]
    live = {"connections": {"grok-bot": _conn("grok-bot")}, "keys": {"grok-bot": None}, "remote": {"configured": True, "oauth_connections": ["grok-bot"]}}
    [entries] = _svc(tmp_path, ("personalEntries", [[*rows, _row(connection="grok-bot", service="grok-bot", name="Grok Bot")], live]))
    [remote] = _svc(tmp_path, ("pcHomeCallerEntries", [[_caller("seat-g", "Grok Bot 2", "grok-bot"), _caller("seat-x", "Cursor", "cursor")], entries, {"bots": True}]))
    [shown] = _svc(tmp_path, ("shownPersonal", [[*remote, *entries]]))
    # 이 PC 에서 이은 것은 원격으로 붙은 것과 나란히 서고, 철회한 것 옆에는 다시 이을 빈 자리가 남는다
    assert [e["card"]["name"] for e in shown] == ["Grok Bot 2", "Grok Bot", "Mina", "Muse", "Old muse", "Duet", "Gemini", "Cursor", "Jason"]
    assert _svc(tmp_path, *[("offWord", [e]) for e in shown if e["card"]["lamp"]["tone"] == "unknown"]) == ["Not connected", "Connect", "Not connected", "Connect", "Connect"]


def test_a_tile_never_says_more_than_nabla_knows(tmp_path):
    [unread, unlisted] = _svc(tmp_path, ("personalEntries", [[], None]), ("personalEntries", [[], {"connections": {"muse": _conn("muse")}, "keys": {"muse": {"issued_at": "2026-12-27T00:00:00Z"}}, "remote": {"configured": True, "oauth_connections": ["muse"]}}, {"rowsKnown": False}]))
    assert set(_svc(tmp_path, *[("offWord", [e]) for e in unread])) == {"Not verified"}
    assert [e["card"]["state"] for e in unlisted][2] == "unknown" and _svc(tmp_path, ("offWord", [unlisted[2]])) == [""]


def test_a_tile_draws_only_a_picture_that_the_server_sent(tmp_path):
    photo, character = "data:image/webp;base64,AAAA", "data:image/svg+xml;base64,AAAA"
    said = [photo, character, "https://example.invalid/me.png", "data:text/html;base64,AAAA", None]
    grok = {**_caller("seat-g", "Grok Bot", "grok-bot", *[(f"b{i}", f"Bot {i}") for i in range(len(said))]), "picture": photo}
    for bot, picture in zip(grok["bots"], said):
        bot["picture"] = picture
    [entries] = _svc(tmp_path, ("pcHomeCallerEntries", [[grok, _caller("old", "Old answer", "muse")], [], {"bots": True}]))
    assert [e["card"]["picture"] for e in entries] == [photo, photo, character, "", "", "", ""]


@pytest.mark.parametrize("caller,same", [
    ({"id": "class", "name": "Anything"}, True), ({"id": "later", "name": " 수업 pm "}, True), ({"id": "later", "name": "수업"}, False), (None, False), ({}, False)])
def test_a_chat_belongs_to_the_bot_by_id_or_by_name(tmp_path, caller, same):
    assert _svc(tmp_path, ("isBotCaller", [caller, {"id": "class", "name": "수업 PM"}])) == [same]
