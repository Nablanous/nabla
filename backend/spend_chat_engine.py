"""채팅 엔진의 비용 문(D649, 계약 4.3) — 엔진의 모델 호출 입구 넷(턴 시작 · 진행 중 지시 · 세션 안 모델 전환 · 글 생성)이 시작 전에 지나는 판정 한 곳.

D320(종량 API 비용 문)을 엔진 턴에 한해 고친 결정이 D649 다 — 이 파일은 그 판정만 갖고 결제 영역의 보호 경로(`backend/spend*.py`)에 산다: 판정을 없애거나 바꾸는
변경은 주인의 승인으로 간다(하드 스톱 D610). 입구 대장은 `spend_gate.ENTRANCES` 의 `engine.turn` · `engine.text` 이고, 문이 걸렸는지는 라우트 모듈의 칸
(`chat_engine_api.COST_DOOR`)이 말한다. 라우트는 `backend/chat_engine_api.py`, 특화 에이전트의 자료는 `backend/chat_engine.py` 다.

판정(순서가 곧 규칙이다):
1. 문이 빠졌으면(라우트의 `COST_DOOR` 가 None) 모든 입구를 거절한다 — 닫힌 쪽으로 실패한다.
2. 전송이 `cli`(엔진의 모든 provider 드라이버)면 드라이버 · 환경 변수 이름과 무관하게 구독(`subscription`)이다. `api`(직접 HTTP 모델 API)면 종량이고, Nabla 의 비용 규칙이
   그 호출을 묶지 못해(`spend_gate.bounded` 는 Nabla 자기 어댑터의 요청 훅만 묶는다) `metered_api_unbounded` 로 거절한다. `local`(이 PC 의 루프백 모델 서버로 가는 HTTP -
   Local Models 드라이버 · 루프백 글 생성기, D706)은 과금 분류 `local` 이고 이 파일의 갈래(`_local_refusal`)를 지날 때만 다음 줄로 간다: 엔진이 실은 `endpoint` 가
   있으면 Nabla 의 루프백 판정(`local_models.is_loopback_url`, 자격 글 없는 http(s))을 지나야 하고, 턴 입구 · 모델 전환은 `localModel` 드라이버만 받으며(그 드라이버는
   주소가 없으면 루프백 프리셋만 묻는다), 글 생성은 `localModel` 이 아니면 루프백 `endpoint` 가 있어야 한다. 그 밖은 `local_endpoint_not_loopback` ·
   `transport_not_admitted` 로 거절한다. 그 밖의 낱말은 `TRANSPORTS` 표에 있든 없든 `transport_not_admitted` 로 거절한다(허용 목록 - 지나는 것은 `ADMITTED_TRANSPORT` 와
   검사를 지난 `LOCAL_TRANSPORT` 뿐이다). 표는 요청의 꼴을 검사할 뿐 문을 열지 않는다: 새 전송은 이 파일에서 갈래를 따로 열어야 지난다. 그래서 표의 정본도 이 파일
   (결제 영역의 보호 경로)이 갖는다 - 보호되지 않는 모듈에 낱말을 더해 문이 열리는 길이 없게.
3. **Nabla 가 만든 스레드**(D651 3단계 - 엔진 스레드 API, 설계 §5.2)는 4 의 특화 에이전트 줄과 기본 instance 의 허용보다 **먼저** 선다. 스레드가 Nabla 의 기록
   (`engine_threads.admission_record`)에 있으면 그 기록이 판정표의 스레드 줄을 대신하고, 엔진이 싣는 출처 낱말은 줄을 고르는 데만 쓴다(`nabla_thread`):
   Nabla 가 보낸 걸음(메시지 id 가 기록의 걸음)과 엔진의 이어가기 · 메시지 없는 입구는 호출자의 허락(`engine_threads.grant` - Task 가 아직 승인돼 돌고 연결이
   그 Task 를 허락하나, 턴 입구면 그 차례의 담당 · instance · 모델 · 런타임 모드가 그 Task 의 승인 카드가 보인 자리 안인가 - `task_threads.turn_outside`)이 서야 하고
   그때 위임 스위치(`not_delegatable`)는 보지 않는다. Task 스레드의 `(user, server)`(질문의 답 - 엔진은 다른 에이전트의 MCP 답도
   이 짝으로 싣는다)도 호출자의 허락을 잰다. 사람이 Chat 에서 끼어든 말(`(user, web | mobile)`)은 허락을 재지 않는다. 다른 에이전트가 MCP 로 넣은 말은
   Task 스레드면 거절(`nabla_thread_reserved`), TUI 스레드면 판정표 그대로다. MCP 도장 없이 Task 스레드에 닿는 다른 에이전트의 길(대기열의 메시지 고치기 ·
   질문 답)은 엔진이 먼저 막아야 한다(계약 4.3 · 8). 표에 없는 짝 · 앞뒤가 맞지 않는 걸음은 거절(`unknown_sender`), 읽을 수 없는 기록은
   닫힌 쪽(`nabla_caller_closed`)이다. 기록에 없는 스레드는 이 줄이 없는 것과 같다 - 다만 Task 스레드에서 나온 스레드(`parentThreadId` 가 Task 스레드 · 혈통으로
   풀린다 - `subagent` 낱말과 무관하게, 사람이 Chat 에서 만든 스레드만 빼고, 몇 대를 내려가도 - 이 문이 처음 본 자식마다 적는 혈통 `engine_threads.write_lineage`)는
   그 일을 낸 Task 의 허락이 서고 턴 입구면 그 Task 의 승인 카드가 보인
   런타임 모드보다 넓지 않아야(`task_threads.delegated_outside` - 모델 · instance 는 재지 않는다) 판정표로 간다. 부모의 기록 · 혈통이 깨졌거나
   알던 뿌리가 읽히지 않으면 없는 것으로 읽지 않고 닫는다(`nabla_caller_closed`).
4. 특화 에이전트(`agentId`)면 없는 에이전트(그 연결에 허락하지 않은 스쿼드의 줄도 - 목록 · 오버레이와 같다, `chat_engine.find` 의 `conn_id`) · instance 나
   드라이버가 그 에이전트의 것이 아님 · 목록의 거절(꺼짐 · 격리 · 기반 · 칸 · 계정 · 모델) · 위임 불가
   (D649 4 - 아래 판정표와 `persons_turn`: 사람이 만들지 않은 스레드, 하위 에이전트, 다른 에이전트가 MCP 도구로 넣은 메시지 - 3 이 사람의 일로 읽은 차례는 묻지
   않는다) · 권한 상한 초과 · 묶인 모델 밖(턴 입구만)을 거절한다. 턴 입구가 런타임 모드를 싣지 않으면 엔진이 쓸 수 있는 가장 넓은 모드(full-access)로 잰다(D657 -
   상한은 늘 걸린다). 특화 에이전트의 instance(`nabla-…`)인데 에이전트를 말하지 않으면 거절한다 — 그 검사를 건너뛰는 길이 없게.
5. 판정은 허용 · 거절 모두 감사 원장(`audit/<UTC 날짜>.jsonl`, 종류 `engine.admission`)에 한 줄씩 남는다 — 스레드 · run · attempt · instance · 에이전트 · 입구 ·
   판정 · 과금 분류, Nabla 의 스레드면 호출자 종류(task · tui)와 Task id · 그 연결 id. 환경 변수 이름 · 계정 폴더 · 열쇠는 싣지 않는다(D649 5).
   Codex 위의 Del(D673)은 CLI 전송이지만 그 Codex 의 모델 공급자가 Nabla 의 모델 중계라 돈이 OpenRouter 로 나간다 - 감사 줄의 과금 분류는 구독이 아니라
   `metered` 이고 `meteredBy: nabla_relay` 를 단다(`relay_metered`, D671 결정 11). 판정 · 거절은 그대로이고 엔진에 돌려주는 답(계약 4.3 의 `billingClass`)도
   그대로다 - 그 턴의 돈은 이 문이 아니라 Del 의 월간 몫이 묶는다(중계의 예약, D673 결정 10). 일일 비용 상한은 Del 을 묶지 않는다(주인 결정 2026-11-05).
   API 키로 도는 하네스(DeepSeek, D880)도 CLI 전송이지만 돈은 사람의 키로 나간다 - 감사 줄은 `metered` 이고 `meteredBy: harness_key` 다(`key_metered`). 그 턴의
   값을 Nabla 는 모른다(하네스가 알리지 않는다). 그래서 키의 주인이 그때 시작한 차례만 지난다(`key_owners_turn` - 4 의 판정표보다 좁다). 다른 에이전트가 낸 차례와
   사람의 도장을 달고 저절로 오는 차례(예약 · webhook 의 배달, Routine · Task 의 걸음)는 `not_delegatable` 로 거절한다. 그 하네스로 지은 특화 에이전트(`nabla-<id>`)도
   같다: 저장된 위임 스위치가 켜져 있어도 그렇고, 감사 줄도 종량이다. 답의 꼴은 다른 CLI 와 같다.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Optional

from backend import chat_engine, engine_threads
from backend.chat_engine import EngineError

PHASES = chat_engine.PHASES
TURN_PHASES = chat_engine.TURN_PHASES
#: 엔진이 신고하는 전송 낱말(계약 4.3) - 요청의 꼴 검사용이다. 여기에 낱말을 더해도 그 전송은 열리지 않는다(`decide` 는 `ADMITTED_TRANSPORT` 와
#: `_local_refusal` 을 지난 `LOCAL_TRANSPORT` 만 지나게 한다)
TRANSPORTS = ("cli", "api", "local")
#: 설치된 CLI(구독) - 검사 없이 다음 줄로 가는 전송이다. 종량 `api` 와 표 밖 낱말은 모두 거절이다
ADMITTED_TRANSPORT = "cli"
#: 이 PC 의 루프백 모델 서버로 가는 HTTP(D706) - `_local_refusal` 을 지날 때만 다음 줄로 간다
LOCAL_TRANSPORT = "local"
LOCAL_MODEL_DRIVER = "localModel"
LOCAL_NOT_LOOPBACK = "local_endpoint_not_loopback"
ENDPOINT_MAX = 2048
TRANSPORT_NOT_ADMITTED = "transport_not_admitted"
SUBSCRIPTION, METERED = chat_engine.SUBSCRIPTION, chat_engine.METERED
#: 루프백 모델 서버의 호출 - 구독도 종량도 아니다(그 PC 의 하드웨어가 값을 치른다)
LOCAL = "local"
#: 계약 4.3 의 `lineage.ancestors` 상한(포크의 `NABLA_LINEAGE_ANCESTORS_MAX`)
LINEAGE_ANCESTORS_MAX = 32
INTERACTIONS = engine_threads.INTERACTIONS
_EFFORT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# D649 4 - 위임 스위치가 꺼진 특화 에이전트의 판정표. 낱말은 엔진(T3)의 것 그대로다: 만든 쪽 `createdBy` 는 user · agent · system, 출처
# `creationSource` 는 web · mobile · mcp · provider · server(포크의 `packages/contracts/src/orchestrationV2.ts` 의 `OrchestrationV2Actor` ·
# `OrchestrationV2CreationSource`). 위에서부터 처음 맞는 줄이 판정이고, 표에 없는 값(모르는 낱말 · 한쪽만 null 인 짝)은 거절이다 - 닫힌 쪽.
# 엔진은 이 넷과 `subagent` 밖의 출처(보낸 스레드 · 예약 작업 id)를 싣지 않으므로 판정도 이 칸만 본다.
#
#   칸 = 값                              판정   그 값을 싣는 엔진의 길
#   subagent = true                      거절   하위 에이전트 스레드(delegate_task 의 자식 · provider 의 하위 에이전트), 연결된 환경이 맡긴 일
#   threadCreatedBy = agent              거절   delegate_task · create_threads · t3_thread_launch, 에이전트가 만든 예약 작업이 지은 스레드
#   thread 칸 모두 null(threadId 도)      ↓      text.generate 만 메시지 칸으로(커밋 · 브랜치 · PR 문구 - 스레드가 없다). 다른 입구는 거절
#   threadCreatedBy = user               ↓      메시지 칸으로(스레드의 출처는 묻지 않는다)
#   threadCreatedBy = system             ↓      엔진이 지은 스레드(첫 실행의 빈 스레드 · 가져온 세션 - (system, server)). 사람의 메시지만 사람의 차례다(D657):
#                                               메시지 칸의 (user, web | mobile | server) 와 메시지가 없는 입구만 허용, 에이전트 · 엔진 · MCP 쪽 출처는 거절
#   그 밖의 thread 칸(null · 모르는 낱말)  거절
#   message = (user, web | mobile)       허용   사람이 쓴 메시지(composer · 대기열 · 진행 중 지시), 사람이 만든 예약 작업의 배달(만든 사람의 짝을 싣는다)
#   message = (user, server)             허용   사람의 답을 엔진이 넣은 것(에이전트의 질문에 한 답 · 승인 의견)
#   message = (agent, server)            허용   엔진의 이어가기(재시작 · 충돌 뒤 이어가기, 사용 한도 뒤 재개, 유휴 압축, 위임한 일의 완료 · 질문 알림,
#                                               PR 지켜보기의 깨움) - 사람이 만든 스레드만
#   message = (agent, provider)          허용   그 스레드의 provider 가 제 배경 작업 뒤에 스스로 깨운 것 - 사람이 만든 스레드만
#   message = (system, server)           허용   엔진 자신의 알림 - 사람이 만든 스레드만
#   message = (null, null)               허용   model.switch · text.generate 만(메시지가 없는 입구). turn.start · turn.steer 는 거절
#   message = (아무나, mcp)               거절   다른 에이전트가 MCP 도구로 넣은 메시지(t3_thread_send, delegate_task · create_threads · t3_thread_launch 의
#                                               첫 메시지, 에이전트가 만든 예약 작업의 배달) - 쓴 쪽이 무엇으로 적혔든
#   그 밖의 짝                            거절
PEOPLE_THREAD = "user"
ENGINE_THREAD = "system"
PERSON_MESSAGES = frozenset({("user", "web"), ("user", "mobile"), ("user", "server")})
#: 엔진이 질문의 답(메시지로 받는 질문 - `async-answer:<요청 id>`)을 싣는 짝 - 누가 답했든(사람 · 다른 에이전트의 MCP 답) 같다
ANSWER_MESSAGE = ("user", "server")
CONTINUATIONS = frozenset({("agent", "server"), ("agent", "provider"), ("system", "server")})
ENGINE_MESSAGES = PERSON_MESSAGES | CONTINUATIONS
NO_MESSAGE_PHASES = ("model.switch", "text.generate")
THREADLESS_PHASE = "text.generate"

# D651 3단계 - Nabla 가 엔진 스레드 API 로 만든 스레드(기록 `inbox/engine-threads/`)의 판정표(설계 §5.2). 기록이 스레드 줄을 대신하고 메시지 칸은 줄을 고르는 데만 쓴다.
# 위에서부터 처음 맞는 줄이 판정이다.
#
#   경우                                                    판정
#   기록을 읽을 수 없다(깨졌다 · 다른 스레드의 것)              거절 nabla_caller_closed - 판정표의 넓은 쪽으로 떨어지지 않는다
#   messageId 가 Nabla 가 보낸 걸음(만들기 · 메시지)           메시지 칸이 사람 · 엔진의 짝이면 호출자 허락이 설 때 사람의 일로 허용, 아니면(MCP · 모르는 짝) 거절 unknown_sender
#   message = (user, server), Task 스레드                    질문의 답 - 엔진은 누가 답했든(사람 · 다른 에이전트의 MCP 답) 이 짝이다. 호출자 허락이 서면 사람의 일로 허용,
#                                                           아니면 거절 nabla_caller_closed
#   message = (user, web | mobile | server)                 사람이 그 스레드에 끼어든 말 - 허락을 재지 않고 사람의 일로 허용
#   message = (agent, server) · (agent, provider) · (system, server)
#                                                           엔진의 이어가기 · 알림 - 호출자 허락이 서면 사람의 일로 허용, 아니면 거절 nabla_caller_closed
#   message = (null, null), model.switch · text.generate     메시지 없는 입구 - 호출자 허락이 서면 허용, 아니면 거절 nabla_caller_closed
#   message = (아무나, mcp)                                   Task 스레드면 거절 nabla_thread_reserved, TUI 스레드면 위의 판정표 그대로
#   그 밖의 짝 · 한쪽만 null                                   거절 unknown_sender
#
# "사람의 일로 허용" 은 위임 스위치(not_delegatable)를 보지 않는다는 뜻이다 - 특화 에이전트의 거절 · 상한 · 모델 줄은 그대로 잰다. 하위 에이전트(subagent)는 사람의 일로 읽지 않는다.
NABLA_RESERVED = "nabla_thread_reserved"
#: Nabla 의 모델 중계로 값을 치르는 턴의 감사 표지(D673) - 구독 턴이 아니다
RELAY_METER = "nabla_relay"
#: 사람의 API 키로 도는 하네스의 턴(D880) - 구독 턴이 아니다
KEY_METER = "harness_key"
#: 엔진이 예약 작업 · webhook 의 배달에 붙이는 메시지 id 의 앞머리(포크의 `ScheduledTaskService.ts`) - 도장은 그 작업을 만든 사람의 짝이라 이것으로만 알아본다
SCHEDULED_MESSAGE = "scheduled-task-message:"
#: 그 하네스의 차례를 키의 주인이 시작하지 않았을 때의 도움말
OWNERS_ONLY = "Write to it in Chat: other agents, routines and scheduled prompts can't use it yet."
UNKNOWN_SENDER = "unknown_sender"
RESERVED_MESSAGE = "This conversation belongs to a Nabla task. Other agents can't send to it."
UNKNOWN_MESSAGE = "Nabla could not tell who sent this message, so this turn was not started."
BROKEN_MESSAGE = "Nabla could not read its record of this conversation, so this turn was not started."
BROKEN_LINEAGE = "Nabla could not tell which task this delegated work came from, so this turn was not started."


def _invalid(message: str) -> EngineError:
    return EngineError(400, "invalid_request", message)


def _env_names(body: dict[str, Any]) -> list[str]:
    """이름만 받는다(계약 4.3). 이름의 꼴이 아니면 값이 섞인 것일 수 있어 거절하고, 그 글자를 어디에도 되비추지 않는다."""
    names = body.get("envNames", [])
    if names is None:
        return []
    if not isinstance(names, list) or len(names) > 200 or not all(isinstance(n, str) and chat_engine._ENV_NAME_RE.fullmatch(n) for n in names):
        raise _invalid("envNames must list environment variable names only")
    return list(dict.fromkeys(names))


MESSAGE_ID_MAX = 4096


def _message_id(body: dict[str, Any]) -> Optional[str]:
    """엔진의 메시지 id(계약 4.3) - 엔진은 제 id 를 그대로 싣는다. 에이전트가 고른 열쇠를 품는 id(`message:delegated-task-question:<열쇠>` - 빈칸 · 한글 · 괄호)도
    엔진의 것이라 꼴로 거절하지 않는다(거절하면 사람의 차례가 막힌다). Nabla 가 지은 id 는 UUID 라 기록과의 견줌은 글자 그대로다. 글이 아니거나 비었거나 너무 길거나
    제어 문자를 품으면 400 이다."""
    value = body.get("messageId")
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > MESSAGE_ID_MAX
            or any(ord(char) < 0x20 or ord(char) == 0x7f for char in value)):
        raise _invalid("messageId must be the engine message id")
    return value


def _message_label(value: Optional[str]) -> Optional[str]:
    """감사 줄의 메시지 id - 엔진 id 규칙에 맞으면 그대로, 아니면 그 해시(`h-` + sha256 앞 24자)다(에이전트가 고른 글을 원장에 그대로 싣지 않는다)."""
    if value is None or chat_engine._RUN_RE.fullmatch(value):
        return value
    return "h-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _lineage(body: dict[str, Any]) -> Optional[dict[str, Any]]:
    """계약 4.3 의 `lineage`({rootThreadId, ancestors, truncated, launchedByThreadId}) - 없으면(옛 엔진 · 스레드 없는 글 생성) None.
    알려진 칸의 꼴이 틀리면 400 이고 모르는 칸은 버린다."""
    raw = body.get("lineage")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise _invalid("lineage must be an object or null")
    text = chat_engine._optional_text
    root = text(raw, "rootThreadId", chat_engine._THREAD_RE, "the engine thread id")
    launched = text(raw, "launchedByThreadId", chat_engine._THREAD_RE, "the engine thread id")
    truncated = raw.get("truncated")
    if not isinstance(truncated, bool):
        raise _invalid("lineage.truncated must be true or false")
    ancestors = raw.get("ancestors")
    if (not isinstance(ancestors, list) or len(ancestors) > LINEAGE_ANCESTORS_MAX
            or not all(isinstance(tid, str) and chat_engine._THREAD_RE.fullmatch(tid) for tid in ancestors)):
        raise _invalid(f"lineage.ancestors must list at most {LINEAGE_ANCESTORS_MAX} engine thread ids")
    return {"rootThreadId": root, "ancestors": list(ancestors), "truncated": truncated, "launchedByThreadId": launched}


def admission_request(body: Any) -> dict[str, Any]:
    """계약 4.3 의 요청 → 검사한 칸. 모르는 칸은 버린다(엔진이 칸을 더해도 문이 닫히지 않게). 틀린 칸은 400 이다 - 엔진은 그것도 시작하지 않는다."""
    body = chat_engine._object(body)
    phase = body.get("phase")
    if phase not in PHASES:
        raise _invalid("phase must be one of " + ", ".join(PHASES))
    transport = body.get("transport")
    if transport not in TRANSPORTS:
        raise _invalid("transport must be " + " or ".join(TRANSPORTS))
    instance = body.get("instanceId")
    if not isinstance(instance, str) or not chat_engine._INSTANCE_RE.fullmatch(instance):
        raise _invalid("instanceId must be the provider instance id")
    driver = body.get("driver")
    if not isinstance(driver, str) or not chat_engine._INSTANCE_RE.fullmatch(driver):
        raise _invalid("driver must be the provider driver name")
    agent = body.get("agentId")
    if agent is not None and not isinstance(agent, str):
        raise _invalid("agentId must be a specialized agent id or null")
    subagent = body.get("subagent", False)
    if not isinstance(subagent, bool):
        raise _invalid("subagent must be true or false")
    interaction = body.get("interactionMode")
    if interaction is not None and interaction not in INTERACTIONS:
        raise _invalid("interactionMode must be default, plan or null")
    text = chat_engine._optional_text
    # 스레드 · run · attempt · 런타임 모드가 null 일 수 있는 입구는 스레드 없는 글 생성(커밋 · 브랜치 · PR 문구)뿐이다(계약 4.3). 다른 입구는 스레드가 있어야 한다
    thread = None if phase == THREADLESS_PHASE and body.get("threadId") is None else chat_engine._required_thread(body)
    out = {"phase": phase, "transport": transport, "threadId": thread, "instanceId": instance, "driver": driver,
           "agentId": agent or None, "runId": text(body, "runId", chat_engine._RUN_RE, "the engine run id"),
           # 그 run 을 시작하거나 그 지시를 낸 메시지의 id(D651 3단계) - Nabla 가 보낸 걸음인지 기록과 견준다(`_message_id`). 메시지 없는 입구는 null 이다
           "messageId": _message_id(body),
           "attemptId": text(body, "attemptId", chat_engine._RUN_RE, "the engine attempt id"),
           "parentThreadId": text(body, "parentThreadId", chat_engine._THREAD_RE, "the engine thread id"),
           # 계약 4.3 추가 칸(포크 3파): 조상 계보 · 위임 출처 · 대화 모드 · 추론 강도(옛 엔진이 생략하면 None)
           "lineage": _lineage(body),
           "delegatedFromThreadId": text(body, "delegatedFromThreadId", chat_engine._THREAD_RE, "the engine thread id"),
           "interactionMode": interaction,
           "effort": text(body, "effort", _EFFORT_RE, "a reasoning effort level or null"),
           "model": text(body, "model", chat_engine._SLUG_RE, "a model name"), "runtimeMode": chat_engine._mode(body),
           "envNames": _env_names(body), "subagent": subagent}
    for key in ("threadCreatedBy", "threadCreationSource", "messageCreatedBy", "messageCreationSource"):
        out[key] = text(body, key, chat_engine._ACTOR_RE, "a short lowercase word or null")
    home = body.get("homePath")
    if home is not None and (not isinstance(home, str) or len(home) > 1024):
        raise _invalid("homePath must be a folder path or null")
    # `local` 호출이 닿는 모델 서버 주소(D706) - 옛 엔진은 칸을 싣지 않는다(None). 판정은 `_local_refusal` 이 한다
    endpoint = body.get("endpoint")
    if endpoint is not None and (not isinstance(endpoint, str) or not endpoint.strip() or len(endpoint) > ENDPOINT_MAX
                                 or any(ch.isspace() for ch in endpoint)):
        raise _invalid("endpoint must be a model server URL or null")
    out["endpoint"] = endpoint
    return out


def _loopback_endpoint(url: str) -> bool:
    """Nabla 의 루프백 판정(`local_models.is_loopback_url`)을 지나고 자격 글(`user:pass@`)이 없는 http(s) 주소인가."""
    from urllib.parse import urlsplit

    from backend import local_models

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return local_models.is_loopback_url(url) and parts.username is None and parts.password is None


def _local_refusal(req: dict[str, Any]) -> Optional[tuple[str, str]]:
    """`local` 전송의 검사(D706) - 지나면 None, 아니면 `(까닭 코드, 문장)`. 주소는 루프백이어야 하고, 주소 없는 `local` 은 루프백 프리셋만 묻는
    `localModel` 드라이버뿐이다. 턴 입구 · 모델 전환은 그 드라이버만 받는다 - 다른 드라이버의 턴이 `local` 로 와서 구독 · 종량 판정을 비켜 가지 않게."""
    endpoint = req.get("endpoint")
    if endpoint is not None and not _loopback_endpoint(endpoint):
        return (LOCAL_NOT_LOOPBACK, "Nabla only admits local model calls to a server on this computer, so this was not started.")
    local_driver = req["driver"] == LOCAL_MODEL_DRIVER
    if req["phase"] != THREADLESS_PHASE and not local_driver:
        return (TRANSPORT_NOT_ADMITTED, "Nabla only starts local model turns through the Local Models provider, so this turn was not started.")
    if endpoint is None and not local_driver:
        return (LOCAL_NOT_LOOPBACK, "Nabla could not tell which server this local call reaches, so it was not started.")
    return None


def persons_turn(req: dict[str, Any]) -> bool:
    """이 차례가 사람의 일인가(D649 4, 이 모듈의 판정표) - 사람이 만든 스레드에서 사람이 쓴 메시지이거나, 엔진이 그 사람의 일을 이어 가는 것이다.
    엔진이 지은 스레드(첫 실행의 빈 스레드 · 가져온 세션)에서는 사람이 쓴 메시지만이다(D657 - 그 스레드의 이어가기 · 알림은 사람의 것으로 읽지 않는다).
    거짓이면 위임 스위치가 꺼진 특화 에이전트를 `not_delegatable` 로 거절한다. 하위 에이전트 · 에이전트가 위임/실행한 스레드 · 에이전트가 만든 스레드 · MCP 로 넣은 메시지 ·
    표에 없는 짝은 거짓이다(모르면 사람이 아니다 - 닫힌 쪽)."""
    lineage = req.get("lineage")
    if req["subagent"] or req.get("delegatedFromThreadId") or (isinstance(lineage, dict) and lineage.get("launchedByThreadId")):
        return False
    no_thread = req["threadId"] is None and req["threadCreatedBy"] is None and req["threadCreationSource"] is None
    if no_thread:
        if req["phase"] != THREADLESS_PHASE:
            return False
    elif req["threadCreatedBy"] not in (PEOPLE_THREAD, ENGINE_THREAD):
        return False
    message = (req["messageCreatedBy"], req["messageCreationSource"])
    if message == (None, None):
        return req["phase"] in NO_MESSAGE_PHASES
    return message in (PERSON_MESSAGES if req["threadCreatedBy"] == ENGINE_THREAD else ENGINE_MESSAGES)


def _ticket() -> str:
    """허가표 - 엔진이 (run, attempt) 에 묶어 두는 불투명한 글. 자격이 아니다(어떤 문도 열지 않는다). 감사 원장의 거름망이 가리지 않는 길이다."""
    return "adm_" + secrets.token_hex(12)


def _ancestors(req: dict[str, Any]) -> list[str]:
    """요청이 가리키는 조상 스레드 id(가까운 것부터, 자기 자신 제외, 중복 제거) - `parentThreadId`, `lineage.launchedByThreadId`,
    `delegatedFromThreadId`, `lineage.ancestors`, `lineage.rootThreadId` 를 모두 훑는다."""
    lineage = req.get("lineage") if isinstance(req.get("lineage"), dict) else {}
    raw = [req.get("parentThreadId"), lineage.get("launchedByThreadId"), req.get("delegatedFromThreadId"),
           *(lineage.get("ancestors") or ()), lineage.get("rootThreadId")]
    own = req.get("threadId")
    return list(dict.fromkeys(tid for tid in raw if isinstance(tid, str) and tid and tid != own))


def _origin(req: dict[str, Any]) -> Optional[dict[str, Any]]:
    """위임 · 실행된 스레드의 뿌리 Task - `{"root", "task", "origins", "unverified"}`, 읽을 수 없거나 잘린 혈통이면 `{"refusal": …}`, Nabla 의 Task 에서 나오지
    않았으면 None. 먼저 그 스레드 자신의 혈통(앞서 이 문이 적었다), 다음으로 요청이 실은 조상(`_ancestors` - 직계 부모 · `launchedByThreadId` ·
    `delegatedFromThreadId` · `lineage.ancestors` · `lineage.rootThreadId`)의 기록과 혈통을 모두 본다. 깨진 기록 · 깨진 혈통 · `lineage.truncated`(또는 뿌리 없는
    `lineage`)는 없는 것으로 읽지 않고 닫는다."""
    broken = {"refusal": {"code": engine_threads.CALLER_CLOSED, "message": BROKEN_LINEAGE}}
    origins: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def add(root_id: str, task_id: str) -> None:
        pair = (root_id, task_id)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            origins.append({"root": root_id, "task": task_id})

    found, own = engine_threads.read_lineage(req["threadId"])
    if found == "broken":
        return broken
    if found == "ok":
        add(own["root_thread_id"], own["task_id"])
    for ancestor in _ancestors(req):
        found, record = engine_threads.admission_record(ancestor)
        if found == "broken" or (found == "ok" and record is None):
            return broken
        if found == "ok":
            if record["caller"]["kind"] == "task":
                add(record["thread_id"], record["caller"]["key"])
            continue
        found, line = engine_threads.read_lineage(ancestor)
        if found == "broken":
            return broken
        if found == "ok":
            add(line["root_thread_id"], line["task_id"])
    lineage = req.get("lineage")
    unverified = isinstance(lineage, dict) and (lineage["truncated"] or lineage["rootThreadId"] is None)
    if origins:
        return {"root": origins[0]["root"], "task": origins[0]["task"], "origins": origins, "unverified": unverified}
    return broken if unverified else None


#: 사람이 Chat 에서 만든 스레드의 도장 - 이 짝의 스레드(하위 에이전트 · 위임/실행 표지 없음)는 부모가 Task 스레드여도 그 사람의 것이다(사람이 Task 스레드를 가른 것)
PERSON_THREADS = frozenset({("user", "web"), ("user", "mobile")})


def _task_lineage(req: dict[str, Any], seen: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """Nabla 의 기록에 없는 스레드가 Nabla 의 Task 스레드에서 나왔으면 - 몇 대를 내려가도, `t3_thread_launch` · `create_threads` · `delegate_task` · 에이전트
    분기를 가리지 않고(`_origin` - 혈통과 계약 4.3 `lineage`) - 그 일을 낸 Task 의 위임한 일로 보고 그 Task 의 허락을 잰다. 서지 않으면 `{"refusal": …}`, 아니면
    None(판정표 그대로). 연결 철회 · Task 의 Stop · 끝 뒤에 위임한 일이 계속 모델을 부르지 않게. 처음 본 자식은 혈통을 적어 그 아래 스레드가 같은 뿌리로 잰다 -
    적지 못하면 닫는다. 뿌리의 기록이 지금 읽히지 않거나 `lineage.truncated`(조상 상한 초과 · 읽기 실패 · 순환 · 연결 환경 위임 · 기록 전 에이전트 스레드)여도 닫는다.

    `subagent` 낱말에 기대지 않는다: 엔진은 그것을 하위 에이전트(`relationshipToParent: subagent`)와 연결된 환경이 맡긴 일(`delegatedFrom`)에만 싣고
    (포크의 `isDelegatedAppThread`), 에이전트가 MCP 로 가른 스레드(`thread.fork`) · 띄운 스레드(`t3_thread_launch` · `create_threads`)는 거짓으로 싣는다.
    사람이 Chat 에서 만든 스레드(`PERSON_THREADS` 의 도장이고 하위 에이전트 · `delegatedFromThreadId` · `launchedByThreadId` 표지가 없다 - 사람이 Task 스레드를
    가른 것)만 그 사람의 것이라 보지 않는다. 옛 엔진이 `lineage` 를 생략하면 기존 직계 `parentThreadId` + 디스크 혈통 규칙을 그대로 따른다."""
    lineage = req.get("lineage")
    delegated_marker = bool(req["subagent"] or req.get("delegatedFromThreadId")
                            or (isinstance(lineage, dict) and lineage.get("launchedByThreadId")))
    if not delegated_marker and (req["threadCreatedBy"], req["threadCreationSource"]) in PERSON_THREADS:
        return None
    origin = _origin(req)
    if origin is None or "refusal" in origin:
        return origin
    closed = {"refusal": {"code": engine_threads.CALLER_CLOSED, "message": BROKEN_LINEAGE}}
    for item in origin["origins"]:
        found, root = engine_threads.admission_record(item["root"])
        if found != "ok" or root is None or root["caller"]["kind"] != "task":
            return closed
    parent_ref = (req.get("parentThreadId")
                  or (lineage.get("launchedByThreadId") if isinstance(lineage, dict) else None)
                  or req.get("delegatedFromThreadId"))
    if engine_threads.write_lineage(req["threadId"], root_thread_id=origin["root"], task_id=origin["task"],
                                    parent_thread_id=parent_ref) is None:
        return closed
    if seen is not None:
        seen["caller"] = "task"
    # 위임한 일도 그 Task 의 승인 카드가 보인 런타임 모드(및 plan 대화 모드) 안에서만 돈다(하위 에이전트는 제 모델 · provider 로 돈다, `task_threads.delegated_outside`)
    for item in origin["origins"]:
        why = engine_threads.grant({"caller": {"kind": "task", "key": item["task"]}}, seen=seen, turn=req, delegated=True)
        if why is not None:
            return {"refusal": why}
    if origin.get("unverified"):
        return closed
    return None


def nabla_thread(req: dict[str, Any], seen: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """Nabla 가 만든 스레드의 판정(이 모듈 머리글의 3, 위의 표) - None 이면 Nabla 의 스레드가 아니거나(TUI 스레드의 MCP 처럼) 판정표 그대로 갈 차례다.
    `{"refusal": {code, message}}` 는 거절, `{"person": bool}` 은 지나간 것이다(참이면 위임 스위치를 보지 않는다). `seen` 에 감사 줄의 호출자를 적는다.
    Nabla 의 기록에 없는 스레드도 Task 스레드의 하위 에이전트 스레드면 그 Task 의 허락을 먼저 잰다(`_task_lineage`)."""
    if req["threadId"] is None:
        return None
    found, record = engine_threads.admission_record(req["threadId"])
    if found == "absent":
        return _task_lineage(req, seen)
    if found != "ok" or record is None:
        return {"refusal": {"code": engine_threads.CALLER_CLOSED, "message": BROKEN_MESSAGE}}
    kind = record["caller"]["kind"]
    if seen is not None:
        seen["caller"] = kind
    pair = (req["messageCreatedBy"], req["messageCreationSource"])
    person = not req["subagent"]
    step = engine_threads.step_of(record, req["messageId"])

    def granted(at: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        # 호출자의 허락으로 지나는 차례는 그 Task 의 승인 카드가 보인 자리(담당 · instance · 모델 · 런타임 모드) 안에서만 돈다(`turn` - R2 의 되막이)
        why = engine_threads.grant(record, at, seen=seen, turn=req)
        return {"refusal": why} if why is not None else {"person": person}

    if step is not None:
        # Nabla 가 보낸 걸음 - 그 메시지 id 는 Nabla 가 지은 무작위 UUID 다. 그래도 도장이 MCP · 모르는 짝이면 앞뒤가 맞지 않으므로 닫는다(넓히는 쪽으로 믿지 않는다)
        if pair not in ENGINE_MESSAGES:
            return {"refusal": {"code": UNKNOWN_SENDER, "message": UNKNOWN_MESSAGE}}
        return granted(step)
    if seen is not None and kind == "task":
        seen.update(engine_threads.task_of(record))
    if pair == ANSWER_MESSAGE and kind == "task":
        # 엔진은 질문의 답을 누가 했든 이 짝으로 싣는다(다른 에이전트의 MCP 답도) - Task 스레드면 호출자 허락이 서야 한다(사람의 답은 도는 Task 에만 간다)
        return granted()
    if pair in PERSON_MESSAGES:
        return {"person": person}
    if pair in CONTINUATIONS or (pair == (None, None) and req["phase"] in NO_MESSAGE_PHASES):
        return granted()
    if pair[1] == "mcp":
        if kind == "task":
            return {"refusal": {"code": NABLA_RESERVED, "message": RESERVED_MESSAGE}}
        return None
    return {"refusal": {"code": UNKNOWN_SENDER, "message": UNKNOWN_MESSAGE}}


def relay_metered(item: Any, req: dict[str, Any]) -> bool:
    """이 턴이 Nabla 의 모델 중계로 종량 값을 치르는가 - 설계 어시스턴트의 줄이 Codex 기반이고(그 Codex 홈의 모델 공급자가 Nabla 의 중계다, D673) 턴이 그
    드라이버다. 판정에는 쓰지 않는다 - 감사 줄의 과금 분류만 정한다."""
    profile = getattr(item, "assistant", None)
    return profile is not None and getattr(profile, "base_driver", None) == "codex" and req["driver"] == "codex"


def nabla_harness(req: dict[str, Any]) -> bool:
    """이 턴이 Nabla 가 띄우는 하네스의 것인가(D880) - 기본 에이전트(`hub-*`)이거나 그 하네스로 지은 특화 에이전트(`nabla-*`)다. 사람이 엔진에 스스로 더한 ACP
    에이전트는 아니다."""
    from backend import chat_engines, harness_acp

    return req["driver"] == harness_acp.DRIVER and req["instanceId"].startswith((chat_engines.HUB_PREFIX, chat_engine.NABLA_INSTANCE_PREFIX))


def key_owners_turn(req: dict[str, Any]) -> bool:
    """사람의 키로 도는 하네스(D880)의 차례를 그 키의 주인이 시작했는가. `persons_turn` 에서 사람의 도장을 달고도 저절로 오는 것을 뺀다: 예약 작업 · webhook 의
    배달과, Routine · Task 가 연 스레드의 걸음 · 답 · 이어가기다. 그 두 스레드에서는 사람이 Chat 에 쓴 말과 메시지 없는 입구만 사람의 것이다(읽히지 않는 기록은
    `nabla_thread` 가 먼저 거절한다). 조직 메시지는 도장도 id 도 사람의 것과 같아 여기서 가르지 못하고, 보내는 쪽이 거절한다(`people_org_messages`)."""
    if (req["messageId"] or "").startswith(SCHEDULED_MESSAGE):
        return False
    _, record = engine_threads.admission_record(req["threadId"])
    if record is None or record["caller"]["kind"] == "tui":
        return persons_turn(req)
    message = (req["messageCreatedBy"], req["messageCreationSource"])
    return not req["subagent"] and (message in PERSON_THREADS or (message == (None, None) and req["phase"] in NO_MESSAGE_PHASES))


def key_metered(req: dict[str, Any]) -> bool:
    """이 턴이 사람의 API 키로 값을 치르는 하네스의 것인가(D880) - 감사 줄의 과금 분류를 정한다. 어느 하네스인지 모르면 종량이다(특화 에이전트의 instance 는 이름만으로
    모른다 - 지금 그런 에이전트를 지을 수 있는 하네스는 모두 키로 돈다)."""
    from backend import chat_engines

    if not nabla_harness(req):
        return False
    harness = chat_engines.harness_of(req["instanceId"])
    return harness is None or harness.key is not None


def decide(req: dict[str, Any], *, door_open: bool = True, seen: Optional[dict[str, Any]] = None,
           conn_id: Optional[str] = None) -> dict[str, Any]:
    """D649 의 판정 - `{decision, ticket, billingClass, reason}`(계약 4.3). 순서는 이 모듈 머리글의 1 ~ 4 다. `seen` 을 주면 Nabla 의 스레드일 때 감사 줄의
    호출자(`caller` · `taskId` · `taskConnection`)를 적는다 - 답에는 싣지 않는다(엔진은 계약의 꼴만 읽는다). `conn_id` 는 부른 엔진 연결이다(4)."""
    billing = SUBSCRIPTION if req["transport"] == ADMITTED_TRANSPORT else LOCAL if req["transport"] == LOCAL_TRANSPORT else METERED

    def refuse(code: str, message: str, hint: Optional[str] = None) -> dict[str, Any]:
        return {"decision": "refuse", "ticket": None, "billingClass": billing,
                "reason": {"code": code, "message": message, **({"hint": hint} if hint else {})}}

    if not door_open:
        return refuse("door_unavailable", "Nabla's cost door for the chat engine is not installed, so this turn was not started.")
    if req["transport"] == "api":
        # D320 그대로 - 종량 호출은 상한과 승인이 묶을 때만 시작된다. 그 묶음(`spend_gate.bounded`)은 Nabla 자기 어댑터의 요청 훅만 묶고 엔진의 HTTP 호출은 묶지
        # 못하므로 엔진의 `api` 전송은 늘 상한 밖이다(엔진은 API 글 생성기와 음성 전사를 끈다 - D649 2)
        return refuse("metered_api_unbounded", "Nabla cannot cap what this API call would spend, so it was not started.",
                      "The chat engine runs models through installed CLIs. Turn off API text generation in the engine.")
    if req["transport"] == LOCAL_TRANSPORT:
        # D706 - 루프백 모델 서버의 HTTP 는 검사를 지날 때만 다음 줄(스레드 · 특화 에이전트 판정)로 간다
        refusal = _local_refusal(req)
        if refusal is not None:
            return refuse(*refusal)
    elif req["transport"] != ADMITTED_TRANSPORT:
        # 허용 목록 - `cli` 가 아닌 전송은 표에 있든 없든 닫힌 쪽이다. 과금을 모르는 전송은 종량으로 매긴다(모름 = 종량)
        return refuse(TRANSPORT_NOT_ADMITTED, "Nabla only starts chat engine turns that run through an installed CLI, so this turn was not started.")
    nabla = nabla_thread(req, seen)
    if nabla is not None and nabla.get("refusal") is not None:
        return refuse(nabla["refusal"]["code"], nabla["refusal"]["message"])
    nabla_person = bool(nabla and nabla.get("person"))
    agent_id = req["agentId"]
    if agent_id is None:
        if req["instanceId"].startswith("nabla-"):
            return refuse("unknown_agent", "A specialized agent's chat instance must name its agent.")
        if nabla_harness(req) and not key_owners_turn(req):
            from backend import chat_engines

            return refuse("not_delegatable", f"Only a person can start {chat_engines.persons_only(req['instanceId'], req['driver'])}.", OWNERS_ONLY)
        return {"decision": "allow", "ticket": _ticket(), "billingClass": billing, "reason": None}
    item = chat_engine.find(agent_id, conn_id=conn_id)
    if item is None:
        return refuse("unknown_agent", "Nabla has no specialized agent with this id.")
    if req["instanceId"] != item.summary["instanceId"] or (item.summary["baseDriver"] and req["driver"] != item.summary["baseDriver"]):
        return refuse("unknown_agent", "This chat instance does not belong to that specialized agent.")
    if seen is not None and relay_metered(item, req):
        seen["meteredBy"] = RELAY_METER                         # 감사 줄의 과금 분류만 - 아래 판정은 그대로다
    if item.refusal is not None:
        return refuse(item.refusal["code"], item.refusal["message"])
    if nabla_harness(req):
        if not key_owners_turn(req):
            return refuse("not_delegatable", f"Only a person can start {item.summary['name']}.", OWNERS_ONLY)
    elif not item.summary["delegatable"] and not (nabla_person or persons_turn(req)):
        return refuse("not_delegatable", f"Only a person can start {item.summary['name']}.",
                      "Turn on Allow delegation for this agent in Agent Hub to let other agents use it.")
    mode, said = req["runtimeMode"], True
    if mode is None and req["phase"] in TURN_PHASES:
        # 모드를 싣지 않은 턴 입구는 엔진이 쓸 수 있는 가장 넓은 모드로 잰다(D657) - null 이 상한 검사를 건너뛰는 길이 되지 않게. 글 생성은 도구를 돌리지 않아
        # 스레드 없는 판의 null 이 계약이다(4.3)
        mode, said = chat_engine.UNSAID_MODE, False
    refusal = chat_engine._mode_refusal(item, mode, said=said)
    if refusal is None and req["phase"] in TURN_PHASES:
        refusal = chat_engine._model_refusal(item, req["model"])
    if refusal is not None:
        return refuse(refusal["code"], refusal["message"])
    return {"decision": "allow", "ticket": _ticket(), "billingClass": billing, "reason": None}


def admit(conn: dict[str, Any], body: Any, *, door_open: bool = True) -> dict[str, Any]:
    """계약 4.3 의 문 - 요청을 검사하고(틀리면 `EngineError` 400) 판정하고 감사 원장에 한 줄을 남긴다."""
    req = admission_request(body)
    seen: dict[str, Any] = {}
    decision = decide(req, door_open=door_open, seen=seen, conn_id=str(conn.get("id") or "") or None)
    from backend import audit

    reason = decision.get("reason") or {}
    # Codex 위의 Del 은 Nabla 의 모델 중계로 OpenRouter 값을 치른다 - 감사 줄은 그 턴을 구독 턴이라 부르지 않는다(답의 `billingClass` 는 계약 그대로다)
    if req["transport"] == ADMITTED_TRANSPORT and key_metered(req):
        seen["meteredBy"] = KEY_METER
    billing = METERED if seen.get("meteredBy") else decision["billingClass"]
    detail = {"threadId": req["threadId"], "runId": req["runId"], "attemptId": req["attemptId"], "instanceId": req["instanceId"],
              "agentId": req["agentId"], "phase": req["phase"], "transport": req["transport"], "billingClass": billing,
              **({"meteredBy": seen["meteredBy"]} if billing != decision["billingClass"] else {}),
              **({"interactionMode": req["interactionMode"]} if req.get("interactionMode") is not None else {}),
              **({"effort": req["effort"]} if req.get("effort") is not None else {}),
              "decision": decision["decision"], "ticket": decision["ticket"], "code": reason.get("code"),
              "messageId": _message_label(req["messageId"]),
              # Nabla 가 만든 스레드의 호출자(D651 3단계) - 종류와 Task id · 그 연결 id 만 싣는다(열쇠 · 연결 문서는 싣지 않는다)
              "caller": seen.get("caller"), **({"taskId": seen.get("taskId"), "taskConnection": seen.get("taskConnection")}
                                               if seen.get("caller") == "task" else {})}
    summary = (f"Engine {req['phase']} {'admitted' if decision['decision'] == 'allow' else 'refused'}"
               + (f" for {req['agentId']}" if req["agentId"] else "") + (f" ({reason['code']})" if reason.get("code") else ""))
    audit.record(chat_engine.ENGINE_ADMISSION, summary, connection=str(conn.get("id") or ""), agent=req["agentId"],
                 decision=decision["decision"], detail=detail, task_id=seen.get("taskId"))
    return decision
