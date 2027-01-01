"""종량 API 비용 문 — 분류 · 상한 증거 · 견적 · 승인 · 입구 문 · 입구 대장 (Nebula N1 design §6, HARD RULE).

돈이 나가는 길(토큰당 · 사용량 과금 API 키)의 시작은 사람의 브라우저 세션이 누른 승인 없이는 나가지 않고(`needs_cost_approval` — 기본 거부), 하루 상한(기본 5 USD,
하드)을 넘지 못한다. 이 파일은 그 문의 **판정**을 갖는다: 과금 분류 `billing_class` · 상한 증거 `bounded` · 견적 `estimate` · 승인 기록 · 시작 판정 `decide()` ·
공개 기본 입구 문 `admit` · 입구 대장 `ENTRANCES` · 길마다의 준비 상태 `readiness()`. 장부(하루 합계 · 예약 · 정산 · 날 넘김)는 `spend_ledger`, 요청마다의 훅은
`spend_guard`, 라우트는 `spend_api` 다.

`billing_class` · `bounded` · `estimate` 는 부작용 없이 import 된다(파일 · 네트워크를 건드리는 것은 `evidence_for` · `load_bounds` · `save_bound` 뿐이다) — 내부판의
예산 장부와 N1b-2 가 같은 함수를 쓴다(design §11 — 표를 둘 두지 않는다).

라우터의 `model_tasks.billing_of`(CLI = 구독) · `assignment._candidate_cost_metrics` 의 기본(구독)은 라우터의 자격 · 순서에 그대로 쓰인다. 비용 문은 그것을 쓰지
않는다 — 모르는 것은 종량이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, NoReturn, Optional
from urllib.parse import urlsplit

from backend import filelock, harness_acp, model_catalog, pricing, spend_ledger, storage, swarm

# ── 어휘 ────────────────────────────────────────────────────────────────
SUBSCRIPTION, METERED, LOCAL = "subscription", "metered", "local"
CLASSES = (SUBSCRIPTION, METERED, LOCAL)
DECLARABLE = CLASSES                                   # 사람의 선언 `billing` 값

# 재시도도 폴백도 하지 않는 비용 거절 셋과 고정 접두의 정의는 어댑터 층(`adapters/base.py`)에 있다 - 러너 · 어댑터가 이 모듈을 읽지 않고도 판정한다
from backend.executor.adapters.base import (COST_BOUND_UNAVAILABLE, COST_REFUSALS, NEEDS_COST_APPROVAL, SPEND_LIMIT_PREFIX)  # noqa: E402,F401

DAILY_CAP_REACHED = "daily_cap_reached"
ESTIMATE_GREW = "estimate_grew"

SCOPES = ("task", "nebula_session", "chat_session", "run", "node_chat", "diagnostic")
STATES = ("pending", "approved", "denied", "withdrawn", "expired", "exhausted", "settled")
OPEN_STATES = ("pending", "approved")

#: 상한 증거의 (a) — 유료 요청을 nabla 가 직접 보내는 어댑터이고 그 모든 전송 자리가 `spend_guard` 를 지난다.
#: 벤더 CLI(claude · codex · kimi · grok · agy · external · acp)는 내부 요청 · 자식 호출을 가로채지 못해 종량 · 모름이면 아니다.
#: 표의 하네스(`harness_acp` 의 DeepSeek, D880)는 다르다: 키를 받지 않고, 하위 에이전트의 것까지 모든 요청을 nabla 의 중계(`MessagesRelay`)가 대신 보낸다.
#: 작업형 조사 API(`research_job`)도 아니다. 새 어댑터를 더하려면 그 어댑터의 모든 전송 자리가 훅을 지난다는 시험이 먼저다.
HOOKED_ADAPTERS = ("backend.executor.adapters.openai_compat:OpenAICompatAdapter",
                   "backend.executor.adapters.anthropic_api:AnthropicAdapter",
                   "backend.executor.adapters.acp_cli:HarnessAcpAdapter")
#: 출력 상한에 도달해 끝났다는 끝 사유(OpenAI 호환 `length`, Anthropic `max_tokens`) — 측정이 바라는 응답이다
CAP_STOPS = ("length", "max_tokens")
#: 호출에 싣는 출력 상한 칸의 기본 이름 — 엔트리의 `api.output_cap_field` 가 바꾼다(증거 행이 같은 이름으로 쟀을 때만 쓴다)
DEFAULT_CAP_FIELD = {"openai_compat": "max_tokens", "anthropic": "max_tokens"}
#: 훅이 있을 때 엔트리가 출력 상한을 정하지 않았으면 싣는 값(Anthropic 어댑터의 기본과 같다)
DEFAULT_OUTPUT_CAP = 16384

LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")

# ── 쌍 ──────────────────────────────────────────────────────────────────


def is_loopback_url(url: Any) -> bool:
    """이 주소가 이 PC 안(루프백)인가 — 꼴이 틀리면 아니다."""
    try:
        return urlsplit(str(url or "")).hostname in LOOPBACK_HOSTS
    except ValueError:
        return False


def effective_model(entry: Optional[dict[str, Any]], submodel: Any = None, *, own_setup: bool = False) -> str:
    """이 호출이 실제로 부를 모델 이름 — 노드의 서브모델이 이기고, 없으면 엔트리의 기본(API 는 `api.model`, CLI 는 `cli_model`).
    `own_setup` 은 사람의 하네스 그대로 도는 호출이다(상속, D111) - 그때 CLI 는 엔트리의 기본을 받지 않는다."""
    entry = entry or {}
    sub = str(submodel or "").strip()
    api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    default = str(api.get("model") or entry.get("cli_model") or entry.get("default_submodel") or "")
    if model_catalog.runs_grok(entry):
        return _grok_model(entry, sub or ("" if own_setup else default)) or default
    return sub or default


def _grok_model(entry: dict[str, Any], name: str) -> Optional[str]:
    """`grok` 행의 호출을 Grok 이 무슨 이름으로 청구하는가(D862). 모델을 보내지 않는 호출은 사람의 Grok 설정에 적힌 기본으로 도는데, 그 자리와 사람이 지은 이름의 뒤에는 다른 회사의
    모델도 올 수 있고 그것은 플랜 밖에서 청구된다."""
    from backend.default_model import AGENT_DEFAULT
    from backend.executor.adapters import external_cli, grok_settings, isolation

    cli = entry.get("cli") if entry.get("adapter") == "external" and isinstance(entry.get("cli"), dict) else None
    sent = name if cli is None else external_cli.sent_model(cli, name)
    sent = None if sent == AGENT_DEFAULT else sent
    home = ((cli or {}).get("env") or {}).get("GROK_HOME") or isolation.person_grok_home()
    return grok_settings.billed_model(os.environ, Path(home), sent) or sent


def runs_own_setup(node: Any) -> bool:
    """이 노드의 CLI 가 사람의 설정 그대로 도는가 - `effective_model` 의 `own_setup` 이다."""
    from backend.executor.adapters.isolation import INHERIT, harness_mode_of

    return harness_mode_of(node) == INHERIT


def make_pair(*, agent_id: Any = "", harness: Any = "", model: Any = "", effort: Any = "") -> dict[str, str]:
    """(에이전트 × 하네스 × 실효 모델 × 강도) — 배정의 단위(design §5.1). 승인의 짝 목록과 지문이 이 꼴이다."""
    return {"agent_id": str(agent_id or ""), "harness": str(harness or ""), "model": str(model or ""), "effort": str(effort or "")}


def pair_key(pair: dict[str, Any]) -> str:
    """짝의 비교 열쇠 — 강도는 뺀다. 강도는 한 요청의 상한(출력 상한 · 단가)을 바꾸지 않는다: 폴백이 후보가 못 받는 강도를 떨어뜨려도 같은 짝이다."""
    return "|".join(str(pair.get(k) or "") for k in ("agent_id", "harness", "model"))


def pair_full_key(pair: dict[str, Any]) -> str:
    return pair_key(pair) + "|" + str(pair.get("effort") or "")


# ── 과금 분류 ───────────────────────────────────────────────────────────
#: Hermes · dsh · 키 이름을 적은 CLI 등록(`registration`)의 방식은 연결이 말하는 과금(D527, `agent_billing.connection`)이다 — 키 연결은 정액이어도 종량이고
#: (API 는 API 다), Hermes 의 계정(OAuth) 연결만 구독이다. `plan` 은 벤더가 요금제의 남은 양을 답한 로그인이다(D863, `agent_billing.plan`)
_METERED_METHODS = {"claude": ("api_key", "api_key_helper", "third_party"), "codex": ("api_key",), "hermes": ("api_key",), "dsh": ("api_key",),
                    "registration": ("api_key",)}
_SUBSCRIPTION_METHODS = {"claude": ("claude.ai", "oauth_token"), "codex": ("chatgpt",), "hermes": ("account",), "plan": ("plan",)}


def declared_of(*docs: Any) -> Optional[str]:
    """사람의 선언 `billing`(바인딩 · 계정 등록의 칸) — 첫 유효한 값. 모르는 값은 없는 것이다."""
    for doc in docs:
        value = doc.get("billing") if isinstance(doc, dict) else None
        if value in DECLARABLE:
            return value
    return None


def _free_local_api(entry: dict[str, Any], submodel: Any) -> bool:
    """루프백 주소이고 입력 · 출력 단가가 모두 명시적으로 0 인 API 행(qwen-local) — 돈이 나가지 않는다."""
    if entry.get("interface") != "api":
        return False
    api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    if not is_loopback_url(api.get("base_url")):
        return False
    table = pricing.table_for(entry, str(submodel or "") or None)
    if not table:
        return False
    rates = [table.get(k) for k in ("input_per_mtok", "output_per_mtok")]
    return all(isinstance(r, (int, float)) and not isinstance(r, bool) and r == 0 for r in rates)


def _official(identity: Any) -> Optional[str]:
    """공식 로그인 상태가 말하는 과금 — `metered` · `subscription` · None(모름). 구독은 로그인했고 방식이 구독형이며 Claude 는 구독 플랜이 있을 때뿐이다.
    Hermes · dsh 의 값은 연결 방식이다(D527, `agent_billing.connection`) — 키 연결은 종량이고, Hermes 의 계정 연결은 그 프로필에 자격 파일이 있을 때(`logged_in`) 구독이다."""
    if not isinstance(identity, dict):
        return None
    vendor, method = identity.get("vendor"), identity.get("auth_method")
    if method in _METERED_METHODS.get(vendor, ()):
        return METERED
    if (identity.get("logged_in") is True and method in _SUBSCRIPTION_METHODS.get(vendor, ())
            and (vendor != "claude" or identity.get("plan"))):
        return SUBSCRIPTION
    return None


def _billing_note(entry: dict[str, Any], submodel: Any) -> bool:
    if model_catalog.outside_plan(entry, submodel):
        return True                     # Grok Build 로 고른 다른 회사의 모델 - 구독이라고 선언했어도 선불 크레딧에서 나간다(D862)
    notes = entry.get("billing_notes")
    if isinstance(notes, dict):
        return bool(notes.get(str(submodel or "")))
    return bool(notes) if isinstance(notes, str) else False


def billing_class(pair: dict[str, Any], entry: Optional[dict[str, Any]], *, roster_doc: Any = None, binding: Any = None,
                  account: Any = None, identity: Any = None, on_demand: bool = False,
                  capacity_state: Optional[str] = None) -> dict[str, str]:
    """이 짝은 돈이 나가는가 — `{class: subscription | metered | local, basis}`. 종량 증거가 언제나 이기고(구독이라 적어도 공식 상태가 API 키면 종량이다),
    구독은 공식 상태나 사람의 선언이 있을 때만이며, 아무 증거도 없으면 **종량으로 다룬다**(`basis: unknown`).

    종량 증거: API 행이고 루프백 + 단가 0 이 아니다(`api_row`) · 카탈로그가 종량으로 확인한 행(`catalog` — 인터페이스가 cli 여도 API 키 끝점에 향한 행) · 공식 상태가 API 키 · 바깥 클라우드
    로그인(`official_status`) · 실행할 서브모델에 과금 표지(`billing_note` — Claude Code 의 Fable, Grok Build 로 고른 다른 회사의 모델) · 사용량 칸이 종량 · 공급자 · 계정 행이 `on_demand`(`on_demand`) · 사람의 선언 `metered`(`declared`).
    구독 증거: 공식 상태(Claude `claude.ai` · `oauth_token` 과 구독 플랜, Codex 의 ChatGPT 로그인, Hermes 프로필의 계정 연결 — D527) · 사람의 선언. 로컬: 루프백 + 단가 0 인 API 행 · 사람의 선언 `local`.
    증거는 호출자가 모아 넘긴다(`evidence_for`) — 이 함수는 파일도 네트워크도 건드리지 않는다(카탈로그의 판정은 행에 이미 채워진 `catalog` 칸을 읽는 순수 함수다).
    벤더가 답한 요금제의 남은 양(D863)도 공식 상태로 온다."""
    entry = entry if isinstance(entry, dict) else {}
    sub = (pair or {}).get("model")
    declared = declared_of(binding, account)
    local_api = _free_local_api(entry, sub)
    if entry.get("interface") == "api" and not local_api:
        return {"class": METERED, "basis": "api_row"}
    # 카탈로그가 종량으로 확인한 행은 인터페이스와 상관없이 종량이다 - Claude Code 를 API 키 끝점에 향하게 한 행은 interface 가 cli 라서 위 검사를 비껴 간다. 선언 · 공식 로그인 상태(구독)는
    # 이 하네스의 다른 호출(구독 좌석)에 대한 말이지 이 끝점 호출의 요금에 대한 말이 아니므로 이 증거를 낮추지 못한다 - 그래서 아래의 어떤 증거보다 먼저 읽는다
    if model_catalog.is_metered(entry, sub):
        return {"class": METERED, "basis": "catalog"}
    official = _official(identity)
    if official == METERED:
        return {"class": METERED, "basis": "official_status"}
    if _billing_note(entry, sub):
        return {"class": METERED, "basis": "billing_note"}
    if on_demand or capacity_state == "metered":
        return {"class": METERED, "basis": "on_demand"}
    if declared == METERED:
        return {"class": METERED, "basis": "declared"}
    if official == SUBSCRIPTION:
        return {"class": SUBSCRIPTION, "basis": "official_status"}
    if declared == SUBSCRIPTION:
        return {"class": SUBSCRIPTION, "basis": "declared"}
    if declared == LOCAL:
        return {"class": LOCAL, "basis": "declared"}
    if local_api:
        return {"class": LOCAL, "basis": "api_row"}
    return {"class": METERED, "basis": "unknown"}


def embedding_billing(base_url: Any) -> dict[str, str]:
    """임베딩 제공자의 과금 — 루프백 주소면 로컬, 그 밖(OpenAI · OpenRouter · 게이트웨이)은 종량이다(모름 = 종량)."""
    return ({"class": LOCAL, "basis": "loopback"} if is_loopback_url(base_url) else {"class": METERED, "basis": "api_row"})


def is_spending(cls: Any) -> bool:
    """승인 없이는 못 보내는 분류인가 — 종량(모름 포함)뿐이다. 구독 · 로컬은 보통의 배정이다(D165)."""
    return (cls or {}).get("class", METERED) == METERED if isinstance(cls, dict) else cls == METERED


# ── 상한 증거 ───────────────────────────────────────────────────────────
BOUNDS_SCHEMA = "nabla.spend_bounds/1"
BOUNDS_FILE = "spend_bounds.json"
FIX = {
    "transport": ("This model runs through a vendor CLI or a job-style API, so Nabla cannot cap what a single call spends. "
                  "Use a subscription login (or declare billing for this agent) or switch to an API model that has a price row."),
    "unknown": "Say once in Settings › Spend whether it is a subscription or pay-per-use.",
    "billing_note": ("This model can bill usage credits outside the subscription, and Nabla cannot cap what a single call spends. "
                     "Choose another model for this agent."),
    "price": "This model has no price row for the chosen model name. Add input and output prices to the model entry, then try again.",
    "output_cap": ("No measurement proves that this model's output cap includes hidden reasoning tokens. "
                   "Run the measurement for this model in Settings › Spend, then save the result."),
}


def bounds_path() -> Path:
    return storage.registry_dir() / BOUNDS_FILE


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def row_valid(row: Any) -> bool:
    """증거 행 하나가 측정이 바란 모양인가 — 상한에서 끊겼고(`length` · `max_tokens`), 과금하는 출력 칸의 값이 보냈던 출력 상한 이하이며, 문맥 창이 출처와 함께 적혔다."""
    if not isinstance(row, dict) or not isinstance(row.get("pair"), dict):
        return False
    pair, ctx, usage = row["pair"], row.get("context_window"), row.get("usage")
    cap, field = row.get("output_cap"), row.get("usage_field")
    return bool(
        pair.get("harness") and pair.get("model") and row.get("result") == "capped" and row.get("finish_reason") in CAP_STOPS
        and row.get("measured_on") and row.get("method") and row.get("api_version") and row.get("cap_field")
        and _positive_int(cap) and isinstance(field, str) and field and isinstance(usage, dict)
        and isinstance(usage.get(field), int) and not isinstance(usage.get(field), bool) and 0 < usage[field] <= cap
        and isinstance(ctx, dict) and _positive_int(ctx.get("tokens")) and str(ctx.get("source_url") or "").startswith("https://")
        and ctx.get("read_on"))


def _bounds_doc() -> Optional[dict[str, Any]]:
    """상한 증거 표의 문서 — 모양이 틀리면 None. 읽지 못하면 던진다(없는 파일은 `FileNotFoundError`, 깨진 글은 `ValueError`)."""
    from backend import atomic_io

    doc = json.loads(atomic_io.read_text(bounds_path()))
    return doc if isinstance(doc, dict) and doc.get("schema") == BOUNDS_SCHEMA and isinstance(doc.get("rows"), list) else None


def load_bounds() -> list[dict[str, Any]]:
    """상한 증거 표 — 데이터 뿌리의 `registry/spend_bounds.json` 이고 씨앗에 실려 설치본도 같은 표를 읽는다. 출하는 비어 있고 행은 사람이 잰 것만 든다(`save_bound`).
    없거나 깨지면 빈 표(= 어느 짝도 증거 없음 — 닫히는 쪽으로 틀린다). 꼴이 어긋난 행은 버린다."""
    try:
        doc = _bounds_doc()
    except (OSError, ValueError):
        return []
    return [r for r in doc["rows"] if row_valid(r)] if doc else []


def _measured_as(row: Any) -> Optional[tuple[Any, ...]]:
    """이 행이 어느 모델의 어느 상한 칸을 잰 것인가 — 강도는 뺀다. 측정이 내는 행은 모든 강도(`*`)의 것이라 강도를 적은 행까지 대신한다."""
    pair = row.get("pair") if isinstance(row, dict) else None
    return (pair.get("harness"), pair.get("model"), row.get("cap_field")) if isinstance(pair, dict) else None


def save_bound(row: dict[str, Any]) -> bool:
    """측정이 낸 행 하나를 표에 더한다(D835) — 같은 모델 · 같은 상한 칸의 행이 있으면 바꾸고, 바꿨는지를 돌려준다. 다른 행은 꼴이 어긋난 것까지 그대로 둔다.
    손으로 고치다 깨진 표는 한 벌(`.broken`)을 옆에 남기고 새로 시작한다 — 깨진 표가 저장을 막지 않는다. 행이 어디서 왔는지는 부르는 쪽이 지킨다(`spend_diagnostic.measured`)."""
    from backend import atomic_io, repository_edit

    if not row_valid(row):
        raise ValueError("This is not a measured row")
    path, empty = bounds_path(), {"schema": BOUNDS_SCHEMA, "rows": []}
    with repository_edit.transaction():
        try:
            doc = _bounds_doc()
        except FileNotFoundError:
            doc = empty
        except ValueError:
            doc = None
        if doc is None:
            atomic_io.replace(path, path.with_name(path.name + ".broken"))
            doc = empty
        kept = [r for r in doc["rows"] if _measured_as(r) != _measured_as(row)]
        atomic_io.write_json(path, {**doc, "rows": [*kept, row]})
    return len(kept) < len(doc["rows"])


def cap_field_of(entry: Optional[dict[str, Any]]) -> str:
    api = harness_acp.api_of(entry)
    return str(api.get("output_cap_field") or DEFAULT_CAP_FIELD.get(api.get("format"), "max_tokens"))


def output_cap_of(entry: Optional[dict[str, Any]]) -> int:
    """훅이 있을 때 요청에 싣는 출력 상한(토큰) — 엔트리의 `api.max_tokens` 가 이기고, 없으면 기본이다."""
    value = harness_acp.api_of(entry).get("max_tokens")
    return int(value) if _positive_int(value) else DEFAULT_OUTPUT_CAP


def evidence_for_pair(pair: dict[str, Any], entry: Optional[dict[str, Any]], rows: Optional[list[dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    """이 짝에 맞는 증거 행 — 하네스 · 모델이 같고 강도가 같거나 행이 `*`(모든 강도)이며, 호출에 싣는 출력 상한 칸의 이름이 잰 것과 같을 때만이다."""
    for row in (load_bounds() if rows is None else rows):
        rp = row.get("pair") or {}
        if (rp.get("harness") == pair.get("harness") and rp.get("model") == pair.get("model")
                and rp.get("effort", "*") in ("*", str(pair.get("effort") or ""))
                and row.get("cap_field") == cap_field_of(entry)):
            return row
    return None


def adapter_path(entry: Optional[dict[str, Any]]) -> Optional[str]:
    from backend.executor.adapters import adapter_target

    return adapter_target(entry) if isinstance(entry, dict) else None


def bounded(pair: dict[str, Any], entry: Optional[dict[str, Any]], *, rows: Optional[list[dict[str, Any]]] = None, basis: str = "") -> dict[str, Any]:
    """종량 · 모름인 짝이 하드 상한 아래에서 열릴 수 있는가(#122 CG9 와 같은 세 조건) — `{bounded, reason, fix}`.

    (a) 유료 요청을 nabla 가 직접 보내는 프로세스 안 HTTP 어댑터이고 그 모든 전송 자리가 훅을 지난다(`transport`) · (b) 고른 모델의 입력 · 출력 단가가 `pricing.table_for` 에
    있다(`price`) · (c) 출력 토큰 상한이 요청에 실려 가고 그 상한이 추론 토큰까지 포함한다는 실측이 증거 표에 있다(`output_cap`). 하나라도 아니면 승인으로도 열리지 않는다.
    `basis` 는 종량으로 가른 근거(`billing_class`)다 — 이미 구독으로 로그인한 사람의 모델이 표지(`billing_note`)로 걸렸으면 로그인이 아니라 모델을 바꾸라고 말하고, 아무 증거도 없으면
    (`unknown`) 그 에이전트에 대해 사람에게 한 번 묻는다(D863)."""
    entry = entry if isinstance(entry, dict) else {}
    if adapter_path(entry) not in HOOKED_ADAPTERS:
        asked = basis == "unknown" and bool((pair or {}).get("agent_id"))
        return {"bounded": False, "reason": "transport", "fix": FIX[basis if asked or basis == "billing_note" else "transport"]}
    table = pricing.table_for(entry, str((pair or {}).get("model") or "") or None)
    rates = [table.get(k) for k in ("input_per_mtok", "output_per_mtok")] if table else []
    if len(rates) != 2 or not all(isinstance(r, (int, float)) and not isinstance(r, bool) and r >= 0 for r in rates):
        return {"bounded": False, "reason": "price", "fix": FIX["price"]}
    if evidence_for_pair(pair, entry, rows) is None:
        return {"bounded": False, "reason": "output_cap", "fix": FIX["output_cap"]}
    return {"bounded": True, "reason": "", "fix": ""}


def measurable(pair: dict[str, Any], entry: Optional[dict[str, Any]]) -> bool:
    """측정 모드가 열리는가 — (a) 전송 자리와 (b) 단가는 있고 (c) 출력 상한 증거만 없는 짝이다."""
    got = bounded(pair, entry)
    return not got["bounded"] and got["reason"] == "output_cap"


# ── 견적 ────────────────────────────────────────────────────────────────
#: 과제 종류마다 가정하는 토큰(입력, 출력) — **추정**이다(첫 실측이 고친다). 지출을 막는 것은 견적이 아니라 상한 증거와 요청 층의 예약이다.
ASSUMED_TOKENS = {"coding": (1_000_000, 100_000), "agentic": (1_000_000, 100_000), "long_context": (1_000_000, 100_000),
                  "verification": (400_000, 40_000)}
DEFAULT_TOKENS = (200_000, 30_000)
ASSUMED_SECONDS = {"coding": 3600, "agentic": 3600, "long_context": 3600, "verification": 1200}
DEFAULT_SECONDS = 600
PEAK_STEP = timedelta(minutes=5)


def peak_factor(table: Optional[dict[str, Any]], start: datetime, seconds: float) -> tuple[float, bool]:
    """[start, start + seconds] 가 단가표의 피크 창에 닿는가 — (그 안의 최대 배수, 닿았는가). 창은 5분 간격으로 훑는다."""
    if not isinstance(table, dict) or not isinstance(table.get("peak"), dict):
        return 1.0, False
    end = start + timedelta(seconds=max(0.0, min(float(seconds), 86400.0)))
    best, at = 1.0, start
    while True:
        best = max(best, pricing.peak_multiplier(table, at))
        if at >= end:
            break
        at = min(at + PEAK_STEP, end)
    return best, best > 1.0


def declared_peak_multiplier(table: Optional[dict[str, Any]]) -> float:
    """선언된 피크 배수의 최댓값(없으면 1) — 요청 하나의 예약액이 곱하는 값이다. 시각과 상관없이 보수적으로 곱한다."""
    peak = (table or {}).get("peak") if isinstance(table, dict) else None
    mult = peak.get("multiplier") if isinstance(peak, dict) else None
    return float(mult) if isinstance(mult, (int, float)) and not isinstance(mult, bool) and mult > 1 else 1.0


def estimate(entry: Optional[dict[str, Any]], pair: dict[str, Any], *, task_kind: str = "general", at: Optional[datetime] = None,
             max_seconds: Optional[float] = None, observed: Optional[dict[str, int]] = None) -> Optional[dict[str, Any]]:
    """승인 카드가 보이는 **기대값** 견적 — 밀리달러 정수. 단가가 없으면 None(상한을 구할 수 없다). 토큰은 그 짝의 관측(`observed` — OR3 의 90 백분위, n >= 5)이 있으면
    그것을, 없으면 과제 종류의 가정 표를 쓴다. 캐시 적중은 0 으로 센다(더 세는 쪽으로 틀린다). 피크는 [at, at + max_seconds] 가 피크 창에 닿으면 그 배수를 곱한다.
    단가는 비용 계산과 같은 선택이다(`pricing.step_at` · `pricing.request_cost`) — 그 창의 처음과 끝에 유효한 날짜 단계 가운데 비싼 쪽이고, 긴 프롬프트 구간은 가정한
    입력을 요청 하나로 보고 고른다(더 세는 쪽이다). 이것은 지출의 상한이 아니다 — 승인의 최대 지출은 사람이 정하고, 요청마다의 예약이 그것을 지킨다."""
    table = pricing.table_for(entry or {}, str((pair or {}).get("model") or "") or None)
    if not table:
        return None
    if observed and _positive_int(observed.get("input")) and _positive_int(observed.get("output")):
        tokens, basis = (int(observed["input"]), int(observed["output"])), "observed_p90"
    else:
        tokens, basis = ASSUMED_TOKENS.get(task_kind, DEFAULT_TOKENS), "assumed_tokens"
    seconds = max_seconds if max_seconds is not None else ASSUMED_SECONDS.get(task_kind, DEFAULT_SECONDS)
    at = at or spend_ledger.now()
    factor, peak = peak_factor(table, at, seconds)
    usage = {"input": tokens[0], "output": tokens[1], "cached": 0}
    window_end = at + timedelta(seconds=max(0.0, min(float(seconds), 86400.0)))
    usd = max(pricing.request_cost(pricing.step_at(table, moment), usage) for moment in (at, window_end)) * factor
    return {"usd_milli": spend_ledger.milli_ceil(usd), "basis": basis, "peak_applied": peak,
            "tokens": {"input": tokens[0], "output": tokens[1], "cached": 0}}


def sha(*parts: Any, size: int = 24) -> str:
    """부분들을 고정된 JSON 으로 이어 해시 — 지문 · 승인 id 에 쓴다."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:size]


# ── 증거 모으기 · 분류 ──────────────────────────────────────────────────
def _roster_doc(agent_id: Any) -> Optional[dict[str, Any]]:
    if not agent_id:
        return None
    from backend import roster

    try:
        return roster.get_agent(str(agent_id))
    except (KeyError, ValueError, OSError):
        return None


def _on_demand(entry: dict[str, Any], doc: Optional[dict[str, Any]]) -> bool:
    """사용량 칸의 공급자 · 계정 행이 `on_demand` 인가(프로필의 용량 판정과 같은 읽기). 캐시된 스냅숏만 본다 — 읽지 못하면 아니다(다른 증거가 이어서 정한다).
    `cached_only` 로 읽는다: 막 뜬 프로세스(터미널의 `nabla run`)에는 캐시가 없어 모든 벤더의 사용량을 새로 묻느라 첫 확인이 몇 초씩 섰다."""
    try:
        from backend import availability, usage

        snap = usage.snapshot(cached_only=True) or {}
        pid = availability.cli_provider_id(entry, doc or {})
        row = (snap.get("providers") or {}).get(pid) if pid else None
        if isinstance(row, dict) and row.get("on_demand") is True:
            return True
        agent_row = next((a for a in snap.get("agents") or [] if isinstance(a, dict) and a.get("id") == (doc or {}).get("id")), None)
        account = next((a for a in snap.get("accounts") or [] if isinstance(a, dict) and agent_row and a.get("id") == agent_row.get("account_id")), None)
        return bool(isinstance(account, dict) and account.get("on_demand") is True)
    except Exception:  # noqa: BLE001 — 용량 스냅숏이 분류를 막으면 안 된다
        return False


def account_of(agent_id: str, doc: Optional[dict[str, Any]] = None, binding: Optional[dict[str, Any]] = None) -> str:
    """이 에이전트의 과금을 물을 등록(D863) — 같은 로그인으로 도는 기반 등록이고, 없으면 자신이다. 답은 계정에 대한 말이라 그 위에 지은 에이전트마다 다시 묻지 않는다."""
    from backend import agent_bindings, roster

    doc = doc or _roster_doc(agent_id)
    binding = binding or agent_bindings.get(agent_id)
    if binding:
        return str(binding["base_agent"])
    if doc is None or roster.agent_class(doc) == roster.BASE:
        return agent_id

    def login(row: dict[str, Any]) -> tuple[Any, ...]:
        engine = row.get("engine") or {}
        return engine.get("model_id"), engine.get("wsl_distro"), engine.get("env") or {}
    return next((str(base["id"]) for base in roster.list_agents() if roster.agent_class(base) == roster.BASE and login(base) == login(doc)), agent_id)


def _answer(agent_id: str, doc: Optional[dict[str, Any]], binding: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """과금을 묻는 말에 사람이 적은 답 — 이 에이전트의 것, 없으면 그 계정의 것이다."""
    from backend.accounts import store

    own = store.declaration(agent_id) if agent_id else None
    if own is not None or doc is None or declared_of(binding) is not None:
        return own
    account = account_of(agent_id, doc, binding)
    return store.declaration(account) if account != agent_id else None


def evidence_for(agent_id: Any, entry: Optional[dict[str, Any]], *, model: Any = None, cached_only: bool = False) -> dict[str, Any]:
    """`billing_class` 에 넘길 증거를 이 PC 에서 모은다 — 로스터 · 바인딩의 선언 · 계정 등록의 선언 · 공식 로그인 상태(Claude Code · Codex) · 연결 방식(Hermes · dsh, D527 — 공식 상태가 없을 때) · 벤더가 답한
    요금제의 남은 양(Antigravity · Kimi Code, D863 — `model` 이 그 요금제의 것일 때) · 사용량 칸. `cached_only` 이면 공식 상태 명령(`claude auth status` · `codex login status` · `agy -p /usage`)을 새로
    띄우지 않고 캐시만 본다 — 이벤트 루프 위의 호출이 쓴다."""
    from backend import agent_bindings
    from backend.accounts import identity

    entry = entry if isinstance(entry, dict) else {}
    aid = str(agent_id or "")
    doc = _roster_doc(aid)
    binding = agent_bindings.get(aid) if aid else None
    account = _answer(aid, doc, binding)
    # 맞춘 계정은 바인딩의 기반 등록이다(D195) — 공식 상태는 그 등록의 로그인으로 잰다
    base_doc = _roster_doc(binding["base_agent"]) if binding else doc
    probe_doc = base_doc
    _inline_cli_cmd = {"claude-code": "claude", "codex": "codex"}.get(str(entry.get("id") or ""))
    if (probe_doc is None and not aid and _inline_cli_cmd
            and entry.get("interface") == "cli"
            and entry.get("command") == _inline_cli_cmd
            and entry.get("source") in (None, "builtin")
            and not entry.get("endpoint_id")
            and model_catalog.endpoint_of(entry) is None
            and not entry.get("wsl_distro")
            and not entry.get("env")
            and not entry.get("cli")):
        # agent_ref 없는 내장 기본 CLI 모델 노드(`claude-code` · `codex`)만 그 CLI 기본 등록의 공식 로그인 상태를 증거로 쓴다.
        # 사용자 등록 행 · 명령어/끝점(`endpoint_of`)/환경(`env` · `cli.env`) 재정의 행 · 모르는 에이전트 id 는 여기 오지 않는다.
        # 종량 증거(api_row · catalog · API 키 로그인 · 과금 표지)는 billing_class 에서 여전히 먼저 이긴다
        probe_doc = {"runtime": "cli", "engine": {"model_id": str(entry["id"])}}
    ident: Optional[dict[str, Any]] = None
    if probe_doc is not None:
        try:
            found = identity.target(probe_doc)
            status = identity.status(found[0], found[1], cached_only=cached_only) if found else None
            ident = {**status, "vendor": found[0]} if status and found else None
        except Exception:  # noqa: BLE001 — 신원 확인이 분류를 죽이면 안 된다. 증거 없음 = 모름 = 종량
            ident = None
    if ident is None and base_doc is not None:
        # Claude Code · Codex 밖의 하네스는 연결 방식이 말한다(D527) — Hermes 는 프로필마다, dsh 는 키. 파일 이름과 있음만 보고 명령을 띄우지 않는다
        try:
            from backend import agent_billing

            # 사람이 이미 답했으면 벤더에게 새로 묻지 않는다
            ident = agent_billing.connection(base_doc, entry) or agent_billing.plan(
                base_doc, model, cached_only=cached_only or declared_of(binding, account) is not None)
        except Exception:  # noqa: BLE001 — 연결 판정이 분류를 죽이면 안 된다. 증거 없음 = 모름 = 종량
            ident = None
    return {"roster_doc": doc, "binding": binding, "account": account, "identity": ident,
            "on_demand": _on_demand(entry, base_doc or doc)}


def classify_pair(pair: dict[str, Any], entry: Optional[dict[str, Any]], *, cached_only: bool = False) -> dict[str, str]:
    return billing_class(pair, entry, **evidence_for(pair.get("agent_id"), entry, model=pair.get("model"), cached_only=cached_only))


# ── 구조에서 쌍 뽑기 ─────────────────────────────────────────────────────
ROLES = ("start", "pool", "fallback")
_ROLE_RANK = {r: i for i, r in enumerate(ROLES)}


def _entries_for(ref: Any, by_id: dict[str, dict[str, Any]], models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """모델 참조(`{id}` · `{tier}`) → 후보 엔트리. 티어 참조는 러너가 돌려 가며 고르므로 그 티어의 가용 엔트리를 모두 후보로 센다."""
    if not isinstance(ref, dict):
        return []
    if ref.get("id"):
        entry = by_id.get(ref["id"])
        return [entry] if entry else []
    return [m for m in models if m.get("tier") == ref.get("tier") and m.get("available", True) is not False]


def _spare_seats(nodes: list[dict[str, Any]], closed: set[str]) -> set[str]:
    """비워 두고 시작할 스웜 일꾼의 노드들(D863) — 상한을 구할 수 없는 일꾼(`closed`)인데 그 스웜에 아무 조각이나 맡을 다른 일꾼이 남았다. 모르는 하나가 스웜 전체를 막지 않는다:
    그 자리는 엔진이 까닭과 함께 닫고(`executor/swarm_seats.py`) 남은 일꾼이 조각을 받으며, 부르지 않으므로 돈이 나가지 않는다. 답할 일꾼이 정해진 시험은 그렇게 못 한다."""
    out: set[str] = set()
    for spec in map(swarm.spec_of, nodes):
        if spec is not None and not spec.exam and any(w not in closed for w in spec.workers if w not in spec.specialists):
            out |= closed.intersection(spec.workers)
    return out


def task_kind_of(entry: Optional[dict[str, Any]], node: dict[str, Any]) -> str:
    """견적이 읽는 일의 종류. 표의 하네스(DeepSeek, D880)는 한 걸음에 요청을 여러 번 보내며 파일을 읽고 고친다 - 노드가 종류를 적지 않았으면 한 번 묻고 답하는 일로 보지 않는다."""
    return str(node.get("task_kind") or ("general" if harness_acp.of_entry(entry) is None else "agentic"))


def plan_items(nodes: list[dict[str, Any]], models: list[dict[str, Any]], *, cached_only: bool = False) -> list[dict[str, Any]]:
    """평탄한 구조의 노드 → 이 실행이 부를 수 있는 짝의 목록(역할: `start` 노드 자신 · `pool` 풀 담당과 비워 두고 시작할 스웜 일꾼 · `fallback` 폴백). 같은 짝은 한 번(앞선 역할이 이긴다).

    항목마다 분류(`billing_class`)와, 종량 · 모름이면 상한 증거(`bounded`)와 견적을 붙인다. 파일을 읽고 공식 상태를 물을 수 있어 스레드에서 부른다."""
    from backend import roster
    from backend.executor.model_resolver import with_virtual_models        # 모델 행이 없는 pty 에이전트의 가상 항목(D153)을 더한다

    structure = {"graph": {"nodes": [n for n in nodes if isinstance(n, dict)]}}
    catalog = with_virtual_models(structure, models)
    by_id = {m["id"]: m for m in catalog if isinstance(m, dict) and m.get("id")}
    found: dict[str, dict[str, Any]] = {}
    memo: dict[str, dict[str, Any]] = {}
    calls = swarm.calls_each(nodes)                       # 스웜의 일꾼(D765)은 한 번이 아니라 맡은 조각마다 돈다

    def cost(entry: dict[str, Any], pair: dict[str, Any], node: dict[str, Any]) -> Optional[dict[str, Any]]:
        got = estimate(entry, pair, task_kind=task_kind_of(entry, node))
        times = calls.get(str(node.get("id") or ""), 1)
        return got if got is None or times == 1 else {**got, "usd_milli": int(got["usd_milli"]) * times}

    def pairs(node: dict[str, Any], agent_id: Any, ref: Any, effort: Any) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        return [(entry, make_pair(agent_id=agent_id, harness=entry.get("id"), effort=effort,
                                  model=effective_model(entry, (ref or {}).get("submodel"), own_setup=runs_own_setup(node))))
                for entry in _entries_for(ref, by_id, catalog)]

    def judged(entry: dict[str, Any], pair: dict[str, Any]) -> dict[str, Any]:
        """짝의 분류와, 종량 · 모름이면 상한 증거."""
        key = pair_key(pair)
        if key not in memo:
            cls = classify_pair(pair, entry, cached_only=cached_only)
            memo[key] = {"class": cls["class"], "basis": cls["basis"], **({"bound": bounded(pair, entry, basis=cls["basis"])} if cls["class"] == METERED else {})}
        return memo[key]

    def add(role: str, node: dict[str, Any], agent_id: Any, ref: Any, effort: Any) -> None:
        for entry, pair in pairs(node, agent_id, ref, effort):
            key = pair_key(pair)
            old = found.get(key)
            if old is not None and _ROLE_RANK[old["role"]] <= _ROLE_RANK[role]:
                if role == "start" and old["role"] == "start" and old.get("class") == METERED and isinstance(old.get("estimate"), dict):
                    # 같은 짝을 쓰는 또 하나의 시작 노드 - 짝 목록(승인이 허락하는 것)은 하나로 두되 작업량(견적)에는 노드마다 더한다. 목록의 중복 제거가 견적을 가리지 않게 한다
                    more = cost(entry, pair, node)
                    if more is not None:
                        old["estimate"]["usd_milli"] = int(old["estimate"]["usd_milli"]) + int(more["usd_milli"])
                        old["estimate"]["peak_applied"] = bool(old["estimate"].get("peak_applied")) or bool(more.get("peak_applied"))
                    old["nodes"] = int(old.get("nodes") or 1) + 1
                continue
            item: dict[str, Any] = {"pair": pair, "role": role, "node": str(node.get("id") or ""), "task_kind": task_kind_of(entry, node),
                                    **judged(entry, pair), "entry_id": entry.get("id")}
            if item["class"] == METERED:
                item["estimate"] = cost(entry, pair, node)
            found[key] = item

    workers = {w for spec in map(swarm.spec_of, nodes) if spec is not None for w in spec.workers}
    closed = {str(n["id"]) for n in nodes if isinstance(n, dict) and n.get("id") in workers
              and any(not judged(*one).get("bound", {"bounded": True})["bounded"] for one in pairs(n, n.get("agent_ref"), n.get("model"), n.get("effort")))}
    spare = _spare_seats(nodes, closed) if closed else set()

    for node in nodes:
        if not isinstance(node, dict) or node.get("kind") not in (None, "agent"):
            continue
        add("pool" if node.get("id") in spare else "start", node, node.get("agent_ref"), node.get("model"), node.get("effort"))
        for ref in node.get("fallback_models") or []:
            add("fallback", node, node.get("agent_ref"), ref, node.get("effort"))
        if node.get("is_template") and node.get("pool"):
            for who in node["pool"]:
                doc = _roster_doc(who)
                if doc is not None:
                    overlay = roster.node_overlay(doc)
                    add("pool", node, who, overlay.get("model"), overlay.get("effort"))
                    for ref in overlay.get("fallback_models") or []:
                        add("fallback", node, who, ref, overlay.get("effort"))
                else:
                    add("pool", node, "", {"id": str(who)}, node.get("effort"))
    return sorted(found.values(), key=lambda it: (_ROLE_RANK[it["role"]], pair_full_key(it["pair"])))


def spending(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [it for it in items if it.get("class") == METERED]


def required_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """시작에 승인이 있어야 하는 짝 — 노드 자신의 종량 · 모름 짝이다. 풀 담당 · 폴백은 쓰려 할 때만 필요하고 승인 목록에 없으면 쓰이지 않는다."""
    return [it for it in spending(items) if it["role"] == "start"]


def _called(pair: dict[str, Any]) -> str:
    """사람이 아는 이름 — 에이전트의 이름, 없으면 모델 행의 id."""
    doc = _roster_doc(pair["agent_id"]) if pair.get("agent_id") else None
    return str((doc or {}).get("name") or pair.get("harness") or "this model")


def asks(pairs: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    """과금을 모르는 짝마다 사람에게 물을 등록 `{agent_id, name}`(D863) — 답은 `PUT /api/spend/billing/{agent_id}` 가 적는다. 에이전트가 없는 짝은 답을 적을 곳이 없어 들지 않는다."""
    ids = dict.fromkeys(account_of(pair["agent_id"]) for pair in pairs if pair.get("agent_id"))
    return [{"agent_id": aid, "name": _called({"agent_id": aid, "harness": aid})} for aid in ids]


def uncapped(items: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """시작 짝 가운데 상한을 구할 수 없는 것이 있으면 그 거절 `{message, reason, fix, pair, unbounded, ask}`, 없으면 None. 모르는 것뿐이면 `ask` 에 물을 등록이 들고 문장이 그것을 묻는다 —
    답하고 다시 시작하면 된다. 종량이라고 아는 짝이 섞였으면 답으로 풀리지 않으므로 그것을 말한다."""
    bad = [it for it in required_items(items) if not (it.get("bound") or {}).get("bounded")]
    if not bad:
        return None
    known = next((it for it in bad if it.get("basis") != "unknown" or not it["pair"].get("agent_id")), None)
    first = known or bad[0]
    ask = [] if known else asks(it["pair"] for it in bad)
    who = " and ".join(a["name"] for a in ask) if ask else _called(first["pair"])
    bound = first["bound"]
    message = (f"Nabla does not know how {who} {'is' if len(ask) == 1 else 'are'} billed, so nothing was started. {bound['fix']}" if ask else
               f"Nabla cannot cap what {who} would spend. {bound['fix']}")
    return {"message": message, "reason": bound["reason"], "fix": bound["fix"], "pair": first["pair"],
            "unbounded": [{"pair": it["pair"], "reason": it["bound"]["reason"]} for it in bad], "ask": ask}


def approvable_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """승인 카드에 짝으로 오를 수 있는 항목 — 종량 · 모름이면서 상한을 구할 수 있는 짝(풀 담당 · 폴백 포함). 상한을 못 구하는 짝은 승인으로도 열리지 않는다."""
    return [it for it in spending(items) if (it.get("bound") or {}).get("bounded")]


def plan_estimate(items: list[dict[str, Any]]) -> dict[str, Any]:
    """시작 짝들의 견적 합 — 승인 카드의 기대값. 풀 담당 · 폴백은 쓰일 때의 몫이라 합에 넣지 않고 짝마다 보인다."""
    total, peak = 0, False
    for it in required_items(items):
        est = it.get("estimate") or {}
        total += int(est.get("usd_milli") or 0)
        peak = peak or bool(est.get("peak_applied"))
    return {"usd_milli": total, "basis": "assumed_tokens", "peak_applied": peak}


def fingerprint_of(items: list[dict[str, Any]], *extra: Any) -> str:
    """실행 계획 지문 — 승인에 묶이는 종량 짝의 목록(역할 포함)과 호출자가 더한 열쇠. 에이전트 · 하네스 · 모델 · 강도 · 과금 근거 중 하나라도 바뀌면 다른 지문이다."""
    rows = sorted([it["role"], pair_full_key(it["pair"]), it["basis"]] for it in approvable_items(items))
    return sha("plan", rows, *extra, size=32)


#: 계획 지문(`plan_digest`)이 읽는 노드의 칸 - 어떤 짝이 어떤 모양으로 불리는지를 정하는 칸뿐이다. 이름 · 설명 · 좌표 같은 겉은 넣지 않는다(캔버스를 끌어 옮기거나 프롬프트를 고쳐도 승인이 풀리면 안 된다)
PLAN_NODE_KEYS = ("id", "kind", "agent_ref", "model", "effort", "fallback_models", "is_template", "pool", "task_kind")


def plan_digest(structure: Any) -> str:
    """이 시작이 돌리는 **계획**의 지문 - 스쿼드 식별자 + 노드마다의 실행 구성(같은 짝을 쓰는 노드도 따로 센다) + 간선(루프 횟수 포함). `run` 범위의 승인은 이 지문에 묶인다: 종량 짝의 목록이
    같아도 다른 스쿼드 · 다른 그래프는 다른 계획이라 새 승인을 받는다 - 사람이 승인 카드에서 본 계획과 실제로 도는 계획이 같아야 한다(`fingerprint_of` 는 짝 목록만 읽는다). 질문 글 · 모드 · 권한은 넣지
    않는다 - 지출의 상한은 사람이 정한 최대 지출이 지키고 이 지문은 '무엇을 돌리는가' 만 가른다. 구조가 아니면 빈 계획의 지문이다(같은 입력은 늘 같은 값)."""
    doc = structure if isinstance(structure, dict) else {}
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    # 스웜(D765)의 선언은 있을 때만 싣는다 - 스웜이 없는 계획의 지문은 그대로다
    nodes = sorted(([*(n.get(k) for k in PLAN_NODE_KEYS), *([n["swarm"]] if swarm.is_swarm(n) else [])]
                    for n in graph.get("nodes") or [] if isinstance(n, dict)),
                   key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=True, default=str))
    edges = sorted([str(e.get("from") or ""), str(e.get("to") or ""), e["max_iterations"] if _positive_int(e.get("max_iterations")) else 0]
                   for e in graph.get("edges") or [] if isinstance(e, dict))
    return sha("plan-digest", str(meta.get("id") or ""), nodes, edges, size=32)


# ── 승인 기록 ───────────────────────────────────────────────────────────
APPROVAL_SCHEMA = 1
APPROVAL_LOCK_TIMEOUT = 30.0
SESSION_SCOPES = ("nebula_session", "chat_session", "node_chat")      # 예산을 승인 때 통째로 예약하고 여러 호출이 남은 몫을 나눠 쓴다
TERMINAL_STATES = ("denied", "withdrawn", "expired", "exhausted", "settled")


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def parse_stamp(value: Any) -> Optional[datetime]:
    try:
        out = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return out if out.tzinfo else out.astimezone()


def approval_path(approval_id: Any) -> Optional[Path]:
    from backend import safepath

    if not isinstance(approval_id, str) or not approval_id.startswith("spa_"):
        return None
    return safepath.child(spend_ledger.approvals_dir(), approval_id, ".json")


def make_approval_id(scope: str, owner: str, plan_id: str, estimate_milli: int, seq: int) -> str:
    return "spa_" + sha(scope, owner, plan_id, int(estimate_milli), int(seq))


def new_approval(*, scope: str, owner: str, fingerprint: str, items: list[dict[str, Any]], estimate_doc: dict[str, Any],
                 task_id: str = "", chat_id: str = "", plan_id: str = "", seq: int = 0, replaces: str = "",
                 approved_milli: int = 0, plan_digest: str = "") -> dict[str, Any]:
    """`pending` 승인 한 건의 기록. `pair` 는 시작 짝, `pairs` 는 사람이 이 승인에서 함께 허락하는 종량 짝 전부(시작 + 풀 담당 + 폴백)다. `plan_digest` 는 `run` 범위 승인이 묶이는 계획의
    지문이다(`plan_digest()`) - 소비할 때 시작이 돌리는 계획과 대조한다."""
    policy = spend_ledger.load_policy()
    moment = spend_ledger.now()
    approvable = approvable_items(items)
    start = next((it for it in required_items(items)), None) or (approvable[0] if approvable else None)
    return {
        "schema": APPROVAL_SCHEMA, "approval_id": make_approval_id(scope, owner, plan_id, estimate_doc["usd_milli"], seq), "seq": seq,
        "replaces": replaces, "scope": scope, "key": owner, "task_id": task_id, "chat_id": chat_id, "plan_id": plan_id, "plan_digest": plan_digest,
        "fingerprint": fingerprint, "pair": dict(start["pair"]) if start else make_pair(),
        "pairs": [{**it["pair"], "role": it["role"], "billing_basis": it["basis"],
                   "estimate_usd_milli": int((it.get("estimate") or {}).get("usd_milli") or 0)} for it in approvable],
        "billing_basis": start["basis"] if start else "unknown",
        "estimate": {"usd_milli": int(estimate_doc["usd_milli"]), "basis": estimate_doc.get("basis", "assumed_tokens"),
                     "peak_applied": bool(estimate_doc.get("peak_applied"))},
        "approved_usd_milli": int(approved_milli), "state": "pending", "created_at": _stamp(moment),
        "expires_at": _stamp(moment + timedelta(hours=int(policy["approval_ttl_hours"]))), "decided_at": "", "decided_by": "", "reason": "",
        "run_id": "", "consumed_at": "",
    }


class _Lock:
    """승인 파일의 읽고-고치고-쓰기를 지키는 프로세스 사이 잠금. 장부 잠금과 겹쳐 쥘 때의 순서는 하나다 - **이 잠금이 바깥, 장부 잠금이 안쪽**(`close_unused` · `approve_simple` 의 한 구역). 장부 함수는 이 모듈을
    부르지 않으므로(장부 잠금을 쥔 채 이 잠금을 잡는 곳이 없다) 이 순서로만 겹쳐 쥐면 서로 기다리지 않는다. **재진입 불가** - 이 잠금을 쥔 스레드가 `create_approval` · `update_approval` · `patch_approval` ·
    `set_state` · `close_approval` 을 부르면 자기 잠금을 기다리다 시간 초과다. 쥔 채로는 `read_approval` · `_write_approval` · 장부 함수만 부른다."""

    def __enter__(self) -> "_Lock":
        spend_ledger.approvals_dir().mkdir(parents=True, exist_ok=True)
        self._cm = filelock.exclusive(spend_ledger.approvals_dir() / ".lock", timeout=APPROVAL_LOCK_TIMEOUT)
        self._cm.__enter__()
        return self

    def __exit__(self, *exc: Any) -> Any:
        return self._cm.__exit__(*exc)


def read_approval(approval_id: Any) -> Optional[dict[str, Any]]:
    path = approval_path(approval_id)
    if path is None:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return doc if isinstance(doc, dict) and doc.get("approval_id") == approval_id else None


def _write_approval(doc: dict[str, Any]) -> None:
    from backend import atomic_io

    path = approval_path(doc["approval_id"])
    if path is None:
        raise ValueError("Invalid approval id")
    atomic_io.write_json(path, doc)


def create_approval(doc: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """배타적으로 만든다 — 이미 있으면 그 기록을 돌려준다(`created` 거짓). 같은 일을 되풀이해도 같은 파일이다."""
    from backend import atomic_io

    path = approval_path(doc["approval_id"])
    if path is None:
        raise ValueError("Invalid approval id")
    with _Lock():
        existing = read_approval(doc["approval_id"])
        if existing is not None:
            return existing, False
        atomic_io.create_text(path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return doc, True


def update_approval(approval_id: str, mutate: Any) -> Optional[dict[str, Any]]:
    """읽고-고치고-쓰기. `mutate(doc)` 가 False 를 돌려주면 쓰지 않는다. 기록이 없으면 None."""
    with _Lock():
        doc = read_approval(approval_id)
        if doc is None:
            return None
        if mutate(doc) is False:
            return doc
        _write_approval(doc)
        return doc


def patch_approval(approval_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    """칸 몇 개를 덮어쓴다 - `update_approval` 한 번(읽고-고치고-쓰기). 기록이 없으면 None."""
    def apply(doc: dict[str, Any]) -> None:
        doc.update(fields)

    return update_approval(approval_id, apply)


def set_state(approval_id: str, state: str, *, reason: str = "", by: str = "", **fields: Any) -> Optional[dict[str, Any]]:
    """상태를 옮긴다 — 끝난 상태(`TERMINAL_STATES`)는 다시 열지 않는다(예약이 풀린 승인은 `pending` · `approved` 로 돌아가지 않는다)."""
    def mutate(doc: dict[str, Any]) -> Optional[bool]:
        if doc.get("state") in TERMINAL_STATES or doc.get("state") == state:
            return False
        doc.update(state=state, reason=reason or doc.get("reason", ""), **fields)
        if state != "pending":
            doc["decided_at"] = _stamp(spend_ledger.now())
            if by:
                doc["decided_by"] = by
        return None

    return update_approval(approval_id, mutate)


def list_approvals(*, states: Optional[tuple[str, ...]] = None, scope: Optional[str] = None, limit: int = 300) -> list[dict[str, Any]]:
    """최근 순 승인 기록. 파일 이름은 해시라 순서가 없으므로 바뀐 시각으로 정렬한다."""
    folder = spend_ledger.approvals_dir()
    try:
        files = sorted((p for p in folder.glob("spa_*.json") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for path in files:
        if len(out) >= limit:
            break
        doc = read_approval(path.stem)
        if doc is None or (states and doc.get("state") not in states) or (scope and doc.get("scope") != scope):
            continue
        out.append(doc)
    return out


def is_expired(doc: dict[str, Any], moment: Optional[datetime] = None) -> bool:
    due = parse_stamp(doc.get("expires_at"))
    return due is not None and (moment or spend_ledger.now()) >= due


def since_day(doc: dict[str, Any]) -> str:
    """이 승인의 장부를 읽기 시작할 날 — 만든 날(예약은 그날 이후에만 생긴다)."""
    created = parse_stamp(doc.get("created_at"))
    return spend_ledger.day_of(created, spend_ledger.load_policy()["day_boundary"]) if created else ""


# ── 오류 · 응답 ─────────────────────────────────────────────────────────
class SpendError(Exception):
    """승인 라우트 · Task 문이 HTTP 로 옮기는 거절 — `status` 와 닫힌 `code`(사유가 먼저)를 싣는다. 메시지는 영어이고 요청 값 · 경로를 되비추지 않는다."""

    def __init__(self, status: int, code: str, message: str, /, **payload: Any):
        super().__init__(message)
        self.detail = message
        self.status, self.code, self.payload = status, code, payload

    def body(self) -> dict[str, Any]:
        return {**self.payload, "detail": self.detail, "code": self.code}


def refusal(http: int, code: str, message: str, /, **payload: Any) -> Exception:
    """시작을 거절하는 `RunRefused`(지연 import — `run_manager` 가 이 모듈을 읽는 쪽이다). 본문은 CLI PRD §4.9 의 사유 어휘다. 앞의 셋은 위치로만 받는다 - 승인 카드의 본문
    (`card_payload`)이 `status` 칸을 가져 이름이 겹치기 때문이다."""
    from backend.run_manager import RunRefused

    return RunRefused(message, code=code, status=http, payload=payload)


def daily_view() -> dict[str, Any]:
    s = spend_ledger.today_summary()
    return {"day": s["day"], "cap_usd": s["cap_usd"], "spent_usd": s["spent_usd"], "reserved_usd": s["reserved_usd"], "remaining_usd": s["remaining_usd"],
            "del_usd": _del_spent(s["day"])}


def _del_spent(day: str) -> Optional[float]:
    """그날 Del 의 설계 턴이 OpenRouter 에 쓴 돈(D581) — 오늘 줄이 보이기만 한다(owner 결정 2026-11-05). 그 턴은 이 문의 예외였고(옛 입구 대장의 Del 설계 턴
    줄 — 그 턴과 함께 D651 3단계에 걷혔다) 상한 · 예약에 세지 않았다 — 그 한도는 사람마다의 월간 몫(`del_quota`)이었고 지금은 옛 장부의 줄만 읽힌다. Del run 의 노드 대화는 이 문을 지나 장부에 이미 있어 빠진다(`del_quota.spent_on`).
    날은 이 장부의 경계로 잰다. 몫 장부를 못 읽으면 None 이고 오늘 줄은 그대로 선다."""
    try:
        from backend import del_quota       # Del 은 공개판에 없다(F5, D663) - 없으면 그 칸은 None 이고 오늘 줄은 그대로 선다(아래와 같은 길)

        boundary, zone = spend_ledger.load_policy()["day_boundary"], spend_ledger.now().tzinfo
        return del_quota.spent_on(day, lambda at: spend_ledger.day_of(at.astimezone(zone), boundary))
    except Exception:  # noqa: BLE001 — 보이기만 하는 칸 하나가 비용 문의 거절 · 승인 카드를 막지 않는다
        return None


def pair_views(approval: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(p) for p in approval.get("pairs") or []]


def card_payload(approval: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """`needs_cost_approval` 응답 본문 — 승인 카드가 보이는 것(견적 · 짝 · 오늘의 합계)을 그대로 싣는다."""
    return {"status": NEEDS_COST_APPROVAL, "approval_id": approval["approval_id"], "estimate": approval.get("estimate"),
            "pairs": pair_views(approval), "daily": daily_view(), **extra}


# ── 시작 판정 ───────────────────────────────────────────────────────────
def deadline_of(approval: dict[str, Any]) -> Optional[datetime]:
    """승인이 기한을 넘기게 되는 시각 — 기한이 걸린 승인(대기 중인 것 · 아직 쓰이지 않은 `run` 승인 · 대화 승인, 24시간)이면 그 시각이고, 아니면 None 이다(Task 승인은 이미 시작한 일을
    끊지 않으므로 기한이 없다). 요청마다의 예약은 이 시각을 장부 잠금 **안에서** 예약과 같은 시각으로 잰다(`spend_ledger.request_reserve` - 잠금을 기다리는 사이 지난 기한을 놓치지 않는다)."""
    scope, state = approval.get("scope"), approval.get("state")
    if state == "pending":
        return parse_stamp(approval.get("expires_at"))
    if state != "approved":
        return None
    if scope == "run":
        due = parse_stamp(approval.get("expires_at"))
        if not approval.get("run_id"):
            return due
        # 이미 쓰인 run 승인 - 기한 안에 시작한 run 은 기한이 지나도 계속 돈다(끊지 않는다). 다만 소비 시각이 기한과 같거나 뒤라고 적혀 있으면 소비 자리(`_start`)가 놓친 승인이다 -
        # 그 승인은 요청마다의 예약이 기한으로 막는다(PR #158 리뷰 3회차 P0 - 이 줄이 없으면 만료 뒤에 소비된 승인으로 첫 요청이 나갔다). 소비 시각이 없는 옛 기록은 끊지 않는다
        used = parse_stamp(approval.get("consumed_at"))
        return due if due is not None and used is not None and used >= due else None
    if scope in SESSION_SCOPES:
        return parse_stamp(approval.get("expires_at"))
    return None


def lapsed(approval: dict[str, Any], moment: Optional[datetime] = None) -> bool:
    """승인이 기한을 넘겼는가 — 규칙은 `deadline_of` 하나다. 새 시작의 판정(`decide`)과 훑기(`sweep`)가 부른다. **요청마다의 예약은 이 함수가 아니라** 같은 기한을 장부 잠금 안에서 잰다
    (`spend_guard.Guard.reserve` → `spend_ledger.request_reserve(deadline=…)`) - 잠금 밖의 확인은 잠금을 기다리는 사이에 지난 기한을 놓친다."""
    due = deadline_of(approval)
    return due is not None and (moment or spend_ledger.now()) >= due


def decide(*, items: list[dict[str, Any]], approval: Optional[dict[str, Any]], estimate_milli: int = 0, growth_percent: int = 20,
           moment: Optional[datetime] = None, check_growth: bool = True) -> dict[str, Any]:
    """시작 하나의 판정 — 순수 함수다(파일 · 시계를 읽지 않는다). 종량 · 모름인 시작 짝(`required_items`)이 하나도 없으면 `allow`(구독 · 로컬은 보통의 배정이다, D165).
    있으면: 상한을 구할 수 없는 짝이 하나라도 있으면 `cost_bound_unavailable`(승인으로도 열리지 않는다 — 승인 기록을 만들지 않는다), 승인이 없거나 대기 중이거나 끝났거나
    기한이 지났거나 계획의 짝이 승인한 목록을 벗어났으면 `needs_cost_approval`(`reason`), 견적이 승인 기준의 `1 + growth_percent/100` 배를 넘으면 `estimate_grew`, 아니면 `allow`."""
    required = required_items(items)
    if not required:
        return {"action": "allow", "approval_id": ""}
    if no := uncapped(items):
        return {"action": COST_BOUND_UNAVAILABLE, **no}
    if approval is None:
        return {"action": NEEDS_COST_APPROVAL, "reason": "no_approval"}
    if lapsed(approval, moment):
        return {"action": NEEDS_COST_APPROVAL, "reason": "expired", "approval_id": approval["approval_id"]}
    state = approval.get("state")
    if state == "pending":
        return {"action": NEEDS_COST_APPROVAL, "reason": "pending", "approval_id": approval["approval_id"]}
    if state != "approved":
        return {"action": NEEDS_COST_APPROVAL, "reason": "closed", "approval_id": approval["approval_id"]}
    approved = {pair_key(p) for p in approval.get("pairs") or []}
    if any(pair_key(it["pair"]) not in approved for it in required):
        return {"action": NEEDS_COST_APPROVAL, "reason": "plan_changed", "approval_id": approval["approval_id"]}
    basis = int((approval.get("estimate") or {}).get("usd_milli") or 0)
    if check_growth and basis > 0 and estimate_milli * 100 > basis * (100 + int(growth_percent)):
        return {"action": ESTIMATE_GREW, "approval_id": approval["approval_id"], "basis": basis, "estimate": estimate_milli}
    return {"action": "allow", "approval_id": approval["approval_id"]}


# ── 실행 문맥 — 러너가 보내는 호출마다 판정한다 ───────────────────────────
class RunSpend:
    """시작 문이 러너에 건네는 비용 문맥. 러너의 보내는 자리 하나(`TeamRunner._invoke`)가 호출마다 `judge` 로 그 호출의 **실효 짝**을 판정한다 — 시작 뒤에 짝을 바꾸는 길
    (노드의 폴백 · 풀의 실행 중 배정)이 시작 문을 비껴 가지 못하게 하는 경계다. 구독 · 로컬이면 지금 그대로, 종량 · 모름이면 이 승인의 짝 목록에 있고 상한을 구할 수 있을 때만 그 짝의
    훅을 건네고, 아니면 보내지 않는다(오류 `needs_cost_approval` · `cost_bound_unavailable`)."""

    def __init__(self, *, scope: str = "", approval: Optional[dict[str, Any]] = None, items: Optional[list[dict[str, Any]]] = None):
        self.scope = scope
        self.approval_id = str((approval or {}).get("approval_id") or "")
        self.approved: dict[str, dict[str, Any]] = {pair_key(p): p for p in (approval or {}).get("pairs") or []}
        self.since = since_day(approval) if approval else ""
        self._memo: dict[str, dict[str, Any]] = {pair_key(it["pair"]): {"class": it["class"], "basis": it["basis"], **({"bound": it["bound"]} if "bound" in it else {})}
                                                 for it in items or []}
        self._guards: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.refusals: list[dict[str, str]] = []
        self.run_id = ""

    def pair_of(self, node: dict[str, Any], entry: dict[str, Any]) -> dict[str, str]:
        """러너가 보내려는 호출의 실효 짝 — 노드의 에이전트 · 활성 모델 항목 · 서브모델 · 강도."""
        ref = node.get("model") if isinstance(node.get("model"), dict) else {}
        return make_pair(agent_id=node.get("agent_ref") or "", harness=entry.get("id") or ref.get("id"),
                         model=effective_model(entry, ref.get("submodel"), own_setup=runs_own_setup(node)), effort=node.get("effort") or "")

    def judge(self, entry: dict[str, Any], pair: dict[str, Any], *, cached_only: bool = False) -> dict[str, Any]:
        """호출 하나의 판정 — `{ok, guard, error, reason}`. 분류는 같은 짝이면 이 실행에서 다시 하지 않는다. 파일 · 공식 상태 명령을 부를 수 있어 스레드에서 부른다.
        `cached_only` 는 이벤트 루프 위에서 부르는 고르는 자리용이다 - 공식 상태 명령을 새로 띄우지 않고 캐시만 본다(시작 문이 계획의 짝을 이미 분류해 두었다)."""
        key = pair_key(pair)
        with self._lock:
            memo = self._memo.get(key)
        if memo is None:
            cls = classify_pair(pair, entry, cached_only=cached_only)
            memo = {"class": cls["class"], "basis": cls["basis"]}
            if cls["class"] == METERED:
                memo["bound"] = bounded(pair, entry, basis=cls["basis"])
            with self._lock:
                self._memo[key] = memo
        if memo["class"] != METERED:
            return {"ok": True, "guard": None, "class": memo["class"]}
        bound = memo.get("bound") or {}
        if not bound.get("bounded"):
            return {**self._refuse(key, COST_BOUND_UNAVAILABLE, str(bound.get("reason") or "transport")), "basis": memo["basis"]}
        if not self.approval_id or key not in self.approved:
            return self._refuse(key, NEEDS_COST_APPROVAL, "pair_not_approved" if self.approval_id else "no_approval")
        from backend.spend_guard import Guard

        with self._lock:
            guard = self._guards.get(key)
            if guard is None:
                guard = self._guards[key] = Guard(self.approval_id, pair, entry, since=self.since or None)
        return {"ok": True, "guard": guard, "class": METERED}

    def _refuse(self, key: str, code: str, reason: str) -> dict[str, Any]:
        with self._lock:
            self.refusals.append({"pair": key, "code": code, "reason": reason})
        return {"ok": False, "guard": None, "error": code, "reason": reason}

    def allows(self, entry: dict[str, Any], pair: dict[str, Any], *, cached_only: bool = True) -> Optional[str]:
        """고르는 자리용 — 이 짝을 **보내기 전에** 건너뛰어야 하면 그 까닭 문장(영어), 아니면 None. 폴백 고르기 · 풀의 마지막 판정이 쓴다."""
        got = self.judge(entry, pair, cached_only=cached_only)
        if got["ok"]:
            return None
        if got["error"] == NEEDS_COST_APPROVAL:
            return f"Skipped {pair.get('harness')}: its cost is not covered by an approved cost gate ({got['reason']})"
        who = _called(pair)
        if got.get("basis") == "unknown":
            return f"Skipped {who}: Nabla does not know how it is billed. {FIX['unknown']}"
        return f"Skipped {who}: Nabla cannot cap its cost ({got['reason']})"

    # ── 시작이 실패했거나 run 이 끝났다 ──
    def rollback(self) -> None:
        """예약을 얻은 뒤 시작이 거절됐다 — `run` 범위 승인은 닫는다(풀린 승인은 다시 쓰지 않는다. 다음 시작이 새 승인 대기를 만든다)."""
        if self.scope == "run" and self.approval_id:
            try:
                close_approval(self.approval_id, state="withdrawn", reason="start_refused")
            except Exception:  # noqa: BLE001 — 되돌림이 원래 오류를 가리면 안 된다
                pass

    def finish(self) -> None:
        """run 이 끝났다 — `run` 범위 승인은 이 run 하나의 것이라 정산하고 남은 몫을 돌려준다. Task 승인은 Task 가 끝난 것을 처음 본 때(`refresh_task`)에, 대화 승인은 닫힐 때."""
        if self.scope == "run" and self.approval_id:
            try:
                settle_approval(self.approval_id)
            except Exception:  # noqa: BLE001 — 정산 실패가 run 의 결과를 바꾸면 안 된다. 다음 훑기가 마저 한다
                pass


# ── 승인 닫기 · 정산 ─────────────────────────────────────────────────────
def close_approval(approval_id: str, *, state: str = "withdrawn", reason: str = "") -> Optional[dict[str, Any]]:
    """승인을 닫는다 — 남은 몫을 **먼저** 푼 뒤(`release`) 파일을 닫는다. 그 사이에 끊기면 훑기가 닫힌 승인의 남은 예약을 마저 푼다. 예약을 가진 적 없는 승인은 풀 것이 없다."""
    doc = read_approval(approval_id)
    if doc is None:
        return None
    spend_ledger.release_approval(approval_id, since=since_day(doc) or None)
    return set_state(approval_id, state, reason=reason) or doc


def close_unused(approval_id: str, *, state: str = "withdrawn", reason: str = "") -> Optional[bool]:
    """`run` 범위 승인을 **아직 소비되지 않았을 때만** 닫는다 - 낡은 판정으로 승인을 교체하는 쪽(`_check`)이, 읽은 뒤에 다른 시작이 막 소비 · 예약한 승인을 닫아 도는 run 의 남은 몫을 풀고 그 run 을
    끊지 않게 한다(돈은 더 나가지 않지만 run 이 끊긴다). 소비(`_start` 의 `take`)와 이 닫기는 **같은 승인 파일 잠금**으로 서로 배타적이다: 소비가 먼저면 여기서 `run_id` 를 보고 닫지 않고, 닫기가
    먼저면 소비가 끝난 상태를 본다. 장부의 닫힘 표지는 승인 파일을 닫기 전에 적는다(`close_approval` 과 같은 순서). 그래서 장부 잠금이 이 잠금의 **안쪽**이다 - 장부 잠금을 쥔 채 승인 파일 잠금을
    잡는 곳은 없으므로(장부 함수는 이 모듈을 부르지 않는다) 이 순서로만 겹쳐 쥐면 서로 기다리지 않는다. 닫았으면 True, 이미 소비됐으면 False, 승인이 없거나 이미 끝났으면 None."""
    with _Lock():
        cur = read_approval(approval_id)
        if cur is None or cur.get("state") in TERMINAL_STATES:
            return None
        if cur.get("run_id"):
            return False
        spend_ledger.release_approval(approval_id, since=since_day(cur) or None)
        cur.update(state=state, reason=reason or cur.get("reason", ""), decided_at=_stamp(spend_ledger.now()))
        _write_approval(cur)
        return True


def settle_approval(approval_id: str, *, calls: Optional[list[dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    """승인을 마무리한다 — 요청 층 정산의 합을 `final` 로 적고 남은 몫을 돌려준다. `calls`(러너의 `call_executions`)를 주면 비용 합과 견줘 어긋나면 경보만 낸다(보장은
    요청 층의 예약이다). 정산 안 된 요청 예약(보낸 뒤 끊긴 것)은 예약액 그대로 `final` 에 든다 — 실제보다 적게 세는 쪽으로는 틀리지 않는다."""
    doc = read_approval(approval_id)
    if doc is None:
        return None
    since = since_day(doc) or None
    with spend_ledger.locked():
        spent = spend_ledger.approval_spend(approval_id, since=since)
    measured = int(spent["settled"])
    final = int(spent["spent"])
    if calls is not None:
        recorded = sum(spend_ledger.milli_ceil(c.get("cost_usd")) for c in calls if isinstance(c, dict) and spend_ledger._decimal(c.get("cost_usd")) is not None)
        if recorded and abs(recorded - measured) > max(5, measured // 10):
            try:
                from backend import audit

                audit.record("spend_mismatch", "The run's recorded cost differs from the spend ledger", data_root=storage.root(),
                             detail={"approval_id": approval_id, "ledger_usd_milli": measured, "run_usd_milli": recorded})
            except Exception:  # noqa: BLE001
                pass
    spend_ledger.settle_approval(approval_id, final_milli=final, measured_milli=measured, cost_measured=spent["unknown"] == 0, since=since)
    exhausted = 0 < int(doc.get("approved_usd_milli") or 0) <= final         # 최대 지출을 다 썼다 — 남은 몫 없이 끝났다
    return set_state(approval_id, "exhausted" if exhausted else "settled", reason="", final_usd_milli=final) or doc


# ── 승인 결재 (Task 밖의 범위) ───────────────────────────────────────────
def _decider(proof: Any) -> str:
    """`decided_by` — 세션 열쇠의 해시 앞 8자뿐이다(열쇠 자체나 그 앞부분이 아니다)."""
    return hashlib.sha256(str(proof or "").encode("utf-8")).hexdigest()[:8] if proof else ""


def default_max_milli(approval: dict[str, Any]) -> int:
    """카드가 제안하는 최대 지출 — 견적에 다시 승인 문턱(`reapprove_growth_percent`)만큼 얹은 값. 오늘 남은 몫이 더 작으면 그만큼이다."""
    policy = spend_ledger.load_policy()
    base = int((approval.get("estimate") or {}).get("usd_milli") or 0)
    if approval.get("scope") in SESSION_SCOPES:
        base = max(base, spend_ledger.milli_ceil(policy["nebula_session_budget_usd"]))
    return max(1, base * (100 + int(policy["reapprove_growth_percent"])) // 100)


def approve_simple(approval_id: str, *, approved_milli: Optional[int] = None, session: Any = None) -> dict[str, Any]:
    """Task 밖의 범위(run · 대화 · 노드 대화)의 승인 — 브라우저 세션이 누른다. 대화 범위는 승인 때 예산을 장부에 통째로 예약하고(쓰이지 않은 몫도 닫힐 때까지 예약으로 남는다), `run`
    범위는 같은 시작이 다시 올 때(`admit`)에 예약한다. 하루 상한을 넘기는 승인은 거절한다 — 상한에 닿으면 승인이 있어도 거부.

    **한 승인의 결정은 승인 파일 잠금 하나 안에서 끝난다**(PR #158 4회차 P1) - 상태 확인 · 기한 확인 · 금액 정하기 · (대화 범위의) 첫 장부 예약 · 승인 파일 쓰기(`_decide_locked`). 예전에는 장부 예약을
    먼저 하고 파일 커밋을 따로 잠갔는데, 장부의 첫 예약은 승인 id 로 멱등이라 서로 다른 금액으로 동시에 누른 두 요청이 같은 대기 승인에서 만나면 먼저 예약한 쪽(진 쪽)의 금액이 장부에 남고 파일은
    이긴 쪽의 금액을 적었다 - 요청 층은 장부의 몫을 쓰므로 승인한 최대를 넘겨(또는 모자라게) 돈이 나갔다. 이제 구역에 먼저 든 누름이 이기고 진 누름은 `approved` 를 보고 409 `not_waiting` 이며,
    장부의 예약은 언제나 이긴 쪽의 금액이다. 진 누름은 이긴 쪽의 예산을 풀지 않는다(건드릴 것이 없다). 잠금 순서는 승인 파일 → 장부다."""
    doc = read_approval(approval_id)
    if doc is None:
        raise SpendError(404, "not_found", "Approval not found")
    if doc.get("scope") in ("task", "diagnostic"):
        raise SpendError(409, "wrong_scope", "This approval is decided with its own flow")
    with _Lock():
        out = _decide_locked(approval_id, approved_milli, session)
    if out is None:
        # 기한이 지났다 - 구역을 나온 뒤 닫는다(닫기는 자기 잠금을 쥔다). 장부의 닫힘 표지가 먼저이고 이미 건 예약(대화 범위)이 있으면 함께 풀린다. 그 사이의 누름은 같은 기한 확인에 걸린다
        close_approval(approval_id, state="expired", reason="expired")
        raise SpendError(409, "expired", "This approval expired. Start again to get a new one")
    replaced = out.get("replaces")
    if replaced and out.get("scope") in SESSION_SCOPES:
        close_approval(replaced, state="withdrawn", reason="replaced")
    return out


def _decide_locked(approval_id: str, approved_milli: Optional[int], session: Any) -> Optional[dict[str, Any]]:
    """`approve_simple` 의 한 구역 — **승인 파일 잠금을 쥔 채** 부른다(재진입 불가: 안에서 `update_approval` · `set_state` · `close_approval` 을 부르지 않는다). 승인 파일을 `approved` 로 쓴 기록을
    돌려주고, 기한이 지나 승인할 수 없으면 None(부른 쪽이 잠금을 놓은 뒤 닫는다). 그 밖의 거절은 `SpendError` 다.

    차례는 상태(`pending` 인가) → 기한 → 금액 → 오늘의 몫 → 첫 장부 예약 → 기한 한 번 더 → 파일 쓰기다. 상태 · 기한은 이 잠금을 얻은 **지금의** 파일에서 읽는다. 장부 예약은 기한과 닫힘 표지를 장부
    잠금 안에서 다시 재므로(닫는 쪽은 파일을 닫기 전에 표지를 적는다) 거절 · 철회 · 기한 닫힘이 끼어들면 둘 중 하나가 이긴다(3회차 P0). 이 구역 밖에서 같은 승인에 금액을 걸 수 있는 곳은 없다 -
    그래서 장부에 이미 다른 금액의 예약이 있다면 끊긴 누름(예약만 적히고 파일은 `pending`)이 남긴 것이고, 몰래 바꾸거나 두 금액이 갈리게 두지 않고 거절한다(`reservation_differs`)."""
    cur = read_approval(approval_id)
    if cur is None:
        raise SpendError(404, "not_found", "Approval not found")
    if cur.get("state") != "pending":
        raise SpendError(409, "not_waiting", "This approval is not waiting")
    if is_expired(cur):
        return None
    milli = default_max_milli(cur) if approved_milli is None else int(approved_milli)
    day = spend_ledger.today_summary()
    if milli <= 0:
        raise SpendError(400, "invalid_amount", "The approved maximum must be more than zero")
    if milli > day["remaining_usd_milli"]:
        raise SpendError(409, DAILY_CAP_REACHED, "That is more than what is left of today's cap", daily=daily_view())
    if cur.get("scope") in SESSION_SCOPES:
        got = spend_ledger.approve_reserve(approval_id, milli, since=since_day(cur) or None, deadline=parse_stamp(cur.get("expires_at")))
        if not got.get("ok"):
            code = got.get("code")
            if code == "approval_expired":
                return None
            if code == "approval_closed":
                raise SpendError(409, "not_waiting", "This approval is not waiting")
            if code == "reservation_differs":
                held = int(got["reserved_usd_milli"])
                raise SpendError(409, "reservation_differs",
                                 f"An earlier attempt to approve this already set aside ${spend_ledger.usd_of(held):g}. Approve it with that amount, or reject it",
                                 reserved_usd_milli=held)
            raise SpendError(409, DAILY_CAP_REACHED, "Today's cap does not have room for this approval", daily=daily_view())
    moment = spend_ledger.now()
    if is_expired(cur, moment):
        return None                                                  # 예약을 마친 사이에 기한이 지났다 - 승인하지 않고, 부른 쪽이 닫으며 그 예약도 풀린다
    cur.update(state="approved", approved_usd_milli=milli, decided_at=_stamp(moment))
    if _decider(session):
        cur["decided_by"] = _decider(session)
    _write_approval(cur)
    return cur


def reject_simple(approval_id: str, *, session: Any = None) -> dict[str, Any]:
    doc = read_approval(approval_id)
    if doc is None:
        raise SpendError(404, "not_found", "Approval not found")
    if doc.get("state") not in OPEN_STATES:
        raise SpendError(409, "not_waiting", "This approval is not waiting")
    if doc.get("scope") == "task":
        raise SpendError(409, "wrong_scope", "This approval is decided with its own flow")
    close_approval(approval_id, state="denied" if doc["state"] == "pending" else "withdrawn", reason="rejected")
    return read_approval(approval_id) or doc


# ── 공개 기본 입구 문 `admit` ────────────────────────────────────────────
class Admission:
    """시작 문의 확인(`phase="check"`)이 낸 결과 — 어느 범위의 어느 승인에 묶이는지와 이 시작이 부를 수 있는 짝들. `RunManager.start` 가 받아 예약과 문맥 만들기를 마친다."""

    def __init__(self, scope: str, key: str = "", items: Optional[list[dict[str, Any]]] = None, approval: Optional[dict[str, Any]] = None,
                 estimate_milli: int = 0, plan_digest: str = ""):
        self.scope, self.key, self.items, self.approval, self.estimate_milli = scope, key, items or [], approval, estimate_milli
        self.plan_digest = plan_digest          # 이 시작이 돌리는 계획의 지문 - `run` 범위 승인을 소비할 때 승인의 지문과 대조한다


EXEMPT = Admission("exempt")


def inert() -> bool:
    """이 프로세스의 **Task 문 · 승인 목록**이 가만히 있어야 하는가 - mock 인스턴스(`NABLA_MOCK`)는 앱의 어댑터가 모두 MockAdapter 라 돈이 나갈 수 없다(사용량 폴링 · 프로필 소스를
    닫는 판정과 같다). 그 인스턴스에서 문을 시험하려면 `NABLA_SPEND_GATE=on` 으로 켠다. 실제 앱(상주 · 설치본)은 어떤 값으로도 꺼지지 않는다 - `NABLA_MOCK` 이 없으면 늘 켜져 있다.
    **시작 문(`admit`)과 노드 대화 문(`node_chat_door`)은 이 판정을 읽지 않는다**(2회차 리뷰 P0) - 환경 변수는 앱 자신의 공장에 대한 사실일 뿐 `RunManager.start` 로 주입된 실제 공장
    (Hermes Routine)까지 덮지 못한다. 그 둘의 면제는 호출이 실제로 쓰는 공장의 자기 선언(`non_spending_factory`)이 근거다. Task 문은 어느 공장이 쓰일지 아직 모르는 때(Task 를 만들 때)의
    판정이라 이 판정을 읽고, 그 Task 가 시작될 때 시작 문이 다시 잰다."""
    return bool(os.environ.get("NABLA_MOCK")) and os.environ.get("NABLA_SPEND_GATE", "").strip().lower() not in ("on", "1", "true")


def non_spending_factory(factory: Any) -> bool:
    """이 어댑터 공장이 만드는 어댑터는 돈이 나가지 않는다고 스스로 밝혔는가(`spends_money = False` — mock 인스턴스의 앱 공장(`main.py`) · 시험의 가짜). 밝히지 않으면 나가는 것이다.
    시작 문(`admit`)이 면제를 허락하는 유일한 근거다."""
    return getattr(factory, "spends_money", True) is False


def _scope_of(*, structure: dict[str, Any], source: Any, origin: Any, resume_from: Any, items: list[dict[str, Any]],
              run_id: Any, chat_session_id: Any) -> tuple[str, str, str, str]:
    """시작이 어느 범위의 승인에 묶이는가 — (범위, 열쇠, task_id, chat_id). Task 가 띄운 run 은 그 Task 의 승인, Chat 의 턴은 대화마다의 예산, 그 밖(Squad Run · Builder 시험
    실행 · 루틴 · 재개)은 시작 하나의 승인이다 — 재개는 새 시작이라 이어받는 run id 가 지문에 든다(원래 승인의 남은 몫을 쓰지 않는다). 시작 하나의 승인은 **계획**(`plan_digest` -
    스쿼드 · 노드 구성 · 간선)에도 묶인다: 종량 짝의 목록이 같다고 다른 스쿼드의 시작이 사람이 본 승인을 가져가지 못한다."""
    task_id = str((origin or {}).get("task_id") or "") if isinstance(origin, dict) else ""
    if task_id:
        return "task", task_id, task_id, ""
    resumed = str((resume_from or {}).get("run_id") or "") if isinstance(resume_from, dict) else ""
    if source == "chat":
        # 열쇠는 같은 시작을 다시 보내도 같아야 한다(그래야 사람이 누른 승인이 쓰인다) - 대화 id, 없으면 이어받는 run, 없으면 계획의 지문이다
        chat = str(chat_session_id or (f"resume:{resumed}" if resumed else "") or fingerprint_of(items, "chat"))
        return "chat_session", chat, "", chat
    return "run", fingerprint_of(items, "run", resumed, plan_digest(structure)), "", ""


def _task_approval(task_id: str) -> Optional[dict[str, Any]]:
    from backend import tasks

    task = tasks.read_task(task_id)
    approval_id = ((task or {}).get("cost") or {}).get("approval_id")
    doc = read_approval(approval_id) if approval_id else None
    return doc if doc is not None and doc.get("task_id") == task_id else None


def _find_approval(scope: str, key: str, task_id: str, fingerprint: str) -> Optional[dict[str, Any]]:
    if scope == "task":
        return _task_approval(task_id)
    for doc in list_approvals(states=OPEN_STATES, scope=scope):
        if doc.get("key") == key and (scope == "run" or doc.get("fingerprint") == fingerprint):
            return doc
    return None


def _next_seq(scope: str, key: str) -> int:
    seqs = [int(d.get("seq") or 0) for d in list_approvals(scope=scope, limit=1000) if d.get("key") == key]
    return max(seqs) + 1 if seqs else 0


def request_approval(*, scope: str, key: str, fingerprint: str, items: list[dict[str, Any]], estimate_doc: dict[str, Any], plan_id: str = "",
                     chat_id: str = "", replaces: str = "", seq: Optional[int] = None, task_id: str = "", plan_digest: str = "") -> dict[str, Any]:
    """`pending` 승인을 만든다(없을 때만 — 같은 일은 같은 승인이다). Inbox 에서 사람이 누른다. 승인을 대체하는 요청(`replaces`)이나 번호를 정한 요청(`seq`)이 아니고
    같은 범위 · 열쇠 · 지문의 대기 승인이 이미 있으면 그것을 돌려준다 - 번호는 닫힌 승인까지 세므로 되풀이된 호출이 대기 승인을 둘로 만들지 않게 한다."""
    if seq is None and not replaces:
        for waiting in list_approvals(states=("pending",), scope=scope):
            if waiting.get("key") == key and waiting.get("fingerprint") == fingerprint:
                return waiting
    doc = new_approval(scope=scope, owner=key, fingerprint=fingerprint, items=items, estimate_doc=estimate_doc, chat_id=chat_id, plan_id=plan_id, task_id=task_id,
                       seq=_next_seq(scope, key) if seq is None else seq, replaces=replaces, plan_digest=plan_digest)
    stored, created = create_approval(doc)
    if created:
        try:
            from backend import audit

            audit.record("spend_approval_requested", "A paid run is waiting for a cost approval", data_root=storage.root(),
                         detail={"approval_id": stored["approval_id"], "scope": scope, "estimate_usd_milli": stored["estimate"]["usd_milli"]})
        except Exception:  # noqa: BLE001
            pass
    return stored


def _check(*, structure: dict[str, Any], source: Any, origin: Any, resume_from: Any, models: Any, run_id: Any, chat_session_id: Any) -> Admission:
    nodes = [n for n in ((structure or {}).get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    items = plan_items(nodes, models if models is not None else storage.list_models())
    scope, key, task_id, chat_id = _scope_of(structure=structure, source=source, origin=origin, resume_from=resume_from, items=items,
                                             run_id=run_id, chat_session_id=chat_session_id)
    estimate_doc = plan_estimate(items)
    fingerprint = fingerprint_of(items, scope, key) if scope != "run" else key
    digest = plan_digest(structure) if scope == "run" else ""
    approval = _find_approval(scope, key, task_id, fingerprint)
    policy = spend_ledger.load_policy()
    decision = decide(items=items, approval=approval, estimate_milli=estimate_doc["usd_milli"], growth_percent=policy["reapprove_growth_percent"],
                      check_growth=scope == "run")
    action = decision["action"]
    if action == "allow":
        return Admission(scope, key, items, approval, estimate_doc["usd_milli"], digest)
    if action == COST_BOUND_UNAVAILABLE:
        raise refusal(422, COST_BOUND_UNAVAILABLE, decision["message"], **{k: decision[k] for k in ("reason", "fix", "pair", "unbounded", "ask")})
    if scope == "task":                          # 이 길은 Task 의 문이 만든 승인으로만 온다 — 여기서 만들지 않는다(Task 가 대기 승인 없이 시작 문에 닿았다)
        raise refusal(409, NEEDS_COST_APPROVAL, "This task needs a cost approval before it can start", reason=decision.get("reason", ""))
    if scope == "run" and approval is not None and approval.get("run_id"):
        # 다른 run 이 쓰고 있는 승인이다 - 견적이 커졌다고 이 시작이 그 승인을 닫으면 도는 run 의 남은 몫이 풀려 그 run 이 끊긴다(돈은 더 나가지 않지만 run 이 끊긴다). 이 시작은 그 run 이 끝난 뒤에
        # 새 승인을 받는다 - 소비된 승인으로는 어차피 시작할 수 없다(`_start`)
        raise refusal(409, NEEDS_COST_APPROVAL, _START_REFUSALS["consumed"], reason="consumed", approval_id=approval["approval_id"])
    plan_id = str(((structure or {}).get("meta") or {}).get("id") or "")
    open_doc = approval if decision.get("reason") == "pending" else None
    replaces = ""
    if action == ESTIMATE_GREW or decision.get("reason") in ("plan_changed", "expired", "closed"):
        if approval is not None:
            replaces = approval["approval_id"]
            if scope == "run" or approval.get("state") == "pending":
                why = decision.get("reason") or action
                closing = "expired" if why == "expired" else "withdrawn"
                if scope == "run":
                    # 위의 판정은 승인을 읽은 때의 값이다 - 그 뒤에 다른 시작이 소비 · 예약했을 수 있으므로 닫기는 소비와 같은 잠금 안에서 아직 소비되지 않았을 때만 한다
                    if close_unused(replaces, state=closing, reason=why) is False:
                        raise refusal(409, NEEDS_COST_APPROVAL, _START_REFUSALS["consumed"], reason="consumed", approval_id=replaces)
                else:
                    close_approval(replaces, state=closing, reason=why)
    if open_doc is None:
        open_doc = request_approval(scope=scope, key=key, fingerprint=fingerprint, items=items, estimate_doc=estimate_doc, plan_id=plan_id,
                                    chat_id=chat_id, replaces=replaces, plan_digest=digest)
    if action == ESTIMATE_GREW:
        raise refusal(409, ESTIMATE_GREW, "The estimate grew since this was approved. Approve the new estimate in Inbox",
                      **card_payload(open_doc), reason="estimate_grew")
    raise refusal(202, NEEDS_COST_APPROVAL, "This run uses a paid API. Approve the cost in Inbox, then start it again",
                  **card_payload(open_doc), reason=decision.get("reason", "no_approval"))


#: `run` 범위 승인을 소비하지 못한 사유 → 표시 문장(영어) - 응답의 `reason` 이 같은 낱말이다
_START_REFUSALS = {
    "consumed": "This approval was already used by another run. Approve the cost again",
    "closed": "This approval is no longer open. Approve the cost again",
    "expired": "This approval expired. Approve the cost again",
    "plan_changed": "This approval was given for a different plan. Approve the cost again",
}


def _refuse_start(approval_id: str, why: str) -> NoReturn:
    """`run` 범위 승인을 소비하지 못했다 - 닫힌 `reason` 을 싣는 409 `needs_cost_approval` 로 시작을 거절한다. 기한이 지난 승인은 닫아 둔다(남길 예약은 없다 - 다음 시작이 새 대기 승인을 만든다)."""
    if why == "expired":
        close_approval(approval_id, state="expired", reason="expired")
    raise refusal(409, NEEDS_COST_APPROVAL, _START_REFUSALS[why], reason=why, approval_id=approval_id)


def _start(adm: Admission, run_id: Any) -> Optional[RunSpend]:
    """확인을 마친 시작에 예약을 걸고 러너가 쓸 문맥을 만든다. `run` 범위 승인은 이 시작 하나가 쓴다(배타적으로 묶고 그 최대 지출 전부를 오늘 장부에 건다 — 하루 상한을
    넘으면 승인이 있어도 거부). Task · 대화 범위는 승인 때 이미 걸었으므로 장부에서 아직 살아 있는지만 본다."""
    if adm.scope == "exempt":
        return None
    approval = adm.approval if required_items(adm.items) else None
    spend = RunSpend(scope=adm.scope, approval=approval, items=adm.items)
    if approval is None:
        return spend
    since = since_day(approval) or None
    aid = approval["approval_id"]
    if adm.scope == "run":
        why: list[str] = []

        def take(doc: dict[str, Any]) -> Optional[bool]:
            # 확인(`_check`)은 이 승인을 한참 전에 읽었다 - 작업 공간 확인 · 예약 · 브랜치 준비가 그 사이에 들고, 이 잠금을 기다리는 시간도 든다. 그래서 **잠금을 얻은 지금** 상태 · 기한을 다시 재고
            # 소비한다(PR #158 리뷰 3회차 P0 - 확인 뒤 만료된 승인이 소비돼 만료 뒤 첫 유료 요청이 나갔다). 시각은 한 번만 읽어 기한 판정과 소비 시각이 같다
            if doc.get("run_id"):
                why.append("consumed")
                return False
            if doc.get("state") != "approved":
                why.append("closed")                # 철회 · 거절 · 기한 닫힘이 확인 뒤에 끝났다
                return False
            if str(doc.get("plan_digest") or "") != adm.plan_digest:
                why.append("plan_changed")          # 사람이 본 계획과 이 시작이 돌리는 계획이 다르다 - 소비하지 않는다(승인의 키가 이미 지문을 품지만 소비 자리에서 한 번 더 잰다)
                return False
            moment = spend_ledger.now()
            if lapsed(doc, moment):
                why.append("expired")
                return False
            doc.update(run_id=str(run_id or ""), consumed_at=_stamp(moment))
            return None

        taken = update_approval(aid, take)
        if why or taken is None:
            _refuse_start(aid, why[0] if why else "closed")
        if taken.get("run_id") != str(run_id or ""):
            _refuse_start(aid, "consumed")
        # 첫 예약도 같은 기한을 장부 잠금 안에서 잰다 - 소비(승인 파일 잠금)와 예약(장부 잠금)은 잠금이 둘이라 그 사이에 기한이 지나거나 승인이 닫힐 수 있다. 닫는 쪽은 승인 파일을 닫기 전에 장부에
        # 표지를 적으므로(`close_approval`) 닫힘이 먼저 이기면 여기서 거절되고, 예약이 먼저면 닫힘이 그 예약을 푼다.
        try:
            got = spend_ledger.approve_reserve(aid, int(taken.get("approved_usd_milli") or 0), since=since, deadline=parse_stamp(taken.get("expires_at")))
        except BaseException:
            patch_approval(aid, run_id="", consumed_at="")          # 소비와 첫 예약은 하나의 트랜잭션이다 - 둘째 단계가 예외로 끝나면(장부 쓰기 실패 · 잠금 시간 초과) 소비를 돌려준다
            raise
        if not got.get("ok"):
            patch_approval(aid, run_id="", consumed_at="")
            code = got.get("code")
            if code in ("approval_expired", "approval_closed"):
                _refuse_start(aid, "expired" if code == "approval_expired" else "closed")
            raise refusal(409, DAILY_CAP_REACHED, "Today's spend cap does not have room for this run", daily=daily_view(), approval_id=aid)
        spend.run_id = str(run_id or "")
        return spend
    if spend_ledger.peek_status(aid, since=since)["state"] != "live":
        raise refusal(409, NEEDS_COST_APPROVAL, "The approved budget is used up or closed. Approve the cost again", reason="approval_not_live",
                      approval_id=aid)
    return spend


def admit(*, structure: Optional[dict[str, Any]] = None, query: str = "", mode: str = "", source: Any = None, permission: str = "full",
          origin: Any = None, resume_from: Any = None, platform_agent: Any = None, models: Any = None, run_id: Any = None,
          adapter_factory: Any = None, chat_session_id: Any = None, phase: str = "full", admitted: Any = None, **_ignored: Any) -> Any:
    """공개 앱 기본 시작 문(`app.state.run_admission`) — 서버의 종량 시작 길이 모두 지난다(Nebula N1 design §6.8). 거절은 `RunRefused` 이고 슬롯 예약 · 작업 공간 · 파일 쓰기보다
    먼저라 아무것도 남기지 않는다.

    `phase="check"` 는 확인뿐이다(`runs_api._launch` 가 작업 공간 예약 앞에서 스레드로 부른다 — `Admission` 을 돌려준다). `"start"` 는 그 `Admission` 을 받아 예약을 걸고 러너의
    문맥(`RunSpend`)을 돌려준다(`RunManager.start`). `"full"` 은 둘을 한 번에 한다(`_launch` 를 거치지 않는 길 — 루틴의 분 틱). 예외는 **그 호출이 실제로 쓰는 어댑터
    공장이 돈이 안 나간다고 스스로 밝힌 경우** 하나다(`non_spending_factory` - mock 인스턴스의 앱 공장은 `main.py` 가 밝힌다). Del 의 설계 턴 예외(`platform_agent` 꼬리표)는
    Nabla 실행기 위의 그 턴과 함께 D651 3단계에 걷었다 — 꼬리표는 받기만 하고 판정에 쓰지 않는다. Del 이 시작하는 스쿼드 run 도 이 문을 지난다.

    환경 변수(`NABLA_MOCK`)만으로는 면제하지 않는다(2회차 리뷰 P0): "mock 이면 돈이 나갈 수 없다" 는 앱 자신의 공장을 쓸 때만 서고, `RunManager.start(adapter_factory=…)` 로 주입된 호출별 전용
    공장(Hermes Routine 의 `HermesRoutineAdapter` - 실제 Hermes CLI 를 띄운다)은 mock 환경에서도 돈을 쓸 수 있다. 밝히지 않은 공장은 돈이 나가는 공장이다.

    확인 단계가 낸 면제(`EXEMPT`)는 **그 확인에 쓰인 공장**에 대한 것이다 - 시작 단계가 다른 공장으로 오면(위의 면제 판정이 이 호출의 공장으로 다시 서지 않으면) 그 면제를 믿지 않고
    처음부터 확인한다. 확인 때는 앱 공장, 시작 때는 주입된 공장인 호출이 앞의 면제를 물려받아 문을 비껴 가지 못하게 한다."""
    if non_spending_factory(adapter_factory):
        return EXEMPT if phase == "check" else None
    if phase == "start" and isinstance(admitted, Admission) and admitted.scope != "exempt":
        return _start(admitted, run_id)
    adm = _check(structure=structure or {}, source=source, origin=origin, resume_from=resume_from, models=models, run_id=run_id,
                 chat_session_id=chat_session_id)
    return adm if phase == "check" else _start(adm, run_id)


# ── 입구 대장 · 준비 상태 ────────────────────────────────────────────────
class Entrance:
    """종량 시작 길 하나의 줄. `path` 는 준비 상태의 칸(`tasks` · `runs` · `engine`, 없으면 빈 문자열), `door` 는 그 길을 막는 문의 종류, `sites` 는 이 줄이 덮는 모델 호출
    자리 `(파일, 함수)`(거버넌스 시험이 코드의 `build_adapter(` · 어댑터 `.call(` · `manager.start(` 호출부가 모두 어느 줄에 속하는지 잰다), `probe` 는 문이 **실제로 걸렸는지**를
    이 프로세스의 배선에서 읽는 자리 `(모듈, 속성)` 다."""

    def __init__(self, path: str, door: str, sites: tuple[tuple[str, str], ...], probe: Optional[tuple[str, str]], note: str):
        self.path, self.door, self.sites, self.probe, self.note = path, door, sites, probe, note


ENTRANCES: dict[str, Entrance] = {
    "task.submit": Entrance("tasks", "task", (("backend/tasks.py", "_submit"),), ("backend.tasks", "COST_DOOR"),
                            "MCP 위임 · 내장 연결 · Work Inbox 의 맡기기 - Task 의 문(승인 대기 Task 를 만든다)"),
    "task.follow_up": Entrance("tasks", "task", (("backend/tasks.py", "follow_up"),), ("backend.tasks", "COST_DOOR"), "후속 - `_submit` 을 지난다"),
    "task.request_run": Entrance("tasks", "task", (("backend/tasks.py", "request_run"),), ("backend.tasks", "COST_DOOR"),
                                 "personal 연결의 스쿼드 실행 요청(D472) - 쓰기 전에 같은 판정"),
    "task.report": Entrance("tasks", "task", (("backend/tasks.py", "delegate_from_report"),), ("backend.tasks", "COST_DOOR"),
                            "보고에서의 위임 - 사람의 누름이 승인이지만 종량이면 비용 승인을 따로 받는다"),
    "run.create": Entrance("runs", "seam", (("backend/runs_api.py", "_launch"), ("backend/run_manager.py", "__init__")), ("app.state", "run_admission"),
                           "POST /api/runs - Squad Run · Builder 시험 실행 · Del 이 시작한 스쿼드 · 노드 하나 run(봇 대화 · 공유 세션 · 위임 Task 의 Nabla 몫, "
                           "D651 3단계). `RunManager` 는 서버의 러너를 만드는 곳이고 그 `start` 가 문을 부른다"),
    "run.resume": Entrance("runs", "seam", (("backend/runs_api.py", "resume_run"),), ("app.state", "run_admission"), "서버 재개는 새 시작이다"),
    "run.terminal": Entrance("runs", "direct", (("backend/cli.py", "_execute"),), ("backend.spend_terminal", "COST_DOOR"),
                             "터미널에서 제자리로 도는 run - `nabla run` · `resume`, `--here` 이거나 Nabla 가 꺼진 `swarm run` · `evals run`(D842)"),
    "routine.tick": Entrance("", "seam", (("backend/automations/scheduler.py", "fire"),), ("app.state", "run_admission"),
                             "루틴 · 자동화의 분 틱 - `_launch` 를 거치지 않으므로 `RunManager.start` 안의 문이 마지막 방어선"),
    "node.chat": Entrance("", "direct", (("backend/node_chat.py", "_node_turn"),), ("backend.node_chat", "COST_DOOR"), "노드 대화 - 같은 판정을 직접 부른다"),
    "report.triage": Entrance("", "direct", (("backend/report_triage.py", "triage"),), ("backend.report_triage", "COST_DOOR"), "신고 거르기 - 구독만 허용한다"),
    "diagnostic.model": Entrance("", "diagnostic", (("backend/registry_api.py", "probe_model"), ("backend/spend_diagnostic.py", "run")), ("backend.registry_api", "COST_DOOR"),
                                 "모델 연결 시험 - 종량이면 브라우저 세션의 누름만"),
    "diagnostic.agent": Entrance("", "diagnostic", (("backend/harness_probe.py", "_probe_acp"),),
                                 ("backend.harness_probe", "COST_DOOR"), "Agents 의 Probe - 벤더 CLI 는 상한을 못 구하므로 구독 · 로컬만"),
    "runner.send": Entrance("", "runner", (("backend/executor/team_runner.py", "_invoke"),), ("backend.executor.team_runner", "SPEND_BOUNDARY"),
                            "러너의 유일한 `session.send` - 호출마다 실효 짝을 판정(폴백 · 풀의 실행 중 배정)"),
    "memory.embeddings": Entrance("", "source_closed", (("backend/memory/embeddings.py", "selection"),), ("backend.memory.embeddings", "CLOSE_PAID_PROVIDERS"),
                                  "기억의 임베딩 - 종량 · 모름 제공자는 소스에서 닫힌다(키워드로 떨어진다)"),
    "tool.local_model": Entrance("", "source_closed", (("backend/model_tools.py", "run"),), ("backend.model_tools", "COST_DOOR"),
                                 "로컬 모델 도구 - 이 PC 의 루프백 모델 서버만 부르고 키를 쓰지 않는다"),
    "tool.decision": Entrance("", "direct", (("backend/decision_tools.py", "run"),), ("backend.spend_decisions", "reserve_decision_cost"),
                              "Decision 도구 - 네 회사의 공통 하루 한도와 전체 하루 상한 안에서 요청별 최대 비용을 예약한다"),

    # 채팅 엔진(D648 · D649) - 엔진은 Node 에서 벤더 CLI 를 직접 띄우므로 그 모델 호출 자리는 이 저장소 밖이다. 엔진의 입구 넷은 모두 Nabla 의 엔진 비용 문
    # (`POST /api/connections/{conn_id}/engine/admit`)을 지나고, 이 줄은 그 판정(`spend_chat_engine.admit` - 결제 영역의 보호 경로)과 문이 걸렸는지 읽는 칸
    # (`chat_engine_api.COST_DOOR`)을 가리킨다. CLI 전송은 구독 · 허용, API 전송은 종량이고 상한 밖이라 거절이다(D649 2 - D320 은 엔진 턴에서만 그렇게 개정됐다)
    "engine.turn": Entrance("engine", "direct", (("backend/spend_chat_engine.py", "admit"),), ("backend.chat_engine_api", "COST_DOOR"),
                            "채팅 엔진의 턴 시작(재시작 · 충돌 뒤 이어가기 포함) · 진행 중 지시 · 세션 안 모델 전환 - 엔진이 시작 전에 이 문을 부른다(D649)"),
    "engine.text": Entrance("engine", "direct", (("backend/spend_chat_engine.py", "admit"),), ("backend.chat_engine_api", "COST_DOOR"),
                            "채팅 엔진의 글 생성(제목 · 커밋 · PR 문구) - 같은 문의 `text.generate` 입구다(D649)"),
}
#: 준비 상태의 칸 → 그 길의 **모든** 시작 문 줄. 한 줄이라도 대장에 없거나 걸리지 않았으면 그 칸은 거짓이다.
READINESS_ROWS = {
    "tasks": ("task.submit", "task.follow_up", "task.request_run", "task.report"),
    "runs": ("run.create", "run.resume", "run.terminal"),
    "routines": ("routine.tick",),
    "node_chat": ("node.chat",),
    "diagnostics": ("diagnostic.model", "diagnostic.agent"),
    "runner": ("runner.send",),
    "embeddings": ("memory.embeddings",),
    "engine": ("engine.turn", "engine.text"),
}
_APP: Any = None


def bind_app(app: Any) -> None:
    """이 프로세스의 (마지막에 만든) 앱 — `readiness()` 가 이음매를 읽는 곳."""
    global _APP
    _APP = app


def _installed(row: Entrance, app: Any) -> bool:
    if row.probe is None:
        return True
    where, name = row.probe
    if where == "app.state":
        return callable(getattr(getattr(app, "state", None), name, None))
    import importlib

    try:
        return getattr(importlib.import_module(where), name, None) not in (None, False)
    except Exception:  # noqa: BLE001 — 배선을 읽지 못하면 걸리지 않은 것이다
        return False


def readiness(app: Any = None) -> dict[str, bool]:
    """길마다 문이 걸렸는가 — **부를 때마다 이 프로세스의 실제 배선에서 계산**한다(저장하지 않고, 조각 이름으로 짐작해 상수를 박지도 않는다). 칸 하나는 `ENTRANCES` 에서 그 길의
    줄이 모두 있고 문이 걸려 있을 때만 참이다 - 줄 하나를 걷으면 그 길의 칸만 거짓이 된다. 계획된 CLI(CLI PRD §7.10)는 이 가운데 `tasks` · `runs` 둘을 읽을
    예정이고(Nabla 의 채팅 턴 칸은 그 입구와 함께 D651 3단계에 걷었다), 그 CLI 쪽은 아직 없다."""
    app = app if app is not None else _APP
    return {name: all(key in ENTRANCES and _installed(ENTRANCES[key], app) for key in keys) for name, keys in READINESS_ROWS.items()}


# ── 노드 대화의 문 ───────────────────────────────────────────────────────
def node_chat_door(*, run_id: str, node_id: str, spec: dict[str, Any], entry: dict[str, Any], factory: Any = None) -> dict[str, Any]:
    """노드 대화(`backend/node_chat.py`)의 비용 문 - 시작 이음매를 지나지 않고 어댑터 공장을 직접 부르는 입구라 같은 판정을 직접 부른다(Nebula N1 design §6.8). 스레드에서.

    `{action: "allow", guard}`(구독 · 로컬이면 guard 는 None, 종량이면 이 대화의 승인에 묶인 훅) 또는 `{action: "refused", code, status, message, payload}` 다. 승인은 대화마다
    (`node_chat` 범위 — run · 노드 · 견적에 묶임)이고 예산을 승인 때 통째로 예약하므로 같은 대화의 다음 메시지는 남은 몫을 쓴다.

    면제는 시작 문(`admit`)과 같은 근거 하나다 - **이 대화가 실제로 쓰는 공장의 자기 선언**(`non_spending_factory`). 환경 변수(`inert()`)로는 면제하지 않는다: 운영의 노드 대화는 앱의
    공장(mock 인스턴스면 선언이 있는 mock 공장)을 쓰지만 `manager` 가 없을 때의 기본은 실제 공장(`build_adapter`)이라, mock 환경이라는 사실만으로 그 갈래를 열어 둘 수 없다(2회차 리뷰 P0 의 같은 전제)."""
    if non_spending_factory(factory):
        return {"action": "allow", "guard": None}
    ref = spec.get("model") if isinstance(spec.get("model"), dict) else {}
    pair = make_pair(agent_id=spec.get("agent_ref") or "", harness=entry.get("id"), effort=spec.get("effort") or "",
                     model=effective_model(entry, ref.get("submodel"), own_setup=runs_own_setup(spec)))
    cls = classify_pair(pair, entry)
    if cls["class"] != METERED:
        return {"action": "allow", "guard": None}
    bound = bounded(pair, entry, basis=cls["basis"])
    if not bound["bounded"]:
        return {"action": "refused", "code": COST_BOUND_UNAVAILABLE, "status": 422,
                "message": f"Nabla cannot cap what this chat would spend ({bound['reason']}). {bound['fix']}",
                "payload": {"reason": bound["reason"], "fix": bound["fix"], "pair": pair}}
    kind = task_kind_of(entry, {})
    item = {"pair": pair, "role": "start", "node": node_id, "task_kind": kind, "class": METERED, "basis": cls["basis"],
            "entry_id": entry.get("id"), "bound": bound, "estimate": estimate(entry, pair, task_kind=kind)}
    key = f"{run_id}:{node_id}"
    fingerprint = fingerprint_of([item], "node_chat", key)
    approval = _find_approval("node_chat", key, "", fingerprint)
    decision = decide(items=[item], approval=approval, estimate_milli=int((item["estimate"] or {}).get("usd_milli") or 0), check_growth=False)
    if decision["action"] == "allow":
        since = since_day(approval) or None
        if spend_ledger.peek_status(approval["approval_id"], since=since)["state"] == "live":
            return {"action": "allow", "guard": _guard(approval, pair, entry)}
        decision = {"action": NEEDS_COST_APPROVAL, "reason": "approval_not_live"}
    if approval is None or decision.get("reason") in ("expired", "closed", "plan_changed", "approval_not_live"):
        if approval is not None and approval.get("state") == "pending":
            close_approval(approval["approval_id"], state="expired" if decision.get("reason") == "expired" else "withdrawn", reason=decision.get("reason", ""))
        approval = request_approval(scope="node_chat", key=key, fingerprint=fingerprint, items=[item], estimate_doc=plan_estimate([item]),
                                    chat_id=key, replaces=(approval or {}).get("approval_id", ""))
    return {"action": "refused", "code": NEEDS_COST_APPROVAL, "status": 202,
            "message": "This node chat uses a paid API. Approve the cost in Inbox, then send the message again",
            "payload": card_payload(approval)}


def _guard(approval: dict[str, Any], pair: dict[str, Any], entry: dict[str, Any]) -> Any:
    from backend.spend_guard import Guard

    return Guard(approval["approval_id"], pair, entry, since=since_day(approval) or None)


# ── 훑기 (Task 밖의 범위) ────────────────────────────────────────────────
def sweep(moment: Optional[datetime] = None, *, pending: bool = True) -> dict[str, int]:
    """Task 가 아닌 범위(run · 대화 · 노드 대화 · 진단)의 열린 승인을 정리한다(기동 때 한 번과 필요할 때). (1) 기한이 지난 것을 `expired` 로 닫고 남은 예약을 푼다 (2) 이 승인을 쓴 `run`
    범위의 run 이 이미 끝났는데(정산 전에 서버가 죽었다) 정산하지 않았으면 마무리한다 (3) 일회용 진단 승인이 마무리되지 않고 남았으면 닫는다. Task 범위는 `task_cost.sweep` 이다.
    `pending=False` 는 기한이 지난 **대기** 승인을 닫지 않는다 - 대기 승인은 돈을 쥐고 있지 않고(승인 목록이 '기한 지남' 으로 보인다) 닫는 것은 돈을 쥔 승인이다(목록을 읽는 김에 부른다)."""
    from backend import storage

    stats = {"expired": 0, "settled": 0, "closed": 0}
    now = moment or spend_ledger.now()
    for doc in list_approvals(states=OPEN_STATES, limit=1000):
        aid, scope = doc["approval_id"], doc.get("scope")
        if scope == "task" or (not pending and doc.get("state") == "pending"):
            continue
        try:
            if lapsed(doc, now):
                close_approval(aid, state="expired", reason="expired")
                stats["expired"] += 1
            elif scope == "run" and doc.get("run_id") and doc.get("state") == "approved":
                run_id = doc["run_id"]
                run = storage.get_run(run_id) if storage.valid_run_id(run_id) else None
                if isinstance(run, dict) and run.get("status") in storage.DONE_RUN_STATUSES:
                    settle_approval(aid, calls=run.get("call_executions") if isinstance(run.get("call_executions"), list) else None)
                    stats["settled"] += 1
            elif scope == "diagnostic":
                created = parse_stamp(doc.get("created_at"))
                if created is not None and (now - created).total_seconds() > 600:
                    settle_approval(aid)
                    stats["closed"] += 1
        except Exception:  # noqa: BLE001 - 한 건의 실패가 훑기를 멈추면 안 된다
            continue
    return stats
