"""스웜의 선언과 컴파일(D765) — 문서에 적힌 스웜을 읽고, 팀을 스웜 그래프로 펼치고, 즉석 스웜을 짓는다.

팀(동적 팀 · 워크플로)은 역할이 다른 몇 명이 서로의 결과를 주고받으며 하나를 만든다. 스웜은 큰 일을 독립인 조각으로 나눠 많은 일꾼에게 한꺼번에
배분하고 결과를 모은다 — 일꾼끼리는 이야기하지 않는다. 계획(무엇을 나눌지)과 병합(무엇이 답인지)만 모델이 하고, 배분 · 동시 실행 수 · 재시도 ·
한도 초과 뒤의 재배정 · 코드 병합은 엔진이 코드로 한다(`backend/executor/swarm_engine.py`). 그 엔진은 공개판에 없고(D807), 그 판은 선언을 읽고 보이되 돌리지 않는다(`available`).

이 모듈은 그 엔진이 읽는 선언을 다룬다. 선언은 하나다 — 노드의 `swarm`. 그 노드가 코디네이터이고 `workers` 의 템플릿 노드가 일꾼이다. 엣지는 그리지
않는다(`graph_util.swarm_workers`). 만드는 길은 셋이고 모두 같은 모양이 된다:

- 팀의 `policy.orchestration.mode: "swarm"` — 실행 직전(평탄화, D26)에 멤버 전부를 일꾼으로, 코디네이터 하나를 세워 컴파일한다. 러너는 이 모드를 모른다.
- 워크플로 안의 노드에 직접 적은 `swarm` — 앞뒤 노드와 엣지로 이어진다.
- 즉석 스웜(`ad_hoc`) — CLI `nabla swarm run` · REST · MCP 가 저장하지 않는 팀을 지어 보통의 run 으로 시작한다.

일꾼은 저마다의 모델로 돈다. 즉석 스웜은 시작할 때 일에 맞는 모델 · 강도를 자리마다 정해 `setups` 에(D803, `fit`), 이 PC 에서 부를 수 있는 그 분야의 전문 도구를 `programs`
에(D804) 적어 둘 수 있다 — 엔진은 적힌 것을 읽기만 하고 고르지 않는다. **전문가**(`experts`, D808)는 이번 실행에만 서는 일꾼이다: 로스터 에이전트의 실행체를 빌리고 역할 ·
지시 · 스킬은 제 것이며 이름으로 부른 조각만 맡는다. **`done`**(D808)은 무엇이 되면 끝인지다 — 적으면 합친 답을 다른 눈이 하나씩 확인하고, 모자란 것이 있으면 회차 안에서 더 시킨다.
**`depth`**(D852)는 조각이 제 안에서 몇 번까지 다시 나뉘는가다 — 맡은 일꾼이 나눠 달라고 하면 그 부분들이 같은 장부에 오른다.
**`tools`**(D805)는 이 일을 위해 짓고 사람이 저장한 코드 도구의 id 들이다 — 나누고 합치는 쪽, 일꾼, 확인하는 쪽이 모두 같은 도구로 셈한다. **`exam`**(D806)은 이 스웜이 일이 아니라 시험이라는
표시다 — 조각마다 답할 일꾼이 정해져 있고, 답은 합치지 않고 채점한다(`backend/evaluation`).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Container, Iterable, Mapping, Optional

from backend import optional_modules, orchestration, run_record
from backend.orchestration import AgentLookup, OrchestrationError
from backend.safepath import node_segment

ABSENT = "This edition of Nabla cannot run a swarm"
# 조각 하나의 상태 — 엔진의 장부가 움직이고 화면 · 명령 · 알림이 같은 이름으로 읽는다
WAITING, READY, RUNNING, DONE, FAILED, BLOCKED, CANCELLED = ("waiting", "ready", "running", "done", "failed", "blocked", "cancelled")
LOST = frozenset({FAILED, BLOCKED, CANCELLED})          # 결과 없이 닫힌 것 — 결과의 "다루지 못함" 에 오른다
FOREMOST = (LOST, (RUNNING,), (WAITING, READY), (DONE,))    # 조각 가운데 몇만 말할 때 앞에 오는 차례
OWN = ("work", "hedge", "split")        # 그 조각의 일을 한 시도 — 나머지(확인 · 충돌 풀이 · 긴 결과의 정리)는 곁일이다

# 동시 수(D850)와 조각 수(D852)의 기본은 Auto 다 — 칸을 적지 않는 것이 Auto 이고, 이 컴퓨터와 계정의 여유가 그때그때 정한다. 적으면 그 수를 넘지 않는다
DEFAULTS: dict[str, Any] = {"max_workers": None, "max_items": None, "rounds": 2, "attempts": 2, "depth": 3, "check": "none", "hedge": True}
LIMITS = {"max_workers": (1, 1000), "max_items": (1, 10_000), "rounds": (1, 5), "attempts": (1, 5), "depth": (0, 5)}
PIECES = 60                             # 수를 적지 않은 스웜이 적어도 받는 조각 — 쓴 만큼 내는 계정이 섞였으면 여기서 넓히지 않는다
AUTO = "auto"                           # 도는 스웜에 건 수를 거두고 Auto 로 돌아가는 말(`scale`)
CHECKS = ("none", "peer")
MERGES = ("synthesize", "collect")
AD_HOC = "swarm_adhoc"                  # 저장한 팀 없이 시작한 스웜의 팀 id — 화면(`AD_HOC_SWARM`)도 이것으로 안다
MAX_WORKER_KINDS = 32                   # 일꾼 템플릿의 종류. 동시에 도는 수(`max_workers`)와 다르다
MAX_EXPERTS, MAX_DONE, MAX_TOOLS = 8, 8, 6      # 이번 실행에만 서는 전문가 · 끝났다고 볼 조건 · 모두에게 주는 코드 도구의 수
GOAL_ROUNDS = 3                         # 끝났다고 볼 조건을 적었는데 회차를 안 적었을 때 — 확인에서 모자란 것을 두 번 더 시킬 수 있다
MET, UNMET, UNSURE, UNCHECKED = "met", "unmet", "unsure", "unchecked"          # 끝났다고 볼 조건 하나의 상태(D808)
GOAL_MARKS = {MET: "✓", UNMET: "✗"}     # 나머지는 `?` — 확인하지 못했거나 확인하지 않았다
WORKER_TIMEOUT = orchestration.CALL_TIMEOUT      # 시간을 안 적은 일꾼 · 코디네이터의 상한(초)
COORDINATOR_ID = "coordinator"
COORDINATOR_TITLE = "Orchestrator"
_TITLE_BEFORE = "Coordinator"          # 0.6.0 까지의 이름 — 그때 적힌 run 과 장부도 지금의 이름으로 읽는다
COORDINATOR_SCOPE = "Splits the task into pieces, hands them out and merges the results"
# 화면의 과제 칸에도 보이므로 영어다. 계획 · 병합의 지시는 엔진이 호출마다 붙인다(`swarm_plan`)
COORDINATOR_PROMPT = "Split the task into pieces for the workers, then merge their results into one answer."
WORKER_PROMPT = "Finish the piece you are given and report what you found or made."
# 스웜 노드에 뜻이 없거나 한 노드가 두 주인을 섬기게 하는 칸
_NOT_WITH_SWARM = ("is_template", "dispatch", "aggregate", "pool", "assign", "orchestrator")
_ID_BAD = re.compile(r"[^A-Za-z0-9가-힣_-]+")
EXAM = re.compile(r"evr_[0-9a-f]{16}")  # 시험(D806) 기록의 id


def available() -> bool:
    """이 판에 스웜을 돌리는 엔진이 있는가."""
    return optional_modules.present("backend.executor.swarm_engine")


def reached(goal: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """끝났다고 볼 조건 가운데 몇을 이뤘는가 — 조건이 없는 스웜이면 비었다."""
    states = [g.get("state") for g in goal]
    return {"goal_met": states.count(MET), "goal_total": len(states)} if states else {}


@dataclass(frozen=True)
class Spec:
    """노드의 `swarm` 을 기본값까지 채워 읽은 것 — 엔진과 화면이 같은 값을 본다."""

    workers: tuple[str, ...]
    specialists: tuple[str, ...] = ()
    items: tuple[Any, ...] = ()
    max_workers: Optional[int] = DEFAULTS["max_workers"]
    max_items: Optional[int] = DEFAULTS["max_items"]
    rounds: int = DEFAULTS["rounds"]
    attempts: int = DEFAULTS["attempts"]
    depth: int = DEFAULTS["depth"]
    check: str = DEFAULTS["check"]
    merge: str = "synthesize"
    hedge: bool = DEFAULTS["hedge"]
    setups: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    programs: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    done: tuple[str, ...] = ()
    exam: str = ""

    @property
    def mapped(self) -> bool:
        """조각을 사람이 정했다(지도 모드) — 계획 호출이 없다."""
        return bool(self.items)

    @property
    def pieces(self) -> int:
        """시작할 때 받는 조각의 상한 — 사람이 준 목록이 기본보다 길면 목록이 이긴다. 적지 않은 상한 때문에 준 항목이 빠지지 않는다."""
        return self.max_items or max(PIECES, len(self.items))

    def splits(self, *, paid: bool) -> int:
        """조각이 제 안에서 몇 번까지 다시 나뉘는가(D852). 쓴 만큼 내는 계정이 섞인 스웜(`paid`)에 사람이 목록을 주었으면, 조각의 상한을 따로 적었을 때만 나눈다 — 목록의 수가 곧 사람이 본 값이다."""
        return 0 if paid and self.items and self.max_items is None else self.depth

    def public(self) -> dict[str, Any]:
        # 자리마다의 모델 · 강도(`setups`)는 장부의 자리 줄이 말한다. 조각은 수천일 수 있어 베끼지 않고 수만 적는다
        out = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "setups"}
        return {**{key: list(value) if isinstance(value, tuple) else value for key, value in out.items() if key != "items"}, "items": len(self.items)}


def _whole(value: Any, key: str, default: Optional[int] = None) -> int:
    low, high = LIMITS[key]
    if isinstance(value, bool) or not isinstance(value, int):
        value = DEFAULTS[key] if default is None else default
    return min(high, max(low, value))


def _asked(value: Any, key: str) -> Optional[int]:
    """사람이 적은 수 — 적지 않았으면 None 이고 자원이 정한다."""
    return _whole(value, key) if isinstance(value, int) and not isinstance(value, bool) else None


def is_swarm(node: Any) -> bool:
    return isinstance(node, dict) and isinstance(node.get("swarm"), dict)


def paces_itself(struct: Any) -> bool:
    """이 실행이 스웜뿐인가 — 스웜은 이 PC 의 사정을 재어 몇이 돌지 스스로 정하므로(D850) 서버의 시작 문(D568)이 막지 않는다. 다른 에이전트가 섞인 팀은 여느 실행이다."""
    graph = struct.get("graph") if isinstance(struct, dict) else None
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        return False
    crew = {w for node in nodes if (spec := spec_of(node)) is not None for w in spec.workers}
    return bool(crew) and all(is_swarm(node) or isinstance(node, dict) and node.get("id") in crew for node in nodes)


def keeps_your_folder(struct: Any) -> bool:
    """사용자의 폴더를 그대로 두는 실행인가 — 스웜의 일꾼은 제 사본에서 고치고 합친 것은 스웜의 브랜치에 남는다(`swarm_folders`). 한 폴더를 함께 쓰라고 적은 일꾼이 있거나 다른
    에이전트가 섞였으면 아니다."""
    return paces_itself(struct) and not any((node.get("workspace") or {}).get("mode") == "shared" for node in struct["graph"]["nodes"])


def spec_of(node: Any) -> Optional[Spec]:
    """이 노드가 코디네이터면 그 선언, 아니면 None. 스키마를 지나지 않은 값도 예외 없이 기본으로 읽는다."""
    if not is_swarm(node):
        return None
    raw = node["swarm"]
    items = tuple(raw["items"]) if isinstance(raw.get("items"), list) else ()
    done = tuple(d.strip() for d in raw.get("done") or () if isinstance(d, str) and d.strip())[:MAX_DONE]
    merge = raw.get("merge") if raw.get("merge") in MERGES else ("collect" if items and not done else "synthesize")     # 목표에 대어 볼 답은 하나라야 한다
    exam = raw["exam"] if isinstance(raw.get("exam"), str) and EXAM.fullmatch(raw["exam"]) else ""
    return Spec(
        workers=tuple(w for w in raw.get("workers") or () if isinstance(w, str)),
        specialists=tuple(w for w in raw.get("specialists") or () if isinstance(w, str)), items=items,
        max_workers=_asked(raw.get("max_workers"), "max_workers"), max_items=_asked(raw.get("max_items"), "max_items"),
        rounds=_whole(raw.get("rounds"), "rounds", GOAL_ROUNDS if done else None), attempts=_whole(raw.get("attempts"), "attempts"),
        depth=0 if exam else _whole(raw.get("depth"), "depth"),
        check=raw.get("check") if raw.get("check") in CHECKS else DEFAULTS["check"], merge=merge, hedge=raw.get("hedge") is not False,
        setups=raw["setups"] if isinstance(raw.get("setups"), dict) else {},
        programs=tuple(p for p in raw.get("programs") or () if isinstance(p, str) and p.strip()),
        tools=tuple(t for t in raw.get("tools") or () if isinstance(t, str) and t.strip())[:MAX_TOOLS], done=done, exam=exam)


def exam_of(struct: Any) -> str:
    """이 실행이 시험(D806)이면 그 기록의 id, 아니면 빈 글 — 러너가 도는 평탄한 문서에서 읽는다."""
    graph = struct.get("graph") if isinstance(struct, dict) else None
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    return next((spec.exam for spec in map(spec_of, nodes or ()) if spec is not None and spec.exam), "")


def setup_of(setups: Any, worker: str, job: str, kind: Optional[str] = None) -> dict[str, Any]:
    """시작할 때 정해 둔 그 일꾼의 모델 · 강도(D803) — `job` 은 work(맡은 조각) · again(걸린 조각) · check(확인) · lead(이끌기) · own(에이전트가 본디 쓰던 것)이고, `kind` 는
    조각의 종류다. 종류마다 정한 것이 없으면 일 전체의 것, 아무것도 정하지 않았으면 빈 것이다."""
    mine = setups.get(worker) if isinstance(setups, Mapping) else None
    rows = mine.get(job) if isinstance(mine, dict) else None
    if not isinstance(rows, dict):
        return {}
    found = rows.get(kind or "") or rows.get("")
    return found if isinstance(found, dict) and isinstance(found.get("submodel"), str) else {}


def fit(node: dict[str, Any], setup: Mapping[str, Any]) -> dict[str, Any]:
    """그 노드를 정해 둔 모델 · 강도로 — 새 노드다. 강도가 없는 것은 이름에 강도가 든 모델이라 노드의 것을 뗀다. 빈 것이면 그대로다."""
    if not setup.get("submodel"):
        return node
    out = {**node, "model": {**(node.get("model") or {}), "submodel": setup["submodel"]}}
    if setup.get("effort"):
        out["effort"] = setup["effort"]
    else:
        out.pop("effort", None)
    return out


def settings_of(struct: Any) -> Optional[dict[str, Any]]:
    """스웜 팀이면 `policy.orchestration`, 아니면 None."""
    o = orchestration.pool_settings(struct)
    return o if o is not None and o.get("mode") == orchestration.SWARM else None


def lead_title(title: Any) -> Any:
    """코디네이터에 적힌 제목을 지금의 이름으로."""
    return COORDINATOR_TITLE if title == _TITLE_BEFORE else title


def title_of(node: dict[str, Any]) -> str:
    role = node.get("role") if isinstance(node.get("role"), dict) else {}
    title = str(role.get("title") or "").strip()
    return (lead_title(title) if is_swarm(node) else title) or str(node.get("id") or "")


def names_of(workers: Iterable[dict[str, Any]], keys: Mapping[str, str]) -> dict[str, str]:
    """일꾼을 부를 수 있는 이름(소문자) → 노드 id. 키와 id 가 먼저이고, 제목 · 에이전트 id · 블록 접두를 뗀 id 는 하나만 가리킬 때만 이름이 된다."""
    rows = list(workers)
    out: dict[str, str] = {}
    for n in rows:
        out[str(keys.get(n["id"]) or n["id"]).lower()] = n["id"]
    for n in rows:
        out.setdefault(n["id"].lower(), n["id"])
    loose: dict[str, set[str]] = {}
    for n in rows:
        for name in (title_of(n), n.get("agent_ref"), n["id"].rsplit(".", 1)[-1]):
            if isinstance(name, str) and name.strip():
                loose.setdefault(name.strip().lower(), set()).add(n["id"])
    for name, ids in loose.items():
        if len(ids) == 1:
            out.setdefault(name, next(iter(ids)))
    return out


def seat_behind(instance: str, nodes: Iterable[Any], agent_id: Any = None) -> Optional[dict[str, Any]]:
    """코디네이터의 호출(`<코디네이터>#plan` · `#merge` …) → 그것을 돌린 노드. 자기 계정이 막혀 다른 일꾼의 실행체로 돌았으면(`agent_id` 가 다르다)
    그 실행체를 얹은 것이다. 코디네이터의 호출이 아니면 None."""
    rows = {n["id"]: n for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}
    node = rows.get(instance.split("#", 1)[0])
    if "#" not in instance or not is_swarm(node):
        return None
    out, own = {k: v for k, v in node.items() if k != "swarm"}, node.get("agent_ref")
    judged = instance.split("#", 1)[1].startswith("judge")          # 목표 확인은 확인하는 자리의 모델로 돈다(D808)
    if judged or (agent_id and agent_id != own):
        spec = spec_of(node)
        lender = next((rows[w] for w in spec.workers if w in rows and rows[w].get("agent_ref") == (agent_id or own)), None)
        out = fit(orchestration.lend(out, lender), setup_of(spec.setups, lender["id"], "check" if judged else "lead")) if lender is not None else out
    return {**out, "id": instance}


def calls_each(nodes: Iterable[Any]) -> dict[str, int]:
    """일꾼 하나가 받을 호출의 어림 — 시작 전 비용 견적이 쓴다. 조각의 수를 일꾼 종류로 나누고, 다른 일꾼이 확인하는 스웜이면 조각마다 한 번을 더 센다. 조각이 다시 나뉠 수 있으면
    부분까지 모두 세어 상한까지로 보고 나눈 조각을 합치는 호출을 더한다. 나뉘지 않으면 준 목록의 수, 없으면 한꺼번에 도는 수이고 그것도 정하지 않았으면 상한이다."""
    out: dict[str, int] = {}
    for node in nodes:
        spec = spec_of(node)
        if spec is not None and spec.exam:          # 시험은 조각마다 답할 일꾼이 정해져 있다
            out.update({w: sum(isinstance(i, dict) and i.get("worker") == w for i in spec.items) for w in spec.workers})
        elif spec is not None and spec.workers:
            pieces, joins = spec.pieces, 0
            if spec.splits(paid=True):
                joins = max(0, pieces - max(1, len(spec.items))) // 2       # 하나를 나누면 부분이 적어도 둘이다
            else:
                pieces = min(len(spec.items) or spec.max_workers or pieces, pieces)
            calls = pieces * (2 if spec.check == "peer" else 1) + joins
            out.update({w: max(1, -(-calls // len(spec.workers))) for w in spec.workers})
    return out


def at_once(nodes: Iterable[Any]) -> int:
    """이 노드들의 스웜이 한꺼번에 띄울 수 있는 일꾼의 합 — 스웜이 없으면 0. 차례로 도는 스웜도 더하고, 동시 수를 정하지 않은 스웜은 상한까지로 센다(넘겨 세는 쪽이 안전하다)."""
    return sum(spec.max_workers or LIMITS["max_workers"][1] for spec in map(spec_of, nodes) if spec is not None)


# ── 규칙 ─────────────────────────────────────────────────────────────────
def _setting_problems(raw: dict[str, Any], members: list[dict[str, Any]]) -> list[str]:
    """설정의 값은 스키마가 막는다. 여기는 돌지만 뜻대로가 아닌 것(경고)이다."""
    out: list[str] = []
    items = raw.get("items") if isinstance(raw.get("items"), list) else []
    limit = raw.get("max_items")
    if isinstance(limit, int) and not isinstance(limit, bool) and len(items) > limit:
        out.append(f"Swarm: max_items is {limit}, so {len(items) - limit} of the {len(items)} listed pieces never run")
    ids = [n["id"] for n in members]
    special = [w for w in raw.get("specialists") or [] if isinstance(w, str)]
    out.extend(f"Swarm: specialist '{w}' is not one of its workers — it is ignored" for w in special if w not in ids)
    if ids and set(ids) <= set(special):
        out.append("Swarm: every worker is a specialist — any of them takes the pieces that name nobody")
    known = names_of(members, orchestration.member_keys(ids))
    lost = sorted({str(i["worker"]) for i in items if isinstance(i, dict) and i.get("worker") and str(i["worker"]).strip().lower() not in known})
    if lost:
        out.append(f"Swarm: no worker is called {', '.join(repr(x) for x in lost[:5])} — any worker takes those pieces")
    return out


def _asks_coordinator(raw: dict[str, Any]) -> bool:
    """코디네이터가 모델을 부르는가 — 조각이 정해졌고 결과를 잇기만 하면 부르지 않는다."""
    return not raw.get("items") or raw.get("merge") == "synthesize" or bool(raw.get("done") and raw.get("merge") is None)


def problems(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> tuple[list[str], list[str]]:
    """스웜 팀 원본의 규칙(오류, 경고) — 검증기가 부른다. 스웜 팀이 아니면 둘 다 비었다."""
    o = settings_of(struct)
    if o is None:
        return [], []
    if not available():
        return [ABSENT], []
    errors = orchestration.member_problems(struct, pool="a swarm", team="a swarm", why="the orchestrator hands out the work")
    warnings: list[str] = []
    members = orchestration.members_of(struct)
    raw = o.get("swarm") if isinstance(o.get("swarm"), dict) else {}
    if not members:
        errors.append("A swarm needs at least one agent to work")
    if len(members) > MAX_WORKER_KINDS:
        errors.append(f"A swarm takes up to {MAX_WORKER_KINDS} kinds of workers — it has {len(members)}. One worker can run many pieces at once")
    errors.extend(f"Node '{n['id']}': a swarm worker cannot run a swarm of its own" for n in members if is_swarm(n))
    lead = orchestration.lead_of(struct, agent_lookup)
    want = o.get("conductor")
    if want is not None and members and (not isinstance(want, str) or want not in {n["id"] for n in members}):
        warnings.append(f"policy.orchestration.conductor '{want}' is not an agent in this team — '{lead}' is the orchestrator instead")
    graph = struct.get("graph") if isinstance(struct.get("graph"), dict) else {}
    if graph.get("edges"):
        warnings.append("Swarm: the edges are not used — the orchestrator splits the task and any free worker takes a piece "
                        "(switch to Workflow to run the drawn graph)")
    if graph.get("parallel_groups"):
        warnings.append("Swarm: parallel groups are not used — the engine decides how many workers run at once")
    warnings.extend(_setting_problems(raw, members))
    node = next((n for n in members if n["id"] == lead), None)
    if node is not None and _asks_coordinator(raw) and not orchestration.can_conduct(node, agent_lookup):
        if want == lead:
            errors.append(f"policy.orchestration.conductor '{lead}': agent '{node.get('agent_ref')}' cannot run headless (a WSL or terminal-only "
                          "agent), and the orchestrator always runs headless — pick another member as the orchestrator")
        else:
            errors.append("No member of this swarm can be the orchestrator, which always runs headless — add a member whose agent runs headless")
    return errors, warnings


def node_problems(nodes: list[dict[str, Any]], edges: list[dict[str, Any]], groups: list[dict[str, Any]],
                  finals: Iterable[Any] = ()) -> tuple[list[str], list[str]]:
    """노드에 적은 `swarm` 의 규칙(오류, 경고). 오류는 엔진이 돌릴 수 없는 선언이다 — 일꾼은 코디네이터 하나만 섬기고 엣지 · 그룹으로는 불리지 않는다."""
    errors: list[str] = []
    warnings: list[str] = []
    by_id = {n.get("id"): n for n in nodes if isinstance(n, dict)}
    grouped = {m for g in groups or [] for m in g.get("nodes") or []}
    owner: dict[str, str] = {}
    for n in by_id.values():
        if not is_swarm(n):
            continue
        nid, raw = n.get("id"), n["swarm"]
        if not available():
            errors.append(f"Node '{nid}': {ABSENT[0].lower()}{ABSENT[1:]}")
            continue
        if n.get("kind", "agent") != "agent":
            errors.append(f"Node '{nid}': only an agent node can run a swarm")
            continue
        errors.extend(f"Node '{nid}': '{key}' cannot be used on a swarm node" for key in _NOT_WITH_SWARM if n.get(key))
        for w in raw.get("workers") or []:
            worker = by_id.get(w)
            if worker is None:
                errors.append(f"Node '{nid}': swarm worker '{w}' is not a node in this team")
                continue
            if w == nid or is_swarm(worker):
                errors.append(f"Node '{nid}': swarm worker '{w}' cannot run a swarm of its own")
                continue
            if worker.get("kind", "agent") != "agent" or not worker.get("is_template"):
                errors.append(f"Node '{nid}': swarm worker '{w}' must be an agent node with is_template=true")
            if w in owner:
                errors.append(f"Node '{w}' works for two swarms ('{owner[w]}' and '{nid}') — give each swarm its own worker nodes")
            owner[w] = str(nid)
            if worker.get("pool"):
                errors.append(f"Node '{w}': a swarm worker takes no agent pool — list each agent as its own worker")
            if w in grouped:
                errors.append(f"Node '{w}': a swarm worker cannot be in a parallel group — the engine decides how many run at once")
            if any(w in (e.get("from"), e.get("to")) for e in edges or []):
                errors.append(f"Node '{w}': a swarm worker takes no edges — the swarm hands it its work and '{nid}' returns the result")
            if w in set(finals):
                errors.append(f"final_output '{w}' is a swarm worker — use '{nid}', which returns the merged result")
        if n.get("output_contract") == "structured_json":
            if spec_of(n).merge == "collect":
                errors.append(f"Node '{nid}': merge 'collect' joins the results as text, so it cannot fill an output_schema — use merge 'synthesize'")
            elif isinstance(raw.get("rounds"), int) and raw["rounds"] > 1:
                warnings.append(f"Node '{nid}': a swarm that answers in JSON merges once — rounds {raw['rounds']} has no effect")
        members = [by_id[w] for w in raw.get("workers") or [] if w in by_id]
        warnings.extend(f"Node '{nid}': {w}" for w in _setting_problems(raw, members))
    return errors, warnings


# ── 컴파일 ───────────────────────────────────────────────────────────────
def compile_swarm(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> dict[str, Any]:
    """스웜 팀 → 코디네이터 하나와 일꾼 템플릿들. 스웜 팀이 아니면 원본 그대로다(멱등 — 컴파일 결과에는 `policy.orchestration` 이 없다).

    코디네이터는 멤버 한 명의 실행체와 능력의 경계를 빌린다(지휘자와 같다 — `orchestration.borrow`). 멤버는 모두 일꾼이다: 코디네이터에게 실행체를 빌려준
    멤버도 일한다. 전송로를 안 적은 일꾼은 headless 다 — 수십 개를 한꺼번에 띄우는 자리라 터미널이 기본이면 이 PC 가 먼저 막힌다. 사람이 터미널을 적었거나
    headless 로 못 도는 에이전트(WSL · 터미널 전용)는 그대로 둔다.
    """
    o = settings_of(struct)
    if o is None:
        return struct
    errors, _ = problems(struct, agent_lookup)
    if errors:
        raise OrchestrationError(errors[0])
    out = copy.deepcopy(struct)
    members = orchestration.members_of(out)
    lead_id = orchestration.lead_of(out, agent_lookup)
    lead = next(n for n in members if n["id"] == lead_id)
    cid = orchestration.free_id(COORDINATOR_ID, {n["id"] for n in members})
    declared = o.get("swarm") if isinstance(o.get("swarm"), dict) else {}
    coordinator: dict[str, Any] = {
        "id": cid, "kind": "agent", **fit(orchestration.borrow(lead), setup_of(declared.get("setups"), lead_id, "lead")),
        "role": {"title": COORDINATOR_TITLE, "scope": COORDINATOR_SCOPE},
        "role_prompt": COORDINATOR_PROMPT, "transport": "headless", "raw": False, "output_contract": "prose",
        "swarm": {**declared, "workers": [n["id"] for n in members]},
    }
    coordinator.setdefault("timeout_seconds", WORKER_TIMEOUT)
    for n in members:
        n.pop("position", None)          # 코디네이터는 좌표가 없다 — run 그림이 둘을 한 판으로 배치하게 한다(동적 팀과 같다)
        n["is_template"] = True
        n.setdefault("timeout_seconds", WORKER_TIMEOUT)
        if not n.get("transport") and orchestration.can_conduct(n, agent_lookup):
            n["transport"] = "headless"
    graph = out.setdefault("graph", {})
    graph.update({"nodes": [coordinator, *members], "edges": [], "parallel_groups": [], "final_output": cid})
    graph.pop("final_outputs", None)
    out["policy"] = {k: v for k, v in (out.get("policy") or {}).items() if k != "orchestration"}
    return out


# ── 즉석 스웜 ────────────────────────────────────────────────────────────
def ad_hoc(agents: list[dict[str, Any]], *, coordinator: Optional[str] = None, specialists: Iterable[str] = (),
           settings: Optional[dict[str, Any]] = None, setups: Optional[Mapping[str, Any]] = None, programs: Iterable[str] = (),
           experts: Iterable[Mapping[str, Any]] = (), title: Optional[str] = None, permission: Optional[str] = None,
           agent_lookup: Optional[AgentLookup] = None) -> dict[str, Any]:
    """로스터 에이전트들로 지은 저장하지 않는 스웜 팀. `agents` 는 로스터 문서, `coordinator` 는 그 가운데 하나의 id(없으면 headless 로 도는 첫 에이전트),
    `specialists` 는 이름으로 부른 조각만 맡을 에이전트의 id 들, `setups` 는 에이전트 id → 자리마다 정해 둔 모델 · 강도(D803), `programs` 는 이 PC 에서 부를 수 있는 전문 도구의
    줄(D804), `experts` 는 이번 실행에만 서는 전문가들(D808, `{doc, name, does, instructions, skills?, setups?}` — `doc` 이 실행체를 빌려줄 로스터 문서다), `title` 은 Runs 에 보일 이름이다.

    노드에는 `agent_ref` 와 짧은 지시만 적는다 — 모델 · 성향 · 스킬 · 권한 상한은 평탄화가 로스터에서 얹는다(D95). 정해 둔 모델 · 강도만 여기 적혀 로스터의 빈칸을
    채운다. 작업 폴더 · 네트워크는 run 의 칸이라 여기 없다. 권한도 그렇지만 사람이 고른 `full` 은 노드에도 적는다(`permission`) — 사람의 설정으로 도는 에이전트는 run 이
    full 이어도 노드에 적혀 있어야 full 이고(D111), 없으면 시험 하나 못 돌린다. 에이전트마다의 권한 상한은 그대로 이긴다. 보통의 팀과 같은 준비 · 검증 · 비용 문을 지난다.
    """
    from backend import roster

    experts, wide = list(experts), {"permission": "full"} if permission == "full" else {}
    lookup = agent_lookup or {str(d.get("id")): d for d in [*agents, *(e["doc"] for e in experts)]}.get
    nodes: list[dict[str, Any]] = []
    ids: dict[str, str] = {}

    def seat(name: str, spare: str, doc: Mapping[str, Any], jobs: Any, *, title: str, scope: Any, prompt: str) -> dict[str, Any]:
        """일꾼 하나의 노드 — `jobs` 는 그 자리의 정해 둔 모델 · 강도다."""
        aid = str(doc["id"])
        nid = orchestration.free_id(_ID_BAD.sub("-", name).strip("-")[:40] or spare, {n["id"] for n in nodes})
        about = " ".join(str(scope or "").split())[:120]
        node = {"id": nid, "agent_ref": aid, "role": {"title": title[:48], **({"scope": about} if about else {})}, "role_prompt": prompt, "output_contract": "prose", **wide}
        if orchestration.can_conduct(node, lookup):
            node["transport"] = "headless"
        if own := setup_of({aid: jobs}, aid, "work"):
            node = fit({**node, "model": {"id": str((doc.get("engine") or {}).get("model_id") or aid)}}, own)
        nodes.append(node)
        return node

    for doc in agents:
        aid = str(doc.get("id") or "")
        if aid and aid not in ids:
            ids[aid] = seat(aid, "worker", doc, (setups or {}).get(aid), title=str(doc.get("name") or aid), scope=roster.about(doc), prompt=WORKER_PROMPT)["id"]
    if not nodes:
        raise OrchestrationError("A swarm needs at least one agent to work")
    if coordinator is not None and coordinator not in ids:
        raise OrchestrationError(f"The orchestrator '{coordinator}' is not one of this swarm's agents")
    block: dict[str, Any] = {"mode": orchestration.SWARM}
    if coordinator is not None:
        block["conductor"] = ids[coordinator]
    clean = {k: v for k, v in (settings or {}).items() if v is not None and v != [] and k not in ("workers", "specialists", "setups", "programs", "experts")}
    only = [ids[aid] for aid in dict.fromkeys(specialists) if aid in ids]
    fitted = {ids[aid]: copy.deepcopy(jobs) for aid, jobs in (setups or {}).items() if aid in ids and jobs}
    for expert in experts:
        name = " ".join(str(expert.get("name") or "").split())
        node = seat(name, "expert", expert["doc"], expert.get("setups"), title=name or "Expert", scope=expert.get("does"),
                    prompt="\n\n".join(part for part in (str(expert.get("instructions") or "").strip(), WORKER_PROMPT) if part))
        if expert.get("skills"):
            node["skills"] = list(expert["skills"])
        if expert.get("setups"):
            fitted[node["id"]] = copy.deepcopy(expert["setups"])
        only.append(node["id"])
    if only:
        clean["specialists"] = only
    if fitted:
        clean["setups"] = fitted
    if tools := [line for line in programs if line]:
        clean["programs"] = tools
    if clean:
        block["swarm"] = clean
    return {
        "meta": {"id": AD_HOC, "name": " ".join((title or "").split())[:60] or "Swarm", "version": 1, "status": "verified", "task_tags": ["general"],
                 "description": "Splits one task across many workers (ephemeral, not saved)"},
        "graph": {"nodes": nodes, "edges": [], "parallel_groups": [], "final_output": nodes[0]["id"]},
        "policy": {"workspace": "optional", "orchestration": block},
    }


# ── 기록의 자리 ──────────────────────────────────────────────────────────
def folder(run_dir: Path) -> Path:
    return Path(run_dir) / "swarm"


def record_path(run_dir: Path, nid: str, iteration: int) -> Path:
    """스웜 한 번의 장부 파일. 결과 전문은 같은 이름의 폴더에 조각마다 한 파일이다(`results_dir`)."""
    return folder(run_dir) / f"{node_segment(nid)}-{int(iteration)}.json"


def results_dir(run_dir: Path, nid: str, iteration: int) -> Path:
    return folder(run_dir) / f"{node_segment(nid)}-{int(iteration)}"


def record_files(run_dir: Path) -> list[Path]:
    base = folder(run_dir)
    return sorted(base.glob("*.json")) if base.is_dir() else []


def read_record(path: Path) -> Optional[dict[str, Any]]:
    """장부 하나 — 깨졌거나 쓰는 도중인 파일이면 None."""
    try:
        doc = run_record.read(path)
    except (OSError, ValueError):
        return None
    return {**doc, "title": lead_title(doc.get("title"))} if isinstance(doc, dict) and isinstance(doc.get("node"), str) and isinstance(doc.get("items"), list) else None


def read_records(run_dir: Path, *, skip: Container[str] = ()) -> list[dict[str, Any]]:
    """이 run 의 스웜 장부들 — 시작한 차례대로. `skip` 은 읽지 않을 파일의 이름들이다(도는 엔진에게 물은 것)."""
    docs = [doc for path in record_files(run_dir) if path.name not in skip and (doc := read_record(path)) is not None]
    return sorted(docs, key=lambda d: (d.get("started_at") or 0, d["node"]))
