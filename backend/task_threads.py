"""위임 Task 의 엔진 스레드 갈래(D651 3단계 - 설계 §5.3) — 실행 자리 정하기, 엔진 스레드로 시작 · 후속 · 재시도 · 멈춤, 엔진의 상태를 Task 의 상태로 옮기기.

Nabla 는 자기 채팅 턴을 돌리지 않는다(D651 3단계). 에이전트 하나에게 맡긴 위임 Task 는 엔진이 그 담당을 돌릴 수 있으면 엔진 스레드에서 돌고(사람이 Chat 에서 지켜보고 끼어든다),
아니면 Nabla 실행기의 노드 하나 run(`POST /api/runs` 의 `agent`)이다. 팀 Task 는 늘 Nabla 의 실행기다.

- **실행 자리는 요청 때 정한다**(`placement` - 설계 §8 결정 2). Task 의 `runner` 칸에 적고 시작 조건의 지문(`task_conditions`)에 든다 - 승인 카드가 `Runs in Chat` ·
  `Runs in Nabla` 와 까닭 한 줄을 보이고, Task 는 사람이 본 자리에서만 돈다. 엔진이 승인과 시작 사이에 꺼지면 조용히 Nabla 로 넘기지 않고 시작 거절(Task 의
  `start_error`)이다. 엔진에 보낼 것(대상의 꼴 · 모드 · 모델 · 강도 · 작업 자리)도 그때 정해 적는다 - 시작은 그 값을 그대로 보내고, 엔진은 다르면 깎지 않고 거절한다.
- **Task 가족 하나에 스레드 하나.** 첫 Task 가 스레드를 만들고(`engine_threads.start` - 호출자 task, 도장 nabla), 후속은 같은 스레드의 다음 메시지, 재시도는 마지막 지시를
  같은 스레드에 다시 보낸다(`mode: queue`), 멈춤은 `interrupt {stop: true}` 다. 쓰기 권한(edits)의 Task 는 엔진의 새 worktree 에서 돈다(설계 §8 결정 6 - 사람의 작업
  트리를 건드리지 않는다). 걸음마다 `request_key` 를 주어 다시 부르면 같은 걸음이다(엔진의 영수증이 같은 답을 돌려준다).
- **run 줄.** 엔진 갈래의 run 줄은 `{engine: {thread_id, message_id, run_id}, kind, started_at}` 이고 `run_id` 칸이 없다 - 그 칸은 Nabla 실행기의 run 이고, 연결이 읽는
  MCP 의 Task 꼴(`get_task` · `list_tasks`)에는 엔진의 id 가 나가지 않는다. 상태는 엔진의 묶음 상태(감시자의 표, 없으면 `POST /api/nabla/threads/status`)에서 읽고(`seen`),
  결과는 끝난 run 의 `finalText` 다(설계 §4.7).
- **사람을 기다림.** Needs you 는 그 스레드에 사람의 답을 기다리는 요청이 있을 때(`pendingRequestCount > 0`)뿐이다. 엔진의 `waiting` 낱말은 남긴 일(배경 작업)을 기다리는
  것도 뜻하므로(계약 6a) 그것만으로는 도는 중이다.
- **기억.** 첫 메시지 앞에 무엇을 찾을 수 있는지 몇 줄을 붙인다(D796 - 기억의 글은 없다). 에이전트가 `nabla_memory_*` 도구로 골라
  찾는다 - 그 기억 라우트는 이 스레드에 걸음을 낸 Task 들을 과제 범위로 묶는다(`chat_engine.memory_caller`).
- 홈 폴더(계정 폴더) 경로는 Task 에 적지 않는다(D649 5) - 시작 때 대상을 다시 풀어 엔진에 보내는 몸에만 싣는다.

이 모듈은 FastAPI 를 모른다. 엔진 호출은 `backend/engine_threads.py`, Task 의 상태 전이는 `backend/tasks.py` 의 `TaskService` 다. 사람이 읽는 문장은 영어이고 경로를 싣지 않는다.
"""
from __future__ import annotations

import contextlib
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import chat_engine, engine_threads, filelock, storage
from backend.chat_engine import EngineError
from backend.textcut import cut_at_token

ENGINE = "engine"
NABLA = "nabla"
RUNNERS = (ENGINE, NABLA)
#: Task 의 칸 - 시작 승인 길이 엔진을 부르는 동안의 표지 `{at, generation, attempt}`(`TaskService._start_engine` 이 보내기 전에 적고 어떻게 끝나든 걷는다). 그동안만 시작
#: 중인 Task 자신의 걸음이 비용 문을 지난다(`engine_threads.grant`) - 결과를 모르는 시작이 끝난 뒤 늦게 온 차례는 거절이다. 표지는 **이 백엔드 프로세스의 살아 있는 시도**
#: 에만 묶인다(`live_start`): 세대가 이 프로세스의 것이고 그 시도가 이 프로세스의 표(`_LIVE`)에 있어야 한다. 프로세스가 죽어 걷지 못한 표지는 다시 뜬 백엔드에서 아무 차례도
#: 지나게 하지 않고, 기동이 그것을 결과를 모르는 시작 거절로 고친다(`tasks.reconcile_engine_starts`)
STARTING = "engine_start"
#: 이 백엔드 프로세스의 세대 - import 때 한 번 짓는 무작위 값이다(디스크에 두지 않는다 - 다시 뜬 프로세스는 늘 다른 값이다)
GENERATION = uuid.uuid4().hex
_LIVE: set[str] = set()
_LIVE_GUARD = threading.Lock()
#: 시도마다의 임대(`inbox/engine-starts/<시도>.lock`) - 시도가 도는 동안 그 프로세스가 파일 잠금을 쥔다. OS 는 프로세스가 죽으면 잠금을 푼다 - 같은 데이터 뿌리의
#: 다른 백엔드 프로세스(기동의 고치기)가 남의 살아 있는 시도와 죽은 프로세스의 표지를 가른다(census 38 - 세대만 보면 살아 있는 남의 시작을 낡은 것으로 걷었다)
STARTS = "engine-starts"
_ATTEMPT_RE = re.compile(r"^[0-9a-f]{32}$")
_LEASES: dict[str, contextlib.ExitStack] = {}
#: 엔진 run 의 끝 낱말 → Task 의 끝 상태(= 결과의 `run_status`). Nabla 실행기의 낱말로 옮긴다 - 연결이 읽는 MCP 의 결과 어휘가 바뀌지 않게(설계 §4.7)
_ENDS = {"completed": "completed", "failed": "failed", "rolled_back": "failed", "interrupted": "stopped", "cancelled": "stopped"}
#: 도는 run - 차례를 가진 것과 남긴 일을 기다리는 것(`waiting`). 줄 선(`queued`) run 은 붙잡히면(`held` - Stop, 실패, 요금제의 한도) 저절로 돌지 않는다
_ACTIVE = frozenset({"preparing", "starting", "running", "waiting"})
UNACKED = 600.0                 # 보낸 지 이만큼 지나도 엔진이 그 메시지의 run 을 모르면 받지 못한 것이다(감시자의 `UNACKED_WINDOW` 와 같다)
MEMORY_BOUND = 10.0             # 꾸러미를 짓는 문장 · 잠금 대기의 상한(러너의 `MEMORY_STEP_TIMEOUT` 과 같다)
TITLE_MAX = 120
#: 끝난 일을 읽을 때 달라는 차례의 수 - 엔진이 한 번에 주는 끝이다(계약 6a). 팀을 이끄는 차례 하나가 도는 동안 알림이 수십 번 걷힌다
TURNS_READ = 50
#: 엔진에 없는 실행 설정 - 이것을 고른 Task 는 Nabla 의 실행기에서만 돈다
_NABLA_SETTINGS = ("mode", "dynamic_workflow", "fanout_limits", "transport", "model")

