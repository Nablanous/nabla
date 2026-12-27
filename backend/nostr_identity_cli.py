"""`nabla agents identity list|show` — 에이전트 Nostr 신원의 읽기(D589). 서버 없이 데이터 뿌리의 기록과 이 PC 의 OS 키링을 읽는다.

`show` 는 npub 이 처음 필요한 자리라 신원이 없으면 그 자리에서 만든다(lazy — 키링을 쓸 수 없으면 만들지 않고 알린다). `list` 는 만들지 않는다.
쓰기(앞당겨 만들기 · 바꾸기 · 백업 · 되살리기 · 지우기)는 여기에 없다 — 이 PC 의 브라우저 세션만이다(같은 PC 의 에이전트가 이 CLI 를 부를 수
있다). 출력에 비밀이 없다. 종료 코드는 0(결과) · 1(신원을 읽거나 만들지 못했다) · 2(없는 에이전트 · 사용법).
"""
from __future__ import annotations

import json
import sys
from typing import Any


def _stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def cmd_list(args) -> int:
    from backend import nostr_identity

    try:
        doc = nostr_identity.list_all()
    except nostr_identity.IdentityError as exc:
        _eprint(f"✗ {exc}")
        return 1
    _stdout_utf8()
    if getattr(args, "json", False):
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    rows: list[dict[str, Any]] = doc.get("identities") or []
    width = max([len(f"{row['kind']}/{row['id']}") for row in rows] + [12])
    for row in rows:
        print(f"{(row['kind'] + '/' + row['id']).ljust(width)}  {row['state'].ljust(11)}  {row.get('npub') or '-'}")
    if not doc.get("available"):
        _eprint("! Secure storage is not available on this computer — new identities can't be created here")
    return 0


def cmd_show(args) -> int:
    from backend import nostr_identity

    kind = "platform" if getattr(args, "platform", False) else "roster"
    try:
        subj = nostr_identity.subject(kind, args.id)
    except nostr_identity.IdentityError as exc:
        _eprint(f"✗ {exc}: {args.id}" if exc.status == 404 else f"✗ {exc}")
        return 2 if exc.status == 404 else 1
    try:
        view = nostr_identity.ensure(subj, check=bool(getattr(args, "check", False)))
    except nostr_identity.IdentityError as exc:
        _eprint(f"✗ {exc}")
        return 1
    _stdout_utf8()
    if getattr(args, "json", False):
        print(json.dumps(view, ensure_ascii=False, indent=2))
        return 0 if view.get("npub") else 1
    if view.get("npub"):
        print(view["npub"])
    if view["state"] != "ready":
        _eprint(f"! {view['state']}: {_hint(view['state'])}")
    return 0 if view.get("npub") else 1


def _hint(state: str) -> str:
    from backend import nostr_identity

    return {
        "unavailable": nostr_identity.UNAVAILABLE,
        "key_missing": nostr_identity.KEY_MISSING + " — restore it from a backup in Nabla",
        "mismatch": nostr_identity.KEY_MISMATCH,
        "moved": "The data folder moved — reconnect the key in Nabla",
        "orphaned": "This identity belongs to a removed agent — reuse or delete it in Nabla",
        "deleted": "This identity was deleted",
        "none": "This agent has no Nostr identity yet",
    }.get(state, state)
