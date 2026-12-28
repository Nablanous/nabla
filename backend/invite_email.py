"""초대 이메일 발송 이음매(D482 · D680). 등록된 발송기가 없으면 복사 폴백("pending")만 돌려준다."""
from __future__ import annotations

import inspect
import threading
from pathlib import Path
from typing import Any, Callable

# 이전 구현의 이름도 자식 환경·일반 키 슬롯에서 계속 차단한다. 이 모듈은 그 값을 읽지 않는다.
KEY_ENV = "NABLA_SUPABASE_SERVICE_ROLE_KEY"

_sender: Callable[..., str] | None = None
_lock = threading.Lock()


def register_sender(fn: Callable[..., str] | None) -> None:
    """초대 메일 발송기 하나를 등록하거나 비운다(D680). 공개판 · SMTP 미등록 설치는 None 그대로다."""
    global _sender
    if fn is not None and not callable(fn):
        raise TypeError("invite email sender must be callable or None")
    with _lock:
        _sender = fn


def current_sender() -> Callable[..., str] | None:
    """지금 등록된 발송기(없으면 None)."""
    with _lock:
        return _sender


def send(
    email: str,
    url: str,
    *,
    inviter: str | None = None,
    org_name: str | None = None,
    root: Path | None = None,
    relay: str | None = None,
    expires_at: str | None = None,
) -> str:
    """등록된 발송기가 없으면 환경·키·네트워크에 닿지 않고 복사 폴백("pending")만 제공한다.
    발송기가 등록돼 있으면 그 결과를 그대로 돌려준다("sent" | "failed" | "pending"). `relay` 는 이 PC 로 들어오는 링크(D780)를 보낼 때의 Nabla Connect 주소이고,
    `expires_at` 은 그 링크의 기한이다."""
    with _lock:
        sender = _sender
    if sender is None:
        return "pending"
    kwargs: dict[str, Any] = {}
    if inviter is not None:
        kwargs["inviter"] = inviter
    if org_name is not None:
        kwargs["org_name"] = org_name
    if root is not None:
        kwargs["root"] = root
    if relay is not None:
        kwargs["relay"] = relay
    if expires_at is not None:
        kwargs["expires_at"] = expires_at
    if kwargs:
        try:
            params = inspect.signature(sender).parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if not accepts_var_kw:
                kwargs = {k: v for k, v in kwargs.items() if k in params}
        except (TypeError, ValueError):
            kwargs = {}
    return sender(email, url, **kwargs)
