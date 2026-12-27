"""집계 노드(`aggregate`, D563) — 병렬 작업자의 결과를 판정 모델이 기준별로 매기고, 코드가 중복을 걷고 순위를 정한다.

갈라진 결과를 그냥 잇거나 모델에게 "가장 좋은 것을 골라라" 라고만 시키면 기준이 답마다 달라지고 합계와 순위를 틀린다. 그래서 일을 나눈다.

| 누가 | 하는 일 |
|---|---|
| 판정 모델 | 후보마다 기준별 점수와 근거, 같은 내용의 후보 표시, 다음 단계용 요약 |
| 코드 | 글자가 같은 후보 걷기, 가중 평균, 순위, 통과 판정, 고른 후보의 원문 그대로 싣기 |

선언은 에이전트 노드의 `aggregate` 칸 하나다. 검증기와 러너가 이 모듈을 같이 읽는다. 검증기는 실행기를 import 하지 않으므로 이 모듈은 `backend/`
최상위에 있고 실행기의 것을 import 하지 않는다. 함수는 순수하다(파일 · 네트워크 · 시계 · 난수를 쓰지 않는다).
"""
from __future__ import annotations

import json
from typing import Any, Optional

from backend.functions import Input, resolve_choice

SCORE_MAX = 10
# 가중 평균을 한 번만 반올림해 순위 · 통과 판정 · 표시가 같은 값을 쓴다 — 부동소수 오차(3 × 7.1 + 6.7 = 27.999999999999996)는 걷고 판정 모델이 매긴 소수 차이(6.996 과 7)는 남긴다.
SCORE_DIGITS = 6
MODES = ("select", "merge")
DECISIONS = ("advance", "retry")
ADVANCE, RETRY = DECISIONS
# 출력의 맨 위 키 — 조건(`output.<키>`)이 읽을 수 있는 이름. 스키마의 설명과 Del 스킬이 같은 이름을 쓴다.
# 순서가 뜻을 가진다 — 엣지의 `cap` 은 글의 뒤를 자르므로 판정 · 요약 · 피드백이 앞에, 후보 원문이 맨 뒤에 온다.
FIELDS = ("decision", "selected", "score", "summary", "feedback", "failed", "duplicates", "ranking", "merged")
DISPLAY_FIELD = "merged"


class AggregateError(ValueError):
    """판정 모델의 답으로 집계할 수 없다 — 노드는 `parse_error` 로 끝난다. 문장은 사람이 보고(영어) JSON 재요청에도 그대로 붙으므로,
    후보는 판정 모델이 본 이름으로 부른다(익명 심사면 이름표)."""


def spec_of(node: Any) -> Optional[dict[str, Any]]:
    """이 노드의 집계 선언. 집계 노드가 아니면 None."""
    decl = node.get("aggregate") if isinstance(node, dict) else None
    return decl if isinstance(decl, dict) else None


def candidates_of(decl: dict[str, Any], incoming: list[str]) -> list[str]:
    """집계할 노드 — 선언이 있으면 그것, 없으면 들어오는 정방향 엣지의 출발지 전부(겹친 이름은 한 번)."""
    return list(dict.fromkeys(decl.get("candidates") or incoming))


def min_candidates(decl: dict[str, Any]) -> int:
    return int(decl.get("min_candidates") or 1)


def output_schema(decl: dict[str, Any]) -> dict[str, Any]:
    """판정 모델이 낼 JSON 의 힌트(`output_parser` 의 표기). 키는 선언의 기준에서 나온다."""
    scores = {c["id"]: f"number - 0 to {SCORE_MAX}" for c in decl["criteria"]}
    schema: dict[str, Any] = {
        "scores": [{"candidate": "str - candidate name as shown in the input", "scores": scores,
                    "why": "str - the evidence for these scores",
                    "duplicate_of": "str - the earlier candidate with the same content, empty otherwise"}],
        "decision": "advance|retry - advance when the best result is good enough",
        "summary": "str - what the next stage needs to know",
        "feedback": "str - what to change on a retry, empty otherwise",
    }
    if decl.get("mode") == "merge":
        schema["merged"] = "str - the full merged result"
    return schema


