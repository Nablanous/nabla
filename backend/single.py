"""단일 모델 모드 — 채팅에서 모델 하나를 골라 즉석 solo 구조로 실행한다.

CLI(/model·/effort)와 웹 챗(모델 모드)이 같은 빌더를 공유한다. 저장되지 않는
휘발성 구조라 storage 를 거치지 않고, 검증·평탄화·프리플라이트·실행은 기존
경로(validate_structure → GraphRunner)를 그대로 탄다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

# 레지스트리(models.json efforts)가 없을 때의 폴백 — 어댑터 3종이 공통으로 전달하는 값.
# 실제 지원 목록은 모델마다 다르다(claude=low~max, gpt-5.6=none~max, grok=low|high 등,
# D29 후속) — supported_efforts() 가 registry 의 efforts/submodel_efforts 를 우선한다.
EFFORTS = ("low", "medium", "high")

# 단일 모델 채팅 노드의 기본 지시 — 영어 최소 문구다. 스키마가 role_prompt 를 비울 수 없어 두는 값이고, 간선 없는 raw 노드 하나는
# 사용자의 글만 보낸다(아래 solo_structure).
_SINGLE_ROLE_PROMPT = "Answer the request."
AGENT_ROLE_PROMPT = "Answer or carry out the request."      # 에이전트 하나와 바로 하는 일(`runs_api._agent_solo_structure`)
PLAIN_ROLES = frozenset({_SINGLE_ROLE_PROMPT, AGENT_ROLE_PROMPT})      # 할 일을 따로 말하지 않는 지시


def supported_efforts(entry: dict[str, Any], submodel: Optional[str] = None) -> list[str]:
    """이 모델(·submodel)이 지원하는 effort 값 목록 — 어댑터 전달 가능성과 동기.

    우선순위: registry `submodel_efforts[submodel]` > registry `efforts` > 폴백 휴리스틱
    (claude/codex CLI 네이티브 플래그 · openai_compat 는 provider openai/google/xai 만).
    이름도 모델마다 다르다(claude=low~max, gpt-5.6=none~max, grok=low|high) — registry 가
    단일 소스, 어댑터는 값을 그대로 전달한다. 빈 리스트=미지원(UI 가 선택지 숨김).
    """
    sub_map = entry.get("submodel_efforts")
    if submodel and isinstance(sub_map, dict) and isinstance(sub_map.get(submodel), list):
        return [str(e) for e in sub_map[submodel]]
    if isinstance(entry.get("efforts"), list):
        return [str(e) for e in entry["efforts"]]
    iface = entry.get("interface", "cli")
    if iface == "cli":
        return list(EFFORTS) if entry.get("command") in ("claude", "codex") else []
    if iface == "api":
        api = entry.get("api") if isinstance(entry.get("api"), dict) else {}     # 손으로 고친 행의 목록 · 숫자 `api` 는 없는 것이다
        # ⚠️ 이 목록은 openai_compat 어댑터의 reasoning_effort 허용 목록과 **같이** 움직여야
        # 한다 — 여기만 늘리면 픽커엔 뜨는데 어댑터가 조용히 버리는(=아무 일도 안 하는
        # 손잡이) 상태가 된다. deepseek 은 2026-08-03 실측 후 양쪽 동시 추가.
        if api.get("format") == "openai_compat":
            if entry.get("provider") in ("openai", "google", "xai", "deepseek"):
                return list(EFFORTS)
            caps = entry.get("capabilities")
            if isinstance(caps, list) and "thinking" in caps:
                return list(EFFORTS)
    return []


def effort_vocabulary() -> list[str]:
    """강도 어휘 전체 - 내장 모델 카탈로그의 `efforts`(낮은 것부터). MCP 도구 스키마의 `effort` 칸이 받는 값이 이 목록이다. 코드에 두 번째 벌을 두면
    카탈로그가 새 단계(Codex 의 persistent)를 더한 날 화면 · REST 는 받고 MCP 만 거절한다. 그 모델이 받는 단계인지는 게이트(`effort_problem`)가 따로 잰다."""
    from backend import model_catalog

    # 사용자 끝점은 `efforts` 를 바꾸지 않는다 - 기본 캐시 열쇠를 같이 써 1칸 카탈로그 캐시가 뒤집히지 않게 한다(D927)
    return list(model_catalog.load().efforts)


# ── 강도 목록의 기준(채팅 픽커와 실행 게이트가 같이 쓴다) ─────────────────
# submodel 을 안 고른 노드가 **실제로 무엇으로 도는지**는 하네스 모드가 정한다. 격리 모드의 어댑터는 카탈로그 기본
# (`cli_model`·`api.model`)을 넘기고, 상속 모드는 모델 인자를 아예 안 넘겨 벤더 자기 설정으로 돈다 — 그때 도는 모델을
# Nabla 는 모르므로 엔트리 수준 목록이 근거다. 화면의 같은 규칙(`frontend/src/lib/chatModel.js`)과 교차 테스트로 묶여
# 있다(`tests/model/test_effort_basis.py`). `submodels[0]` 으로 떨어지지 않는다 — 그것은 도는 모델이 아니다.
def effort_basis(entry: dict[str, Any], submodel: Optional[str] = None, *,
                 harness_mode: Optional[str] = None) -> Optional[str]:
    """강도 목록을 읽을 submodel — 고른 것, 없으면 격리 모드에서만 카탈로그 기본 모델, 그 밖은 None.

    로스터 에이전트의 `engine.submodel` 은 부르는 쪽이 합쳐 `submodel` 로 넘긴다(여기는 카탈로그 엔트리만 안다). 상속 에이전트의
    카탈로그 기본(`default_submodel`)도 여기서 읽지 않는다 — 평탄화(`default_model.fill`)가 노드에 채우므로 게이트는 이미 그
    서브모델을 받고, 로스터 표지(`engine.model_source`)를 모르는 이 함수가 기본을 짐작하면 틀린 기준을 낸다.
    """
    if submodel:
        return submodel
    if harness_mode == "isolated":
        from backend.availability import default_model_name  # lazy — single 은 저수준이라 상단 임포트 회피

        return default_model_name(entry) or None
    return None


def allowed_efforts(entry: dict[str, Any], submodel: Optional[str] = None, *,
                    harness_mode: Optional[str] = None) -> list[str]:
    """이 (모델·submodel·하네스 모드)가 받는 effort 값 — `submodel_efforts[기준]` 이 있으면 그것(빈 목록이어도), 없으면 엔트리 목록.

    `supported_efforts` 와 다른 점은 submodel 을 안 골랐을 때뿐이다: 격리 모드는 실제로 도는 기본 모델의 목록을 본다.
    """
    basis = effort_basis(entry, submodel, harness_mode=harness_mode)
    sub_map = entry.get("submodel_efforts")
    if basis and isinstance(sub_map, dict) and isinstance(sub_map.get(basis), list):
        return [str(e) for e in sub_map[basis]]
    return supported_efforts(entry)


def levels_hint(levels: list[str]) -> str:
    """강도 오류 문구의 꼬리(표시 문자열) — 받는 값 목록, 비었으면 강도를 안 받는다는 말. 앞머리는 부르는 쪽 것이다."""
    return "supported: " + ", ".join(levels) if levels else "this model takes no reasoning effort"


def effort_problem(entry: dict[str, Any], effort: Optional[str], submodel: Optional[str] = None, *,
                   harness_mode: Optional[str] = None) -> Optional[str]:
    """`effort` 를 이 모델이 못 받으면 오류 문구의 꼬리(`supported: a, b` 따위), 받으면(또는 비었으면) None."""
    if not effort:
        return None
    levels = allowed_efforts(entry, submodel, harness_mode=harness_mode)
    return None if effort in levels else levels_hint(levels)


# ── 동적 워크플로(모델 자체의 다중 에이전트 오케스트레이션 모드) ──────────
# 벤더마다 이름이 다르다: claude=ultracode · kimi=swarm · codex=ultra · grok=best-of-n.
# 사용자가 고르는 자리는 effort 픽커 하나로 통일하고, 값의 이름만 그 모델 것을 쓴다
# (조작법이 모델마다 갈리면 픽커가 모델별로 다른 물건이 된다 — split_submodel_efforts 와 같은 원리).
#
# registry entry 의 `dynamic_workflow` 가 **이름의 단일 출처**다:
#   effort          픽커에 뜨는 이름
#   axis            'effort'(기본) = 강도 축의 한 값 / 'toggle' = 강도와 **독립된 on·off**
#   requires_effort 이 effort 를 지원하는 (sub)모델에만 노출 (claude ultracode 는 xhigh 필요)
#   native          true = 이미 벤더 effort 목록에 있는 값이라 주입하지 않고 표시만 한다(codex ultra)
# **켜는 메커니즘은 어댑터가 갖는다** — settings JSON / 프리앰블 주입 / 플래그로 제각각이라
# 여기 스키마에 넣으면 어댑터 수만큼 기형 필드가 생긴다(effort 전달 방식이 이미 그렇다).
#
# 축이 갈리는 이유(벤더가 실제로 그렇게 만들었다):
#   claude ultracode = CLI 가 "xhigh + 워크플로"로 **정의**한 하나의 강도 레벨 → 강도와 배타적
#   codex  ultra     = 그냥 가장 높은 reasoning level        → 당연히 강도 축
#   kimi   swarm     = thinking 강도(K3 low|high|max)와 **무관한 별도 모드** → 독립 토글
#   grok   best-of-n = --rules 로 켜고 --reasoning-effort 와 동시에 쓸 수 있다 → 독립 토글
# 독립인 것을 강도 목록에 끼워 넣으면 "swarm 을 켜려면 강도를 포기해야" 하는 가짜 배타가 생긴다.


def dynamic_workflow(entry: dict[str, Any]) -> Optional[dict[str, Any]]:
    """이 모델의 동적 워크플로 선언(없거나 형태가 깨졌으면 None)."""
    dw = entry.get("dynamic_workflow")
    return dw if isinstance(dw, dict) and isinstance(dw.get("effort"), str) else None


def dynamic_workflow_is_toggle(entry: dict[str, Any]) -> bool:
    """강도와 독립된 on/off 축인가(kimi swarm · grok best-of-n)."""
    dw = dynamic_workflow(entry)
    return bool(dw and dw.get("axis") == "toggle")


def dynamic_workflow_on(entry: dict[str, Any], node_spec: dict[str, Any]) -> bool:
    """이 노드에서 동적 워크플로가 켜졌는가 — 축이 무엇이든 **여기 한 곳에서만** 판정한다.

    어댑터가 각자 `effort == "swarm"` 같은 비교를 하면 축을 바꿀 때 어댑터 수만큼 고쳐야 한다.
    노드가 `dynamic_workflow: "off"` 를 적었으면 축이 무엇이든 꺼진 것이다(D130).
    """
    dw = dynamic_workflow(entry)
    if dw is None:
        return False
    raw = node_spec.get("dynamic_workflow")
    if raw == "off":
        return False
    if dw.get("axis") == "toggle":
        return raw is True or raw == "on"
    return node_spec.get("effort") == dw["effort"]


# ── 네이티브 팬아웃의 세 단(D130) ────────────────────────────────────────
# 벤더 CLI 는 자기 안에서 자식 에이전트를 띄운다(claude 서브에이전트·워크플로, codex 스레드, grok 서브에이전트·워크플로,
# kimi Agent·AgentSwarm). 예전 다이얼은 "켠다" 와 "안 켠다" 둘뿐이었는데, 안 켠 상태는 **꺼진 것이 아니라 벤더 기본**이다 —
# grok 과 claude 는 기본이 켜짐이라, 그래프가 역할을 나눠 둔 노드가 그 안에서 또 팬아웃했다(비용·시간이 노드 밖에서 안 보인다).
#   off      벤더 스위치로 **끈다** — 자식을 못 띄운다
#   default  아무것도 보내지 않는다(예전의 "안 켠다")
#   on       벤더가 팬아웃하도록 유도한다(예전의 "켠다"). 상한은 `fanout_limits`
FANOUT_MODES = ("off", "default", "on")
#: 어댑터가 걸 수 있는 상한의 이름(`node.fanout_limits` 의 키)
FANOUT_LIMITS = ("max_concurrent", "max_depth")


def native_fanout(entry: dict[str, Any], node_spec: dict[str, Any]) -> str:
    """이 노드의 네이티브 팬아웃 단 — FANOUT_MODES 중 하나."""
    if node_spec.get("dynamic_workflow") == "off":
        return "off"
    return "on" if dynamic_workflow_on(entry, node_spec) else "default"


def fanout_limits(node_spec: dict[str, Any]) -> dict[str, int]:
    """노드가 적은 팬아웃 상한 — 양의 정수만 남긴다(스키마를 안 거친 값이 argv·env 로 새지 않게)."""
    raw = node_spec.get("fanout_limits")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k in FANOUT_LIMITS
            if isinstance(v := raw.get(k), int) and not isinstance(v, bool) and v >= 1}


def apply_dynamic_workflow(entry: dict[str, Any]) -> dict[str, Any]:
    """dynamic_workflow 선언을 efforts/submodel_efforts 목록 자체에 주입한 사본(원본 불변).

    별도 축(boolean 플래그 등)을 만들지 않고 목록에 넣는 이유: 픽커(프런트)와 실행 게이트
    (POST /api/runs 의 supported_efforts 검사)가 **같은 목록 하나**를 보게 하려는 것이다.
    축을 나누면 픽커엔 뜨는데 실행하면 400 이 나는 불일치가 생긴다.
    native=true 는 주입하지 않는다 — 벤더가 일부 submodel 에만 주는 값(codex ultra 는
    gpt-5.6-sol/terra 전용)이라 주입하면 지원하지 않는 submodel 로 새어 실행 불가 값이 뜬다.
    axis=toggle 도 주입하지 않는다 — 강도와 독립인 것을 강도 목록에 끼우면 "켜려면 강도를
    포기해야" 하는 가짜 배타가 된다(별도 on/off 로 노출한다).
    """
    dw = dynamic_workflow(entry)
    if dw is None or dw.get("native") or dw.get("axis") == "toggle":
        return entry
    name, req = dw["effort"], dw.get("requires_effort")

    def add(vals: list[str]) -> list[str]:
        if name in vals or (req and req not in vals):
            return vals
        return [*vals, name]

    out = dict(entry)
    if isinstance(entry.get("efforts"), list):
        out["efforts"] = add([str(e) for e in entry["efforts"]])
    sub = entry.get("submodel_efforts")
    if isinstance(sub, dict):
        out["submodel_efforts"] = {
            k: (add([str(x) for x in v]) if isinstance(v, list) else v) for k, v in sub.items()
        }
    return out


# ── 이름에 강도가 박힌 게이트웨이 CLI(antigravity/agy) 정규화 ────────
# agy 는 `Gemini 3.6 Flash (High)` 처럼 **모델명 안에 추론 강도**를 넣어 보고한다. 그대로
# 두면 사용자가 "모델 하나 + 강도 하나" 로 못 고르고, 강도를 바꾸려면 다른 모델을 골라야
# 한다 — 다른 모델과 조작법이 갈린다. 여기서 표시명을 (base, effort) 로 쪼개 나머지 모델과
# 같은 UI 계약(submodels + submodel_efforts)으로 노출하고, 어댑터가 다시 합쳐 전달한다.
# `(Thinking)` 처럼 강도가 아닌 접미는 건드리지 않는다 — 그건 별개 모델 변종이다.
_EFFORT_SUFFIX = re.compile(r"\((?P<eff>XHigh|High|Medium|Low)\)$", re.IGNORECASE)
_NAMED_EFFORTS = ("low", "medium", "high", "xhigh")


def split_effort_suffix(name: str) -> tuple[str, Optional[str]]:
    """`Gemini 3.6 Flash (High)` → (`Gemini 3.6 Flash`, `high`). 접미가 없으면 (원본, None)."""
    m = _EFFORT_SUFFIX.search(name or "")
    if not m or not m.start() or name.startswith("\n"):
        return name, None
    base = name[:m.start()].rstrip()
    return (name, None) if "\n" in base else (base.strip(), m.group("eff").lower())


def split_submodel_efforts(entry: dict[str, Any]) -> dict[str, Any]:
    """표시명에 강도가 박힌 엔트리를 (모델 × effort) 두 축으로 재노출. 원본 불변.

    바꾸는 것: submodels = 중복 제거된 base 목록, submodel_efforts[base] = 강도 목록,
    cli_model = 기본 모델의 base. 더하는 것: submodel_variants[base] = 원래 표시명들
    (어댑터가 base+effort → 표시명으로 되돌릴 때 쓰는 유일한 진실), submodel_labels[base] = 변종들의 지금 이름에서 강도를 뗀 것(D814).
    쪼갤 게 하나도 없으면 원본을 그대로 돌려준다.
    """
    subs = [s for s in (entry.get("submodels") or []) if isinstance(s, str)]
    if not any(split_effort_suffix(s)[1] for s in subs):
        return entry
    bases: list[str] = []
    efforts: dict[str, list[str]] = {}
    variants: dict[str, list[str]] = {}
    for raw in subs:
        base, eff = split_effort_suffix(raw)
        if base not in bases:
            bases.append(base)
            efforts[base] = []
            variants[base] = []
        variants[base].append(raw)
        if eff and eff not in efforts[base]:
            efforts[base].append(eff)
    out = dict(entry)
    out["submodels"] = bases
    # 낮은 강도부터 - `agy models` 가 내는 차례는 계열마다 다르다
    out["submodel_efforts"] = {b: sorted(e, key=_NAMED_EFFORTS.index) for b, e in efforts.items() if e}
    out["submodel_variants"] = variants
    labels = entry.get("submodel_labels")
    if isinstance(labels, dict):                       # 변종들이 한 이름을 말할 때만 - 갈리면 base 그대로 보인다
        shown = {base: {split_effort_suffix(str(labels.get(raw) or raw))[0] for raw in raws} for base, raws in variants.items()}
        out["submodel_labels"] = {**labels, **{base: names.pop() for base, names in shown.items() if len(names) == 1 and base not in names}}
    cm = entry.get("cli_model")
    if isinstance(cm, str):
        out["cli_model"] = split_effort_suffix(cm)[0]
    # 카탈로그 기본도 같은 두 축으로 — 이름 속 강도는 default_effort 로(엔트리가 따로 적었으면 그것). 원본 행을 읽는 평탄화
    # (`default_model.catalog_default`)도 같은 쪼개기를 해서 화면과 실행이 같은 답을 낸다.
    dm = entry.get("default_submodel")
    if isinstance(dm, str):
        base, eff = split_effort_suffix(dm)
        out["default_submodel"] = base
        if eff and not entry.get("default_effort"):
            out["default_effort"] = eff
    return out


#: 강도를 적지 않은 실행이 고르는 변종의 차례 — 카탈로그가 계열마다 맨 앞에 두는 High 가 먼저다
_VARIANT_ORDER = ("high", "medium", "low", "xhigh")


def default_variant(base: str, variants: list[str]) -> Optional[str]:
    """강도를 적지 않았거나 그 강도의 변종이 없을 때 그 base 가 도는 표시명 — **목록 순서에 기대지 않는다**.

    `variants[0]` 으로 고르면 목록을 새로 고친 뒤(`agy models` 가 내는 차례는 계열마다 다르다: Carbon 은 Medium, Claude 는 Low 가 먼저다) 같은 노드가
    다른 강도로 돈다. 차례: 강도 접미가 없는 이름 그대로(그 base 자신), 그다음 `_VARIANT_ORDER`, 어느 것도 없으면 목록의 첫 이름.
    """
    if not variants:
        return None
    if base in variants:
        return base
    by_effort: dict[str, str] = {}
    for name in variants:
        eff = split_effort_suffix(name)[1]
        if eff and eff not in by_effort:
            by_effort[eff] = name
    return next((by_effort[eff] for eff in _VARIANT_ORDER if eff in by_effort), variants[0])


# ── 사람이 부르는 이름 ──────────────────────────────────────────────────
_NAME_PARTS = re.compile(r"[^\W\d_]+|\d+")


def _name_parts(name: Any) -> tuple[frozenset[str], tuple[str, ...]]:
    parts = _NAME_PARTS.findall(str(name or "").lower())
    return frozenset(p for p in parts if not p.isdigit()), tuple(p for p in parts if p.isdigit())


def submodel_called(name: str, known: list[str], labels: Optional[dict[str, str]] = None) -> Optional[str]:
    """사람이 부르는 이름 → `known` 의 모델. `Haiku 5.5` 도 `claude-haiku-5-5` 도 같은 모델이다. 가릴 수 없으면 None.

    말한 낱말이 모두 이름에 있고, 버전을 말했으면 버전도 그대로인 것이다 — `Opus 5` 를 5.6 으로 읽지 않는다. 여럿이 맞으면 덧붙은 낱말이 적은 것이고, 그것들이 버전만 다르면 목록의
    앞에 있는 것(새것)이다. 서로 다른 모델이 남으면(`5.6`) 정하지 않는다. `Haiku 5.5 (claude-haiku-5-5)` 처럼 두 이름을 함께 적은 것도 읽는다."""
    if name in known:
        return name
    words, version = _name_parts(name)
    found: list[tuple[tuple[int, bool], str, frozenset[str]]] = []
    for sub in known if words or version else ():
        fits = [has for has, number in map(_name_parts, (sub, (labels or {}).get(sub))) if words <= has and version in ((), number)]
        if fits:
            closest = min(fits, key=len)
            found.append(((len(closest - words), "(" in sub), sub, closest))        # 괄호 속 낱말은 그 모델의 이름이 아니라 꾸밈이다
    nearest = [(sub, has) for extra, sub, has in found if extra == min(extra for extra, *_ in found)]
    if len({has for _, has in nearest}) == 1:
        return nearest[0][0]
    both = None if nearest else re.fullmatch(r"(.+?)\s*\((.+)\)\s*", name)
    return (submodel_called(both[2], known, labels) or submodel_called(both[1], known, labels)) if both else None


def effort_called(name: str, levels: list[str]) -> Optional[str]:
    """사람이 부르는 강도(`Extra high`) → `levels` 의 값. 없으면 None."""
    key = re.sub(r"[^a-z]", "", name.lower())
    key = {"extrahigh": "xhigh"}.get(key, key)
    return key if key in levels else None


def model_label(model_id: str, submodel: Optional[str] = None) -> str:
    return f"{model_id}:{submodel}" if submodel else model_id


def resolved_model_label(model_id: str, submodel: Optional[str] = None,
                         *, models: Optional[list[dict[str, Any]]] = None) -> str:
    """실행 레코드용 실명 라벨 — submodel 미지정 시 registry cli_model(어댑터 폼백
    기본모델)로 해석해 `id:실모델` 을 기록한다. 실제 실행이 어댑터의 cli_model 폼백으로
    가므로 라벨도 그 실모델명과 일치시킨다. models 미전달 시 registry(models.json)를 읽는다.
    cli_model 이 없는 엔트리는 종전대로 bare id."""
    if not submodel:
        if models is None:
            from backend import storage  # lazy import — single 은 저수준이라 상단 임포트 회피
            try:
                models = storage.list_models()
            except Exception:  # noqa: BLE001 — 라벨 해석 실패가 실행을 막으면 안 됨
                models = []
        entry = next((m for m in models if m.get("id") == model_id), None)
        # CLI 는 cli_model, API 는 api.model 이 '미지정 시 실제로 도는 모델'이다.
        # cli_model 만 보면 API 엔트리 실행은 run.json 에 bare id 만 남아 모델별 집계가
        # CLI/API 비대칭으로 깨진다.
        cm = (entry or {}).get("cli_model") or ((entry or {}).get("api") or {}).get("model")
        if isinstance(cm, str) and cm.strip():
            submodel = cm.strip()
    return model_label(model_id, submodel)


def _single_node_id(model_id: str) -> str:
    """단일 모델 모드의 노드 id = 모델 id 그대로 → CLI 스피너·시작/완료 줄·웹 노드가
    "<모델> 생각 중" 으로 노출된다('solver' 라벨 제거). 스키마 node.id 패턴
    (^[a-z][a-z0-9_-]{0,20}$)에 맞춰 정규화 — 현 모델 id 는 전부 이미 적합하지만
    미래 id 가 패턴을 벗어나도 run 이 죽지 않도록 방어한다."""
    s = re.sub(r"[^a-z0-9_-]", "-", (model_id or "").lower()).lstrip("0123456789_-")
    return s[:21] or "model"


def solo_structure(model_id: str, submodel: Optional[str] = None,
                   effort: Optional[str] = None, *,
                   allow_workspace: bool = False,
                   mcp: Optional[list[str]] = None,
                   dynamic_workflow: bool = False,
                   agent: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """모델 1개짜리 즉석 solo 구조 — 노드 하나뿐인 골격에 모델만 주입한다(저장하지 않는다).

    allow_workspace: agentic(CLI) 모델일 때 True — policy.workspace=optional 로
    작업 폴더(git repo) 실업무를 허용한다. API(비 agentic) 모델은 파일 조작이
    불가하므로 기본 none 유지(validator 경고 스팸 방지).

    mcp: 이 턴에 켤 MCP 서버 id 목록(D63). effort 와 **같은 축**으로 흐른다 —
    요청 → 노드 필드 → 어댑터가 node_spec 에서 읽음. 어댑터 시그니처를 안 건드리는 이유가
    이것이다(base.call 에 인자를 늘리면 어댑터 8종을 전부 고쳐야 한다).

    agent: 이 실행의 에이전트 정체성(meta.agent). 채팅 표면은 `identity.NABLA_AGENT` 를
    넘긴다 — 단일 모델 모드도 ∇ 의 얼굴이라 기억을 ∇ 두뇌에서 읽고 그리로 되쓴다.
    넘기지 않으면 종전대로 정체성 없는 휘발성 구조다(프로그램 소비자·테스트).
    """
    label = resolved_model_label(model_id, submodel)  # 기본모델(cli_model 폼백)도 실명 기록
    nid = _single_node_id(model_id)
    model_ref: dict[str, Any] = {"id": model_id}
    if submodel:
        model_ref["submodel"] = submodel
    node: dict[str, Any] = {
        "id": nid,
        "model": model_ref,
        # raw=패스스루(D28): 프롬프트 합성 없이 사용자 입력 그대로 → 출력 그대로.
        # role_prompt 는 스키마 필수라 남기지만 raw 실행에선 쓰이지 않는다.
        "raw": True,
        "role_prompt": _SINGLE_ROLE_PROMPT,
        "skills": [],
        "soul": None,
        "rubric": None,
        "output_contract": "prose",
        "memory": "stateless",
        "timeout_seconds": 600,
    }
    if effort:
        node["effort"] = effort
    if mcp:
        node["mcp"] = list(mcp)
    if dynamic_workflow:   # 강도와 독립된 축(kimi swarm · grok workflow) — effort 와 공존한다
        node["dynamic_workflow"] = True
    return {
        "meta": {
            "id": f"single_{model_id}",
            "name": f"Single · {label}",
            "version": 1,
            "status": "verified",
            "task_tags": ["general"],
            "description": f"Single model mode — {label} answers directly (ephemeral, not saved)",
            # 스키마가 additionalProperties:false 라 형태가 어긋나면 실행 자체가 막힌다 —
            # 필요 키만 골라 넣는다(호출부가 넘긴 dict 를 그대로 신뢰하지 않는다).
            **({"agent": {k: v for k, v in agent.items()
                          if k in ("symbol", "codename", "tagline") and isinstance(v, str)}}
               if isinstance(agent, dict) and agent.get("codename") else {}),
        },
        "graph": {
            "nodes": [node],
            "edges": [],
            "parallel_groups": [],
            "final_output": nid,
        },
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1,
                   **({"workspace": "optional"} if allow_workspace else {})},
    }
