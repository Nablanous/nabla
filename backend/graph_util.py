"""그래프 위상 유틸 — validator 와 team_runner 가 **동일한** 정의를 공유한다.

루프(back) 엣지·entry 노드·reachability 를 여기서만 계산한다. team_runner 가 이
정의를 독립적으로 재계산하면 validator 와 어긋나(검증기가 max_iterations 를 강제하지
않은 엣지를 runner 가 루프로 취급하는 등) 위험하므로, 반드시 이 모듈을 import 해서 쓴다.

핵심 정의:
  - **루프 엣지** = 사이클을 닫는 엣지(DFS 에서 회색=현재 스택 위 노드로 향하는 엣지).
    2-사이클의 정방향 엣지는 루프로 오탐하지 않는다.
  - **정방향 엣지** = 루프 엣지가 아닌 모든 엣지.
  - **entry 노드** = 정방향 in-degree 0 (루프 엣지는 in-degree 계산에서 제외).
    → 루프로 인해 in-degree>0 이 된 진짜 진입점(예: hierarchy leader)을 놓치지 않는다.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional


def build_forward_adjacency(
    node_ids: list[str], edges: list[dict[str, Any]]
) -> dict[str, list[tuple[str, int]]]:
    adj: dict[str, list[tuple[str, int]]] = {n: [] for n in node_ids}
    for i, e in enumerate(edges):
        f, t = e.get("from"), e.get("to")
        if f in adj and t in adj:
            adj[f].append((t, i))
    return adj


def _marks_loop(edge: dict[str, Any]) -> bool:
    """작성자가 이 엣지를 루프로 의도했다는 표지 — `max_iterations` 값이 있다. 상한 없는 루프(D15, 조건만 있는
    엣지)는 표지가 없어 옛 DFS 판정을 따른다 — `condition` 은 정방향 분기(D33)에도 쓰이므로 표지가 못 된다."""
    return edge.get("max_iterations") is not None


def _dfs_back_edges(node_ids: list[str], edges: list[dict[str, Any]], allowed: set[int]) -> set[int]:
    """`allowed` 엣지만으로 선언 순서 DFS 를 돌려 사이클을 닫는(회색 노드로 향하는) 엣지를 낸다."""
    adj: dict[str, list[tuple[str, int]]] = {n: [] for n in node_ids}
    for i, e in enumerate(edges):
        if i in allowed:
            adj[e["from"]].append((e["to"], i))

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in node_ids}
    back: set[int] = set()

    for start in node_ids:
        if color[start] != WHITE:
            continue
        color[start] = GRAY
        stack: list[tuple[str, Any]] = [(start, iter(adj[start]))]
        while stack:
            node, it = stack[-1]
            pushed = False
            for (t, idx) in it:
                if color[t] == GRAY:
                    back.add(idx)
                elif color[t] == WHITE:
                    color[t] = GRAY
                    stack.append((t, iter(adj[t])))
                    pushed = True
                    break
            if not pushed:
                color[node] = BLACK
                stack.pop()
    return back


def _reaches(adj: dict[str, list[str]], src: str, dst: str) -> bool:
    seen: set[str] = set()
    stack = [src]
    while stack:
        n = stack.pop()
        if n == dst:
            return True
        if n in seen:
            continue
        seen.add(n)
        stack.extend(adj.get(n) or [])
    return False


def loop_edge_indices(node_ids: Iterable[str], edges: list[dict[str, Any]]) -> set[int]:
    """루프(back)를 닫는 엣지의 인덱스 집합.

    두 단계다(2026-09-25, 감사 R-8). 예전엔 DFS 를 **노드 선언 순서**로만 시작해서, 사이클의 어느 엣지가 루프가
    되는지가 선언 순서에 좌우됐다 — 검증자가 세 번째 풀이자로 되돌아가는 재작업 엣지(`max_iterations` 있음)가
    정방향 분기로, 풀이자 → 검증자 정방향 엣지가 루프로 판정돼 사용자는 엉뚱한 엣지를 탓하는 오류 둘을 받았다.

    1. 표지도 조건도 **없는** 엣지만으로 옛 DFS 를 돌린다 — 그 안의 사이클(조건·상한 없는 되돌림, validator 가 거절한다)은
       옛 판정 그대로다.
    2. **조건만 있는** 엣지(상한 없는 D15 루프 후보·정방향 분기), 그다음 **표지가 있는** 엣지를 각각 선언 순서로 본다.
       대상이 지금까지의 정방향 엣지만으로 출발지에 닿으면(사이클을 닫으면) 루프, 아니면 정방향으로 들인다 — 정방향
       그래프는 끝까지 비순환이다. 표지 엣지를 **마지막**에 보므로 표지와 조건 엣지가 한 사이클에 있으면 표지 엣지가 루프다.

    조건만 있는 루프를 2단계에 넣은 것은 2차 감사 V2-E-17 이다 — 예전엔 그런 루프가 옛 DFS 에 남아 노드 선언 순서에 따라
    검증자 → 풀이자 재작업(조건만)이 정방향으로, 풀이자 → 검증자가 루프로 뒤집혔다. 이 레포의 실제 그래프 578개(프리셋·
    예제·저장 팀·옛 실행 스냅샷, 조건만 있는 루프가 든 것 21개)에서 판정이 바뀐 것은 0개였다(2026-09-25).
    프런트의 사본(`frontend/src/lib/graph.js` `loopEdgeIndices`)은 같은 규칙이고
    `tests/governance/test_loop_classification_parity.py` 가 둘을 맞춘다(불변식 4).
    """
    node_ids = list(node_ids)
    ids = set(node_ids)
    valid = [i for i, e in enumerate(edges) if e.get("from") in ids and e.get("to") in ids]
    marked = [i for i in valid if _marks_loop(edges[i])]
    cond_only = [i for i in valid if not _marks_loop(edges[i]) and edges[i].get("condition") is not None]
    plain = {i for i in valid if not _marks_loop(edges[i]) and edges[i].get("condition") is None}

    back = _dfs_back_edges(node_ids, edges, plain)
    fwd: dict[str, list[str]] = {n: [] for n in node_ids}
    for i in sorted(plain - back):
        fwd[edges[i]["from"]].append(edges[i]["to"])
    for i in cond_only + marked:
        u, v = edges[i]["from"], edges[i]["to"]
        if u == v or _reaches(fwd, v, u):
            back.add(i)
        else:
            fwd[u].append(v)
    return back


def forward_edge_indices(node_ids: Iterable[str], edges: list[dict[str, Any]]) -> set[int]:
    loops = loop_edge_indices(node_ids, edges)
    return {i for i in range(len(edges)) if i not in loops}


def forward_indegree(
    node_ids: list[str], edges: list[dict[str, Any]]
) -> dict[str, int]:
    loops = loop_edge_indices(node_ids, edges)
    indeg = {n: 0 for n in node_ids}
    for i, e in enumerate(edges):
        if i in loops:
            continue
        t = e.get("to")
        if t in indeg:
            indeg[t] += 1
    return indeg


def entry_nodes(node_ids: list[str], edges: list[dict[str, Any]]) -> list[str]:
    """정방향 in-degree 0 인 노드(초기 query 수신점)."""
    indeg = forward_indegree(node_ids, edges)
    return [n for n in node_ids if indeg[n] == 0]


def swarm_workers(nodes: Iterable[Any]) -> dict[str, str]:
    """스웜(D765)의 일꾼 → 그 스웜의 코디네이터. 일꾼은 코디네이터의 `swarm.workers` 에만 적히고 엣지를 갖지 않는다 — 스케줄러가 부르지 않고
    코디네이터가 도는 동안 엔진이 조각마다 인스턴스로 부른다. 프런트 `lib/graph.js` 의 `swarmWorkers` 가 같은 답을 낸다(parity 시험)."""
    rows = [n for n in nodes if isinstance(n, dict)]
    ids = {n.get("id") for n in rows}
    out: dict[str, str] = {}
    for n in rows:
        decl = n.get("swarm")
        workers = decl.get("workers") if isinstance(decl, dict) else None
        for w in workers if isinstance(workers, list) else ():
            if isinstance(w, str) and w in ids and w != n.get("id"):
                out.setdefault(w, n["id"])
    return out


def entries_of(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[str]:
    """그래프의 입구 — `entry_nodes` 에서 스웜의 일꾼을 뺀 것. 일꾼은 들어오는 엣지가 없지만 질문을 처음 받는 자리가 아니다."""
    workers = swarm_workers(nodes)
    return [n for n in entry_nodes([n["id"] for n in nodes if isinstance(n, dict) and n.get("id")], edges) if n not in workers]


def forward_reachable(
    node_ids: list[str], edges: list[dict[str, Any]], starts: Iterable[str]
) -> set[str]:
    """정방향 엣지만 따라 starts 에서 도달 가능한 노드 집합."""
    adj = build_forward_adjacency(node_ids, edges)
    loops = loop_edge_indices(node_ids, edges)
    seen: set[str] = set()
    stack = [s for s in starts if s in adj]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        for (t, idx) in adj[n]:
            if idx in loops:
                continue
            if t not in seen:
                stack.append(t)
    return seen


def contributors_to(
    node_ids: list[str], edges: list[dict[str, Any]], target: str
) -> set[str]:
    """**모든** 엣지(정방향+루프)를 역으로 따라 target 에 기여하는 노드 집합.

    루프 엣지도 포함해야 한다: 예) verifier→worker 루프에서 verifier 는 worker(최종)에
    피드백으로 기여하므로 contributor 다.
    """
    radj: dict[str, list[str]] = {n: [] for n in node_ids}
    for e in edges:
        f, t = e.get("from"), e.get("to")
        if f in radj and t in radj:
            radj[t].append(f)
    seen: set[str] = set()
    stack = [target] if target in radj else []
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        for p in radj[n]:
            if p not in seen:
                stack.append(p)
    return seen


def reverse_reachable(
    node_ids: list[str], edges: list[dict[str, Any]], target: str
) -> set[str]:
    """**정방향** 엣지만 역으로 따라 target 에 닿는 노드 집합(target 포함). 루프 엣지는 안 탄다."""
    loops = loop_edge_indices(node_ids, edges)
    radj: dict[str, list[str]] = {n: [] for n in node_ids}
    for i, e in enumerate(edges):
        if i in loops:
            continue
        f, t = e.get("from"), e.get("to")
        if f in radj and t in radj:
            radj[t].append(f)
    seen: set[str] = set()
    stack = [target] if target in radj else []
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        stack.extend(p for p in radj[n] if p not in seen)
    return seen


def loop_body(
    node_ids: list[str], edges: list[dict[str, Any]], entry: str, checker: str
) -> set[str]:
    """루프 엣지 checker→entry 의 본문 = 정방향 경로 entry..checker 위의 노드들(양 끝 포함).

    러너의 재시도 본문과 validator 의 '루프 본문 안 분기' 경고가 이 한 정의를 쓴다(불변식 4).
    """
    return forward_reachable(node_ids, edges, [entry]) & reverse_reachable(node_ids, edges, checker)


def body_batches(
    body: list[str], preds: dict[Any, Any], groups: Optional[list[dict[str, Any]]] = None
) -> list[list[str]]:
    """재시도 본문(topo 순)을 함께 돌 묶음으로 — 본문 순서로 걷다가 그룹 멤버를 만나면 같은 그룹의 뒤 멤버를 당겨 온다.

    당겨 오는 멤버는 본문 안의 선행자가 이미 끝난 것뿐이다. 그 밖의 노드는 제자리라 그룹이 없는 본문은 순서가 그대로다.
    `body` 에 템플릿도 넣는다 — 템플릿을 빼면 그 인스턴스의 출력을 읽는 멤버가 스포너보다 앞서 옛 회차의 출력을 읽는다.
    """
    group_of = {m: g.get("id") for g in groups or [] for m in g.get("nodes") or []}
    inside = set(body)
    done: set[str] = set()
    batches: list[list[str]] = []
    for pos, node in enumerate(body):
        if node in done:
            continue
        gid = group_of.get(node)
        batch = [node]
        if gid is not None:
            batch += [n for n in body[pos + 1:]
                      if n not in done and group_of.get(n) == gid and not (set(preds.get(n) or ()) & inside) - done]
        batches.append(batch)
        done.update(batch)
    return batches


def loop_work_ends(
    node_ids: list[str], edges: list[dict[str, Any]], entry: str, checker: str, judges: Iterable[str]
) -> list[str]:
    """루프 본문(`loop_body`)의 **말단 작업 노드** — 판정 노드(`judges`)를 뺀 본문 노드 가운데, 본문 안의 다음 작업 노드로 가는
    정방향 엣지가 없는 것을 위상 순서로 낸다. 검증이 끝내 통과하지 못한 run 에서 "마지막 초안" 이 어느 노드의 글인지를 정한다(D412).

    판정 노드는 일을 하지 않고 판정을 하므로 후보가 아니고, 판정 노드로 가는 엣지는 "다음 작업" 으로 세지 않는다 — 그래서 직렬 판정자
    (작성자 → 판정 1 → 판정 2)에서도 작성자가 말단으로 남는다. 판정자가 근거 노드도 입력으로 받는 모양(조사 → 판정)은 근거 노드가 본문
    밖이라 영향이 없다. 스폰 템플릿(리더 → 템플릿 → 판정)도 본문 노드다.
    """
    judge_set = set(judges)
    work = {b for b in loop_body(node_ids, edges, entry, checker) if b not in judge_set}
    forward = forward_edge_indices(node_ids, edges)
    has_next = {e.get("from") for i, e in enumerate(edges)
                if i in forward and e.get("from") in work and e.get("to") in work and e.get("from") != e.get("to")}
    return [b for b in topo_order(node_ids, edges, [n for n in node_ids if n in work]) if b not in has_next]


def dispatch_plan(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> dict[str, tuple[list[int], set[str]]]:
    """감독자 루프(D137) — `dispatch: true` 노드마다 (돌아오는 루프 엣지의 인덱스, 담당 영역).

    돌아오는 엣지 = 그 노드로 들어오는 루프 엣지(자기 자신·템플릿 출발 집계 루프 제외). 영역 = 돌아오는 엣지 u→d 마다
    `loop_body(d, u)` 를 합치고 d 를 뺀 것 — 캔버스에 그려 둔 경로 d → … → u 위의 노드들이다. 러너는 회차마다 이 영역만 다시
    판정해 돌리고, validator 는 영역 규칙(그룹·중첩·밖에서 들어오는 루프)을 이 한 정의로 본다(불변식 4).
    """
    node_ids = [n.get("id") for n in nodes if isinstance(n, dict) and n.get("id")]
    templates = {n.get("id") for n in nodes if isinstance(n, dict) and n.get("is_template")}
    loops = loop_edge_indices(node_ids, edges)
    direct_aggs = direct_aggregation_edge_indices(nodes, edges)
    plan: dict[str, tuple[list[int], set[str]]] = {}
    for n in nodes:
        if not (isinstance(n, dict) and n.get("dispatch") and n.get("id") in node_ids):
            continue
        d = n["id"]
        returns = [i for i in sorted(loops)
                   if edges[i].get("to") == d and edges[i].get("from") not in (d, *templates)]
        region: set[str] = set()
        for i in returns:
            region |= loop_body(node_ids, edges, d, edges[i]["from"])
        region.discard(d)
        # 담당 안 노드로 돌아오는 간접 집계 루프(u → v, u 는 템플릿, v 는 직접 스포너가 아님)의 본문도
        # 같은 회차 안에 묶는다 — 본문이 영역 밖에 남으면 담당 안 후속 판정 노드가 집계 전 출력을 읽는다.
        while True:
            added: set[str] = set()
            for i in sorted(loops):
                if i in direct_aggs:
                    continue
                u, v = edges[i].get("from"), edges[i].get("to")
                if u in templates and v in region:
                    added |= loop_body(node_ids, edges, v, u)
            added.discard(d)
            if added <= region:
                break
            region |= added
        plan[d] = (returns, region)
    return plan


def reentrant_nodes(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]],
    parallel_groups: Optional[list[dict[str, Any]]] = None,
) -> set[str]:
    """다음 회차가 같은 세션을 다시 쓸 수 있는 노드의 닫힘(Watch §6.3).

    루프 본문 · 감독자와 담당 영역 · 여러 라운드의 병렬 멤버가 씨앗이다. 그 생산자가 다시 펼치는 스폰 대상은
    되돌림 경로 밖이어도 다시 실행되므로, 스폰 엣지의 도착점을 더 늘지 않을 때까지 붙인다.
    """
    node_ids = [n["id"] for n in nodes if isinstance(n, dict) and n.get("id")]
    ids = set(node_ids)
    again: set[str] = set()
    for i in loop_edge_indices(node_ids, edges):
        e = edges[i]
        again |= loop_body(node_ids, edges, e["to"], e["from"])
    for supervisor, (_, region) in dispatch_plan(nodes, edges).items():
        again.add(supervisor)
        again |= region
    for group in parallel_groups or []:
        if isinstance(group.get("rounds"), int) and group["rounds"] >= 2:
            again.update(n for n in group.get("nodes") or [] if n in ids)
    while True:
        spawned = {e.get("to") for e in edges
                   if "spawn" in e and e.get("from") in again and e.get("to") in ids}
        if spawned <= again:
            return again
        again |= spawned


#: 캔버스가 `Orchestrator` 로 표시하는 자리 둘(D194) — 새 kind 가 아니라 이미 있는 두 프리미티브의 이름이다
ORCHESTRATOR_ROLES = ("supervisor", "pool_leader")


def orchestrator_roles(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, str]:
    """orchestrator 노드(PRD orchestration §5.1, D194) — 노드 id → `supervisor` · `pool_leader`.

    `supervisor` 는 감독자 루프(`dispatch: true`, D137)의 감독자, `pool_leader` 는 풀(D138)이 있는 워커 템플릿으로 펼치는 spawn
    엣지의 출발지다. 둘 다면 감독자다(검증기가 감독자의 spawn 을 막는다). 캔버스 표지 · 검증기의 자격 경고 · 러너의 과제 절이
    이 한 정의를 쓰고, 프런트 `lib/graph.js` 의 `orchestratorRoles` 가 같은 답을 낸다(parity 시험).
    """
    by_id = {n.get("id"): n for n in nodes if isinstance(n, dict) and n.get("id")}
    out: dict[str, str] = {}
    for nid, n in by_id.items():
        if n.get("dispatch") and not n.get("is_template"):
            out[nid] = "supervisor"
    for e in edges:
        if not isinstance(e, dict) or "spawn" not in e:
            continue
        src, tmpl = e.get("from"), by_id.get(e.get("to")) or {}
        if src in by_id and src not in out and tmpl.get("is_template") and tmpl.get("pool"):
            out[src] = "pool_leader"
    return out


def topo_order(
    node_ids: list[str], edges: list[dict[str, Any]], subset: Iterable[str]
) -> list[str]:
    """subset 을 **정방향** 엣지 기준 위상 순서로(Kahn). 처음 준비된 노드는 subset 순서, 그 뒤로 풀리는 노드는 엣지 선언 순서,
    사이클 잔여는 뒤에 subset 순서로.

    러너가 재시도 본문을 다시 돌리는 순서다 — 본문은 `loop_body` 가, 순서는 이것이 정한다(불변식 4).
    """
    subset = list(subset)
    sset = set(subset)
    loops = loop_edge_indices(node_ids, edges)
    indeg = {n: 0 for n in sset}
    adj: dict[str, list[str]] = {n: [] for n in sset}
    for i, e in enumerate(edges):
        if i in loops:
            continue
        f, t = e.get("from"), e.get("to")
        if f in sset and t in sset:
            adj[f].append(t)
            indeg[t] += 1
    ready = [n for n in subset if indeg[n] == 0]
    out: list[str] = []
    while ready:
        n = ready.pop(0)
        out.append(n)
        for t in adj[n]:
            indeg[t] -= 1
            if indeg[t] == 0:
                ready.append(t)
    out.extend(n for n in subset if n not in out)
    return out


def group_dependency_cycle(
    node_ids: list[str], edges: list[dict[str, Any]], groups: list[dict[str, Any]]
) -> Optional[list[str]]:
    """병렬 그룹을 한 점으로 수축한 **정방향** 그래프의 사이클(있으면 그 경로, 없으면 None).

    그룹은 바깥 선행자가 **전부** 끝나야 한꺼번에 시작한다. 그래서 DAG 여도 그룹 묶음이 사이클을 만들 수 있다
    — 그룹 {a, b} + a→c→b 면 그룹은 c 를, c 는 그룹(a)을 기다려 둘 다 영원히 준비 상태가 안 된다(러너의 교착).
    """
    loops = loop_edge_indices(node_ids, edges)
    ids = set(node_ids)
    rep = {n: n for n in node_ids}
    for g in groups or []:
        for m in g.get("nodes") or []:
            if m in ids:
                rep[m] = f"group:{g.get('id')}"
    adj: dict[str, set[str]] = {}
    for i, e in enumerate(edges):
        if i in loops:
            continue
        a, b = rep.get(e.get("from")), rep.get(e.get("to"))
        if a is None or b is None or a == b:
            continue
        adj.setdefault(a, set()).add(b)
    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {}
    stack_path: list[str] = []

    def _dfs(n: str) -> Optional[list[str]]:
        color[n] = GRAY
        stack_path.append(n)
        for t in sorted(adj.get(n, ())):
            c = color.get(t, WHITE)
            if c == GRAY:
                return stack_path[stack_path.index(t):] + [t]
            if c == WHITE:
                found = _dfs(t)
                if found:
                    return found
        stack_path.pop()
        color[n] = BLACK
        return None

    for n in sorted(set(rep.values())):
        if color.get(n, WHITE) == WHITE:
            found = _dfs(n)
            if found:
                return found
    return None


def direct_aggregation_edge_indices(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]],
) -> set[int]:
    """템플릿에서 자기를 **직접** 스폰한 리더로 돌아가는 집계 루프 엣지의 인덱스.

    직접 스폰 리더로 돌아가는 집계는 리더 실행(`_process_spawns`) 안에서 끝나므로 루프 가드가 필요 없다.
    반대로 공통 상류(`manager -> {lead_a, lead_b} -> worker`, `worker -> manager`)로 돌아가는 집계는
    상류 노드가 먼저 `done` 에 들어간 뒤 모든 팬아웃이 정착해야 돌므로, 상류 노드의 바깥 소비자가
    집계 전 출력을 먹지 않도록 루프 가드를 세워야 한다.
    """
    node_ids = [n["id"] for n in nodes if isinstance(n, dict) and n.get("id")]
    templates = {n["id"] for n in nodes if isinstance(n, dict) and n.get("id") and n.get("is_template")}
    loops = loop_edge_indices(node_ids, edges)
    spawners_of: dict[str, set[str]] = {}
    for i, e in enumerate(edges):
        if i not in loops and e.get("spawn") is not None:
            src, dst = e.get("from"), e.get("to")
            if src and dst:
                spawners_of.setdefault(dst, set()).add(src)
    direct: set[int] = set()
    for i in loops:
        e = edges[i]
        u, v = e.get("from"), e.get("to")
        if u in templates and v in spawners_of.get(u, ()):
            direct.add(i)
    return direct


def loop_guards(
    node_ids: list[str], edges: list[dict[str, Any]], *, skip_sources: Iterable[str] = (),
    skip_edges: Iterable[int] = (), target_only_sources: Iterable[str] = (),
) -> dict[str, set[str]]:
    """루프 본문 **밖**에서 본문 노드의 출력을 받는 노드 → 그 루프의 판정 노드들.

    그 노드는 루프가 끝나기 전에 준비 상태가 되어 **반려된 중간 판**을 먹을 수 있다(루프가 본문을 다시 돌려도
    본문 밖 노드는 다시 안 돈다). 러너가 이 판정 노드들을 암묵 선행자로 더해, 루프가 결론을 낸 뒤에 돌게 한다.
    `skip_sources` 는 이 규칙에서 뺄 루프의 출발점이다(스폰 집계 루프의 템플릿 — 리더 실행 안에서 이미 끝난다).
    `skip_edges` 는 뺄 루프 엣지의 인덱스다(감독자로 돌아오는 엣지, D137 — 감독자 루프는 감독자 실행 안에서 끝나고, 담당끼리
    서로를 기다리게 하면 교착한다).
    `target_only_sources` 는 본문 전체가 아니라 대상 노드 `v` 만 재호출하는 루프의 출발점이다(공통 상류 집계 루프의 템플릿).
    """
    loops = loop_edge_indices(node_ids, edges)
    ids = set(node_ids)
    skip = set(skip_sources)
    skip_idx = set(skip_edges)
    target_only = set(target_only_sources)
    guards: dict[str, set[str]] = {}
    for i in sorted(loops):
        e = edges[i]
        u, v = e.get("from"), e.get("to")
        if u in skip or i in skip_idx or u not in ids or v not in ids:
            continue
        body = loop_body(node_ids, edges, v, u)
        updated = {v} if u in target_only else body
        for j, fe in enumerate(edges):
            if j in loops:
                continue
            a, x = fe.get("from"), fe.get("to")
            if a in updated and x in ids and x not in body:
                guards.setdefault(x, set()).add(u)
    return guards


def group_safe_loop_guards(
    node_ids: list[str], edges: list[dict[str, Any]], groups: list[dict[str, Any]], *,
    skip_sources: Iterable[str] = (), skip_edges: Iterable[int] = (),
    target_only_sources: Iterable[str] = (),
) -> tuple[dict[str, set[str]], list[tuple[str, str]]]:
    """`loop_guards` 가운데 병렬 그룹과 만나 교착을 만드는 것을 뺀다 — (남긴 가드, 뺀 (소비자, 판정자) 목록).

    가드는 "소비자가 루프의 판정자를 기다린다" 는 암묵 엣지다(판정자 → 소비자). 그룹은 바깥 선행자가 **전부** 끝나야
    한꺼번에 시작하므로, 가드가 그룹 수축 그래프에 사이클을 닫으면 그룹과 판정자가 서로를 기다려 교착한다(2차 감사 V2-E-8
    — 그룹 {docs, researcher} + researcher→verifier + docs 의 가드 verifier: 그룹은 verifier 를, verifier 는 그룹의
    researcher 를 기다렸다). 그런 가드는 버린다 — 그 소비자는 판정 전의 중간 판을 읽을 수 있고, validator 가 경고한다.
    가드는 (소비자, 판정자) 정렬 순서로 하나씩 넣어 본다(결정적). 정방향 엣지만으로 이미 사이클이 있는 구조는
    `group_dependency_cycle` 이 따로 ERROR 로 잡는다.
    """
    guards = loop_guards(
        node_ids, edges, skip_sources=skip_sources, skip_edges=skip_edges,
        target_only_sources=target_only_sources,
    )
    loops = loop_edge_indices(node_ids, edges)
    ids = set(node_ids)
    rep = {n: n for n in node_ids}
    for g in groups or []:
        for m in g.get("nodes") or []:
            if m in ids:
                rep[m] = f"group:{g.get('id')}"
    adj: dict[str, list[str]] = {}
    for i, e in enumerate(edges):
        if i in loops:
            continue
        a, b = rep.get(e.get("from")), rep.get(e.get("to"))
        if a is None or b is None or a == b:
            continue
        adj.setdefault(a, []).append(b)
    kept: dict[str, set[str]] = {}
    dropped: list[tuple[str, str]] = []
    for consumer in sorted(guards):
        for checker in sorted(guards[consumer]):
            a, b = rep.get(checker), rep.get(consumer)
            if a is None or b is None:
                continue
            if a == b or _reaches(adj, b, a):
                dropped.append((consumer, checker))
                continue
            adj.setdefault(a, []).append(b)
            kept.setdefault(consumer, set()).add(checker)
    return kept, dropped
