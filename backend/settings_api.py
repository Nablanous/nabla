"""설정·참조 데이터 라우트 — AA 벤치마크 미러(D42)·런타임 자격증명·API 키(.env)·사용량 계정·MCP 서버(D63).

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 앱 설정(`GET·PUT /settings`)은 등록 순서(골든)를 지키려고
`runs_api.py` 에 있다.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend import aa_bench, api_keys, hostpath, optional_modules, repository_edit, storage, usage
from backend.api_auth import require_session


# ⚠️ 요청 모델은 반드시 **모듈 레벨**에 둘 것. 이 파일은 `from __future__ import annotations`
# 라 애노테이션이 문자열이고, FastAPI 는 그것을 모듈 globals 로 해석한다 — 라우트 등록 함수
# 안에 정의하면 이름을 못 찾아 본문 모델이 아니라 **쿼리 파라미터**로 오인하고 422 를 던진다.
class ApiKeysBody(BaseModel):
    keys: dict[str, Optional[str]]   # {ENV: 값} · 빈 값/None = 삭제(설정 › API 키)
    store: Optional[str] = None      # "keyring" = Settings › Connections(OS 키링, 한 번에 하나), 생략 = 옛 `.env`


class UsageAccountsBody(BaseModel):
    accounts: list[dict[str, Any]]   # 통째로 바꾼다 — 행 검증은 usage.validate_account_config


class McpServerBody(BaseModel):
    """MCP 서버 등록·수정(D63). 검증은 mcp.registry.validate_server 가 한다(폼은 얇게).

    ⚠️ 비밀값 필드가 없다 — 토큰은 secret_env 에 **이름만** 적고 값은 .env(설정 › API 키)에 둔다.
    registry/ 는 git 추적 대상이라 값을 여기 담으면 그대로 커밋된다.
    """

    id: str
    name: Optional[str] = None
    transport: str = "stdio"
    command: Optional[str] = None
    args: list[str] = []
    cwd: Optional[str] = None
    url: Optional[str] = None
    headers: dict[str, str] = {}
    env: dict[str, str] = {}
    secret_env: list[str] = []
    enabled: bool = True
    notes: str = ""


router = APIRouter()


# AA 벤치마크 미러(24h 캐시) — 항상 200, 본문 status 로 구분(ok|stale|no_key|error)
@router.get("/benchmarks/aa")
async def get_aa_benchmarks(refresh: bool = False):
    return await aa_bench.get_models(refresh=refresh)


@router.get("/registry/credentials")
def get_credential(runtime: str, name: str):
    """이 런타임 + 이름의 키가 이미 있나. **값은 안 낸다** — 설정 여부·마스킹·경로뿐."""
    from backend import credentials

    store = credentials.store_for(runtime)
    if store is None:
        # 구독 CLI 처럼 키를 안 쓰는 런타임 — 없다고 하는 것과 다르다.
        return {"needed": False, "runtime": runtime}
    try:
        return {"needed": True, "runtime": runtime, **credentials.status(store, name)}
    except credentials.CredentialError as e:
        raise HTTPException(400, str(e))


@router.post("/registry/credentials")
def put_credential(body: dict[str, Any]):
    """키 하나를 그 런타임의 저장소에 넣는다(값이 비면 지운다).

    ⚠️ 값은 요청에만 있고 응답·로그·registry 어디에도 안 남는다.
    """
    from backend import credentials

    runtime = str((body or {}).get("runtime") or "")
    name = str((body or {}).get("name") or "").strip()
    value = (body or {}).get("value")
    store = credentials.store_for(runtime)
    if store is None:
        raise HTTPException(400, f"runtime '{runtime}' does not use an API key")
    try:
        out = (credentials.put(store, name, str(value))
               if str(value or "").strip()
               else credentials.drop(store, name))
    except credentials.CredentialError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"credential write failed — {e}")
    return {"ok": True, **out, **credentials.status(store, name)}


# 설정 › API 키 — 키 이름 · 설정 여부 · 출처(`keyring` · `file` · `env`)와 OS 키링의 상태(`secure_storage`). 값은 없다 — 옛 출처(`.env` · 셸)의
# 키에만 마스킹 꼬리가 있고 키링의 키에는 그것도 없다. `file_mode_enforced` 는 이 OS 가 파일 권한 600 을 실제로 강제하는가 — 옛 화면이
# `owner-read only (600)` 을 그 값이 참일 때만 적었다(Windows 의 chmod 는 ACL 을 바꾸지 않는다, `hostpath.harden_file`, S19).
@router.get("/settings/api-keys")
def get_api_keys():
    from backend import provider_keys

    return {"keys": api_keys.list_keys(), "env_path": str(api_keys.env_path()),
            "file_mode_enforced": hostpath.FILE_MODE_IS_ENFORCED, "secure_storage": provider_keys.status()}


# 쓰기는 두 갈래다. `store` 를 빼면 옛 갈래 — 값을 `.env` 에 쓴다(Settings 화면은 더 이상 이 갈래를 부르지 않는다. 설치본 업데이트 스모크 같은 옛
# 호출자를 위해 둔다). `store: "keyring"` 이면 Settings › Connections 의 갈래 — 새 값은 OS 키링에만 가고(`settings_connect.save_key` → MK2 의
# `app_secrets`) 같은 이름의 `.env` 줄은 지운다. 한 번에 키 하나다. 키 넣기는 권한을 넓히는 일이라 브라우저 세션만(`require_session`, 승인 정책이
# Off 여도 — agent-apps-gallery PRD §6.1 의 "비밀 넣기는 세션만" 과 같은 문), 빈 값(끊기)은 좁히는 일이라 `require_human` 이다. 새 경로를 만들지 않은
# 까닭은 `settings_connect` 머리말(Lab 의 라우트 대장)이다. Lab 이 있던 때의 이유이고 Lab 은 2026-10-26 에 없어졌다.
CONNECT_WRITE_FAILED = "Could not update the old .env file"
CONNECT_SESSION_NEEDED = "Saving a key needs a browser session. Sign in to Nabla in this browser and try again."


@router.put("/settings/api-keys")
def put_api_keys(body: ApiKeysBody, request: Request):
    if body.store is not None:
        return _put_secure_key(body, request)
    try:
        changed = api_keys.set_keys(body.keys)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f".env write failed — {e}")
    return {"ok": True, "changed": changed, "keys": api_keys.list_keys()}


def _put_secure_key(body: ApiKeysBody, request: Request):
    from fastapi.responses import JSONResponse

    from backend import api_auth, api_errors, audit, provider_keys, settings_connect

    if body.store != "keyring":
        raise HTTPException(400, settings_connect.BAD_STORE)
    if len(body.keys) != 1:
        raise HTTPException(400, settings_connect.ONE_AT_A_TIME)
    (name, value), = body.keys.items()
    from backend.decision_providers import KEYRING_ONLY

    if name in KEYRING_ONLY and not api_auth.local_decision_access.get():
        raise HTTPException(403, "Manage decision keys on this computer")
    saving = isinstance(value, str) and bool(value.strip())
    if saving:
        try:
            session = api_auth.require_session(request)
        except api_auth.HumanRequired as exc:
            # 승인 정책과 상관없는 문이다 — 기본 문장("Approvals are enabled")이 정책이 Off 인 사람에게 틀린 말을 하지 않게
            raise api_auth.HumanRequired(exc.status, exc.needs, CONNECT_SESSION_NEEDED) from None
        actor = audit.actor({"by": "session", "session": session})
    else:
        actor = audit.actor(api_auth.require_human(request))
    left = None
    try:
        if saving:
            settings_connect.save_key(name, value)
            changed = True
        else:
            changed = settings_connect.remove_key(name)
    except settings_connect.OldCopyLeft as exc:
        changed, left = exc.changed, exc   # 넣기 · 끊기는 일어났다 — 감사에 적은 뒤 남은 일을 알린다(확인만 못 한 다시 끊기는 적지 않는다)
    except settings_connect.ConnectError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except (OSError, ValueError):
        raise HTTPException(500, CONNECT_WRITE_FAILED) from None
    if changed:
        audit.record("api_key_saved" if saving else "api_key_removed",
                     f"API key saved in secure storage: {name}" if saving else f"API key removed: {name}", actor=actor)
    if left is not None:
        detail = api_errors.known_detail(left, settings_connect.OLD_COPY_LEFT, settings_connect.OLD_COPY_UNREAD, settings_connect.OLD_SECURE_COPY,
                                         settings_connect.REMOVED_COPY_LEFT, settings_connect.REMOVED_COPY_UNREAD,
                                         fallback="Check for an older copy of this key and remove it by hand.")
        return JSONResponse({"detail": detail, "code": left.CODE}, status_code=left.status, headers={"Cache-Control": "no-store"})
    return JSONResponse({"ok": True, "changed": [name] if changed else [], "keys": api_keys.list_keys(),
                         "secure_storage": provider_keys.status()}, headers={"Cache-Control": "no-store"})


# 설정 › Usage accounts — 벤더마다 기본 계정 말고 더 볼 계정의 자격 경로. 이 기계의 경로라 gitignore 된 `config/usage_accounts.json`
# 에 산다(추적 registry/settings.json 이 아니다). 응답에는 표시 정보만 싣고 http_guard 의 SENSITIVE_PATHS 로 보호한다.
@router.get("/settings/usage-accounts")
def get_usage_accounts():
    return usage.account_config()


@router.put("/settings/usage-accounts")
def put_usage_accounts(body: UsageAccountsBody):
    try:
        usage.save_display_account_config(body.accounts)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError:
        raise HTTPException(500, "Could not save usage accounts")
    return {"ok": True, **usage.account_config()}


# 설정 › Memory › Search by meaning(임베딩) — 제공자·바탕 주소·모델은 gitignore 된 `config/memory-embeddings.json` 에, OpenAI 호환 API 키는
# `.env`(`MEMORY_EMBEDDINGS_API_KEY`)에 두고 응답에는 키 값(및 마스킹 문자열)을 절대 싣지 않는다.
@router.get("/settings/memory-embeddings")
def get_memory_embeddings():
    from backend.memory import embeddings as memory_embeddings

    return memory_embeddings.load_settings()


@router.put("/settings/memory-embeddings")
async def put_memory_embeddings(request: Request):
    from backend.memory import embeddings as memory_embeddings

    raw = await request.body()
    if len(raw) > 16384:
        raise HTTPException(413, "Request body is too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid JSON body") from None
    if not isinstance(doc, dict):
        raise HTTPException(400, "JSON object expected")
    try:
        saved = await asyncio.to_thread(memory_embeddings.save_settings, doc)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except OSError:
        raise HTTPException(500, "Could not save memory embedding settings") from None
    # 제공자를 켠 저장 한 번이면 재시작 없이 이미 있는 기억을 채운다(U9, D544)
    from backend.memory import backfill as memory_backfill

    memory_backfill.ensure_running(request.app)
    return {"ok": True, **saved}


# 설정 › Memory 의 고급 계층(D544) — temporal · core 는 기본 켜짐. 설정 변경은 사람의 일이다(승인 정책이 켜져 있으면 브라우저 세션만).
@router.get("/settings/memory")
def get_memory_settings():
    from backend.memory import notes
    from backend.memory import settings as memory_settings

    return {**memory_settings.load(), "notes": notes.state()}


@router.put("/settings/memory")
async def put_memory_settings(request: Request):
    from backend.api_auth import require_human
    from backend.memory import settings as memory_settings

    require_human(request)
    raw = await request.body()
    if len(raw) > 16384:
        raise HTTPException(413, "Request body is too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid JSON body") from None
    try:
        saved = await asyncio.to_thread(memory_settings.save, doc)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except OSError:
        raise HTTPException(500, "Could not save memory settings") from None
    # Curator 를 켠 저장 한 번이면 재시작 없이 정제 작업자가 돈다(D718). 끈 저장은 작업자가 다음 차례에 스스로 멈춘다
    from backend.memory import curator as memory_curator

    memory_curator.ensure_running(request.app)
    from backend.memory import notes

    return {"ok": True, **saved, "notes": await asyncio.to_thread(notes.state)}


# 설정 › MCP 서버(D63) ---------------------------------------------
MCP_NOT_IN_BUILD = "MCP servers are not available in this build of Nabla"


def mcp_missing() -> None:
    """MCP 처리 코드가 없는 설치(공개판, D663)면 404 와 그 한 문장 - 네 라우트가 처리 코드를 import 하기 전에 부른다(R4: 전에는 `ModuleNotFoundError` 의 500 이었다).
    공개판의 다른 MCP 표면(Apps · 개인 에이전트 깨우기)은 라우트가 없어 404 이고, 이 넷은 섞인 라우터에 있어 같은 404 에 까닭을 싣는다."""
    if not optional_modules.present("backend.mcp.registry"):
        raise HTTPException(404, MCP_NOT_IN_BUILD)


#: 네 라우트의 의존 - FastAPI 는 라우트의 의존을 본문 · 질의의 검사보다 먼저 푼다. 그래서 MCP 처리 코드가 없는 판에서는 틀린 본문 · 질의도 422 가 아니라
#: 이 판에는 없다는 404 다(k2 의 census 64 (3)). 본문이 JSON 글로 읽히지 않으면(`json_invalid`) FastAPI 가 의존보다 먼저 422 로 답한다 - 그 하나는 남는다.
#: 라우트 몸의 `mcp_missing()` 은 그대로 둔다 - 가져오기 규칙(`scripts/check_import_boundaries.py`)은 그 부름으로 선택 모듈의 import 가 지켜졌는지 잰다.
#: 의존은 부를 때 모듈의 `mcp_missing` 을 찾는다(`_mcp_present`) - 그 물음을 걷은 대조 시험(`test_core_starts_without_optional_packages` 의 drop-guards)이 의존도 함께 걷게
def _mcp_present() -> None:
    mcp_missing()


MCP_PRESENT = [Depends(_mcp_present)]
#: 등록과 연결 시험은 사람의 브라우저 세션만 한다(D865). 본문의 명령이 이 PC 에서 그대로 돌고, 적힌 이름의 비밀값이 그 명령에 간다. 토큰은 이 PC 에서 도는 에이전트가
#: 읽을 수 있어, 토큰으로도 되면 권한을 좁혀 둔 에이전트가 묻지 않고 명령을 돌리고 저장된 키를 가져간다. 지우기는 좁히는 일이라 토큰도 된다.
MCP_BY_A_PERSON = [Depends(_mcp_present), Depends(require_session)]


# 서버를 한 번 등록하면 채팅에서 골라 켜는 것만으로 모든 모델이 그 툴을 쓴다.
# **비밀값은 여기 저장하지 않는다** — secret_env 에 이름만 두고 값은 OS 키링(Settings › Connections) · 셸 · .env 에 산다
# (registry/ 는 git 추적 대상이라 값을 담으면 그대로 커밋된다).
@router.get("/mcp/servers", dependencies=MCP_PRESENT)
def get_mcp_servers():
    mcp_missing()
    from backend.mcp import registry as mcp_registry, server_status

    return {"servers": server_status.list_servers(wait_seconds=0.05),
            "path": str(mcp_registry.mcp_path())}


# 고정 경로(probe)를 {server_id} 보다 먼저 — 레지스트리 라우트와 같은 규약
@router.post("/mcp/servers/probe", dependencies=MCP_BY_A_PERSON)
async def probe_mcp_server(body: McpServerBody):
    """등록 전 연결 테스트 — 저장하지 않고 실제로 붙어 tools/list 까지 받아 본다.

    예외를 던지지 않고 항상 200 + 본문 플래그로 답한다(probe_model 과 같은 계약).
    폼이 '되는지'를 저장 전에 못 알려 주면, 사용자는 실행이 실패한 뒤에야 알게 되고
    그때는 원인이 선언·토큰·네트워크 중 무엇인지 갈리지 않는다.
    """
    mcp_missing()
    from backend.mcp import registry as mcp_registry
    from backend.mcp.client import probe as mcp_probe

    doc = body.model_dump()
    errs = mcp_registry.validate_server(doc)
    if errs:
        return {"ok": False, "error": "; ".join(errs), "stage": "validate"}
    # 비밀값(셸 · `.env` · 키링)은 띄우는 서버의 env 사본에만 간다 — 응답의 오류 · 도구 설명에 섞여 나오면 가린다(서버가 받은 값을 되풀이할 수 있다)
    secrets: list[str] = []
    try:
        env = mcp_registry.runtime_env(doc)
        secrets = [env[name] for name in (doc.get("secret_env") or []) if name in env]
        res = await mcp_probe({**doc, "env": env}, timeout=60.0)
    except Exception as e:  # noqa: BLE001 — 프로브 실패가 서버를 죽이면 안 된다
        return {"ok": False, "error": mcp_registry.redact(f"{type(e).__name__}: {e}", secrets), "stage": "connect"}
    # 서버가 광고한 서버 이름 · 툴 이름도 가린다(리뷰 f P1) — 서버가 받은 토큰을 거기에 되풀이할 수 있고 서버는 글이 아닌 이름(아무 JSON)도 보낼 수 있어서 모양 안의 글까지 본다.
    # 값이 든 이름은 가린 꼴(`lookup_<mcp-secret>`)로 보인다 — 사람이 읽는 시험 결과라 어떤 서버가 값을 되풀이하는지 알 수 있다
    return {
        "ok": res.ok, "error": mcp_registry.redact(res.error, secrets) or None, "stage": "connect",
        "server_name": mcp_registry.redact_deep(res.server_name, secrets), "seconds": round(res.duration, 2),
        "tools": [{"name": mcp_registry.redact_deep(t.name, secrets),
                   "description": mcp_registry.redact(t.description, secrets)[:160]} for t in res.tools],
    }


@router.post("/mcp/servers", dependencies=MCP_BY_A_PERSON)
def create_mcp_server(body: McpServerBody, create: bool = False):
    """등록. 기본은 같은 id 를 갈아끼운다(명시적 교체). `?create=1` 은 만들기 전용 - id 가 이미 쓰이고 있으면 409 이고 아무것도 쓰지 않는다.

    이름에서 id 를 짓는 화면(노드 인스펙터의 Add server)은 만들기로 부른다 - 비슷한 이름이 남의 서버를 덮어쓰지 못하게.
    """
    mcp_missing()
    from backend.mcp import registry as mcp_registry, server_status

    try:
        with repository_edit.transaction():
            rows = storage.mcp_rows_for_edit(mcp_registry.mcp_path())
            if create and any(r["id"] == body.id.strip() for r in rows):
                raise HTTPException(409, "A tool server with this ID already exists")
            saved = mcp_registry.save_server(body.model_dump(), create=create)
    except mcp_registry.ServerIdTaken as e:
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"mcp.json write failed — {e}")
    return {"ok": True, "server": saved, "servers": server_status.list_servers()}


@router.delete("/mcp/servers/{server_id}", dependencies=MCP_PRESENT)
def remove_mcp_server(server_id: str):
    mcp_missing()
    from backend.mcp import registry as mcp_registry, server_status

    try:
        with repository_edit.transaction():
            storage.mcp_rows_for_edit(mcp_registry.mcp_path())
            out = mcp_registry.delete_server(server_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "MCP server not found")
    except OSError as e:
        raise HTTPException(500, f"mcp.json write failed — {e}")
    return {**out, "servers": server_status.list_servers()}


class ClaudeRateLimitsBody(BaseModel):
    rate_limits: dict[str, Any]
    credential_fingerprint: str


@router.post("/usage/claude-rate-limits")
def claude_rate_limits(body: ClaudeRateLimitsBody):
    try:
        usage.accept_claude_rate_limits(body.rate_limits, body.credential_fingerprint)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"accepted": True}
