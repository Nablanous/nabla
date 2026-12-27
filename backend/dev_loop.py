"""dev loop(D629) — 연결(이 PC 의 에이전트 · 원격 봇)이 Nabla 에 등록된 프로젝트를 읽고 더하고 worktree 를 만드는 서버 쪽 판정 한 곳.

MCP 도구 넷(`project_list` · `project_get` · `project_add` · `worktree_create`, `backend/mcp/project_tools.py`)과 그 연결 범위 라우트(`backend/dev_loop_api.py`,
`/api/connections/{conn_id}/projects*` · `…/worktrees`)가 이 모듈을 부른다. 사람의 화면 · CLI 가 쓰는 **같은 서비스 함수**(`projects.list_projects` · `projects.get_project` ·
`project_add.ProjectAddManager.start` · `worktrees.create_worktree`)를 부르되(workspace PRD §12 - 동등은 손이지 권한이 아니다), 연결에게 주는 것은 좁다.

- 능력 `dev_loop`(`groups.CAPABILITIES`, 기본 꺼짐 · local · personal · 켜기는 브라우저 세션만 - `tasks.SESSION_ONLY_CAPABILITIES`)이 켜진 연결만 지난다(`connection`).
- 프로젝트 보기는 에이전트 청중용(`project_view`) - 준비 명령(argv) · 가져오기 정책 · 숨김 같은 사람의 설정은 빼고 id · 이름 · 기본 브랜치 · 원격 · 체크아웃 · worktree 뿌리 ·
  자율 단계 · 한도만 준다(PRD §12 의 청중 규칙 - 계정 · 자격 경로 · argv 가 없다). 숨긴 프로젝트는 목록에 없다.
- 더하기는 `local` · `url` · `github` 소스뿐이다. GitHub 저장소 만들기(`create_github`) · 준비 명령 · worktree 뿌리 설정은 받지 않는다(사람의 브라우저 세션만 - `projects_api`).
  잡은 시작한 연결만 읽는다(다른 연결의 잡은 없는 것과 같은 404).
- worktree 는 새 브랜치 하나다(`detached` · `clone` 선택은 연결에게 없다). 만들기는 배경 스레드에서 돌고 라우트는 `WORKTREE_WAIT` 초까지만 기다린다 - 넘으면 `status: creating`(202)을
  주고 같은 `request_id` 의 다음 호출이 이어 기다린다. 원장의 `created_by.connection` 에 만든 연결이 적힌다.
- 같은 `request_id` 는 같은 일이다(멱등 - 다른 도구들과 같은 규칙). 더하기는 그 잡을, worktree 는 그 결과(또는 아직 만드는 중)를 돌려주고, 같은 request_id 에 다른 본문이면 409 다.
- 감사(D594): worktree 만들기의 `worktree.created` 행에 `origin`(`via: mcp` · 연결)을 실어 그 연결의 MCP 조작으로 선다(`audit.bind_origin`). 도구 호출 자체는 다리가 `mcp.call` 로 적는다.

멱등 기록 · 잡의 주인 · 만드는 중인 worktree 는 앱 하나의 메모리(`Store`, `app.state.dev_loop`)다 - 프로젝트 잡의 기록(`ProjectAddManager`)과 같은 수명이다. 오류 문장은 영어 고정이고
요청의 값을 되비추지 않는다.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from backend import audit, project_add, projects, tasks, worktrees

CAPABILITY = "dev_loop"
WORKTREE_WAIT = 20.0            # 초 - 라우트가 worktree 만들기를 기다리는 상한. 넘으면 `creating` 을 답하고 다음 호출이 이어 기다린다
JOBS_PER_CONNECTION = 3         # 연결 하나가 동시에 돌릴 수 있는 프로젝트 더하기 잡
RETAINED = 200                  # 앱 하나가 기억하는 멱등 기록(request_id)의 상한 - 넘으면 끝난 것부터 잊는다
SOURCES = ("local", "url", "github")
TERMINAL = ("completed", "failed", "cancelled")
POLL_AFTER = 2                  # 초 - 돌고 있는 잡을 다시 읽기까지
CREATING_POLL_AFTER = 5         # 초 - `creating` 뒤 같은 request_id 로 다시 묻기까지

NOT_ENABLED = "This connection is not allowed to use the dev loop. Turn on Dev loop for it in Nabla (Settings › Agent access)"
REVOKED = "This connection was revoked in Nabla"
NO_CONNECTION = "Connection not found. Create it in Nabla first (nabla connections add)"
REQUEST_REUSED = "This request_id was already used for a different request. Use a new request_id"
STARTING = "This request_id is being started by another call. Call again in a moment with the same request_id"
JOB_NOT_FOUND = "Project job not found"
PROJECT_NOT_FOUND = "Project not found. Call project_list for the projects Nabla knows"
TOO_MANY_JOBS = f"This connection already has {JOBS_PER_CONNECTION} project jobs running. Wait for one to finish"
NOTE = ("Local paths are shown as your workspace names or <home>. Use project_id with project_get, worktree_create and the nabla CLI. "
        "Setup commands and other owner settings are not shown")
CREATING_NOTE = "Nabla is still creating the worktree. Call worktree_create again with the same request_id and arguments to get it"
RUNNING_NOTE = "Nabla is still adding the project. Call project_add again with the same request_id and arguments to follow it"

_ADD_FIELDS = ("request_id", "source", "path", "url", "repository", "name", "default_branch", "initialize")
_WORKTREE_FIELDS = ("request_id", "project", "branch", "base")
_STARTING = object()            # 같은 request_id 의 더하기가 지금 시작되는 중이라는 표지(잠금 밖에서 `adder.start` 를 기다리는 동안)


# ── 연결 ──────────────────────────────────────────────────────────────────────────────────
def connection(conn_id: Any) -> dict[str, Any]:
    """dev loop 를 쓸 수 있는 연결 — 없으면 404, 철회됐거나 `dev_loop` 를 쓸 수 없으면 403(`capability_on` — `can` 이 참이고 그 종류가 켤 수 있는 능력). `chat_operate.connection` 과 같은 꼴."""
    from backend import connection_capabilities as groups

    if not tasks.valid_connection_id(conn_id):
        raise tasks.NotFound(NO_CONNECTION)
    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise tasks.NotFound(NO_CONNECTION)
    if conn.get("revoked_at"):
        raise tasks.Forbidden(REVOKED)
    if not groups.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
        raise tasks.Forbidden(NOT_ENABLED)
    return conn


def audit_origin(conn: dict[str, Any]) -> dict[str, Any]:
    """이 연결이 MCP 로 한 일의 감사 출처(D594) — `{via: "mcp", connection, service}`. `audit.bind_origin` 이 글자 칸만 싣는다."""
    return {"via": "mcp", "connection": str(conn.get("id") or "")[:80], "service": str(conn.get("service") or "")[:80]}


# ── 멱등 기록(앱 하나의 메모리) ───────────────────────────────────────────────────────────────
@dataclass
class Pending:
    """만드는 중인(또는 끝난) worktree 하나 - 같은 request_id 의 호출이 같은 것을 기다린다."""
    connection: str
    signature: str
    done: threading.Event = field(default_factory=threading.Event)
    result: Optional[dict] = None
    error: Optional[BaseException] = None
    started_at: float = field(default_factory=time.monotonic)


class Store:
    """연결의 request_id → 잡 · worktree. 앱 하나에 하나(`store(app)`)라 시험의 앱마다 비어 있다."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.add_jobs: dict[tuple[str, str], Any] = {}        # (연결, request_id) → job_id 또는 `_STARTING`
        self.job_owner: dict[str, str] = {}                    # job_id → 연결
        self.worktrees: dict[tuple[str, str], Pending] = {}   # (연결, request_id) → 만드는 중 · 끝난 worktree

    def trim(self, adder: Any) -> None:
        """기록이 `RETAINED` 를 넘으면 끝난 것부터 잊는다(잠금 안에서 부른다). 돌고 있는 것은 잊지 않는다."""
        if len(self.add_jobs) > RETAINED:
            for key, job_id in list(self.add_jobs.items()):
                if len(self.add_jobs) <= RETAINED:
                    break
                if job_id is _STARTING or _job_status(adder, job_id) not in TERMINAL:
                    continue
                del self.add_jobs[key]
                self.job_owner.pop(job_id, None)
        if len(self.worktrees) > RETAINED:
            for key, pending in sorted(self.worktrees.items(), key=lambda item: item[1].started_at):
                if len(self.worktrees) <= RETAINED:
                    break
                if pending.done.is_set():
                    del self.worktrees[key]


