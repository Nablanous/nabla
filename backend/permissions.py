"""실행 권한(D80) 파생 규칙 한 곳 — 요청·CLI 인자·run 기록·노드 기록에서 권한을 읽는다.

감사 S-8(2026-09-25): 같은 규칙이 다섯 벌이었다 — `main._req_permission`(요청), `cli._args_permission`(CLI 인자),
`main.resume_run`·`cli._cmd_resume`(run 기록 — "한 글자도 다르면 안 된다" 주석으로만 묶인 두 벌), `node_chat`(노드 대화).
노드 대화의 것만 달랐다. `spec.permission or run.permission or "edits"` 라서

- 상속 노드(`harness_mode: inherit`)를 `full` 로 올렸다 — 러너는 D111 대로 명시가 없으면 `edits` 로 돌리는데, 노드
  대화는 그 규칙을 몰랐다. 개인 MCP·훅이 승인 없이 도는 조합이다.
- `permission` 키가 없는 옛 계획 모드 run 의 `plan_mode` 를 무시했다(불변식 5 — 키 부재와 false 는 뜻이 다르다).

노드 권한도 여기 한 벌이다(2026-09-27) — 예전엔 러너 `TeamRunner._node_permission` 이 자기 규칙을 들고 `for_node_chat` 이 같은
규칙을 다시 계산했다(두 벌이면 갈라진다). 지금은 러너가 `native` 를, 러너의 산출물 안내와 노드 대화가 `granted` 를 부른다.
⚠️ 러너는 노드에 준 권한을 레코드(`node_executions[]`)에 **남기지 않는다**(2차 감사 V2-S-6 — 실제 레코드 184건 중
0건) — 그래서 한때 있던 "레코드 우선" 갈래는 한 번도 안 도는 코드였고 테스트만 러너가 안 만드는 모양의 레코드를 지어냈다.
그 갈래를 지웠다. 러너가 레코드에 권한을 싣게 되면(엔진) 그때 `.get` 폴백과 함께 다시 읽는다.
→ D404(2026-10-19)가 그것을 한다: 러너가 `node_executions[].permission`·`native_permission`·`network` 를 싣는다. 옛 run 은 키가 없고 그 키들을
   읽는 쪽은 `.get` 폴백으로 "모름" 이다. 이 모듈의 파생은 레코드를 읽지 않고 그대로 다시 계산한다(결과가 같다).

조사 모드(D400, 2026-10-19) — 네 번째 단 `research`. 읽기 전용(파일·명령으로 상태를 바꾸지 않는다)이라는 점은 `plan` 과 같고, **무엇을 시키느냐**가
다르다: plan 은 "계획만 세워라", research 는 "조사해서 결과를 내라" 다. 계획 모드 꼬리가 조사 노드를 계획서 작성자로 만든 사고(run 29c072f5c632 — 검증자의
`pass` 가 계획서에 대한 판정이었다)가 이 단을 낳았다.

- **어댑터가 아는 단은 여전히 셋이다**(`adapters.base.PERMISSIONS`) — research 는 어댑터에 `plan` 으로 내려간다(`adapter_level`, `native` 의 반환).
  어댑터가 모르는 값을 받아 넓어지는 길(kimi 의 도구 목록·agy 의 `--mode`·번들 MCP·기억 접근이 `plan` 일 때만 좁힌다)을 처음부터 없앤다. 조사 모드를 아는 어댑터
  (claude)는 러너가 호출용 노드 사본에 싣는 표지(`_research`)로 plan 의 '계획 편향'을 피한다 — 표지를 못 읽으면 plan 그대로다(좁은 쪽으로 틀린다).
- **넓이 순서는 이 한 곳에 적는다**: plan < research < edits < full (`_BREADTH`). research 가 plan 보다 넓은 까닭은 plan 이 "아무것도 하지 말고 계획만" 이라면
  research 는 읽고 조사하고 (노드가 허락하면) 웹도 읽기 때문이다 — 같은 파일 권한이라도 할 수 있는 일이 더 많다. plan run 의 천장(D119)과 에이전트의 권한 상한(D195)이
  `within` 으로 이 순서를 쓴다: plan 상한의 에이전트는 research 를 못 받고 plan 으로 돈다.
- **research run 은 천장이다(D119 와 같은 모양, 한 칸 위)** — 노드가 edits·full 을 명시해도(또는 상속 노드의 기본 edits 도) 그 노드는 research 다. plan 을 명시한
  노드는 더 좁으니 plan 이다. 반대로 plan run 은 여전히 plan 천장이라 research 를 명시한 노드도 plan 이다. edits·full run 안의 research 노드는 그 노드만 읽기 전용 조사다.
- **research 는 다노드에서도 네이티브로 걸린다** — plan 의 D28 예외(다노드 plan 에서 명시 없는 격리 노드는 어댑터 기본 `full` 로 돌고 `[계획 모드]` 꼬리만 막는다)를
  물려받지 않는다. 그 예외가 run 29c072f5c632 에서 Codex 에 샌드박스 없는 웹·셸을 줬다. plan 의 동작은 이 PR 에서 바꾸지 않는다(시험이 잠근다).

네트워크(D402) — 노드의 `network`(참·거짓)는 파일 권한과 **직교**한다. 값의 우선순위는 노드 > run 을 시작하는 쪽의 선택(`--network`/`--no-network`, 요청의 `network`) > 구조 정책(`policy.network`)
> (조사 모드면 차단, 아니면 정해지지 않음)이다. 조사 모드의 기본 차단은 **조사 run 의 모든 노드**와 research 를 명시한 노드에 걸린다 — plan 으로 좁혀진 노드(plan 을 명시했거나 plan 상한 에이전트)도
> 조사 run 안에서는 더 열려 있으면 안 된다(D406).
벤더가 걸 수 없는 것은 걸었다고 하지 않는다 — `NetworkDecision.enforcement` 와 안내(`note`)가 run 기록과 CLI 에 남는다. 어댑터가 `enforced` 라고 말해도 상속 모드(사용자의 설정·MCP 가 같이 돈다)와
노드가 고른 MCP 서버(네트워크를 부를 수 있다)는 그 스위치 밖이라 한 단계 낮춰 적는다(D406).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, NETWORK_KEY, PERMISSIONS, RESEARCH_KEY, normalize_permission)
from backend.executor.adapters.isolation import INHERIT, harness_mode_of

#: 조사 모드(D400) — 읽기 전용이면서 결과를 내라고 시킨다. 어댑터가 아는 단(`PERMISSIONS`)이 아니라 러너 위의 단이다
RESEARCH = "research"
#: 허락 단 전부 — 요청·run 기록·노드·정책이 말할 수 있는 값. 어댑터로 가는 값은 `adapter_level` 을 거친 `PERMISSIONS` 쪽이다
LEVELS = (*PERMISSIONS, RESEARCH)
#: 읽기 전용 단 — 파일·명령으로 상태를 바꾸지 못한다(plan 은 계획만, research 는 조사 결과까지)
READ_ONLY = ("plan", RESEARCH)

#: 노드가 받은 네트워크 요청의 출처 — 값이 어디서 왔는가
NETWORK_SOURCES = ("node", "run", "policy", "default")


class UnknownPermission(ValueError):
    """모르는 권한 값 — 호출부가 400(API)·argparse 오류(CLI)로 옮긴다. 조용히 `full` 로 떨어지면 그게 바로 사고다."""


def normalize(value: Any) -> str:
    """러너가 run 권한으로 받는 값 — 모르는 값은 기본값(`full`)이다. 호출부 검증(CLI/API)이 1차이고 이건 최후 방어선이다
    (`adapters.base.normalize_permission` 은 어댑터 단 셋만 아는 같은 역할이다)."""
    return value if value in LEVELS else DEFAULT_PERMISSION


def adapter_level(permission: Any) -> str:
    """허락 단 → 어댑터에 넘길 단(`PERMISSIONS`). research 는 plan 이다(모듈 설명) — 어댑터는 조사 모드를 모른다."""
    return "plan" if permission == RESEARCH else normalize_permission(permission)


def is_read_only(permission: Any) -> bool:
    return permission in READ_ONLY


def from_request(permission: Optional[str], plan: bool = False, *, default: Optional[str] = None) -> str:
    """요청·CLI 인자 → 권한. `permission` 이 정본이고 없으면 옛 `plan` 불린에서 유도한다(웹 프런트가 아직 plan 을 보낸다).

    둘 다 없을 때의 기본은 구조 정책의 `policy.permission`(`default` — 부르는 쪽이 `of_policy` 로 읽는다)이고, 그것도 없으면 full 이다(D401).
    `plan` 불린이 참이면 정책의 기본보다 이긴다 — 호출자가 명시한 쪽이다."""
    if permission is None:
        if plan:
            return "plan"
        return default if default in LEVELS else "full"
    if permission not in LEVELS:
        raise UnknownPermission(f"permission must be one of {'|'.join(LEVELS)}: {permission!r}")
    return permission


def of_policy(structure: Any) -> Optional[str]:
    """구조의 `policy.permission`(D401) — 호출자가 권한을 안 골랐을 때의 기본. 없거나 모르는 값이면 None."""
    policy = structure.get("policy") if isinstance(structure, dict) else None
    value = policy.get("permission") if isinstance(policy, dict) else None
    return str(value) if value in LEVELS else None


def of_run(run: dict[str, Any]) -> str:
    """run 기록 → 그 run 의 권한. `permission` 이 정본이고, 그 키가 없던 시절 run 은 `plan_mode` 폴백이다.

    재개(웹·CLI)가 이것을 쓴다 — 안 실으면 계획만 세우라고 시킨 run 을 재개하는 순간 파일을 실제로 고친다. 조사 모드 run 도 같다:
    `permission` 에 `research` 가 적혀 있으므로 재개해도 조사 모드다(옛 소비처가 읽는 `plan_mode` 는 research 에서 거짓이다 — 옛 판으로 재개하는 일은 지원하지 않는다).
    """
    p = run.get("permission")
    if p in LEVELS:
        return str(p)
    return "plan" if run.get("plan_mode") else "full"


# 권한의 넓이 — 상한(D119 · D195 · D400)과 견줄 때만 쓴다. 여기가 순서의 유일한 정의다
_BREADTH = {"plan": 0, RESEARCH: 1, "edits": 2, "full": 3}


def breadth(permission: Any) -> Optional[int]:
    """권한의 넓이(작을수록 좁다). 모르는 값이면 None."""
    return _BREADTH.get(str(permission)) if permission in _BREADTH else None


def within(permission: str, ceiling: Optional[str]) -> str:
    """권한을 상한 안으로 — Builder Studio 에이전트의 권한 상한(D195, `harness.permission` — 「이 에이전트로 도는 노드는 이보다
    넓게 돌지 않는다」). 상한이 없으면 그대로, 상한보다 넓으면 상한이다. 모르는 권한 값은 상한으로 친다(넓히는 쪽으로 틀리지 않는다).
    run 의 천장(plan run · research run)도 같은 함수다."""
    if ceiling not in _BREADTH:
        return permission
    if permission not in _BREADTH or _BREADTH[permission] > _BREADTH[str(ceiling)]:
        return str(ceiling)
    return permission


def granted(spec: dict[str, Any], run_permission: str, *, ceiling: Optional[str] = None) -> str:
    """노드가 **허락받은** 권한 — 순서가 곧 규칙이다.

    1. **plan run 은 천장이다**(D119, D116 열린 정책 a 를 닫는다). run 이 `plan` 이면 노드가 `edits`·`full`·`research` 를 명시해도 그 노드는 plan 이다.
       예전엔 D108(노드가 run 을 이긴다)이 여기서도 이겨서, 그런 노드가 `[계획 모드]` 꼬리와 산출물 폴더 안내("여기 써라")를 한 프롬프트에 같이 받고
       어댑터에는 쓰기 권한이 갔다 — 계획만 세우라고 시킨 run 이 파일을 고쳤다.
    2. 노드가 명시하면 그것이 run 값을 이긴다(D108) — `edits`·`full` run 에서 그렇고, research run 에서는 research 이하만이다(3).
    3. **research run 도 천장이다**(D400) — 위 2 가 낸 값이 research 보다 넓으면(노드의 edits·full, 상속 노드의 기본 edits) research 다. plan 을 명시한 노드는
       더 좁으니 plan 이다.
    4. 상속 노드(D111)의 기본은 `edits` — `full` 은 개인 MCP·훅이 승인 없이 도는 조합이라 노드가 명시할 때만이다.
    5. 그 밖은 run 값.
    6. 그 노드를 돌 에이전트의 권한 상한(D195, `ceiling` — 부르는 쪽이 `roster.permission_ceiling` 으로 읽는다)보다 넓지 않다.
       위가 낸 값에 마지막으로 얹는다(`within`) — 자리(노드)가 `full` 을 명시해도 `plan` 상한의 에이전트는 plan 이다.

    러너의 산출물 안내(`_task_context` — 읽기 전용이면 쓰기 안내·스테이징을 뺀다)와 노드 대화(`for_node_chat`)가 이것을 본다.
    어댑터에 실제로 넘기는 플래그는 `native` 다 — 둘이 다른 자리는 다노드 plan run 의 명시 없는 노드 하나다(그리고 research 가 plan 으로 내려간 자리).
    """
    return within(_granted(spec, run_permission), ceiling)


def _granted(spec: dict[str, Any], run_permission: str) -> str:
    """`granted` 의 1 ~ 5 — 상한(6)을 얹기 전의 값."""
    run_permission = normalize(run_permission)
    if run_permission == "plan":
        return "plan"
    p = spec.get("permission")
    if p in LEVELS:
        chosen = str(p)
    elif harness_mode_of(spec) == INHERIT:
        chosen = "edits"
    else:
        chosen = run_permission
    return within(chosen, RESEARCH) if run_permission == RESEARCH else chosen


def native(spec: dict[str, Any], run_permission: str, *, single_model: bool, ceiling: Optional[str] = None) -> str:
    """어댑터에 넘길 플래그 — `granted` 를 어댑터 단으로 내린 것이고, 다른 자리는 **다노드 plan run 의 명시 없는 노드** 하나다.

    D28·D80: plan 은 단일 모델일 때만 네이티브(claude `--permission-mode plan`·codex `--sandbox read-only` …)로 걸고, 다노드
    그래프는 `[계획 모드]` 꼬리로 통일한다 — 명시 없는 격리 노드는 기본값(`full`), 상속 노드는 `edits`(그보다 넓히지 않는다).
    권한을 **명시한** 노드는 plan run 에서 네이티브 plan 을 받는다(D119) — 쓰기·실행을 달라고 한 노드는 역할 지시도
    "구현하라·테스트를 돌려라" 인 경우가 많아 꼬리 하나로는 못 막는다. 명시한 값보다 넓어지는 일은 없다.
    에이전트의 권한 상한(D195)은 이 갈래 **뒤에** 얹는다 — 꼬리로 통일하는 갈래가 낸 넓은 플래그도 상한을 넘지 않는다.

    **조사 모드는 이 예외를 받지 않는다**(D400) — research 는 단일이든 다노드든 읽기 전용으로 걸리고, 어댑터에는 `plan` 으로 내려간다(`adapter_level`).
    plan run 의 예외는 그대로다: 거기서 research 를 명시한 노드는 천장에 걸려 plan 이 되고 '명시한 노드' 로 취급된다(네이티브 plan).
    """
    p = _granted(spec, run_permission)
    if p == "plan" and not single_model and spec.get("permission") not in LEVELS:
        p = "edits" if harness_mode_of(spec) == INHERIT else DEFAULT_PERMISSION
    return adapter_level(within(p, ceiling))


def for_node_chat(spec: dict[str, Any], run: dict[str, Any], *, ceiling: Optional[str] = None) -> str:
    """노드 대화 한 턴의 권한 — 러너와 같은 규칙(`granted`)이다. 대화 한 턴은 단일 호출이라 plan 은 네이티브로 건다 — 그래서 허락받은
    권한이 곧 어댑터 플래그이고(research 는 plan 으로 내려간다), 러너보다 넓지 않다. plan run 이면 노드가 무엇을 명시했든 plan 이다(D119).
    에이전트의 권한 상한(D195)도 러너와 같이 얹는다.
    """
    return adapter_level(granted(spec, of_run(run), ceiling=ceiling))


# ── 네트워크(D402 · D403) ─────────────────────────────────────────────

def run_network_of(run: dict[str, Any]) -> Optional[bool]:
    """run 기록의 run 단 네트워크 선택 — 불린이면 그 값, 없거나 불린이 아니면 None(선택하지 않았다). 재개(웹·CLI)와 노드 대화가 이것을 쓴다 —
    안 이으면 `--network` 로 시작한 run 을 재개하는 순간 그 선택이 사라진다."""
    value = run.get("network") if isinstance(run, dict) else None
    return value if isinstance(value, bool) else None


def network_request(spec: dict[str, Any], policy: Optional[dict[str, Any]], granted_permission: str,
                    run_network: Optional[bool] = None, run_permission: Optional[str] = None) -> tuple[Optional[bool], Optional[str]]:
    """노드가 받은 네트워크 요청 — (값, 출처). 값은 True=허용 · False=차단 · None=정해지지 않음(어댑터의 종전 동작).

    우선순위: 노드의 `network` > run 을 시작한 쪽의 선택(`run_network` — 출처 `run`) > 구조 정책의 `policy.network` > **조사 모드의 기본은 차단**(출처 `default`)
    > 정해지지 않음. 호출자의 선택이 팀 파일의 기본을 이기는 것은 권한(`from_request`)과 같은 규칙이다. 조사 모드만 기본이 차단인
    까닭: 벤더마다 읽기 전용의 기본 네트워크가 다르다(kimi·grok 의 plan 은 웹 도구가 들어 있고, codex 의 읽기 전용은 셸 네트워크만 막고 호스팅 웹 도구는 열려 있으며,
    claude 의 plan 은 웹 도구 승인을 물을 사람이 없어 거절된다) — 새 모드에서는 켜 달라고 한
    노드만 열린다. plan·edits·full 의 기본은 종전 그대로(None)라 이 PR 이 기존 run 의 네트워크를 바꾸지 않는다.
    "조사 모드" 는 세 경우다 — 노드가 허락받은 권한이 research 이거나(`granted_permission`), **run 이 조사 모드**(`run_permission`)이거나, 노드가 research 를 **청했다**(`spec["permission"]`).
    뒤의 둘은 plan 으로 좁혀진 노드(plan 을 명시했거나 plan 상한 에이전트가 도는 노드, 청한 research 가 상한에 눌린 노드)를 포함한다: 조사 모드가 약속한 기본 차단이 더 좁은 노드에서 풀리면
    안 된다(D406 — 예전에는 그 노드가 벤더의 종전 네트워크로 돌았다. kimi·grok 의 plan 도구 목록과 codex 의 호스팅 웹 도구가 열려 있다).
    불린이 아닌 값(문자열 "true" 따위)은 요청이 아니다 — 스키마가 먼저 거르고, 여기서는 조용히 없는 것으로 읽는다(넓히는 쪽으로 틀리지 않는다).
    """
    value = spec.get("network")
    if isinstance(value, bool):
        return value, "node"
    if isinstance(run_network, bool):
        return run_network, "run"
    value = policy.get("network") if isinstance(policy, dict) else None
    if isinstance(value, bool):
        return value, "policy"
    if granted_permission == RESEARCH or run_permission == RESEARCH or spec.get("permission") == RESEARCH:
        return False, "default"
    return None, None


def call_flags(spec: dict[str, Any], run_permission: str, policy: Optional[dict[str, Any]], *,
               ceiling: Optional[str] = None, run_network: Optional[bool] = None) -> dict[str, Any]:
    """호출용 노드 사본에 싣는 비공개 키 — 러너와 노드 대화가 같은 함수를 부른다(두 벌이면 갈라진다).

    `_research`(허락받은 권한이 조사 모드면 True — 어댑터에는 plan 으로 내려오고 이 표지가 붙는다, D400)와 `_network`(요청이 있을 때만 True=허용 · False=차단,
    D402). 둘 다 없으면 빈 dict 라 노드 사본이 종전 그대로다. 저장되는 구조·run 기록의 노드에는 들어가지 않는다."""
    permitted = granted(spec, run_permission, ceiling=ceiling)
    flags: dict[str, Any] = {}
    if permitted == RESEARCH:
        flags[RESEARCH_KEY] = True
    requested, _source = network_request(spec, policy, permitted, run_network, normalize(run_permission))
    if requested is not None:
        flags[NETWORK_KEY] = requested
    return flags


# 모델이 읽는 신뢰 지시(한국어) - 러너의 프롬프트 꼬리(`TeamRunner._query_tails`)와 노드 대화(`node_chat`)가 같은 문장을 쓴다(D406: 대화가 이 문장을 빠뜨려 프롬프트가
# 유일한 제한인 외부 CLI 의 후속 질문에는 읽기 전용도 네트워크 차단도 닿지 않았다)
NETWORK_LINES = {True: "\n\n[네트워크] 웹 검색과 원문 열람(읽기 요청)은 허용된다.",
                 False: "\n\n[네트워크] 이 단계에서는 외부 네트워크에 접근하지 마라."}


def research_tail(network: Optional[bool]) -> str:
    """조사 모드(D400)의 꼬리 - 읽기 전용이지만 계획이 아니라 조사 결과를 낸다. 네트워크 문장은 이 노드가 받은 요청(D402)을 따른다: 허용이면 웹 검색 · 원문 열람을 하라고,
    그 밖(차단 · 요청 없음)은 외부 네트워크에 가지 말고 못 확인한 것을 못 확인했다고 쓰라고 한다."""
    tail = ("\n\n[조사 모드] 지금은 읽기 전용으로 조사해 그 결과를 내는 단계다. 계획이 아니라 조사로 확인한 결과(사실·근거·출처)를 답으로 내라. "
            "작업 폴더의 파일은 읽기만 한다 — 파일 생성·수정·삭제, 패키지 설치, git 변경, 서비스 재시작 같은 상태를 바꾸는 일은 하지 마라.")
    if network is True:
        tail += " 웹 검색과 원문 열람(읽기 요청)은 허용된다 — 출처는 직접 열어 확인하고 URL 과 확인한 날짜를 적어라."
    else:
        tail += " 이 단계에서는 외부 네트워크에 접근하지 마라 — 웹에서 확인해야 하는 내용은 확인하지 못했다고 쓰고 무엇이 필요한지 적어라."
    return tail


PLAN_TAIL = ("\n\n[계획 모드] 지금은 '계획만 세우는' 단계다. 파일·코드를 열어 읽고 조사하는 것은 "
             "허용하지만, 파일 생성·수정·삭제나 명령 실행 등 어떤 변경도 하지 마라. 실제로 "
             "실행하지 말고, 무엇을 어떤 순서로 어떻게 할지 구체적인 단계별 계획만 텍스트로 제시하라.")


def plan_tail(network: Optional[bool]) -> str:
    """plan 노드의 꼬리 - 오케스트레이션 plan 은 네이티브 plan 모드를 안 쓰고 이 지시가 유일한 강제다. 네트워크 요청이 있으면 한 문장이 붙고 없으면 종전 문구 그대로다(D402).
    러너(`TeamRunner._query_tails`)와 노드 대화(`chat_instructions`)가 같은 문장을 쓴다(D406 - 조사 run 안에서 plan 으로 좁혀진 노드의 후속 질문)."""
    if network is True:
        return PLAN_TAIL + " 웹 검색과 원문 열람(읽기 요청)은 허용된다."
    if network is False:
        return PLAN_TAIL + " 네트워크에는 접근하지 마라."
    return PLAN_TAIL


def chat_instructions(granted_permission: str, network: Optional[bool], run_permission: Optional[str] = None) -> str:
    """노드 대화 한 번에 붙이는 신뢰 지시(D406) - **허락받은** 권한이 research 인 노드는 조사 꼬리, 조사 run 안에서 plan 으로 좁혀진 노드는 러너가 그 노드에 준 plan 꼬리,
    그 밖은 네트워크 요청이 있을 때만 그 한 문장이다. 좁혀진 노드(plan 을 명시했거나 상한이 눌렀다)에게 조사 꼬리를 붙이면 "계획이 아니라 조사 결과를 내라" 가 되어 러너가 준 plan 꼬리와
    부딪치고(Codex 검토 2라운드), 아무 읽기 전용 지시도 안 붙이면 프롬프트가 유일한 제한인 어댑터에서 조사 run 의 읽기 전용 약속이 대화에서 사라진다(독립 훑기) - 그래서 그 노드는
    자기 plan 꼬리를 다시 받는다. 요청 없는 plan · edits · full run 의 노드는 빈 문자열이라 대화의 프롬프트가 종전 그대로다.

    노드 대화는 같은 노드를 새 프로세스로 다시 부른다 - 어댑터의 네이티브 제한은 플래그(`call_flags`)로 다시 걸리지만 프롬프트가 유일한 제한인 어댑터(외부 CLI · agy 의
    네트워크)에는 처음 run 의 꼬리가 이 호출로 이어지지 않는다(맥락 모드는 지난 프롬프트의 마지막 1,000자만 싣는다). 그래서 여기서 다시 말한다."""
    if granted_permission == RESEARCH:
        return research_tail(network)
    if granted_permission == "plan" and run_permission == RESEARCH:
        return plan_tail(network)
    return NETWORK_LINES.get(network, "") if isinstance(network, bool) else ""


def needs_headless(granted_permission: str, run_permission: Optional[str]) -> bool:
    """조사 모드의 읽기 전용을 약속해야 하는 노드인가 — 노드가 허락받은 권한이 research 이거나 run 이 조사 모드다(plan 으로 좁혀진 노드 포함).

    터미널(PTY) 세션은 어댑터 플래그(`--tools`·`--sandbox read-only` …)를 못 싣는다 — 사용자 자신의 TUI 설정으로 뜨고 읽기 전용은 프롬프트의 부탁뿐이다.
    plan 은 종전부터 그랬고(바꾸지 않는다) 조사 모드는 약속이 더 크므로 그 노드를 시작 전에 거절한다(러너 `_refuse_terminal_research`, D406)."""
    return granted_permission == RESEARCH or run_permission == RESEARCH


@dataclass(frozen=True)
class NetworkDecision:
    """한 노드 실행의 네트워크 — 요청과 그것을 벤더가 어디까지 걸었는가(run 기록 `node_executions[].network`)."""

    requested: Optional[bool] = None       # 위의 값 — 허용 · 차단 · 정해지지 않음
    source: Optional[str] = None           # node · run · policy · default (requested 가 None 이면 None)
    enforcement: Optional[str] = None      # enforced · partial · prompt-only · n/a (requested 가 None 이면 None)
    note: Optional[str] = None             # 걸지 못한 부분의 짧은 영어 안내 — enforced·n/a 면 None

    @property
    def effective(self) -> Optional[bool]:
        """어댑터가 실제로 건 상태 — 벤더 장치로 걸렸으면(enforced · partial) 요청 그대로, 아니면 모른다(None)."""
        return self.requested if self.enforcement in ("enforced", "partial") else None

    @property
    def degraded(self) -> bool:
        """요청이 있는데 완전히 걸리지 않았다 — 안내(`note`)를 남겨야 하는 경우."""
        return self.note is not None

    def record(self) -> dict[str, Any]:
        return {"requested": self.requested, "source": self.source, "effective": self.effective,
                "enforcement": self.enforcement, "note": self.note}


#: 걸린 수준이 어댑터의 선언보다 낮은 까닭 — 안내 문구가 갈린다. terminal = 플래그를 못 싣는 터미널 세션 · inherit = 사용자의 설정이 같이 돈다 · mcp = 노드가 고른 MCP 서버
NETWORK_REASONS = ("terminal", "inherit", "mcp", "resume")


def network_note(enforcement: Optional[str], requested: Optional[bool], reason: Optional[str] = None) -> Optional[str]:
    """걸지 못한 부분의 안내(사용자 대면 — 영어). 완전히 걸렸거나(enforced) 걸 것이 없으면(n/a) 없다. `reason` 은 선언보다 낮게 적은 까닭(`NETWORK_REASONS`)이다."""
    if requested is None or enforcement in (None, "enforced", "n/a"):
        return None
    verb = "allowed" if requested else "denied"
    if enforcement == "prompt-only":
        if reason == "terminal":
            return f"network is {verb} only in the prompt — a terminal session cannot carry the setting"
        if reason == "mcp":
            return f"network is {verb} only in the prompt — the MCP servers this node uses are not switched off"
        if reason == "resume":
            return f"network is {verb} only in the prompt — the resumed session keeps the tools it started with, and this agent cannot change them"
        return f"network is {verb} only in the prompt — this agent has no switch for it"
    if reason == "inherit":
        if requested:
            return "network is allowed, but your own settings for this agent still apply and can restrict it"
        return "web tools are turned off, but your own settings for this agent (MCP servers, allow rules) can still reach the network"
    if reason == "mcp":
        return "web tools are turned off, but the MCP servers this node uses can still reach the network"
    if requested:
        return ("network is allowed, but whether commands the agent runs can reach it depends on the agent's own sandbox")
    return "web tools are turned off, but commands the agent runs can still reach the network"


def permission_level(level: Optional[str], spec: dict[str, Any], native_level: str = "plan",
                     model_entry: Optional[dict[str, Any]] = None, *, resumed: bool = False) -> tuple[Optional[str], Optional[str]]:
    """어댑터가 말한 **읽기 전용(plan 단)** 수준을 이 노드의 조건으로 낮춰 적는다 — (수준, 까닭). 읽기 전용이 아닌 단(edits · full)은 건드리지 않는다.

    ① 상속 모드(`harness_mode: inherit`)는 사용자의 허용 규칙 · MCP 서버 · 벤더 설정이 Nabla 의 플래그와 같이 돈다 — claude 의 `--tools` 는 내장 도구만 거르고(사용자가 허락해 둔 MCP 도구는 불린다),
    codex 의 읽기 전용 샌드박스는 MCP 서버의 도구를 승인 없이 돌린다(D400 「안 바꾸는 것」) — 그래서 `enforced` 를 `partial` 로 적는다(D406; 네트워크의 `_narrowed` 와 같은 까닭).
    ② 파일을 못 만지는 어댑터(`n/a`)라도 노드가 고른 MCP 서버를 그 어댑터가 호스트하면(openai_compat) 서버의 모든 도구가 읽기 전용 가림 없이 불린다 — 쓰기 도구도 포함이다.
    "해당 없음" 이 아니라 프롬프트의 부탁뿐(`prompt-only`)이다(D406 두 번째 델타 검토). claude 의 격리 모드는 해당 없다 — 노드 MCP 도구는 허용 규칙이 없어 plan·dontAsk 가 거절한다.
    ③ `resumed` - 이 호출이 이 run 밖에서 심은 세션(채팅의 앞 턴 열쇠)을 **실제로 이어서**(재개할 수 없는 세션은 심은 열쇠를 버리고 새 대화를 열어 도구 정책을 건다) 어댑터가
    재개한 세션에는 도구 정책을 못 건다(`resume_keeps_tool_policy` - kimi 상속 모드)면 이번 호출의 읽기 전용은 프롬프트의 부탁뿐이다(`prompt-only`, D406).
    격리 모드의 `enforced` · 이미 `partial`·`prompt-only` 거나 모르면(None) 그대로다."""
    if native_level != "plan":
        return level, None
    if resumed and level in ("enforced", "partial") and isinstance(model_entry, dict) and not _keeps_tool_policy(model_entry, spec):
        return "prompt-only", "resume"
    if level == "enforced" and harness_mode_of(spec) == INHERIT:
        return "partial", "inherit"
    if level == "n/a" and spec.get("mcp") and isinstance(model_entry, dict):
        from backend.executor.adapters import adapter_capabilities

        try:
            consumes = bool((adapter_capabilities(model_entry) or {}).get("consumes_mcp"))
        except Exception:  # noqa: BLE001 — 능력을 못 읽었으면 낙관하지 않는다
            consumes = True
        if consumes:
            return "prompt-only", "mcp"
    return level, None


def permission_note(enforcement: Optional[str], reason: Optional[str] = None) -> Optional[str]:
    """조사 모드(research)의 **읽기 전용**을 어댑터가 어디까지 거는가의 안내(사용자 대면 — 영어, D406). 완전히 걸렸거나(enforced) 파일을 못 만지는 어댑터(n/a)거나 모르면 없다.
    `reason` 은 선언보다 낮게 적은 까닭이다(`permission_level` — `inherit` · `mcp`).

    조사 모드는 읽기 전용을 약속하는 모드라 걸지 못하는 부분을 CLI 줄과 화면 로그에 알린다 — 기록의 `permission_enforcement` 만으로는 run 이 끝난 뒤에야 보인다.
    plan·edits·full 은 종전 그대로 알리지 않는다(이 변경이 기존 run 의 출력을 바꾸지 않는다)."""
    if enforcement == "prompt-only":
        if reason == "mcp":
            return "read-only research is only a request in the prompt — the MCP servers this node uses are not made read-only"
        if reason == "resume":
            return "read-only research is only a request in the prompt — the resumed session keeps the tools it started with, and this agent cannot change them"
        return "read-only research is only a request in the prompt — this agent does not enforce it"
    if enforcement == "partial":
        if reason == "inherit":
            return "read-only research is only partly enforced — your own settings for this agent (MCP servers, allow rules) still apply"
        return "read-only research is only partly enforced by this agent"
    return None


def _keeps_tool_policy(model_entry: dict[str, Any], spec: dict[str, Any]) -> bool:
    """재개한 세션에도 이번 호출의 도구 정책이 닿는가 - 어댑터가 말한다(`Adapter.resume_keeps_tool_policy`). 못 읽으면 닿는다고 본다(그때의 수준은 이미 선언 그대로다)."""
    from backend.executor.adapters import resume_keeps_tool_policy

    try:
        return resume_keeps_tool_policy(model_entry, spec)
    except Exception:  # noqa: BLE001 - 능력을 못 읽은 것을 거짓 경보로 바꾸지 않는다
        return True


def _narrowed(level: str, requested: bool, spec: dict[str, Any], model_entry: dict[str, Any], *,
              resumed: bool = False) -> tuple[str, Optional[str]]:
    """어댑터의 선언 수준을 이 노드의 실제 조건으로 낮춘다 — (수준, 까닭).

    ③ `resumed` - 이 호출이 이 run 밖에서 심은 세션을 **실제로 잇고**(재개할 수 없는 세션은 열쇠를 버리고 새 대화를 연다) 어댑터가 재개한 세션에는 도구 정책을 못 건다면(kimi 상속 모드)
    웹 도구 스위치는 닿지 않는다 - `prompt-only` 다(D406). 아래 두 가지에 앞선다.

    어댑터의 스위치(웹 도구 이름·샌드박스)는 두 가지를 못 막는다. ① **상속 모드** — 사용자의 설정(허용 규칙·MCP 서버·벤더 설정)이 같이 돌아 허용도 차단도 그 위에서만 걸린다
    (격리 모드는 `--strict-mcp-config`·`--ignore-user-config` 로 그것을 뗀다). ② **노드가 고른 MCP 서버** — 차단하려는 상대가 웹 도구 이름이 아니라 서버가 하는 일이다.
    `enforced` 를 `partial` 로, 스위치가 아예 없는 `n/a` 는 MCP 가 있으면 `prompt-only` 로 낮춘다. 이미 `partial`·`prompt-only` 면 그대로다."""
    if resumed and level in ("enforced", "partial") and not _keeps_tool_policy(model_entry, spec):
        return "prompt-only", "resume"
    if level == "enforced" and harness_mode_of(spec) == INHERIT:
        return "partial", "inherit"
    if requested is False and spec.get("mcp") and level in ("enforced", "n/a"):
        from backend.executor.adapters import adapter_capabilities

        if (adapter_capabilities(model_entry) or {}).get("consumes_mcp"):
            return ("partial" if level == "enforced" else "prompt-only"), "mcp"
    return level, None


def network_decision(spec: dict[str, Any], policy: Optional[dict[str, Any]], granted_permission: str,
                     adapter_permission: str, model_entry: Optional[dict[str, Any]], *,
                     prompt_only: bool = False, run_network: Optional[bool] = None,
                     run_permission: Optional[str] = None, resumed: bool = False) -> NetworkDecision:
    """노드 실행 하나의 네트워크 결정 — 요청(`network_request`)에 어댑터의 수준(`adapters.network_enforcement`)을 붙인다.

    `adapter_permission` 은 어댑터에 넘기는 단(`native`)이다. `prompt_only` 는 플래그를 못 싣는 전송로(PTY 터미널)다 — 어댑터가 뭐라 하든 프롬프트 꼬리뿐이다.
    모델 엔트리를 못 구했거나 어댑터를 모르면 수준을 모른다(`prompt-only` 로 둔다 — 걸었다고 하지 않는다). 어댑터가 말한 수준은 이 노드의 조건(`_narrowed` —
    상속 모드 · 노드의 MCP)으로 낮춰 적는다.
    """
    requested, source = network_request(spec, policy, granted_permission, run_network, run_permission)
    if requested is None:
        return NetworkDecision()
    level = "prompt-only"
    reason: Optional[str] = "terminal" if prompt_only else None
    if not prompt_only and isinstance(model_entry, dict):
        from backend.executor.adapters import network_enforcement

        try:
            level = network_enforcement(model_entry, adapter_permission, requested) or "prompt-only"
            level, reason = _narrowed(level, requested, spec, model_entry, resumed=resumed)
        except Exception:  # noqa: BLE001 — 능력을 못 읽었으면 걸었다고 하지 않는다
            level, reason = "prompt-only", None
    return NetworkDecision(requested, source, level, network_note(level, requested, reason))
