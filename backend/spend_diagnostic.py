"""진단과 측정 모드 — 증거 표를 비운 채 출하하는 비용 문이 "증거 없는 짝에는 보내지 않는다" 의 유일한 예외를 여는 자리 (Nebula N1 design §6.3 「재는 길」).

- **일반 진단**(모델 연결 시험 · Agents 의 Probe)은 `bounded` 인 짝에만 나간다. 누르기 전의 창이 짝 · 고정 요청 · 견적 · 예약액(그 요청의 최악 비용) · 그날의 남은 몫을 보이고, **브라우저
  세션의 누름이 그 승인**이다. 토큰 · 연결은 거절이고, 상한을 구할 수 없으면 거절이다. 구독 · 로컬 짝은 지금 그대로다(누름 없음).
- **측정 모드**는 (a) 전송 자리와 (b) 단가가 있고 (c) 출력 상한 증거만 없는 짝에만 열린다. 고정 요청 하나(상한을 넘기도록 유도하는 짧은 프롬프트 · 작은 출력 상한)를 누를 때마다 한 번 보낸다.
  예약액은 상한이 지켜진다고 가정하지 않는다 - 입력 상한 × 입력 단가 + **그 모델의 문맥 창 전체** × 출력 단가에 피크 배수의 최댓값을 곱한 값이다(추론 토큰도 문맥 창 안이다). 문맥 창은
  카탈로그가 벤더 문서에서 확인해 둔 값(출처 주소 · 읽은 날 함께)으로 채워 보이고(`known_window`), 카탈로그가 모르는 모델이면 사람이 옮겨 적는다 - 값이 없으면 측정도 거절이다. 사람이 적은
  값이 언제나 이긴다. 예약액이 그날의 남은 몫보다 크면 누를 수 없다.
- **결과는 어댑터의 실패 판정이 아니라 전송 자리의 원시 값으로 판정한다.** 측정이 바라는 응답(출력 상한에서 끊긴 응답)은 어댑터가 D116 의 실패로 바꾸는 바로 그 응답이다. 그래서 `ok` · `error` 는
  읽지 않고, 훅의 정산이 어댑터가 실패로 바꾸기 전에 장부의 `request.settle` 줄에 적은 끝 사유 · 원시 사용량을 읽는다. 후보는 넷이 모두 참일 때뿐이다 - HTTP 200 이고 본문을 읽었다 · 끝 사유가
  상한 도달(`length` · `max_tokens`)이다 · 과금하는 출력 칸(추론 포함)의 값이 있다 · 그 값이 요청에 실은 상한 이하다. 후보 행은 저절로 증거 표에 들지 않는다 - 사람이 창의 Save 를
  눌러야 든다(D835, `POST /api/spend/bounds`). 화면은 행이 아니라 이 서버가 준 번호를 보내고, 표에는 여기 기억해 둔 행이 그대로 든다(`measured`).
"""
from __future__ import annotations

import copy
import logging
import re
import uuid
from collections import deque
from datetime import date
from typing import Any, Optional

from backend import harness_acp, spend_gate, spend_guard, spend_ledger

_log = logging.getLogger("nabla.spend")

GENERAL_PROMPT = "Reply with the single word: OK"
#: 상한을 넘기도록 유도하는 짧은 프롬프트 - 작은 출력 상한(`MEASURE_CAP`)에서 끊기는 응답을 바란다
MEASURE_PROMPT = "Write an extremely long, detailed essay about the history of the number zero. Do not stop early."
MEASURE_CAP = 16
GENERAL_TIMEOUT = 90.0
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: 방금 잰 후보 행 (번호, 행) — 이 프로세스의 메모리에만 있다. 서버가 다시 켜지면 잊고, 넘치면 오래된 것부터 잊는다(그때는 다시 잰다)
_MEASURED: deque[tuple[str, dict[str, Any]]] = deque(maxlen=32)