# 사람이 읽는 영어(승인 카드 · Task 상세 · 시작 거절)
NOT_SET_UP = "The chat engine is not set up on this computer."
#: 앱이 이어진 기본 에이전트의 Task(D661 4) - 엔진 길은 그 앱을 싣지 못하니 Nabla 실행기에 두고 카드에 그 까닭을 단다(조용히 옮기지 않는다)
APPS_IN_NABLA = "In Chat, {name} runs without the apps connected to it in Nabla."
ROUTE_PLAN = "Route plans run in Nabla."
RUNNER_SETTINGS = "This task asks for runner settings that only Nabla has."
#: 엔진이 그 담당의 모델을 말하지 않았다(그 provider 가 모델을 아직 내지 않는다) - 승인 카드가 모델을 보일 수 없어 Nabla 에 둔다
NO_MODEL = "The chat engine did not say which model {name} would run on, so this task runs in Nabla."
NOT_RECEIVED = "The chat engine never started this task's message."
GONE = "The chat engine no longer has this conversation."
FAILED = "The run failed in the chat engine. Open the conversation in Chat to see what happened."
TARGET_CHANGED = "This agent changed after the task was requested, so it did not start in Chat. Ask for the task again."
#: 후속이 이을 엔진 자리가 instance 를 묶지 않았다(R7-A F8) - 이 자리를 이은 후속은 시작 때 `live_target` 이 늘 거절하므로 만들 때 말한다
UNBOUND_FOLLOW_UP = ("This task was requested before Chat recorded which account runs it, so it can't be continued with a follow-up. "
                     "Ask for a new task instead.")
THREAD_CHANGED = ("This conversation now runs a different agent, model or wider access than the task shows, so the task did not start. "
                  "Ask for the task again.")
#: 비용 문의 되막이(`turn_outside`) - 그 차례가 승인 카드가 보인 자리 밖에서 시작하려 했다
TURN_OUTSIDE = "This turn would run on another agent, model or wider access than the task's approval shows, so it was not started."
#: 비용 문의 되막이(`delegated_outside`) - 위임한 일의 차례가 그 일을 낸 Task 의 승인 카드보다 넓은 모드로 시작하려 했다
DELEGATED_OUTSIDE = "This delegated work would run with wider access than the task's approval shows, so it was not started."
STOP_REASON = "The task was stopped in Nabla."
ABANDON_REASON = "The task was closed in Nabla before it started."
# 모델이 읽는 글 - 엔진의 스레드에 사람의 메시지처럼 보이는 Nabla 의 메시지(도장 `(system, server)` - 설계 §4.3)
RETRY_LINE = "앞 시도가 실패했거나 멈췄다. 같은 지시를 처음부터 다시 한다."
MEMORY_HEAD = "## Memory"
MEMORY_WRITE = "To save a lasting fact or decision for later, call nabla_memory_write."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _age(stamp: Any) -> Optional[float]:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds()


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# ── 시작 중 표지(이 프로세스의 살아 있는 시도) ────────────────────────────────────
def _lease_path(attempt: str) -> Path:
    return storage.root() / "inbox" / STARTS / f"{attempt}.lock"


def begin_start() -> dict[str, Any]:
    """시작 시도 하나를 이 프로세스의 표에 올리고 그 시도의 임대를 쥔 뒤 Task 에 적을 표지를 돌려준다 - `end_start` 가 같은 표지로 내린다. 임대를 쥐지 못해도
    (디스크 · 잠금 실패) 시작은 이 프로세스 안에서 그대로 돈다 - 그때 다른 프로세스의 기동은 그 표지를 낡은 것으로 본다(닫힌 쪽 - 고치기 전과 같다)."""
    attempt = uuid.uuid4().hex
    lease = contextlib.ExitStack()
    try:
        lease.enter_context(filelock.exclusive(_lease_path(attempt), timeout=1.0))
    except (OSError, TimeoutError):
        lease.close()
        lease = None
    with _LIVE_GUARD:
        _LIVE.add(attempt)
        if lease is not None:
            _LEASES[attempt] = lease
    return {"at": _now(), "generation": GENERATION, "attempt": attempt}


def end_start(marker: Any) -> None:
    attempt = _obj(marker).get("attempt")
    with _LIVE_GUARD:
        _LIVE.discard(attempt)
        lease = _LEASES.pop(attempt, None) if isinstance(attempt, str) else None
    if lease is not None:
        lease.close()
        with contextlib.suppress(OSError):
            _lease_path(attempt).unlink()


def _leased_elsewhere(attempt: Any) -> bool:
    """그 시도의 임대를 지금 어느 프로세스가 쥐고 있는가 - 잠금을 바로(기다리지 않고) 잡아 보아 잡히지 않으면 쥐고 있다. 파일이 없거나 잡히면 쥔 프로세스가 없다
    (끝난 시도 · 죽은 프로세스). 잡아 본 남은 파일은 지운다."""
    if not isinstance(attempt, str) or not _ATTEMPT_RE.fullmatch(attempt):
        return False
    path = _lease_path(attempt)
    if not path.exists():
        return False
    try:
        with filelock.exclusive(path, timeout=0):
            pass
    except TimeoutError:
        return True
    except OSError:
        return False
    with contextlib.suppress(OSError):
        path.unlink()
    return False


#: 기동의 쓸기(`sweep_leases`)가 남은 임대 파일을 잡아 보기 전에 기다리는 나이(초) - `begin_start` 는 파일을 연 뒤 1초 안에 잠근다(그 틈의 남의 파일을 지우지 않게)
LEASE_SWEEP_AGE = 60.0


def sweep_leases() -> int:
    """어느 표지도 더 가리키지 않는 임대 파일을 지운다(기동 때 `tasks.reconcile_engine_starts` 의 끝) - 표지를 걷은 뒤 `end_start` 전에 죽은 프로세스, 임대를 쥐었지만
    표지를 적지 못한 시도가 남긴 것이다. 이 프로세스의 임대, `LEASE_SWEEP_AGE` 보다 젊은 파일, 다른 프로세스가 잠금을 쥔 파일은 그대로 둔다. 지운 개수."""
    import time

    with _LIVE_GUARD:
        own = set(_LEASES)
    try:
        paths = list((storage.root() / "inbox" / STARTS).glob("*.lock"))
    except OSError:
        return 0
    gone = 0
    for path in paths:
        attempt = path.stem
        if attempt in own or not _ATTEMPT_RE.fullmatch(attempt):
            continue
        try:
            if time.time() - path.stat().st_mtime < LEASE_SWEEP_AGE:
                continue
        except OSError:
            continue
        if not _leased_elsewhere(attempt) and not path.exists():   # 잡히면 `_leased_elsewhere` 가 지운다
            gone += 1
    return gone


def live_start(task: Any) -> bool:
    """그 Task 의 시작 중 표지가 이 프로세스에서 지금 엔진을 부르는 시도의 것인가 - 아니면(다른 프로세스 · 끝난 시도 · 옛 꼴 `{at}`) 아무것도 허락하지 않는다."""
    marker = _obj(_obj(task).get(STARTING))
    attempt = marker.get("attempt")
    if marker.get("generation") != GENERATION or not isinstance(attempt, str):
        return False
    with _LIVE_GUARD:
        return attempt in _LIVE


