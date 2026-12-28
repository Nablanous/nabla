"""에이전트 카드의 상태 점(D198) — 지금 실제 일을 맡길 수 있는가를 **모델 호출 없이** 세 갈래로 말한다.

| state | 점 | 뜻 | 근거 |
|---|---|---|---|
| `ready` | 초록 | 깔렸고 로그인됐고 가벼운 공식 확인이 통과했다(또는 마지막 턴이 성공했다) | 공식 상태 명령 · `auth_probe` · 마지막 Chat 턴 |
| `failing` | 빨강 | 깔렸거나 연결은 됐지만 실제 대화가 실패한다 | 사용 한도 · 마지막 턴 실패 · 마지막 Probe 실패 |
| `offline` | 회색 | 연결이 안 됐다(또는 아직 확인할 근거가 없다) | 안 깔림 · 로그인 안 됨 · 키 없음 · 엔드포인트 없음 · 근거 없음 |

근거는 전부 이미 있는 캐시다 — 공식 상태 명령(`accounts.identity` 의 stamp + TTL 캐시), `availability` 의 auth_probe 캐시,
매니페스트의 `last_probe`(사람이 누른 Probe 의 결과 — 여기서 Probe 를 돌리지 않는다), 실행 목록(`storage.list_runs`)의 Chat 턴,
채팅 엔진 목록이 보고한 instance 상태.
실패와 성공이 둘 다 있으면 **더 늦은 쪽**이 이긴다. 로그인 실패는 그 뒤에 자격 파일이 바뀌었으면(다시 로그인) 지난 일로 본다.
이유 문구는 사람이 읽는 영어 한 줄이다(화면의 툴팁). CLI 출력 · 오류 원문은 싣지 않고 분류한 낱말만 싣는다.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any, Optional

READY, FAILING, OFFLINE = "ready", "failing", "offline"
_OK_RUNS = frozenset({"ok", "completed"})
_FAILED_RUNS = frozenset({"failed", "error", "timeout", "parse_error"})
# 분류 낱말 — 오류 원문은 화면에 싣지 않는다
_AUTH_WORDS = re.compile(r"\b(401|403)\b|unauthori[sz]ed|not (?:logged|signed) in|log ?in again|sign ?in again|"
                         r"re-?login|auth(?:entication)? (?:failed|expired|required)|token expired|invalid api key|"
                         r"credential", re.I)
_TIMEOUT_WORDS = re.compile(r"time ?out|timed out", re.I)
_reasons_lock = Lock()
_reasons: dict[str, str] = {}          # run_id → 분류된 실패 이유(끝난 run 은 바뀌지 않는다)


def _ago(at: Optional[str]) -> str:
    when = _parse(at)
    if when is None:
        return ""
    secs = max(0, int((datetime.now() - when).total_seconds()))
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{secs // 60}m ago"
    if secs < 172800:
        return f"{secs // 3600}h ago"
    return f"{secs // 86400}d ago"


def _parse(at: Any) -> Optional[datetime]:
    if not isinstance(at, str) or not at:
        return None
    try:
        when = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return None
    # 기록은 로컬 시각(naive)이 대부분이다. 시간대가 붙은 것은 로컬로 옮겨 같은 축에서 비교한다.
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


def _later(a: Optional[str], b: Optional[str]) -> bool:
    """a 가 b 보다 늦은가. 시각을 모르는 쪽은 진다."""
    ta, tb = _parse(a), _parse(b)
    if ta is None:
        return False
    return tb is None or ta > tb


def _classify(text: Any) -> str:
    text = str(text or "")
    if _AUTH_WORDS.search(text):
        return "sign-in rejected or expired"
    if _TIMEOUT_WORDS.search(text):
        return "timed out"
    return "error"


def _run_failure(run: dict[str, Any]) -> str:
    """실패한 Chat 턴의 분류 — 사용 한도는 목록 줄에 있고, 나머지는 그 run 의 마지막 실패 기록에서 낱말만 본다."""
    from backend import storage

    if isinstance(run.get("usage_limit"), dict):
        return "usage limit reached"
    rid = str(run.get("run_id") or "")
    with _reasons_lock:
        hit = _reasons.get(rid)
    if hit:
        return hit
    reason = "error"
    try:
        doc = storage.get_run(rid) if rid else None
        records = (doc or {}).get("node_executions") or []
        failed = [r for r in records if isinstance(r, dict) and r.get("status") not in ("ok", None)]
        if failed:
            reason = _classify(failed[-1].get("error"))
        elif str(run.get("status")) == "timeout":
            reason = "timed out"
    except Exception:  # noqa: BLE001 — 한 run 의 손상이 카드 상태를 막지 않는다
        pass
    with _reasons_lock:
        if len(_reasons) > 512:
            _reasons.clear()
        _reasons[rid] = reason
    return reason


def last_chat_run(agent_id: str, runs: Optional[list[dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    """이 에이전트의 마지막 끝난 Chat 턴 — `{ok, at, run_id, reason}`. 멈춘 run · 예산 중단은 근거가 아니라 건너뛴다.

    Chat 의 에이전트 대화는 `agent_<id>`(runs_api._agent_solo_structure), 옛 단일 모드는 `single_<id>` 구조로 남는다.
    """
    from backend import storage

    safe = re.sub(r"[^A-Za-z0-9가-힣_\-.]", "-", agent_id)[:60] or "agent"
    ids = {f"agent_{safe}", f"single_{agent_id}"}
    try:
        rows = runs if runs is not None else storage.recent_runs()
    except Exception:  # noqa: BLE001
        return None
    for run in rows[:storage.RECENT_RUNS]:
        if not isinstance(run, dict) or run.get("structure_id") not in ids:
            continue
        status = str(run.get("status") or "")
        if status in _OK_RUNS:
            return {"ok": True, "at": run.get("timestamp"), "run_id": run.get("run_id"), "reason": None}
        if status in _FAILED_RUNS:
            return {"ok": False, "at": run.get("timestamp"), "run_id": run.get("run_id"), "reason": _run_failure(run)}
    return None


def _probe(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    probe = doc.get("last_probe")
    if not isinstance(probe, dict) or not isinstance(probe.get("ok"), bool):
        return None
    warnings = probe.get("warnings") if isinstance(probe.get("warnings"), list) else []
    why = next((str(w) for w in warnings if isinstance(w, str) and w.strip()), "")
    reason = "usage limit reached" if probe.get("status") == "usage_limited" else _classify(why) if why else "error"
    return {"ok": probe["ok"], "at": probe.get("at"), "reason": None if probe["ok"] else reason}


def _auth_changed_at(doc: dict[str, Any]) -> Optional[str]:
    """자격 파일이 마지막으로 바뀐 시각 — stat 만 한다(열지 않는다). 로그인 실패 뒤의 재로그인을 알아보는 데 쓴다."""
    from backend.accounts import identity

    found = identity.target(doc)
    if not found:
        return None
    vendor, folder = found
    base = Path(folder) if folder else identity._default_folder(vendor)
    try:
        st = (base / identity._STAMP_FILE[vendor]).stat()
    except OSError:
        return None
    return datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")


def _engine_evidence(doc: dict[str, Any], official: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    from backend import chat_engines

    feedback = chat_engines.instance_feedback(doc)
    if feedback is None:
        return None
    at = feedback["checkedAt"]
    if _parse(at) is None:
        return None
    if feedback["status"] in ("disabled", "unknown"):
        return None
    if feedback["installed"] and feedback["auth"] == "unauthenticated":
        if official and _later(official.get("checked_at"), at):
            return None
        return {"ok": False, "at": at, "reason": "sign-in rejected or expired", "offline": True}
    if feedback["status"] == "error":
        return {"ok": False, "at": at, "reason": "error"}
    # 키로 도는 하네스(DeepSeek)는 로그인 상태를 알리지 않는다 - 엔진이 저장한 키로 띄워 열었다는 것이 근거다
    keyed = feedback["kind"] == "harness" and feedback["auth"] == "unknown"
    if feedback["status"] == "ready" and feedback["installed"] and (keyed or feedback["auth"] == "authenticated"):
        return {"ok": True, "at": at, "reason": None, "keyed": keyed}
    return None


def _local_model(doc: dict[str, Any], entry: dict[str, Any]) -> Optional[tuple[Optional[bool], str]]:
    """이 PC 의 모델로 도는 편이면 `(그 모델을 지금 쓸 수 있는가, 아닌 까닭)`, 아니면 None. 팀 실행의 준비 판정과 같은 물음이다 - 서버에 모델 목록만 묻고 모델은
    부르지 않으므로, 끝점이 원격인 편과 달리 첫 대화를 기다리지 않고 안다. 답이 늦으면 모름이다(None)."""
    from backend import agent_status, availability, local_models

    if not agent_status.on_this_computer(doc, entry):
        return None
    engine, api = doc.get("engine") or {}, entry.get("api") or {}
    url, name = engine.get("base_url") or api.get("base_url"), engine.get("submodel") or api.get("model")
    present, why, _detail = local_models.installed_model_check(url, name, weights_digest=api.get("weights_digest"), timeout=2.0)
    if present is None and not availability._probe_port(url):
        return False, f"{local_models.server_label(url)} isn't running. Start it and try again."
    return (None if why == local_models.LABS_TIMEOUT else present), why


def readiness(doc: dict[str, Any], status: dict[str, Any], *, official: Optional[dict[str, Any]] = None,
              runs: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """카드의 점 하나 — `{state, reason, source, at}`. `status` 는 `roster_api.agent_status` 가 만든 칸들이다."""
    from backend import availability, harness_catalog, model_catalog, roster

    runtime = doc.get("runtime")
    http = runtime in roster.HTTP_RUNTIMES
    entry = roster.model_entry(doc) or {}

    def out(state: str, reason: str, source: str, at: Optional[str] = None) -> dict[str, Any]:
        return {"state": state, "reason": reason, "source": source, "at": at}

    # ── 연결이 안 됐다(회색) ──
    if (status.get("snapshot") or {}).get("model_disabled") is True:
        return {**out(OFFLINE, "Model disabled — review and enable it before running", "model"),
                "reason_code": "model_disabled"}
    if ended := availability.agent_ended_model(doc, entry):
        # 설치 · 로그인 · 키를 마련해도 돌지 않는다 - 풀 수 없는 일을 먼저 시키지 않는다
        return {**out(OFFLINE, f"This agent's model, {ended[0]}, ended on {ended[1].isoformat()}.", "model"), "reason_code": "model_ended"}
    if status.get("installed") is False:
        return out(OFFLINE, "Not installed on this computer", "install")
    if http:
        api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
        if not ((doc.get("engine") or {}).get("base_url") or api.get("base_url")):
            return out(OFFLINE, "No endpoint configured", "endpoint")
    model_here, why_not = _local_model(doc, entry) or (None, "")
    if model_here is False:
        return {**out(OFFLINE, why_not, "model"), "reason_code": "model_unavailable"}
    if status.get("key") == "missing":
        return out(OFFLINE, f"API key missing{' (' + str(status['key_name']) + ')' if status.get('key_name') else ''}", "key")
    if status.get("key") == "needed":
        return out(OFFLINE, "No API key name configured", "key")
    if status.get("uniqueness_verified") is False:
        return out(OFFLINE, "Checking sign-in", "check")
    if status.get("duplicate_of"):
        return out(OFFLINE, "Already connected", "check")
    if status.get("logged_in") is False:
        auth = (status.get("snapshot") or {}).get("auth") or {}
        if auth.get("source") == "endpoint_key":
            # 끝점의 에이전트는 로그인이 아니라 키 변수로 돈다 - 로그인하라는 말은 풀 수 없는 일을 시킨다
            name = (model_catalog.endpoint_of(entry) or {}).get("api_key_env")
            return out(OFFLINE, f"API key missing{f' ({name})' if name else ''}", "key")
        if auth.get("source") == "harness_key":
            return out(OFFLINE, "API key missing. Add it in Agent Hub › Providers.", "key")
        if auth.get("source") == "server":
            return out(OFFLINE, "This sign-in has ended. Sign in again.", "login", auth.get("checked_at"))
        if status.get("login_available") is True:
            return out(OFFLINE, "Not signed in. Select Sign in in Nabla.", "login")
        if (doc.get("engine") or {}).get("wsl_distro"):
            return out(OFFLINE, "Not signed in. Sign in from a terminal in WSL.", "login")
        return out(OFFLINE, "Not signed in. Sign in from a terminal on this computer.", "login")

    # ── 실제 대화가 실패한다(빨강) ──
    limit = status.get("usage_limit") if isinstance(status.get("usage_limit"), dict) else None
    if limit:
        reset = limit.get("reset_at") or limit.get("resets_at")
        return out(FAILING, "Usage limit reached" + (f" — resets {reset}" if isinstance(reset, str) and reset else ""),
                   "usage")
    turn = last_chat_run(str(doc.get("id") or ""), runs)
    probe = _probe(doc)
    engine = _engine_evidence(doc, official)
    evidence = ((turn, "turn"), (probe, "probe"), (engine, "engine"))
    failure = None
    for item, kind in evidence:
        if item and item["ok"] is False and (failure is None or _later(item["at"], failure[0]["at"])):
            failure = (item, kind)
    success = None
    for item, kind in evidence:
        if item and item["ok"] is True and (success is None or _later(item["at"], success[0]["at"])):
            success = (item, kind)
    if failure and not (success and _later(success[0]["at"], failure[0]["at"])):
        item, kind = failure
        stale_auth = item["reason"] == "sign-in rejected or expired" and _later(_auth_changed_at(doc), item["at"])
        if not stale_auth:
            if kind == "engine":
                if item.get("offline"):
                    return out(OFFLINE, "The chat engine reports this account is signed out", kind, item["at"])
                return out(FAILING, "The chat engine reports an instance error", kind, item["at"])
            what = "Last chat turn failed" if kind == "turn" else "Last probe failed"
            ago = _ago(item["at"])
            return out(FAILING, f"{what}: {item['reason']}{' · ' + ago if ago else ''}", kind, item["at"])

    # ── 일을 맡길 수 있다(초록) ──
    if official and official.get("logged_in"):
        who = official.get("email")
        org = official.get("org")
        label = f"Signed in as {who}" if who else "Signed in"
        if org:
            label += f" ({org})"
        return out(READY, f"{label} · checked {_ago(official.get('checked_at')) or 'just now'}", "check",
                   official.get("checked_at"))
    if status.get("logged_in") is True and not http:
        # 무엇이 판정했는지는 상태 스냅숏(`agent_status`)의 근거를 그대로 쓴다 - 선언만 보고 짐작하면 계정 파일이 판정한 편을 "CLI 확인" 으로 적는다.
        # 스냅숏 없이 부른 자리(옛 호출 · 시험)와 엔드포인트 행(키 변수가 판정 - 로그인 근거가 아니다)은 선언으로 어림한다(옛 규칙 그대로)
        source = (((status.get("snapshot") or {}).get("auth") or {}).get("source"))
        if source in (None, "endpoint_key"):
            auth = harness_catalog.auth_entry(doc, entry)
            source = "auth_probe" if auth.get("auth_probe") else ("auth_file" if auth.get("auth_file") else None)
        if source == "auth_probe":
            return out(READY, "Ready: the CLI's own check passed", "check")
        if source in ("auth_file", "account"):
            return out(READY, "Signed in — local sign-in is present", "check")
    if model_here:
        return out(READY, "Its model is ready to use", "model")
    if success:
        item, kind = success
        ago = _ago(item["at"])
        if kind == "engine":
            said = "Ready: it starts in Chat with your API key" if item["keyed"] else "The chat engine reports this account is ready"
            return out(READY, f"{said}{' · ' + ago if ago else ''}", kind, item["at"])
        return out(READY, f"Last {'chat turn' if kind == 'turn' else 'probe'} succeeded{' · ' + ago if ago else ''}",
                   kind, item.get("at"))

    # ── 근거가 아직 없다(회색) ──
    if http:
        return out(OFFLINE, "Not verified yet — Nabla does not spend a model call to check; it turns green after its "
                            "first successful chat turn or a Probe", "none")
    if status.get("logged_in") is True:
        if ((status.get("snapshot") or {}).get("auth") or {}).get("source") == "harness_key":
            return out(OFFLINE, "Its API key is saved. It turns green once it has started in Chat.", "none")
        return out(OFFLINE, "Signed in, not verified yet — it turns green after its first successful chat turn or a "
                            "Probe", "none")
    return out(OFFLINE, "Sign-in state unknown — it turns green after its first successful chat turn or a Probe", "none")