def pair_for_entry(entry: dict[str, Any]) -> dict[str, str]:
    """등록 폼의 엔트리 하나의 짝 - 에이전트 없이 하네스(엔트리)와 기본 모델이다."""
    return spend_gate.make_pair(agent_id="", harness=entry.get("id"), model=spend_gate.effective_model(entry), effort="")


def _body(entry: dict[str, Any], pair: dict[str, Any], prompt: str, cap: int) -> dict[str, Any]:
    """훅이 예약 계산에 쓸 본문의 모양 - 어댑터가 실제로 보낼 본문과 같은 메시지 · 상한 칸이다."""
    harness = harness_acp.of_entry(entry)
    return {"model": pair["model"], "messages": [{"role": "user", "content": prompt}], spend_gate.cap_field_of(entry): cap,
            **(harness.thinks if harness is not None else {})}


def clean_context_window(value: Any) -> Optional[dict[str, Any]]:
    """사람이 벤더 문서에서 옮겨 적은 문맥 창 - `{tokens, source_url, read_on}`. 꼴이 틀리면 None(측정도 거절이다)."""
    if not isinstance(value, dict):
        return None
    tokens, url, read_on = value.get("tokens"), str(value.get("source_url") or "").strip(), str(value.get("read_on") or "").strip()
    if not (isinstance(tokens, int) and not isinstance(tokens, bool) and 0 < tokens <= 100_000_000):
        return None
    if not url.startswith("https://") or len(url) > 500 or not _DAY.fullmatch(read_on):
        return None
    try:
        date.fromisoformat(read_on)
    except ValueError:
        return None
    return {"tokens": tokens, "source_url": url, "read_on": read_on}


def known_window(pair: dict[str, Any]) -> Optional[dict[str, Any]]:
    """카탈로그가 그 모델의 문맥 창을 출처와 함께 확인해 두었으면 그 값 - 사람이 벤더 문서에서 옮겨 적는 것과 같은 꼴이다. 요청이 실은 행이 아니라 이 서버의 카탈로그에서 읽고,
    확인하지 못했다고 적힌 값이나 사용자가 등록한 끝점의 값은 쓰지 않는다."""
    from backend import model_catalog

    combo = next((c for c in model_catalog.load().row_combos(pair["harness"]) if c["model"] == pair["model"]), None)
    if combo is None or combo["origin"] != "builtin" or "context" in combo["unverified"]:
        return None
    return clean_context_window({"tokens": combo["context"], "source_url": next(iter(combo["sources"]), ""), "read_on": combo["verified"]})


def _first_on(entry: dict[str, Any]) -> Optional[str]:
    """그 모델 행으로 도는 에이전트 가운데 앞에 설 하나의 id."""
    from backend import roster

    same = [doc for doc in roster.list_agents() if (doc.get("engine") or {}).get("model_id") == entry.get("id")]
    return min(same, key=roster.is_specialized)["id"] if same else None


def measures(doc: dict[str, Any], entry: Optional[dict[str, Any]], pair: dict[str, Any], cls: dict[str, str]) -> list[dict[str, Any]]:
    """Settings › Spend 의 측정 목록에 이 에이전트의 몫으로 서는 모델 `[{model, name, measured}]`. 비었으면 잴 것이 없다: Nabla 가 요청을 직접 보내지 않는 CLI 와 구독 · 로컬이다.

    API 에이전트는 제 모델 하나다. 표의 하네스(DeepSeek, D880)는 고를 수 있는 모델마다 한 줄이고 `name` 이 그 이름이다. 증거는 에이전트가 아니라 모델의 것이라 그 하네스의 에이전트 하나에만
    세운다 - 지은 에이전트보다 기본 에이전트가 먼저다."""
    if not isinstance(entry, dict) or cls["class"] != spend_gate.METERED:
        return []
    if harness_acp.of_entry(entry) is None:
        names: dict[str, Optional[str]] = {pair["model"]: None} if cls["basis"] == "api_row" else {}
    elif doc.get("id") != _first_on(entry):
        names = {}
    else:
        labels = entry.get("submodel_labels") or {}
        names = {model: str(labels.get(model) or model) for model in entry.get("submodels") or []}
    rows = spend_gate.load_bounds() if names else []
    return [{"model": model, "name": name, "measured": spend_gate.bounded({**pair, "model": model}, entry, rows=rows)["bounded"]} for model, name in names.items()]


