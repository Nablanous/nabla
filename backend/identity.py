"""플랫폼 정체성 — 모든 어댑터 호출에 system 레벨로 주입되는 최소 정체성(단일 소스).

사용자 프롬프트(D28 raw verbatim 계약 = prompt_composed)는 절대 건드리지 않는다.
GraphRunner._invoke 가 이 문자열을 adapter.call(system_prompt=...) 로 넘기고, 각 어댑터가
자기 네이티브 system 경로로 얹는다:
  - claude  : --append-system-prompt (CLI 기본 시스템 프롬프트에 덧붙임)
  - openai  : messages 앞에 {"role": "system"}
  - codex   : system 플래그가 없어 stdin 프리앰블 (system 채널 부재)

'최소 정체성' 정책(2026-07-15): 정체를 물으면 Nabla 로 답하되, 그 외 답변의 톤·방식은
바꾸지 않는다. 페르소나가 아니라 소속만 알려주는 얇은 층.

D108(2026-09-03): ∇ 라는 이름 붙은 에이전트(`NABLA_AGENT`)는 없어졌다. 채팅의 화자는
로스터 에이전트이고, 여기 남는 것은 "이 실행이 Nabla 플랫폼 위에서 돈다"는 소속 문장뿐이다.
"""

import time
from typing import Any

from backend.executor.adapters.isolation import INHERIT   # 하네스 모드 상수의 한 자리(D111)

NABLA_IDENTITY = (
    "너는 멀티 에이전트 오케스트레이션 플랫폼 Nabla(∇) 위에서 실행되는 에이전트다. "
    "누구냐/무엇이냐고 물으면 특정 벤더의 기본 어시스턴트가 아니라 Nabla 위의 에이전트로서 답하라. "
    "그 외의 질문에는 정체성을 굳이 꺼내지 말고 평소처럼 자연스럽게 답하면 된다."
)


# 자기 인격을 **하네스에 구워 둔** 런타임. 그런 에이전트에는 위 정체성을 얹지 않는다.
_OWN_PERSONA_RUNTIMES = frozenset({"dsh"})
_FRESH_S = 2.0
_seen: dict[tuple[str, str], tuple[float, Any, bool]] = {}      # (로스터, id) → (읽은 때, 그때의 파일, 자기 인격을 들었는가)


def _own_persona(model_id: str) -> bool:
    """이 id 의 에이전트가 자기 인격을 이미 들었는가. 호출마다 묻는 것이라 일꾼이 수백인 스웜에서는 초당 수백 번이다 — 방금 읽었고 그 에이전트의 파일이 그대로면 다시 읽지 않는다(D851)."""
    from backend import roster, safepath

    folder, now = roster.roster_dir(), time.monotonic()
    path = safepath.child(folder, model_id, ".json")
    try:
        st = path.stat() if path is not None else None
        look = st and (st.st_mtime_ns, st.st_size)
    except OSError:
        look = None
    known = _seen.get((str(folder), model_id))
    if known is not None and now - known[0] < _FRESH_S and known[1] == look:
        return known[2]
    try:
        doc = roster.get_agent(model_id)
    except (KeyError, OSError, ValueError):
        return False
    own = bool(doc) and doc.get("runtime") in _OWN_PERSONA_RUNTIMES
    _seen[str(folder), model_id] = now, look, own
    return own


def identity_for(model: "str | dict | None", *, harness_mode: "str | None" = None) -> str | None:
    """이 모델에 얹을 정체성 문자열. 자기 인격을 이미 든 에이전트에는 None.

    D111(S8): `harness_mode == "inherit"` 인 노드에도 None — 자기 하네스 그대로 도는 데스크탑 비서(hermes 의
    `personal` 프로필 등)를 "Nabla 위의 에이전트" 로 덮으면 요구 7 과 어긋난다. 러너가 해소된 노드의
    `harness_mode` 를 같이 넘긴다.

    ⚠️ **문자열과 `model_ref` 객체를 둘 다 받는다.** 그래프의 `node["model"]` 은 스키마상
    `{"id": …, "submodel": …}` 객체이고, 처음에 문자열만 받게 짰다가 조회가 통째로 빗나가
    이 함수가 **있으나 마나였다**(2026-08-26 실측: 고쳤는데도 Del 이 계속 Nabla 라고 답했다).
    호출부에서 꺼내게 하지 않고 여기서 받는 이유는, 꺼내는 쪽이 늘면 한 곳만 빠뜨려도
    같은 침묵이 되돌아오기 때문이다.

    ⚠️ **2026-08-26 실측한 결함이다.** Del Agent(dsh 의 `cordis` 프리셋으로 구운 것)에게
    "무엇을 만들 수 있냐"고 물었더니 *"저는 Nabla(∇)에서 실행되는 어시스턴트입니다"* 라고
    답했다. 같은 패치를 dsh 로 직접 돌리면 자기가 에이전트를 만드는 물건이라고 답한다 —
    차이는 이 문자열뿐이었다.

    원인은 층이 겹친 것이다. dsh 에이전트는 인격이 **패치의 `system-prompt.persona` 에
    구워져** 있는데, 그 위에 "누구냐고 물으면 Nabla 로 답하라"를 system 채널로 또 얹으면
    나중 것이 이긴다. 사용자가 이름까지 붙여 만든 에이전트가 자기 이름을 못 대는 것은
    그 에이전트를 만든 이유를 지우는 것이다.

    ⚠️ 남은 질문: 인격이 **노드 필드**로 붙는 로스터 에이전트(`runtime: cli|openai_compat`)도
    같은 문제를 안는다. 거기는 Nabla 의 `prompt_composer` 를 지나므로 인격이 사용자 프롬프트
    쪽에 들어가고 system 채널과 층이 달라 — 지금 당장은 안 부딪힌다. 부딪히면 그때 넓힌다.
    지금 근거 없이 넓히면 "누구냐"에 벤더 기본 어시스턴트로 답하는 회귀가 난다(D28 이전 상태).
    """
    if harness_mode == INHERIT:
        return None
    model_id = model.get("id") if isinstance(model, dict) else model
    if not model_id or not isinstance(model_id, str):
        return NABLA_IDENTITY
    return None if _own_persona(model_id) else NABLA_IDENTITY