def prompt_section(decl: dict[str, Any], candidates: list[str]) -> str:
    """노드의 역할 뒤에 붙는 신뢰 절 — 선언한 기준을 판정 모델에게 그대로 준다."""
    who = f"후보는 {', '.join(candidates)} 이다." if candidates else "후보는 입력에 보이는 이름표로 부른다."
    lines = ["[집계 규칙]", f"너는 병렬 작업자의 결과를 비교하는 집계자다. {who}", f"기준(0~{SCORE_MAX}점으로 매긴다):"]
    lines += [f"- {c['id']} (가중치 {c.get('weight', 1)})" + (f": {c['description']}" if c.get("description") else "")
              for c in decl["criteria"]]
    lines += ["`scores` 에 후보마다 한 줄을 쓴다. `candidate` 는 입력에 보이는 후보 이름이고, 기준마다 점수를 매기고 `why` 에 근거를 적는다.",
              "같은 내용을 낸 후보는 점수를 매기지 말고 `duplicate_of` 에 먼저 나온 후보 이름을 적는다. 다르면 빈 문자열이다.",
              "총점과 순위는 계산하지 않는다. 코드가 점수와 가중치로 계산한다.",
              "`summary` 에 다음 단계가 알아야 할 결론, 근거, 남은 위험을 적는다. 다시 돌려야 하면 `feedback` 에 바꿀 점을 적는다."]
    if decl.get("mode") == "merge":
        lines.append("`merged` 에 후보들의 좋은 부분을 합친 결과 전문을 쓴다. 후보에 없는 사실을 더하지 않는다.")
    if decl.get("pass_score") is not None:
        lines.append(f"통과 점수는 {decl['pass_score']} 점이다. 코드가 1위 점수로 판정하므로 `decision` 은 참고로만 쓰인다.")
    else:
        lines.append("`decision` 은 1위 결과로 다음 단계에 갈 수 있으면 advance, 다시 돌려야 하면 retry 다.")
    return "\n".join(lines)


def compile_node(node: dict[str, Any], candidates: list[str]) -> dict[str, Any]:
    """러너가 도는 노드 사본 — 원본 문서는 그대로 둔다(재개 · run 기록이 같은 문서를 다시 읽는다).

    `candidates` 는 판정 모델에게 보일 이름이다. 입력이 익명이거나 인스턴스로 펼쳐지면 비운다 — 노드 이름을 적으면 블라인드 심사가 깨진다.
    """
    decl = spec_of(node) or {}
    role = str(node.get("role_prompt") or "").rstrip()
    return {**node, "output_contract": "structured_json", "output_schema": output_schema(decl),
            "display_field": node.get("display_field") or DISPLAY_FIELD,
            "role_prompt": f"{role}\n\n{prompt_section(decl, candidates)}".strip()}