def stale_start(task: Any) -> bool:
    """죽은 프로세스가 남긴 시작 중 표지인가 - 세대가 이 프로세스의 것이 아니고 그 시도의 임대를 쥔 프로세스가 없다(`_leased_elsewhere`). 같은 데이터 뿌리에서 지금
    엔진을 부르는 다른 백엔드 프로세스의 표지는 낡지 않았다 - 기동의 고치기(`tasks.reconcile_engine_starts`)가 그 시작을 결과를 모르는 거절로 바꾸지 않는다(census 38).
    그 다른 프로세스의 시도는 이 프로세스의 비용 문에서도 아무것도 지나게 하지 않는다(`live_start` - 데이터 뿌리 하나에 백엔드 하나가 지원하는 꼴이다, D658)."""
    marker = _obj(task).get(STARTING)
    return isinstance(marker, dict) and marker.get("generation") != GENERATION and not _leased_elsewhere(marker.get("attempt"))


def _nabla(reason: Optional[str]) -> dict[str, Any]:
    return {"kind": NABLA, "reason": reason or None}


# ── 실행 자리(설계 §5.3) ───────────────────────────────────────────────────────
def runner_of(task: Any) -> Optional[dict[str, Any]]:
    """Task 의 실행 자리 - 팀 Task 는 None(늘 Nabla 의 실행기). 칸이 없는 에이전트 Task(이 갈래 전에 만든 것)는 Nabla 의 실행기로 돌았으므로 nabla 다."""
    assignee = _obj(_obj(task).get("assignee"))
    if not isinstance(assignee.get("agent_id"), str):
        return None
    runner = _obj(task).get("runner")
    if isinstance(runner, dict) and runner.get("kind") in RUNNERS:
        return runner
    return _nabla(None)


def on_engine(task: Any) -> bool:
    runner = runner_of(task)
    return runner is not None and runner.get("kind") == ENGINE


def _nabla_only(task: dict[str, Any]) -> Optional[str]:
    """엔진이 받지 못하는 실행 설정 - 경로 계획(티어 · 모드 · 팬아웃)과 Nabla 의 실행기에만 있는 덮개다. 고른 모델 · 강도(`pick`)는 엔진에도 실린다."""
    if task.get("plan_id") or isinstance(task.get("route"), dict):
        return ROUTE_PLAN
    execution = _obj(task.get("execution"))
    if any(execution.get(key) not in (None, "", False, {}) for key in _NABLA_SETTINGS):
        return RUNNER_SETTINGS
    return None


def _permission(task: dict[str, Any]) -> str:
    """엔진에 보낼 권한 - 승인 카드가 보이는 그 노드의 권한(요청한 권한에 에이전트의 상한이 얹힌 값, `tasks.effective_node_permission`)이다. 못 재면 요청한 권한."""
    from backend import task_cost, tasks

    asked = str(task.get("permission") or "plan")
    try:
        nodes = task_cost.nodes_for(task)
    except Exception:  # noqa: BLE001 - 노드를 펴지 못하면 요청한 권한 그대로(시작 조건의 판정은 `task_conditions` 가 따로 한다)
        return asked
    granted = tasks.effective_node_permission(nodes[0], asked) if nodes else None
    return granted if granted in chat_engine.CEILING_MODES else asked


def _apps_only_in_nabla(agent_id: str, permission: str) -> bool:
    """로스터의 기본 에이전트에게 이 Task 의 접근 단(그 노드의 권한 - plan · research 면 읽기)에서 실릴 살아 있는 앱이 있는가(D661 4). 엔진은 기본 에이전트를 기본 instance 로
    돌려 오버레이가 없으므로(계약 8) 그 앱은 Chat 에 닿지 않는다 - Nabla 실행기에 두어야 앱과 함께 돈다. 기록 · 카탈로그만 읽는다(키링을 부르지 않는다)."""
    from backend import chat_engine_apps

    return bool(chat_engine_apps.live_apps(agent_id, chat_engine_apps.access_of(permission)))


def placement(task: dict[str, Any]) -> Optional[dict[str, Any]]:
    """에이전트 담당 Task 의 실행 자리(스레드에서) - 요청 때 한 번 정해 `task["runner"]` 에 적는다. 팀 Task 는 None.

    엔진이 구성되고(`nabla engine setup`) 닿고 그 담당을 돌릴 수 있으면 `{kind: "engine", target, instance_id, model, effort, permission, runtime_mode,
    interaction_mode, workspace_strategy}`, 아니면 `{kind: "nabla", reason}`(사람이 읽는 영어 한 문장)이다. 엔진이 돌릴 수 있는 담당은 Use in chat 이 켜진 특화
    에이전트(`nabla-<id>`)와 계정 폴더까지 맞는 기본 Claude Code · Codex 다(`engine_threads.target_for`). 기본 에이전트에 그 Task 의 접근 단에서 실릴 앱이 이어져 있으면
    Nabla 다 - 엔진은 기본 instance 에 오버레이를 싣지 않아 앱이 닿지 않는다(D661 4, 특화 에이전트는 앱 중계가 싣는다). 특화 에이전트는 모델 · 강도가 묶여 있어 다른 것을 고른
    Task 는 Nabla 에서 돌고, 모드가 그 상한 위인 Task 도 그렇다(엔진은 깎지 않고 거절한다 - 계약 6a). 엔진 자리의 `model` 은 늘 이름이 있다 - 고른 모델 · 에이전트의
    모델 · 엔진이 대상 해석에서 답한 모델 순이고, 그 셋이 다 비면 Nabla 다(`NO_MODEL` - 승인 카드가 보인 모델에만 비용 문이 차례를 묶는다). 엔진에 묻는 것은 부작용이 없는 `POST /api/nabla/targets`
    하나이고, 엔진이 구성되지 않았으면 묻지 않는다."""
    assignee = _obj(task.get("assignee"))
    agent_id = assignee.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        return None
    why = _nabla_only(task)
    if why:
        return _nabla(why)
    target, refusal = engine_threads.target_for(agent_id)
    if target is None:
        return _nabla(_obj(refusal).get("message") or "The chat engine cannot run this agent.")
    permission = _permission(task)
    if target.kind == "basic" and _apps_only_in_nabla(agent_id, permission):
        return _nabla(APPS_IN_NABLA.format(name=target.name))
    if not engine_threads.configured():                          # 데스크톱 앱(관리 모드, D659)은 설정의 출처를 세지 않는다
        return _nabla(NOT_SET_UP)
    mode, interaction = engine_threads.modes_for(permission)
    if target.ceiling is not None and chat_engine._MODE_RANK[mode] > chat_engine._MODE_RANK.get(target.ceiling, -1):
        return _nabla(f"In Chat, {target.name} may not run with this task's permission.")
    pick = _obj(task.get("pick"))
    model, effort = target.model, target.effort
    if target.kind == "basic":
        model, effort = target.pick(pick.get("model"), pick.get("effort"))
    elif pick.get("model") and pick["model"] != target.model:
        return _nabla(f"In Chat, {target.name} runs only on its own model, and this task asks for another one.")
    elif pick.get("effort") and pick["effort"] != target.effort:
        return _nabla(f"In Chat, {target.name} runs only at its own effort, and this task asks for another one.")
    try:
        verdict = engine_threads.resolve_targets([target.body])[0]
    except EngineError as exc:
        return _nabla(exc.message)
    if verdict["refusal"] is not None:
        return _nabla(verdict["refusal"].get("message"))
    # 승인 카드가 보이는 모델 - 엔진이 그 담당을 돌릴 모델이다(엔진의 대상 해석은 만들기와 같은 식 `agent.model ?? defaultModel(provider)` 로 답한다). 그것을 말하지
    # 못하면 Task 가 무엇으로 돌지 카드가 말하지 못하고 비용 문이 모델을 묶지 못한다(R2 P1-2 - Chat 에서 기본 모델을 바꾸면 승인한 Task 가 바뀐 모델로 돌았다) - Nabla 다
    model = model or verdict["model"]
    if not (isinstance(model, str) and model):
        return _nabla(NO_MODEL.format(name=target.name))
    return {"kind": ENGINE, "reason": None,
            "target": {"kind": target.kind, "agent_id": target.agent_id, "roster_agent": target.roster_agent, "driver": target.driver,
                       "name": target.name},
            "instance_id": verdict["instanceId"], "model": model, "effort": effort, "permission": permission,
            "runtime_mode": mode, "interaction_mode": interaction,
            "workspace_strategy": "worktree" if permission == "edits" and task.get("workspace") else "root"}


