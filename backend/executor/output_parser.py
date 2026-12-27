"""CLI stdout 에서 구조화 출력을 추출한다.

structured_json 노드는 마지막 JSON 블록을 추출한다. 코드펜스·설명이 섞여 있어도
가장 마지막의 균형 잡힌 top-level 객체를 골라낸다.

추출한 객체는 노드의 `output_schema` 에 대고 한 번 더 본다(D116). 값이 스키마의 **설명 그대로**
(`"verdict": "pass|fail"`·`"failed_items": "list"`)면 답이 아니라 프롬프트의 되비침이고, 열거 힌트
(`pass|fail`)가 붙은 필드의 값이 그 집합 밖이면 판정을 읽을 수 없다 — 둘 다 `parse_error` 다.
실모델 run 82b3d2feaf65 에서 화면 스크랩이 TUI 에 되비친 스키마를 검증 결과로 넘겨 `verdict: "pass|fail"`
이 판정이 됐고, 재작업 조건이 거짓이 되어 검증 없이 다음으로 넘어갔다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class ParsedOutput:
    contract: str                 # "structured_json" | "prose"
    value: Any                    # dict(structured) 또는 str(prose)
    ok: bool                      # structured 인데 JSON 추출 실패면 False
    text: str                     # 항상 사람이 읽을 수 있는 원문
    error: Optional[str] = None   # ok=False 인 까닭(사람용 진단) — 추출 실패·스키마 되비침·열거 밖 값


# 타입 낱말 — 스키마 힌트가 이것으로 시작하는데 값이 이 낱말 하나면 되비침이다(`"items": "list"`).
_TYPE_WORDS = frozenset({"str", "string", "text", "list", "array", "int", "integer", "number", "float",
                         "bool", "boolean", "dict", "object"})
# 열거 힌트의 대안 하나 — 영문 낱말만(설명문 속의 `|` 를 열거로 오인하지 않게).
_ENUM_ALT = re.compile(r"^[A-Za-z0-9_.\-]+$")


def enum_values(hint: Any) -> Optional[list[str]]:
    """`"pass|fail"`·`"retry|stop — 설명"`·`"work|reference - 설명"` → 대안 목록. 열거 힌트가 아니면 None.

    힌트의 첫 낱말(공백 앞)만 본다 — 뒤는 사람이 읽는 설명이다.
    """
    if not isinstance(hint, str):
        return None
    head = hint.strip().split(None, 1)[0] if hint.strip() else ""
    if "|" not in head:
        return None
    alts = [a.strip() for a in head.split("|")]
    if len(alts) < 2 or not all(a and _ENUM_ALT.match(a) for a in alts):
        return None
    return alts


def _is_hint_echo(value: Any, hint: Any) -> bool:
    """값이 스키마 힌트의 되비침인가 — 힌트 문장 그대로이거나, 타입 낱말 힌트의 그 낱말 하나."""
    if not isinstance(value, str) or not isinstance(hint, str):
        return False
    v, h = value.strip(), hint.strip()
    if not v or not h:
        return False
    if v == h:
        return True
    head = h.split(None, 1)[0].lower()
    return head in _TYPE_WORDS and v.lower() == head


def schema_violation(obj: Any, schema: Any) -> Optional[str]:
    """추출한 객체가 스키마로 읽을 수 없는 답이면 그 까닭, 아니면 None.

    - 되비침: 어느 필드든 값이 힌트 그대로면 그 객체는 답이 아니라 프롬프트다.
    - 열거: `a|b` 힌트 필드의 값은 그중 하나여야 한다. 대소문자만 다르면 힌트의 철자로 **고쳐 넣는다** —
      조건식(`output.verdict != 'pass'`)은 대소문자를 구별하므로 `PASS` 가 그대로 남으면 통과한 판정이 루프를 돈다.
    필드가 **없는** 것은 여기서 다루지 않는다 — 조건 평가가 부재를 연산자별로 이미 다룬다(safe_condition).

    중첩 스키마도 본다(2차 감사 V2-E-19) — 힌트가 dict 면 그 안의 객체를, `[{…}]` 면 목록의 각 객체를 같은 규칙으로 잰다.
    예전엔 top-level 만 봐서 `{"result": {"verdict": "pass|fail"}}` 의 되비침이 그대로 통과했다. 까닭의 필드 이름은 경로다
    (`result.verdict`·`items[0].status`).
    """
    return _violation(obj, schema, "")


def _violation(obj: Any, schema: Any, path: str) -> Optional[str]:
    if not isinstance(obj, dict) or not isinstance(schema, dict) or not schema:
        return None
    echoes = [f"{path}{k}" for k, hint in schema.items() if k in obj and _is_hint_echo(obj[k], hint)]
    if echoes:
        return "schema echo: " + ", ".join(echoes)
    bad: list[str] = []
    for key, hint in schema.items():
        alts = enum_values(hint)
        if not alts or key not in obj:
            continue
        val = obj[key]
        if isinstance(val, str):
            hit = next((a for a in alts if a.lower() == val.strip().lower()), None)
            if hit is not None:
                obj[key] = hit
                continue
        bad.append(f"{path}{key}={val!r} is not one of {'|'.join(alts)}")
    if bad:
        return "enum: " + "; ".join(bad)
    for key, hint in schema.items():
        if key not in obj:
            continue
        sub = obj[key]
        if isinstance(hint, dict) and isinstance(sub, dict):
            why = _violation(sub, hint, f"{path}{key}.")
            if why:
                return why
        elif (isinstance(hint, list) and len(hint) == 1 and isinstance(hint[0], dict)
              and isinstance(sub, list)):
            for i, item in enumerate(sub):
                why = _violation(item, hint[0], f"{path}{key}[{i}].")
                if why:
                    return why
    return None


# ── 힌트 스키마 → JSON Schema (D130) ─────────────────────────────────────
# 노드의 `output_schema` 는 사람이 읽는 힌트다(`"verdict": "pass|fail — 설명"`·`"items": "list"`). 벤더 CLI 의 구조화 출력
# 플래그(claude·grok `--json-schema`, codex `--output-schema`)는 JSON Schema 를 받는다 — 같은 계약을 벤더가 **강제**하게
# 옮긴다. 프롬프트의 출력 계약과 파서의 검사는 그대로 남는다(플래그가 없는 벤더와 같은 길).
_JSON_TYPES = {"str": "string", "string": "string", "text": "string", "int": "integer", "integer": "integer",
               "number": "number", "float": "number", "bool": "boolean", "boolean": "boolean",
               "list": "array", "array": "array", "dict": "object", "object": "object"}
_HINT_LEAD = re.compile(r"^[\s—–\-:·]+")    # 힌트의 머리말과 설명 사이의 줄표·붙임표


def _hint_schema(hint: Any, strict: bool) -> Optional[dict[str, Any]]:
    """힌트 하나 → 그 필드의 JSON Schema. `strict` 에서 옮길 수 없으면 None."""
    if isinstance(hint, dict):
        return json_schema_of(hint, strict=strict)
    if isinstance(hint, list):
        if len(hint) == 1:
            items = _hint_schema(hint[0], strict)
            return None if items is None else {"type": "array", "items": items}
        return {"type": "array", "items": {"type": "string"}} if strict else {"type": "array"}
    if not isinstance(hint, str):
        return None if strict else {}
    text = hint.strip()
    alts = enum_values(text)
    head, _, rest = text.partition(" ") if " " in text else (text, "", "")
    note = _HINT_LEAD.sub("", rest).strip()
    if alts:
        out: dict[str, Any] = {"type": "string", "enum": alts}
    else:
        kind = _JSON_TYPES.get(head.lower())
        if kind is None:
            return {"type": "string", **({"description": text} if text else {})}    # 설명문 = 글
        if kind == "object":
            # 속성을 모르는 객체 — 엄격한 벤더(codex)는 속성 없는 객체 스키마를 받지 않는다
            return None if strict else {"type": "object", **({"description": note} if note else {})}
        out = {"type": kind}
        if kind == "array" and strict:
            # 엄격한 벤더는 `items` 없는 배열을 거절한다(2026-09-28 실측, codex 0.155.1: 400 `array schema missing items`)
            out["items"] = {"type": "string"}
    if note:
        out["description"] = note
    return out


def is_json_schema(schema: Any) -> bool:
    """힌트가 아니라 이미 JSON Schema 인가 — 보고 Routine 의 계약(`automations/scheduler.py` 의 `REPORT_SCHEMA`)이 그렇다. 힌트로 읽으면 `type` · `properties` 가
    답의 필드가 되어, 벤더가 보고 대신 스키마 꼴의 답을 강제하고 파서는 그것을 되비침으로 버린다(2026-12-25 실측, Claude Code 의 보고 Routine)."""
    return isinstance(schema, dict) and schema.get("type") == "object" and isinstance(schema.get("properties"), dict)


def _shape_only(schema: Any) -> Any:
    """JSON Schema 에서 길이와 개수의 상한을 뺀 꼴 — 상한은 프롬프트의 출력 계약이 말하고, 답을 받는 쪽이 잰다."""
    if isinstance(schema, dict):
        return {key: {name: _shape_only(sub) for name, sub in value.items()} if key == "properties" else _shape_only(value)
                for key, value in schema.items() if key not in ("maxLength", "maxItems")}
    return schema


def json_schema_of(schema: Any, *, strict: bool = False) -> Optional[dict[str, Any]]:
    """노드의 힌트 스키마 → JSON Schema 객체. 비었거나 옮길 수 없으면 None(그 호출은 플래그 없이 간다). 이미 JSON Schema 면 그대로다 —
    엄격한 벤더의 규칙까지 지키는지는 재지 않으므로 `strict` 면 None 이다.

    `strict` 는 OpenAI 구조화 출력의 규칙이다 — 배열은 `items` 가, 객체는 속성이 있어야 한다. 힌트가 그것을 말하지
    않으면(`"items": "list"`) 배열의 항목을 글로 본다. 속성을 모르는 객체 힌트(`"meta": "dict"`)는 옮기지 못한다.
    모든 필드가 `required` 다 — 힌트 스키마에는 "없어도 되는 필드" 라는 말이 없다.
    """
    if not isinstance(schema, dict) or not schema:
        return None
    if is_json_schema(schema):
        return None if strict else schema
    props: dict[str, Any] = {}
    for key, hint in schema.items():
        if not isinstance(key, str) or not key:
            return None
        one = _hint_schema(hint, strict)
        if one is None:
            return None
        props[key] = one
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def native_schema(node_spec: dict[str, Any], *, strict: bool = False, limits: bool = True) -> Optional[dict[str, Any]]:
    """이 노드의 호출에 벤더의 구조화 출력 플래그로 넘길 JSON Schema — JSON 노드가 아니거나 옮길 수 없으면 None. `limits=False` 는 길이와 개수의 상한을 모르는 벤더의 것이다."""
    if node_spec.get("output_contract") != "structured_json":
        return None
    schema = json_schema_of(node_spec.get("output_schema"), strict=strict)
    return schema if limits else _shape_only(schema)


def _iter_top_level_objects(text: str):
    """텍스트에서 균형 잡힌 top-level '{...}' 스팬을 순서대로 yield.

    문자열 상태는 **객체 내부(depth>0)에서 큰따옴표(JSON 표준)만** 추적한다. 작은따옴표는
    구분자로 보지 않는다 — 그래야 JSON 앞의 산문에 있는 아포스트로피("don't")나 depth 0 의
    떠도는 따옴표가 뒤따르는 { } 를 삼켜 추출을 망치지 않는다.
    """
    depth = 0
    start = None
    in_str = False
    esc = False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"' and depth > 0:
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    yield text[start : i + 1]
                    start = None


def _decodable_objects(text: str) -> list[dict]:
    """왼쪽부터 `{` 마다 JSON 디코드를 시도해 **최상위** 객체들을 모은다 — 짝 없는 `{` 는 건너뛴다.

    균형 스캐너(`_iter_top_level_objects`)는 JSON 앞 산문에 짝 없는 `{` 가 하나만 있어도(`if (ok) { return;` 같은
    코드 조각) 깊이가 0 으로 안 돌아와 아무것도 못 냈다(E-24). 그때의 폴백이다.
    """
    dec = json.JSONDecoder(strict=False)
    out: list[dict] = []
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            return out
        try:
            obj, end = dec.raw_decode(text, j)
        except json.JSONDecodeError:
            i = j + 1
            continue
        if isinstance(obj, dict):
            out.append(obj)
        i = max(end, j + 1)


def extract_last_json(text: str, prefer_keys: Optional[list[str]] = None) -> Optional[dict]:
    """stdout 에서 마지막으로 파싱 가능한 JSON 객체를 반환. 없으면 None.

    `prefer_keys`(노드 스키마의 키)를 주면 **그 키를 하나라도 가진** 마지막 객체를 고른다(E-24) — 판정 JSON 뒤에
    "예시: {...}" 가 붙으면 예시가 판정을 덮어 verdict 가 사라졌다(`!=` 루프가 상한까지 헛돌았다). 그런 객체가
    없으면 종전대로 마지막 객체다.
    """
    if not text:
        return None
    # 우선 전체가 순수 JSON인 경우. strict=False: 모델이 문자열 값 안에 raw 개행/탭을
    # 이스케이프 없이 넣는 사례 실측(2026-07-11 brain ingest) — 표준 위반이지만 허용.
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped, strict=False)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    objs: list[dict] = []
    for cand in _iter_top_level_objects(text):
        try:
            obj = json.loads(cand, strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            objs.append(obj)
    if not objs:
        objs = _decodable_objects(text)
    if not objs:
        return None
    keys = set(prefer_keys or ())
    if keys:
        for obj in reversed(objs):
            if keys & set(obj):
                return obj
    return objs[-1]


def parse_output(text: str, output_contract: str, schema: Optional[dict[str, Any]] = None) -> ParsedOutput:
    """원문 → ParsedOutput. `schema`(노드 `output_schema`)를 주면 되비침·열거 밖 값을 `ok=False` 로 낸다(D116). 힌트가 아닌 JSON Schema 는 답을 고르는 데만 쓴다."""
    text = text or ""
    if is_json_schema(schema):
        schema = dict.fromkeys(schema["properties"])
    if output_contract == "structured_json":
        obj = extract_last_json(text, prefer_keys=list(schema) if isinstance(schema, dict) else None)
        if obj is None:
            return ParsedOutput("structured_json", None, ok=False, text=text.strip(),
                                error="no JSON object found")
        why = schema_violation(obj, schema)
        if why:
            # 값은 버린다 — 추출 실패와 같은 모양(value None)이어야 조건·분기·재개가 이것을 판정으로 읽지 않는다.
            # 원문은 text 에 그대로 남는다(기록의 output_raw).
            return ParsedOutput("structured_json", None, ok=False, text=text.strip(), error=why)
        return ParsedOutput("structured_json", obj, ok=True, text=text.strip())
    # prose
    return ParsedOutput("prose", text.strip(), ok=True, text=text.strip())
