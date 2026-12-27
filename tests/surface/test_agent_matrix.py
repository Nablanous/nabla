"""에이전트마다의 능력 행렬(D523) — 등록된 에이전트 열다섯과 oh-my-pi · oh-my-hermes 의 설치 행 · 로그인 · 모델 · 강도 · 답 길을 한 줄씩 잰다.

행렬은 손으로 짜지 않는다. 임시 데이터 뿌리에 추적 레지스트리를 깔고 로스터 편을 아래 `AGENTS` 의 모양(이 PC 의 실제 등록과 같은 꼴 — 내장 어댑터 행 ·
실측 argv · 터미널 편 · API)으로 둔 뒤 백엔드의 실제 함수로 굽는다: 로스터 응답은 `roster.with_harness`, 모델 행은 `storage.list_models`, Agent Hub 의 행은
`harness_catalog.scan`, 설치 창은 `agent_setup.offer`. 고를 수 있는 모델 · 강도는 같은 데이터를 node 로 `frontend/src/lib/chatModel.js`(Agent Hub ·
Studio 의 판정, D144)에 먹여 얻는다. 결과가 `frontend/tests/fixtures/agent-matrix.json` 이다.
Nabla 의 Chat 화면을 걷으며(D654) 그 입력창의 칸(`/` 목록 · 입력창 아래 조작 · 권한 막힘)과 그것을 쓰던 Playwright 스펙(`agent-capabilities.spec.js`)은 걷었다.

1. 픽스처가 지금 레지스트리 · 코드와 같다(다시 구워 비교한다). 고치는 법: `NABLA_WRITE_AGENT_MATRIX=1` 로 이 파일을 한 번 돌린다.
2. 에이전트마다 — 설치 행은 공식 문장이나 공식 문서 링크가 있다. 로그인은 앱 안 창 · 셸 안내 · 없음 가운데 하나다. 모델 칩의 이름은 그 엔트리의 카탈로그 목록
   안이고 강도는 그 엔트리가 받는 단계 안이다(하네스 행의 `chat` 선언이 none 이면 둘 다 비었다). 로스터의 `/` 목록은 하네스 행이 적은 이름 그대로다.
3. 답 길 — 이 PC 의 상주 앱에서 실제로 보낸 한 턴의 결과(`docs/research/agent-chat-audit-2026-10-29.md`, #284 의 고침 뒤)를 행에 적고, 통과한 셋만 pass 다.
   로스터 행에는 라우트처럼 권한 판정(D520 — `chat_permissions.attach_one`)을 싣는다(백엔드의 채팅 턴 엔진은 D651 3단계까지 그대로다).

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import date

import pytest

from _paths import REPO_ROOT
from backend import agent_setup, availability, chat_permissions, harness_catalog, inline_images, model_discovery, roster, storage
from backend.accounts import identity as account_identity
from backend.agent_installers import CATALOG, LOGIN_COMMANDS

FIXTURE = REPO_ROOT / "frontend" / "tests" / "fixtures" / "agent-matrix.json"
AS_OF = date(2026, 10, 29)        # 행렬의 날 — 은퇴 판정(`retiring_models`)을 이 날로 잰다(오늘로 재면 픽스처가 날마다 낡는다)
LIB = REPO_ROOT / "frontend" / "src" / "lib"

_CURSOR_ARGS = ["--model", "auto", "--print", "--trust", "{prompt}"]
# (열쇠, 하네스 행, 로스터 편 | None, 이 PC 에 깔렸나, 로그인 상태, 이 PC 의 실제 한 턴 (pass|fail|n/a, 까닭))
AGENTS = [
    ("claude", "claude", {"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"model_id": "claude-code"}}, True, True,
     ("pass", "Answered in the 2026-10-29 audit (subscription sign-in)")),
    ("claude-account", "claude", {"id": "claude-work", "name": "Claude Code · Work", "runtime": "cli", "engine": {"model_id": "claude-code"}},
     True, True, ("pass", "Answered in the 2026-10-29 audit (second account)")),
    ("codex", "codex", {"id": "codex", "name": "Codex", "runtime": "cli", "engine": {"model_id": "codex"}}, True, True,
     ("pass", "Answered in the 2026-10-29 audit (ChatGPT sign-in)")),
    ("grok", "grok", {"id": "grok", "name": "Grok Build", "runtime": "cli", "engine": {"model_id": "grok-cli"}}, True, True,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("kimi", "kimi", {"id": "kimi", "name": "Kimi", "runtime": "cli", "engine": {"model_id": "kimi"}}, True, True,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("antigravity", "antigravity", {"id": "agy", "name": "Antigravity", "runtime": "cli", "engine": {"model_id": "antigravity"}}, True, None,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("opencode", "opencode", {"id": "opencode", "name": "OpenCode", "runtime": "cli", "engine": {"model_id": "opencode"}}, True, None,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("hermes", "hermes", {"id": "hermes", "name": "Hermes", "runtime": "cli", "engine": {"model_id": "hermes"}}, True, None,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    # 둘째 Hermes 는 다른 프로필이다 — 이름은 그 `--profile` 에서 온다(`roster.normalize_hermes_agent`). 프로필이 없으면 첫 Hermes 와 같은 이름 · 모양이 된다(PR #292 리뷰 P3)
    ("hermes-worker", "hermes", {"id": "hermes-worker", "name": "Hermes · nabla-worker", "runtime": "cli",
                                 "engine": {"model_id": "hermes", "headless": {"args": ["--profile", "nabla-worker", "-z", "{prompt}"]}}},
     True, None, ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("deepseek-v4-flash", None, {"id": "deepseek-v4-flash", "name": "DeepSeek V4 Flash", "runtime": "openai_compat",
                                 "engine": {"model_id": "deepseek-api", "submodel": "deepseek-flash"}}, True, None,
     ("fail", "Cost gate: no measured output cap for this API model yet (registry/spend_bounds.json)")),
    ("cursor", "cursor", {"id": "cursor", "name": "Cursor", "runtime": "cli", "surface": "headless", "transport": "headless",
                          "engine": {"command": "cursor-agent", "args": _CURSOR_ARGS,
                                     "headless": {"args": _CURSOR_ARGS, "measured_on": "2026-10-11"}}}, True, True,
     ("fail", "Cost gate: billing for this CLI is not declared yet (Settings › Spend)")),
    ("devin", "devin", {"id": "devin", "name": "Devin", "runtime": "cli", "surface": "pty", "engine": {"command": "devin"}}, True, None,
     ("fail", "No measured one-shot command yet: declare billing, then Test it in Agent Hub")),
    ("droid", "droid", {"id": "droid", "name": "Droid", "runtime": "cli", "surface": "pty", "engine": {"command": "droid"}}, True, None,
     ("fail", "No measured one-shot command yet: declare billing, then Test it in Agent Hub")),
    ("prime-agent", "prime-agent", {"id": "prime-agent", "name": "Prime Agent", "runtime": "cli", "surface": "pty",
                                    "engine": {"command": "prime-agent"}}, True, None,
     ("fail", "No measured one-shot command yet: declare billing, then Test it in Agent Hub")),
    ("dsh", "dsh", {"id": "dsh", "name": "DeepSeek Harness", "runtime": "cli", "engine": {"model_id": "delp"}}, True, None,
     ("fail", "This registration points at a model row that no longer exists: rebuild it in Builder Studio")),
    ("omp", "omp", None, False, None, ("n/a", "Not installed on this computer: Install opens the official command")),
    ("oh-my-hermes", "oh-my-hermes", None, False, None, ("n/a", "Not installed on this computer: install Hermes first, then oh-my-hermes")),
]
KEYS = [a[0] for a in AGENTS]

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [libDir, inPath] = process.argv.slice(2)
const model = await import(pathToFileURL(libDir + '/chatModel.js').href)
const rows = JSON.parse(readFileSync(inPath, 'utf8'))
process.stdout.write(JSON.stringify(rows.map(({ agent, models }) => {
  if (!agent) return { models: [], efforts: [] }
  const entry = model.catalogEntry(models, agent)
  const chips = model.rosterChoices(agent, entry, null)
  return {
    models: chips.model.visible ? chips.model.options.filter((o) => o.value).map((o) => o.value) : [],
    efforts: chips.effort.visible ? chips.effort.options.filter((o) => o && !o.group && o.value).map((o) => o.value) : [],
  }
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 화면 판정은 node 로 부른다")
    return node


def _world(tmp_path, monkeypatch):
    """추적 레지스트리 사본 + 위 로스터 편. 설치 탐지는 표의 `깔렸나` 를 따른다(실 PATH 를 보지 않는다)."""
    root = tmp_path / "matrix-root"
    shutil.copytree(REPO_ROOT / "registry", root / "registry", ignore=shutil.ignore_patterns("roster"))
    (root / "registry" / "roster").mkdir()
    for _key, _hid, doc, *_ in AGENTS:
        if doc:
            (root / "registry" / "roster" / f"{doc['id']}.json").write_bytes(json.dumps(doc, ensure_ascii=False).encode("utf-8"))
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    installed = {"npm"}                                   # Node.js 는 있는 PC 다
    for _key, hid, _doc, on, *_ in AGENTS:
        row = harness_catalog.get(hid) if hid else None
        if row and on:
            installed.update(harness_catalog._commands(row))
    monkeypatch.setattr(harness_catalog, "installed_path", lambda binary: f"/opt/agents/{binary}" if binary in installed else None)
    monkeypatch.setattr(harness_catalog.hostpath, "refresh_path", lambda: None)
    return root


def _login(hid):
    if hid in LOGIN_COMMANDS:
        return {"kind": "window", "command": " ".join(LOGIN_COMMANDS[hid][0])}
    row = harness_catalog.get(hid) if hid else None
    if row and row.get("login"):
        return {"kind": "typed", "command": str(row["login"])}
    return {"kind": "none", "command": None}


def _portable(row: dict) -> dict:
    """스캔 행에서 기계 · 운영체제에 기대는 칸을 고정한다 — 셸 안내는 Windows 쪽, 홈 폴더가 박히는 둘(계정 폴더 안내 · dsh 키 파일)은 비운다.
    픽스처가 어느 기계에서 구워도 같고(CI 비교), 사람의 홈 경로가 레포에 남지 않는다."""
    spec = harness_catalog.get(row["id"]) or {}
    return {**row, "install": harness_catalog._install_for(spec, "win32"), "set_key": None, "account_setup": None}


def _pin_host(monkeypatch) -> None:
    """이 기계 · 오늘 날짜에 기대는 판정을 고정한다(PR #292 리뷰 P2) — CLI 가용성 · 키(`check_availability`), 로컬 캐시 · 네트워크의 모델 발견
    (`apply_discovery`), 로그인 상태(`login_evidence` · `account_identity.for_agent`), 은퇴 판정의 날(`retiring_models` — 실제 함수를 행렬의 날 `AS_OF` 로), `.env` · 키링 읽기(`env._loaded`). 이것이 없으면
    어느 기계 · 어느 날 굽느냐에 따라 행이 달라졌다. 설치 탐지는 `_world` 가 표의 `깔렸나` 로 고정한다."""
    monkeypatch.setattr("backend.env._loaded", True)
    monkeypatch.setattr(availability, "check_availability", lambda entry: (True, "Fixture: available"))
    monkeypatch.setattr(availability, "login_evidence", lambda entry, **_kw: (None, "none"))
    monkeypatch.setattr(account_identity, "for_agent", lambda *a, **_kw: None)
    real_retiring = availability.retiring_models
    monkeypatch.setattr(availability, "retiring_models", lambda entry, **_kw: real_retiring(entry, today=AS_OF))
    monkeypatch.setattr(model_discovery, "apply_discovery", lambda models: models)
    availability.clear_cache()
    # Chat 의 권한 판정(D520)에서 운영체제를 타는 것은 Codex 의 edits 하나다(Windows 는 셸이 막혀 샌드박스 없이 돈다 — `codex_cli._perm_args`).
    # 설치 창처럼 Windows 쪽으로 굽는다
    from backend.executor.adapters.codex_cli import CodexCLIAdapter

    monkeypatch.setattr(CodexCLIAdapter, "permission_levels", {"full": "enforced", "plan": "enforced", "edits": "partial"})
    monkeypatch.setattr(CodexCLIAdapter, "enforces_permission", "partial")


def build(tmp_path, monkeypatch) -> dict:
    _world(tmp_path, monkeypatch)
    _pin_host(monkeypatch)
    monkeypatch.setattr(agent_setup, "WINDOWS", True)     # 설치 창의 문장은 Windows 쪽(이 앱의 주 운영체제)으로 굽는다
    models = storage.list_models()
    scan = {r["id"]: _portable(r) for r in harness_catalog.scan(include_missing=True)}
    installers = {r["id"]: r for r in CATALOG}
    out, ui_in = [], []
    for key, hid, doc, on, logged_in, (reply, why) in AGENTS:
        agent = roster.with_harness(roster.get_agent(doc["id"])) if doc else None
        if agent:
            # 로스터 응답의 권한 판정(D520) — 로스터 라우트가 얹는 파생 칸이다. Chat 은 판정이 없는 에이전트로는 보내지 않는다
            agent = chat_permissions.attach_one(agent, {str(m["id"]): m for m in models if m.get("id")})
        entry_id = ((agent or {}).get("engine") or {}).get("model_id")
        entry = next((m for m in models if m.get("id") == entry_id), None)
        login = _login(hid)
        status = {"id": agent["id"], "installed": on, "logged_in": logged_in,
                  "login_available": login["kind"] == "window" and (agent or {}).get("runtime") == "cli",
                  "setup": agent_setup.offer(hid) if hid else None} if agent else None
        offer = agent_setup.offer(hid) if hid else None
        out.append({"key": key, "name": (agent or {}).get("name") or (scan.get(hid) or {}).get("name") or key, "harness": hid,
                    "agent": agent, "model": entry, "scan": scan.get(hid), "status": status,
                    "expect": {"install": (offer or {}).get("install"), "guide": (offer or {}).get("guide"), "note": (offer or {}).get("note"),
                               "install_unix": (installers.get(hid) or {}).get("unix"),
                               "login": login, "reply": {"status": reply, "reason": why}}})
        ui_in.append({"agent": agent, "models": [entry] if entry else [], "status": status})
    runner = tmp_path / "matrix.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "matrix-in.json"
    data.write_text(json.dumps(ui_in, ensure_ascii=False, default=str), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(LIB), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    for row, ui in zip(out, json.loads(proc.stdout)):
        row["expect"].update(ui)
    return json.loads(json.dumps({"schema": 1, "about": "Built by tests/surface/test_agent_matrix.py (D523) - do not edit by hand",
                                  "agents": out}, ensure_ascii=False, default=str))


_BUILT: dict = {}


@pytest.fixture
def matrix(tmp_path_factory, monkeypatch):
    """한 프로세스에서 한 번 굽는다 — 함수 범위라 conftest 의 밀폐 봉인(키링 · 실 CLI · 발견)이 굽는 동안 켜져 있다(모듈 범위 fixture 는 그 봉인보다 먼저 돌았다)."""
    if "matrix" not in _BUILT:
        _BUILT["matrix"] = build(tmp_path_factory.mktemp("matrix"), monkeypatch)
    return _BUILT["matrix"]


def test_the_fixture_is_built_from_the_current_registry_and_code(matrix):
    text = json.dumps(matrix, ensure_ascii=False, indent=2) + "\n"
    if os.environ.get("NABLA_WRITE_AGENT_MATRIX") == "1":
        FIXTURE.write_bytes(text.encode("utf-8"))
    assert FIXTURE.read_bytes().decode("utf-8") == text, "픽스처가 낡았다 — NABLA_WRITE_AGENT_MATRIX=1 로 이 파일을 돌려 다시 굽는다"


def test_the_matrix_does_not_depend_on_this_machine(tmp_path, monkeypatch, matrix):
    """다른 기계를 흉내 낸다 — 모든 CLI 가 없고 · 로그인되지 않았고 · 홈이 다른 곳이어도(또는 반대로 자격 파일 · 공식 로그인 응답이 있어도) 같은 행렬이 나온다(리뷰가 가용성만 바꿔 아홉 행이 달라지는 것을 잡았다)."""
    monkeypatch.setattr(availability, "_check_cli", lambda entry, agent=None: (False, "Not on this machine"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))
    assert build(tmp_path / "again", monkeypatch) == matrix
    signed_in = tmp_path / "signed-in"
    (signed_in / ".claude").mkdir(parents=True)
    (signed_in / ".claude" / ".credentials.json").write_text('{"synthetic": "not-a-token"}', encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(signed_in))
    monkeypatch.setenv("HOME", str(signed_in))
    monkeypatch.setattr(account_identity, "for_agent", lambda *a, **_kw: {"logged_in": True})
    assert build(tmp_path / "signed-in-build", monkeypatch) == matrix


def _row(matrix, key):
    return next(r for r in matrix["agents"] if r["key"] == key)


@pytest.mark.parametrize("key", KEYS)
def test_each_agent_has_an_install_row_a_login_way_and_its_own_lists(matrix, key):
    row = _row(matrix, key)
    exp, hid = row["expect"], row["harness"]
    # 설치 — 하네스 행이면 공식 문장이나 공식 문서 링크가 있다(API 편은 깔 것이 없다)
    if hid:
        assert exp["install"] or exp["guide"] or (row["scan"] or {}).get("docs_url"), key
        assert exp["guide"] is None or exp["guide"].startswith("https://"), key
    assert exp["login"]["kind"] in ("window", "typed", "none")
    if row["status"]:
        assert row["status"]["login_available"] == (exp["login"]["kind"] == "window"), key
    # 모델 · 강도 — 그 엔트리의 카탈로그 목록 안이다. 하네스 행이 none 을 적었으면 비었다
    entry = row["model"] or {}
    chat = (harness_catalog.get(hid) or {}).get("chat") if hid else None
    assert set(exp["models"]) <= set(entry.get("submodels") or []), (key, exp["models"])
    levels = set(entry.get("efforts") or []) | {e for v in (entry.get("submodel_efforts") or {}).values() if isinstance(v, list) for e in v}
    assert set(exp["efforts"]) <= levels, (key, exp["efforts"])
    if chat and chat["models"] == "none":
        assert exp["models"] == [], key
    if chat and chat["efforts"] == "none":
        assert exp["efforts"] == [], key
    # `/` 목록 — 로스터의 파생 칸은 하네스 행의 선언 그대로다
    if row["agent"]:
        declared = [c["name"] for c in (chat or {}).get("commands", [])]
        assert [c["name"] for c in row["agent"]["chat_commands"]] == declared, key


@pytest.mark.parametrize("key", KEYS)
def test_the_reply_column_says_why(matrix, key):
    reply = _row(matrix, key)["expect"]["reply"]
    assert reply["status"] in ("pass", "fail", "n/a") and reply["reason"], key
    if _row(matrix, key)["agent"] is None:
        assert reply["status"] == "n/a", key


def test_oh_my_pi_and_oh_my_hermes_install_from_their_official_scripts(matrix):
    omp, omh = _row(matrix, "omp"), _row(matrix, "oh-my-hermes")
    assert "omp.sh/install" in omp["expect"]["install"] and omp["scan"]["status"] == "not_found"
    assert "rlaope/oh-my-hermes/main/install" in omh["expect"]["install"] and "Needs Hermes first" in omh["expect"]["note"]