def inherited(parent: dict[str, Any]) -> Optional[dict[str, Any]]:
    """후속의 실행 자리 - 부모의 자리를 잇는다(설계 §5.3). 엔진이면 그 가족의 스레드(`thread_id`)를 실어 후속이 같은 스레드의 다음 메시지가 된다.
    instance 를 묶지 않은 엔진 자리(R6-B 4 전에 저장된 부모)는 잇지 않고 409 다(R7-A F8) - 이은 후속은 시작 때 늘 거절되므로, 새 요청을 청한다."""
    runner = runner_of(parent)
    if runner is None:
        return None
    if runner.get("kind") == ENGINE and not bound_instance(runner):
        from backend import tasks

        raise tasks.Conflict(UNBOUND_FOLLOW_UP)
    out = {**runner, "reason": None}
    if runner.get("kind") == ENGINE:
        thread = thread_of(parent)
        if thread is not None:
            out["thread_id"] = thread
    return out


def condition(task: dict[str, Any]) -> Optional[dict[str, Any]]:
    """승인 창 · Task 상세가 보이는 실행 자리 - `{kind, reason, model, effort}`(엔진이면 엔진이 받을 모델 · 강도). 팀 Task 는 None."""
    runner = runner_of(task)
    if runner is None:
        return None
    out = {"kind": runner["kind"], "reason": runner.get("reason")}
    if runner["kind"] == ENGINE:
        out.update(model=runner.get("model"), effort=runner.get("effort"), runtime_mode=runner.get("runtime_mode"),
                   workspace_strategy=runner.get("workspace_strategy"))
    return out


# ── run 줄 ─────────────────────────────────────────────────────────────────────
def is_engine_entry(entry: Any) -> bool:
    return isinstance(entry, dict) and isinstance(entry.get("engine"), dict) and engine_threads.is_nabla_thread_id(entry["engine"].get("thread_id"))


def entry_key(entry: Any) -> Any:
    """run 줄 하나를 가리키는 값 - Nabla run 은 그 id, 엔진 줄은 (스레드, 메시지, 시작 시각)."""
    if is_engine_entry(entry):
        return ("engine", entry["engine"].get("thread_id"), entry["engine"].get("message_id"), entry.get("started_at"))
    return _obj(entry).get("run_id")


def thread_of(task: Any) -> Optional[str]:
    """그 Task 가 쓴 엔진 스레드(마지막 엔진 줄의 것) - 없으면 None."""
    for entry in reversed(_obj(task).get("runs") or []):
        if is_engine_entry(entry):
            return entry["engine"]["thread_id"]
    return None


def _entry(thread_id: str, message_id: Optional[str], run_id: Optional[str]) -> dict[str, Any]:
    return {"engine": {"thread_id": thread_id, "message_id": message_id, "run_id": run_id}}


# ── 엔진에 보내기 ──────────────────────────────────────────────────────────────
def header(task: dict[str, Any]) -> str:
    """Nabla 의 메시지 첫 줄 - 그 일을 맡긴 연결의 이름(설계 §4.3 · 계약 6a). 엔진 화면에서 사람의 메시지와 같은 모양이라 누가 맡긴 일인지 이 줄이 말한다."""
    return f"Nabla task from {task.get('connection') or 'a connection'}"


def title_of(task: dict[str, Any]) -> str:
    first = str(_obj(task.get("brief")).get("task") or "").strip().split("\n", 1)[0].strip()
    return first[:TITLE_MAX] or "Nabla task"


def memory_agent(runner: dict[str, Any]) -> Optional[str]:
    """꾸러미와 기억 라우트에서 공통으로 쓰는 엔진 실행자 식별자."""
    target = _obj(runner.get("target"))
    if target.get("agent_id"):
        return str(target["agent_id"])
    instance = runner.get("instance_id")
    return chat_engine.BASIC_CALLER + instance if isinstance(instance, str) and instance else None


def memory_section(task: dict[str, Any], runner: dict[str, Any], query: str) -> Optional[str]:
    """첫 메시지에 붙일 기억의 말(D796) - 무엇이 몇 개 있고 지시의 어떤 낱말이 거기에 나오는지뿐이고, 글은 에이전트가 골라 연다(Chat 의 새 대화와 같은 `brief.start`). 이 PC 의 모델에게는 글을
    싣는다(`session_pack`) - 이 PC 를 떠나지 않는다. 세는 범위는 그 Task, Task 의 폴더가 등록 프로젝트에 들었으면 그 프로젝트의 컨텍스트 열쇠(D715)와 사람이 엔진 연결에 묶은 열쇠(D719),
    회사 프로젝트면 그 조직의 기억(D788)이다 - 뒤의 차례가 엔진의 기억 라우트로 찾는 범위(`chat_engine.memory_caller`)와 같다. 못 지으면
    None(기억이 없어도 Task 는 돈다). 도구는 엔진의 이름(`nabla_memory_*`)으로 말한다 - 읽기 전용 권한이면 찾는 법만."""
    agent = memory_agent(runner)
    if agent is None:
        return None
    target = _obj(runner.get("target"))
    try:
        from backend import chat_local_agents, local_models, tasks
        from backend.memory import brief, contexts, lock_notes, task_access
        from backend.memory.injection import session_pack
        from backend.memory.models import Caller, normalize_agent_ref
        from backend.memory.store import default_store

        key, _known = contexts.key_of(task.get("workspace") if isinstance(task.get("workspace"), str) else None)
        project = contexts.project_of_key(key)
        owner_agent = normalize_agent_ref(target.get("agent_id"), kind="roster")
        owner_id, tenant_invalid = task_access.task_owner_id(task)
        task_id = str(task["id"])
        if tenant_invalid or task_access.root_task_id(task_id) is None:
            return None
        bound = contexts.of_connection(tasks.get_connection(chat_engine.CONNECTION_ID))
        caller = Caller(kind="agent", owner_id=owner_id, agent_id=agent, owner_agent_id=owner_agent,
                        engine_task_id=task_id, connection=chat_engine.CONNECTION_ID, read_only=True,
                        session_id=chat_engine.thread_task(task_id),
                        task_ids=bound | frozenset(t for t in (task_id, project) if t), **chat_engine.session_place(key, home=True))
        if target.get("driver") == chat_local_agents.DRIVER and local_models.model_runs_here(runner.get("model")):
            section, _ids = session_pack(caller, query[:2000], bound=MEMORY_BOUND, read_tool=lock_notes.CHAT_READ)
        else:
            origin = _obj(task.get("origin"))
            from_routine = bool(origin.get("automation_id") or origin.get("routine_id")) or task.get("source") == "automation"
            section, _notes = brief.start(default_store(), caller, query[:2000], search=lock_notes.CHAT_SEARCH, read=lock_notes.CHAT_READ,
                                          notes_tool=lock_notes.CHAT_CORE, bound=MEMORY_BOUND, routine=from_routine)
    except Exception:  # noqa: BLE001 - 기억은 선택 기능이다. 저장소의 어떤 실패도 Task 의 시작을 막지 않는다
        return None
    if not section:
        return None
    return f"{section}\n{MEMORY_WRITE}" if runner.get("permission") == "edits" else section


