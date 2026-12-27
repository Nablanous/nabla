"""결정론 노드(`kind: "function"`, D132) — 모델을 부르지 않고 상류 출력을 **코드로** 합친다.

표를 세거나, 고른 후보의 원문을 그대로 내거나, 목록을 합치는 일을 모델에게 시키면 호출 한 번을 쓰고도 셈을 틀리거나
원문을 옮겨 적으면서 바꾼다. 같은 입력에 같은 답이 나와야 하는 자리는 코드가 맞다.

신뢰 경계: **여기 있는 함수만 돈다.** 팀 JSON 이 코드를 들고 오는 길은 없다 — 이름은 스키마의 enum 이고 인자는 값이다.
함수는 순수하다(파일·네트워크·시계·난수를 쓰지 않는다). 함수를 더하려면 이 표와 스키마의 enum 을 같은 커밋에서 고친다.

검증기와 러너가 **같은 표**(`FUNCTIONS`)를 읽는다. 검증기는 실행기를 import 하지 않으므로 이 모듈은 `backend/` 최상위에 있고
실행기의 것을 import 하지 않는다.

| 이름 | 하는 일 | 출력 |
|---|---|---|
| `vote` | 상류 JSON 출력의 한 필드로 표를 센다 | JSON — `decided`·`winner`·`votes`·`ballots`·`missing`·`tally`·`cast` |
| `pick` | 판정자가 고른 후보의 원문을 그대로 낸다 | 글(고른 후보의 원문) |
| `concat` | 상류 출력을 엣지 순서대로 잇는다 | 글 |
| `collect` | 상류 JSON 출력의 목록 필드를 하나로 모은다 | JSON — `items`·`count`·`sources`·`missing`·`dropped` |
| `release` | 판정자가 통과시켰을 때만 다른 입력 하나의 원문을 그대로 낸다(D139) | 글(통과한 원문) |
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

STRUCTURED = "structured_json"
PROSE = "prose"


class FunctionError(ValueError):
    """함수가 답을 낼 수 없다 — 노드는 `failed` 로 끝난다. 문장은 사람이 본다(영어)."""


@dataclass(frozen=True)
class Input:
    """상류 출력 하나. 스폰 인스턴스는 `<템플릿>#i` 가 하나씩이다."""
    node: str
    ok: bool                  # 그 노드의 마지막 호출이 성공했는가(skip 정책이면 실패한 상류도 입력에 온다)
    text: str                 # 원문
    value: Any = None         # 구조화 출력의 파싱값 — 산문이면 None


@dataclass(frozen=True)
class Result:
    contract: str             # STRUCTURED | PROSE
    value: Any                # dict 또는 str
    text: str                 # 하류와 사람이 읽는 원문
    facts: dict[str, Any] = field(default_factory=dict)     # 기록에 남길 사실 — 무엇을 골랐나, 무엇을 뺐나


# 인자의 모양 — 스키마(`structure.schema.json` 의 node.function)와 같은 뜻이다. 검증기가 이것으로 "이 함수가 읽는 인자" 를 가른다.
_ARG_TYPES: dict[str, str] = {
    "field": "a non-empty string", "selector": "a node id", "quorum": "an integer of 1 or more",
    "separator": "a string", "labels": "true or false", "unique": "true or false",
    "limit": "an integer of 1 or more", "equals": "a non-empty string",
}

FUNCTIONS: dict[str, dict[str, Any]] = {
    "vote": {
        "contract": STRUCTURED, "required": ("field",), "optional": ("quorum",),
        "fields": ("decided", "winner", "votes", "ballots", "missing", "tally", "cast"),
        "summary": "counts one field across the upstream JSON outputs",
    },
    "pick": {
        "contract": PROSE, "required": ("selector", "field"), "optional": (),
        "fields": (),
        "summary": "emits the candidate the selector chose, word for word",
    },
    "concat": {
        "contract": PROSE, "required": (), "optional": ("separator", "labels"),
        "fields": (),
        "summary": "joins the upstream outputs in edge order",
    },
    "collect": {
        "contract": STRUCTURED, "required": ("field",), "optional": ("unique", "limit"),
        "fields": ("items", "count", "sources", "missing", "dropped"),
        "summary": "gathers one list field from the upstream JSON outputs",
    },
    "release": {
        "contract": PROSE, "required": ("selector", "field", "equals"), "optional": (),
        "fields": (),
        "summary": "passes the other input through word for word only when the selector's field equals the value",
    },
}

NAMES = tuple(FUNCTIONS)
_FIELD_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_ANON_LABEL = re.compile(r"^(?:익명\s*참여자\s*|anonymous\s+participant\s+|candidate\s+)?([A-Za-z]|P\d+)$", re.I)


def is_function(node: Any) -> bool:
    return isinstance(node, dict) and node.get("kind") == "function"


def spec_of(node: Any) -> Optional[dict[str, Any]]:
    """이 노드의 함수 선언(`FUNCTIONS` 의 행). 결정론 노드가 아니거나 이름을 모르면 None."""
    if not is_function(node):
        return None
    decl = node.get("function")
    name = decl.get("name") if isinstance(decl, dict) else None
    return FUNCTIONS.get(name) if isinstance(name, str) else None


def contract_of(node: Any) -> str:
    """이 노드가 내는 출력의 계약 — 함수가 정한다(노드의 `output_contract` 는 읽지 않는다)."""
    spec = spec_of(node)
    return spec["contract"] if spec else PROSE


def output_fields(node: Any) -> tuple[str, ...]:
    """구조화 출력의 키 — 조건(`output.<키>`)과 스폰(`from_field`)이 읽을 수 있는 이름."""
    spec = spec_of(node)
    return tuple(spec["fields"]) if spec else ()


def _arg_ok(key: str, value: Any) -> bool:
    if key in ("field",):
        return isinstance(value, str) and bool(_FIELD_PATH.match(value))
    if key == "selector":
        return isinstance(value, str) and bool(value.strip())
    if key in ("quorum", "limit"):
        return isinstance(value, int) and not isinstance(value, bool) and value >= 1
    if key == "separator":
        return isinstance(value, str)
    if key == "equals":
        return isinstance(value, str) and bool(value.strip())
    if key in ("labels", "unique"):
        return isinstance(value, bool)
    return False


def problems(node: Any) -> list[str]:
    """이 결정론 노드의 선언에서 틀린 것 — 검증기가 ERROR 로 낸다. 문장은 노드 이름 뒤에 붙는다(영어).

    읽지 않는 인자도 틀린 것이다: 적어 둔 값이 조용히 무시되면 설계한 사람은 그것이 먹는 줄 안다.
    """
    decl = node.get("function") if isinstance(node, dict) else None
    if not isinstance(decl, dict):
        return ["a function node needs a 'function' object"]
    name = decl.get("name")
    spec = FUNCTIONS.get(name) if isinstance(name, str) else None
    if spec is None:
        return [f"unknown function '{name}' (known: {', '.join(NAMES)})"]
    out: list[str] = []
    for key in spec["required"]:
        if key not in decl:
            out.append(f"function '{name}' needs '{key}'")
    known = set(spec["required"]) | set(spec["optional"])
    for key, value in decl.items():
        if key == "name":
            continue
        if key not in known:
            out.append(f"function '{name}' does not read '{key}' — remove it")
        elif not _arg_ok(key, value):
            out.append(f"function '{name}': '{key}' must be {_ARG_TYPES.get(key, 'a valid value')}")
    return out


# ── 값 다루기 ────────────────────────────────────────────────────────────
def _dig(value: Any, path: str) -> Any:
    """`a.b.c` 를 따라 내려간다. 길이 없으면 `_MISSING`."""
    cur = value
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


_MISSING = object()
_SPACE = re.compile(r"\s+")


def _key_of(value: Any) -> Optional[str]:
    """두 값이 "같은 표" 인지를 가르는 열쇠. 표로 셀 수 없는 값(없음·빈 글)은 None.

    글은 앞뒤 공백·연속 공백·대소문자를 접는다(`" Pass"` 와 `"pass"` 는 같은 표다). 정수인 실수는 정수와 같다(`3.0` 과 `3`).
    그 밖의 뜻 비교(단위 환산·반올림·동의어)는 하지 않는다 — 그것은 판단이고 판단은 모델의 일이다.
    """
    if value is None or value is _MISSING:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value == int(value) else repr(value)
    if isinstance(value, str):
        text = _SPACE.sub(" ", value).strip().casefold()
        return text or None
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return None


def _shown(value: Any) -> Any:
    """결과에 싣는 모양 — 글은 앞뒤 공백만 걷고 나머지는 그대로."""
    return value.strip() if isinstance(value, str) else value


# ── 함수 ─────────────────────────────────────────────────────────────────
def _vote(decl: dict[str, Any], inputs: list[Input], labels: dict[str, str]) -> Result:
    path = decl["field"]
    ballots = len(inputs)
    if not ballots:
        raise FunctionError("vote: no upstream output to count")
    rows: dict[str, dict[str, Any]] = {}
    absent: list[str] = []
    cast: list[dict[str, Any]] = []
    for item in inputs:
        raw = _dig(item.value, path) if item.ok else _MISSING
        key = _key_of(raw)
        # 표와 함께 그 표를 낸 출력 전체를 싣는다 — 하류는 조건 엣지 하나로 이 노드만 받으므로(가지가 갈리는 자리다)
        # 풀이·근거가 여기 없으면 답만 보고 보고서를 써야 한다
        cast.append({"node": item.node, "vote": None if key is None else _shown(raw),
                     "output": item.value if (item.ok and item.value is not None) else (item.text if item.ok else None)})
        if key is None:
            absent.append(item.node)
            continue
        row = rows.setdefault(key, {"value": _shown(raw), "votes": 0, "voters": []})
        row["votes"] += 1
        row["voters"].append(item.node)
    tally = sorted(rows.values(), key=lambda r: -r["votes"])          # 안정 정렬 — 같은 표 수는 먼저 나온 값이 앞
    # 정족수의 분모는 **전체 표**다 — 빠진 표를 빼고 세면 셋 중 둘이 죽었을 때 남은 하나가 만장일치가 된다.
    quorum = int(decl.get("quorum") or (ballots // 2 + 1))
    top = tally[0] if tally else None
    tied = bool(top and len(tally) > 1 and tally[1]["votes"] == top["votes"])
    decided = bool(top and not tied and top["votes"] >= quorum)
    value = {
        "decided": "yes" if decided else "no",
        "winner": top["value"] if decided else "",
        "votes": top["votes"] if top else 0,
        "ballots": ballots,
        "missing": len(absent),
        "tally": tally,
        "cast": cast,
    }
    facts = {"name": "vote", "field": path, "quorum": quorum, "tied": tied, "missing_from": absent}
    return Result(STRUCTURED, value, json.dumps(value, ensure_ascii=False, indent=2), facts)


def resolve_choice(choice: Any, candidates: list[Input], labels: dict[str, str]) -> Optional[Input]:
    """판정자가 적은 값 → 후보. 노드 이름, 판정자가 본 익명 이름표(`A`·`익명 참여자 A`), 1부터 세는 순번을 받는다."""
    by_node = {c.node: c for c in candidates}
    if isinstance(choice, bool):
        return None
    if isinstance(choice, int):
        return candidates[choice - 1] if 1 <= choice <= len(candidates) else None
    if not isinstance(choice, str) or not choice.strip():
        return None
    text = choice.strip()
    if text in by_node:
        return by_node[text]
    m = _ANON_LABEL.match(text)
    if m:
        target = labels.get(m.group(1).upper())
        if target in by_node:
            return by_node[target]
    if text.isdigit():
        return resolve_choice(int(text), candidates, labels)
    return None


def _pick(decl: dict[str, Any], inputs: list[Input], labels: dict[str, str]) -> Result:
    selector = next((i for i in inputs if i.node == decl["selector"]), None)
    candidates = [i for i in inputs if i.node != decl["selector"]]
    if selector is None:
        raise FunctionError(f"pick: selector '{decl['selector']}' gave no output")
    if not selector.ok:
        raise FunctionError(f"pick: selector '{selector.node}' failed — there is no choice to follow")
    if not candidates:
        raise FunctionError("pick: no candidate to choose from")
    choice = _dig(selector.value, decl["field"])
    if choice is _MISSING:
        raise FunctionError(f"pick: selector '{selector.node}' has no field '{decl['field']}'")
    chosen = resolve_choice(choice, candidates, labels)
    if chosen is None:
        names = ", ".join(c.node for c in candidates)
        raise FunctionError(f"pick: the choice {choice!r} names no candidate (candidates: {names})")
    if not chosen.ok or not chosen.text.strip():
        raise FunctionError(f"pick: the chosen candidate '{chosen.node}' has no output")
    facts = {"name": "pick", "selector": selector.node, "choice": choice, "picked": chosen.node}
    return Result(PROSE, chosen.text, chosen.text, facts)


def _concat(decl: dict[str, Any], inputs: list[Input], labels: dict[str, str]) -> Result:
    separator = decl.get("separator", "\n\n")
    named = bool(decl.get("labels"))
    parts, used, skipped = [], [], []
    for item in inputs:
        body = item.text.strip() if item.ok else ""
        if not body:
            skipped.append(item.node)
            continue
        used.append(item.node)
        parts.append(f"[{item.node}]\n{body}" if named else body)
    if not parts:
        raise FunctionError("concat: every upstream output is empty or failed")
    text = separator.join(parts)
    return Result(PROSE, text, text, {"name": "concat", "joined": used, "skipped": skipped})


def _collect(decl: dict[str, Any], inputs: list[Input], labels: dict[str, str]) -> Result:
    path = decl["field"]
    unique = decl.get("unique", True)
    if not inputs:
        raise FunctionError("collect: no upstream output to read")
    items: list[Any] = []
    seen: set[str] = set()
    absent: list[str] = []
    repeated = 0
    for item in inputs:
        raw = _dig(item.value, path) if item.ok else _MISSING
        if not isinstance(raw, list):
            absent.append(item.node)
            continue
        for entry in raw:
            key = _key_of(entry)
            if key is None:
                continue                                  # 빈 항목은 항목이 아니다
            if unique:
                if key in seen:
                    repeated += 1
                    continue
                seen.add(key)
            items.append(_shown(entry))
    limit = decl.get("limit")
    dropped = max(0, len(items) - int(limit)) if limit else 0
    if dropped:
        items = items[:int(limit)]
    value = {"items": items, "count": len(items), "sources": len(inputs) - len(absent),
             "missing": len(absent), "dropped": dropped}
    facts = {"name": "collect", "field": path, "missing_from": absent, "repeated": repeated}
    return Result(STRUCTURED, value, json.dumps(value, ensure_ascii=False, indent=2), facts)


def _release(decl: dict[str, Any], inputs: list[Input], labels: dict[str, str]) -> Result:
    """가드레일의 출구(D139) — 판정자가 통과를 적었을 때만 다른 입력 하나를 **글자 그대로** 내보낸다.

    판정자의 말을 옮겨 적지 않는다: 내보내는 것은 판정자가 본 원문 그 자체다. 통과가 아니면 노드가 실패한다 — 거절된 초안이
    이 문을 지나 최종 답이 되는 길을 코드로 닫는다. 입력은 판정자와 원문 하나여야 한다(둘 이상이면 무엇을 내보낼지 모른다).
    """
    selector = next((i for i in inputs if i.node == decl["selector"]), None)
    others = [i for i in inputs if i.node != decl["selector"]]
    if selector is None:
        raise FunctionError(f"release: selector '{decl['selector']}' gave no output")
    if not selector.ok:
        raise FunctionError(f"release: selector '{selector.node}' failed — nothing was approved")
    if len(others) != 1:
        raise FunctionError(f"release: needs exactly one input besides the selector (got {len(others)})")
    got = _dig(selector.value, decl["field"])
    if _key_of(got) != _key_of(decl["equals"]):
        shown = "nothing" if got is _MISSING else repr(_shown(got))
        raise FunctionError(f"release: held — '{selector.node}' gave {shown} for {decl['field']}, not {decl['equals']!r}")
    body = others[0]
    if not body.ok or not body.text.strip():
        raise FunctionError(f"release: '{body.node}' has no output to release")
    facts = {"name": "release", "selector": selector.node, "released": body.node}
    return Result(PROSE, body.text, body.text, facts)


_RUN = {"vote": _vote, "pick": _pick, "concat": _concat, "collect": _collect, "release": _release}


def apply(decl: dict[str, Any], inputs: list[Input], *, labels: Optional[dict[str, str]] = None) -> Result:
    """함수 하나를 돌린다. `labels` 는 `pick` 의 판정자가 본 익명 이름표 → 노드 이름이다(`{"A": "gen_a"}`).

    선언이 틀렸으면 `FunctionError` — 검증기를 지난 팀에서는 일어나지 않지만, 검증 없이 러너에 닿은 구조도 조용히
    돌지 않게 여기서 한 번 더 본다.
    """
    wrong = problems({"kind": "function", "function": decl})
    if wrong:
        raise FunctionError(wrong[0])
    return _RUN[decl["name"]](decl, list(inputs), dict(labels or {}))
