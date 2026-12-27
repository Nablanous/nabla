"""채팅 엔진에 허락할 팀과 상한(D656) — 사람의 주인 라우트(`/api/engine/teams*` · `/api/engine/team-limits`)와 `nabla engine teams` 를 진짜 앱으로 잰다.

엔진 연결은 `nabla engine setup` 이 짓는 꼴(`_chat_engine_world.engine_connection` - 빈 허락)이고, 사람이 팀을 허락하면 엔진이 그 연결의 열쇠로 부르는 목록
(`GET /api/connections/chat-engine/engine/teams`, D655)에 그 팀이 선다. 쓰기는 연결 저장의 길(`tasks.edit_connection` → `tasks.put_connection`)이라 연결 저장이 받지
않는 것(`full` · 드라이브 뿌리 · 모르는 칸)은 이 길로도 받지 않고, `allow` 의 그 칸 밖(능력 · 종류 · 자동 수락 · 다른 허락)은 읽은 그대로 남는다. CLI 는 같은 REST 를 주인의
토큰으로 부른다 - 시험은 `cli_api.Client` 를 이 앱의 TestClient 로 바꿔 끼운다(서버 · 포트 없음). 모델 · 엔진 · 네트워크는 하나도 뜨지 않는다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다 - 토큰 · 세션 · 열쇠를 요청마다 명시한다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io, audit, chat_engine, cli, cli_api, connection_keys, storage, tasks
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import engine_connection, world

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
THREAD = "645a16f7-8041-4811-a71a-737bc359317d"
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
NO_ENGINE = "The chat engine is not set up on this computer. Run nabla engine setup first."
FULL_REFUSED = "max_permission must be plan or edits — full is never available through a connection"
LIST_HEAD = "Teams chat agents can ask to run. Every run still waits for your approval in the Nabla Inbox."


# ── 도우미 ───────────────────────────────────────────────────────────────
def save_team(team_id: str, name: str, *, group: str | None = None) -> str:
    meta = {"id": team_id, "name": name, "version": 1, "status": "draft", "description": "A test team", **({"group": group} if group else {})}
    node = {"id": "reviewer", "agent_ref": "codex", "role": {"title": "Reviewer"}, "role_prompt": "Review the change and report."}
    storage.save_structure({"meta": meta, "graph": {"nodes": [node], "edges": [], "final_output": "reviewer"}, "policy": {}})
    return team_id


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def connection_file(root: Path) -> dict:
    return json.loads((root / "inbox" / "connections" / f"{CONN}.json").read_text(encoding="utf-8"))


def audit_rows(root: Path, kind: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == kind]
    return out


def allow_team(client, team_id: str, allowed: bool = True, headers: dict | None = None):
    return client.put(f"/api/engine/teams/{team_id}", headers=TOKEN if headers is None else headers, json={"allowed": allowed})


def limits(client, body, headers: dict | None = None):
    return client.put("/api/engine/team-limits", headers=TOKEN if headers is None else headers, json=body)


def engine_list(client, key: str) -> list[str]:
    answer = client.get(f"/api/connections/{CONN}/engine/teams", headers={connection_keys.HEADER: key})
    assert answer.status_code == 200, answer.text
    return [row["id"] for row in answer.json()["teams"]]


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    with TestClient(create_app(), **LOCAL) as c:
        yield c


@pytest.fixture
def key(root):
    """`nabla engine setup` 이 짓는 엔진 연결(능력 `chat_engine` 하나 · 빈 허락)과 그 열쇠, 저장된 팀 둘."""
    issued = engine_connection()
    save_team("review-team", "Review team")
    save_team("research-scan", "Research scan")
    return issued


# ── 읽기 ───────────────────────────────────────────────────────────────
def test_the_owner_sees_every_saved_team_and_the_engine_limits(client, key):
    answer = client.get("/api/engine/teams", headers=TOKEN)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"connection": CONN, "max_permission": "plan", "workspace_roots": [],
                             "teams": [{"id": "research-scan", "name": "Research scan", "allowed": False, "saved": True},
                                        {"id": "review-team", "name": "Review team", "allowed": False, "saved": True}]}
    assert client.get("/api/engine/teams", headers=session(client)).status_code == 200


def test_reads_and_writes_are_for_this_computers_owner_only(client, key):
    assert client.get("/api/engine/teams").status_code == 401
    assert allow_team(client, "review-team", headers={}).status_code == 401
    # 엔진의 연결 열쇠는 주인의 길에 닿지 못한다 - 엔진이 자기 범위를 넓히지 못한다
    for answer in (client.get("/api/engine/teams", headers={connection_keys.HEADER: key}),
                   allow_team(client, "review-team", headers={connection_keys.HEADER: key}),
                   limits(client, {"max_permission": "edits"}, headers={connection_keys.HEADER: key})):
        assert answer.status_code in (401, 403), answer.text
    assert tasks.get_connection(CONN)["allow"]["teams"] == []
    assert tasks.get_connection(CONN)["allow"]["max_permission"] == "plan"


# ── 허락 · 거두기 ─────────────────────────────────────────────────────────
def test_allowing_a_team_shows_it_to_the_engine_and_denying_hides_it_again(client, key, root):
    assert engine_list(client, key) == []
    answer = allow_team(client, "review-team")
    assert answer.status_code == 200, answer.text
    assert [row for row in answer.json()["teams"] if row["allowed"]] == [{"id": "review-team", "name": "Review team", "allowed": True, "saved": True}]
    assert engine_list(client, key) == ["review-team"]
    assert allow_team(client, "research-scan", headers=session(client)).status_code == 200
    assert engine_list(client, key) == ["review-team", "research-scan"]       # 허락한 차례 그대로

    answer = allow_team(client, "review-team", False)
    assert answer.status_code == 200, answer.text
    assert engine_list(client, key) == ["research-scan"]
    summaries = [row["summary"] for row in audit_rows(root, "connection_saved") if row.get("connection") == CONN]
    assert summaries[-3:] == ["Chat engine team access changed: review-team allowed", "Chat engine team access changed: research-scan allowed",
                              "Chat engine team access changed: review-team no longer allowed"]


def test_the_same_answer_twice_writes_nothing(client, key, root):
    assert allow_team(client, "review-team").status_code == 200
    before, lines = connection_file(root), len(audit_rows(root, "connection_saved"))
    again = allow_team(client, "review-team")
    assert again.status_code == 200 and [row["id"] for row in again.json()["teams"] if row["allowed"]] == ["review-team"]
    assert allow_team(client, "research-scan", False).status_code == 200
    assert connection_file(root) == before and len(audit_rows(root, "connection_saved")) == lines


def test_only_a_saved_team_can_be_allowed_but_a_stale_allowance_can_be_taken_back(client, key, root):
    answer = allow_team(client, "no-such-team")
    assert answer.status_code == 404 and answer.json()["error"] == {"code": "not_found", "message": "Nabla has no saved team with this id"}
    # 허락한 뒤 팀을 지웠다 - 사람이 보고 거둘 수 있게 목록 끝에 남는다(엔진의 목록에는 서지 않는다)
    save_team("gone-team", "Gone team")
    assert allow_team(client, "gone-team").status_code == 200
    (root / "structures" / "gone-team.json").unlink()
    rows = client.get("/api/engine/teams", headers=TOKEN).json()["teams"]
    assert rows[-1] == {"id": "gone-team", "name": "gone-team", "allowed": True, "saved": False}
    assert engine_list(client, key) == []
    assert allow_team(client, "gone-team", False).status_code == 200
    assert tasks.get_connection(CONN)["allow"]["teams"] == []


def test_a_team_in_a_hidden_group_shows_only_once_it_is_allowed(client, key):
    save_team("internal-team", "Internal team", group="Internal")
    assert "internal-team" not in [row["id"] for row in client.get("/api/engine/teams", headers=TOKEN).json()["teams"]]
    assert allow_team(client, "internal-team").status_code == 200
    rows = client.get("/api/engine/teams", headers=TOKEN).json()["teams"]
    assert rows[-1] == {"id": "internal-team", "name": "Internal team", "allowed": True, "saved": True}


@pytest.mark.parametrize("body", [None, [], {}, {"allowed": "yes"}, {"allowed": 1}, {"allowed": True, "teams": ["x"]}])
def test_a_switch_body_is_allowed_true_or_false_only(client, key, body):
    answer = client.put("/api/engine/teams/review-team", headers=TOKEN, json=body)
    assert answer.status_code == 400, answer.text
    assert answer.json()["error"]["code"] == "invalid_request"
    assert tasks.get_connection(CONN)["allow"]["teams"] == []


# ── 상한 ───────────────────────────────────────────────────────────────
def test_limits_take_plan_or_edits_and_never_full(client, key, root):
    answer = limits(client, {"max_permission": "edits"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["max_permission"] == "edits" and tasks.connection_limit(tasks.get_connection(CONN)) == "edits"
    for wrong in ("full", "research", "Edits", None, True):
        refused = limits(client, {"max_permission": wrong})
        assert refused.status_code == 400, (wrong, refused.text)
        assert refused.json()["error"]["code"] == "invalid_request"
    assert limits(client, {"max_permission": "full"}).json()["error"]["message"] == FULL_REFUSED     # 연결 저장의 문장 그대로
    assert tasks.get_connection(CONN)["allow"]["max_permission"] == "edits"
    assert limits(client, {"max_permission": "plan"}, headers=session(client)).json()["max_permission"] == "plan"
    assert [row["summary"] for row in audit_rows(root, "connection_saved")][-1] == "Chat engine team limits changed: max permission plan"


def test_workspace_roots_go_through_the_connection_save_rules(client, key, tmp_path):
    repo, docs = tmp_path / "work" / "repo", tmp_path / "work" / "docs"
    repo.mkdir(parents=True)
    docs.mkdir(parents=True)
    answer = limits(client, {"workspace_roots": [str(repo), {"name": "notes", "path": str(docs)}]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["workspace_roots"] == [{"name": "repo", "path": str(repo.resolve())}, {"name": "notes", "path": str(docs.resolve())}]
    # 목록을 통째로 바꾼다 - 빼는 길이 이것이다
    assert limits(client, {"workspace_roots": [{"name": "notes", "path": str(docs)}]}).json()["workspace_roots"] == [
        {"name": "notes", "path": str(docs.resolve())}]
    for wrong, message in ((["relative/folder"], "Workspace roots must be absolute folder paths"),
                           ([Path(str(tmp_path)).anchor], "A drive root or your home folder cannot be a workspace root — choose a project folder"),
                           ("not a list", "workspace_roots must be a list of folders")):
        refused = limits(client, {"workspace_roots": wrong})
        assert refused.status_code == 400 and refused.json()["error"]["message"] == message, refused.text
    assert [root["name"] for root in tasks.get_connection(CONN)["allow"]["workspace_roots"]] == ["notes"]


@pytest.mark.parametrize("body", [None, {}, {"maxPermission": "edits"}, {"max_permission": "edits", "teams": ["review-team"]},
                                  {"max_permission": "edits", "can": {"chat_engine": True, "delegate": True}}])
def test_the_limits_body_holds_only_max_permission_and_workspace_roots(client, key, body):
    answer = limits(client, body)
    assert answer.status_code == 400, answer.text
    conn = tasks.get_connection(CONN)
    assert conn["allow"]["max_permission"] == "plan" and conn["allow"]["teams"] == [] and conn["can"]["delegate"] is False


def test_the_writes_change_only_their_allow_fields(client, key, root, tmp_path):
    """능력 · 종류 · 서비스 · 자동 수락 · 다른 허락 · 만든 때는 읽은 그대로다 - 이 길은 엔진 연결을 넓히는 다른 문이 아니다."""
    folder = tmp_path / "work" / "repo"
    folder.mkdir(parents=True)
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**conn, "service": "t3", "allow": {**conn["allow"], "agents": ["codex"], "workspace_roots": [str(folder)],
                                                                    "max_permission": "edits"}})
    before = connection_file(root)
    assert allow_team(client, "review-team").status_code == 200
    assert limits(client, {"max_permission": "plan"}).status_code == 200
    after = connection_file(root)
    assert after["allow"] == {**before["allow"], "teams": ["review-team"], "max_permission": "plan"}
    for field in ("schema", "id", "kind", "service", "transport", "can", "auto_accept", "created_at", "revoked_at"):
        assert after[field] == before[field], field
    assert [name for name, on in after["can"].items() if on] == ["chat_engine"]


# ── 엔진 연결이 없거나 철회됐다 ───────────────────────────────────────────────
def test_without_the_engine_connection_the_owner_is_told_to_run_setup(client, root):
    save_team("review-team", "Review team")
    for answer in (client.get("/api/engine/teams", headers=TOKEN), allow_team(client, "review-team"), limits(client, {"max_permission": "edits"})):
        assert answer.status_code == 409, answer.text
        assert answer.json()["error"] == {"code": "engine_not_configured", "message": NO_ENGINE, "hint": "Run nabla engine setup"}
    assert tasks.get_connection(CONN) is None                                   # 길이 연결을 대신 만들지 않는다


def test_a_revoked_engine_connection_is_not_brought_back(client, key):
    tasks.revoke_connection(CONN)
    for answer in (client.get("/api/engine/teams", headers=TOKEN), allow_team(client, "review-team")):
        assert answer.status_code == 409 and answer.json()["error"]["code"] == "conflict", answer.text
    assert tasks.get_connection(CONN)["revoked_at"] and tasks.get_connection(CONN)["allow"]["teams"] == []


# ── 사람의 문 ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["auto", "all"])
def test_with_approvals_on_only_a_browser_session_changes_the_engine_access(client, key, mode):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    for answer in (allow_team(client, "review-team"), limits(client, {"max_permission": "edits"})):
        assert answer.status_code == 403 and answer.json()["needs"] == "session", answer.text
    assert client.get("/api/engine/teams", headers=TOKEN).status_code == 200                   # 읽기는 토큰으로도 된다
    assert allow_team(client, "review-team", headers=session(client)).status_code == 200
    assert tasks.get_connection(CONN)["allow"]["teams"] == ["review-team"]


def test_a_session_only_refusal_from_the_connection_save_reads_as_needs_session(client, key, monkeypatch):
    """연결 저장의 세션 전용 거절(`tasks.SessionOnly`)은 연결 저장 라우트처럼 `needs: session` 403 이다 - 화면의 Unlock 흐름이 같다."""
    from backend import chat_engine_teams

    def refuse(*args, **kwargs):
        raise tasks.SessionOnly("Turn this on from a browser session in the Nabla web app")

    monkeypatch.setattr(chat_engine_teams, "set_allowed", refuse)
    monkeypatch.setattr(chat_engine_teams, "set_limits", refuse)
    for answer in (allow_team(client, "review-team"), limits(client, {"max_permission": "edits"})):
        assert answer.status_code == 403, answer.text
        assert answer.json() == {"detail": "Turn this on from a browser session in the Nabla web app", "needs": "session"}


# ── 겹친 저장(`tasks.edit_connection`) ─────────────────────────────────────────
def test_a_save_that_lands_between_read_and_write_is_kept(key):
    """읽은 뒤 쓰기 전에 다른 저장이 끼면 다시 읽어 다시 고친다 - 겹친 두 저장의 한쪽이 조용히 사라지지 않는다."""
    calls = []

    def add_review(doc):
        calls.append(list(doc["allow"]["teams"]))
        if len(calls) == 1:                    # 이 읽기와 쓰기 사이에 다른 저장(사람의 다른 창)이 끼었다
            other = tasks.get_connection(CONN)
            tasks.put_connection(CONN, {**other, "allow": {**other["allow"], "teams": ["research-scan"]}})
        return {**doc, "allow": {**doc["allow"], "teams": [*doc["allow"]["teams"], "review-team"]}}

    doc, wrote = tasks.edit_connection(CONN, add_review, session=False, said="test")
    assert wrote and calls == [[], ["research-scan"]]
    assert doc["allow"]["teams"] == ["research-scan", "review-team"]
    assert tasks.get_connection(CONN)["allow"]["teams"] == ["research-scan", "review-team"]


def test_a_connection_that_never_settles_is_a_conflict_and_nothing_is_lost(key, monkeypatch):
    monkeypatch.setattr(tasks, "EDIT_TRIES", 2)

    def racing(doc):
        other = tasks.get_connection(CONN)                    # 고칠 때마다 다른 저장이 먼저 끼어든다
        tasks.put_connection(CONN, {**other, "service": "t3" if other["service"] == "other" else "other"})
        return {**doc, "allow": {**doc["allow"], "teams": ["review-team"]}}

    with pytest.raises(tasks.Conflict, match="kept changing"):
        tasks.edit_connection(CONN, racing)
    conn = tasks.get_connection(CONN)
    assert conn["service"] == "other" and conn["allow"]["teams"] == []         # 끼어든 저장이 남고, 낡은 문서로 지은 고침은 쓰이지 않았다


def test_setup_repair_keeps_an_access_the_owner_withdrew_while_it_ran(key, monkeypatch):
    """R1 P1 - `nabla engine setup` 이 꺼진 능력을 다시 켜는 사이 사람이 팀 · 작업 폴더 허락을 거두면 그 거둠이 남는다. setup 은 앞서 읽은 문서 통째가 아니라
    지금 문서에 능력 하나만 고쳐 쓴다(`tasks.edit_connection`)."""
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**conn, "can": {**conn["can"], chat_engine.CAPABILITY: False},
                                "allow": {**conn["allow"], "teams": ["review-team"]}})
    real_put, landed = tasks.put_connection, []

    def owner_withdraws_first(conn_id, body, **kwargs):
        if not landed and conn_id == CONN:            # setup 이 읽은 뒤 쓰기 전에 사람의 다른 창이 허락을 거뒀다
            landed.append(True)
            now = tasks.get_connection(CONN)
            real_put(CONN, {**now, "allow": {**now["allow"], "teams": []}})
        return real_put(conn_id, body, **kwargs)

    monkeypatch.setattr(tasks, "put_connection", owner_withdraws_first)
    result = chat_engine.setup()
    assert "capability" in result["changed"] and landed
    after = tasks.get_connection(CONN)
    assert after["can"][chat_engine.CAPABILITY] is True
    assert after["allow"]["teams"] == []                                        # 거둔 허락이 되살아나지 않았다


def test_put_connection_with_a_stale_expectation_writes_nothing(key, root):
    seen = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**seen, "service": "t3"})
    before = connection_file(root)
    with pytest.raises(tasks.ConnectionChanged):
        tasks.put_connection(CONN, {**seen, "allow": {**seen["allow"], "teams": ["review-team"]}}, expect=seen)
    assert connection_file(root) == before


# ── `nabla engine teams` ───────────────────────────────────────────────────
class AppClient:
    """`cli_api.Client` 의 자리 - 같은 메서드로 이 앱을 주인의 토큰으로 부르고, 거절은 `cli_api.ApiError(status, detail)` 다(진짜 클라이언트와 같은 꼴)."""

    def __init__(self, client: TestClient):
        self.client = client
        self.calls: list[tuple[str, str, object]] = []

    def _call(self, method: str, path: str, body=None):
        self.calls.append((method, path, body))
        answer = self.client.request(method, path, headers=TOKEN, **({} if body is None else {"json": body}))
        if answer.status_code >= 400:
            raise cli_api.ApiError(answer.status_code, str(answer.json().get("detail")))
        return answer.json()

    def get(self, path: str):
        return self._call("GET", path)

    def put(self, path: str, body):
        return self._call("PUT", path, body)

    def close(self) -> None:
        pass


@pytest.fixture
def nabla(client, monkeypatch, capsys):
    """`nabla …` 를 이 앱에 대고 돌린다 - (종료 코드, 표준 출력, 표준 오류)."""
    fake = AppClient(client)
    monkeypatch.setattr(cli_api, "Client", lambda *args, **kwargs: fake)

    def run(*argv: str):
        code = cli.main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    run.calls = fake.calls
    return run


def test_the_cli_lists_allows_denies_and_limits_through_the_owner_routes(nabla, key, root, tmp_path):
    code, out, err = nabla("engine", "teams")
    assert code == 0, err
    assert out.splitlines() == [LIST_HEAD, "  -        research-scan  Research scan", "  -        review-team    Review team", "",
                                "Highest permission chat agents can ask for: plan",
                                "Workspace roots: none (chat agents can ask only for runs without a workspace)"]

    code, out, err = nabla("engine", "teams", "allow", "review-team", "no-such-team")
    assert code == 1
    assert out.splitlines() == ["✓ review-team: chat agents can request runs"]
    assert err.splitlines() == ["✗ no-such-team: Nabla has no saved team with this id"]
    assert tasks.get_connection(CONN)["allow"]["teams"] == ["review-team"]

    code, out, err = nabla("engine", "teams", "limit", "--max-permission", "edits")
    assert (code, out.strip()) == (0, "✓ Highest permission chat agents can ask for: edits"), err
    code, out, err = nabla("engine", "teams", "list")
    assert code == 0 and "  allowed  review-team    Review team" in out.splitlines()
    assert "Highest permission chat agents can ask for: edits" in out

    code, out, err = nabla("engine", "teams", "deny", "review-team")
    assert (code, out.strip()) == (0, "✓ review-team: chat agents can no longer request runs"), err
    assert tasks.get_connection(CONN)["allow"]["teams"] == []
    assert [(method, path) for method, path, _ in nabla.calls if method == "PUT"] == [
        ("PUT", "/api/engine/teams/review-team"), ("PUT", "/api/engine/teams/no-such-team"), ("PUT", "/api/engine/team-limits"),
        ("PUT", "/api/engine/teams/review-team")]

    code, out, err = nabla("engine", "teams", "--json")
    assert code == 0 and json.loads(out)["max_permission"] == "edits"
    # 열쇠 · 토큰은 어디에도 찍히지 않는다
    everything = out + err
    assert key not in everything and TEST_API_TOKEN not in everything


def test_the_cli_never_offers_full_and_reports_a_refused_write(nabla, key, capsys):
    with pytest.raises(SystemExit) as exit_:
        nabla("engine", "teams", "limit", "--max-permission", "full")
    assert exit_.value.code == 2
    assert "invalid choice: 'full' (choose from plan, edits)" in capsys.readouterr().err
    assert not [call for call in nabla.calls if call[0] == "PUT"]
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    code, out, err = nabla("engine", "teams", "allow", "review-team")
    assert code == 1 and out == ""
    assert err.strip() == "✗ review-team: Approvals are enabled — allow this action in the Nabla web app using a browser session"
    assert tasks.get_connection(CONN)["allow"]["teams"] == []


def test_the_cli_says_when_the_engine_or_the_server_is_missing(nabla, root, monkeypatch, capsys):
    code, out, err = nabla("engine", "teams")
    assert (code, out) == (1, "") and err.strip() == f"✗ {NO_ENGINE}"

    class Offline:
        def get(self, path):
            raise cli_api.ServerUnavailable("Nabla server is not reachable at http://127.0.0.1:1")

        def put(self, path, body):
            return self.get(path)

        def close(self):
            pass

    monkeypatch.setattr(cli_api, "Client", lambda *args, **kwargs: Offline())
    code = cli.main(["engine", "teams", "allow", "review-team"])
    captured = capsys.readouterr()
    assert code == 2 and captured.err.strip() == "✗ Nabla server is not reachable at http://127.0.0.1:1 — start Nabla first"


def test_old_engine_routes_share_the_owner_and_connection_permissions(client, key):
    path = "/api/engine/squads/review-team"
    answer = client.put(path, headers=TOKEN, json={"allowed": True})
    assert answer.status_code == 200
    assert answer.headers["deprecation"]
    assert "/api/engine/teams/review-team" in answer.headers["link"]
    assert [r["id"] for r in answer.json()["squads"] if r["allowed"]] == ["review-team"]
    old = f"/api/connections/{CONN}/engine/squads"
    answer = client.get(old, headers={connection_keys.HEADER: key})
    assert answer.status_code == 200
    assert f"/api/connections/{CONN}/engine/teams" in answer.headers["link"]
    assert [r["id"] for r in answer.json()["squads"]] == engine_list(client, key) == ["review-team"]
    assert client.get(old).status_code in (401, 403)