def describe(entry: dict[str, Any], pair: dict[str, Any], mode: str, context_window: Optional[dict[str, Any]]) -> dict[str, Any]:
    """누르기 전의 창이 보이는 것 - 짝 · 고정 요청 · 견적 · 예약액 · 그날의 남은 몫. 측정 모드에서 문맥 창이 없으면 예약액은 None 이다(누를 수 없다)."""
    day = spend_ledger.today_summary()
    measure = mode == "measure"
    cap = MEASURE_CAP if measure else spend_gate.output_cap_of(entry)
    prompt = MEASURE_PROMPT if measure else GENERAL_PROMPT
    guard = spend_guard.Guard("", pair, entry, output_cap=cap, reserve_output=(context_window or {}).get("tokens") if measure else None)
    reservation = guard.bound(_body(entry, pair, prompt, cap)) if (not measure or context_window) else None
    estimate = spend_gate.estimate(entry, pair, task_kind="general", max_seconds=60)
    quick = None if estimate is None else spend_ledger.milli_ceil((30 / 1e6 * guard.rate_in + 10 / 1e6 * guard.rate_out) * guard.multiplier)
    return {"mode": mode, "pair": pair, "request": {"prompt": prompt, "output_cap": cap, "cap_field": spend_gate.cap_field_of(entry)},
            "estimate_usd_milli": quick, "reservation_usd_milli": reservation,
            "remaining_usd_milli": day["remaining_usd_milli"], "daily": spend_gate.daily_view(),
            "needs_context_window": measure and context_window is None,
            "can_press": reservation is not None and reservation <= day["remaining_usd_milli"],
            "context_window": context_window}


def door(entry: dict[str, Any], press: Any, is_session: bool) -> Optional[dict[str, Any]]:
    """모델 연결 시험(Add model)의 비용 문 - 스레드에서. 구독 · 로컬이면 None, 지금 그대로 시험한다. 종량 · 모름이면 응답 dict 를 돌려주고 호출하지 않는다 -
    상한을 구할 수 없으면 거절, 누름이 없으면 창의 자료(`cost`), 누름이 있으면 한 번 보내고 결과. 누름은 브라우저 세션일 때만 받는다 - 토큰 · 연결은 403 이다.

    **mock 인스턴스(`NABLA_MOCK`)도 예외가 아니다.** 이 길은 앱의 어댑터 공장이 아니라 `build_adapter(entry)` 로 실제 어댑터를 직접 만들어 부르므로 "mock 이면 돈이 나갈 수 없다" 는 전제가
    서지 않는다 - 환경 변수만으로 문을 비키면 mock 서버에서도 승인 · 상한 · 증거 검사 없이 유료 요청이 나간다. 시험의 봉인은 이 문을 건너뛰는 것이 아니라 라우트의 이음매(`registry_api.COST_DOOR`)를 끈다."""
    pair = pair_for_entry(entry)
    cls = spend_gate.billing_class(pair, entry)
    if cls["class"] != spend_gate.METERED:
        return None
    got = spend_gate.bounded(pair, entry)
    if got["bounded"]:
        mode = "general"
    elif got["reason"] == "output_cap":
        mode = "measure"
    else:
        return {"ok": False, "stage": "cost", "code": spend_gate.COST_BOUND_UNAVAILABLE, "reason": got["reason"], "fix": got["fix"],
                "error": f"Nabla cannot cap what this connection test would spend ({got['reason']}). {got['fix']}"}
    typed = press.get("context_window") if isinstance(press, dict) else None
    window = known_window(pair) if typed is None and mode == "measure" else clean_context_window(typed)
    shown = describe(entry, pair, mode, window)
    if not isinstance(press, dict) or not press.get("confirm"):
        return {"ok": False, "stage": "cost", "code": spend_gate.NEEDS_COST_APPROVAL, "needs": "cost_press", "cost": shown,
                "error": "This connection test calls a paid API. Review the cost and press Run to confirm"}
    if not is_session:
        from backend.api_auth import HumanRequired

        raise HumanRequired(403, "session", "Only a browser session in the Nabla web app can confirm a paid test")
    if shown["reservation_usd_milli"] is None:
        return {"ok": False, "stage": "cost", "code": "context_window_required", "cost": shown,
                "error": "Enter this model's context window from the vendor documentation (value, source URL and the day you read it)"}
    if press.get("reservation_usd_milli") != shown["reservation_usd_milli"]:
        return {"ok": False, "stage": "cost", "code": "stale", "cost": shown, "error": "The cost changed since this window opened. Review it and press again"}
    if not shown["can_press"]:
        return {"ok": False, "stage": "cost", "code": spend_gate.DAILY_CAP_REACHED, "cost": shown,
                "error": "Today's spend cap does not have room for this test"}
    return {"press": True, "mode": mode, "pair": pair, "window": window, "shown": shown, "class": cls}


