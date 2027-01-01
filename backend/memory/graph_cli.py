"""`nabla memory graph` · `nabla memory link` · `nabla memory unlink` — 기억 그래프(D716)의 CLI 짝. `nabla memory capture [on|off]` 는 run 끝 에피소드 자동 저장(D717)의
켜고 끄기이고 설정 › Memory 의 REST(`GET` · `PUT /api/settings/memory` 의 `capture`)를 부른다 — 설정은 사람의 일이라 MCP 짝이 없다.
`nabla memory curator [on|off] [--agent ID]` 는 에피소드 정제(D718)의 켜고 끄기 · 에이전트 고르기(같은 REST 의 `curator` · `curator_agent`)이고,
`nabla memory captures [--state S] [--retry ID]` 는 정제 대기열(`GET /api/memory/captures` · `POST /api/memory/captures/{id}/retry`)이다 — 역시 사람의 일이라 MCP 짝이 없다.
`nabla memory notes [FOLDER|off]` 는 노트 폴더(D773, 같은 REST 의 `notes_folder`)를 보이고 고르고 뺀다.

화면 · MCP 와 같은 REST(`GET /api/memory/graph` · `POST /api/memory/graph/links` · `DELETE /api/memory/graph/links/{link_id}`)를 로컬 토큰으로 부른다
(`backend/cli_api.Client`) — 경계 · 중복 판정을 CLI 에 다시 짓지 않는다. 토큰으로 부르므로 호출자는 이 설치의 주인(사람)이다. `--json` 은 REST 응답 그대로다.
종료 코드: 0 결과 · 1 서버가 거절함 · 2 사용법 · 서버에 닿지 않음. 이 모듈은 머리에서 표준 라이브러리만 읽는다(G11 - `cli_api` 는 실행할 때 읽는다).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Optional
from urllib.parse import quote, urlencode

RELATIONS = ("related", "supports", "contradicts", "supersedes", "derived_from", "part_of")
CATEGORIES = ("decision", "fact", "procedure")
SCOPES = ("personal", "task", "agent", "workspace", "org")


def _eprint(text: str) -> None:
    print(text, file=sys.stderr)


def _line(text: Any, width: int = 72) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= width else text[: width - 1] + "…"


def render_graph(doc: dict[str, Any]) -> str:
    nodes = doc.get("nodes") or []
    lines = [f"{len(nodes)} memories, {len(doc.get('links') or [])} links within {doc.get('depth')} step(s) of {doc.get('root')}"]
    for n in nodes:
        lines.append(f"  [{n.get('hop')}] {n.get('id')}  {n.get('scope')} · {n.get('status')}  {_line(n.get('body') if n.get('body') is not None else '(forgotten)')}")
    if doc.get("links"):
        lines.append("Links:")
        for e in doc["links"]:
            lines.append(f"  {e.get('id')}  {e.get('source')} -[{e.get('relation')}]-> {e.get('target')}  ({e.get('origin')})")
    if doc.get("truncated"):
        lines.append("More memories are linked than shown. Raise --limit or lower --depth.")
    return "\n".join(lines)


def render_link(doc: dict[str, Any]) -> str:
    if "links" in doc:
        made = doc.get("links") or []
        if not made:
            return "No similar memories to link."
        return "\n".join(f"linked {e.get('id')}: {e.get('source')} -[{e.get('relation')}]-> {e.get('target')}" for e in made)
    word = "linked" if doc.get("created") else "already linked"
    return f"{word} {doc.get('id')}: {doc.get('source')} -[{doc.get('relation')}]-> {doc.get('target')}"


def render_entries(doc: dict[str, Any], *, header: str) -> str:
    rows = doc.get("results") or []
    lines = [f"{len(rows)} memories ({header})"]
    for item in rows:
        cat = f" · {item['category']}" if item.get("category") else ""
        lines.append(f"  {item.get('id')}  {item.get('status')}{cat}  {_line(item.get('body'))}")
    return "\n".join(lines)


def render_curator(doc: dict[str, Any]) -> str:
    agent = doc.get("curator_agent")
    state = "on" if doc.get("curator") else "off"
    return f"Run episodes are curated by an agent: {state}" + (f" (agent: {agent})" if agent else " (no agent chosen)")


def render_captures(doc: dict[str, Any]) -> str:
    counts = doc.get("counts") or {}
    head = ", ".join(f"{counts[s]} {s}" for s in ("queued", "running", "done", "failed", "skipped", "refused") if counts.get(s))
    lines = [f"Curator: {doc.get('curator') or 'off'}" + (f" · {head}" if head else " · nothing queued")]
    for row in doc.get("captures") or []:
        why = f" ({row.get('reason')})" if row.get("reason") else ""
        lines.append(f"  {row.get('id')}  {row.get('state')}{why}  run {row.get('run_id')}  {row.get('written')} written · {row.get('linked')} linked")
    return "\n".join(lines)


def _notes(client: Any, folder: Optional[str]) -> dict[str, Any]:
    if folder is None:
        return client.get("/api/settings/memory")
    return client.put("/api/settings/memory", {"notes_folder": None if folder == "off" else os.path.abspath(os.path.expanduser(folder))})


def render_notes(doc: dict[str, Any]) -> str:
    state = doc.get("notes") or {}
    if not doc.get("notes_folder"):
        return "No notes folder"
    if state.get("state") == "missing":
        return f"Notes folder: {doc['notes_folder']} (not found)"
    return f"Notes folder: {doc['notes_folder']} ({state.get('count', 0)} notes{', still indexing' if state.get('state') == 'indexing' else ''})"


def _curator(client: Any, args: Any) -> dict[str, Any]:
    if args.state is None and args.agent is None:
        return client.get("/api/settings/memory")
    patch: dict[str, Any] = {}
    if args.agent is not None:
        patch["curator_agent"] = None if args.agent == "" else args.agent
    if args.state is not None:
        patch["curator"] = args.state == "on"
    return client.put("/api/settings/memory", patch)
def main(args: Any, client: Any = None) -> int:
    from backend import cli_api

    cmd = getattr(args, "memory_cmd", None)
    if cmd is None:
        _eprint("✗ give a command: search, add, graph, link, unlink, capture, curator, captures, notes, agent, share or task-context")
        return 2
    if cmd == "link" and bool(args.auto) == bool(args.target):
        _eprint("✗ give a target memory or --auto, not both")
        return 2
    if cmd == "agent":
        sub = getattr(args, "agent_cmd", None)
        if sub is None:
            _eprint("✗ give an agent memory command: search, add, edit or delete")
            return 2
        if sub == "edit" and not args.body and not args.status:
            _eprint("✗ give a new body or --status to edit an agent memory")
            return 2
        if sub == "edit" and args.body and args.status:
            _eprint("✗ give either a new body or --status, not both")
            return 2
    own = client is None
    client = client or cli_api.Client()
    try:
        if cmd == "search":
            params = {"limit": args.limit}
            if args.query:
                params["q"] = args.query
            if args.scope:
                params["scope"] = ",".join(args.scope)
            if args.task_id:
                params["task_id"] = args.task_id
            if args.tags:
                params["tags"] = ",".join(args.tags)
            if args.kind:
                params["kind"] = args.kind
            if args.category:
                params["category"] = ",".join(args.category)
            if args.status:
                params["status"] = args.status
            doc = client.get("/api/memory/search?" + urlencode(params))
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_entries(doc, header=doc.get("mode") or "search"))
        elif cmd == "add":
            body: dict[str, Any] = {"scope": args.scope, "body": args.body, "kind": args.kind}
            if args.task_id:
                body["task_id"] = args.task_id
            if args.category:
                body["category"] = args.category
            if args.replaces:
                body["replaces"] = args.replaces
            if args.tags:
                body["tags"] = list(args.tags)
            if args.importance is not None:
                body["importance"] = args.importance
            doc = client.post("/api/memory", body)
            replaced = f" replacing {doc['replaces']}" if doc.get("replaces") else ""
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"saved {doc.get('id')} ({doc.get('scope')}{replaced})")
        elif cmd == "graph":
            params: dict[str, Any] = {"id": args.id, "depth": args.depth, "direction": args.direction, "limit": args.limit}
            if args.relation:
                params["relation"] = ",".join(args.relation)
            if args.include_retired:
                params["include_retired"] = "true"
            doc = client.get("/api/memory/graph?" + urlencode(params))
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_graph(doc))
        elif cmd == "capture":
            doc = client.get("/api/settings/memory") if args.state is None else client.put("/api/settings/memory", {"capture": args.state == "on"})
            state = "on" if doc.get("capture") else "off"
            print(json.dumps({"capture": doc.get("capture") is True}) if args.json
                  else f"Run episodes are saved to memory automatically: {state}")
        elif cmd == "curator":
            doc = _curator(client, args)
            print(json.dumps({"curator": doc.get("curator") is True, "curator_agent": doc.get("curator_agent")}) if args.json
                  else render_curator(doc))
        elif cmd == "notes":
            doc = _notes(client, args.folder)
            print(json.dumps({"notes_folder": doc.get("notes_folder"), "notes": doc.get("notes")}, ensure_ascii=False) if args.json else render_notes(doc))
        elif cmd == "captures":
            if args.retry:
                doc = client.post(f"/api/memory/captures/{quote(str(args.retry), safe='')}/retry", {})
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"{doc.get('id')} is {doc.get('state')}")
            else:
                params: dict[str, Any] = {"limit": args.limit}
                if args.state:
                    params["state"] = args.state
                doc = client.get("/api/memory/captures?" + urlencode(params))
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_captures(doc))
        elif cmd == "link":
            body = {"source": args.source, "auto": True} if args.auto else {"source": args.source, "target": args.target, "relation": args.relation}
            doc = client.post("/api/memory/graph/links", body)
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_link(doc))
        elif cmd == "unlink":
            doc = client.delete(f"/api/memory/graph/links/{quote(str(args.link_id), safe='')}")
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"removed {doc.get('id')}")
        elif cmd == "agent":
            sub = args.agent_cmd
            ref = quote(str(args.agent_ref), safe="")
            if sub == "search":
                params = {"limit": args.limit}
                if args.query:
                    params["q"] = args.query
                if args.tags:
                    params["tags"] = ",".join(args.tags)
                if args.kind:
                    params["kind"] = args.kind
                if args.status:
                    params["status"] = args.status
                doc = client.get(f"/api/memory/agents/{ref}?" + urlencode(params))
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else render_entries(doc, header=args.agent_ref))
            elif sub == "add":
                body = {"body": args.body, "kind": args.kind}
                if args.category:
                    body["category"] = args.category
                if args.replaces:
                    body["replaces"] = args.replaces
                if args.tags:
                    body["tags"] = list(args.tags)
                if args.importance is not None:
                    body["importance"] = args.importance
                doc = client.post(f"/api/memory/agents/{ref}", body)
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"saved {doc.get('id')} ({args.agent_ref})")
            elif sub == "edit":
                mid = quote(str(args.memory_id), safe="")
                if args.status:
                    body = {"status": args.status}
                else:
                    body = {"body": args.body}
                    if args.expected_version is not None:
                        body["expected_version"] = args.expected_version
                    if args.tags:
                        body["tags"] = list(args.tags)
                    if args.importance is not None:
                        body["importance"] = args.importance
                doc = client.patch(f"/api/memory/agents/{ref}/{mid}", body)
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"updated {doc.get('id')} ({args.agent_ref})")
            else:
                mid = quote(str(args.memory_id), safe="")
                doc = client.delete(f"/api/memory/agents/{ref}/{mid}")
                print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else f"deleted {doc.get('id')} ({args.agent_ref})")
        elif cmd == "share":
            body = {"task_id": args.task_id}
            if args.tags:
                body["tags"] = list(args.tags)
            if args.importance is not None:
                body["importance"] = args.importance
            doc = client.post(f"/api/memory/{quote(str(args.memory_id), safe='')}/share", body)
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json
                  else f"shared {args.memory_id} -> {doc.get('id')} ({doc.get('root_task_id')})")
        elif cmd == "task-context":
            params = {"limit": args.limit}
            if args.query:
                params["q"] = args.query
            doc = client.get(f"/api/memory/tasks/{quote(str(args.task_id), safe='')}/context?" + urlencode(params))
            print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json
                  else render_entries(doc, header=str(doc.get("root_task_id") or args.task_id)))
        else:
            _eprint("✗ unknown memory command")
            return 2
        return 0
    except cli_api.ServerUnavailable as exc:
        _eprint(f"✗ {exc} — start Nabla first")
        return 2
    except cli_api.ApiError as exc:
        _eprint(f"✗ {exc.detail}")
        return 1
    finally:
        if own:
            client.close()


def add_parsers(sub: argparse._SubParsersAction, *, prog: Optional[str] = None) -> argparse.ArgumentParser:
    """하위 명령 묶음에 `memory` 를 달고 그 파서를 돌려준다. 처리기는 `main` 이고 이 함수는 HTTP 모듈을 읽지 않는다(G11)."""
    extra = {"prog": prog} if prog else {}
    top = sub.add_parser("memory", help="agent memory, task context, graph links, run episodes and curator (needs the server)",
                         description="Manage agent-scoped memory, task shared context, graph links (graph · link · unlink), automatic run episodes (capture) and their curation (curator · captures). Needs the server.", **extra)
    cmds = top.add_subparsers(dest="memory_cmd", metavar="{search,add,graph,link,unlink,capture,curator,captures,notes,agent,share,task-context}")
    m_search = cmds.add_parser("search", help="search or list saved memories")
    m_search.add_argument("query", nargs="?", default="", help="optional search text")
    m_search.add_argument("--scope", action="append", choices=SCOPES, help="filter by scope (repeat for more)")
    m_search.add_argument("--task-id", help="filter by task or context key")
    m_search.add_argument("--tags", action="append", help="filter by tag (repeat for more)")
    m_search.add_argument("--kind", choices=("semantic", "episodic"), help="memory kind")
    m_search.add_argument("--category", action="append", choices=CATEGORIES, help="knowledge category (repeat for more)")
    m_search.add_argument("--status", choices=("inferred", "confirmed", "retired"), help="memory status")
    m_search.add_argument("--limit", type=int, default=20, metavar="N", help="at most this many memories (default 20)")
    m_search.add_argument("--json", action="store_true", help="print the result as JSON")
    m_add = cmds.add_parser("add", help="save a memory, optionally superseding an older one")
    m_add.add_argument("body", help="memory text")
    m_add.add_argument("--scope", choices=SCOPES, default="personal", help="memory scope (default personal)")
    m_add.add_argument("--task-id", help="task or context key (required for scope task)")
    m_add.add_argument("--kind", choices=("semantic", "episodic"), default="semantic")
    m_add.add_argument("--category", choices=CATEGORIES, help="knowledge category: decision, fact or procedure")
    m_add.add_argument("--replaces", metavar="MEM_ID", help="older memory id (mem_…) that this memory supersedes")
    m_add.add_argument("--tags", action="append", help="tag to attach (repeat for more)")
    m_add.add_argument("--importance", type=float, help="importance from 0 to 1")
    m_add.add_argument("--json", action="store_true", help="print the result as JSON")
    graph = cmds.add_parser("graph", help="a memory, the memories linked to it and the links between them")
    graph.add_argument("id", help="a memory id (mem_…)")
    graph.add_argument("--depth", type=int, choices=(1, 2, 3), default=1, help="how many links away to look (default 1)")
    graph.add_argument("--relation", action="append", choices=RELATIONS, help="follow only this relation (repeat for more)")
    graph.add_argument("--direction", choices=("both", "out", "in"), default="both", help="follow links out of, into, or both ways (default both)")
    graph.add_argument("--limit", type=int, default=50, metavar="N", help="at most this many memories, 1 to 200 (default 50)")
    graph.add_argument("--include-retired", action="store_true", help="also show retired memories")
    graph.add_argument("--json", action="store_true", help="print the graph as JSON")
    link = cmds.add_parser("link", help="link two memories, or link one to similar memories with --auto")
    link.add_argument("source", help="the memory the link starts from (mem_…)")
    link.add_argument("target", nargs="?", help="the memory the link points to (mem_…)")
    link.add_argument("--relation", choices=RELATIONS, default="related", help="what the link means (default related)")
    link.add_argument("--auto", action="store_true", help="link the source to up to 3 similar memories kept in the same place")
    link.add_argument("--json", action="store_true", help="print the result as JSON")
    unlink = cmds.add_parser("unlink", help="remove a link")
    unlink.add_argument("link_id", help="a link id (lnk_…) from `nabla memory graph`")
    unlink.add_argument("--json", action="store_true", help="print the result as JSON")
    capture = cmds.add_parser("capture", help="show, or turn on or off, saving each finished run as a memory")
    capture.add_argument("state", nargs="?", choices=("on", "off"), help="turn saving on or off (leave out to show the setting)")
    capture.add_argument("--json", action="store_true", help="print the setting as JSON")
    curator = cmds.add_parser("curator", help="show, or turn on or off, curating run episodes with an agent you choose (off by default)")
    curator.add_argument("state", nargs="?", choices=("on", "off"), help="turn curation on or off (leave out to show the setting)")
    curator.add_argument("--agent", metavar="ID", help="the roster agent that curates episodes (\"\" clears it and turns curation off)")
    curator.add_argument("--json", action="store_true", help="print the setting as JSON")
    captures = cmds.add_parser("captures", help="the curation queue and its history, or retry one")
    captures.add_argument("--state", choices=("queued", "running", "done", "failed", "skipped", "refused"), help="show only this state")
    captures.add_argument("--limit", type=int, default=50, metavar="N", help="at most this many rows, 1 to 200 (default 50)")
    captures.add_argument("--retry", metavar="CAPTURE_ID", help="queue a failed, skipped or refused capture again (cap_…)")
    captures.add_argument("--json", action="store_true", help="print the result as JSON")

    notes = cmds.add_parser("notes", help="show, choose or clear the folder of your own notes that agents can search")
    notes.add_argument("folder", nargs="?", help="the folder your notes are in, or off to clear it (leave out to show it)")
    notes.add_argument("--json", action="store_true", help="print the setting as JSON")

    agent_p = cmds.add_parser("agent", help="search, add, edit or delete agent-scoped memories (personal:<id> · roster:<id>)")
    agent_cmds = agent_p.add_subparsers(dest="agent_cmd", metavar="{search,add,edit,delete}")
    a_search = agent_cmds.add_parser("search", help="list or search an agent's private memories")
    a_search.add_argument("agent_ref", help="canonical agent ref (personal:<id> or roster:<id>)")
    a_search.add_argument("query", nargs="?", default="", help="optional search text")
    a_search.add_argument("--tags", action="append", help="filter by tag (repeat for more)")
    a_search.add_argument("--kind", choices=("semantic", "episodic"), help="memory kind")
    a_search.add_argument("--status", choices=("inferred", "confirmed", "retired"), help="memory status")
    a_search.add_argument("--limit", type=int, default=20, metavar="N", help="at most this many memories (default 20)")
    a_search.add_argument("--json", action="store_true", help="print the result as JSON")
    a_add = agent_cmds.add_parser("add", help="create an agent-scoped memory")
    a_add.add_argument("agent_ref", help="canonical agent ref (personal:<id> or roster:<id>)")
    a_add.add_argument("body", help="memory text")
    a_add.add_argument("--kind", choices=("semantic", "episodic"), default="semantic")
    a_add.add_argument("--category", choices=CATEGORIES, help="knowledge category: decision, fact or procedure")
    a_add.add_argument("--replaces", metavar="MEM_ID", help="older memory id (mem_…) that this memory supersedes")
    a_add.add_argument("--tags", action="append", help="tag to attach (repeat for more)")
    a_add.add_argument("--importance", type=float, help="importance from 0 to 1")
    a_add.add_argument("--json", action="store_true", help="print the result as JSON")
    a_edit = agent_cmds.add_parser("edit", help="edit an agent-scoped memory body or status")
    a_edit.add_argument("agent_ref", help="canonical agent ref (personal:<id> or roster:<id>)")
    a_edit.add_argument("memory_id", help="memory id (mem_…)")
    a_edit.add_argument("body", nargs="?", help="replacement memory text")
    a_edit.add_argument("--expected-version", type=int, help="optimistic concurrency version")
    a_edit.add_argument("--status", choices=("inferred", "confirmed", "retired"), help="update status instead of body")
    a_edit.add_argument("--tags", action="append", help="replacement tags (repeat for more)")
    a_edit.add_argument("--importance", type=float, help="importance from 0 to 1")
    a_edit.add_argument("--json", action="store_true", help="print the result as JSON")
    a_del = agent_cmds.add_parser("delete", help="delete an agent-scoped memory")
    a_del.add_argument("agent_ref", help="canonical agent ref (personal:<id> or roster:<id>)")
    a_del.add_argument("memory_id", help="memory id (mem_…)")
    a_del.add_argument("--json", action="store_true", help="print the result as JSON")

    share_p = cmds.add_parser("share", help="explicitly share an agent memory into a task's shared context")
    share_p.add_argument("memory_id", help="source agent memory id (mem_…)")
    share_p.add_argument("task_id", help="target task id (task_…, normalized to root task)")
    share_p.add_argument("--tags", action="append", help="optional tags override (repeat for more)")
    share_p.add_argument("--importance", type=float, help="optional importance override (0 to 1)")
    share_p.add_argument("--json", action="store_true", help="print the result as JSON")

    tctx_p = cmds.add_parser("task-context", help="read shared task context entries for a root task")
    tctx_p.add_argument("task_id", help="task id (normalized to root task)")
    tctx_p.add_argument("query", nargs="?", default="", help="optional search text")
    tctx_p.add_argument("--limit", type=int, default=20, metavar="N", help="at most this many memories (default 20)")
    tctx_p.add_argument("--json", action="store_true", help="print the result as JSON")
    top.set_defaults(fn=main)
    return top
