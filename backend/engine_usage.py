"""채팅 엔진의 턴 사용량 보고(포크 계약 4.3b, D671) - 받기 · 한 번만 적기 · 읽기.

엔진은 provider 턴 하나가 끝날 때마다(`completed` · `failed` · `interrupted` · `cancelled`) 그 턴의 토큰 수를 `POST /usage` 로 보낸다. 이 모듈은 그 보고를
감사 원장의 `usage.sample` 한 줄(`transport: "engine"`, D169)로 적고 Usage 화면(`backend/usage_summary.py`)이 읽게 낸다.

- **관측이지 입구가 아니다.** 비용 문(`backend/spend_chat_engine.py`, 결제 보호 경로)과 그 판정표는 이 보고를 읽지 않고, 이 모듈도 문을 부르지 않는다. 보고로 턴을
  판정 · 거절 · 청구하지 않으며 돈으로 바꾸지 않는다 - 구독 CLI 턴은 토큰만이다(D320 · D487). 새 DB 표도 없다(`db.py` · `migrations/**` 는 DB 보호 경로).
- **한 턴은 한 번만 센다.** 열쇠는 `providerTurnId` 의 해시(`span_id` = `engine-turn-<32 hex>`)다. 같은 턴이 다시 오면 아무것도 적지 않고 `recorded: false` 다(오류가 아니다).
  처음 부를 때 보존 창(90일)의 감사 파일에서 이미 적은 열쇠를 모으고, 그 뒤에는 이 프로세스가 적은 열쇠를 더한다 - 엔진이 다시 켜져도(엔진은 다시 보내지 않지만) 두 번 세지 않는다.
- **합계는 주 에이전트 + `otherUsage`다.** 엔진의 주 칸은 주 에이전트 몫이고 Claude 의 네이티브 하위 에이전트 · 압축 몫은 `otherUsage` 에 따로 온다(계약 4.3b) - 둘을 더해
  `tokens_total` 로 적는다. 셀 수 없는 몫이 있는 턴(`usageStatus` 가 `complete` 가 아니거나, `hasSubagents` 인데 `otherUsage` 가 없다)은 `floor: true` 다(하한).
  이어받은 세션의 앞선 합계가 딸린 몫으로 적힌 줄은 읽을 때 `tracking_kinds.read_usage` 가 거른다(원장은 그대로다).
- **글은 싣지 않는다.** 보고에는 처음부터 프롬프트 · 답 · 제목이 없고, 폴더 경로도 원장에 적지 않는다 - 경로는 Nabla 프로젝트 열쇠로만 바꿔 남긴다.
  그 폴더는 등록된 프로젝트 폴더(클론 · worktree 뿌리)와 글로만 견준다(`reported_project_key`) - 엔진 연결이 보낸 경로로 git 을 띄우거나 파일 시스템을 만지지
  않는다(UNC 공유를 여는 것만으로 SMB 인증이 나갈 수 있다). 등록된 폴더가 아니면 프로젝트 없음이다.
- **어느 연결의 보고인가.** 능력 `chat_engine` 을 가진 연결이면 어느 것이든 제 길로 보고한다(두 번째 엔진도 정당하다). 원장 행의 `connection` 이 그 연결 id 이고
  Usage 는 그것으로 엔진을 가른다(`iter_turns` 의 `connection`).
- **Del 의 중계 몫도 여기서 읽는다(D671 결정 11).** 채팅 엔진의 Del 은 Codex 위에서 Nabla 의 모델 중계로 OpenRouter 를 부른다(D673) - 그 돈은 엔진의 보고가 아니라
  중계 자신의 감사 줄(`RELAY_KIND`, 요청 하나에 USD 하나)이 정본이다. 같은 파일을 한 번 읽어 두 줄을 함께 모은다(`relay_rows` · `iter_relay`).
- **엔진 자기 스캐너는 여기 없다.** 엔진의 `/usage` 페이지가 디스크의 모든 transcript 를 훑어 내는 숫자는 Nabla 의 Usage 에 들지 않는다(플랫폼 설계 4, 이중 계산 방지) -
  Nabla 가 세는 엔진 몫은 이 보고뿐이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterator, Optional

from backend import audit, chat_engine, engine_threads, tracking_kinds
from backend.chat_engine import EngineError

TRANSPORT = "engine"
KIND = "usage.sample"
SPAN_PREFIX = "engine-turn-"
#: 채팅 엔진의 Del 이 모델 중계(D673)로 부른 요청 하나의 감사 줄 - `del_relay.RELAY_AUDIT` 와 같은 낱말이다(Del 은 공개판에 없어 import 하지 않는다)
RELAY_KIND = "del.relay"
#: 엔진이 기본 instance(특화 에이전트가 아닌 것)로 돈 턴의 감사 행 `agent_id` - `usage.*` 행은 에이전트 칸이 있어야 한다(`audit._emit`). 화면은 행의 instance 로 이름을 짓는다
BASIC_AGENT = "engine"
STATUSES = ("completed", "failed", "interrupted", "cancelled")
USAGE_STATUSES = ("complete", "partial", "unavailable")
_COUNTS = ("inputTokens", "outputTokens", "cachedInputTokens", "cacheCreationTokens", "reasoningTokens")
_AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_ATOM_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,69}$")
_ORDINAL_RE = re.compile(r":ordinal:(\d{1,9})(?::|$)")
_PROJECT_ID = re.compile(r"[0-9a-f]{16}")
_MODEL_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,256}$")      # provider 가 보고한 모델 이름 - 제어 글자만 막는다(꼴이 틀린 400 은 엔진이 그 보고를 버린다)
_EFFORT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAX_INT = 2 ** 53


@dataclass
class Snapshot:
    """한 번의 조회에서 함께 읽은 엔진 턴과 중계 요청."""
    engine: list[dict[str, Any]] = field(default_factory=list)
    relay: list[dict[str, Any]] = field(default_factory=list)

    def add(self, line: bytes) -> None:
        if (doc := _engine_row(line)) is not None:
            self.engine.append(doc)
        elif (doc := _relay_row(line)) is not None:
            self.relay.append(doc)

    def extend(self, other: Snapshot) -> None:
        self.engine.extend(other.engine)
        self.relay.extend(other.relay)


@dataclass
class _ChatStats:
    """일별 요약 캐시 안의 채팅 턴 누적 칸(D927)."""
    turns: int = 0
    tokens: int = 0
    unknown_turns: int = 0
    floor_turns: int = 0
    relay_turns: int = 0
    free: int = 0
    last_at: Optional[str] = None

    def add(self, *, tokens: Optional[int], floor: bool, relayed: bool, at: Optional[str]) -> None:
        self.turns += 1
        if tokens is None:
            self.unknown_turns += 1
        else:
            self.tokens += tokens
        if floor:
            self.floor_turns += 1
        if relayed:
            self.relay_turns += 1
        else:
            self.free += 1
        if at and (self.last_at is None or at > self.last_at):
            self.last_at = at


@dataclass
class _LocalDayBucket:
    """감사 파일 하나에서 같은 로컬 달력일로 묶인 집계 조각(D927)."""
    plain_totals: _ChatStats = field(default_factory=_ChatStats)
    plain_by_agent: dict[tuple[Optional[str], Optional[str], Optional[str]], _ChatStats] = field(default_factory=dict)
    plain_by_model: dict[tuple[Optional[str], bool], _ChatStats] = field(default_factory=dict)
    plain_by_project: dict[tuple[Optional[str], Optional[str]], _ChatStats] = field(default_factory=dict)
    plain_threads: set[str] = field(default_factory=set)
    linked_turns: list[dict[str, Any]] = field(default_factory=list)
    relay_entries: list[tuple[Optional[str], Optional[str], float, Optional[str]]] = field(default_factory=list)
    has_relayed_turn: bool = False


@dataclass
class _DayRollup:
    """일별 감사 파일 하나의 파생 요약 캐시(D927). 파일 stat 이 바뀌면 `_Day` 와 함께 갈린다."""
    tz_sig: tuple[Any, ...]
    platform_ids: frozenset[str]
    has_engine: bool
    last_relay_model: Optional[str]
    lineage_parents: dict[str, str]
    lineage_team_agents: dict[str, str]
    buckets: dict[str, _LocalDayBucket]
    day_ref: "_Day"


@dataclass
class WindowRollups:
    """기간 조회 한 번이 쓰는 일별 요약 묶음과 창 밖 계보 · 보고 여부(D927)."""
    rollups: list[_DayRollup]
    lineage_parents: dict[str, str]
    lineage_team_agents: dict[str, str]
    has_engine: bool
    relay_model: Optional[str]


@dataclass
class _Day:
    stat: os.stat_result
    offset: int                  # 마지막 LF 바로 뒤. 끝에 남은 글은 다음 조회에서 다시 읽는다.
    checksum: Any                # offset 까지의 SHA-256 상태. 덧붙일 때는 복사본만 갱신한다.
    complete: Snapshot
    tail: Snapshot
    rollup: Optional[_DayRollup] = None


@dataclass
class _Ledger:
    scan_lock: threading.Lock = field(default_factory=threading.Lock)
    record_lock: threading.Lock = field(default_factory=threading.Lock)
    days: dict[str, _Day] = field(default_factory=dict)
    seen: Optional[set[str]] = None
    # 창 밖 오래된 일별 파일의 작은 계보 · 보고 여부 · 마지막 중계 모델 캐시(D927 - 파일 (ino, size, mtime_ns) 로 키잉)
    older_lineage: dict[str, tuple[tuple[int, int, int], dict[str, str], dict[str, str]]] = field(default_factory=dict)
    older_has_engine: dict[str, tuple[tuple[int, int, int], bool]] = field(default_factory=dict)
    older_relay_model: dict[str, tuple[tuple[int, int, int], Optional[str]]] = field(default_factory=dict)


_lock = threading.Lock()
_ledgers: dict[Path, _Ledger] = {}


def _ledger(root: Path) -> _Ledger:
    with _lock:
        if root not in _ledgers:
            _ledgers[root] = _Ledger()
        return _ledgers[root]


#: 폴더 → 프로젝트 열쇠. `projects.key_for_path` 는 폴더마다 git 을 한 번 띄우므로(수십 ms) 잰 값을 둔다. 크기를 넘으면 가장 오래 안 쓴 것 하나만 내보낸다 -
#: 통째로 비우면 run 폴더가 상한보다 많은 설치에서 요청마다 전부 다시 잰다. 등록부가 바뀔 때만 통째로 비운다
PROJECT_KEY_CACHE = 4096
_project_keys: "OrderedDict[str, Optional[str]]" = OrderedDict()
_project_version: list[Optional[str]] = [None]   # 프로젝트 등록부의 (mtime, 크기) - 바뀌면 위 표를 비운다
_project_lock = threading.Lock()                 # 표만 지킨다 - git 은 잠금 밖에서 돈다

# 비용 문이 받은 차례의 노력 단계를 이 프로세스에서 잠시 쥔다 - 사용량 보고에는 effort 가 없다(D914)
EFFORT_CACHE = 4096
_efforts: "OrderedDict[tuple[Optional[str], Optional[str]], str]" = OrderedDict()
_effort_lock = threading.Lock()


def note_effort(run_id: Optional[str], attempt_id: Optional[str], effort: Any) -> None:
    """허락한 차례의 effort 를 (run_id, attempt_id) 로 기억한다(가장 최근 4,096개). 꼴이 안 맞거나 둘 다 비면 적지 않는다."""
    if not isinstance(effort, str) or not _EFFORT_RE.fullmatch(effort):
        return
    run = run_id if isinstance(run_id, str) and run_id else None
    attempt = attempt_id if isinstance(attempt_id, str) and attempt_id else None
    if run is None and attempt is None:
        return
    key = (run, attempt)
    with _effort_lock:
        _efforts[key] = effort
        _efforts.move_to_end(key)
        while len(_efforts) > EFFORT_CACHE:
            _efforts.popitem(last=False)


def _effort_of(run_id: Optional[str], attempt_id: Optional[str]) -> Optional[str]:
    run = run_id if isinstance(run_id, str) and run_id else None
    attempt = attempt_id if isinstance(attempt_id, str) and attempt_id else None
    if run is None and attempt is None:
        return None
    with _effort_lock:
        if (run, attempt) in _efforts:
            return _efforts[(run, attempt)]
        if run is not None and attempt is not None and (run, None) in _efforts:
            return _efforts[(run, None)]
        if run is not None and attempt is None:
            for (k_run, _), value in reversed(_efforts.items()):
                if k_run == run:
                    return value
    return None


def _invalid(message: str) -> EngineError:
    return EngineError(400, "invalid_request", message)


def _root(data_root: Optional[Path]) -> Path:
    if data_root is None:
        from backend import api_auth

        data_root = api_auth.root()
    return Path(data_root).resolve()


# ── 검사 ─────────────────────────────────────────────────────────────────
def _count(value: Any, key: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < _MAX_INT:
        raise _invalid(f"turnTokenUsage.{key} must be a whole number or null")
    return value


def _time(body: dict[str, Any], key: str) -> Optional[datetime]:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise _invalid(f"{key} must be an ISO time or null")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise _invalid(f"{key} must be an ISO time or null") from None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)


def _usage(body: dict[str, Any]) -> dict[str, Any]:
    raw = body.get("turnTokenUsage")
    if not isinstance(raw, dict):
        raise _invalid("turnTokenUsage must be an object")
    out: dict[str, Any] = {key: _count(raw.get(key), key) for key in _COUNTS}
    status = raw.get("usageStatus")
    if status not in USAGE_STATUSES:
        raise _invalid("turnTokenUsage.usageStatus must be complete, partial or unavailable")
    out["usageStatus"] = status
    models = raw.get("models")
    if models is not None and (not isinstance(models, list) or len(models) > 32
                               or any(not isinstance(m, str) or not _MODEL_RE.fullmatch(m) for m in models)):
        raise _invalid("turnTokenUsage.models must be a list of model names or null")
    out["models"] = models
    has_subagents = raw.get("hasSubagents", False)
    if not isinstance(has_subagents, bool):
        raise _invalid("turnTokenUsage.hasSubagents must be true or false")
    out["hasSubagents"] = has_subagents
    other = raw.get("otherUsage")
    if other is not None:
        if not isinstance(other, dict):
            raise _invalid("turnTokenUsage.otherUsage must be an object or null")
        other = {"inputTokens": _count(other.get("inputTokens"), "otherUsage.inputTokens"),
                 "outputTokens": _count(other.get("outputTokens"), "otherUsage.outputTokens")}
    out["otherUsage"] = other
    return out


def report(body: Any) -> dict[str, Any]:
    """계약 4.3b 의 몸 → 검사한 칸. 모르는 칸은 버린다(엔진이 칸을 더해도 받는다). 틀린 꼴은 400 `invalid_request` 다."""
    body = chat_engine._object(body)
    text = chat_engine._optional_text
    thread = chat_engine._required_thread(body)
    turn = body.get("providerTurnId")
    if not isinstance(turn, str) or not chat_engine._RUN_RE.fullmatch(turn):
        raise _invalid("providerTurnId must be the engine provider turn id")
    status = body.get("status")
    if status not in STATUSES:
        raise _invalid("status must be one of " + ", ".join(STATUSES))
    instance = body.get("instanceId")
    if not isinstance(instance, str) or not chat_engine._INSTANCE_RE.fullmatch(instance):
        raise _invalid("instanceId must be the provider instance id")
    driver = body.get("driver")
    if not isinstance(driver, str) or not chat_engine._INSTANCE_RE.fullmatch(driver):
        raise _invalid("driver must be the provider driver name")
    agent = body.get("agentId")
    if agent is not None and (not isinstance(agent, str) or not _AGENT_RE.fullmatch(agent)):
        raise _invalid("agentId must be a specialized agent id or null")
    model = body.get("model")
    if model is not None and (not isinstance(model, str) or not _MODEL_RE.fullmatch(model)):
        raise _invalid("model must be a model name or null")
    path = body.get("workspacePath")
    if path is not None and (not isinstance(path, str) or not 0 < len(path) <= 4096 or "\x00" in path):
        raise _invalid("workspacePath must be a folder path or null")
    subagent = body.get("subagent", False)
    if not isinstance(subagent, bool):
        raise _invalid("subagent must be true or false")
    return {"threadId": thread, "providerTurnId": turn, "status": status, "instanceId": instance, "driver": driver,
            "agentId": agent, "model": model, "workspacePath": path, "subagent": subagent,
            "runId": text(body, "runId", chat_engine._RUN_RE, "the engine run id"),
            "attemptId": text(body, "attemptId", chat_engine._RUN_RE, "the engine attempt id"),
            "parentThreadId": text(body, "parentThreadId", chat_engine._THREAD_RE, "the engine thread id"),
            "startedAt": _time(body, "startedAt"), "completedAt": _time(body, "completedAt"),
            "usage": _usage(body)}


# ── 합계 ─────────────────────────────────────────────────────────────────
def totals(usage: dict[str, Any]) -> dict[str, Any]:
    """주 에이전트 칸 + `otherUsage` → 원장의 칸. 아무 수도 없으면 토큰을 모른다(None) - 0 으로 치지 않는다."""
    other = usage.get("otherUsage") or {}
    parts_in = [usage.get("inputTokens"), other.get("inputTokens")]
    parts_out = [usage.get("outputTokens"), other.get("outputTokens")]
    known_in = [n for n in parts_in if n is not None]
    known_out = [n for n in parts_out if n is not None]
    tokens_in = sum(known_in) if known_in else None
    tokens_out = sum(known_out) if known_out else None
    total = None if tokens_in is None and tokens_out is None else (tokens_in or 0) + (tokens_out or 0)
    floor = (usage.get("usageStatus") != "complete" or (usage.get("hasSubagents") and not usage.get("otherUsage"))
             or tokens_in is None or tokens_out is None)
    return {"tokens_in": tokens_in, "tokens_out": tokens_out, "tokens_total": total,
            "tokens_cached": usage.get("cachedInputTokens"), "floor": bool(floor and total is not None)}


def span_of(provider_turn_id: str) -> str:
    return SPAN_PREFIX + hashlib.sha256(provider_turn_id.encode("utf-8")).hexdigest()[:32]


def _atom(value: str) -> str:
    """원장의 세션 · 과제 칸에 넣을 수 있는 꼴(`audit._session_id` 의 `chat:` 꼬리) - 아니면 해시로 바꾼다."""
    return value if _ATOM_RE.fullmatch(value) else "h-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:40]


def _ordinal(run_id: Optional[str]) -> int:
    match = _ORDINAL_RE.search(run_id or "")
    return max(1, int(match.group(1))) if match else 1


def project_key(path: Optional[str]) -> Optional[str]:
    """Nabla 자기 run 의 `workspace` → 프로젝트 열쇠(`projects.key_for_path` - git 으로 저장소 신원을 잰다). Nabla 가 지은 run 기록의 폴더에만 쓴다 -
    엔진 연결이 보고한 폴더는 `reported_project_key` 다. 못 정하면 None."""
    if not path:
        return None
    from backend import projects

    try:
        stat = projects._registry_path().stat()
        version = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        return None                                     # 등록부가 없으면 어느 폴더도 프로젝트가 아니다
    with _project_lock:
        if _project_version[0] != version:
            _project_keys.clear()                       # 프로젝트를 더하거나 지우면 다시 잰다
            _project_version[0] = version
        if path in _project_keys:
            _project_keys.move_to_end(path)
            return _project_keys[path]
    try:
        key = projects.key_for_path(path)
    except Exception:  # noqa: BLE001 - 폴더가 사라졌거나 git 이 답하지 못해도 보고는 적는다(프로젝트 없음)
        key = None
    with _project_lock:
        if _project_version[0] == version:
            _project_keys[path] = key
            _project_keys.move_to_end(path)
            while len(_project_keys) > PROJECT_KEY_CACHE:
                _project_keys.popitem(last=False)
    return key


_DRIVE = re.compile(r"^[A-Za-z]:/")


def _folder_text(raw: Any) -> Optional[str]:
    """엔진이 적은 폴더 글 → 견줄 꼴(구분자 `/`, `.` · `..` 를 글로만 풀고, Windows 드라이브면 소문자). 파일 시스템을 만지지 않는다.
    UNC · 장치 경로(`\\\\server\\share`, `\\\\?\\…`, `\\\\.\\…`, `\\??\\…`) · 상대 경로 · 드라이브 자리 밖의 콜론(대체 데이터 흐름 · 장치 이름) · 제어 글자는 None 이다 -
    그 글로는 아무것도 찾지 않는다."""
    if not isinstance(raw, str) or not raw or len(raw) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    text = raw.replace("\\", "/")
    if text.startswith("//") or text.startswith("/??/"):
        return None
    drive = bool(_DRIVE.match(text))
    if not drive and not text.startswith("/"):
        return None
    if ":" in (text[2:] if drive else text):
        return None
    head, rest = (text[:2], text[2:]) if drive else ("", text)
    parts: list[str] = []
    for part in rest.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    body = "/" + "/".join(parts)
    return (head + body).lower() if drive else body


def _registered_folders() -> list[tuple[str, str]]:
    """등록된 프로젝트의 폴더(클론 · worktree 뿌리) → `[(견줄 꼴, 프로젝트 열쇠)]`, 긴 것부터. 등록부만 읽는다(git 을 띄우지 않는다)."""
    from backend import projects

    found: list[tuple[str, str]] = []
    for project in projects.list_projects(include_hidden=True):
        key = project.get("project_key")
        folders = [clone.get("path") for clone in project.get("clones") or [] if isinstance(clone, dict)]
        folders.append(project.get("worktree_root"))
        for folder in folders:
            text = _folder_text(folder) if isinstance(key, str) else None
            if text:
                found.append((text, key))
    return sorted(found, key=lambda pair: -len(pair[0]))


def reported_project_key(path: Optional[str]) -> Optional[str]:
    """엔진이 보고한 폴더(`workspacePath`) → 프로젝트 열쇠. 등록된 폴더(클론 · worktree 뿌리)와 그 아래만 글로 견준다 - git 을 띄우거나 그 폴더를 열지 않는다
    (엔진 연결이 보낸 글은 이 PC 의 아무 경로나 원격 공유일 수 있다). 등록된 폴더가 아니거나 UNC · 장치 경로면 None(프로젝트 없음)이다. 보고를 막지 않는다."""
    text = _folder_text(path)
    if text is None:
        return None
    try:
        folders = _registered_folders()
    except Exception:  # noqa: BLE001 - 등록부를 못 읽어도 보고는 적는다(프로젝트 없음)
        return None
    for folder, key in folders:
        if text == folder or text.startswith(folder.rstrip("/") + "/"):
            return key
    return None


def _project_id(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    from backend import projects

    try:
        return projects.project_id(key)
    except Exception:  # noqa: BLE001 - id 를 못 지어도 보고는 적는다(프로젝트 이름 대신 `Project`)
        return None


# ── 한 번만 적기 ──────────────────────────────────────────────────────────
def _audit_files(root: Path) -> list[Path]:
    folder = root / "audit"
    # glob 은 폴더를 읽지 못해도 빈 목록을 줄 수 있다. 첫 실행에서 폴더가 없는 경우만 비어 있다.
    try:
        files = list(folder.iterdir())
    except FileNotFoundError:
        return []
    return sorted(p for p in files if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.jsonl", p.name) and not p.is_symlink())


def _engine_row(line: bytes) -> Optional[dict[str, Any]]:
    if SPAN_PREFIX.encode() not in line:
        return None
    try:
        doc = json.loads(line)
    except (ValueError, UnicodeError):
        return None
    payload = doc.get("payload") if isinstance(doc, dict) else None
    if (not isinstance(payload, dict) or doc.get("kind") != KIND or payload.get("transport") != TRANSPORT
            or not str(payload.get("span_id") or "").startswith(SPAN_PREFIX)):
        return None
    return doc


def _relay_row(line: bytes) -> Optional[dict[str, Any]]:
    """Del 의 모델 중계가 남긴 요청 하나의 줄(`RELAY_KIND`) - 몸(`detail`)은 JSON 글이다. 아니면 None."""
    if RELAY_KIND.encode() not in line:
        return None
    try:
        doc = json.loads(line)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(doc, dict) or doc.get("kind") != RELAY_KIND:
        return None
    detail = doc.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            return None
    return {**doc, "detail": detail} if isinstance(detail, dict) else None


def _can_resume(stream: BinaryIO, stat: os.stat_result, old: _Day) -> bool:
    if not os.path.samestat(old.stat, stat) or stat.st_size < old.stat.st_size:
        return False

    # 조회 사이에 중간 행 수정과 덧붙이기가 함께 일어날 수 있다. 확정된 부분 전체를 대조하되
    # 일치하면 JSON 분류는 건너뛴다. 마지막 LF 뒤의 미완성 줄은 항상 다시 읽는다.
    checksum = hashlib.sha256()
    remaining = old.offset
    while remaining:
        chunk = stream.read(min(remaining, 256 * 1024))
        if not chunk:
            raise OSError("Ledger truncated while reading")
        checksum.update(chunk)
        remaining -= len(chunk)
    return checksum.digest() == old.checksum.digest()


def _read_day(path: Path, old: Optional[_Day]) -> _Day:
    with path.open("rb") as stream:
        # Windows 에서는 경로 stat 과 핸들 fstat 의 ctime 이 다를 수 있다. 비교와 읽기에 같은 핸들을 쓴다.
        stat = os.fstat(stream.fileno())
        if (old and os.path.samestat(old.stat, stat) and old.stat.st_size == stat.st_size
                and old.stat.st_mtime_ns == stat.st_mtime_ns and old.stat.st_ctime_ns == stat.st_ctime_ns):
            return old

        added, tail = Snapshot(), Snapshot()
        if old and _can_resume(stream, stat, old):
            offset, complete = old.offset, old.complete
            checksum = old.checksum.copy()
        else:
            offset, complete = 0, Snapshot()
            checksum = hashlib.sha256()
        stream.seek(offset)
        while offset < stat.st_size:
            line = stream.readline(stat.st_size - offset)
            if not line:
                raise OSError("Ledger truncated while reading")
            if not line.endswith(b"\n"):
                # 마지막 JSON 이 개행 없이도 완전하면 종전처럼 한 번 보여 주되 확정분에는 합치지 않는다.
                tail.add(line)
                break
            added.add(line)
            checksum.update(line)
            offset += len(line)
    # 읽기 도중 실패하면 이전 캐시와 위치가 함께 살아 있어야 재시도 때 중복되지 않는다.
    complete.extend(added)
    return _Day(stat, offset, checksum, complete, tail)


def _stat_sig(st: os.stat_result) -> tuple[int, int, int]:
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _tz_sig() -> tuple[Any, ...]:
    return (time.tzname, time.timezone, time.altzone)


def _is_team_agent(agent_id: Optional[str]) -> bool:
    if not isinstance(agent_id, str) or not agent_id:
        return False
    name = agent_id.removeprefix(chat_engine.NABLA_INSTANCE_PREFIX)
    return name.startswith(("squad--", "team--"))


def _prune_ledger(ledger: _Ledger, keep: set[str]) -> None:
    for store in (ledger.days, ledger.older_lineage, ledger.older_has_engine, ledger.older_relay_model):
        for name in set(store) - keep:
            del store[name]


def _turn_dict(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    payload = tracking_kinds.read_usage(doc["payload"])
    stamp = payload.get("completed_at") or payload.get("started_at") or doc.get("ts")
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone()
    day = local.date().isoformat()
    return {
        "date": day,
        "at": moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "agent_id": None if doc.get("agent_id") == BASIC_AGENT else doc.get("agent_id"),
        "instance": payload.get("instance"),
        "driver": payload.get("driver"),
        "model": payload.get("model"),
        "effort": payload.get("effort") if isinstance(payload.get("effort"), str) and payload.get("effort") else None,
        "status": payload.get("status") if isinstance(payload.get("status"), str) and payload.get("status") else None,
        "seconds": _number(payload.get("seconds")),
        "tokens_total": payload.get("tokens_total"),
        "floor": bool(payload.get("floor")),
        "project_key": doc.get("project_key"),
        "project_id": payload["project_id"] if _PROJECT_ID.fullmatch(str(payload.get("project_id") or "")) else None,
        "thread_id": payload.get("thread_id"),
        "parent_thread_id": payload.get("parent_thread_id"),
        "connection": doc.get("connection") if isinstance(doc.get("connection"), str) and doc.get("connection") else None,
        "subagent": bool(payload.get("subagent")),
    }


def _day_rollup(day: _Day, platform_ids: frozenset[str]) -> _DayRollup:
    """`_Day` 하나를 로컬 날짜별 요약으로 접어 캐시한다(D927). 같은 파일의 다음 조회는 행을 다시 풀지 않는다."""
    tz = _tz_sig()
    cached = day.rollup
    if cached is not None and cached.tz_sig == tz and cached.platform_ids == platform_ids:
        return cached
    buckets: dict[str, _LocalDayBucket] = {}
    lineage_parents: dict[str, str] = {}
    lineage_team_agents: dict[str, str] = {}
    engine_rows = (*day.complete.engine, *day.tail.engine)
    for doc in engine_rows:
        turn = _turn_dict(doc)
        if turn is None:
            continue
        tid = turn["thread_id"]
        pid = turn["parent_thread_id"]
        aid = turn["agent_id"]
        is_team = _is_team_agent(aid)
        if isinstance(tid, str) and tid:
            if isinstance(pid, str) and pid and tid not in lineage_parents:
                lineage_parents[tid] = pid
            if is_team and tid not in lineage_team_agents:
                lineage_team_agents[tid] = aid
        bucket = buckets.setdefault(turn["date"], _LocalDayBucket())
        relayed = aid in platform_ids and turn["driver"] == "codex"
        if relayed:
            bucket.has_relayed_turn = True
        if is_team or (isinstance(pid, str) and pid):
            bucket.linked_turns.append(turn)
        else:
            if isinstance(tid, str) and tid:
                bucket.plain_threads.add(tid)
            tokens, floor, at = turn["tokens_total"], turn["floor"], turn["at"]
            bucket.plain_totals.add(tokens=tokens, floor=floor, relayed=relayed, at=at)
            akey = (aid, turn["instance"], turn["connection"])
            bucket.plain_by_agent.setdefault(akey, _ChatStats()).add(tokens=tokens, floor=floor, relayed=relayed, at=at)
            mkey = (turn["model"], relayed)
            bucket.plain_by_model.setdefault(mkey, _ChatStats()).add(tokens=tokens, floor=floor, relayed=relayed, at=at)
            pkey = (turn["project_id"], turn["project_key"])
            bucket.plain_by_project.setdefault(pkey, _ChatStats()).add(tokens=tokens, floor=floor, relayed=relayed, at=at)

    last_relay_model: Optional[str] = None
    for doc in (*day.complete.relay, *day.tail.relay):
        detail = doc["detail"]
        model = detail.get("model")
        if isinstance(model, str) and model:
            last_relay_model = model
        usd = _number(detail.get("usd"))
        ld = _local_day(doc.get("ts"))
        if usd is not None and ld is not None:
            bucket = buckets.setdefault(ld[0], _LocalDayBucket())
            bucket.relay_entries.append((
                doc.get("agent") if isinstance(doc.get("agent"), str) else None,
                model if isinstance(model, str) else None,
                usd,
                ld[1],
            ))

    rollup = _DayRollup(
        tz_sig=tz,
        platform_ids=platform_ids,
        has_engine=bool(engine_rows),
        last_relay_model=last_relay_model,
        lineage_parents=lineage_parents,
        lineage_team_agents=lineage_team_agents,
        buckets=buckets,
        day_ref=day,
    )
    day.rollup = rollup
    return rollup


def _older_file_lineage(path: Path, ledger: _Ledger) -> tuple[dict[str, str], dict[str, str]]:
    """창 밖 오래된 날 파일에서 스레드→부모 · 스레드→팀의 작은 연결만 뽑아 캐시한다(D927)."""
    try:
        st = path.stat()
    except OSError:
        return {}, {}
    sig = _stat_sig(st)
    day_hit = ledger.days.get(path.name)
    if day_hit is not None and _stat_sig(day_hit.stat) == sig and day_hit.rollup is not None:
        return day_hit.rollup.lineage_parents, day_hit.rollup.lineage_team_agents
    cached = ledger.older_lineage.get(path.name)
    if cached is not None and cached[0] == sig:
        return cached[1], cached[2]
    parents: dict[str, str] = {}
    teams: dict[str, str] = {}
    span_bytes = SPAN_PREFIX.encode()
    try:
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            sig = _stat_sig(st)
            for line in stream:
                if span_bytes not in line:
                    continue
                if b"parent_thread_id" not in line and b"squad--" not in line and b"team--" not in line:
                    continue
                doc = _engine_row(line)
                if doc is None:
                    continue
                payload = doc["payload"]
                tid = payload.get("thread_id")
                if not isinstance(tid, str) or not tid:
                    continue
                pid = payload.get("parent_thread_id")
                if isinstance(pid, str) and pid and tid not in parents:
                    parents[tid] = pid
                aid = None if doc.get("agent_id") == BASIC_AGENT else doc.get("agent_id")
                if _is_team_agent(aid) and tid not in teams:
                    teams[tid] = aid
    except OSError:
        return {}, {}
    ledger.older_lineage[path.name] = (sig, parents, teams)
    return parents, teams


def _file_has_engine(path: Path, ledger: _Ledger) -> bool:
    """창 밖 파일에 엔진 보고 줄이 하나라도 있는지 빠르게 확인하고 파일 stat 으로 캐시한다(D927)."""
    try:
        st = path.stat()
    except OSError:
        return False
    sig = _stat_sig(st)
    day_hit = ledger.days.get(path.name)
    if day_hit is not None and _stat_sig(day_hit.stat) == sig:
        return bool(day_hit.complete.engine or day_hit.tail.engine)
    cached = ledger.older_has_engine.get(path.name)
    if cached is not None and cached[0] == sig:
        return cached[1]
    span_bytes = SPAN_PREFIX.encode()
    found = False
    try:
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            sig = _stat_sig(st)
            for line in stream:
                if span_bytes in line and _engine_row(line) is not None:
                    found = True
                    break
    except OSError:
        return False
    ledger.older_has_engine[path.name] = (sig, found)
    return found


def _file_last_relay_model(path: Path, ledger: _Ledger) -> Optional[str]:
    """창 밖 파일에서 마지막 Del 중계 모델 이름을 찾아 파일 stat 으로 캐시한다(D927)."""
    try:
        st = path.stat()
    except OSError:
        return None
    sig = _stat_sig(st)
    day_hit = ledger.days.get(path.name)
    if day_hit is not None and _stat_sig(day_hit.stat) == sig:
        for doc in reversed((*day_hit.complete.relay, *day_hit.tail.relay)):
            model = doc["detail"].get("model")
            if isinstance(model, str) and model:
                return model
        return None
    cached = ledger.older_relay_model.get(path.name)
    if cached is not None and cached[0] == sig:
        return cached[1]
    relay_bytes = RELAY_KIND.encode()
    model: Optional[str] = None
    try:
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            sig = _stat_sig(st)
            for line in stream:
                if relay_bytes not in line:
                    continue
                doc = _relay_row(line)
                if doc is None:
                    continue
                cand = doc["detail"].get("model")
                if isinstance(cand, str) and cand:
                    model = cand
    except OSError:
        return None
    ledger.older_relay_model[path.name] = (sig, model)
    return model


def snapshot(data_root: Optional[Path] = None, *, since_day: Optional[str] = None,
             until_day: Optional[str] = None) -> Snapshot:
    """감사 파일을 오래된 날부터 읽는다. `since_day` · `until_day` 를 주면 그 날짜 범위의 파일만 읽는다(D927).
    같은 뿌리의 조회끼리만 캐시를 공유하고 기록은 기다리지 않는다."""
    root = _root(data_root)
    audit.flush(timeout=1.0)
    ledger = _ledger(root)
    result = Snapshot()
    with ledger.scan_lock:
        try:
            all_files = _audit_files(root)
        except OSError:
            return result
        cache = ledger.days
        files = [
            path for path in all_files
            if (not since_day or path.stem >= since_day) and (not until_day or path.stem <= until_day)
        ]
        for path in files:
            try:
                day = cache[path.name] = _read_day(path, cache.get(path.name))
            except OSError:
                continue
            result.extend(day.complete)
            result.extend(day.tail)
        _prune_ledger(ledger, {path.name for path in all_files})
    return result


def window_rollups(start: str, end: str, *, platform_ids: frozenset[str],
                   data_root: Optional[Path] = None) -> WindowRollups:
    """Usage 기간 `[start, end]` 에 필요한 날 파일(`start - 1d` ~ `end + 1d`)만 읽고 일별 요약 캐시를 돌려준다(D927).

    창 밖의 오래된 파일은 평소에는 열지 않는다. 창 안의 위임 차례가 아직 풀리지 않은 부모 스레드를 가리키거나,
    창 안에 보고가 없어 전체 보고 여부를 확인할 때, 또는 중계 턴이 있는데 창 안에 중계 줄이 없을 때만
    가장 최근 파일부터 거슬러 올라가 필요한 만큼만 읽고 작은 연결을 기억한다."""
    root = _root(data_root)
    audit.flush(timeout=1.0)
    since_day = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    until_day = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
    ledger = _ledger(root)
    with ledger.scan_lock:
        try:
            all_files = _audit_files(root)
        except OSError:
            return WindowRollups([], {}, {}, False, None)
        _prune_ledger(ledger, {path.name for path in all_files})
        cache = ledger.days
        now_utc = datetime.now(timezone.utc).date()
        live_days = {now_utc.isoformat(), (now_utc - timedelta(days=1)).isoformat()}
        window_files = [
            path for path in all_files
            if (since_day <= path.stem <= until_day) or (path.stem >= since_day and path.stem in live_days)
        ]
        window_names = {path.name for path in window_files}
        rollups: list[_DayRollup] = []
        for path in window_files:
            try:
                day = cache[path.name] = _read_day(path, cache.get(path.name))
            except OSError:
                continue
            rollups.append(_day_rollup(day, platform_ids))

        # 창 안의 계보를 먼저 합친다
        parents: dict[str, str] = {}
        team_agents: dict[str, str] = {}
        for r in rollups:
            for tid, pid in r.lineage_parents.items():
                parents.setdefault(tid, pid)
            for tid, aid in r.lineage_team_agents.items():
                team_agents.setdefault(tid, aid)

        # 창 안의 위임 차례가 아직 팀에 닿지 않은 부모를 가리킬 때만 오래된 파일을 최신부터 역순으로 훑는다
        def unresolved() -> set[str]:
            need: set[str] = set()
            for r in rollups:
                for ld, b in r.buckets.items():
                    if not (start <= ld <= end):
                        continue
                    for t in b.linked_turns:
                        for seed in (t.get("thread_id"), t.get("parent_thread_id")):
                            cur = seed
                            seen_walk: set[str] = set()
                            while isinstance(cur, str) and cur and cur not in seen_walk:
                                seen_walk.add(cur)
                                if cur in team_agents:
                                    break
                                nxt = parents.get(cur)
                                if nxt is None:
                                    if cur != t.get("thread_id") or t.get("parent_thread_id") is not None:
                                        need.add(cur)
                                    break
                                cur = nxt
            return need

        if unresolved():
            older_files = [path for path in all_files if path.stem < since_day]
            scanned: list[tuple[str, dict[str, str], dict[str, str]]] = []
            for path in reversed(older_files):
                o_parents, o_teams = _older_file_lineage(path, ledger)
                if o_parents or o_teams:
                    scanned.append((path.name, o_parents, o_teams))
                    for tid, pid in o_parents.items():
                        parents.setdefault(tid, pid)
                    for tid, aid in o_teams.items():
                        team_agents.setdefault(tid, aid)
                    if not unresolved():
                        break
            if scanned:
                # 오래된 날이 먼저 이기도록(`TeamTurns.observe` 의 첫 기록 우선) 시간순으로 다시 합친다
                merged_p: dict[str, str] = {}
                merged_t: dict[str, str] = {}
                for _, o_p, o_t in sorted(scanned, key=lambda item: item[0]):
                    for tid, pid in o_p.items():
                        merged_p.setdefault(tid, pid)
                    for tid, aid in o_t.items():
                        merged_t.setdefault(tid, aid)
                for tid, pid in parents.items():
                    merged_p.setdefault(tid, pid)
                for tid, aid in team_agents.items():
                    merged_t.setdefault(tid, aid)
                parents, team_agents = merged_p, merged_t

        # 전체 보고 여부: 창 안에 엔진 보고가 하나라도 있으면 오래된 파일을 열지 않는다
        has_engine = any(r.has_engine for r in rollups)
        if not has_engine:
            has_engine = any(bool(d.complete.engine or d.tail.engine) for d in cache.values())
        if not has_engine:
            for path in reversed(all_files):
                if path.name in window_names:
                    continue
                if _file_has_engine(path, ledger):
                    has_engine = True
                    break

        # 마지막 중계 모델: 창 안에 중계 턴이 있을 때만 구한다
        need_relay_model = any(
            b.has_relayed_turn
            for r in rollups
            for ld, b in r.buckets.items()
            if start <= ld <= end
        )
        found_relay_model: Optional[str] = None
        if need_relay_model:
            for r in reversed(rollups):
                if r.last_relay_model:
                    found_relay_model = r.last_relay_model
                    break
            if found_relay_model is None:
                for path in reversed(all_files):
                    if path.name in window_names:
                        continue
                    cand = _file_last_relay_model(path, ledger)
                    if cand:
                        found_relay_model = cand
                        break

        return WindowRollups(
            rollups=rollups,
            lineage_parents=parents,
            lineage_team_agents=team_agents,
            has_engine=has_engine,
            relay_model=found_relay_model,
        )


def rows(data_root: Optional[Path] = None) -> list[dict[str, Any]]:
    """보존 창의 감사 파일에 든 엔진 사용량 행 전부(오래된 날부터)."""
    return snapshot(data_root).engine


def relay_rows(data_root: Optional[Path] = None) -> list[dict[str, Any]]:
    """보존 창의 감사 파일에 든 Del 중계 요청 행 전부(오래된 날부터) - 공개판에는 없다(빈 목록)."""
    return snapshot(data_root).relay


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def _local_day(stamp: Any) -> Optional[tuple[str, str]]:
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().date().isoformat(), moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def iter_relay(start: Optional[str], end: Optional[str], *, data_root: Optional[Path] = None,
               source: Optional[Snapshot] = None) -> Iterator[dict[str, Any]]:
    """기간(로컬 달력일, 양끝 포함) 안의 Del 중계 요청 - 그 요청이 Del 의 몫에 적은 USD(`usd`, 중계 자신의 기록)다. 적은 몫이 없는 줄(옛 판의 거절)은 뺀다.
    날짜는 줄의 시각(요청이 끝난 때)을 이 컴퓨터의 시간대로 읽는다."""
    for doc in (source or snapshot(data_root)).relay:
        detail = doc["detail"]
        usd = _number(detail.get("usd"))
        day = _local_day(doc.get("ts"))
        if usd is None or day is None or (start and day[0] < start) or (end and day[0] > end):
            continue
        yield {"date": day[0], "at": day[1], "agent_id": doc.get("agent") if isinstance(doc.get("agent"), str) else None,
               "model": detail.get("model") if isinstance(detail.get("model"), str) else None, "usd": usd,
               "estimated": bool(detail.get("tokensEstimated")), "connection": doc.get("connection")}


def relay_model(data_root: Optional[Path] = None, *, source: Optional[Snapshot] = None) -> Optional[str]:
    """중계가 마지막으로 부른 모델의 이름(카탈로그의 것) - 엔진이 Codex 쪽 이름으로 보고한 Del 의 턴을 같은 모델 줄에 세운다. 줄이 없으면 None."""
    for doc in reversed((source or snapshot(data_root)).relay):
        model = doc["detail"].get("model")
        if isinstance(model, str) and model:
            return model
    return None


def _seen_set(root: Path, ledger: _Ledger) -> set[str]:
    if ledger.seen is not None:
        return ledger.seen
    # 한 파일이라도 빠지면 이번 턴도 중복일 수 있다. 쓰지 않고 엔진의 재시도 때 처음부터 다시 모은다.
    seen: set[str] = set()
    try:
        if not audit.flush(timeout=2.0):
            raise OSError("Ledger flush timed out")
        for path in _audit_files(root):
            with path.open("rb") as stream:
                for line in stream:
                    doc = _engine_row(line)
                    if doc is not None:
                        seen.add(doc["payload"]["span_id"])
    except OSError as exc:
        raise EngineError(503, "not_recorded", "Nabla could not read its usage ledger") from exc
    ledger.seen = seen
    return seen


def record(conn: dict[str, Any], body: Any, *, data_root: Optional[Path] = None) -> dict[str, Any]:
    """계약 4.3b 의 처리 - 처음 보는 턴이면 원장에 한 줄을 적고 `{recorded: true}`, 이미 적은 턴이면 아무것도 하지 않고 `{recorded: false}`."""
    req = report(body)
    span = span_of(req["providerTurnId"])
    root = _root(data_root)
    usage = req["usage"]
    sums = totals(usage)
    started, completed = req["startedAt"], req["completedAt"]
    seconds = None
    if started and completed and completed >= started:
        seconds = round((completed - started).total_seconds(), 3)
    other = usage.get("otherUsage") or {}
    project = reported_project_key(req["workspacePath"])
    thread_atom = _atom(req["threadId"])
    parent_atom = _atom(req["parentThreadId"]) if req["parentThreadId"] else None
    # 칸 순서가 중요하다 - 원장은 4 KiB 를 넘는 칸을 뒤에서부터 버린다(`audit._emit`). 셈에 쓰는 칸이 앞이고 긴 id 는 뒤다
    payload = {
        "transport": TRANSPORT, "span_id": span, "status": req["status"],
        # 프로젝트의 등록 id(`projects.project_id`, 16 hex) - 원격 없는 레포의 열쇠는 경로라 원장이 행의 `project_key` 를 가린다(`<home>\…` · `<path>`).
        # 읽는 쪽(`usage_summary`)은 이 id 로 진짜 열쇠 · 이름을 되찾는다. 경로가 아니고 가림도 그대로 둔다
        "project_id": _project_id(project),
        "tokens_in": sums["tokens_in"], "tokens_out": sums["tokens_out"], "tokens_total": sums["tokens_total"],
        "tokens_cached": sums["tokens_cached"], "estimated": False, "token_source": "engine_report",
        "usage_status": usage["usageStatus"], "floor": sums["floor"], "has_subagents": usage["hasSubagents"],
        "other_in": other.get("inputTokens"), "other_out": other.get("outputTokens"),
        "tokens_cache_creation": usage["cacheCreationTokens"], "tokens_reasoning": usage["reasoningTokens"],
        "seconds": seconds, "model": req["model"], "effort": _effort_of(req["runId"], req["attemptId"]),
        "instance": req["instanceId"], "driver": req["driver"],
        "subagent": req["subagent"],
        "started_at": started.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z") if started else None,
        "completed_at": completed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z") if completed else None,
        "thread_id": thread_atom, "parent_thread_id": parent_atom,
        "engine_run_id": req["runId"], "attempt_id": req["attemptId"],
    }
    payload = {key: value for key, value in payload.items() if value is not None}
    ledger = _ledger(root)
    with ledger.record_lock:
        seen = _seen_set(root, ledger)
        if span in seen:
            return {"recorded": False}
        doc = audit.emit(KIND, "Chat turn usage", data_root=root, agent_id=req["agentId"] or BASIC_AGENT,
                         session_id=f"chat:{thread_atom}", turn=_ordinal(req["runId"]), payload=payload,
                         source="chat", project_key=project, connection=str(conn.get("id") or ""), sync=True)
        if not doc:
            # 원장이 줄을 디스크에 쓰지 못했다 - 5xx 로 답해 엔진이 다시 보내게 한다(4.3b 의 재시도). 적지 않은 턴을 적었다고 하지 않는다
            raise EngineError(503, "not_recorded", "Nabla could not write this turn's usage to its ledger")
        seen.add(span)
    engine_threads.turn_moved()                                     # 차례가 끝났다 - 보고 있는 방이 상태와 마지막 답을 곧바로 다시 읽는다(D766)
    if req["status"] == "completed" and started is not None:
        from backend import chat_next_plan

        chat_next_plan.note_completed_turn(
            req["instanceId"],
            driver=req["driver"],
            agent_id=req["agentId"],
            started_at=started,
            data_root=root,
        )
    return {"recorded": True}


def iter_turns(start: Optional[str], end: Optional[str], *, data_root: Optional[Path] = None,
               source: Optional[Snapshot] = None) -> Iterator[dict[str, Any]]:
    """기간(로컬 달력일, 양끝 포함) 안의 엔진 턴 - 화면 집계의 원료. 날짜는 턴이 끝난 시각(없으면 행의 시각)을 이 컴퓨터의 시간대로 읽는다."""
    for doc in (source or snapshot(data_root)).engine:
        turn = _turn_dict(doc)
        if turn is None:
            continue
        day = turn["date"]
        if (start and day < start) or (end and day > end):
            continue
        yield turn


def reporting(data_root: Optional[Path] = None) -> bool:
    """엔진이 보고를 한 번이라도 보냈는가(보존 창 안) - 아직이면 화면이 "Chat turns are not counted yet." 을 말한다."""
    return bool(rows(data_root))


def _reset_for_tests() -> None:
    with _lock:
        _ledgers.clear()
    with _project_lock:
        _project_keys.clear()
        _project_version[0] = None
    with _effort_lock:
        _efforts.clear()