def first_message(task: dict[str, Any], runner: dict[str, Any]) -> str:
    """스레드의 첫 메시지 - 머리 한 줄, 기억의 말(있으면), 지시(`tasks.compose_brief`)."""
    from backend import tasks

    query = tasks.compose_brief(task["brief"])
    memory = memory_section(task, runner, query)
    return "\n\n".join([header(task), *([f"{MEMORY_HEAD}\n{memory}"] if memory else []), query])


def instruction(task: dict[str, Any]) -> str:
    """그 Task 의 지시 - 첫 Task 는 지시 · 맥락 · 완료 조건, 후속은 후속 요청만이다(같은 스레드가 앞 일을 들고 있다)."""
    from backend import tasks

    if task.get("parent_task"):
        return tasks.compose_resumed(str(_obj(task.get("brief")).get("task") or ""))
    return tasks.compose_brief(task["brief"])


def live_target(task: dict[str, Any]) -> engine_threads.Target:
    """시작 때 대상을 다시 푼다 - 홈 폴더는 Task 에 적지 않으므로 이때 짓는다. 그 사이 에이전트가 엔진에서 돌 수 없게 됐거나 다른 대상으로 풀리면 거절이다(Nabla 로 넘기지 않는다)."""
    runner = _obj(task.get("runner"))
    want = _obj(runner.get("target"))
    # 승인 카드가 instance(계정)를 묶지 않은 엔진 자리(대상 해석이 instance 를 말하지 않던 때 저장된 Task)는 보내지 않는다 - 비용 문도 그 차례를 밖으로 본다
    # (`turn_outside`, #663 재검토 R6-B 4). 다시 요청하면 새 자리가 instance 와 함께 정해진다
    if not bound_instance(runner):
        raise EngineError(409, "target_changed", TARGET_CHANGED)
    agent_id = _obj(task.get("assignee")).get("agent_id")
    target, refusal = engine_threads.target_for(agent_id)
    if target is None:
        raise EngineError(409, _obj(refusal).get("code") or "agent_unavailable",
                          f"{want.get('name') or 'This agent'} can't run in Chat now: {_obj(refusal).get('message') or 'it is not available.'}")
    if (target.kind, target.agent_id, target.roster_agent, target.driver) != (want.get("kind"), want.get("agent_id"), want.get("roster_agent"),
                                                                             want.get("driver")):
        raise EngineError(409, "target_changed", TARGET_CHANGED)
    return target


def bound_instance(runner: Any) -> Optional[str]:
    """엔진 자리가 묶은 instance(승인 카드가 보인 계정) - 대상 해석이 답한 꼴(`chat_engine._INSTANCE_RE`)이 아니면 None 이다(묶이지 않은 자리)."""
    instance = _obj(runner).get("instance_id")
    return instance if isinstance(instance, str) and chat_engine._INSTANCE_RE.fullmatch(instance) else None


def turn_outside(task: Any, turn: dict[str, Any]) -> Optional[str]:
    """비용 문의 되막이(R2, 2026-11-20 · 포크 3파) - 그 Task 의 허락으로 지나려는 모델 호출(턴 입구 셋: turn.start · turn.steer · model.switch)이 승인 카드가 보인 실행 자리
    (`runner` - 담당 · instance · 모델 · 런타임 모드 · 대화 모드 · 강도) 밖이면 그 까닭 한 문장, 안이면 None. 보내기 전의 읽기(`check_thread`)와 엔진이 실제로 차례를
    시작하는 순간 사이에 사람이 Chat 에서 그 스레드의 모델 · 모드 · 강도를 바꿨거나 대기열에 선 메시지가 바뀐 설정으로 시작하는 틈을 닫는다. 좁힌 모드는 지난다.
    글 생성(text.generate)은 도구를 돌리지 않고 엔진이 제 글 생성 모델을 쓰므로 재지 않는다. 엔진 자리가 아닌 Task 가 스레드의 호출자이면(그럴 수 없는 꼴) 밖이다.
    사람이 Chat 에서 쓴 말은 이 허락을 지나지 않으므로(`spend_chat_engine.nabla_thread`) 사람의 끼어듦은 막지 않는다."""
    if turn.get("phase") not in chat_engine.TURN_PHASES:
        return None
    runner = runner_of(task)
    if runner is None or runner.get("kind") != ENGINE:
        return TURN_OUTSIDE
    target = _obj(runner.get("target"))
    agent = None if target.get("kind") == "basic" else target.get("agent_id")
    # instance 도 늘 묶는다 - 저장된 자리에 instance 가 없으면(묶이지 않은 자리) 그 차례는 밖이다(R6-B 4 - 예전에는 견줌을 건너뛰었다)
    instance, model, approved = bound_instance(runner), runner.get("model"), runner.get("runtime_mode")
    rank = chat_engine._MODE_RANK
    mode = turn.get("runtimeMode") or chat_engine.UNSAID_MODE                # 모드를 싣지 않은 턴은 가장 넓은 모드로 잰다(D657)
    interaction, approved_interaction = turn.get("interactionMode"), runner.get("interaction_mode")
    wave3 = turn.get("lineage") is not None
    effort, approved_effort = turn.get("effort"), (runner.get("effort") or None)
    # 모델은 늘 묶는다 - 승인 카드가 모델을 보이지 않은 Task(이 고침 전에 모델 없이 엔진 자리로 정한 것)의 차례는 무엇으로 돌지 사람이 보지 않았으므로 밖이다(R2 P1-2).
    # 견줌은 글자 그대로다: 엔진은 Nabla 가 보낸 모델 이름을 그대로 스레드에 적고(포크의 `NablaThreadApi.resolveSelection`) 문에는 그 차례의 `modelSelection.model` 을 싣는다.
    # 포크 3파(`lineage` 가 실림)는 턴 입구에 `interactionMode` · `effort` 를 반드시 싣는다 - `interactionMode` 가 빠지거나 null 이면 닫힌 쪽으로 거절하고,
    # Task 가 명시적 강도를 승인한 상태에서 `effort: null`(모델 기본값으로 되돌아감)이 와도 닫힌 쪽으로 거절한다(옛 엔진이 `lineage` · `effort` 를 생략한 경우만 호환).
    if ((turn.get("agentId") or None) != (agent or None)
            or instance is None or turn.get("instanceId") != instance
            or not (isinstance(model, str) and model) or turn.get("model") != model
            or approved not in rank or rank.get(mode, len(rank)) > rank[approved]
            or (approved_interaction in engine_threads.INTERACTIONS
                and (wave3 or interaction is not None)
                and interaction != approved_interaction)
            or ((wave3 or effort is not None) and effort != approved_effort)):
        return TURN_OUTSIDE
    return None


