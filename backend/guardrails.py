"""주인이 더하는 하드 스톱 가드레일(D610). 기본은 필수 규칙만이고, 이 설정은 승인 사유를 **더하기만** 한다.

하드 스톱 판정기(`backend/hard_stops.py`)의 고정 표는 필수 경우 여섯 - 비밀 · 인증/권한 · 결제/과금/라이선스 · DB/파괴적 데이터 ·
force push/브랜치 삭제 · 되돌릴 수 없는 외부 부수효과 - 만 담는다. 그 밖에 승인을 받고 싶은 것은 이 PC 의
`<NABLA_ROOT>/config/guardrails.json` 에 적는다. 파일은 저장소 밖이라 PR 이 자기 판정 규칙을 바꾸지 못하고, 필수 규칙은 이 파일로 끄지
못한다(끄려면 판정기 자체를 고치는 PR 이 필요하고, 그 PR 은 판정기 경로라 승인 대상이다). 파일이 없으면 필수 규칙만이다.
읽지 못하거나 모르는 키 · 값이 있으면 모든 판정이 승인 필요(`guardrail_config_invalid`)다 - 주인이 더한 가드레일이 조용히 빠지지 않게.

사용법은 `docs/guardrails.md`, 지금 적용되는 정책은 `python -m backend.guardrails` 가 보여 준다.
"""
from __future__ import annotations

import dataclasses
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = 1
FILE_NAME = "guardrails.json"
MAX_BYTES = 65_536
MAX_RULES = 500

# 판정 이유의 영역. `custom` 은 주인이 이름 붙이지 않은 규칙의 영역이다
AREAS = ("auth", "secrets", "payment", "db", "irreversible", "safety", "custom")
# 과제 명세의 동작 어휘. 판정기(`hard_stops._actions`)가 같은 표를 읽는다
ACTIONS = ("edit", "read", "test", "commit", "push", "promote", "release", "publish", "delete", "force",
           "rewrite_history", "external_post", "deploy")
# 이번에 기본에서 뺀 가드레일 - 하나씩 다시 켤 수 있다(기본은 모두 꺼짐)
EXTRAS = {
    "dependency_files": "Dependency manifests and lock files (pyproject.toml, uv.lock, package*.json, ...) need approval",
    "binary_files": "Every binary file needs approval, including images, fonts and other media",
    "test_files": "Test files get the same guard and token analysis as product code",
    "route_changes": "Adding, removing or moving a route registration needs approval",
    "dynamic_calls": "New or changed eval/exec/compile/getattr/setattr/importlib calls need approval",
    "strict_cost_door": "Cost-door callers are judged the old strict way, including generic bypass shapes",
    "new_guard_uses": "New uses of a guard or cost door (new routes, new callers) need approval, not only changed ones",
    "agents_invariants": "Editing the invariants section of AGENTS.md needs approval",
}
_KEYS = {"schema", "extra", "paths", "names", "tokens", "actions", "branches", "note"}
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")


class GuardrailError(ValueError):
    """설정 파일의 문제. 값 자체는 싣지 않는다."""


@dataclass(frozen=True)
class Policy:
    """판정기가 쓰는 정책. 기본값(`DEFAULT`)은 필수 규칙만이다."""
    extras: frozenset[str] = frozenset()
    paths: tuple[tuple[str, str], ...] = ()       # (영역, 경로 무늬)
    names: tuple[tuple[str, str], ...] = ()       # (영역, Python 가드 이름)
    tokens: tuple[tuple[str, str], ...] = ()      # (영역, 바뀐 줄의 낱말)
    actions: frozenset[str] = frozenset()         # 승인이 필요한 과제 동작
    branches: tuple[str, ...] = ()                # push 를 막을 브랜치(`이름` 또는 `접두/*`)
    error: str | None = None                      # 읽지 못한 설정 - 판정은 모두 승인 필요
    source: str = field(default="", compare=False)


DEFAULT = Policy()


def path() -> Path:
    from backend import storage

    return storage.root() / "config" / FILE_NAME


# 규칙 목록마다 값을 담는 칸의 이름 - `{"pattern": …}` · `{"name": …}` · `{"token": …}` (맨 글자도 된다, 영역은 `custom`)
_FIELDS = {"paths": "pattern", "names": "name", "tokens": "token"}


def _rules(value: Any, key: str, check) -> tuple[tuple[str, str], ...]:
    field = _FIELDS[key]
    if not isinstance(value, list) or len(value) > MAX_RULES:
        raise GuardrailError(f"`{key}` must be a list of at most {MAX_RULES} rules")
    result = []
    for item in value:
        if isinstance(item, str):
            item = {field: item}
        if not isinstance(item, dict) or set(item) - {field, "area", "why"} or field not in item:
            raise GuardrailError(f"Each `{key}` rule is a string or an object with `{field}`, `area` and `why`")
        area = item.get("area", "custom")
        if area not in AREAS:
            raise GuardrailError(f"Unknown area in `{key}`; use one of {', '.join(AREAS)}")
        if "why" in item and not isinstance(item["why"], str):
            raise GuardrailError(f"`why` in `{key}` must be text")
        text = item[field]
        if not isinstance(text, str) or not check(text):
            raise GuardrailError(f"Invalid `{field}` in `{key}`")
        result.append((area, text))
    return tuple(result)


