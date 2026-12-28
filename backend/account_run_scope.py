"""계정의 중지·승인 거절은 범위가 확인된 공유 팀 실행에만 허용한다 - 그 실행과 재개 계보가 모두 그 사람이 Workspace 멤버인 조직의 프로젝트에 있어야 한다(D602).
본인의 다른 컴퓨터는 공유 세션에서 도는 차례만 멈춘다(D885)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend import sessions, storage
from backend.route_capabilities import NOT_ON_SHARED

LINEAGE_MAX = 32
_PRIVATE_CONTEXT = ("platform_agent", "chat_session_id", "origin")


def _shared_context(context: dict) -> bool:
    return (context.get("source") is None and context.get("mode") in ("manual", "web")
            and not any(context.get(key) for key in _PRIVATE_CONTEXT))


def _session_binding(store: Any, auth: dict) -> str | None:
    """이 계정 세션을 낸 Google 바인딩 참조(`people.binding_ref` 꼴)를 **지금** 세션 기록에서 다시 읽는다. 인증(미들웨어)과 이 판정 사이에 그 세션이 걷혔으면(뺀 사람 ·
    만료) 기록이 없어 None 이다. 같은 `usr_` 가 빼고 다시 초대돼 다른 Google 계정에 묶여도 사람 단면의 바인딩과 견주면 이 세션의 계정이 아니라 닫힌다(Codex D602 4차 1).
    `store` 는 `request.app.state.api_auth`(AuthStore)다 - 없거나 기록을 못 읽으면 None(닫는 쪽)."""
    key = auth.get("session")
    if not isinstance(key, str) or not key:
        return None
    try:
        record = store.record(key)
    except Exception:  # noqa: BLE001 — 세션을 다시 읽을 수 없으면 그 세션의 계정을 모른다
        return None
    if not isinstance(record, dict) or record.get("via") != "google" or record.get("user_id") != auth.get("user_id"):
        return None
    ref = record.get("binding_ref")
    return ref if isinstance(ref, str) and ref else None


def _member_scope(user_id: Any, binding: Any, folders: list[Any]) -> bool:
    """실행과 계보의 모든 작업 폴더가 그 사람(서버가 인증한 `usr_` id, 그 세션의 Google 바인딩)이 Workspace 멤버인 조직의 프로젝트에 있는가. 그 사람의 조직과 범위 판
    (프로젝트 → 조직)은 조직 파일 한 번 읽기의 한 단면(`task_board.member_scope` - D601 과 같은 멤버십 규칙, 그리고 그 단면의 그 사람이 이 세션의 Google 계정일 때만)에서
    함께 오고, 폴더의 조직은 그 판으로 보드와 같은 길(`task_board.folder_orgs`)을 잰다 - 멤버십과 배정을 서로 다른 순간의 파일에서 섞지 않는다(Codex D602 2차 2).
    개인 범위 · 다른 조직 · 배정을 모름 · 폴더 없음, 그리고 판정이 없거나(공개판) 깨진 것은 모두 거짓이다(닫는 쪽)."""
    from backend import task_board

    root = storage.root()
    try:
        orgs, scopes = task_board.member_scope(root, user_id, binding)
        if not orgs:
            return False
        found = task_board.folder_orgs(root, folders, scopes=scopes)
    except Exception:  # noqa: BLE001 — 범위를 잴 수 없으면 거절한다
        return False
    return len(found) == len(folders) and all(oid in orgs for oid in found)


def require_shared_run(manager, run_id: str | None, auth: dict, store: Any) -> None:
    """계정 전용 문. 현재 실행과 원본까지의 계보가 모두 공유 범위이고, 그 모든 run 의 작업 폴더가 부른 사람(`auth` 의 `user_id` - 그 세션을 낸 Google 계정)이 Workspace
    멤버인 조직의 프로젝트여야 한다(D602 - 다른 조직 · 개인 Workspace · 배정을 모르는 폴더 · 빠진 사람 · 비회원 · 걷힌 세션 · 다른 Google 계정은 같은 403). `store` 는
    세션 기록을 다시 읽을 AuthStore(`request.app.state.api_auth`)다. 파일을 읽으므로 작업 스레드에서 부른다."""
    if not storage.valid_run_id(run_id):
        raise HTTPException(403, NOT_ON_SHARED)
    handle = manager.handles.get(run_id)
    runner = getattr(handle, "runner", None)
    if runner is None:
        context = getattr(handle, "finished_scope", None)
    else:
        context = {key: getattr(runner, key, None) for key in ("mode", "workspace", "resumed_from", *_PRIVATE_CONTEXT)}
        context["source"] = getattr(runner, "source", True)
    if context is None or not _shared_context(context):
        raise HTTPException(403, NOT_ON_SHARED)
    folders: list[Any] = [context.get("workspace")]
    # 재개는 origin을 잇지 않는다. 원본의 출처를 읽되 기록을 고치거나 중지 대상으로 바꾸지 않는다.
    parent_id = context.get("resumed_from")
    seen = {run_id}
    for _ in range(LINEAGE_MAX):
        if parent_id is None:
            break
        if not storage.valid_run_id(parent_id) or parent_id in seen:
            raise HTTPException(403, NOT_ON_SHARED)
        seen.add(parent_id)
        try:
            record = storage.get_run(parent_id)
        except (OSError, ValueError, TypeError):
            raise HTTPException(403, NOT_ON_SHARED) from None
        if not isinstance(record, dict) or record.get("run_id") != parent_id or not _shared_context(record):
            raise HTTPException(403, NOT_ON_SHARED)
        folders.append(record.get("workspace"))
        parent_id = record.get("resumed_from")
    if parent_id is not None:
        raise HTTPException(403, NOT_ON_SHARED)
    if not _member_scope(auth.get("user_id"), _session_binding(store, auth), folders):
        raise HTTPException(403, NOT_ON_SHARED)


def require_shared_turn(manager, run_id: str) -> None:
    """본인의 다른 컴퓨터 전용 문(D885). 그 컴퓨터의 화면이 멈추는 것은 조직의 공유 세션에서 도는 차례뿐이라, 다른 run 은 없는 것으로 답한다. 이미 끝난 것은
    부르는 쪽이 답한다. 파일을 읽으므로 작업 스레드에서 부른다."""
    runner = getattr(manager.handles.get(run_id), "runner", None)
    if runner is None:
        return
    sid = getattr(runner, "chat_session_id", None)
    if not (isinstance(sid, str) and sessions.valid_sid(sid) and sessions.is_shared(sessions.load_doc(sid))):
        raise HTTPException(404, "Run not found (already finished, or the server restarted)")
