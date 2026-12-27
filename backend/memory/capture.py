"""run 끝 에피소드 자동 저장(D717) — 끝난 run 하나를 모델 호출 없이 한 항목의 있었던 일(`episodic`)로 정제해 과제 기억에 남긴다.

러너(`TeamRunner._capture_episode`)가 run.json 을 쓴 뒤 한 번 부른다 — 팀 · 에이전트 하나 · 단발 실행이 모두 같은 길이다. 같은 run 기록이면
같은 글이 나온다(결정론): 질문 · 최종 결과(요약 절이 있으면 그 절) · 결정 줄 · git 이 잰 바뀐 파일만 싣고 run id · 시각 · 소요 시간은 싣지 않는다.
그래서 같은 팀이 같은 일을 같은 결과로 다시 하면 저장소의 중복 합치기(`MemoryStore._duplicate`)가 한 항목에 출처를 더한다. Routine 의 회차도 같은 길이다 — 답이 보고 · 상태 · 제안을
담은 JSON 이면 그 보고의 제목과 글만 싣는다(`answer`, D770).

**무엇을 거르나**(앞에서부터, `draft` · `save`).
- 설정 `capture` 가 꺼졌다(`config/memory-settings.json`, 기본 켜짐).
- run 이 `completed` 가 아니다 — 실패 · 중지 · 예산 중단 · 검증 미통과는 잡음이다. mock 어댑터로 돈 run(`mock_run`)도 아니다.
- Chat 대화의 차례다(`chat_session_id`) — 대화 자체가 기록이고, 공유 세션(D582)의 차례는 그 세션의 모든 사람이 읽는다. Del 의 설계 턴도 아니다.
  에피소드 정제 run(D718, `origin.kind` 가 `memory_curator`)도 아니다 — 정제의 답은 있었던 일이 아니다.
- 결과가 비었거나 짧다(`MIN_RESULT_CHARS`), 또는 짧은 결과 전체가 오류 · 재시도 · 거절 문장이다(`_NOISE`).
- DLP(`dlp.scrub`)가 가린 뒤에도 무엇이 남거나 비밀이 많은 글이다. 프롬프트 주입 글꼴(`models.injection_suspect`)이 든 글이다.
- 이 run(또는 이어받은 앞 run)의 에이전트가 허락을 받아 사람이 잠근 기억을 읽었다(`MemoryStore.opened_locked`, D785) — 그 글이 답에 섞였을 수 있고, 저장한 에피소드는 잠겨 있지 않다.
- 같은 열쇠에 거의 같은 에피소드가 이미 있다(`NEAR_DUPLICATE`, 낱말 겹침) — 똑같은 글은 저장소가 합친다.

같은 열쇠의 자동 에피소드는 `KEY_CAP` 개까지다. 찼으면 가장 오래 쓰이지 않은 것을 폐기하고 새 일을 남긴다 — 바쁜 프로젝트의 기억이 옛일에서 멈추지 않는다.

**어디에 쓰나 — 경계.** 과제 범위 하나, 열쇠는 이 run 이 묶인 것 가운데 가장 넓게 나누는 것이다(`target` — 프로젝트 `project:` › 저장된 팀 `team:` ›
위임 Task `task_…` › 이 run `run:`). 프로젝트가 먼저인 까닭(D770): 팀이 한 일은 그 프로젝트의 다른 세션도 알아야 하고, 같은 팀의 다음 run 도 그 프로젝트에서 돌면 함께 읽는다. 호출자는 노드의 호출자와 같은 꼴의 에이전트(`Caller.promotion` — 출처만 `run_promotion`)라 정책이 같다: 후보(`inferred`)로
쓰이고, 컨텍스트 열쇠에는 run 의 주인이 찍히며(D715), 회사(조직)에 배정된 프로젝트의 run 은 요금제와 상관없이 그 자리가 찍힌다(D564 · D787). 개인 범위에는 쓰지 않는다. 후보라 쓰이지 않으면
쇠퇴가 치운다(`DECAY_INFERRED`). 멱등 키(`auto-capture:<run id>`)가 같은 run 의 두 번째 저장을 막는다.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Optional

import sqlalchemy as sa

from backend import swarm
from backend.db import memory_entries as E
from backend.db import memory_revisions as R
from backend.memory import contexts, dlp, policy, revisions
from backend.memory.graph import _terms
from backend.memory.models import Caller, WriteRequest, checked_request, injection_suspect, normalize, valid_task_id
from backend.memory.store import _db_errors

_log = logging.getLogger("nabla.memory")

#: 자동 저장의 쓴 쪽 — 로스터 id(`^[a-z][a-z0-9_-]*$`)와 겹치지 않는 꼴이다. 에이전트 · 연결은 이 쓴 쪽의 후보를 지우지 못한다(`can_forget` 은 자기 것만)
AGENT_ID = "nabla:run-capture"
CHAT_AGENT_ID = "nabla:chat-capture"
TAG = "auto-capture"
TAGS = (TAG, "run-episode")
CHAT_TAGS = (TAG, "chat-episode")
#: 에이전트가 골라 쓴 사실(기본 0.5)보다 낮다 — 꾸러미 · 검색에서 뒤에 선다
IMPORTANCE = 0.3
MIN_RESULT_CHARS = 40
#: 이보다 긴 결과는 오류 문장으로 시작해도 잡음으로 보지 않는다(오류를 고친 이야기일 수 있다)
NOISE_CHARS = 400
QUERY_CHARS = 300
RESULT_CHARS = 1500
LABEL_CHARS = 80
DECISIONS_MAX = 5
DECISION_CHARS = 200
FILES_MAX = 20
NEAR_DUPLICATE = 0.9
POOL = 50
KEY_CAP = 200

# 건너뛴 까닭 · 결과(로그와 시험이 읽는다)
OFF, STATUS, MOCK, CHAT, DESIGN, CURATOR, EXAM, LOCKED = "off", "status", "mock", "chat", "design", "curator", "exam", "locked"
EMPTY, NOISE, SECRET, INJECTION, DUPLICATE, FULL = "empty", "noise", "secret", "injection", "duplicate", "full"
READY, SAVED, MERGED = "ready", "saved", "merged"

_WS = re.compile(r"[ \t]+")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SUMMARY = re.compile(r"(?i)\b(?:summary|tl;?dr|conclusions?|results?|outcome)\b|요약|결론|결과")
_DECISION_HEAD = re.compile(r"(?i)\bdecisions?\b|결정")
_DECISION_LINE = re.compile(r"(?i)^\s*(?:[-*•]\s+)?(?:\*\*)?(?:decision|decided|결정(?:\s*사항)?)(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.+)$")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$")
#: 웹 주소가 아닌 링크 — 파일과 대화를 가리키는 자리다. 이 컴퓨터에서만 통하고, DLP 가 가리면 `[a.md](fil<path>…` 같은 부스러기가 된다
_LOCAL_LINK = re.compile(r"!?\[([^\[\]\n]{1,300})\]\((?!https?://)(?:<[^>\n]*>|[^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)")
_NOISE = re.compile(
    r"(?is)^\W*(?:error|exception|traceback|fatal|failed|failure|timed?\s*out|timeout|rate[\s-]*limit(?:ed)?|too many requests|(?:http\s*)?(?:429|5\d\d)\s*(?:error|too many|internal|service|bad gateway|gateway)"
    r"|internal server error|service unavailable|overloaded|retry(?:ing)?|please try again|i'?m sorry|sorry,|i (?:can ?not|can'?t|am unable|'m unable)"
    r"|unable to|no (?:output|response)|오류|에러|실패|시간\s*초과|죄송|다시\s*시도)"
    r"|^\s*\{\s*\"(?:error|detail)\"")


@dataclass(frozen=True)
class Draft:
    """정제한 에피소드 — `body` 가 None 이면 `reason` 이 건너뛴 까닭이다. `redacted` 는 DLP 가 가린 종류(값은 없다)."""
    body: Optional[str]
    reason: str
    redacted: tuple[str, ...] = ()


def _squash(text: str) -> str:
    """줄마다 앞뒤 공백 · 겹친 공백을 접고 빈 줄이 이어지면 하나만 둔다."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _WS.sub(" ", line).strip()
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _named(text: Any) -> str:
    """이 컴퓨터의 자리를 가리키는 링크를 그 이름으로 읽은 글 — 웹 링크는 출처라 그대로 둔다."""
    return _LOCAL_LINK.sub(r"\1", str(text or ""))


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    space = max(head.rfind(" "), head.rfind("\n"))
    return (head[:space] if space > limit * 0.6 else head).rstrip() + "…"