def _pattern(text: str) -> bool:
    return (0 < len(text) <= 300 and not text.startswith(("!", "/")) and "\\" not in text and "\0" not in text
            and ".." not in text.split("/"))


def _token(text: str) -> bool:
    return 2 <= len(text) <= 200 and "\n" not in text and "\r" not in text and "\0" not in text


def _branch(text: str) -> bool:
    name = text[:-2] if text.endswith("/*") else text
    return (bool(_BRANCH.fullmatch(name)) and ".." not in name and "//" not in name
            and not name.endswith((".", ".lock", "/")) and name not in {"HEAD", "@"})


def parse(doc: Any) -> Policy:
    """JSON 문서를 정책으로 읽는다. 모르는 키 · 값은 거절한다."""
    if not isinstance(doc, dict) or set(doc) - _KEYS:
        raise GuardrailError("Unknown top-level keys; allowed: " + ", ".join(sorted(_KEYS)))
    if doc.get("schema") != SCHEMA or isinstance(doc.get("schema"), bool):
        raise GuardrailError(f"`schema` must be {SCHEMA}")
    if "note" in doc and not isinstance(doc["note"], str):
        raise GuardrailError("`note` must be text")
    extra = doc.get("extra", {})
    if not isinstance(extra, dict) or set(extra) - set(EXTRAS) or not all(isinstance(value, bool) for value in extra.values()):
        raise GuardrailError("`extra` maps these switches to true or false: " + ", ".join(EXTRAS))
    actions = doc.get("actions", [])
    if not isinstance(actions, list) or not all(isinstance(item, str) and item in ACTIONS for item in actions):
        raise GuardrailError("`actions` lists task actions from: " + ", ".join(ACTIONS))
    branches = doc.get("branches", [])
    if (not isinstance(branches, list) or len(branches) > MAX_RULES
            or not all(isinstance(item, str) and _branch(item) for item in branches)):
        raise GuardrailError("`branches` lists branch names or `prefix/*`")
    return Policy(extras=frozenset(key for key, value in extra.items() if value),
                  paths=_rules(doc.get("paths", []), "paths", _pattern),
                  names=_rules(doc.get("names", []), "names", lambda text: bool(_NAME.fullmatch(text)) and len(text) <= 200),
                  tokens=_rules(doc.get("tokens", []), "tokens", _token),
                  actions=frozenset(actions), branches=tuple(branches))


def load(file: Path | None = None) -> Policy:
    """설정 파일을 읽는다. 없으면 기본, 읽지 못하거나 틀리면 `error` 가 찬 정책(판정은 모두 승인 필요)이다."""
    target = file or path()
    try:
        if not target.exists():
            return DEFAULT
        if not target.is_file():
            raise GuardrailError("The guardrail file is not a regular file")
        raw = target.read_bytes()
        if len(raw) > MAX_BYTES:
            raise GuardrailError(f"The guardrail file is larger than {MAX_BYTES} bytes")
        policy = parse(json.loads(raw.decode("utf-8")))
        return dataclasses.replace(policy, source=str(target))
    except GuardrailError as exc:
        return Policy(error=str(exc), source=str(target))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return Policy(error="The guardrail file is unreadable or not valid JSON", source=str(target))


def current() -> Policy:
    """판정할 때마다 다시 읽는다 - 주인이 고친 설정이 다음 판정부터 바로 쓰인다."""
    return load()


def describe(policy: Policy) -> dict[str, Any]:
    """지금 적용되는 정책(사람이 읽는 꼴). 필수 규칙은 판정기의 표 그대로라 이름만 적는다."""
    return {"file": policy.source or str(path()), "valid": policy.error is None, "error": policy.error,
            "essential": ["secrets", "auth", "payment", "db", "irreversible"],
            "extra": {key: key in policy.extras for key in EXTRAS},
            "paths": [{"area": area, "pattern": text} for area, text in policy.paths],
            "names": [{"area": area, "name": text} for area, text in policy.names],
            "tokens": [{"area": area, "token": text} for area, text in policy.tokens],
            "actions": sorted(policy.actions), "branches": list(policy.branches)}


def main(argv: list[str] | None = None) -> int:
    """`python -m backend.guardrails [file]` - 정책을 JSON 으로 찍는다. 틀린 설정이면 종료 코드 1."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) > 1 or (args and args[0].startswith("-")):
        print("usage: python -m backend.guardrails [guardrails.json]", file=sys.stderr)
        return 2
    policy = load(Path(args[0])) if args else current()
    print(json.dumps(describe(policy), ensure_ascii=False, indent=2))
    return 0 if policy.error is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
