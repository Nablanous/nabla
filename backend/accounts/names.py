"""계정의 이름(D884). 사람이 붙이는 것은 짧은 이름표 하나다 - 등록의 이름은 `<CLI 의 이름> · <이름표>` 이고, 이름표가 없는 등록은 CLI 의 이름 그대로다.

CLI 의 기본 폴더를 쓰는 첫 계정이든 제 폴더를 가진 계정(`config/agent-accounts`)이든 규칙이 같다. Agent Hub 의 목록은 `title` 을, Chat 은 `Claude Code (<이름표>)` 를 보인다."""
from __future__ import annotations

from typing import Any

from backend import harness_catalog, repository_edit, roster, text_clean

_JOIN = " · "
#: 이름이 프로필을 따르는 CLI - 로스터가 `Hermes · <프로필>` 로 되돌려 읽는다(`roster.normalize_hermes_agent`)
_PROFILE_NAMED = ("hermes",)
#: `text_clean` 이 두는 글자 가운데 빈칸으로 보이는 것(한글 채움 문자 · 빈 점자)과 저장할 수 없는 반쪽 글자
_BLANK = dict.fromkeys((0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0, *range(0xD800, 0xE000)))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _cli(doc: dict[str, Any]) -> str | None:
    from backend import agent_catalog

    return agent_catalog._harness_of(doc)


def _own(hid: str | None) -> tuple[str, ...]:
    """그 CLI 의 등록에 저절로 붙는 이름들. 맨 앞이 새로 짓는 이름의 머리다."""
    from backend import agent_catalog

    row = harness_catalog.get(hid) if hid else None
    if row is None:
        return ()
    listed = next((one["name"] for one in agent_catalog.CATALOG if one["id"] == hid), "")
    return tuple(dict.fromkeys(name for name in (harness_catalog.display_name(row), _text(row.get("name")), listed) if name))


def _tail(name: str, own: tuple[str, ...]) -> str:
    """`<CLI 의 이름> · <이름표>` 에서 이름표. 그 꼴이 아니면 빈 글이다."""
    for head in (f"{one}{_JOIN}" for one in own):
        if name[:len(head)].casefold() == head.casefold():
            return name[len(head):].strip()
    return ""


def _typed(body: Any) -> str | None:
    """사람이 적은 이름 - 보이지 않는 글자를 걷은 한 줄. 꼴이 틀렸거나 보이는 글자가 없으면 None 이다."""
    from backend import usage

    text = usage._clean_text(body.get("name"), 80) if isinstance(body, dict) and set(body) == {"name"} else None
    return text_clean.one_line(text.translate(_BLANK), 80) or None if text else None


def given(doc: dict[str, Any]) -> str:
    """사람이 붙인 이름표. 없으면 빈 글이다."""
    if isinstance(doc.get("account"), dict):
        return _text(doc["account"].get("label"))
    name = _text(doc.get("name"))
    return _tail(name, _own(_cli(doc))) if _JOIN in name else ""


def title(doc: dict[str, Any]) -> str:
    """목록의 한 줄에 서는 이름 - 이름표, 없으면 등록의 이름(CLI 의 이름이거나 사람이 통째로 지은 이름)이다."""
    return given(doc) or _text(doc.get("name")) or str(doc.get("id") or "")


def program(doc: dict[str, Any]) -> str:
    """그 계정이 도는 CLI 의 이름. 팀장의 지침처럼, 사람이 이름을 바꿔도 도는 대화를 다시 열 까닭이 없어야 하는 글이 쓴다."""
    return next(iter(_own(_cli(doc))), "") or title(doc)


@repository_edit.serialized
def rename(agent_id: str, body: Any) -> dict[str, Any]:
    """계정에 이름을 붙인다. 바뀌는 것은 이름뿐이라 로그인을 다시 묻지 않고, 이 계정을 쓰는 대화와 에이전트는 하던 대로 돈다(`roster.rename_agent`).

    첫 계정에 CLI 의 이름을 도로 적으면 이름표를 떼고 처음 이름으로 돌아간다. 제 폴더를 가진 계정은 이름표가 늘 있어야 한다."""
    from backend import agent_catalog

    label = _typed(body)
    if label is None:
        raise ValueError("Send a name of 1 to 80 characters")
    doc = roster.get_agent(agent_id)
    hid = _cli(doc) if doc is not None else None
    if doc is None or hid is None or doc.get("source") != roster.USER_SOURCE:
        raise ValueError("This is not an account")
    if hid in _PROFILE_NAMED:
        raise ValueError("Hermes takes its name from the profile")
    own = _own(hid)
    while tail := _tail(label, own):
        label = tail
    plain = label.casefold() in {name.casefold() for name in own}
    if plain and isinstance(doc.get("account"), dict):
        raise ValueError(f"Choose a name other than {own[0]}")
    here = {"id": hid, "distro": (doc.get("engine") or {}).get("wsl_distro")}
    taken = {title(other).casefold() for other in agent_catalog._agents_for(here) if other.get("id") != doc.get("id")}
    if not plain and label.casefold() in taken:
        raise ValueError(f"Another account is already named {label}")
    return roster.rename_agent(doc["id"], own[0] if plain else f"{own[0]}{_JOIN}{label}", label)