def _one_line(text: Any, limit: int) -> str:
    return _cut(" ".join(str(text or "").split()), limit)


def _section(text: str, title: re.Pattern[str]) -> Optional[str]:
    """제목이 `title` 에 맞는 첫 마크다운 절의 본문 — 같은 깊이 이상의 다음 제목에서 끝난다. 없거나 비었으면 None."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        m = _HEADING.match(line.strip())
        if m is None or not title.search(m.group(2)):
            continue
        level, body = len(m.group(1)), []
        for rest in lines[i + 1:]:
            n = _HEADING.match(rest.strip())
            if n is not None and len(n.group(1)) <= level:
                break
            body.append(rest)
        found = "\n".join(body).strip()
        return found or None
    return None


def answer(final: Any) -> str:
    """run 의 답 — Routine 이 마무리로 내는 JSON(보고 · 다음 회차의 상태 · 제안)이면 사람이 읽는 보고의 제목과 글만, 아니면 그대로다."""
    text = str(final or "")
    if '"report"' not in text:
        return text
    from backend.executor.output_parser import extract_last_json

    found = extract_last_json(text, prefer_keys=["report"])
    report = found.get("report") if isinstance(found, dict) else None
    parts = [report[key].strip() for key in ("title", "body") if isinstance(report.get(key), str)] if isinstance(report, dict) else []
    return "\n\n".join(part for part in parts if part) or text


def result_text(final: Any) -> str:
    """에피소드의 결과 — 최종 결과에 요약 · 결론 절이 있으면 그 절, 없으면 처음부터 `RESULT_CHARS` 자."""
    final = str(final or "")
    return _cut(_squash(_section(final, _SUMMARY) or final), RESULT_CHARS)


def decisions(final: Any) -> list[str]:
    """결정 줄 — `Decision:` · `결정:` 으로 시작하는 줄과 제목이 결정인 절의 글머리. 같은 줄은 한 번, `DECISIONS_MAX` 개까지."""
    final = str(final or "")
    found: list[str] = []
    section = _section(final, _DECISION_HEAD)
    if section:
        found += [m.group(1) for line in section.split("\n") if (m := _BULLET.match(line))]
    found += [m.group(1) for line in final.split("\n") if (m := _DECISION_LINE.match(line))]
    out: list[str] = []
    for item in found:
        item = _one_line(item.strip("* "), DECISION_CHARS)
        if item and item not in out:
            out.append(item)
    return out[:DECISIONS_MAX]


def is_noise(final: Any) -> bool:
    """짧은 결과 전체가 오류 · 재시도 · 거절 문장인가 — 긴 결과는 오류로 시작해도 잡음이 아니다."""
    text = str(final or "").strip()
    return len(text) <= NOISE_CHARS and _NOISE.search(text) is not None


def _label(structure: Any) -> str:
    meta = (structure or {}).get("meta") if isinstance(structure, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    name = _one_line(meta.get("name") or meta.get("id") or "", LABEL_CHARS)
    return f'"{name}"' if name else "a run"


def _meaningful(text: str) -> int:
    """가린 표시 · 공백을 뺀 글자 수 — 가리고 나니 남은 것이 없는 결과를 빈 결과로 친다."""
    return len(re.sub(r"\s+", "", re.sub(r"<redacted(?::[a-z_]+)?>|<path>", "", text)))


def _clean_files(changed_files: Iterable[str], workspace: Optional[str] = None) -> list[str]:
    """바뀐 파일 목록을 정렬 · 중복 제거하고 작업 폴더 기준 상대 경로로 줄인다."""
    root = Path(workspace).resolve() if isinstance(workspace, str) and workspace.strip() else None
    cleaned: set[str] = set()
    for raw in changed_files:
        text = str(raw or "").strip()
        if not text or text.endswith("/") or text.endswith("\\"):
            continue
        if root is not None:
            try:
                p = Path(text)
                if p.is_absolute():
                    text = p.resolve().relative_to(root).as_posix()
            except (OSError, ValueError):
                pass
        cleaned.add(text.replace("\\", "/"))
    return sorted(cleaned)


def compose(run: dict[str, Any], *, changed_files: Iterable[str] = ()) -> str:
    """run 기록 → 에피소드 본문(가리기 전). 같은 기록 · 같은 파일 목록이면 같은 글이다."""
    final = _named(answer(run.get("final_output")))
    lines = [f"Run episode: {_label(run.get('structure'))} completed.", f"Task: {_one_line(_named(run.get('query')), QUERY_CHARS)}", "Result:",
             result_text(final)]
    found = decisions(final)
    if found:
        lines += ["Decisions:", *(f"- {d}" for d in found)]
    files = sorted({str(f) for f in changed_files if f and not str(f).endswith("/")})
    if files:
        more = len(files) - FILES_MAX
        lines.append("Changed files: " + ", ".join(files[:FILES_MAX]) + (f" (+{more} more)" if more > 0 else ""))
    return "\n".join(lines)


def compose_chat(*, title: Any = None, query: Any = "", final_output: Any = "", changed_files: Iterable[str] = (),
                 workspace: Optional[str] = None) -> str:
    """Chat 의 실질 작업 턴 하나 → 에피소드 본문(가리기 전). 같은 질문 · 답 · 바뀐 파일이면 같은 글이다."""
    label = _one_line(title, LABEL_CHARS)
    head = f'Chat episode: "{label}" completed.' if label else "Chat episode completed."
    lines = [head]
    final_output = _named(final_output)
    task_line = _one_line(_named(query), QUERY_CHARS)
    if task_line:
        lines.append(f"Task: {task_line}")
    lines += ["Result:", result_text(final_output)]
    found = decisions(final_output)
    if found:
        lines += ["Decisions:", *(f"- {d}" for d in found)]
    files = _clean_files(changed_files, workspace=workspace)
    if files:
        more = len(files) - FILES_MAX
        lines.append("Changed files: " + ", ".join(files[:FILES_MAX]) + (f" (+{more} more)" if more > 0 else ""))
    return "\n".join(lines)


def draft(run: dict[str, Any], *, changed_files: Iterable[str] = (), data_root: Optional[Path] = None,
          workspace: Optional[str] = None) -> Draft:
    """저장소에 닿기 전의 판정과 정제(모듈 설명의 거르기 가운데 설정 · 중복 · 상한을 뺀 것). 순수 함수다 — 모델 · DB 를 부르지 않는다."""
    if run.get("status") != "completed":
        return Draft(None, STATUS)
    if run.get("mock_run"):
        return Draft(None, MOCK)
    if run.get("chat_session_id"):
        return Draft(None, CHAT)
    # 정제 run(D718) — 에피소드를 정제한 답이지 있었던 일이 아니다. 남기면 정제가 정제를 부른다
    origin = run.get("origin")
    if isinstance(origin, dict) and origin.get("kind") == "memory_curator":
        return Draft(None, CURATOR)
    if swarm.exam_of(run.get("structure")):         # 시험(D806)의 채점표는 있었던 일이 아니다 — 남기면 다음 시험이 앞 시험의 답을 기억한다
        return Draft(None, EXAM)
    final = answer(run.get("final_output"))
    result = result_text(final)
    if _meaningful(result) < MIN_RESULT_CHARS:
        return Draft(None, EMPTY)
    if is_noise(final):
        return Draft(None, NOISE)
    scrubbed = dlp.scrub(compose(run, changed_files=changed_files), data_root=data_root, workspace=workspace)
    if not scrubbed.clean:
        return Draft(None, SECRET, scrubbed.kinds)
    # 가리고 나니 결과에 남은 것이 없으면 빈 결과다(비밀 · 경로만 옮긴 답)
    if _meaningful(dlp.scrub(result, data_root=data_root, workspace=workspace).text) < MIN_RESULT_CHARS:
        return Draft(None, EMPTY, scrubbed.kinds)
    if injection_suspect(scrubbed.text):
        return Draft(None, INJECTION, scrubbed.kinds)
    return Draft(scrubbed.text, READY, scrubbed.kinds)


def draft_chat(*, title: Any = None, query: Any = "", final_output: Any = "", changed_files: Iterable[str] = (),
               data_root: Optional[Path] = None, workspace: Optional[str] = None) -> Draft:
    """끝난 Chat 실질 작업 턴의 정제 · DLP · 잡음 판정(순수 함수 — 모델 · DB 호출 없음)."""
    result = result_text(final_output)
    if _meaningful(result) < MIN_RESULT_CHARS:
        return Draft(None, EMPTY)
    if is_noise(final_output):
        return Draft(None, NOISE)
    body = compose_chat(title=title, query=query, final_output=final_output, changed_files=changed_files, workspace=workspace)
    scrubbed = dlp.scrub(body, data_root=data_root, workspace=workspace)
    if not scrubbed.clean:
        return Draft(None, SECRET, scrubbed.kinds)
    if _meaningful(dlp.scrub(result, data_root=data_root, workspace=workspace).text) < MIN_RESULT_CHARS:
        return Draft(None, EMPTY, scrubbed.kinds)
    if injection_suspect(scrubbed.text):
        return Draft(None, INJECTION, scrubbed.kinds)
    return Draft(scrubbed.text, READY, scrubbed.kinds)


def target(run_id: str, task_ids: Iterable[str], origin_task: Any = None) -> str:
    """에피소드를 쓸 과제 열쇠 — 프로젝트 › 저장된 팀 › 위임 Task › 이 run(모듈 설명). 같은 종류가 여럿이면 이름순 첫 것이다."""
    keys = set(task_ids)
    for prefix in (contexts.PROJECT, contexts.TEAM):
        found = sorted(k for k in keys if k.startswith(prefix))
        if found:
            return found[0]
    if isinstance(origin_task, str) and origin_task.startswith("task_") and valid_task_id(origin_task):
        return origin_task
    return f"run:{run_id}"


def chat_target(thread_task_id: str, task_ids: Iterable[str]) -> Optional[str]:
    """Chat 에피소드의 과제 열쇠 — 스레드가 등록 프로젝트에 속하면 `project:` 열쇠(같은 프로젝트의 다른 스레드 · 에이전트가 이어 읽는다).
    등록 프로젝트 밖의 일반 개인 채팅이면 `None` 을 돌려주어 `personal` 범위로 저장되게 한다(다른 스레드 · 에이전트도 자동으로 회상 가능)."""
    keys = {contexts.canonical(k) for k in task_ids if isinstance(k, str)}
    projects = sorted(k for k in keys if k.startswith(contexts.PROJECT))
    if projects:
        return projects[0]
    return None


def caller(run_id: str, *, task_ids: Iterable[str], owner_id: Optional[str] = None, project_key: Optional[str] = None) -> Caller:
    """자동 저장의 호출자 — 노드의 호출자와 같은 묶임(이 run · 조상 run · 컨텍스트 열쇠 · 위임 Task)이고 쓴 쪽 · 세션 · 출처만 다르다."""
    return Caller(kind="agent", promotion=True, owner_id=owner_id, agent_id=AGENT_ID, task_ids=frozenset(t for t in task_ids if valid_task_id(t)),
                  session_id=f"run:{run_id}/capture", run_id=run_id, project_key=project_key)


def chat_caller(who: Caller) -> Caller:
    """Chat 에피소드 자동 저장의 호출자 — 그 대화의 호출자(`chat_engine.memory_caller`)와 같은 묶임 · 자리이고 쓴 쪽과 출처만 다르다."""
    return replace(who, promotion=True, agent_id=CHAT_AGENT_ID, owner_agent_id=None, engine_task_id=None)


def chat_capture_key(thread_id: str, turn_id: str) -> str:
    """Chat 턴 하나의 멱등 해시(32 hex) — 같은 턴 재전송이 중복 항목을 만들지 않는다."""
    return hashlib.sha256(f"{thread_id}\0{turn_id}".encode("utf-8")).hexdigest()[:32]


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _same_place(who: Caller, req: WriteRequest) -> list[sa.ColumnElement]:
    """같은 열쇠의 살아 있는 자동 에피소드 — 열쇠 칸은 쓰기와 같은 규칙으로 푼다(`write_columns`)."""
    keys = policy.policy(req.scope).write_columns(who, req)
    same = [E.c.scope == req.scope, E.c.kind == req.kind, E.c.origin == "run_promotion", E.c.status != "retired", E.c.purged_at.is_(None)]
    for col in ("owner_id", "task_id", "workspace_id", "org_id"):
        value = keys.get(col)
        same.append(E.c[col].is_(None) if value is None else E.c[col] == value)
    return same


@_db_errors
def _crowd(store: Any, same: list[sa.ColumnElement], req: WriteRequest) -> tuple[bool, Optional[str], int]:
    """같은 자리(`_same_place`)의 에피소드에 견준 이 글 — (똑같은 글이 있는가, 거의 같은 글의 id, 그 수)."""
    now = store.now()
    mine, words = normalize(req.body), _terms(req.body)
    with store.engine().connect() as c:
        count = int(c.execute(sa.select(sa.func.count()).select_from(E).where(*same)).scalar() or 0)
        pool = c.execute(sa.select(E.c.id, R.c.body).select_from(E.join(R, R.c.memory_id == E.c.id)).where(*same, revisions.current(now))
                         .order_by(E.c.updated_at.desc(), E.c.id).limit(POOL)).all()
    if any(normalize(r.body or "") == mine for r in pool):
        return True, None, count
    near = next((r.id for r in pool if _overlap(words, _terms(r.body)) >= NEAR_DUPLICATE), None)
    return False, near, count


def _keep(store: Any, who: Caller, req: WriteRequest) -> dict[str, Any]:
    """정제한 에피소드를 쓴다 — 거의 같은 것이 있으면 쓰지 않고, 자리가 찼으면 오래 쓰이지 않은 것을 비우고 쓴다(사람이 확정한 것은 비우지 않는다).
    결과는 `{"status": saved | merged | duplicate | full, "id"?, "task_id"?, "scope"?}`."""
    from backend.memory import graph

    same = _same_place(who, req)
    exact, near, count = _crowd(store, same, req)
    if not exact:
        if near is not None:
            return {"status": DUPLICATE, "id": near}
        over = count - KEY_CAP + 1
        if over > 0 and store.retire_least_used(same, over) < over:
            return {"status": FULL}
    written = store.write(who, req)
    if written.get("id") and not written.get("merged"):
        graph.auto_link_silent(store, who, written["id"])
    return {"status": MERGED if written.get("merged") else SAVED, "id": written["id"], "task_id": written.get("task_id"), "scope": written.get("scope")}


def save(store: Any, who: Caller, body: str, task_id: str) -> dict[str, Any]:
    """정제한 run 에피소드를 과제 기억에 쓴다(`_keep`)."""
    return _keep(store, who, checked_request(WriteRequest(scope="task", body=body, kind="episodic", tags=list(TAGS), importance=IMPORTANCE, task_id=task_id,
                                                          request_id=f"auto-capture:{who.run_id}")))


def save_chat(store: Any, who: Caller, body: str, task_id: Optional[str], *, capture_key: str) -> dict[str, Any]:
    """정제한 Chat 에피소드를 쓴다 — 등록 프로젝트면 `task` (`project:<id>`), 일반 개인 채팅이면 `personal` 범위로 저장해
    다른 에이전트 · 스레드에서도 자동으로 회상하고 지식 그래프에 연결되게 한다(`_keep`)."""
    return _keep(store, who, checked_request(WriteRequest(scope="task" if task_id else "personal", body=body, kind="episodic", tags=list(CHAT_TAGS),
                                                          importance=IMPORTANCE, task_id=task_id or None, request_id=f"auto-capture:chat:{capture_key}")))
