"""계정 카탈로그 API. 활성화·등록은 기존 사람 확인 정책을 따른다."""
from fastapi import APIRouter, HTTPException, Request

from backend.accounts import names, store

router = APIRouter()


@router.post("/agent-catalog/{harness_id}/accounts")
def register_account(harness_id: str, request: Request, body: dict):
    from backend import agent_catalog
    from backend.api_auth import require_human
    require_human(request)
    try:
        saved = store.register(harness_id, body)
        # 빠른 추가(`{"auto": true}`)는 서버가 아이디를 고른다 - 화면이 새 계정의 줄에서 로그인 카드를 열도록 그 아이디를 함께 싣는다
        return {**agent_catalog.snapshot(), "account_id": saved["id"]}
    except (store.DuplicateAccountError, store.AccountVerificationError) as exc:
        raise HTTPException(409, str(exc))
    except OSError:
        raise HTTPException(409, "Could not update local account state. Try again.")
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


@router.put("/agent-catalog/accounts/{agent_id}/enabled")
def account_enabled(agent_id: str, request: Request, body: dict):
    from backend import agent_catalog
    from backend.api_auth import require_human
    if body.get("enabled") is True:
        require_human(request)
    try:
        store.set_enabled(agent_id, body.get("enabled"))
        return agent_catalog.snapshot()
    except (store.DuplicateAccountError, store.AccountVerificationError) as exc:
        raise HTTPException(409, str(exc))
    except OSError:
        raise HTTPException(409, "Could not update local account state. Try again.")
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


RELINK_SESSION_ONLY = ("Changing an account's folder changes which sign-in the account uses, so it needs a signed-in browser session. "
                       "An API token or a tailnet identity cannot do it")


@router.put("/agent-catalog/accounts/{agent_id}/config_dir")
def account_config_dir(agent_id: str, request: Request, body: dict):
    """등록된 계정을 이미 있는 다른 폴더에 다시 잇는다(D483). 어떤 로그인을 쓸지 바뀐다 - 승인 정책이 Off 여도 **브라우저 세션만** 연다.
    다른 허락 문(`require_human`)은 Off 에서 토큰 · tailnet 신원도 통과시키지만, 에이전트는 로컬 명령으로 토큰 파일을 읽을 수 있어 토큰이 사람으로 쳐지면
    에이전트가 자기가 쓸 로그인을 스스로 고르게 된다."""
    from backend import agent_catalog
    from backend.api_auth import require_session
    require_session(request, RELINK_SESSION_ONLY)
    try:
        store.relink(agent_id, body)
        return agent_catalog.snapshot()
    except (store.DuplicateAccountError, store.AccountVerificationError) as exc:
        raise HTTPException(409, str(exc))
    except OSError:
        raise HTTPException(409, "Could not update local account state. Try again.")
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


RENAME_SESSION_ONLY = "Renaming an account needs a signed-in browser session. An API token or a tailnet identity cannot do it"


@router.put("/agent-catalog/accounts/{agent_id}/name")
def account_name(agent_id: str, request: Request, body: dict):
    """계정에 이름을 붙인다(D884). 사람이 제 계정을 가려보려고 적는 말이라 승인 정책이 Off 여도 **브라우저 세션만** 연다."""
    from backend import agent_catalog
    from backend.api_auth import require_session
    require_session(request, RENAME_SESSION_ONLY)
    try:
        names.rename(agent_id, body)
        return agent_catalog.snapshot()
    except OSError:
        raise HTTPException(409, "Could not update local account state. Try again.")
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))