def delegated_outside(task: Any, turn: dict[str, Any]) -> Optional[str]:
    """위임한 일(그 Task 스레드에서 나온 하위 에이전트 · 띄운 스레드, 몇 대를 내려가도 - `spend_chat_engine._task_lineage`)의 턴 입구가 그 일을 낸 Task 의 승인 카드가 보인
    런타임 모드(및 plan 대화 모드)보다 넓으면 그 까닭 한 문장, 안이면 None(R2 의 되막이를 위임한 일까지 - 독립 검토, 2026-11-20 · 포크 3파). 모드만 잰다: 하위 에이전트는
    제 모델 · provider · instance 로 돌 수 있고(`delegate_task` 의 자식은 다른 에이전트일 수 있다) 그 담당 · 모델의 판정은 아래 판정표(특화 에이전트의 상한 · 묶인 모델)가
    한다. 모드를 싣지 않은 턴은 가장 넓은 모드로 잰다(D657). 글 생성은 도구를 돌리지 않아 재지 않는다. 엔진 자리가 아니거나 모드를 모르는 Task 는 밖이다(닫힌 쪽)."""
    if turn.get("phase") not in chat_engine.TURN_PHASES:
        return None
    runner = runner_of(task)
    rank = chat_engine._MODE_RANK
    approved = (runner or {}).get("runtime_mode")
    if runner is None or runner.get("kind") != ENGINE or approved not in rank:
        return DELEGATED_OUTSIDE
    mode = turn.get("runtimeMode") or chat_engine.UNSAID_MODE
    if rank.get(mode, len(rank)) > rank[approved]:
        return DELEGATED_OUTSIDE
    interaction = turn.get("interactionMode")
    wave3 = turn.get("lineage") is not None
    if runner.get("interaction_mode") == "plan" and (wave3 or interaction is not None) and interaction != "plan":
        return DELEGATED_OUTSIDE
    return None


def check_thread(task: dict[str, Any], thread_id: str) -> None:
    """이미 있는 스레드에 보내기 전에(후속 · 재시도) 그 스레드가 사람이 승인한 실행 자리 그대로인지 잰다 - 엔진은 보내는 메시지를 그 스레드의 **지금** 설정으로
    돌리고, 승인 카드는 Task 의 `runner`(부모에게서 이은 instance · 모델 · 모드)를 보였다(`condition`). 사람이 Chat 에서 그 스레드의 instance(provider · 계정) · 모델을 바꿨거나
    모드를 넓혔거나 대화 모드(plan)를 바꿨으면 409 `target_changed` 이다 - 보내지 않는다(D551 - 사람이 본 것만 돈다, D200 - 연결의 Task 는 full 이 없다). 좁힌 모드는 지난다.
    읽기와 엔진이 차례를 시작하는 순간 사이의 바뀜은 비용 문이 되막는다(`turn_outside`). 엔진이 닿지 않으면 `EngineError` 그대로다(보내기도 닿지 않는다)."""
    runner = _obj(task.get("runner"))
    thread = _obj(engine_threads.read(thread_id, limit=1, max_chars=1).get("thread"))
    rank = chat_engine._MODE_RANK
    instance, mode, interaction = bound_instance(runner), runner.get("runtime_mode"), runner.get("interaction_mode")
    model, effort = runner.get("model"), (runner.get("effort") or None)
    # 승인 카드가 모델 · instance 를 보이지 않은 Task 는 그 스레드의 지금 모델 · 계정이 승인한 것인지 알 수 없다 - 보내지 않는다(`turn_outside` 와 같은 규칙, R6-B 4)
    moved = ((instance is None or thread.get("instanceId") != instance)
             or not (isinstance(model, str) and model) or thread.get("model") != model
             or (mode in rank and rank.get(thread.get("runtimeMode"), len(rank)) > rank[mode])
             or (interaction in engine_threads.INTERACTIONS and thread.get("interactionMode") != interaction)
             or ("effort" in thread and (thread.get("effort") or None) != effort))
    if moved:
        raise EngineError(409, "target_changed", THREAD_CHANGED)


def start(task: dict[str, Any]) -> dict[str, Any]:
    """엔진 갈래의 시작(스레드에서) - 후속이면 그 가족의 스레드에 다음 메시지를(`mode: queue`), 아니면 새 스레드를 만든다. 답은 Task 의 run 줄 `{engine: {...}}` 이다.
    엔진의 거절 · 닿지 않음은 `EngineError` 그대로 올린다 - 부르는 쪽(`TaskService._start`)이 시작 거절로 옮긴다. 같은 Task 의 시작을 다시 부르면 같은 걸음이다
    (만들기는 그 Task 의 열린 기록이, 후속은 `request_key` 가 가리킨다). 후속은 그 스레드가 승인한 자리 그대로일 때만 보낸다(`check_thread`)."""
    runner = _obj(task.get("runner"))
    target = live_target(task)
    thread_id = runner.get("thread_id")
    if engine_threads.is_nabla_thread_id(thread_id):
        check_thread(task, thread_id)
        answer = engine_threads.send(thread_id, text=f"{header(task)}\n\n{instruction(task)}", sender="nabla", caller_key=task["id"], mode="queue",
                                     kind="follow_up", request_key=_step_key(thread_id, "start:" + task["id"], task["id"]))
        return _entry(thread_id, answer["messageId"], answer["runId"])
    if task.get("workspace"):
        workspace = engine_threads.check_workspace({"path": task["workspace"], "alias": task.get("workspace_ref"),
                                                    "strategy": runner.get("workspace_strategy") or "root"})
    else:
        workspace = engine_threads.check_workspace({"scratch": True})
    title = title_of(task)
    answer = engine_threads.start(caller_kind="task", caller_key=task["id"], sender="nabla", target=target, workspace=workspace,
                                  runtime_mode=runner["runtime_mode"], interaction_mode=runner["interaction_mode"], title=title,
                                  model=runner.get("model"), effort=runner.get("effort"), text=first_message(task, runner))
    return _entry(answer["threadId"], answer["messageId"], answer["runId"])


def retry(task: dict[str, Any], thread_id: str, *, attempt: int) -> dict[str, Any]:
    """재시도(D627) - 마지막 지시를 같은 스레드에 다시 보낸다(`mode: queue`, 기록의 낱말 `retry`). `attempt` 가 같으면 같은 걸음이다(다시 부르기). 그 스레드가
    승인한 자리 그대로일 때만 보낸다(`check_thread`)."""
    check_thread(task, thread_id)
    text = f"{header(task)}\n\n{RETRY_LINE}\n\n{instruction(task)}"
    answer = engine_threads.send(thread_id, text=text, sender="nabla", caller_key=task["id"], mode="queue", kind="retry",
                                 request_key=f"retry:{task['id']}:{int(attempt)}")
    return _entry(thread_id, answer["messageId"], answer["runId"])