_STORE_LOCK = threading.Lock()


def store(app: Any) -> Store:
    """앱의 기록 - 처음 부를 때 만든다(`app.state.dev_loop`)."""
    with _STORE_LOCK:
        found = getattr(app.state, "dev_loop", None)
        if not isinstance(found, Store):
            found = Store()
            app.state.dev_loop = found
        return found


def _job_status(adder: Any, job_id: str) -> Optional[str]:
    try:
        return adder.get(job_id).get("status")
    except KeyError:
        return None


# ── 입력 ──────────────────────────────────────────────────────────────────────────────────
def _only(body: Any, fields: tuple[str, ...], required: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise tasks.Invalid("The body must be a JSON object")
    if set(body) - set(fields):
        raise tasks.Invalid("The body holds " + ", ".join(fields))
    missing = [name for name in required if body.get(name) in (None, "")]
    if missing:
        raise tasks.Invalid("The body needs " + ", ".join(missing))
    return body


def _request_id(value: Any) -> str:
    if not isinstance(value, str) or not tasks._REQUEST_ID.fullmatch(value):
        raise tasks.Invalid("request_id must be 1-128 letters, digits, hyphens or underscores")
    return value


def _text(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise tasks.Invalid(f"{name} must be text of at most {limit} characters")
    return value.strip()


def _optional_text(body: dict[str, Any], name: str, limit: int) -> Optional[str]:
    return None if body.get(name) is None else _text(body[name], name, limit)


# ── 보기(에이전트 청중) ─────────────────────────────────────────────────────────────────────
def project_view(row: Any) -> dict[str, Any]:
    """등록부의 한 행 → 연결에게 주는 보기. 준비 명령(argv) · 가져오기 · 숨김 · 포함 규칙은 주인의 설정이라 없다. 칸은 허용 목록이라 등록부가 늘어도 여기서 넓어지지 않는다."""
    row = row if isinstance(row, dict) else {}
    autonomy = row.get("autonomy") if isinstance(row.get("autonomy"), dict) else {}
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    return {"project_id": row.get("project_id"), "project_key": row.get("project_key"), "name": row.get("name"),
            "default_branch": row.get("default_branch"), "remote": row.get("remote", "origin"),
            "clones": [{"repo_id": c.get("repo_id"), "path": c.get("path")} for c in row.get("clones") or [] if isinstance(c, dict)],
            "worktree_root": row.get("worktree_root"), "github_status": row.get("github_status") is True,
            "pull_requests": row.get("pull_requests"),
            "autonomy": {"stage": autonomy.get("stage"), "paused": autonomy.get("paused") is True},
            "limits": {"max_worktrees": limits.get("max_worktrees"), "min_free_gb": limits.get("min_free_gb")}}


def job_view(job: dict[str, Any]) -> dict[str, Any]:
    """프로젝트 더하기 잡 → 연결에게 주는 보기. 끝났으면 `project` 가 등록된 프로젝트다. GitHub 저장소 만들기는 연결에게 없어 그 칸(`external_repository`)이 없다."""
    status = job.get("status")
    project = job.get("project")
    return {"job_id": job.get("job_id"), "status": status, "stage": job.get("stage"), "progress": job.get("progress"),
            "source": job.get("source"), "path": job.get("path"),
            "project": project_view(project) if isinstance(project, dict) else None,
            "error": job.get("error"), "cleanup": job.get("cleanup"),
            "poll_after_seconds": 0 if status in TERMINAL else POLL_AFTER}


def worktree_view(row: dict[str, Any]) -> dict[str, Any]:
    """worktree 원장의 한 행 → 연결에게 주는 보기. 임대 · 소유 프로세스 · 진행 사건은 운영 정보라 없다."""
    setup = row.get("setup") if isinstance(row.get("setup"), dict) else {}
    return {"status": "created", "worktree_id": row.get("worktree_id"), "project_id": row.get("project_id"), "repo_id": row.get("repo_id"),
            "branch": row.get("branch"), "base": row.get("base"), "path": row.get("path"), "state": row.get("state"),
            "setup": {"status": setup.get("status"), "reason": setup.get("reason")}, "warnings": list(row.get("warnings") or []),
            "created_at": row.get("created_at"), "created_by": row.get("created_by")}


# ── 프로젝트 읽기 ───────────────────────────────────────────────────────────────────────────
def _project_error(exc: projects.ProjectError) -> tasks.TaskError:
    text = str(exc)
    if text.startswith("Project not found;"):
        return tasks.NotFound(PROJECT_NOT_FOUND)
    if text.startswith("Project registry"):
        return tasks.Conflict(text)
    return tasks.Invalid(text)


def list_projects(conn: dict[str, Any]) -> dict[str, Any]:
    """`project_list` — 숨기지 않은 프로젝트 전부, 등록부의 순서."""
    try:
        rows = projects.list_projects()
    except projects.ProjectError as exc:
        raise _project_error(exc) from None
    return {"projects": [project_view(row) for row in rows], "count": len(rows), "note": NOTE}


def get_project(conn: dict[str, Any], ref: Any) -> dict[str, Any]:
    """`project_get` — project_id 또는 이름 하나(이름이 둘 이상이면 400)."""
    ref = _text(ref, "project", 200)
    if ref in (".", ".."):
        raise tasks.NotFound(PROJECT_NOT_FOUND)
    try:
        row = projects.get_project(ref)
    except projects.ProjectError as exc:
        raise _project_error(exc) from None
    return {**project_view(row), "note": NOTE}


# ── 프로젝트 더하기 ─────────────────────────────────────────────────────────────────────────
def add_payload(body: Any) -> tuple[str, dict[str, Any]]:
    """연결의 본문 → (request_id, `ProjectAddManager.start` 의 본문 - `adder` 가 그 기록이다). 소스는 셋뿐이고 사람만의 칸(GitHub 만들기 · 준비 명령 · worktree 뿌리 · 숨김)은 받지 않는다."""
    body = _only(body, _ADD_FIELDS, ("request_id", "source", "path"))
    request_id = _request_id(body["request_id"])
    source = body["source"]
    if source not in SOURCES:
        raise tasks.Invalid("source must be local, url or github")
    payload: dict[str, Any] = {"source": source, "path": _text(body["path"], "path", 1024)}
    url, repository = _optional_text(body, "url", 2048), _optional_text(body, "repository", 140)
    if source == "url" and url is None:
        raise tasks.Invalid("source url needs url, the address of the repository to clone")
    if source == "github" and repository is None:
        raise tasks.Invalid("source github needs repository, as owner/name")
    if (url is not None and source != "url") or (repository is not None and source != "github"):
        raise tasks.Invalid("url goes with source url and repository with source github")
    if url is not None:
        payload["url"] = url
    if repository is not None:
        payload["repository"] = repository
    for name, limit in (("name", 200), ("default_branch", 240)):
        value = _optional_text(body, name, limit)
        if value is not None:
            payload[name] = value
    if body.get("initialize") is not None:
        if type(body["initialize"]) is not bool:
            raise tasks.Invalid("initialize must be true or false")
        if body["initialize"] and source != "local":
            raise tasks.Invalid("initialize is only for a local folder that is not a git repository yet")
        payload["initialize"] = body["initialize"]
    return request_id, payload


def owned_job(conn: dict[str, Any], job_id: Any, adder: Any, records: Store) -> dict[str, Any]:
    """이 연결이 시작한 잡 — 다른 연결의 잡 · 모르는 잡 · 꼴이 틀린 id 는 같은 404 다."""
    if not isinstance(job_id, str) or len(job_id) != 32 or not all(c in "0123456789abcdef" for c in job_id):
        raise tasks.NotFound(JOB_NOT_FOUND)
    with records.lock:
        owner = records.job_owner.get(job_id)
    if owner != conn.get("id"):
        raise tasks.NotFound(JOB_NOT_FOUND)
    try:
        return adder.get(job_id)
    except KeyError:
        raise tasks.NotFound(JOB_NOT_FOUND) from None


async def add_project(conn: dict[str, Any], body: Any, adder: Any, records: Store) -> dict[str, Any]:
    """`project_add` — 같은 request_id 의 같은 요청은 처음 시작한 잡이다. 잡은 `ProjectAddManager` 가 배경에서 돌리고 이 함수는 바로 돌아온다(`job_view` 의 `poll_after_seconds`)."""
    request_id, payload = add_payload(body)
    conn_id = str(conn["id"])
    key = (conn_id, request_id)
    with records.lock:
        known = records.add_jobs.get(key)
        if known is None:
            running = sum(1 for job_id, owner in records.job_owner.items()
                          if owner == conn_id and _job_status(adder, job_id) not in TERMINAL)
            if running >= JOBS_PER_CONNECTION:
                raise tasks.Conflict(TOO_MANY_JOBS)
            records.add_jobs[key] = _STARTING
    if known is _STARTING:
        raise tasks.Conflict(STARTING)
    if known is not None:
        return job_view(owned_job(conn, known, adder, records))
    token = audit.bind_origin(audit_origin(conn))
    try:
        job = await adder.start(payload)
    except (project_add.ProjectAddError, projects.ProjectError) as exc:
        with records.lock:
            records.add_jobs.pop(key, None)
        raise tasks.Invalid(str(exc)) from None
    except BaseException:
        with records.lock:
            records.add_jobs.pop(key, None)
        raise
    finally:
        audit.reset_origin(token)
    with records.lock:
        records.add_jobs[key] = job["job_id"]
        records.job_owner[job["job_id"]] = conn_id
        records.trim(adder)
    return job_view(job)


def get_job(conn: dict[str, Any], job_id: Any, adder: Any, records: Store) -> dict[str, Any]:
    """`project_add` 의 뒤따르기 — 이 연결이 시작한 잡의 지금 상태."""
    return job_view(owned_job(conn, job_id, adder, records))


# ── worktree 만들기 ─────────────────────────────────────────────────────────────────────────
def worktree_request(body: Any) -> tuple[str, str, Optional[str], Optional[str]]:
    """연결의 본문 → (request_id, 프로젝트 참조, 브랜치, 기준). 브랜치 · 기준의 규칙은 `worktrees.create_worktree` 가 다시 잰다(`topic/short-name`, 보호 브랜치 거절)."""
    body = _only(body, _WORKTREE_FIELDS, ("request_id", "project"))
    request_id = _request_id(body["request_id"])
    project = _text(body["project"], "project", 200)
    if project in (".", ".."):
        raise tasks.NotFound(PROJECT_NOT_FOUND)
    return request_id, project, _optional_text(body, "branch", 240), _optional_text(body, "base", 240)


def _make(pending: Pending, conn: dict[str, Any], project: str, branch: Optional[str], base: Optional[str]) -> None:
    """배경 스레드 — 사람 · CLI 와 같은 `worktrees.create_worktree`. 어떤 실패든 결과로 보관해 라우트(와 같은 request_id 의 다음 호출)가 그대로 답한다."""
    token = audit.bind_origin(audit_origin(conn))
    try:
        pending.result = worktrees.create_worktree(project, branch=branch, base=base, connection=str(conn["id"]))
    except BaseException as exc:  # noqa: BLE001 - 스레드에서 새면 아무도 답을 못 받는다
        pending.error = exc
    finally:
        audit.reset_origin(token)
        pending.done.set()


def start_worktree(conn: dict[str, Any], body: Any, records: Store) -> Pending:
    """`worktree_create` — 같은 request_id · 같은 본문은 같은 만들기다(끝났으면 그 결과). 새 요청이면 배경 스레드를 띄운다. 기다리는 것은 라우트의 몫(`outcome`)."""
    request_id, project, branch, base = worktree_request(body)
    try:
        projects.get_project(project)                      # 없는 · 모호한 프로젝트는 스레드를 띄우기 전에 그 문장으로 끝낸다(404 · 400)
    except projects.ProjectError as exc:
        raise _project_error(exc) from None
    conn_id = str(conn["id"])
    signature = json.dumps([project, branch, base])
    with records.lock:
        pending = records.worktrees.get((conn_id, request_id))
        fresh = pending is None
        if fresh:
            pending = Pending(conn_id, signature)
            records.worktrees[(conn_id, request_id)] = pending
            records.trim(None)
    if not fresh and pending.signature != signature:
        raise tasks.Conflict(REQUEST_REUSED)
    if fresh:
        threading.Thread(target=_make, args=(pending, conn, project, branch, base), daemon=True,
                         name=f"nabla-dev-loop-worktree-{request_id[:16]}").start()
    return pending


def outcome(pending: Pending, request_id: str) -> tuple[int, dict[str, Any]]:
    """기다린 뒤의 답 — 아직이면 202 `creating`, 실패면 그 예외를 다시 낸다(라우트가 상태로 옮긴다), 됐으면 200 의 worktree 보기."""
    if not pending.done.is_set():
        return 202, {"status": "creating", "request_id": request_id, "poll_after_seconds": CREATING_POLL_AFTER, "note": CREATING_NOTE}
    if pending.error is not None:
        raise pending.error
    return 200, worktree_view(pending.result or {})