async def run(entry: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """눌린 시험 하나를 보낸다 - 일회용 `diagnostic` 승인을 만들고(예약액 전부를 승인 층에 건다) 훅을 단 어댑터로 한 번 부르고 정산한다. 측정 모드면 정산 줄을 읽어 후보를 판정한다."""
    import asyncio

    from backend.executor.adapters import build_adapter
    from backend.executor.adapters.isolation import scratch_workspace

    pair, mode, shown = plan["pair"], plan["mode"], plan["shown"]
    measure = mode == "measure"
    reservation = int(shown["reservation_usd_milli"])
    item = {"pair": pair, "role": "start", "basis": plan["class"]["basis"], "class": spend_gate.METERED, "bound": {"bounded": True},
            "estimate": {"usd_milli": reservation}}
    doc = spend_gate.new_approval(scope="diagnostic", owner=uuid.uuid4().hex, fingerprint=spend_gate.sha("diagnostic", pair, mode),
                                  items=[item], estimate_doc={"usd_milli": reservation}, approved_milli=reservation)
    doc.update(state="approved", decided_at=spend_gate._stamp(spend_ledger.now()))
    stored, _ = await asyncio.to_thread(spend_gate.create_approval, doc)
    aid = stored["approval_id"]
    since = spend_gate.since_day(stored) or None
    reserved = await asyncio.to_thread(spend_ledger.approve_reserve, aid, reservation, since=since)
    if not reserved.get("ok"):
        await asyncio.to_thread(spend_gate.close_approval, aid, state="withdrawn", reason="daily_cap")
        return {"ok": False, "stage": "cost", "code": spend_gate.DAILY_CAP_REACHED, "error": "Today's spend cap does not have room for this test",
                "cost": shown}
    window = plan.get("window")
    # 상한을 스스로 든 훅은 "창에 보인 요청 하나" 라는 말이다 - 하네스의 어댑터는 그것을 보고 프로그램을 띄우지 않고 그 요청만 보낸다
    guard = spend_guard.Guard(aid, pair, entry, since=since, output_cap=shown["request"]["output_cap"],
                              reserve_output=window["tokens"] if measure and window else None)
    node = {"id": "probe", "model": {"id": entry.get("id")}, "role_prompt": "Be brief.", "output_contract": "prose", "_spend_guard": guard}
    prompt = MEASURE_PROMPT if measure else GENERAL_PROMPT
    result: Optional[Any] = None
    error: Optional[str] = None
    try:
        adapter = build_adapter(entry)
        with scratch_workspace("model-probe") as ws:
            result = await adapter.call(prompt, node, ws, timeout=GENERAL_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - 시험 실패가 서버를 죽이면 안 된다
        error = f"{type(exc).__name__}: {exc}"
    finally:
        await asyncio.to_thread(spend_gate.settle_approval, aid)
    spent = await asyncio.to_thread(_spent, aid, since)
    out: dict[str, Any] = {"ok": bool(result and result.ok), "stage": "measure" if measure else "call", "error": error or (result.error if result else None),
                           "text": ((result.text if result else "") or "")[:400], "seconds": round(result.duration, 2) if result else 0.0,
                           "cost": {**shown, "spent_usd_milli": spent}}
    if measure:
        out["measurement"] = await asyncio.to_thread(judge, entry, pair, guard, window)
        if out["measurement"]["candidate"]:
            out["measurement"]["id"] = _remember(out["measurement"]["candidate"])
    return out


def _remember(row: dict[str, Any]) -> str:
    """후보 행을 기억하고 그 번호를 준다 - 저장(`POST /api/spend/bounds`)은 이 번호만 받는다. 그래서 화면이 고친 행은 표에 들 길이 없다."""
    ident = uuid.uuid4().hex
    _MEASURED.append((ident, copy.deepcopy(row)))
    return ident


def measured(ident: str) -> Optional[dict[str, Any]]:
    """이 서버가 잰 후보 행 - 모르는 번호면 None. 저장한 뒤에도 남아 있어 같은 번호로 다시 눌러도 같은 행이다."""
    return next((copy.deepcopy(row) for known, row in list(_MEASURED) if known == ident), None)


def agent_refusal(doc: dict[str, Any], entry: Optional[dict[str, Any]]) -> Optional[str]:
    """Agents 의 Probe 가 이 에이전트를 부르기 전의 비용 문 - 스레드에서. 벤더 CLI 를 실제로 부르는 시험이라(통과하는 후보마다 모델이 한 번 답한다) 구독 · 로컬이 아니면 거절 문장을 돌려준다.
    벤더 CLI 는 한 호출의 지출 상한을 구할 수 없으므로(`bounded` 의 `transport`) 승인으로도 열리지 않는다 - 고치는 길은 구독 증거(공식 로그인 상태)나 사람의 과금 선언이다.
    `door` 와 같은 까닭으로 mock 인스턴스에서도 비키지 않는다(Probe 는 앱의 어댑터 공장이 아니라 실제 벤더 CLI 를 직접 띄운다).

    **모델 행이 없는 등록도 같은 판정을 받는다**(2회차 리뷰 P0). `runtime: cli` 에 `engine.command` · `engine.args` 만 있는 등록은 `roster.model_entry` 가 정상적으로 None 인데, 증거(공식 로그인 상태 ·
    사람의 과금 선언)는 행이 아니라 에이전트 id 와 실행 선언에서 모이므로 행이 없어도 모인다. 모으지 못하면 모름이라 종량이고 CLI 는 상한을 구할 수 없다(`transport`) - 행이 없다는 사실은 무료라는
    증거가 아니다. 예외는 띄울 명령이 아예 없는 등록 하나뿐이다: Probe 가 곧 "declares no command" 로 끝나므로 아무것도 실행되지 않는다."""
    from backend import roster

    if entry is None and not roster.command_of(doc):
        return None
    row = entry if isinstance(entry, dict) else {}
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    pair = spend_gate.make_pair(agent_id=doc.get("id"), harness=row.get("id") or engine.get("command") or doc.get("id"),
                                model=spend_gate.effective_model(row, engine.get("submodel"), own_setup=True), effort=harness.get("effort"))      # Probe 는 모델을 고르지 않는다
    cls = spend_gate.classify_pair(pair, row)
    if cls["class"] != spend_gate.METERED:
        return None
    if cls["basis"] == "unknown":
        return f"Nabla does not know how {doc.get('name') or doc.get('id')} is billed, so it did not run this check. {spend_gate.FIX['unknown']}"
    got = spend_gate.bounded(pair, row)
    if got["bounded"]:                      # 출력 상한을 잰 하네스(DeepSeek) - 팀에서는 승인 아래에서 돌지만, 이 시험은 그 문을 지나지 않고 프로그램을 바로 띄운다
        return f"Nabla won't run this probe because it would start {doc.get('name') or doc.get('id')} without a cost approval."
    return (f"Nabla won't run this probe: the agent's billing is not known to be a subscription ({cls['basis']}) and its cost can't be capped "
            f"({got['reason']}). Sign in with a subscription account, or declare this agent's billing in Settings › Spend.")


def _spent(approval_id: str, since: Optional[str]) -> int:
    with spend_ledger.locked():
        return int(spend_ledger.approval_spend(approval_id, since=since)["spent"])


def judge(entry: dict[str, Any], pair: dict[str, Any], guard: spend_guard.Guard, window: Optional[dict[str, Any]]) -> dict[str, Any]:
    """측정 결과의 판정 - 어댑터의 `ok` · `error` 를 읽지 않고 장부의 `request.settle` 줄(전송 자리에서 어댑터가 응답을 실패로 바꾸기 전에 적은 원시 끝 사유 · 사용량)을 읽는다.
    후보는 넷이 모두 참일 때뿐이다. 그 밖(전송 · HTTP · 파싱 실패, 사용량 없음 · 불완전, 다른 끝 사유, 상한 초과)은 후보가 아니고 `inconclusive` 에 까닭이 있다."""
    reservations = guard.reservations
    if not reservations:
        return {"candidate": None, "inconclusive": "nothing_sent"}
    last = reservations[-1]
    view = spend_ledger.request_view(last.request_ref, last.day)
    if view is None or not view["settled"]:
        return {"candidate": None, "inconclusive": "no_settlement"}
    if view["unknown"] or view["released"]:
        return {"candidate": None, "inconclusive": "failed_or_unreadable"}       # 전송 · HTTP · 파싱 실패, 사용량을 읽지 못함 - 예약액을 쓴 것으로 센다
    finish, usage = view["finish"], view["usage"]
    if finish not in spend_gate.CAP_STOPS:
        return {"candidate": None, "inconclusive": "stopped_before_the_cap", "finish_reason": finish}
    fmt = guard.fmt
    field = spend_guard.BILLED_OUTPUT_FIELD.get(fmt)
    billed = usage.get(field) if field else None
    if not isinstance(billed, int) or isinstance(billed, bool):
        return {"candidate": None, "inconclusive": "no_billed_output_field", "finish_reason": finish}
    cap = guard.output_cap or MEASURE_CAP
    if billed > cap:
        return {"candidate": None, "inconclusive": "over_the_cap", "finish_reason": finish, "usage": usage, "output_cap": cap,
                "note": "The vendor billed more output than the cap that was sent. This model is not bounded"}
    if window is None:
        return {"candidate": None, "inconclusive": "no_context_window"}
    row = {"pair": {"harness": pair["harness"], "model": pair["model"], "effort": pair.get("effort") or "*"},
           "measured_on": spend_ledger.day_of(spend_ledger.now()),
           "api_version": f"{fmt} {str(harness_acp.api_of(entry).get('base_url') or '').rstrip('/')}"[:120],
           "method": "one request with a small output cap; billed output tokens read from the raw usage at the send site",
           "output_cap": cap, "cap_field": guard.cap_field, "finish_reason": finish, "usage_field": field, "usage": usage,
           "context_window": window, "result": "capped"}
    return {"candidate": row if spend_gate.row_valid(row) else None, "inconclusive": "" if spend_gate.row_valid(row) else "row_invalid",
            "finish_reason": finish, "usage": usage}