def stop(task: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    """멈춤 - 엔진의 Stop 단추와 같다(`interrupt {stop: true}` - 도는 차례 · 대기열 · 위임한 일, 설계 §4.9). 같은 run 줄의 멈춤은 같은 걸음이다."""
    eng = entry["engine"]
    key = _step_key(eng["thread_id"], f"stop:{task['id']}:{eng.get('message_id') or eng.get('run_id') or 'none'}", task["id"])
    return engine_threads.interrupt(eng["thread_id"], caller_key=task["id"], stop=True, reason=STOP_REASON, request_key=key)


def _key(value: str) -> str:
    """걸음 열쇠(`engine_threads.REQUEST_KEY_RE`) - 엔진 id 의 낱자가 그 꼴 밖이면 걷는다."""
    return "".join(ch for ch in value if ch.isalnum() or ch in "._:-")[:128] or "step"


def _step_key(thread_id: str, base: str, caller: str) -> str:
    """같은 일의 다시 부르기는 같은 걸음이다(같은 `request_key` → 같은 `commandId`, 엔진의 영수증이 같은 답). 다만 엔진이 **거절한** 걸음은 다시 보내도 늘 거절이다
    (`command_rejected` - 계약 6a) - 그 열쇠의 걸음이 기록에 거절로 남았으면 다음 번호의 열쇠로 새 걸음을 낸다(예: 보관된 스레드를 사람이 되살린 뒤의 다시 승인)."""
    base = _key(base)
    record = engine_threads.read_record(thread_id)
    rows = [row for row in (record or {}).get("dispatches") or [] if row.get("caller") == caller]
    for n in range(1, 50):
        key = base if n == 1 else _key(f"{base[:120]}:{n}")
        found = next((row for row in rows if row.get("request_key") == key), None)
        if found is None or not found.get("refused"):
            return key
    return _key(f"{base[:100]}:{len(rows) + 1}")


def close(entry: Any, reason: str = "task_ended") -> None:
    """끝난 Task 의 스레드 기록을 닫는다(감시자가 더 읽지 않는다 - 다음 걸음이 다시 연다). 실패해도 Task 는 그대로다."""
    if is_engine_entry(entry):
        try:
            engine_threads.close(entry["engine"]["thread_id"], reason=reason)
        except Exception:  # noqa: BLE001 - 기록 정리의 실패가 Task 의 상태를 깨지 않는다
            pass


def _stop_own_runs(thread_id: str, task_id: str) -> bool:
    """가족의 스레드에서 그 Task 가 낸 후속 메시지의 run 가운데 도는 것만 멈춘다(`interrupt {runId}`) - 멈춘 것이 있으면 참. 엔진이 거절한 걸음은 run 이 없다.
    줄 선 run 은 그대로 둔다 - 시작할 때 비용 문이 닫힌 Task 로 거절한다."""
    record = engine_threads.read_record(thread_id)
    mine = {row["message_id"] for row in _obj(record).get("dispatches") or []
            if row.get("caller") == task_id and row.get("kind") == "follow_up" and isinstance(row.get("message_id"), str) and not row.get("refused")}
    if not mine:
        return False
    try:
        view = engine_threads.read(thread_id, limit=1, max_chars=1)
    except EngineError:
        return False
    stopped = False
    for run in view.get("runs") or []:
        if (isinstance(run, dict) and run.get("userMessageId") in mine and run.get("status") in _ACTIVE
                and isinstance(run.get("runId"), str) and run["runId"]):
            try:
                engine_threads.interrupt(thread_id, caller_key=task_id, run_id=run["runId"], reason=ABANDON_REASON,
                                         request_key=_key(f"abandon:{task_id}:{run['runId']}"))
                stopped = True
            except EngineError:
                pass
    return stopped


def abandon(task: dict[str, Any], why: str) -> Optional[str]:
    """시작하지 않은 채 닫힌 Task(거절 · 철회 · 만료 · 인계)가 엔진에 남겼을 수 있는 일을 거둔다 - 거둔 스레드 id, 없으면 None.

    결과를 모르는 시작(시간 초과 · 엔진 실패 · 시작 중의 Nabla 재시작)의 첫 차례는 시작 중에 비용 문을 지났을 수 있다. 그 뒤의 차례는 비용 문이 닫힌 Task 로 거절하지만
    이미 도는 차례와 그 요청(Inbox 의 엔진 줄)은 남는다.
    - 첫 Task 면 그 Task 가 만든 열린 스레드를 멈추고(`interrupt {stop: true}` - 도는 차례 · 대기열 · 위임한 일) 기록을 닫는다(감시자 · Inbox 에서 빠진다).
    - 후속이면 가족의 스레드에서 그 Task 가 낸 메시지의 도는 run 만 멈춘다 - 그 스레드는 앞 Task 의 일과 사람이 Chat 에서 쓴 말을 품으므로 멈추지도 닫지도 않는다.
    엔진의 실패(닿지 않음 · 모름)는 삼킨다. 감사에는 스레드 id 와 까닭만 남는다."""
    task_id = task.get("id")
    if not isinstance(task_id, str) or not on_engine(task):
        return None
    family = _obj(task.get("runner")).get("thread_id")
    if engine_threads.is_nabla_thread_id(family):
        thread_id = family if _stop_own_runs(family, task_id) else None
    else:
        record = engine_threads.started_by(task_id)
        thread_id = record["thread_id"] if record is not None else None
        if thread_id is not None:
            try:
                engine_threads.interrupt(thread_id, caller_key=task_id, stop=True, reason=ABANDON_REASON, request_key=_key(f"abandon:{task_id}"))
            except EngineError:
                pass                        # 엔진이 닿지 않거나 그 스레드를 모른다 - 늦게 오는 차례는 비용 문이 닫힌 Task 로 거절한다
            engine_threads.close(thread_id, reason=why)
    if thread_id is not None:
        from backend import audit

        audit.record(engine_threads.ENGINE_THREAD, "Chat engine work stopped: the task closed before it started",
                     detail={"threadId": thread_id, "caller": "task", "reason": str(why)[:64]}, task_id=task_id, connection=task.get("connection"))
    return thread_id


# ── 엔진의 상태 → Task 의 상태(설계 §4.7) ───────────────────────────────────────
_MISSING = object()


def _status_row(thread_id: str, run_id: Optional[str], watch: Any) -> Any:
    """그 스레드의 묶음 상태 한 줄 - 감시자의 표가 그 run 을 알면 그것, 아니면 엔진에 바로 묻는다. 엔진이 모르는 스레드는 `_MISSING`, 닿지 않으면 None."""
    row = None
    if watch is not None and getattr(watch, "running", False):
        row = watch.status_of(thread_id)
        if row is not None and run_id is not None and run_id not in [r.get("runId") for r in row.get("runs") or [] if isinstance(r, dict)]:
            row = None                      # 감시자의 마지막 읽기가 그 run 을 아직 못 봤다 - 낡은 줄로 끝을 판정하지 않는다
    if row is not None:
        return row
    try:
        answer = engine_threads.statuses([thread_id])
    except EngineError:
        return None
    if thread_id in answer["missing"]:
        return _MISSING
    return answer["threads"].get(thread_id)


def _recorded_run(thread_id: str, message_id: Any) -> Optional[str]:
    """그 메시지의 run id - Nabla 의 스레드 기록에서(감시자가 `reconcile` 로 채운다). 기록에 아직 없으면(감시자가 돌지 않는 프로세스) 엔진의 읽기에서 그 메시지의
    run 을 찾아 기록에도 채운다(`engine_threads.reconcile`). 엔진이 닿지 않으면 None."""
    if not isinstance(message_id, str):
        return None
    record = engine_threads.read_record(thread_id)
    step = engine_threads.step_of(record, message_id) if record is not None else None
    run_id = _obj(step).get("run_id")
    if isinstance(run_id, str) and run_id:
        return run_id
    try:
        view = engine_threads.read(thread_id, limit=1, max_chars=1)
    except EngineError:
        return None
    engine_threads.reconcile(thread_id, view)
    found = next((run.get("runId") for run in view.get("runs") or [] if isinstance(run, dict) and run.get("userMessageId") == message_id), None)
    return found if isinstance(found, str) and found else None


def turns(thread_id: str, run_id: Optional[str]) -> list[dict[str, Any]]:
    """`run_id` 의 차례와 그 뒤의 차례를 새것부터, 끝 답(`finalText`)과 함께. 그 차례가 묶음 밖으로 밀려났으면 묶음이 모두 그 뒤다."""
    runs = [r for r in engine_threads.peek(thread_id, runs=TURNS_READ)["runs"] if isinstance(r, dict) and isinstance(r.get("runId"), str)]
    return _since(runs, run_id)


def _since(runs: list[dict[str, Any]], run_id: Optional[str]) -> list[dict[str, Any]]:
    ids = [r["runId"] for r in runs]
    return runs[:ids.index(run_id) + 1] if run_id in ids else runs


def closing(after: list[dict[str, Any]], *, stopped: bool = False) -> Optional[dict[str, Any]]:
    """그 차례들(새것부터)을 끝낸 차례. 줄 서 있는 것과, 줄 서 있다가 시작하지 않고 걷힌 것은 끝이 아니다: 사람이 먼저 답한 승인의 알림과, 도는 차례가 넘겨받은
    말이 그렇게 걷힌다. 모두 그렇다면 그 일은 시작한 적이 없다 - 가장 새것이 끝이다. `stopped` 면 줄 선 것은 Stop 이 붙잡은 일이라 거기가 끝이다."""
    ran = (r for r in after if (stopped or r.get("status") != "queued") and (r.get("status") != "cancelled" or r.get("startedAt")))
    return next(ran, after[0] if after else None)


def _verdict(status: str, run_id: Optional[str], *, word: Optional[str] = None, text: str = "", truncated: bool = False,
             error: Optional[str] = None) -> dict[str, Any]:
    return {"status": status, "word": word, "run_id": run_id, "final_text": text, "truncated": truncated, "error": error}


def seen(entry: dict[str, Any], *, watch: Any = None) -> Optional[dict[str, Any]]:
    """엔진 run 줄 하나의 지금 모습 - `{status, word, run_id, final_text, truncated, error}`, 모르면 None(엔진이 닿지 않는다 - 부르는 쪽은 상태를 그대로 둔다).

    Task 가 따르는 것은 그 줄의 run 과 **그 뒤의 run** 이다 - 사람이 Chat 에서 끼어든 말, 엔진의 이어가기(배경 작업 · 재시작)가 그 일을 잇는다. 그 가운데 도는 run 이
    있거나 스레드가 남긴 일을 기다리면 도는 중이고, 사람의 답을 기다리는 요청이 있으면 Needs you(`waiting`)다. 다 끝났으면 마지막에 돈 run(`closing`)의 낱말이 끝 상태이고
    그 run 의 `finalText` 가 결과다. 그 뒤에 줄 섰다가 붙잡힌 run 은 사람이 이어 갈 때까지 돌지 않으므로 끝난 것으로 본다(그 줄의 run 이 붙잡혔으면 아직 시작하지 않은
    일이다). 엔진이 그 메시지의 run 을 끝내 보이지 않으면(10분) 받지 못한 것이다."""
    eng = _obj(entry.get("engine"))
    thread_id = eng.get("thread_id")
    if not engine_threads.is_nabla_thread_id(thread_id):
        return _verdict("failed", None, error=GONE)
    run_id = eng.get("run_id") or _recorded_run(thread_id, eng.get("message_id"))
    row = _status_row(thread_id, run_id, watch)
    if row is None:
        return None
    if row is _MISSING:
        return _verdict("failed", run_id, error=GONE)
    runs = [r for r in row.get("runs") or [] if isinstance(r, dict) and isinstance(r.get("runId"), str)]
    ids = [r["runId"] for r in runs]
    stopped = bool(entry.get("stop_requested_at"))
    if run_id is None or not ids:
        age = _age(entry.get("started_at"))
        if age is not None and age > UNACKED:
            return _verdict("failed", run_id, error=NOT_RECEIVED)
        return _verdict("running", run_id)
    after = _since(runs, run_id)
    live = [r for r in after if r.get("status") in _ACTIVE
            or r.get("status") == "queued" and not stopped and (r["runId"] == run_id or r.get("held") is not True)]
    if live or (row.get("status") == "waiting" and not stopped):
        count = row.get("pendingRequestCount")
        needs = isinstance(count, int) and not isinstance(count, bool) and count > 0
        return _verdict("waiting" if needs else "running", run_id, word=(live[0] if live else after[0]).get("status"))
    try:
        ended = turns(thread_id, run_id)
    except EngineError:
        return None
    if stopped:
        # Stop 뒤에 선 run(엔진의 이어가기)은 비용 문이 멈춘 Task 의 것으로 거절해 실패로 끝난다 - 그 Task 의 끝은 그 앞의 run(Stop 이 멈춘 것, 또는 그 전에 끝난 것)이고,
        # 남은 실패도 사람이 멈춘 일이다
        ended = [r for r in ended if r.get("status") != "failed"] or ended
    final = closing(ended, stopped=stopped)
    if final is None:
        return None
    word = final.get("status")
    status = _ENDS.get(word) or ("stopped" if stopped else None)
    if stopped and status == "failed":
        status = "stopped"
    if status is None:
        return _verdict("running", run_id, word=word)
    text = final.get("finalText")
    return _verdict(status, final["runId"], word=word, text=text if isinstance(text, str) else "",
                    truncated=final.get("finalTextTruncated") is True, error=problem_of(final) or FAILED if status == "failed" else None)


def problem_of(run: dict[str, Any]) -> Optional[str]:
    """실패한 run 이 끊긴 까닭 - 엔진이 그 대화에 보이는 문장 그대로다. 까닭을 모르거나 그것을 말하지 않는 옛 엔진이면 None."""
    said = run.get("problem")
    return said if isinstance(said, str) and said else None


def derive(task: dict[str, Any], verdict: Optional[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """엔진의 모습 → (Task 상태, 결과) - `tasks.derive` 의 엔진 판. 모르면 지금 그대로다. 결과의 꼴은 Nabla 실행기의 것과 같다(연결이 읽는 MCP 의 Task 꼴이 바뀌지 않는다)."""
    from backend import tasks

    if verdict is None:
        return str(task.get("status") or "running"), dict(task.get("result") or tasks._EMPTY_RESULT)
    if verdict["status"] in ("running", "waiting"):
        return verdict["status"], {**tasks._EMPTY_RESULT, "run_status": "running"}
    summary, cut = cut_at_token(verdict.get("final_text") or "", tasks.SUMMARY_CHARS)
    result: dict[str, Any] = {"summary": summary, "summary_truncated": bool(cut or verdict.get("truncated")), "run_status": verdict["status"],
                              "outcome": {}, "mock_run": None, "verification": tasks.VERIFICATION}
    if verdict.get("error"):
        result["error"] = verdict["error"][:500]
    return verdict["status"], result
