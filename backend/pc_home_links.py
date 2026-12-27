"""한 사람에게 연결된 컴퓨터들의 기록(D870) - 게이트웨이의 `config/pc-home/computers/<person>.json`.

**기본 컴퓨터**(컴퓨터를 적지 않은 호출이 가는 곳)는 지금처럼 `homes/<person>.json` 한 파일이고, 이 기록은 그 옆에 선다: 연결된 컴퓨터 모두, 컴퓨터마다 마지막으로 본 이름 · 운영체제 ·
Nabla 버전, 앱마다 따로 고른 컴퓨터, 그 사람의 컴퓨터가 알려 준 연결되지 않은 컴퓨터. 옛 게이트웨이는 이 파일을 모른 채 기본 컴퓨터를 그대로 읽는다 - 서버를 되돌려도 연결을 잃지 않는다.

- 여기 서는 연결은 그 컴퓨터가 제 허락을 갖고 게이트웨이의 서명된 확인에 답한 것뿐이다(`pc_home._promote_offer`).
- 컴퓨터가 보낸 이름은 남이 쓴 글이다. 쓰기 전에 여기서 한 번 거른다(`about`). 컴퓨터는 제 이름만 말한다 - 연결된 다른 컴퓨터의 이름은 고치지 못한다(`others` 는 연결되지 않은 것만).
- 짝을 끊은 컴퓨터는 이름과 버전이 지워지고 기록에서 빠진다. 기본 컴퓨터만 끊겼다는 표시(`left`)로 남는다 - 새 기본은 사람이 고르거나, 새로 연결한 컴퓨터가 된다.
- 파일 잠금은 부르는 `pc_home` 이 쥔다 - 기본 컴퓨터의 파일과 함께 고치는 자리가 있다.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Optional

from backend import atomic_io, connect_protocol as cp, engine_delegation as ed, tasks, text_clean

SCHEMA = 1
MAX_LINKED = 8                       # 한 사람에게 연결된 컴퓨터
MAX_OTHERS = 16                      # 기억하는 연결되지 않은 컴퓨터(릴레이가 한 계정에 돌려주는 수와 같다)
MAX_APPS = 128                       # 컴퓨터를 따로 고른 앱
NAME_CHARS = 60
SYSTEMS = {"windows": "Windows", "darwin": "macOS", "macos": "macOS", "linux": "Linux"}
_VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}(?:[-+.][0-9A-Za-z]{1,16}){0,3}")


# ── 컴퓨터가 댄 말 ─────────────────────────────────────────────────────────────
def is_device(value: Any) -> bool:
    return isinstance(value, str) and cp._DEVICE_ID_RE.fullmatch(value) is not None


def clean_name(value: Any) -> str:
    """컴퓨터의 이름 한 줄 - 보이지 않는 글자 · 줄바꿈 · 큰따옴표를 걷고 60자로 자른다. 기기 id 꼴의 이름은 이름이 아니다(다른 컴퓨터의 id 를 제 이름이라고 하지 못한다)."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", text_clean.strip(value[:400])[0]).replace('"', "'")
    text = " ".join(text.split())[:NAME_CHARS].rstrip()
    return "" if is_device(text) else text


def about(raw: Any) -> dict[str, str]:
    """컴퓨터가 댄 제 소개(`{name, platform, version}`)에서 믿을 수 있는 꼴만 → `{name?, os?, version?}`."""
    if not isinstance(raw, Mapping):
        return {}
    name, version = clean_name(raw.get("name")), raw.get("version")
    system = SYSTEMS.get(str(raw.get("platform") or raw.get("os") or "").strip().lower())
    return {**({"name": name} if name else {}), **({"os": system} if system else {}),
            **({"version": version} if isinstance(version, str) and _VERSION.fullmatch(version) else {})}


def _key(name: str) -> str:
    return unicodedata.normalize("NFKC", clean_name(name)).casefold()


def find(rows: list[dict[str, Any]], wanted: str) -> list[dict[str, Any]]:
    """앱이 적은 이름이나 id 에 맞는 컴퓨터들. 이름은 대소문자와 앞뒤 · 겹친 빈칸을 가리지 않고, 기기 id 꼴의 말은 id 로만 본다."""
    wanted = wanted.strip().strip("\"'").strip()
    if is_device(wanted):
        return [row for row in rows if row["device"] == wanted]
    key = _key(wanted)
    return [row for row in rows if key and _key(row.get("name") or "") == key]


# ── 기록 ──────────────────────────────────────────────────────────────────────
def _path(base: Path, person: str) -> Path:
    return base / "computers" / f"{person}.json"


def _at(value: Any) -> int:
    return value if type(value) is int and value > 0 else 0


