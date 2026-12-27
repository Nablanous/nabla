"""채팅 세션 저장소 — 웹 채팅(세션 사이드바)의 파일 기반 세션. DB 모드면 표가 목록의 파생층이다(D114).

레이아웃(runs/chat/):
  sessions/<id>.json     # 보관함(최근 SESSIONS_KEEP 개, mtime 프룬 — DB 모드는 안 자른다) — 웹 사이드바 소스
  pruned.log             # 상한에 걸려 버린 세션의 신원 장부(_prune) — 조용한 절단 금지

D108 이 CLI 채팅(`nabla -c`·/resume)을 걷어낸 뒤 남아 있던 그 표면의 잔재 — 매 저장마다 쓰던 `last_session.json`,
그것을 읽는 `load_last`, CLI 턴을 웹 트랜스크립트에 덧붙이던 `append_messages` — 는 감사 S-21 에서 지웠다(읽는 코드가
테스트뿐이었다). 이미 있는 `runs/chat/last_session.json` 은 그대로 남는다(불변식 5 — runs/ 는 지우지 않는다).

문서 스키마(안정 계약 — 파일·표·웹 공용):
  id, updated_at, title(첫 질문 1줄 60자), turns,
  history: [[q, a], ...] 최근 HISTORY_KEEP 쌍 — 멀티턴 컨텍스트 복원용,
  structure, project, auto, model({id, submodel}), effort,
  mode('model'|'orch'|'agent'|'nabla'|'method', D34 웹 채팅 모드) · agent(선택된 에이전트 id),
  method({id, params}, D59 기법 모드에서 고른 기법과 파라미터. D66 개명 전 키 이름은 'component'),
  workspace(vault 워크스페이스 폴로명 — 01_Projects/<폴로>, 없으면 None),
  permission(Chat 입력창의 권한 모드, D520 — `CHAT_PERMISSIONS` 의 한 값, 없으면 None = 아직 고르지 않았다 · 화면은 그 에이전트가 거는 가장 좁은 칸을 세운다),
  continued_from(D635 — 이 대화가 이어받은 앞 대화의 id. 에이전트를 바꿔 보내면 새 대화가 열리고 이 칸이 앞 대화를 가리킨다. 있을 때만 문서에 선다 · 처음 쓴 값이
    남는다). 한 대화는 한 에이전트의 것이다(D635) — 끝난 턴이 있는 대화의 `agent` 를 다른 에이전트로 바꾸는 저장은 앞 값을 남긴다(`save_doc`),
  owner_agent(D635 — 대화의 주인 에이전트. 끝난 턴이 처음 생긴 저장의 `agent` 이고 그 뒤로 바뀌지 않는다. `agent` 는 모드 전환(D34)이 비울 수 있는 "지금 상대" 라
    비웠다 다른 에이전트로 채우는 저장이 이름을 바꾸지 못하게 이 칸이 지킨다. 칸이 없는 옛 대화는 끝난 턴이 있으면 `agent` 가 주인이다),
  messages:[{role, text, run_id?, speaker?, timestamp?, id?(질문), reply_to?(답이 받은 질문의 id), handoff?(질문 — 에이전트 전환 표지, D555), command?(질문 — `/` 명령 턴, D555)}, ...] 최대 MESSAGES_KEEP — 웹 전체 트랜스크립트.
    speaker = 그 턴에 답한 에이전트 codename(없으면 ∇). 세션 단위 `agent` 로는 모드를 오간
    대화의 과거 턴 얼굴이 전부 마지막 모드로 보이므로 **턴별로** 남긴다.
    messages 없는 저장(save_doc)은 기존 값을 보존(merge)한다 — 트랜스크립트를 모르는 저장이 그것을 지우지 않게.
  공유 세션(D582)만의 칸 — `visibility: "workspace"` 일 때만 문서에 선다(옛 대화 · private 대화의 꼴은 그대로다):
    owner(시작한 사람 `usr_…`) · project_key(그 세션이 든 프로젝트) · created_at · queue([{id, author, text, at}] — 아직 시작하지 않은 요청, 먼저 온 순서) ·
    running({id, author, text, at, started_at, run_id?} — 지금 도는 요청). 질문 줄은 `author`(보낸 사람), 답 줄은 실패 · 멈춤이면 `status` 를 더 든다.
    대화록과 큐는 서버만 고친다(`update_doc` — `backend/people_sessions.py`). 통째 저장(`save_doc`)은 공유 세션을 받지 않는다(`SessionShared`) —
    화면 · TUI 의 옛 저장이 서버가 쥔 대화록을 덮지 못하게.
  봇 대화(D587)만의 칸 — `operator` 가 있을 때만 문서에 선다(공유 세션과 한 문서에 섞이지 않는다 — 공유가 이긴다):
    operator({kind: "connection", id, service, name} — 그 대화를 연 연결, 시작할 때 한 번) · created_at · start_request(`chat_start` 의 request_id) ·
    workspace_ref(연결이 준 작업 폴더 이름 — 봇에게는 이것만 보인다) · grant({scope: "chat", at, until} — 사람이 고른 대화 하나의 상시 허락) ·
    closed({at, by, reason}) · queue([{id, author, text, at, request_id, approval, expires_at?, approved_at?}]) · running({id, author, text, at, request_id, started_at, run_id?}).
    질문 줄의 `author` 는 `conn:<연결 id>`(봇) 또는 `usr_…`(사람)이고 봇의 질문 줄은 `request_id` 를 든다. 대화록 · 큐는 서버만 고친다(`backend/chat_operate.py`) —
    통째 저장은 봇 대화를 받지 않는다(`SessionOperated`).
    사람의 개입(D595)이 더하는 것: 질문 줄 · 큐 줄의 `author` 에 `owner`(이 PC 의 주인 - 승인이 필요 없는 줄이라 `approval: "approved"`)와 `control`({by: "owner", at} - 사람이 대화를
    넘겨받았다. 봇의 새 지시는 받지 않는다. 없으면 봇이 운전한다).
    연결 하나를 여러 봇이 나눠 쓰면(D593) `operator` 와 봇의 질문 · 큐 · 도는 줄이 `caller`({id, name, avatar?} — 봇이 스스로 말한 이름과 그림의 내용 주소,
    `backend/bot_identity.py` · `backend/bot_callers.py`)를 더 든다. 목록 요약은 한 응답에서 그 그림을 처음 쓰는 줄에만 `operator.caller.avatar_url`(data: URL)을 단다 — 저장하지 않는 칸이다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from backend import atomic_io
from backend.optional_modules import lazy
from backend import filelock, permissions, run_record, safepath, storage

_db = lazy("backend.db")

_log = logging.getLogger("nabla.sessions")

SESSIONS_KEEP = 100   # 보관함 상한 — 사이드바 노출로 40→100 상향(D29)
# 대화 문서의 `permission` 이 받는 값(D520) — Approve everything(`approve`, owner 결정 2026-10-29) · 러너의 네 단 · 에이전트 자기 설정(`agent`, 요청에 싣지 않는다)
CHAT_PERMISSIONS = ("approve", *permissions.LEVELS, "agent")
HISTORY_KEEP = 8      # 컨텍스트 복원용 최근 Q&A 쌍
MESSAGES_KEEP = 400   # 웹 트랜스크립트 메시지 상한
PREVIEW_CHARS = 300   # 목록 한 줄의 미리보기 상한 — 보고 목록의 `body_preview`(reports.PREVIEW_CHARS)와 같은 값이다
PREVIEW_TAIL = 4      # 미리보기가 보는 마지막 메시지 수 — DB 모드는 이만큼의 글만 표에서 꺼낸다
PRUNE_LOG_MAX_BYTES = 64 * 1024   # 프룬 장부 상한 — 넘치면 오래된 줄부터, 잘랐다고 적고 버린다


def sessions_dir() -> Path:
    d = storage.runs_dir() / "chat" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


# 세션 id 규칙(D117) — 파일 이름이 되는 값이다. 예전 검사(`/`·`\\`·선행 `.` 금지)는 Windows 의 `:` 를 놓쳐
# 드라이브 상대 경로(`D:x`)나 NTFS 대체 데이터 스트림(`a:b` — 목록에 안 보이는 세션)을 만들 수 있었다(감사 S-20).
# 기존 보관함 id(`20260731-180840-5ce0`·`fixture-…`)는 전부 이 규칙 안이다.
_SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
# 메시지 id(입력창의 `messageId` — `m_` + 16진 16자) · 그것을 가리키는 `reply_to` 가 받는 꼴
_MSG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# 공유 세션(D582) — `visibility` 의 공유 값(코드 값은 PRD §6.1 의 `workspace`, 화면 이름은 Shared)과 그 칸들의 꼴. 사람은 id 로만 적는다(이름 · 메일은 읽을 때 붙인다)
SHARED = "workspace"
_PERSON_RE = re.compile(r"^usr_[0-9a-f]{32}$")
QUEUE_MAX = 20                  # 세션 하나의 큐 상한(PRD §6.4 의 설계 기본값 — 잰 값이 아니다)
REQUEST_TEXT_MAX = 16_000       # 요청 하나의 글 상한
_PROJECT_KEY_MAX = 32_767       # `projects._text` 의 한도와 같다
ANSWER_STATUSES = ("failed", "stopped", "interrupted", "rejected", "withdrawn")
# 공유 세션 조직 메시지 전달 · 지시문 전송 결과(D681) - 코어는 모양만 검증하고 팀 모듈을 import 하지 않는다
_ORG_FRAME_MAX = 24_000
_ORG_SEND_STATUSES = ("held", "delivered", "refused")
_ORG_SENDS_MAX = 4
_ORG_ADDR_MAX = 600
_ORG_CODE_MAX = 40
_ORG_ID_RE = re.compile(r"^org_[A-Za-z0-9_-]{1,64}$")
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# 봇 대화(D587)의 꼴 — 연결 id 는 `tasks._CONN_ID`, service 는 `tasks._SERVICE`, request_id 는 `tasks._REQUEST_ID` 와 같은 규칙이다(이 모듈은 tasks 를 import 하지 않는다)
_CONN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
CONN_AUTHOR = "conn:"           # 봇 질문 줄의 작성자 접두 — `conn:<연결 id>`
OWNER_AUTHOR = "owner"          # 사람의 질문 줄 · 큐 줄의 작성자(D595) - 이 PC 의 주인 한 사람. 이름 · 얼굴은 화면이 프로필에서 붙인다
OPERATOR_NAME_MAX = 80          # 표시 이름(그 연결에 묶인 개인 에이전트의 이름 — 사람이 정한다)
# 봇 대화의 화자 신원(D593) — `bot_identity.ID_PATTERN` · `REF_PATTERN` 과 같은 규칙이다(문서 칸의 꼴만 보므로 그 모듈을 import 하지 않는다 — 시험이 둘을 맞댄다)
_CALLER_ID = r"[a-z0-9][a-z0-9-]{0,47}"
_AVATAR_REF = r"sha256:[0-9a-f]{64}"
APPROVALS = ("pending", "approved")
CLOSERS = ("connection", "owner", "server")
_WORKSPACE_REF_MAX = 1024       # `tasks.ROOT_CHARS` 와 같다
_REASON_MAX = 300
_PA_CONF_ID_RE = re.compile(r"^pac_[0-9a-f]{32}$")
_PA_CONF_MODES = ("confirmed", "auto", "full_access")
_PERM_TIERS = ("supervised_strict", "supervised_session", "auto", "full_access")
_ACCOUNT_LABEL_MAX = 60


class SessionShared(ValueError):
    """공유 세션은 통째 저장을 받지 않는다(D582) — 대화록과 큐는 서버가 쥔다(`update_doc`)."""


class SessionBusy(RuntimeError):
    """도는 차례나 기다리는 지시가 남은 봇 대화는 지우지 않는다(D587) — 먼저 멈춘다. `delete_doc` 이 잠금 안에서 다시 읽은 문서로 판정한다."""


class SessionOperated(ValueError):
    """봇 대화(D587)는 통째 저장을 받지 않는다 — 대화록과 큐는 서버가 쥔다(`backend/chat_operate.py`)."""
# 질문 줄의 에이전트 전환 표지(D555) — 화면이 다시 그리는 칸만 받는다. 앞 대화로 다시 쓰이지 않는 표시용 사본이라 글은 상한까지다
_HANDOFF_WORDS = ("from", "from_name", "to", "to_name", "source", "reason", "run_id")
_HANDOFF_COUNTS = ("turns", "memory_lines", "recent_turns")
_HANDOFF_LISTS = ("decisions", "todos", "files", "results")
_HANDOFF_WORD_MAX = 160
_HANDOFF_ITEMS = 8
_HANDOFF_ITEM_MAX = 300
_HANDOFF_TEXT_MAX = 5000


def _handoff_mark(value: Any) -> Optional[dict[str, Any]]:
    """저장본의 `handoff` 칸 → 받는 칸만. 받는 에이전트가 없으면 표지가 아니다."""
    if not isinstance(value, dict) or not isinstance(value.get("to"), str) or not value["to"]:
        return None
    out: dict[str, Any] = {k: value[k][:_HANDOFF_WORD_MAX] for k in _HANDOFF_WORDS if isinstance(value.get(k), str) and value[k]}
    out.update({k: value[k] for k in _HANDOFF_COUNTS if isinstance(value.get(k), int) and not isinstance(value[k], bool) and value[k] >= 0})
    out["thread"] = value.get("thread") is True
    notes = value.get("notes") if isinstance(value.get("notes"), dict) else {}
    kept: dict[str, Any] = {k: notes[k][:_HANDOFF_TEXT_MAX] for k in ("goal", "extra") if isinstance(notes.get(k), str) and notes[k]}
    for key in _HANDOFF_LISTS:
        items = notes.get(key) if isinstance(notes.get(key), list) else []
        kept[key] = [item[:_HANDOFF_ITEM_MAX] for item in items if isinstance(item, str) and item][:_HANDOFF_ITEMS]
    out["notes"] = kept
    return out


def valid_sid(sid: Any) -> bool:
    return isinstance(sid, str) and bool(_SID_RE.fullmatch(sid))


def _session_path(sid: Any) -> Optional[Path]:
    """보관 세션 파일 — id 가 규칙 안이고 해석된 경로가 보관함 안일 때만(D117)."""
    if not valid_sid(sid):
        return None
    return safepath.child(sessions_dir(), sid, ".json")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def sanitize_doc(d: dict) -> dict:
    """임의 입력(웹 PUT·구버전 파일) → 안전한 세션 문서. 형태가 어긋난 필드는 버린다."""
    out: dict[str, Any] = {}
    sid = d.get("id")
    out["id"] = sid if isinstance(sid, str) and sid else None

    # 칸의 타입부터 본다(2차 감사 V2-S-7) — `"history": 5` 같은 파일이 단건 읽기·병합 저장을 500 으로 만들었다
    hist_src = d.get("history") if isinstance(d.get("history"), list) else []
    msgs_src = d.get("messages") if isinstance(d.get("messages"), list) else []
    hist = []
    for pair in hist_src:
        try:
            u, a = pair
        except (TypeError, ValueError):
            continue
        hist.append([str(u), str(a)])
    out["history"] = hist[-HISTORY_KEEP:]

    msgs = []
    for m in msgs_src:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            continue
        text = m.get("text")
        if not isinstance(text, str):
            continue
        row: dict[str, Any] = {"role": m["role"], "text": text}
        rid = m.get("run_id")
        if isinstance(rid, str) and rid:
            row["run_id"] = rid
        spk = m.get("speaker")
        if isinstance(spk, str) and spk:
            row["speaker"] = spk
        # 질문의 id 와 답이 받은 질문의 id(D535) — 다시 연 대화가 앞 대화를 실을 때 답을 제 질문에 붙인다(Resume 한 답 · 같은 글의 질문). 옛 기록은 없다
        link = "id" if m["role"] == "user" else "reply_to"
        if isinstance(m.get(link), str) and _MSG_ID_RE.fullmatch(m[link]):
            row[link] = m[link]
        mark = _handoff_mark(m.get("handoff")) if m["role"] == "user" else None
        if mark:
            row["handoff"] = mark
        if m["role"] == "user" and m.get("command") is True:
            row["command"] = True           # `/` 명령 턴의 표지(D533) — 옛 대화의 줄 그대로 남긴다
        # 공유 세션의 보낸 사람 · 끝나지 못한 답(D582), 봇 대화의 보낸 연결과 그 지시의 request_id(D587) — 옛 기록에는 없다
        if m["role"] == "user" and _author(m.get("author")):
            row["author"] = m["author"]
            # 봇의 질문 줄은 보낸 봇의 신원을 더 든다(D593) — 사람의 줄에는 없다
            caller = _caller(m.get("caller")) if m["author"].startswith(CONN_AUTHOR) else None
            if caller:
                row["caller"] = caller
        if m["role"] == "user" and isinstance(m.get("request_id"), str) and _REQUEST_ID_RE.fullmatch(m["request_id"]):
            row["request_id"] = m["request_id"]
        if m["role"] == "user" and isinstance(m.get("mail"), str) and _MSG_ID_RE.fullmatch(m["mail"]):
            row["mail"] = m["mail"]             # 메일이 연 차례(D626)의 그 메일 id - 옛 기록에는 없다
        if m["role"] == "user" and m.get("via") == "org_message" and isinstance(m.get("org_message_id"), str) and _MSG_ID_RE.fullmatch(m["org_message_id"]):
            row["via"] = "org_message"          # 조직 메시지가 연 공유 세션 차례(D681) - 옛 기록에는 없다
            row["org_message_id"] = m["org_message_id"]
        if m["role"] == "assistant" and m.get("status") in ANSWER_STATUSES:
            row["status"] = m["status"]
        if m["role"] == "assistant" and isinstance(m.get("org_sends"), list):
            sends = [item for item in (_org_send(raw) for raw in m["org_sends"]) if item][:_ORG_SENDS_MAX]
            if sends:
                row["org_sends"] = sends
        # 새 메시지의 ISO 시각만 보존한다. 시각 없는 옛 기록은 추정·마이그레이션하지 않는다.
        timestamp = m.get("timestamp")
        if isinstance(timestamp, str) and 0 < len(timestamp) <= 40 and "T" in timestamp:
            try:
                datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError:
                pass
            else:
                row["timestamp"] = timestamp
        msgs.append(row)
    out["messages"] = msgs[-MESSAGES_KEEP:]

    st = d.get("structure")
    out["structure"] = st if isinstance(st, str) and st else None
    pj = d.get("project")
    out["project"] = pj if isinstance(pj, str) and pj else None
    out["auto"] = bool(d.get("auto"))
    mdl = d.get("model")
    if isinstance(mdl, dict) and isinstance(mdl.get("id"), str) and mdl["id"]:
        sub = mdl.get("submodel")
        out["model"] = {"id": mdl["id"],
                        "submodel": sub if isinstance(sub, str) and sub else None}
    else:
        out["model"] = None
    # effort 값·이름은 모델마다 다르다(D29 후속) — 형태만 검증, 지원 여부는 실행 시점에 판정
    eff = d.get("effort")
    out["effort"] = eff if isinstance(eff, str) and 0 < len(eff) <= 20 else None
    # 채팅 모드(D34) — 웹 4모드. 알 수 없는 값은 버린다(구버전·CLI 문서 호환)
    md = d.get("mode")
    if md == "component":
        md = "method"  # D66 개명 전 세션 — 승격하지 않으면 화이트리스트가 조용히 버린다
    out["mode"] = md if md in ("model", "orch", "agent", "nabla", "method") else None
    ag = d.get("agent")
    out["agent"] = ag if isinstance(ag, str) and ag else None
    # 옛 기법 모드(D59) — {id, params}. 빌더는 지웠고 옛 세션을 읽는 호환 층이라 형태(dict)만 본다.
    # id 가 없으면 통째로 버린다(모드 복원 불가한 반쪽 상태 방지).
    # 옛 키 'component'(D66 개명 전)도 읽는다 — 안 읽으면 참가 모델·라운드 설정이 통째로 날아간다.
    meth = d.get("method")
    if not isinstance(meth, dict):
        meth = d.get("component")
    if isinstance(meth, dict) and isinstance(meth.get("id"), str) and meth["id"]:
        prm = meth.get("params")
        out["method"] = {"id": meth["id"], "params": prm if isinstance(prm, dict) else {}}
    else:
        out["method"] = None
    # vault 워크스페이스 바인딩(01_Projects/<폴로>) — 세션이 어느 워크스페이스 대화인지
    ws = d.get("workspace")
    out["workspace"] = ws if isinstance(ws, str) and ws else None
    # 켜 둔 MCP 서버(D63). 등록 여부는 실행 시점 게이트(_known_mcp)가 판정하므로 형태만 본다.
    # ⚠️ 없음(None)과 빈 배열([])을 구분해야 한다 — [] 는 "이 표면에서 툴을 전부 껐다"는
    # 뜻이고, None 은 "이 표면은 이 필드를 모른다"(CLI 저장)는 뜻이다. save_doc 의 _absent
    # 보존 규칙이 정확히 이 차이를 읽는다.
    mcp = d.get("mcp")
    out["mcp"] = ([s for s in mcp if isinstance(s, str) and s][:16]
                  if isinstance(mcp, list) else None)
    # 동적 워크플로 on/off — effort 와 독립된 축이라 따로 싣는다(안 실으면 세션을 다시 열
    # 때 swarm 이 조용히 꺼져 같은 대화가 다른 조건으로 이어진다). 측정된 단일 실행 형태('off')도 보존한다.
    dw = d.get("dynamic_workflow")
    out["dynamic_workflow"] = "off" if dw == "off" else bool(dw)
    # 권한 모드(D520) — 이 대화가 고른 칸. 모르는 값은 버린다(None = 아직 고르지 않았다 — 화면이 그 에이전트가 거는 가장 좁은 칸을 세운다). 모르는 값을
    # 다른 칸으로 고쳐 읽지 않는다: 넓은 쪽으로 틀리면 사람이 고르지 않은 권한으로 돈다
    perm = d.get("permission")
    out["permission"] = perm if perm in CHAT_PERMISSIONS else None
    # 이어받은 앞 대화(D635) — 꼴이 맞는 다른 대화 id 일 때만 선다. 옛 대화의 꼴은 그대로다(칸이 없다)
    parent = d.get("continued_from")
    if valid_sid(parent) and parent != out["id"]:
        out["continued_from"] = parent
    # 대화의 주인 에이전트(D635) — 있을 때만 선다. `agent` 와 같은 꼴이다
    owner = d.get("owner_agent")
    if isinstance(owner, str) and owner:
        out["owner_agent"] = owner

    title = d.get("title")
    title = title.strip().splitlines()[0][:60] if isinstance(title, str) and title.strip() else ""
    if not title:  # 첫 사용자 발화에서 자동 생성 — messages(전체 트랜스크립트)가 진실.
        # history[0] 우선이면 8쌍 슬라이딩 윈도우 때문에 9턴째부터 제목이 매 턴 드리프트(적대리뷰 [1])
        src = next((m["text"] for m in out["messages"] if m["role"] == "user"), "") or \
            (out["history"][0][0] if out["history"] else "")
        src = (src or "").strip()
        title = src.splitlines()[0][:60] if src else ""
    out["title"] = title

    turns = d.get("turns")
    if isinstance(turns, int) and turns >= 0:
        out["turns"] = turns
    else:
        out["turns"] = max(len(out["history"]),
                           sum(1 for m in out["messages"] if m["role"] == "assistant"))
    out["updated_at"] = d.get("updated_at") if isinstance(d.get("updated_at"), str) else _now()
    if d.get("visibility") == SHARED:
        out.update(_shared_fields(d))
    elif _operator(d.get("operator")) is not None:
        out.update(_operated_fields(d))
    return out


def _author(value: Any) -> bool:
    """질문 줄 · 큐 줄의 작성자 꼴 — 사람(`usr_…`, D582) · 이 PC 의 주인(`owner`, D595) 또는 연결(`conn:<연결 id>`, D587)."""
    if not isinstance(value, str):
        return False
    if value == OWNER_AUTHOR:
        return True
    if value.startswith(CONN_AUTHOR):
        return bool(_CONN_ID_RE.fullmatch(value[len(CONN_AUTHOR):]))
    return bool(_PERSON_RE.fullmatch(value))


def is_shared(doc: Any) -> bool:
    return isinstance(doc, dict) and doc.get("visibility") == SHARED


def is_operated(doc: Any) -> bool:
    """봇 대화(D587)인가 — 연결이 연 대화이고 공유 세션이 아니다. 판정은 `operator` 하나다."""
    return isinstance(doc, dict) and not is_shared(doc) and _operator(doc.get("operator")) is not None


def has_pending_work(doc: Any) -> bool:
    """서버가 쥔 일이 남은 대화인가 — 공유 세션(D582) · 봇 대화(D587)의 도는 차례(`running`)나 기다리는 줄(`queue`). 정리한 문서(`sanitize_doc`)로
    묻는다 — 구동기(`chat_operate` · `people_sessions`)가 `update_doc` 에서 받는 바로 그 꼴이다. 그 밖의 대화에는 두 칸이 서지 않는다."""
    return (is_shared(doc) or is_operated(doc)) and bool(doc.get("running") or doc.get("queue"))


def owner_only(sid: str) -> bool:
    """이 대화를 주인만 읽는가(D599, 기억 본문을 주인의 임베딩 끝점으로 보내도 되는가) - 문서가 있고, 읽히고, 공유 세션도 봇 대화도 아니다. 한 번 읽은
    문서로만 잰다(두 번 읽으면 그 사이 지운 대화가 주인의 것으로 풀린다). 없거나 못 읽거나 꼴이 어긋나면 아니다(닫는 쪽)."""
    path = _session_path(sid)
    if path is None:
        return False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and bool(doc.get("id")) and not is_shared(doc) and doc.get("operator") is None


def shared_or_unreadable(sid: str) -> bool:
    """기억 정책 · Apps 의 물음(D582 · D587) - 이 대화의 답을 주인 말고 다른 이가 읽는가: 공유 세션(동료가 읽는다)이거나 봇 대화(그 연결이 읽는다)인가.
    그런 대화의 차례에는 주인의 개인 기억 · Apps 를 싣지 않는다. 대화 id 가 아니거나 문서가 없으면 아니다. 문서가 있는데 못 읽거나 꼴이 어긋나면 그렇다고
    답한다(닫는 쪽)."""
    path = _session_path(sid)
    if path is None or not path.exists():
        return False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    # 봇 대화는 `operator` 칸이 있기만 하면 그렇다고 본다 - 손으로 고쳐 꼴이 어긋난 칸도 주인의 대화로 풀지 않는다(닫는 쪽)
    return not isinstance(doc, dict) or is_shared(doc) or doc.get("operator") is not None


def _org_send(value: Any) -> Optional[dict[str, Any]]:
    """공유 세션 답의 조직 메시지 지시문 전송 결과 한 줄(D681) — 꼴이 어긋나면 버린다."""
    if not isinstance(value, dict) or value.get("status") not in _ORG_SEND_STATUSES:
        return None
    row: dict[str, Any] = {"status": value["status"]}
    mid = value.get("message_id")
    if isinstance(mid, str) and _MSG_ID_RE.fullmatch(mid):
        row["message_id"] = mid
    to = value.get("to")
    if isinstance(to, str) and to.strip():
        row["to"] = to.strip()[:_ORG_ADDR_MAX]
    code = value.get("code")
    if isinstance(code, str) and code.strip():
        row["code"] = code.strip()[:_ORG_CODE_MAX]
    reason = value.get("reason")
    if isinstance(reason, str) and reason.strip():
        row["reason"] = reason.strip()[:_REASON_MAX]
    note = value.get("note")
    if isinstance(note, str) and note.strip():
        row["note"] = note.strip()[:_REASON_MAX]
    return row


def _request(value: Any) -> Optional[dict[str, Any]]:
    """큐 · 도는 요청 한 줄 — 꼴이 어긋나면 버린다."""
    if not isinstance(value, dict):
        return None
    rid, author, text, at = value.get("id"), value.get("author"), value.get("text"), value.get("at")
    if not (isinstance(rid, str) and _MSG_ID_RE.fullmatch(rid) and isinstance(author, str) and _PERSON_RE.fullmatch(author)
            and isinstance(text, str) and text.strip() and isinstance(at, str) and at):
        return None
    row: dict[str, Any] = {"id": rid, "author": author, "text": text[:REQUEST_TEXT_MAX], "at": at[:40]}
    if "project_invite_id" in value:
        from backend import invite_links

        if not isinstance(value["project_invite_id"], str) or not invite_links.ID.fullmatch(value["project_invite_id"]):
            return None
        row["project_invite_id"] = value["project_invite_id"]
    if isinstance(value.get("started_at"), str) and value["started_at"]:
        row["started_at"] = value["started_at"][:40]
    if isinstance(value.get("run_id"), str) and _MSG_ID_RE.fullmatch(value["run_id"]):
        row["run_id"] = value["run_id"]
    if value.get("stop_requested") is True:
        row["stop_requested"] = True
    if value.get("pending_commit") is True:
        row["pending_commit"] = True
    if value.get("via") == "org_message" and isinstance(value.get("org_message_id"), str) and _MSG_ID_RE.fullmatch(value["org_message_id"]):
        row["via"] = "org_message"
        row["org_message_id"] = value["org_message_id"]
        if isinstance(value.get("org_frame"), str) and value["org_frame"].strip():
            row["org_frame"] = value["org_frame"][:_ORG_FRAME_MAX]
        if isinstance(value.get("org_id"), str) and _ORG_ID_RE.fullmatch(value["org_id"]):
            row["org_id"] = value["org_id"]
        if isinstance(value.get("project_id"), str) and _PROJECT_ID_RE.fullmatch(value["project_id"]):
            row["project_id"] = value["project_id"]
    return row


def _shared_fields(d: dict) -> dict[str, Any]:
    owner, key, created = d.get("owner"), d.get("project_key"), d.get("created_at")
    queue = [row for row in map(_request, d.get("queue") if isinstance(d.get("queue"), list) else []) if row]
    out: dict[str, Any] = {"visibility": SHARED,
                           "owner": owner if isinstance(owner, str) and _PERSON_RE.fullmatch(owner) else None,
                           "project_key": key if isinstance(key, str) and 0 < len(key) <= _PROJECT_KEY_MAX else None,
                           "created_at": created[:40] if isinstance(created, str) and created else None,
                           "queue": queue[:QUEUE_MAX], "running": _request(d.get("running"))}
    closed = d.get("closed") if isinstance(d.get("closed"), dict) else None
    if closed and isinstance(closed.get("by"), str) and _PERSON_RE.fullmatch(closed["by"]):
        out["closed"] = {"at": _stamp(closed.get("at")), "by": closed["by"]}
    return out


def _stamp(value: Any) -> Optional[str]:
    return value[:40] if isinstance(value, str) and value else None


def _printable_name(value: Any) -> str:
    return "".join(ch for ch in value if ch.isprintable()).strip()[:OPERATOR_NAME_MAX] if isinstance(value, str) else ""


def _caller(value: Any) -> Optional[dict[str, str]]:
    """봇 대화의 화자 신원(D593) — `{id, name, avatar?}`(봇이 스스로 말한 이름과 그림의 내용 주소). 꼴이 어긋나면 None — 그 줄은 연결의 이름으로 선다."""
    if not isinstance(value, dict):
        return None
    cid, name, ref = value.get("id"), _printable_name(value.get("name")), value.get("avatar")
    if not (isinstance(cid, str) and re.fullmatch(_CALLER_ID, cid) and name):
        return None
    out = {"id": cid, "name": name}
    if isinstance(ref, str) and re.fullmatch(_AVATAR_REF, ref):
        out["avatar"] = ref
    return out


def _operator(value: Any) -> Optional[dict[str, Any]]:
    """봇 대화의 연 쪽 — `{kind: "connection", id, service, name, caller?}`. 꼴이 어긋나면 None(봇 대화가 아니다). 이름은 제어 문자를 걷고 상한까지.
    `name` 은 사람이 정한 연결의 이름이고, `caller` 는 대화를 시작한 봇이 스스로 말한 신원이다(D593 — 없으면 화면은 연결의 이름으로 선다)."""
    if not isinstance(value, dict) or value.get("kind") != "connection":
        return None
    conn = value.get("id")
    if not isinstance(conn, str) or not _CONN_ID_RE.fullmatch(conn):
        return None
    service = value.get("service")
    name = _printable_name(value.get("name"))
    out: dict[str, Any] = {"kind": "connection", "id": conn,
                           "service": service if isinstance(service, str) and _SERVICE_RE.fullmatch(service) else "other", "name": name or conn}
    since = _stamp(value.get("since"))          # 그 연결의 `created_at` — 지웠다가 같은 id 로 다시 만든 연결이 옛 대화를 이어받지 못하게(`chat_operate._owned`)
    if since:
        out["since"] = since
    caller = _caller(value.get("caller"))
    if caller:
        out["caller"] = caller
    caller_service = value.get("caller_service")
    if isinstance(caller_service, str) and _SERVICE_RE.fullmatch(caller_service):
        out["caller_service"] = caller_service
    acct = _printable_name(value.get("account_label"))[:_ACCOUNT_LABEL_MAX]
    if acct:
        out["account_label"] = acct
    remote_id = value.get("remote_caller_id")
    if isinstance(remote_id, str) and _CONN_ID_RE.fullmatch(remote_id):
        out["remote_caller_id"] = remote_id
    return out


def _pa_confirmation(value: Any) -> Optional[dict[str, Any]]:
    """개인 비서(PA) 대화 · 지시 줄의 확인 흔적(D755) — 있을 때만 문서에 선다(비-PA 대화의 꼴은 그대로다)."""
    if not isinstance(value, dict) or value.get("mode") not in _PA_CONF_MODES:
        return None
    raw_exec = value.get("execution")
    if not isinstance(raw_exec, dict):
        return None
    agent = str(raw_exec.get("agent") or "").strip()[:240]
    model = str(raw_exec.get("model") or "").strip()[:240]
    effort = str(raw_exec.get("effort") or "").strip()[:120]
    if not (agent and model and effort):
        return None
    exec_out: dict[str, Any] = {"agent": agent, "model": model, "effort": effort}
    if isinstance(raw_exec.get("nodes"), list):
        nodes_out: list[dict[str, str]] = []
        for n in raw_exec["nodes"][:20]:
            if not isinstance(n, dict):
                continue
            row = {
                k: str(n[k]).strip()[:120]
                for k in ("node", "agent", "model", "effort")
                if isinstance(n.get(k), str) and n[k].strip()
            }
            if {"agent", "model", "effort"} <= set(row):
                nodes_out.append(row)
        if nodes_out:
            exec_out["nodes"] = nodes_out
    out: dict[str, Any] = {"mode": value["mode"], "execution": exec_out}
    tier = value.get("permission_tier")
    if isinstance(tier, str) and tier in _PERM_TIERS:
        out["permission_tier"] = tier
    cid = value.get("confirmation_id")
    if isinstance(cid, str) and _PA_CONF_ID_RE.fullmatch(cid):
        out["confirmation_id"] = cid
    confirmed_at = _stamp(value.get("confirmed_at"))
    if confirmed_at:
        out["confirmed_at"] = confirmed_at
    return out


def _operated_request(value: Any) -> Optional[dict[str, Any]]:
    """봇 대화의 큐 · 도는 지시 한 줄 — 꼴이 어긋나면 버린다. 승인 상태를 모르는 줄은 기다리는 것이다(닫는 쪽)."""
    if not isinstance(value, dict):
        return None
    rid, author, text, at = value.get("id"), value.get("author"), value.get("text"), value.get("at")
    if not (isinstance(rid, str) and _MSG_ID_RE.fullmatch(rid) and _author(author)
            and isinstance(text, str) and text.strip() and isinstance(at, str) and at):
        return None
    row: dict[str, Any] = {"id": rid, "author": author, "text": text[:REQUEST_TEXT_MAX], "at": at[:40],
                           "approval": value.get("approval") if value.get("approval") in APPROVALS else "pending"}
    if isinstance(value.get("request_id"), str) and _REQUEST_ID_RE.fullmatch(value["request_id"]):
        row["request_id"] = value["request_id"]
    for key in ("expires_at", "approved_at", "started_at"):
        stamp = _stamp(value.get(key))
        if stamp:
            row[key] = stamp
    if isinstance(value.get("run_id"), str) and _MSG_ID_RE.fullmatch(value["run_id"]):
        row["run_id"] = value["run_id"]
    caller = _caller(value.get("caller")) if author.startswith(CONN_AUTHOR) else None
    if caller:
        row["caller"] = caller                 # 보낸 봇의 신원(D593)
    # Nabla 의 승인을 기다리지 않은 차례의 근거 - 메일(D626), 비서의 대화에서 받은 답(`confirmed`) 또는 묻지 않게 둔 연결(D763). 옛 줄 · 사람이 Nabla 에서 승인한 지시에는 없다
    if isinstance(value.get("mail"), str) and _MSG_ID_RE.fullmatch(value["mail"]):
        row["mail"] = value["mail"]
        if value.get("approved_by") == "pair":
            row["approved_by"] = "pair"
    elif value.get("approved_by") in ("confirmed", "full_access"):
        row["approved_by"] = value["approved_by"]
    pa_conf = _pa_confirmation(value.get("pa_confirmation"))
    if pa_conf:
        row["pa_confirmation"] = pa_conf
    return row


def _operated_fields(d: dict) -> dict[str, Any]:
    queue = [row for row in map(_operated_request, d.get("queue") if isinstance(d.get("queue"), list) else []) if row]
    grant = d.get("grant") if isinstance(d.get("grant"), dict) else None
    closed = d.get("closed") if isinstance(d.get("closed"), dict) else None
    ref = d.get("workspace_ref")
    start = d.get("start_request")
    control = d.get("control") if isinstance(d.get("control"), dict) else None
    pa_conf = _pa_confirmation(d.get("pa_confirmation"))
    out: dict[str, Any] = {"operator": _operator(d.get("operator")),
            "control": {"by": "owner", "at": _stamp(control.get("at"))} if control and control.get("by") == "owner" else None,
            "created_at": _stamp(d.get("created_at")),
            "start_request": start if isinstance(start, str) and _REQUEST_ID_RE.fullmatch(start) else None,
            "workspace_ref": ref[:_WORKSPACE_REF_MAX] if isinstance(ref, str) and ref else None,
            "grant": ({"scope": "chat", "at": _stamp(grant.get("at")), "until": _stamp(grant.get("until"))}
                      if grant and grant.get("scope") == "chat" and _stamp(grant.get("until")) else None),
            "closed": ({"at": _stamp(closed.get("at")), "by": closed.get("by") if closed.get("by") in CLOSERS else "server",
                        "reason": closed["reason"][:_REASON_MAX] if isinstance(closed.get("reason"), str) else "",
                        **({"settled": True} if closed.get("settled") is True else {})} if closed else None),
            "queue": queue[:QUEUE_MAX], "running": _operated_request(d.get("running"))}
    if pa_conf:
        out["pa_confirmation"] = pa_conf
    return out


def _write_json(path: Path, doc: dict) -> None:
    """원자적 쓰기 — 크래시가 반쪽 파일(파손 세션)을 남기지 않게 tmp + os.replace.

    tmp 이름은 작성자별 유일(pid+uuid) — 고정 이름이면 병렬 저장이 서로의 tmp 를 os.replace 로
    가로챈다(적대리뷰 [7]). 구현은 `backend/atomic_io.py` 한 곳이다(Windows 공유 위반 재시도·tmp 정리).
    본문은 예전처럼 한 줄 JSON 이다.
    """
    atomic_io.write_json(path, doc, indent=None, trailing_newline=False)


def _mirror(path: Path, doc: dict) -> None:
    """파일에 쓴 것을 표에도 적는다 — best-effort(D114). 파일이 정본이라 실패는 `nabla db sync` 와 서버 기동
    sync 가 파일 mtime 으로 메꾼다. 호출부는 `_lock()` 안이다."""
    if not _db.available():
        return
    try:
        _db.upsert_session(doc, file_mtime_ns=path.stat().st_mtime_ns)
    except Exception as exc:  # noqa: BLE001 — 표 쓰기 실패가 세션 저장을 실패로 만들면 안 된다
        _db.note_failure(exc, f"session {doc.get('id')}")   # 데이터 거절 한 건으로 DB 를 다운 처리하지 않는다(S-11)


@contextmanager
def _lock():
    """교차 프로세스·스레드 배타 락 — save_doc 의 read(merge)-write 를 원자화(적대리뷰 [4]).

    구현은 `backend/filelock.py` 로 뺐다 — `fcntl` 이 Windows 에 없어 **임포트 시점에** 죽는다.
    """
    with filelock.exclusive(storage.runs_dir() / "chat" / ".lock"):
        yield


_LEGACY_AGENTS = {"nabla": "del"}     # 옛 설계 어시스턴트 id → 지금 id(D136) — 같은 상대다(웹 `LEGACY_AGENTS`)
#: 시작 전에 멈춘 턴의 답 줄 — run 이 없는 그 줄은 답이 아니다(옛 웹 입력창 `lib/chatReplay.js` 의 같은 글)
_STOPPED_BEFORE_START = "Stopped before starting."


def _has_finished_turn(rows: list[dict]) -> bool:
    """끝난 턴이 하나라도 있는가 — 답이 없는 질문은 빠지고, 답은 제 질문(`reply_to`, 없으면 아직 답이 없는 마지막 질문)에 붙는다. D651 3단계에 걷은 인계
    모듈의 끝난 턴 판정(`finished_turns`)을 그대로 옮겼다 — 그 판정에서 대화의 주인을 정하는 이 쓰임만 남았다."""
    slots: list[dict[str, str]] = []
    for row in rows:
        if row.get("role") == "user":
            slots.append({"id": str(row.get("id") or ""), "u": str(row.get("text") or ""), "a": ""})
            continue
        text = row.get("text")
        if row.get("role") != "assistant" or not slots or not text or (text == _STOPPED_BEFORE_START and not row.get("run_id")):
            continue
        reply = row.get("reply_to")
        if reply:
            slot = next((s for s in reversed(slots) if s["id"] == reply), None)
        else:
            last = slots[-1]
            slot = next((s for s in reversed(slots) if not s["a"]), last) if last["a"] else last
        if slot is not None:
            slot["a"] = str(text)
    return any(s["u"] and s["a"] for s in slots)


def answered(doc: dict) -> bool:
    """끝난 턴이 있는 대화인가 — 그 대화의 상대는 정해졌다(D635). `/` 명령 턴도 센다 — 그 답도 그 대화 상대의 말이다. 메시지가 없는 옛 대화는 질문 · 답 쌍이
    있으면 끝난 턴이다."""
    msgs = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    if msgs:
        return _has_finished_turn([m for m in msgs if isinstance(m, dict)])
    return bool(doc.get("history"))


def owner_of(doc: dict) -> Optional[str]:
    """대화의 주인 에이전트(D635) — `owner_agent`, 칸이 없는 옛 대화는 끝난 턴이 있을 때의 `agent`. 끝난 턴이 없으면 아직 주인이 없다(None)."""
    owner = doc.get("owner_agent")
    if isinstance(owner, str) and owner:
        return owner
    agent = doc.get("agent")
    return agent if isinstance(agent, str) and agent and answered(doc) else None


def _keep_identity(doc: dict, prev: Optional[dict]) -> None:
    """앞 문서가 정한 대화의 신원을 지킨다(D635) — 이어받은 앞 대화(`continued_from`)는 처음 쓴 값이 남고, 끝난 턴이 있는 대화의 주인(`owner_agent`)은 바뀌지 않는다.
    상대를 바꾸려면 새 대화다 — 웹 입력창은 다른 상대에게 보내면 새 대화를 연다. 이 문은 그 규칙을 모르는 저장(옛 탭 · 대화 중에 상대를 바꾸는 표면)이 기록의 이름을
    바꾸지 못하게 한다. 저장은 거절하지 않는다 — 대화록 · 권한 같은 다른 칸은 그대로 받는다. `agent` 를 비우는 저장(D34 의 모드 전환)은 그대로 받지만 주인은 남아, 뒤에
    다른 에이전트로 채우는 저장도 주인으로 돌아간다(교차 검토 1차 P2). 주인은 문서가 받는 칸이 아니다 — 저장이 실어도 앞 문서의 값이나 이번 저장의 `agent` 로 정한다.
    `prev` 가 None 이면 처음 쓰는 문서다."""
    doc.pop("owner_agent", None)
    if prev is not None:
        doc.pop("continued_from", None)
        if prev.get("continued_from"):
            doc["continued_from"] = prev["continued_from"]
    owner = owner_of(prev) if prev is not None else None
    new = doc.get("agent")
    if owner:
        if new and new != owner and _LEGACY_AGENTS.get(owner) != new:
            doc["agent"] = owner
        doc["owner_agent"] = new if new and _LEGACY_AGENTS.get(owner) == new else owner
    elif new and answered(doc):
        doc["owner_agent"] = new                      # 끝난 턴이 처음 생긴 저장 — 그때의 상대가 주인이다


def save_doc(doc: dict) -> dict:
    """세션 저장: sessions/<id>.json(대화 있을 때만) + 표 거울(DB 모드) + 프룬(파일 모드).

    새 doc 에 없는 공유 필드는 기존 파일 값을 보존(merge) — messages(트랜스크립트를 모르는 저장이
    지우지 않게)·project(웹 저장이 옛 CLI 세션의 프로젝트 바인딩을 지우지 않게, 적대리뷰 [3]).
    merge+write 전체가 파일 락 아래라 동시 저장의 lost-update 없음. OSError 는 호출부 책임(웹은 500).
    """
    # 보존 규칙이 필드마다 다른 이유는 **그 필드를 끌 수단이 상대 표면에 있느냐**다.
    #   project           — 웹 UI 에 해제 수단이 없다. null 은 '모른다'는 뜻뿐이므로 항상 보존.
    #   mode·agent·method·workspace — 웹이 직접 조작하는 필드다. null 은 '껐다'는 뜻이라
    #                       존중해야 한다(모드를 nabla 로 바꾸면 agent 가 풀리는 게 D34 계약).
    #                       그래서 이들은 **키가 아예 없을 때만** 보존한다 — 키 부재가
    #                       "이 표면은 그 필드를 모른다"(CLI `_session_doc`)의 유일한 신호다.
    #   ※ workspace 는 D58 당시 '해제 수단 없음'으로 분류했지만 채팅 헤더 칩에 X 가 있다.
    #     항상 보존이면 그 X 가 세션에는 반영되지 않아 다음에 열 때 프로젝트가 되살아났다.
    #   permission(D520) — 웹 입력창이 직접 고른다(null = Default 로 되돌렸다). 그래서 위 넷과 같이 키가 없을 때만 보존한다.
    _absent = {k for k in ("mode", "agent", "method", "workspace", "mcp",
                           "dynamic_workflow", "permission") if k not in doc}
    doc = sanitize_doc(doc)
    doc["updated_at"] = _now()
    if doc["id"] and _session_path(doc["id"]) is None:
        raise ValueError(f"Invalid session id: {doc['id']!r}")
    if is_shared(doc):
        # 통째 저장으로 공유 세션을 만들지 못한다 — 주인 · 프로젝트 · 큐를 요청이 정하게 된다(D582)
        raise SessionShared(doc["id"])
    if is_operated(doc):
        # 통째 저장으로 봇 대화를 만들지 못한다 — 연결 · 큐 · 승인을 요청이 정하게 된다(D587)
        raise SessionOperated(doc["id"])
    with _lock():
        if doc["id"]:
            path = _session_path(doc["id"])
            try:
                prev = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError):
                prev = None
            if isinstance(prev, dict):
                if prev.get("operator") is not None and prev.get("visibility") != SHARED:
                    # 봇 대화의 대화록 · 큐는 서버가 쥔다(D587) — 화면 · TUI 의 옛 저장이 봇의 지시와 답을 덮지 못하게. 꼴이 어긋난 칸도 봇 대화로 본다(닫는 쪽)
                    raise SessionOperated(doc["id"])
                prev = sanitize_doc(prev)
                if is_shared(prev):
                    raise SessionShared(doc["id"])
                if not doc["messages"] and prev["messages"]:
                    doc["messages"] = prev["messages"]
                # 항상 보존(상대 표면에 해제 수단이 없는 필드)
                if doc.get("project") is None and prev.get("project"):
                    doc["project"] = prev["project"]
                # 키가 없을 때만 보존 — CLI 의 `_session_doc` 은 mode·agent·workspace 를 안 쓴다
                # (method 는 CLI 에도 /method 명령이 있어 항상 명시 기록한다).
                # 안 되살리면 CLI 로 웹 세션을 **한 턴** 이어가는 순간 그 세션의 모드
                # (∇/에이전트/모델)와 에이전트 배정이 조용히 null 이 되고, 다음에 웹에서
                # 열면 초기화돼 있다(docs/domains/12 ③).
                for k in _absent:
                    if not doc.get(k) and prev.get(k):
                        doc[k] = prev[k]
            _keep_identity(doc, prev if isinstance(prev, dict) else None)
        if not doc["id"] or not (doc["history"] or doc["messages"]):
            return doc  # 빈 세션으로 보관함을 어지럽히지 않는다
        path = _session_path(doc["id"])
        _write_json(path, doc)
        _mirror(path, doc)
        if not _db.configured():
            # DB 모드에서는 자르지 않는다(D114) — 사이드바 목록이 표에서 오고 파일은 상한 없이 남는다.
            # 100개 상한은 파일 100개를 매번 읽던 시절의 값이다.
            _prune()
    return doc


def update_doc(sid: str, mutate: Callable[[Optional[dict]], Optional[dict]]) -> Optional[dict]:
    """한 세션의 읽기 · 고치기 · 쓰기를 `_lock()` 안에서 한 번에 한다 — 공유 세션의 큐 · 대화록이 이 길로만 바뀐다(D582). `mutate` 는 지금 문서
    (없거나 못 읽으면 None)를 받아 쓸 문서를 돌려준다. None 이면 쓰지 않고 지금 문서를 돌려준다. `mutate` 의 예외는 아무것도 쓰지 않고 그대로 나간다."""
    path = _session_path(sid)
    if path is None:
        raise ValueError(f"Invalid session id: {sid!r}")
    with _lock():
        try:
            raw = json.loads(atomic_io.read_text(path, encoding="utf-8"))
            prev = sanitize_doc(raw) if isinstance(raw, dict) and raw.get("id") else None
        except atomic_io.FileBusy:
            raise
        except (OSError, ValueError, TypeError):
            prev = None
        doc = mutate(prev)
        if doc is None:
            return prev
        doc = sanitize_doc({**doc, "id": sid})
        doc["updated_at"] = _now()
        _write_json(path, doc)
        _mirror(path, doc)
        if not _db.configured():
            _prune()
    if is_shared(doc):
        for heard in _shared_listeners:
            heard(str(doc.get("project_key") or ""))
    return doc


_shared_listeners: list[Callable[[str], None]] = []


def on_shared_change(heard: Callable[[str], None]) -> None:
    """공유 세션이 고쳐지면 그 `project_key` 를 듣는다 - 보고 있는 팀 방이 디스크를 주기로 훑지 않고 곧바로 다시 읽는다."""
    _shared_listeners.append(heard)


def _last_answer(doc: dict) -> list[dict]:
    msgs = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    return next(([m] for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "assistant"), [])


def shared_docs(project_key: str, *, raise_errors: bool = True) -> list[dict]:
    """한 프로젝트의 공유 세션 — 목록과 같은 최신순이고 대화록은 마지막 답 하나뿐이다(방의 줄이 그 앞머리를 보인다, D780). DB 모드는 표의 가벼운 길(`list_session_summaries`)이라 그것도 없다.
    기본(`raise_errors=True`)으로 저장소 읽기 오류(`OSError`)를 빈 목록으로 삼키지 않고 호출자에게 전파한다."""
    docs: Optional[list] = None
    if _db.available():
        try:
            docs = _db.list_session_summaries()
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    if docs is None:
        docs = list_docs(raise_errors=raise_errors)
    out = []
    for d in docs:
        if is_shared(d) and d.get("project_key") == project_key and d.get("id"):
            doc = sanitize_doc({**d, "messages": _last_answer(d), "history": []})
            out.append(doc)
    return out


def prune_log_path() -> Path:
    return storage.runs_dir() / "chat" / "pruned.log"


def _identify(p: Path) -> tuple[str, bool]:
    """상한 밖 세션 하나를 한 번 읽어 (프룬 장부에 남길 신원 한 줄, 지켜야 하는가)를 낸다 — **지우기 전에** 읽어야 한다.

    id 만 적으면 나중에 "무슨 대화였는지"를 아무도 복원할 수 없다. 제목·턴 수·마지막
    갱신 시각까지 적어야 사용자가 "그 대화 어디 갔지"에 답할 수 있다.

    지키는 것은 서버가 쥔 일이 남은 대화다(`has_pending_work`) — 오래 도는 차례의 문서는 그 사이 mtime 이 그대로라 상한 밖으로 밀리는데, 그것을 자르면
    끝난 차례의 정산(`_settle`)이 없는 문서를 만나 답을 조용히 잃는다. 판정은 `update_doc` 이 구동기에 주는 꼴 그대로다(id 가 있고 정리한 문서에 두 칸이
    선다). 지금 못 읽는 파일(다른 프로세스가 쥐었다)은 일이 남았는지 알 수 없어 이번에는 지킨다 — 다음 저장이 다시 본다. 파손 파일은 구동기도 없는
    문서로 읽으므로 예전처럼 자른다.
    """
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return "", True
    except ValueError:
        d = {}
    if not isinstance(d, dict):
        d = {}
    pending = False
    if d.get("id") and (d.get("queue") or d.get("running")):
        try:
            pending = has_pending_work(sanitize_doc(d))
        except (TypeError, ValueError):
            pending = False
    title = str(d.get("title") or "").replace("\n", " ")[:60]
    return (f"{p.stem} · turns={d.get('turns')} · updated={d.get('updated_at')} "
            f"· {title!r}"), pending


def _append_prune_log(lines: list[str]) -> None:
    """버린 세션을 장부에 적는다 — 조용한 절단 금지(vault_curator._truncate_log 관례).

    장부 자체도 무한히 자라면 안 되므로 상한에서 오래된 줄부터 버리되, **버렸다는 사실을
    같이 적는다**. 여긴 이미 `_lock()` 안이라 읽고-쓰기가 다른 저장과 경합하지 않는다.
    """
    if not lines:
        return
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    p = prune_log_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        prev = p.read_text(encoding="utf-8") if p.is_file() else ""
        body = prev + "".join(f"{stamp} · dropped · {ln}\n" for ln in lines)
        if len(body.encode("utf-8")) > PRUNE_LOG_MAX_BYTES:
            kept: list[str] = []
            used = 0
            for ln in reversed(body.splitlines(keepends=True)):
                b = len(ln.encode("utf-8"))
                if used + b > PRUNE_LOG_MAX_BYTES:
                    break
                kept.append(ln)
                used += b
            kept.reverse()
            dropped = len(body.splitlines()) - len(kept)
            body = (f"{stamp} · log truncated — dropped {dropped} older line(s) "
                    f"(cap {PRUNE_LOG_MAX_BYTES}B)\n") + "".join(kept)
        p.write_text(body, encoding="utf-8")
    except OSError:
        pass    # 장부는 부가물 — 못 적어도 프룬 자체를 막지 않는다


def _prune() -> None:
    """보관함을 SESSIONS_KEEP 개로 자른다 — **자를 때 흔적을 남긴다**.

    지금(2026-08-11 실측) 보관함은 정확히 100개, 즉 상한에 닿아 있다. 새 세션 하나마다
    가장 오래된 하나가 사라지는데 그 사실이 어디에도 안 남아서, 사용자에게는 "어제 그
    대화가 사라졌다"로만 보인다. 이 레포의 원칙은 반대다 — 버린 건 버렸다고 적는다.

    서버가 쥔 일이 남은 대화(공유 세션 · 봇 대화의 `running` · `queue`)는 상한 밖이어도 자르지 않는다(`_identify`). 그런 대화는 상한에 더해 남고,
    일이 끝나면 그 저장으로 최신이 됐다가 다시 오래되면 잘린다 — 새 대화를 대신 자르지는 않는다. 장부와 경고는 **실제로 지운 것**만 센다:
    한 파일을 못 지워도(Windows 의 공유 위반) 나머지는 자르고, 못 지운 파일은 다음 저장이 다시 본다.
    """
    try:
        old = sorted(sessions_dir().glob("*.json"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    dropped: list[str] = []
    for p in old[SESSIONS_KEEP:]:
        # 신원은 지우기 전에 읽는다 — 지운 뒤엔 제목도 턴 수도 없다
        line, pending = _identify(p)
        if pending:
            continue
        try:
            p.unlink(missing_ok=True)
        except OSError:
            continue
        dropped.append(line)
    if dropped:
        _append_prune_log(dropped)
        _log.warning("chat session archive is at its cap (%d) — dropped %d oldest session(s); "
                     "see %s", SESSIONS_KEEP, len(dropped), prune_log_path())


def load_doc(sid: str) -> Optional[dict]:
    """보관함 단건 — 없거나 파손이면 None."""
    path = _session_path(sid)
    if path is None:
        return None  # 경로 탈출 방지(D117)
    try:
        d = json.loads(atomic_io.read_text(path, encoding="utf-8"))
        return sanitize_doc(d) if isinstance(d, dict) and d.get("id") else None
    except (OSError, ValueError, TypeError):      # 못 읽는 파일·모양이 어긋난 칸 — 없는 세션으로 답한다(V2-S-7)
        return None


def _parse_doc(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


_OPERATOR_KEY = b'"operator"'


def _parse_operated(path: Path) -> Any:
    """봇 대화 후보만 해석한다(D741) — `operator` 칸 이름의 바이트가 없는 파일(사람의 대화)은 해석하지 않고 건너뛴다. 칸 이름은 `_write_json` 이 쓴 그대로라
    바이트 거름이 놓치는 봇 대화는 없다. 칸이 null 이거나 본문의 같은 낱말로 통과한 문서는 `list_operated_docs` 가 다시 거른다."""
    raw = path.read_bytes()
    if _OPERATOR_KEY not in raw:
        return None
    return json.loads(raw.decode("utf-8"))


def list_operated_docs() -> list[dict]:
    """`operator` 칸이 있는 원본 문서(봇 대화 후보, 정리 전) — 최신순. `list_docs()` 를 그 칸으로 거른 것과 같은 목록이고, 파일 모드에서는 사람의 대화를 해석하지 않는다."""
    return [d for d in list_docs(read=_parse_operated) if d.get("operator") is not None]


def list_docs(limit: Optional[int] = None, *, read: Optional[Callable[[Path], Any]] = None, raise_errors: bool = False) -> list[dict]:
    """보관된 세션 문서 목록 — 최신순. DB 모드는 표(updated_at 순, D114), 파일 모드는 mtime 순.
    손상·소실 파일은 건너뜀. `limit` 이 있으면 **성한 문서를 그만큼 모을 때까지만** 읽는다(대화 검색의 본문 범위 — 손상 파일은 세지 않고
    건너뛰므로 범위를 줄이지 않는다). `raise_errors=True` 이면 디렉터리/파일 `OSError`(`FileNotFoundError` 제외)를 전파한다."""
    reader = _parse_doc if read is None else read
    if _db.available():
        try:
            return _db.list_sessions(limit)
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)

    def _mtime(p: Path) -> int:
        # glob 과 stat 사이에 다른 프로세스가 지운 파일이 전체 목록을 무너뜨리지 않게(적대리뷰 [5])
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    out = []
    folder = storage.runs_dir() / "chat" / "sessions"
    try:
        with os.scandir(folder) as entries:
            candidates = [Path(entry.path) for entry in entries if entry.name.endswith(".json")]
    except FileNotFoundError:
        return []
    except OSError:
        if raise_errors:
            raise
        return []
    files = sorted(candidates, key=lambda p: (_mtime(p), p.name), reverse=True)
    for p in files:
        if limit is not None and len(out) >= limit:
            break
        try:
            d = reader(p)
            if isinstance(d, dict) and d.get("id"):
                out.append(d)
        except FileNotFoundError:
            continue
        except OSError:
            if raise_errors:
                raise
            continue
        except (json.JSONDecodeError, ValueError):
            continue
    return out


def preview_of(texts: Any) -> str:
    """최근 것부터 든 글들 → 목록 한 줄의 미리보기. 글이 있는 첫 메시지의 앞부분이다 — 다듬기(마크다운 표지 걷기)는 그리는 쪽 몫이다(`lib/plainPreview.js`)."""
    for text in texts:
        line = text.strip() if isinstance(text, str) else ""
        if line:
            return line[:PREVIEW_CHARS]
    return ""


def _last_texts(doc: dict) -> list:
    """문서의 트랜스크립트 꼬리 → 최근 것부터 든 글들. `messages` 가 없는 옛 대화는 마지막 쌍의 답 · 질문이다."""
    msgs = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    texts = [m.get("text") for m in reversed(msgs[-PREVIEW_TAIL:]) if isinstance(m, dict)]
    hist = doc.get("history") if isinstance(doc.get("history"), list) else []
    pair = hist[-1] if hist else None
    return [*texts, *reversed(pair)] if isinstance(pair, (list, tuple)) else texts


def summary(doc: dict) -> dict:
    """목록 응답용 요약 — history/messages 제외(페이로드 절감). 미리보기는 저장하지 않고 읽을 때 만든다 — `runs/` 를 다시 쓰지 않아 옛 대화도 같다(불변식 5).
    DB 모드는 표가 트랜스크립트를 빼고 읽으므로 `db.list_session_summaries` 가 꼬리로 만든 `preview` 를 싣는다."""
    out = {**{k: doc.get(k) for k in
              ("id", "updated_at", "title", "turns", "structure", "project", "model", "effort",
               "mode", "agent", "method", "workspace", "mcp", "dynamic_workflow")},
           "preview": doc["preview"] if isinstance(doc.get("preview"), str) else preview_of(_last_texts(doc))}
    if valid_sid(doc.get("continued_from")):
        # 이어받은 대화(D635) — 앞 대화가 자기 끝에 "Continued in a new chat" 줄을 이 목록으로 그린다. 옛 대화의 요약 꼴은 그대로다
        out["continued_from"] = doc["continued_from"]
    if is_operated(doc):
        # 봇 대화(D587)의 표지 — 목록 줄이 "<이름> · MCP" 를 단다. 옛 대화 · 사람의 대화 요약의 꼴은 한 글자도 바뀌지 않는다
        out["operator"] = _operator(doc.get("operator"))
        if isinstance(doc.get("closed"), dict):
            out["closed"] = doc["closed"]
            out["settled"] = True
    return out


def _summaries() -> list[dict]:
    # 공유 세션(D582)은 Chat 의 기록 · 검색에 서지 않는다 — Workspace 가 그 길이고, Chat 의 통째 저장은 그 대화록을 받지 않는다
    if _db.available():
        try:
            return [summary(d) for d in _db.list_session_summaries() if not is_shared(d)]
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    return [summary(d) for d in list_docs() if not is_shared(d)]


def _with_faces(rows: list[dict]) -> list[dict]:
    """봇 대화의 얼굴 재료를 단다(D593) — 연결에 묶인 개인 에이전트의 서비스와, 시작한 봇의 그림(한 응답에서 처음 쓰는 줄에만 data: URL). 봇 대화가 없는 목록은 그대로다."""
    if not any(isinstance(r.get("operator"), dict) for r in rows):
        return rows
    from backend import bot_callers                  # 읽을 때만 — 이 모듈이 연결 쪽 모듈을 기동 때 끌어오지 않게

    return bot_callers.with_faces(rows)


def list_summaries() -> list[dict]:
    """사이드바 목록 — `list_docs` 와 같은 순서의 요약. DB 모드는 트랜스크립트를 표에서 빼고 읽는다(감사 S-16):
    DB 모드는 보관함을 자르지 않으므로 전문을 끌어오면 목록 한 번이 세션 수 × 트랜스크립트가 된다."""
    return _with_faces(_summaries())


# ── 대화 검색(ux12-traycer-extras) ────────────────────────────────────────────
# `GET /api/chat/sessions?q=` — 제목 매치가 먼저(1글자부터), 본문 매치가 다음(2글자부터), 한 대화는 한 번만. 규칙은 Traycer 의 대화 검색(제목 먼저 ·
# 본문은 2글자부터)을 참고해 새로 썼다. **제목은 요약(`list_summaries` — 두 모드 모두 가벼운 길)에서, 본문은 최근 `SESSIONS_KEEP` 개 문서에서만** 찾는다:
# DB 모드는 표를 자르지 않으므로(D114) 전문을 끝없이 읽지 않게 범위를 건다. 응답에 대화 전문은 나가지 않는다 — 요약 + `match` 칸 하나.
SEARCH_MAX_QUERY = 200      # 검색어 상한(글자) — 서버의 400 은 화면 입력칸의 maxLength 밖에서 온 요청을 막는 마지막 문이다
SEARCH_LIMIT = 50           # 한 응답의 결과 수 상한
SEARCH_BODY_MIN = 2         # 본문은 두 글자부터 — 한 글자는 거의 모든 대화에 있다
SNIPPET_LEAD = 24           # 발췌: 첫 매치 앞쪽 글자 수
SNIPPET_TAIL = 56           # 발췌: 매치 뒤쪽 글자 수(합쳐 약 80자)


def normalize_query(q: Any) -> str:
    """검색어 정규화 — NFC · 앞뒤 공백 제거 · 연속 공백 한 칸 · 소문자. 비면 쿼리가 없는 것과 같다(호출부가 목록 그대로 답한다)."""
    if not isinstance(q, str):
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", q)).strip().lower()


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def _snippet(text: str, needle: str) -> Optional[str]:
    """본문에서 첫 매치 앞뒤 약 80자를 한 줄로 — 매치가 없으면 None. 줄바꿈 · 연속 공백은 한 칸, 잘렸으면 앞뒤에 …."""
    base = unicodedata.normalize("NFC", text)
    low = base.lower()
    if len(low) != len(base):          # 소문자화가 글자 수를 바꾼 드문 경우(예: İ) — 오프셋이 어긋나므로 소문자 본문에서 자른다
        base = low
    at = low.find(needle)
    if at < 0:
        return None
    start = max(0, at - SNIPPET_LEAD)
    end = min(len(base), at + len(needle) + SNIPPET_TAIL)
    body = re.sub(r"\s+", " ", base[start:end]).strip()
    return ("…" if start > 0 else "") + body + ("…" if end < len(base) else "")


def search(needle: str, limit: int = SEARCH_LIMIT) -> list[dict]:
    """`needle`(`normalize_query` 를 거친 비지 않은 글)로 대화를 찾는다 — 요약 + `match: {in: 'title'|'body', snippet}`. 최근순, 최대 `limit`."""
    return search_ex(needle, limit)[0]


def search_ex(needle: str, limit: int = SEARCH_LIMIT) -> tuple[list[dict], int]:
    """`search` 와 같되 **본문 범위 밖에 있는 대화 수**도 준다 — 제목만 찾힌 오래된 대화가 있음을 화면이 한 줄로 말하게(DB 모드는 표를 자르지 않는다)."""
    if not needle:
        return [], 0
    out: list[dict] = []
    seen: set = set()
    summaries = _summaries()
    beyond = max(0, len(summaries) - SESSIONS_KEEP) if len(needle) >= SEARCH_BODY_MIN else 0
    for s in summaries:
        title = s.get("title")
        if isinstance(title, str) and needle in _fold(title):
            out.append({**s, "match": {"in": "title", "snippet": ""}})
            seen.add(s.get("id"))
            if len(out) >= limit:
                return _with_faces(out), beyond
    if len(needle) < SEARCH_BODY_MIN:
        return _with_faces(out), beyond
    for doc in list_docs(limit=SESSIONS_KEEP):
        if not isinstance(doc, dict) or doc.get("id") in seen or is_shared(doc):
            continue
        msgs = doc.get("messages")
        if not isinstance(msgs, list):
            continue
        for m in msgs:
            text = m.get("text") if isinstance(m, dict) else None
            if not isinstance(text, str):
                continue
            snip = _snippet(text, needle)
            if snip is not None:
                out.append({**summary(doc), "match": {"in": "body", "snippet": snip}})
                seen.add(doc.get("id"))
                break
        if len(out) >= limit:
            break
    return _with_faces(out), beyond


def delete_doc(sid: str) -> bool:
    """보관함 단건 지우기 — 지웠으면 참, 없거나 지울 수 없으면 거짓.

    다시 읽기 · 판정 · 지우기 · 표의 행 지우기가 `save_doc` · `update_doc` 과 같은 `_lock()` 한 구간이다. 그래서 지우기와 겹친 쓰기는 둘 중 하나로만
    끝난다 — 받은 지시의 쓰기(`chat_operate.send`)가 먼저 끝나 여기서 보이거나(→ `SessionBusy`), 지운 뒤에 시작해 없는 대화로 거절된다. 잠금이
    따로이던 때는 그 쓰기의 읽고-고치기 사이에 파일이 지워져, 받았다고 답한 지시가 대화와 함께 사라지거나 지웠다고 답한 대화가 그 쓰기로 되살아났다.

    도는 차례나 기다리는 지시가 남은 봇 대화(D587)는 지우지 않는다(`SessionBusy`) — 지운 뒤에도 그 run 은 돌고 봇은 없는 대화를 묻는다. 먼저 멈춘다.
    공유 세션은 일이 남아 있어도 주인이 지울 수 있다(D599 — 문서가 없는 대화의 차례는 닫는 쪽으로 푼다). 파일을 누가 쥐고 있으면 `FileBusy`(409)다.
    잠금은 다시 들어갈 수 없다 — 이 안에서 `update_doc` · `save_doc` 을 부르지 않는다.
    """
    p = _session_path(sid)
    if p is None or not p.exists():
        return False                    # 잠금 파일을 만들기 전의 빠른 답 — 판정은 아래 잠금 안에서 다시 한다
    with _lock():
        try:
            raw = json.loads(atomic_io.read_text(p, encoding="utf-8"))
        except FileNotFoundError:
            return False                # 잠금을 기다리는 사이 다른 지우기 · 프룬이 먼저 지웠다
        except atomic_io.FileBusy:
            raise                       # 있는데 누가 쥐고 있다 — "없다"(404)가 아니라 409(main 의 처리기)
        except OSError:
            return False                # 지금 못 읽는 파일 — 일이 남았는지 모르는 채로 지우지 않는다
        except ValueError:
            raw = None                  # 파손 파일 — 구동기도 없는 문서로 읽는다(`update_doc`). 예전처럼 지운다
        try:
            doc = sanitize_doc(raw) if isinstance(raw, dict) and raw.get("id") else None
        except (TypeError, ValueError):
            doc = None
        if is_operated(doc) and has_pending_work(doc):
            raise SessionBusy(sid)
        try:
            atomic_io.unlink(p)
        except atomic_io.FileBusy:
            raise
        except OSError:
            return False
        if _db.available():
            try:
                _db.delete_session(sid)
            except Exception as exc:  # noqa: BLE001
                _db._mark_down(exc)
    return True


def can_resume_session(
    resume_token: Optional[str],
    *,
    dynamic_workflow: Any = None,
    agent_id: Optional[str] = None,
) -> bool:
    """`resume_token` 을 `dynamic_workflow='off'`(측정 가능한 형태)로 이어가도 되는지 확인한다.

    `dynamic_workflow == 'off'` 인 턴은 그 세션을 연 첫 실행(또는 앞 실행)도 `dynamic_workflow == 'off'`
    (또는 `fanout` 이 `'off'`/`'none'`)로 열렸을 때만 재개를 허용한다.
    """
    token = (resume_token or "").strip() if isinstance(resume_token, str) else ""
    if not token:
        return False
    if dynamic_workflow != "off":
        return True
    sdoc = load_doc(token)
    if isinstance(sdoc, dict):
        if agent_id and sdoc.get("agent") and sdoc.get("agent") != agent_id:
            return False
        if sdoc.get("dynamic_workflow") != "off":
            return False
    runs_root = storage.runs_dir()
    matched_runs: list[dict] = []
    if runs_root.exists():
        for day_dir in sorted(runs_root.iterdir()):
            if not day_dir.is_dir() or day_dir.name == "chat" or day_dir.name == "cache":
                continue
            for run_dir in sorted(day_dir.iterdir()):
                run_file = run_dir / "run.json"
                if not run_file.is_file():
                    continue
                try:
                    doc = run_record.read(run_file)
                except (OSError, ValueError):
                    continue
                if not isinstance(doc, dict):
                    continue
                node_execs = [
                    ne for ne in (doc.get("node_executions") or doc.get("executions") or [])
                    if isinstance(ne, dict)
                ]
                session_tokens = doc.get("session_tokens") if isinstance(doc.get("session_tokens"), dict) else {}
                if (
                    doc.get("session_token") == token
                    or session_tokens.get("agent") == token
                    or any(ne.get("session_token") == token for ne in node_execs)
                    or ((doc.get("input") or {}).get("resume_token") == token)
                ):
                    matched_runs.append(doc)
    if not matched_runs:
        return isinstance(sdoc, dict) and sdoc.get("dynamic_workflow") == "off"
    # 세션을 연 첫 실행부터 모든 실행이 측정된 형태(dynamic_workflow='off' 또는 fanout in ('off', 'none'))여야 한다
    for doc in matched_runs:
        nodes = ((doc.get("structure") or {}).get("graph") or {}).get("nodes") or []
        first_node = nodes[0] if nodes and isinstance(nodes[0], dict) else {}
        if agent_id and first_node.get("agent_ref") and first_node.get("agent_ref") != agent_id:
            return False
        node_dw = first_node.get("dynamic_workflow")
        inp_dw = (doc.get("input") or {}).get("dynamic_workflow")
        execs = [
            e for e in (doc.get("node_executions") or doc.get("executions") or [])
            if isinstance(e, dict)
        ]
        fanouts = [e.get("fanout") for e in execs if e.get("fanout") is not None]
        if fanouts:
            opened_off = all(f in ("off", "none") for f in fanouts)
        else:
            opened_off = node_dw == "off" or inp_dw == "off"
        if not opened_off:
            return False
    return True

