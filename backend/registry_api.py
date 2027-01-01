"""카탈로그 라우트 — 모델(D62)·로스터(D94)·하네스(D96)의 등록·조회·프로브.

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 로스터 상태·프로브(M1)는 `roster_api.py`, 프로바이더 프리셋은
`providers_api.py` 다. 고정 경로(`/registry/harness/catalog`·`/registry/roster/scan` …)는 `{agent_id}` 보다 **먼저**
등록해야 안 삼켜진다 — 순서는 `tests/surface/route_order.golden.json` 이 잠근다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import Request, APIRouter, HTTPException, Query

from backend.api_auth import require_human

from backend import api_errors, read_scope, repository_edit, roster, spend_diagnostic, storage


router = APIRouter()


def _read_audience(request: Request | None = None) -> str:
    if request is not None:
        auth = getattr(request.state, "nabla_auth", None) or {}
        if auth.get("kind") == "session":
            return "owner"
    return "agent"


def _models_response(audience: str) -> Any:
    from backend import aa_prices, agent_profiles

    return _with_aa_prices(aa_prices.overlay_models, agent_profiles.attach_model_recommendations(
        storage.list_models(),
        audience=audience,
    ), audience)


@router.get("/registry/models")
def registry_models(request: Request = None) -> Any:
    from backend import availability, roster_api

    audience = _read_audience(request)
    if audience == "owner":
        # 주인 화면의 표시 읽기는 캐시에서 바로 답하고 식거나 빈 확인만 뒤에서 한 번 깨운다(D927)
        with read_scope.scope():
            with availability.display_reads():
                out = _models_response(audience)
            seen = roster_api.warm_display_checks()
            availability.warm_stale_display_probes(out, skip_shared=seen)
            return out
    with read_scope.scope():
        return _models_response(audience)


# 모델 카탈로그(D487) — 하네스 × 제공 끝점 × 모델 조합의 단일 정본(`registry/model-catalog.json`)과 사용자가 등록한 끝점.
@router.get("/registry/model-catalog")
def model_catalog_view(request: Request = None):
    """조합 · 끝점 · 하네스의 평면 보기. 키 값은 없다 — 키 변수 **이름**과 지금 환경에 있는지(bool)뿐이다."""
    from backend import aa_prices, model_catalog

    return _with_aa_prices(aa_prices.overlay_catalog, model_catalog.flat_view(rows=storage.read_model_rows()), _read_audience(request))


def _with_aa_prices(overlay, body: Any, audience: str) -> Any:
    """두 카탈로그 보기에 Artificial Analysis 참고 가격 · 어긋남 표지를 얹는다(`backend/aa_prices.py` — 키가 없으면 그대로). 얹다 실패해도 목록은
    그대로 나간다. 이 PC 주인의 브라우저 세션(`owner`)에만 얹는다 — AA 데이터는 에이전트 청중에게 내지 않는 출처다(`agent_profiles.SOURCES_META`
    의 `aa`: 재배포 · 파생 출력 불가). 토큰 · 연결 열쇠 · 계정 세션의 응답은 카탈로그 그대로다."""
    if audience != "owner":
        return body
    try:
        return overlay(body)
    except Exception as exc:  # noqa: BLE001 — 참고 가격 때문에 모델 목록이 막히면 안 된다
        import logging

        logging.getLogger("nabla.aa_prices").warning("Artificial Analysis price overlay failed (%s)", type(exc).__name__)
        return body


@router.post("/registry/model-catalog/endpoints")
def register_model_endpoint(body: dict[str, Any], request: Request):
    """끝점 하나와 그 모델들을 등록한다(사람 확인) — Claude Code 를 다른 벤더의 Anthropic 형식 API 에 향하게 하는 것이 첫 용도다.

    본문은 키 **이름**(`api_key_env`)만 받는다. 값은 사용자가 자기 `.env` 에 둔다 — 이 라우트는 키 값을 받지도 저장하지도 않는다.
    종량 여부는 고르지 못한다: 루프백 주소에 키 이름이 없으면 로컬, 그 밖은 API 키 종량(추천 · 풀 배정이 기본으로 거른다).
    등록은 곧 가져오기다 — 합성 행의 로스터 에이전트도 같이 만든다(`POST /registry/models` 와 같다)."""
    from backend import model_catalog

    require_human(request)
    try:
        out = model_catalog.register_endpoint(body)
    except model_catalog.RegistrationError as e:
        raise HTTPException(400, str(e))
    agent = None
    row = next((r for r in storage.read_model_rows() if r.get("id") == out["row"]), None)
    if row is not None and not roster.exists(row["id"]):
        try:
            agent = roster.save_agent(roster.from_model_entry(row))
        except ValueError:
            pass          # manifest 로 못 만들면 행만 남는다 — 등록은 성공이다
    from backend.availability import clear_cache

    clear_cache()
    return {**out, "agent": (agent or {}).get("id")}


@router.delete("/registry/model-catalog/endpoints/{endpoint_id}")
def delete_model_endpoint(endpoint_id: str, request: Request):
    """사용자가 등록한 끝점을 지운다(사람 확인) — 내장 끝점은 못 지운다. 그 끝점의 로스터 에이전트도 같이 지운다."""
    from backend import model_catalog

    require_human(request)

    def made_by_registration(rid: str) -> bool:
        # 등록이 만든 에이전트만 지운다(`from_model_entry` 의 표지: 출처 form + 자기 행을 가리키는 engine.model_id) - 같은 id 로 이미 있던 다른 에이전트나 계정 등록은
        # 건드리지 않는다
        doc, path = roster.get_agent(rid), roster.agent_path(rid)
        return (isinstance(doc, dict) and (doc.get("engine") or {}).get("model_id") == rid
                and (doc.get("provenance") or {}).get("source") == "form" and path is not None and path.is_file())

    # 지울 편이 설정 줄 때문에 지워지지 않을 때(읽을 수 없는 채팅 엔진 설정 파일)는 끝점도 지우지 않는다(A/P3 재검) - 그 끝점의 행은 카탈로그가 안다
    catalog = model_catalog.load()
    for rid in [r for h in catalog.harnesses.values() for r, eid in (h.get("rows") or {}).items() if eid == endpoint_id]:
        if made_by_registration(rid):
            try:
                roster.check_deletable(rid)
            except roster.AgentNotDeleted as e:
                raise HTTPException(409, str(e))
    try:
        out = model_catalog.delete_endpoint(endpoint_id)
    except model_catalog.RegistrationError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "Endpoint not found")
    kept = []
    for rid in out["rows"]:
        if not made_by_registration(rid):
            continue
        try:
            roster.delete_agent(rid)
        except roster.AgentNotDeleted as e:
            kept.append(str(e))
        except (KeyError, ValueError):
            pass
    from backend.availability import clear_cache

    clear_cache()
    if kept:
        raise HTTPException(409, "The endpoint was removed, but " + "; ".join(kept))
    return out


# 사용자 등록 모델(D62) — 외부 에이전트를 화면에서 붙인다.
@router.post("/registry/models")
def create_model(entry: dict[str, Any]):
    try:
        saved = storage.save_model(entry)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # 등록이 곧 가져오기다 — 실행 선언만 만들고 정체성을 안 만들면 방금 붙인 에이전트가
    # My agents 에도 Build 탭 토글에도 안 보인다(D62·D94). 이미 있으면 건드리지 않는다.
    if not roster.exists(saved["id"]):
        try:
            roster.save_agent(roster.from_model_entry(saved))
        except ValueError:
            pass          # manifest 로 못 만드는 선언이면 모델만 남긴다 — 등록은 성공이다
    elif roster.is_hermes_command(saved.get("command")):
        existing = roster.get_agent(saved["id"])
        if existing and existing.get("source") == roster.USER_SOURCE and (existing.get("provenance") or {}).get("source") == "form":
            try:
                roster.save_agent(
                    roster.normalize_hermes_agent(existing, saved),
                    base_version=repository_edit.version_of(existing),
                )
            except (ValueError, repository_edit.DocumentConflict):
                pass
    # 가용성 캐시를 비워야 방금 등록한 항목이 곧바로 픽커에 뜬다(TTL 15s 를 기다리지 않게)
    from backend.availability import clear_cache

    clear_cache()
    return saved


@router.delete("/registry/models/{model_id}")
def remove_model(model_id: str):
    # 편을 지울 수 없는 때(채팅 엔진 설정 파일을 읽을 수 없다)는 모델도 지우지 않는다 - 모델만 지우고 200 이면 "있는데 안 도는" 편이 남는다(A/P3 재검)
    try:
        roster.check_deletable(model_id)
    except roster.AgentNotDeleted as e:
        raise HTTPException(409, str(e))
    try:
        out = storage.delete_model(model_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "Model not found")
    # 실행 선언이 사라졌는데 정체성만 남으면 "있는데 안 도는" 에이전트가 된다.
    kept = None
    try:
        roster.delete_agent(model_id)
    except roster.AgentNotDeleted as e:
        kept = str(e)               # 잰 뒤 그 사이에 파일이 깨졌거나 잠금이 시간을 넘겼다 - 성공이라 답하지 않는다
    except (KeyError, ValueError):
        pass
    from backend.availability import clear_cache

    clear_cache()
    if kept:
        raise HTTPException(409, f"The model was removed, but {kept}")
    return out


#: 모델 연결 시험의 종량 비용 문(Nebula N1 design §6.3 · §6.8) - 종량 · 모름 짝은 상한을 구할 수 있을 때만, 브라우저 세션의 누름으로만 부른다. `None` 이면 문이 걸리지 않은 것이다.
COST_DOOR: Any = spend_diagnostic


@router.post("/registry/models/probe")
async def probe_model(entry: dict[str, Any], request: Request = None):
    """등록 전 연결 테스트 — 저장하지 않고 한 번 실제로 불러 본다.

    폼이 '되는지'를 저장 전에 알려 주지 않으면, 사용자는 잘못 적은 선언을 저장한 뒤
    실행이 실패해야만 알게 된다(그때는 원인이 구조·모델·인증 중 무엇인지도 안 갈린다).

    종량 API 면 비용 창이 먼저다 - 본문의 예약 칸 `_spend`(`{confirm, reservation_usd_milli, context_window?}`)는 엔트리가 아니라 누름이다. 구독 · 로컬은 지금 그대로다.
    """
    from backend.executor.adapters import acp_cli, build_adapter, is_long_running
    press = entry.pop("_spend", None) if isinstance(entry, dict) else None
    from backend.executor.adapters.external_cli import preview_command
    from backend.executor.adapters.isolation import scratch_workspace

    # 폼이 보여 줄 '이렇게 실행됩니다' — 선언형 어댑터 둘(D62 의 argv, D135 의 ACP)만 낸다
    previews = {"external": preview_command, "acp": acp_cli.preview_command}

    errs = storage.validate_model_entry(entry)
    if errs:
        return {"ok": False, "error": "; ".join(errs), "stage": "validate"}
    if entry.get("interface") == "cli" and roster.is_hermes_command(entry.get("command")):
        # Hermes 연결 테스트는 유료 모델을 부르지 않고 바이너리·프로필·config.yaml·게이트웨이 응답만 확인한다.
        return roster.check_hermes_health(entry)
    if is_long_running(entry):
        # 작업형 API(D134)는 "한 번 불러 보기" 가 곧 과금되는 조사 작업이다 — 시작하지 않는다
        return {"ok": False, "stage": "adapter",
                "error": "This model runs long research jobs - a connection test would start a billed job. "
                         "Save it and run it from a team instead."}
    if COST_DOOR is not None:
        is_session = (getattr(getattr(request, "state", None), "nabla_auth", None) or {}).get("kind") == "session"       # 라우트 밖의 직접 호출(`request` 없음)은 세션이 아니다
        gate = await asyncio.to_thread(COST_DOOR.door, entry, press, is_session)
        if gate is not None:
            return await COST_DOOR.run(entry, gate) if gate.get("press") else gate
    try:
        adapter = build_adapter(entry)
    except NotImplementedError:
        return {"ok": False, "error": "Nabla can't test this type of model.", "stage": "adapter"}
    except ValueError as exc:
        return {"ok": False, "stage": "adapter",
                "error": api_errors.own_detail(exc, fallback="Check the model's connection settings and try again.", context="model test")}
    node = {"id": "probe", "model": {"id": entry.get("id")},
            "role_prompt": "간결히 답하라", "output_contract": "prose"}
    try:
        # 엔진 밖에서 어댑터를 부르는 경로는 예외 없이 scratch_workspace 를 거친다(D20/D21).
        # 전에는 tempfile.TemporaryDirectory() 로 cwd 를 만들었다 — 그것도 /tmp 라
        # 조상 CLAUDE.md 주입은 우연히 없었지만, **규약이 강제되지 않는다**는 게 문제였다:
        # 다음 복붙이 홈 트리 안에서 cwd 를 잡아도 아무것도 막아 주지 않는다.
        with scratch_workspace("model-probe") as ws:
            res = await adapter.call("Reply with the single word: OK",
                                     node, ws, timeout=90.0)
    except TimeoutError:
        return {"ok": False, "error": "The model didn't answer in time.", "stage": "call"}
    except Exception as exc:  # noqa: BLE001 — 프로브 실패가 서버를 죽이면 안 된다
        return {"ok": False, "stage": "call",
                "error": api_errors.own_detail(exc, context="model test",
                                               fallback="Nabla couldn't finish the test. Check the model's settings and connection, then try again.")}
    return {
        "ok": bool(res.ok), "error": res.error, "stage": "call",
        "text": (res.text or "")[:400], "seconds": round(res.duration, 2),
        "command": previews[entry["adapter"]](entry) if entry.get("adapter") in previews else None,
    }


# 에이전트 로스터(D94) — 가져온 에이전트 한 편당 파일 하나.
# (옛 `/registry/{kind}` 캐치올은 없어졌다 — 지금 순서가 지키는 것은 `/registry/roster/scan` 같은 고정 경로가
#  `/registry/roster/{agent_id}` 보다 먼저 오는 것이고, 그 짝은 route_order 골든의 가림 검사가 전수로 잰다.)
def _roster_response(audience: str) -> Any:
    from backend import agent_profiles

    # 하네스 표시명(`harness_id`·`harness_name`)을 서버가 붙인다(S1 node-edge-diet) — 조인이 pty
    # 전송로의 `harness_row_for` 와 같아야 하므로 프런트에서 다시 계산하지 않는다.
    items = [roster.with_harness(d) for d in roster.list_agents()]
    # 추천 표지 · 자격 칸(D194) — 둘 다 응답에만 있는 파생 칸이고 고르기 목록이 그대로 그린다(화면에서 다시 짓지 않는다)
    return agent_profiles.attach_roster_eligibility(
        agent_profiles.attach_roster_recommendations(items, audience=audience))


@router.get("/registry/roster")
def registry_roster(request: Request = None) -> Any:
    from backend import availability, roster_api

    audience = _read_audience(request)
    if audience == "owner":
        # 주인 화면의 표시 읽기는 캐시에서 바로 답하고 식거나 빈 확인만 뒤에서 한 번 깨운다(D927)
        with read_scope.scope():
            with availability.display_reads():
                out = _roster_response(audience)
            roster_api.warm_display_checks()
            return out
    with read_scope.scope():
        return _roster_response(audience)


# ── dsh 하네스 빌더 (D96 — Agents › Add agent › Advanced · dsh preset) ──
# 저장하면 셋이 생긴다: 패치 yml(dsh 가 읽는다) · models.json 행(어댑터가 읽는 argv) ·
# roster manifest(Nabla 노드가 agent_ref 로 가리킨다). 자세한 것은 backend/harness.py.
# 'catalog' 는 `{agent_id}` 보다 먼저 등록해야 안 삼켜진다.
@router.get("/registry/harness/catalog")
def harness_catalog():
    from backend import harness

    return harness.catalog()


@router.post("/registry/harness/verify")
def harness_verify(body: dict[str, Any]):
    """패치를 **실제로 부팅**시켜 본다 — 합성 통과는 실행 가능을 뜻하지 않는다.

    ⚠️ 모델을 한 번 부르므로 과금이 붙는다. 사용자가 누를 때만 돈다.
    """
    from backend import dsh_presets, harness

    aid = (body or {}).get("id") or ""
    try:
        path = harness.patch_path(aid) if aid else None
    except ValueError:
        path = None                  # 규칙 밖 id(경로 탈출 시도 포함, D117) — 없는 것과 같다
    if not path or not path.is_file():
        raise HTTPException(404, "No harness patch for this agent")
    return dsh_presets.verify(path)


@router.post("/registry/harness")
def create_harness_agent(spec: dict[str, Any]):
    from backend import harness

    try:
        saved = harness.save(spec)
    except repository_edit.DocumentConflict:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    from backend.availability import clear_cache

    clear_cache()
    return saved


@router.get("/registry/harness/{agent_id}")
def harness_patch(agent_id: str):
    """만들어진 패치 원문 — 사람이 무엇이 박혔는지 볼 수 있어야 한다."""
    from backend import harness

    text = harness.read_patch(agent_id)
    if text is None:
        raise HTTPException(404, "No harness for this agent")
    return {"id": agent_id, "patch": text}


@router.delete("/registry/harness/{agent_id}")
def delete_harness_agent(agent_id: str):
    from backend import harness

    try:
        out = harness.delete(agent_id)
    except roster.AgentNotDeleted as e:
        raise HTTPException(409, str(e))
    if not out["removed"]:
        raise HTTPException(404, "Nothing to remove")
    from backend import roster_api
    from backend.availability import clear_cache

    clear_cache()
    roster_api.invalidate_status_refresh(agent_id)
    return out


# ── Studio 다중 하네스 에이전트 빌더 (Hermes · Claude · Codex · OpenCode · Kimi · Grok · Gemini · Pi · Prime · dsh) ──
@router.get("/registry/studio-harnesses/catalog")
def studio_harness_catalog():
    from backend import studio_harness_builders

    return studio_harness_builders.catalog()


@router.post("/registry/studio-harnesses")
def create_studio_harness_agent(request: Request, spec: dict[str, Any]):
    require_human(request)
    from backend import roster_api, studio_harness_builders

    try:
        saved = studio_harness_builders.save(spec)
    except repository_edit.DocumentConflict:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    from backend.availability import clear_cache

    clear_cache()
    if isinstance(saved, dict) and saved.get("id"):
        roster_api.invalidate_status_refresh(str(saved["id"]))
    return saved


@router.get("/registry/studio-harnesses/{agent_id}")
def read_studio_harness_agent(agent_id: str):
    from backend import studio_harness_builders

    got = studio_harness_builders.get_spec(agent_id)
    if got is None:
        raise HTTPException(404, "No Studio harness agent with this id")
    return got


@router.delete("/registry/studio-harnesses/{agent_id}")
def delete_studio_harness_agent(request: Request, agent_id: str):
    require_human(request)
    from backend import roster_api, studio_harness_builders

    try:
        out = studio_harness_builders.delete(agent_id)
    except roster.AgentNotDeleted as e:
        raise HTTPException(409, str(e))
    if not out["removed"]:
        raise HTTPException(404, "Nothing to remove")
    from backend.availability import clear_cache

    clear_cache()
    roster_api.invalidate_status_refresh(agent_id)
    return out


# 이 기계 스캔(D94) — **찾기만 하고 저장하지 않는다.** 들이는 것은 아래 import 가
# 사람의 요청으로 한 편씩 한다(D97: 가져오기가 실행을 겸하지 않는다).
# `{agent_id}` 보다 먼저 등록해야 'scan'·'import' 가 안 삼켜진다.
@router.get("/registry/roster/scan")
def scan_agents(include_missing: bool = False):
    """이 기계에서 무엇을 에이전트로 쓸 수 있나 (D106).

    행은 `registry/harnesses.json` 이 정본이고 Orca 번들에서 한 번 떠 온 것이다 —
    **런타임에 Orca 를 파싱하지 않는다.** 여기서 하는 일은 PATH·실행 선언·로스터를
    대조해 상태를 붙이는 것뿐이다.
    """
    from backend import harness_catalog

    with read_scope.scope():
        return harness_catalog.scan(include_missing=include_missing)


# 자동 등록(D110) — 스캔에서 찾은 것 중 로스터에 없는 것을 **manifest 만으로** 들인다.
# ⚠️ 모델을 부르지 않는다(과금 0). 프로브는 여전히 사용자가 누를 때만 돈다.
# 목록을 클라이언트가 만들어 보내지 않는 이유는 아래 import 와 같다 — 화면과 서버가
# 서로 다른 초안을 갖게 된다. `{agent_id}` 보다 먼저 등록해야 안 삼켜진다.
# 신뢰 검토(아래 import 와 같은 규칙): 화면이 사람 없이 부르는 길이라 `{"confirm": true}` 가 없으면 카탈로그의 실측 argv 로 새로
# 만드는 모델은 꺼진 채 들어온다 — 응답의 `disabled_models` 가 그 목록이다.
@router.post("/registry/roster/adopt-all")
def adopt_all_agents(request: Request, body: Optional[dict[str, Any]] = None):
    if (body or {}).get("confirm") is True:
        require_human(request)
    from backend import harness_catalog

    out = harness_catalog.adopt_all(confirm=(body or {}).get("confirm") is True)
    if out["added"]:
        from backend.availability import forget_checks

        forget_checks(path_changed=True)         # 들인 것은 로그인을 바꾸지 않는다 - 방금 들은 답은 두고, 못 물은 것만 다시 묻는다
    return out


@router.post("/registry/roster/import")
def import_scanned_agent(body: dict[str, Any], request: Request):
    """스캔에서 찾은 한 편을 로스터에 들인다.

    받는 것은 하네스 id 하나다 — manifest 를 클라이언트가 만들어 보내면 화면과 서버가
    서로 다른 초안을 갖게 된다. 여기서 다시 재고 여기서 만든다.

    ⚠️ 옛 계약은 `{command}` 였다. 그것도 계속 받는다 — 저장된 화면 상태가 그 키를
    쓰고 있을 수 있고, 받아 주는 비용이 두 줄이다.

    **신뢰 검토(2026-09-27, 번들 가져오기 V2-S-5 와 같은 규칙).** `{"dry_run": true}` 는 아무것도 쓰지 않고 이 기계에 새로 생길
    실행 선언(`risks.models` — 카탈로그의 실측 argv 로 만드는 모델)과 `needs_review` 를 돌려준다. `{"confirm": true}` 가 없으면 그
    새 모델은 꺼진 채(`available: false`) 들어온다. 둘 다 JSON 참(`true`)만 받는다 — 문자열 "false" 가 참으로 읽히지 않게.
    응답은 봉투다: `{harness_id, agent, risks, needs_review, confirmed, disabled_models, warnings}`(`harness_catalog.import_harness`).

    **Add 한 번이 곧 등록이다(D518).** `{"allow_pty": true}`(이것도 JSON 참만)면 한 번 묻기 argv 를 아직 안 잰 CLI 를 `launch` 만으로
    터미널(pty) 편으로 들인다 — 앱이 열릴 때의 자동 등록 · Settings 의 켜기와 같은 문이고 새 실행 선언이 없어 검토도 모델 호출도 없다.
    `agent_id` 를 주지 않은 들이기는 이 CLI 를 가리키는 기본 등록이 이미 있으면 409 다 — 같은 행의 Add 가 두 번 닿아 `<id>-2` 가 생기지 않게.
    """
    from backend import harness_catalog
    from backend.accounts import store as account_store

    if body.get("confirm") is True:
        require_human(request)
    hid = str((body or {}).get("id") or (body or {}).get("harness_id") or "").strip()
    if not hid:
        cmd = (body or {}).get("command")
        hit = next((r for r in harness_catalog.scan(include_missing=True)
                    if r["command"] == cmd), None)
        if hit is None:
            raise HTTPException(404, f"'{cmd}' was not found on this machine")
        hid = hit["id"]
    dry_run = (body or {}).get("dry_run") is True
    agent_id = (body or {}).get("agent_id")
    try:
        out = harness_catalog.import_harness(hid, agent_id=agent_id,
                                             allow_pty=(body or {}).get("allow_pty") is True,
                                             confirm=(body or {}).get("confirm") is True, dry_run=dry_run,
                                             once=not agent_id)
    except KeyError:
        raise HTTPException(404, f"'{hid}' is not in the harness catalog")
    except harness_catalog.AlreadyAdded as e:
        raise HTTPException(409, str(e))
    except (account_store.DuplicateAccountError, account_store.AccountVerificationError) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not dry_run:
        from backend.availability import forget_checks

        forget_checks(path_changed=True)
    return out


def _check_profile_audience(request: Request, audience: str) -> str:
    """프로필 조회 청중 검증 — `owner` 는 소유자 브라우저 세션(`require_session`)에서만 허용한다."""
    if audience not in ("agent", "owner"):
        raise HTTPException(400, "Invalid audience; must be 'agent' or 'owner'")
    if audience == "owner":
        from backend.api_auth import require_session

        require_session(request)
    return audience


@router.get("/registry/profiles")
def registry_profiles(request: Request, audience: str = "agent"):
    """전체 등록 에이전트의 통합 프로필(OR1) — 기본 `audience=agent`, `?audience=owner` 는 소유자 세션 필요."""
    from backend import agent_profiles

    checked = _check_profile_audience(request, audience)
    with read_scope.scope():
        return agent_profiles.export_doc(checked)


@router.get("/registry/roster/{agent_id}/profile")
def registry_roster_profile(agent_id: str, request: Request, audience: str = "agent", sections: Optional[str] = None):
    """단일 에이전트 통합 프로필(OR1) — 기본 `audience=agent`, `?audience=owner` 는 소유자 세션 필요."""
    from backend import agent_profiles

    checked = _check_profile_audience(request, audience)
    sec_list: Optional[list[str]] = None
    if sections is not None:
        sec_list = [s.strip() for s in sections.split(",") if s.strip()]
    try:
        raw = agent_profiles.build(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")
    try:
        return agent_profiles.project(raw, checked, sections=sec_list)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.get("/registry/roster/{agent_id}")
def registry_roster_one(agent_id: str, request: Request = None):
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise HTTPException(404, "Agent not found")
    from backend import agent_profiles

    item = roster.with_harness(doc)          # 목록과 같은 파생 칸(S1·S10) — 화면이 단건을 읽어도 같은 모양이다
    return agent_profiles.attach_roster_eligibility(
        agent_profiles.attach_roster_recommendations([item], audience=_read_audience(request)))[0]


@router.post("/registry/roster")
def create_roster_agent(doc: dict[str, Any], request: Request):
    from datetime import datetime

    if doc.get("source") == "builtin":
        raise HTTPException(400, "Built-in agents can only be shipped by the server")
    # 출처와 기반 · 커스텀 표지는 길이 정한다(D172 §5.5 · D195) — 본문이 `harness-catalog` 를 적어 기반 판정과 상속 기본을 얻지 못하게
    # 본문의 `provenance` 는 버린다. 고치기는 저장된 출처를 그대로, 만들기는 바깥에서 들어온 정의(`file`, 커스텀)로 적는다.
    current = roster.get_agent(doc.get("id")) if isinstance(doc.get("id"), str) else None
    doc = {k: v for k, v in doc.items() if k != "provenance"}
    if current is not None:
        if isinstance(current.get("provenance"), dict):
            doc["provenance"] = current["provenance"]
    else:
        doc["provenance"] = {"source": "file", "imported_at": datetime.now().isoformat(timespec="seconds"),
                             "origin": None, "checksum": None, "made_as": roster.CUSTOM}
    from backend.accounts import store as account_store

    try:
        if "studio" in doc:
            from backend import builder_library
            from backend.api_auth import require_session

            require_human(request)
            require_session(request)
            studio = doc.pop("studio")
            saved = builder_library.create_api_agent(doc, studio)
        else:
            saved = roster.save_agent(doc)
    except repository_edit.DocumentConflict:
        raise
    except (account_store.DuplicateAccountError, account_store.AccountVerificationError) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    from backend.availability import clear_cache

    clear_cache()
    if current is not None and roster.is_specialized(saved):
        from backend import chat_engines

        chat_engines.tell_engine()
    return {**saved, "base_version": repository_edit.version_of(saved)}


@router.delete("/registry/roster/{agent_id}")
def remove_roster_agent(
    agent_id: str,
    check_dependents: bool = False,
    skip_ref: Optional[list[str]] = Query(default=None),
    keep_instructions: bool = False,
):
    try:
        if check_dependents:
            from backend import account_dependencies
            with account_dependencies.mutation_locks(routines=True, settings=True):
                unexpected = account_dependencies.unexpected_dependents(agent_id, allowed_skip_refs=skip_ref or ())
                if unexpected:
                    raise HTTPException(
                        409,
                        "New items now use this account. Review them before removing.",
                    )
                out = roster.delete_agent(agent_id, keep_instructions=keep_instructions)
        else:
            out = roster.delete_agent(agent_id, keep_instructions=keep_instructions)
    except HTTPException:
        raise
    except TimeoutError:
        raise HTTPException(409, "Another change is in progress. Try again.") from None
    except roster.AgentNotDeleted as e:
        raise HTTPException(409, str(e))            # 설정 파일을 고친 뒤 다시 - 다른 설정 파일 거절과 같은 409
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "Agent not found")
    from backend import roster_api
    from backend.availability import clear_cache

    clear_cache()
    roster_api.invalidate_status_refresh(agent_id)
    return out


@router.post("/registry/roster/{agent_id}/repository-attachments")
def attach_agent_repository_item(agent_id: str, body: dict[str, Any]):
    from backend import repository_attachments
    from backend.repository_bundle_store import BundleError

    if set(body) - {"base_version", "field", "value", "remove"}:
        raise HTTPException(400, "Invalid attachment fields")
    try:
        with repository_edit.transaction():
            current = roster.get_agent(agent_id)
            if current is None:
                raise HTTPException(404, "Agent not found")
            repository_edit.check_version({"harness": {"evals": ["attachment"]}}, current, body.get("base_version"))
            changed = repository_attachments.apply_patch(current, field=body.get("field"), value=body.get("value"),
                                                         remove=body.get("remove", False))
            saved = roster.save_agent(changed, base_version=body.get("base_version"))
            return {**saved, "base_version": repository_edit.version_of(saved)}
    except repository_edit.DocumentConflict:
        raise
    except BundleError as exc:
        raise HTTPException(exc.status, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/registry/roster/{agent_id}/system-prompt")
def roster_system_prompt(agent_id: str, for_removal: bool = False):
    """에이전트의 시스템 프롬프트(soul) 전문과 고칠 수 있는지 · 그 까닭 · 판(`backend/agent_prompts.py`)."""
    from backend import agent_prompts

    if for_removal:
        doc = roster.get_agent(agent_id)
        if doc is None:
            raise HTTPException(404, "Agent not found")
        return {"removesInstructions": agent_prompts.removable(doc) is not None}
    try:
        return agent_prompts.read(agent_id)
    except LookupError:
        raise HTTPException(404, "Agent not found") from None


@router.put("/registry/roster/{agent_id}/system-prompt")
def save_roster_system_prompt(agent_id: str, body: dict[str, Any], request: Request):
    """`{text, base_version}` — 그 에이전트 자기 파일에만 쓴다(copy-on-write). 판이 낡으면 409, 고칠 수 없는 편 · 글의 거절은 400."""
    require_human(request)
    from backend import agent_prompts

    try:
        return agent_prompts.save(agent_id, body.get("text"), body.get("base_version"))
    except LookupError:
        raise HTTPException(404, "Agent not found") from None
    except repository_edit.DocumentConflict:
        raise
    except ValueError as exc:              # PromptError 와 문서 저장(`roster.save_agent`)의 거절
        raise HTTPException(400, str(exc)) from None


@router.get("/registry/agent-pictures")
def agent_picture_list():
    """`{agent_id: picture}` - 특화 에이전트마다의 얼굴(D737 · D769, 고르지 않았으면 역할의 봇 얼굴). 연결 열쇠의 표에 없어 에이전트의 읽기에는 사진 글자가 실리지 않는다."""
    from backend import agent_pictures

    with read_scope.scope():
        return agent_pictures.for_agents(roster.list_agents())


@router.put("/registry/roster/{agent_id}/picture")
def save_roster_picture(agent_id: str, body: dict[str, Any], request: Request):
    """`{picture}` — 특화 에이전트의 프로필 사진(`backend/agent_pictures.py`). null 이면 역할에서 정한 봇 얼굴로 되돌린다."""
    require_human(request)
    from backend import agent_pictures

    doc = roster.get_agent(agent_id)
    if doc is None:
        raise HTTPException(404, "Agent not found")
    if not roster.is_specialized(doc):              # Studio 의 폼이 지은 에이전트도 제 얼굴을 가진다(D769)
        raise HTTPException(400, "Only specialized agents can have their own picture")
    if set(body) != {"picture"}:
        raise HTTPException(400, "Send only picture")
    try:
        return {"id": agent_id, "picture": agent_pictures.save(agent_id, body["picture"])}
    except agent_pictures.PictureError as exc:
        raise HTTPException(400, str(exc)) from None
