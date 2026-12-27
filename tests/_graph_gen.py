"""그래프 코퍼스·무작위 그래프 생성 공용 도우미(D118 · D168)."""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from _paths import GRAPHS_DIR


def iter_tracked_graphs() -> list[tuple[Path, dict[str, Any]]]:
    """`tests/fixtures/graphs/*.json` 의 추적 팀 그래프를 (경로, graph dict) 쌍으로 돌려준다."""
    out: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(GRAPHS_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        graph = doc.get("graph") or doc.get("document", {}).get("graph")
        if graph:
            out.append((path, graph))
    return out


def make_parity_graph(
    name: str,
    ids: list[str],
    pairs: list[tuple[str, str]],
    marked: tuple[int, ...] = (),
    cond: tuple[int, ...] = (),
) -> dict[str, Any]:
    """`marked` 는 `max_iterations` 표지를 다는 엣지 번호(감사 R-8). `cond` 는 `condition` 을 다는 엣지 번호(V2-E-17)."""
    edges: list[dict[str, Any]] = [{"from": f, "to": t} for f, t in pairs]
    for i in marked:
        edges[i]["max_iterations"] = 2
    for i in cond:
        edges[i]["condition"] = "output.verdict != 'pass'"
    return {"name": name, "nodes": [{"id": i} for i in ids], "edges": edges}


def random_parity_graphs(
    count: int = 300,
    seed: int = 118,
    *,
    prefix: str = "random",
) -> list[dict[str, Any]]:
    """시드 고정 패리티형 무작위 그래프 — 끊긴·자기·중복 엣지와 루프 표지·조건이 섞인다."""
    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for k in range(count):
        n = rng.randint(1, 9)
        ids = [f"n{i}" for i in range(n)]
        rng.shuffle(ids)
        m = rng.randint(0, n * 3)
        pairs = [(rng.choice(ids), rng.choice(ids)) for _ in range(m)]
        marked = tuple(i for i in range(m) if k % 2 and rng.random() < 0.3)
        cond = tuple(i for i in range(m) if k % 3 and rng.random() < 0.3)
        out.append(make_parity_graph(f"{prefix}-{k}", ids, pairs, marked, cond))
    return out


def flow_graphs(count: int = 200, seed: int = 505) -> list[dict[str, Any]]:
    """C3 흐름형 무작위 — 정방향 사슬 + 층 건너뛰기 + 되돌림(표지) + 분기·스폰 어휘."""
    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for k in range(count):
        n = rng.randint(2, 12)
        ids = [f"n{i}" for i in range(n)]
        edges: list[dict[str, Any]] = []
        for i in range(1, n):
            edges.append({"from": ids[rng.randint(max(0, i - 3), i - 1)], "to": ids[i]})
            if i >= 2 and rng.random() < 0.35:
                edges.append({"from": ids[rng.randint(0, i - 2)], "to": ids[i]})
        for _ in range(rng.randint(0, 2)):
            a = rng.randint(1, n - 1)
            edges.append({"from": ids[a], "to": ids[rng.randint(0, a - 1)], "max_iterations": 2})
        for e in edges:
            r = rng.random()
            if "max_iterations" not in e and r < 0.12:
                e["condition"] = "output.verdict == 'pass'"
            elif "max_iterations" not in e and r < 0.18:
                e["spawn"] = True
        nodes = [{"id": i} for i in ids]
        rng.shuffle(nodes)
        out.append({"name": f"flow-{k}", "group": "C3", "graph": {"nodes": nodes, "edges": edges}})
    return out