def load(base: Path, person: str, tenant: str) -> dict[str, Any]:
    """`{linked, seen, apps, others}` - 없거나 깨졌거나 다른 구역의 것이면 빈 기록이다. 지금 읽지 못하면 OSError 를 올린다(빈 기록으로 덮지 않는다)."""
    out: dict[str, Any] = {"linked": {}, "seen": {}, "apps": {}, "others": []}
    if not tasks.valid_connection_id(person):
        return out
    try:
        doc = json.loads(_path(base, person).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return out
    if not isinstance(doc, dict) or doc.get("person") != person or doc.get("tenant") != tenant:
        return out
    parts = {key: doc[key] if isinstance(doc.get(key), dict) else {} for key in ("linked", "seen", "apps")}
    out["linked"] = {device: {"home": row["home"], "paired_at": _at(row.get("paired_at"))} for device, row in parts["linked"].items()
                     if is_device(device) and isinstance(row, dict) and isinstance(row.get("home"), str) and ed.HEX.fullmatch(row["home"])}
    out["seen"] = {device: {"left": True} if isinstance(row, dict) and row.get("left") is True else about(row) for device, row in parts["seen"].items() if is_device(device)}
    out["apps"] = {app: device for app, device in parts["apps"].items() if tasks.valid_connection_id(app) and is_device(device)}
    out["others"] = elsewhere(doc.get("others"), ())
    return out


def elsewhere(raw: Any, linked: Any) -> list[dict[str, Any]]:
    """연결되지 않은 컴퓨터의 줄들 `{device, name, os?, online}` - 연결된 컴퓨터의 줄은 버린다."""
    rows: dict[str, dict[str, Any]] = {}
    for row in raw if isinstance(raw, list) else ():
        device = (row.get("device") or row.get("device_id")) if isinstance(row, dict) else None
        if is_device(device) and device not in linked and len(rows) < MAX_OTHERS:
            rows.setdefault(device, {"device": device, **{k: v for k, v in about(row).items() if k != "version"}, "online": row.get("online") is True})
    return list(rows.values())


def save(base: Path, person: str, tenant: str, doc: dict[str, Any]) -> None:
    """기록을 적는다. 연결되지 않은 컴퓨터의 이름 · 버전과 그것을 고른 앱은 함께 지워진다."""
    linked = doc["linked"]
    apps = [(app, device) for app, device in doc["apps"].items() if device in linked]
    (base / "computers").mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_io.write_json(_path(base, person), {
        "schema": SCHEMA, "person": person, "tenant": tenant, "linked": linked,
        "seen": {device: row for device, row in doc["seen"].items() if device in linked and row},
        "apps": dict(apps[-MAX_APPS:]), "others": elsewhere(doc["others"], linked)}, mode=0o600)


def rows(doc: Mapping[str, Any], main: Optional[Mapping[str, Any]], person: str, tenant: str) -> list[dict[str, Any]]:
    """연결된 컴퓨터들 - 기본이 먼저이고 나머지는 먼저 연결한 순서다. 기본 컴퓨터의 연결은 그 파일의 것이 이긴다. 기본의 파일이 없으면 가장 먼저 연결한 것이 기본이다."""
    linked = {device: dict(row) for device, row in doc["linked"].items()}
    if main is not None:
        linked[main["device"]] = {"home": main["home"], "paired_at": _at(main.get("paired_at"))}
    first = main["device"] if main is not None else min(linked, key=lambda device: (linked[device]["paired_at"], device), default=None)
    order = sorted(linked, key=lambda device: (device != first, linked[device]["paired_at"], device))
    return [{"home": linked[device]["home"], "device": device, "person": person, "tenant": tenant, "paired_at": linked[device]["paired_at"],
             "main": device == first, **doc["seen"].get(device, {})} for device in order]


# ── 봇에게 하는 말 ─────────────────────────────────────────────────────────────
def label(row: Mapping[str, Any], linked: list[dict[str, Any]]) -> str:
    """`computer` 칸의 값이자 `computer` 인자로 그대로 되돌려 쓸 수 있는 말 - 이름이고, 이름이 없거나 같은 이름이 둘이면 id 다."""
    name = row.get("name")
    return name if name and len(find(linked, name)) == 1 else row["device"]


def quoted(row: Mapping[str, Any], linked: list[dict[str, Any]]) -> str:
    """문장 속의 컴퓨터. 이름을 모르는 하나뿐인 컴퓨터는 그 사람의 컴퓨터라고만 한다."""
    name = row.get("name")
    if not name:
        return "Your owner's computer" if len(linked) < 2 else "Your owner's main computer" if row.get("left") else f"The computer {row['device']}"
    return f'"{name}"' if len(find(linked, name)) <= 1 else f"\"{name}\" ({row['device']})"
