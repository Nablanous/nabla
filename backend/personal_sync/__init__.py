"""Personal sync & cloud-to-PC dispatch foundation (NPP-9).

AWS Nabla acts as the canonical store for tenant-scoped personal-assistant data;
PC Nabla connects outward only over HTTPS pull to maintain a read-only replica,
submit bounded change proposals through a durable outbox, and receive
policy-gated, human-confirmed local execution requests.

Both capabilities are disabled by default (`NABLA_PERSONAL_SYNC=0`,
`NABLA_PC_DISPATCH=0`) and are not wired into the live server's routers or
startup sequence until staged enablement is approved.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

ENV_PERSONAL_SYNC = "NABLA_PERSONAL_SYNC"
ENV_PC_DISPATCH = "NABLA_PC_DISPATCH"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _flag(name: str, env: Optional[Mapping[str, str]] = None) -> bool:
    source = os.environ if env is None else env
    raw = source.get(name)
    if raw is None:
        return False
    return str(raw).strip().lower() in _TRUTHY


def sync_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True only when `NABLA_PERSONAL_SYNC` is explicitly enabled."""
    return _flag(ENV_PERSONAL_SYNC, env)


def dispatch_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True only when `NABLA_PC_DISPATCH` is explicitly enabled."""
    return _flag(ENV_PC_DISPATCH, env)


__all__ = [
    "ENV_PC_DISPATCH",
    "ENV_PERSONAL_SYNC",
    "dispatch_enabled",
    "sync_enabled",
]