def _score_of(row: dict[str, Any], criterion: str, name: str) -> float:
    value = (row.get("scores") or {}).get(criterion) if isinstance(row.get("scores"), dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AggregateError(f"candidate '{name}' has no number for criterion '{criterion}'")
    if not 0 <= value <= SCORE_MAX:
        raise AggregateError(f"candidate '{name}' scored {value} on '{criterion}', outside 0 to {SCORE_MAX}")
    return float(value)


def _text_key(text: str) -> str:
    """글자가 같은가를 재는 열쇠 — 앞뒤 공백과 줄바꿈 표기만 무시한다. 들여쓰기가 뜻인 코드를 같다고 치면 다른 답을 버린다."""
    return text.replace("\r\n", "\n").strip()


def _has_scores(row: dict[str, Any]) -> bool:
    return isinstance(row.get("scores"), dict) and bool(row["scores"])


def _marked_same_as(rows: list[dict[str, Any]], head: str, live: list[Input], labels: dict[str, str], lump_of: dict[str, str]) -> Optional[str]:
    """판정 모델이 이 덩이를 다른 덩이와 같다고 적었으면 그 덩이의 이름. 후보가 아닌 값(`none` · `N/A`)은 표시가 아니다."""
    for row in rows:
        target = resolve_choice(row.get("duplicate_of"), live, labels) if row.get("duplicate_of") else None
        if target is not None and lump_of[target.node] != head:
            return lump_of[target.node]
    return None


def finish(decl: dict[str, Any], value: Any, inputs: list[Input], labels: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """판정 모델의 답 → 다음 단계가 읽을 구조화 요약. 답이 살아 있는 후보를 다 다루지 못했으면 `AggregateError` 다.

    후보는 입력 순서로 본다 — 점수가 같으면 먼저 나온 후보가 앞이다. 글자가 같은 후보는 한 덩이로, 첫 후보의 이름으로 남는다.
    실패한 후보의 줄은 읽지 않는다 — 규칙 절은 run 전에 지어져 그 후보의 이름을 적고 있으므로 모델이 줄을 쓰는 것이 정상이다.
    """
    if not isinstance(value, dict):
        raise AggregateError("the judge returned no JSON object")
    labels = dict(labels or {})
    shown = {node: label for label, node in labels.items()}

    def named(node: str) -> str:
        return shown.get(node, node)

    live = [i for i in inputs if i.ok and i.text.strip()]
    failed = [i.node for i in inputs if not (i.ok and i.text.strip())]
    if not live:
        raise AggregateError("no candidate has an output to compare")

    rows = value.get("scores")
    if not isinstance(rows, list):
        raise AggregateError("the judge returned no scores")
    by_node: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise AggregateError("each scores entry must be an object")
        chosen = resolve_choice(row.get("candidate"), inputs, labels)
        if chosen is None:
            raise AggregateError(f"scores names no candidate: {row.get('candidate')!r}")
        by_node[chosen.node] = row

    lumps: dict[str, list[str]] = {}
    for item in live:
        lumps.setdefault(_text_key(item.text), []).append(item.node)
    lump_of = {name: names[0] for names in lumps.values() for name in names}

    criteria = decl["criteria"]
    total = sum(float(c.get("weight", 1)) for c in criteria)
    ranking: list[dict[str, Any]] = []
    kept: set[str] = set()
    marked: list[dict[str, str]] = []
    for names in lumps.values():
        head = names[0]
        found = [by_node[n] for n in names if n in by_node]
        if not found:
            raise AggregateError(f"the judge did not score candidate '{named(head)}'")
        row = next((r for r in found if _has_scores(r)), found[0])
        same_as = _marked_same_as(found, head, live, labels, lump_of)
        if same_as is not None and (same_as in kept or not _has_scores(row)):
            marked.append({"candidate": head, "same_as": same_as, "by": "judge"})
            continue
        scores = {c["id"]: _score_of(row, c["id"], named(head)) for c in criteria}
        score = round(sum(scores[c["id"]] * float(c.get("weight", 1)) for c in criteria) / total, SCORE_DIGITS)
        ranking.append({"candidate": head, "score": score, "scores": scores, "why": str(row.get("why") or "")})
        kept.add(head)
    stray = next((m for m in marked if m["same_as"] not in kept), None)
    if stray is not None:                                    # 서로를 가리킨 둘을 다 버리면 가장 약한 후보가 뽑힌다
        raise AggregateError(f"candidate '{named(stray['candidate'])}' is marked the same as '{named(stray['same_as'])}', which has no score")
    ranking.sort(key=lambda r: -r["score"])                  # 안정 정렬 — 같은 점수는 먼저 나온 후보가 앞

    best = ranking[0]
    summary = value.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise AggregateError("the judge wrote no summary")
    if decl.get("mode") == "merge":
        merged = value.get("merged")
        if not isinstance(merged, str) or not merged.strip():
            raise AggregateError("merge mode needs the merged result")
    else:
        merged = next(i.text for i in live if i.node == best["candidate"])   # 고른 후보의 원문 그대로 — 옮겨 적지 않는다
    if decl.get("pass_score") is not None:
        decision = ADVANCE if best["score"] >= float(decl["pass_score"]) else RETRY
    else:
        decision = str(value.get("decision") or "").strip().lower()
        if decision not in DECISIONS:                        # 판정이 없는 답을 통과로 읽지 않는다(D71 · D72)
            raise AggregateError("decision must be advance or retry")
    duplicates = [{"candidate": name, "same_as": names[0], "by": "identical"} for names in lumps.values() for name in names[1:]] + marked
    return {"decision": decision, "selected": best["candidate"], "score": best["score"], "summary": summary.strip(),
            "feedback": str(value.get("feedback") or "").strip(), "failed": failed, "duplicates": duplicates,
            "ranking": ranking, "merged": merged}


def render(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def problems(node: dict[str, Any], incoming: list[str], templates: Any = ()) -> list[str]:
    """이 집계 선언에서 틀린 것 — 검증기가 ERROR 로 낸다. 문장은 노드 이름 뒤에 붙는다(영어).

    `incoming` 은 들어오는 정방향 엣지의 출발지, `templates` 는 팀의 템플릿 노드다 — 템플릿 하나는 인스턴스 여럿으로 펼쳐지므로 후보 수를 세지 못한다.
    """
    decl = spec_of(node)
    if decl is None:
        return []
    out: list[str] = []
    if node.get("kind") not in (None, "agent") or node.get("is_template"):
        return ["aggregate belongs on an agent node, not on a function, human, block or template node"]
    if node.get("output_contract") == "prose" or node.get("output_schema"):
        out.append("aggregate sets the output itself — remove output_schema and the prose output_contract")
    ids = [c.get("id") for c in decl.get("criteria") or []]
    if len(ids) != len(set(ids)):
        out.append("aggregate criteria need different ids")
    names = candidates_of(decl, incoming)
    spawned = any(c in templates for c in names)
    missing = [c for c in names if c not in incoming]
    if missing:
        out.append(f"aggregate candidates have no edge into this node: {', '.join(missing)}")
    elif len(names) < 2 and not spawned:
        out.append("aggregate compares at least two candidates — connect the parallel workers to this node")
    if min_candidates(decl) > len(names) and not spawned:
        out.append(f"min_candidates is {min_candidates(decl)}, but there are only {len(names)} candidates")
    return out
