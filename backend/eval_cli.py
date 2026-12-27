"""`nabla evals` — 평가를 터미널에서 보고, 그 문제로 에이전트를 시험하고, 결과를 읽는다(D806).

    nabla evals list [말]
    nabla evals run <평가 | 문제 파일> --agent A [--with codex] [--with effort=high] [--with plain] …     # 답하게 하고 채점해 견준다
    nabla evals results <평가>                                                                          # 그 평가로 치른 시험들
    nabla evals show [시험 | run]                                                                       # 시험 한 장
    nabla evals use [시험 | run] [--setup s3]                                                           # 시험에서 나은 설정을 에이전트에 옮긴다

`run` 은 `nabla swarm run` 처럼 Nabla 가 켜져 있으면 그 서버에 맡기고(그래야 앱의 지도에서 보고 멈춘다), 꺼져 있거나 `--here` 면 이 터미널에서 돈다. 진행 줄 · 종료 코드도 같다 —
0 끝남 · 1 도중에 멈춤 · 2 시작하지 못함. 재고 견주는 일은 `backend/evaluation` 이 하고 공개판에는 없다 — 그 판에서는 목록만 보인다.

머리에서는 표준 라이브러리만 읽는다 — `nabla` 가 파서를 지을 때 이 모듈을 부른다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _print(doc: Any) -> int:
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0


def add_parsers(sub: Any) -> None:
    top = sub.add_parser("evals", help="test an agent on your own tasks and compare it with other models and harnesses")
    cmds = top.add_subparsers(dest="evals_command", metavar="{list,run,results,show,use}", required=True)

    some = cmds.add_parser("list", help="saved evals")
    some.add_argument("query", nargs="?", default="", help="show only evals that contain this")
    some.add_argument("--json", action="store_true", help="print JSON")
    some.set_defaults(fn=_cmd_list)

    run = cmds.add_parser("run", help="give an eval's tasks to an agent and to others, grade the answers and compare them")
    run.add_argument("eval", help="eval id (see `nabla evals list`), or the path to a JSON file with tasks, which is saved first")
    run.add_argument("--agent", required=True, metavar="AGENT", help="the agent to test")
    run.add_argument("--with", dest="others", action="append", metavar="SETUP",
                     help="what to compare it with: an agent (codex), with other settings (codex,model=…,effort=high), the same agent with other settings (effort=high), "
                          "or plain, the same agent without its instructions, skills and tools. Repeat for more. Default: what Nabla suggests")
    run.add_argument("--stakes", choices=("critical", "balanced", "economy"), default="balanced", help="how much a mistake costs (default balanced)")
    run.add_argument("--field", action="append", metavar="FIELD", help="what the tasks are about, when Nabla should not read it from them")
    run.add_argument("--repeat", type=int, default=1, metavar="N", help="how often each task is asked (default 1)")
    run.add_argument("--permission", choices=("research", "edits", "full"), default="research", help="research: read only (default) · edits: may write files · full: may also run commands")
    run.add_argument("--dry-run", action="store_true", help="show what would be compared and how many answers that takes, and start nothing")
    run.add_argument("--here", action="store_true", help="run in this terminal even when Nabla is open")
    run.add_argument("--mock", action="store_true", help="use mock agents (no tokens spent)")
    run.add_argument("--json", action="store_true", help="print the full run record (JSON) to stdout")
    run.set_defaults(fn=_cmd_run)

    past = cmds.add_parser("results", help="the tests an eval was used in")
    past.add_argument("eval", help="eval id")
    past.add_argument("--json", action="store_true", help="print JSON")
    past.set_defaults(fn=_cmd_results)

    show = cmds.add_parser("show", help="one test: how each setup did, what to use and which answers were wrong")
    show.add_argument("test", nargs="?", help="test id or run id (default: the latest test)")
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(fn=_cmd_show)

    use = cmds.add_parser("use", help="set the agent to the setup a test suggested: change its model and effort, or make a new agent when the harness is another")
    use.add_argument("test", nargs="?", help="test id or run id (default: the latest test)")
    use.add_argument("--setup", metavar="KEY", help="another setup of that test, like s3 (see `nabla evals show --json`)")
    use.set_defaults(fn=_cmd_use)


def _here() -> bool:
    from backend import eval_runs_api, optional_modules

    if optional_modules.present("backend.evaluation"):
        return True
    _say(f"✗ {eval_runs_api.ABSENT}")
    return False


# ── 평가 ─────────────────────────────────────────────────────────────────
def _cmd_list(args: Any) -> int:
    from backend import eval_store

    rows = eval_store.library(q=args.query)["evals"]
    if args.json:
        return _print(rows)
    if not rows:
        _say("No evals yet" if not args.query else f"No eval contains '{args.query}'")
        return 1
    for row in rows:
        state = f" (not finished: {', '.join(row['reasons'])})" if row.get("draft") and row.get("reasons") else ""
        print(f"{row['id']}  {row['kind']}  {row['display_name']}{state}" + (f" — {row['description']}" if row["description"] else ""))
    return 0


def read_file(path: str) -> dict[str, Any]:
    """문제를 적은 파일 → 평가의 정의. 문제 말고는 적지 않아도 된다 — 이름은 파일의 이름이다."""
    doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(doc, list):
        doc = {"tasks": doc}
    if not isinstance(doc, dict):
        raise ValueError("the file must hold an eval or a list of tasks")
    stem = Path(path).stem
    plain = "".join(c if c.isascii() and c.isalnum() else "_" for c in stem.lower()).strip("_")[:64] or "tasks"
    return {"schema_version": 1, "id": plain, "display_name": stem[:120], "description": "", "kind": "tasks", "applies_to": "node_output", **doc, "version": 0}


def read_setup(text: str) -> dict[str, str]:
    """`plain` · `codex` · `codex,model=…,effort=…` · `effort=high` → 견줄 설정 하나."""
    if text.strip() == "plain":
        return {"kind": "plain"}
    out = {"kind": "other"}
    for n, part in enumerate(part.strip() for part in text.split(",")):
        name, has, value = part.partition("=")
        if not has and part and n == 0:
            out["agent"] = part
        elif name.strip() in ("model", "effort") and value.strip():
            out[name.strip()] = value.strip()
        else:
            raise ValueError(f"'{text}' is not a setup. Name an agent, and model= or effort= for other settings, like codex,effort=high")
    return out


def _asked(args: Any) -> Any:
    """플래그 → `service.Ask`. 파일이면 정말 시작할 때만 저장한다."""
    from backend import eval_store
    from backend.evaluation import service

    if args.eval.endswith(".json"):
        doc = (eval_store.preview if args.dry_run else eval_store.keep)(read_file(args.eval))
    elif (doc := eval_store.detail(args.eval)) is None:
        raise ValueError(f"There is no eval called '{args.eval}'. See `nabla evals list`")
    compare = ({"kind": "own"}, *(read_setup(text) for text in args.others)) if args.others else None
    return service.Ask(eval=doc, agent=args.agent, stakes=args.stakes, fields=tuple(args.field or ()), repeat=args.repeat, permission=args.permission, compare=compare)


# ── 시험 ─────────────────────────────────────────────────────────────────
def _cmd_run(args: Any) -> int:
    if not _here():
        return 2
    from backend import eval_store
    from backend.evaluation import service

    mock = bool(args.mock or os.environ.get("NABLA_MOCK"))
    try:
        ask = _asked(args)
        if args.dry_run:
            return _plan(service.plan(ask, check=not mock), args.json)
        record = service.prepare(ask, check=not mock)
    except (OSError, ValueError, eval_store.EvalError, service.Refused) as exc:
        _say(f"✗ {exc}")
        return 2
    _say(f"❖ {record['title']}: {len(record['cases'])} tasks, {len(record['setups'])} setups" + (f", each asked {record['repeat']} times" if record["repeat"] > 1 else "") + f" · test={record['id']}")
    for row in record["setups"]:
        _say(_setup(row))
    if not (mock or args.here):
        from backend import cli_api

        client = cli_api.Client()
        try:
            if cli_api.reachable(client):
                return _run_there(client, args, record)
        finally:
            client.close()
        _say("⚠ Nabla is not running, so this test runs in this terminal")
    return _run_here(args, record)


def _setup(row: dict[str, Any]) -> str:
    from backend.evaluation import compare

    left = f" — without {', '.join(row['left_out'])}" if row["left_out"] else ""
    return f"  {row['title']}: {compare.runs_on(row)}{left}"


def _plan(page: dict[str, Any], as_json: bool) -> int:
    if as_json:
        return _print(page)
    for text in (*page["problems"], *page["left"]):
        _say(f"✗ {text}")
    picked = [row for row in page["setups"] if row["picked"]]
    answers = len(page["tasks"]) * len(picked) * page["repeat"]
    checks = f" and {page['checked'] * len(picked) * page['repeat']} checks" if page["checked"] else ""
    print(f"{page['eval']['name']} · {page['agent']['name']}: {len(page['tasks'])} tasks, {answers} answers{checks}")
    print("\nTasks\n" + "\n".join(f"  {task['id']}  {' '.join(task['task'].split())[:100]} → {' '.join(task['expected'].split())[:80]}" for task in page["tasks"]))
    print("\nSetups (* is compared)")
    for row in page["setups"]:
        note = row["blocked"] or ("; ".join(row["why"]) if row["why"] else "")
        print(f"{'*' if row['picked'] else ' '}{_setup(row)}" + (f" ({note})" if note else ""))
    if page["judge"]:
        print(f"\nAnswers without one right wording are checked by {page['judge']['runs_on']}")
    return 1 if page["problems"] else 0


def _run_there(client: Any, args: Any, record: dict[str, Any]) -> int:
    from backend import cli, cli_api, swarm_cli
    from backend.evaluation import service

    try:
        got = client.post("/api/runs", service.body(record))
    except (cli_api.ApiError, cli_api.ServerUnavailable) as exc:
        service.dropped(record, getattr(exc, "body", None))
        _say(f"✗ {getattr(exc, 'detail', None) or exc}")
        return 2
    run_id = str(got["run_id"])
    for warning in got.get("warnings") or []:
        _say(f"⚠ {warning}")
    _say(f"run_id={run_id}")
    try:
        if not swarm_cli.follow(client, run_id, cli):
            return 130
        run = client.get(f"/api/runs/{run_id}")
    except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
        _say(f"✗ Lost contact with Nabla ({exc}) — the test may still be running: nabla evals show {record['id']}")
        return 1
    return cli._report(run, args.json)


def _run_here(args: Any, record: dict[str, Any]) -> int:
    import asyncio

    from backend import cli
    from backend.evaluation import service, store

    body = service.body(record)
    flags = argparse.Namespace(**{**vars(args), "permission": body["permission"], "network": body["network"], "workspace": None, "no_branch": True, "plan": False, "auto_approve": False})
    try:
        return asyncio.run(cli._execute(body["structure"], body["query"], flags))
    finally:
        if (kept := store.read(record["id"])) is not None and not kept["runs"]:
            service.dropped(record)


# ── 결과 ─────────────────────────────────────────────────────────────────
def _cmd_results(args: Any) -> int:
    if not _here():
        return 2
    from backend.evaluation import service, store

    rows = [service.brief(record) for record in store.listing(args.eval)]
    if args.json:
        return _print(rows)
    if not rows:
        _say(f"No test has used '{args.eval}' yet. Start one with `nabla evals run {args.eval} --agent …`")
        return 1
    for row in rows:
        found = " · ".join(f"{one['title']} {one['right']}/{one['graded']}" if one.get("graded") else one["title"] for one in row["setups"])
        best = f" → {row['pick']['title']}" if row["pick"] else "" if row["done"] else " (not finished)"
        print(f"{row['created_at'][:16].replace('T', ' ')}  {row['id']}  {row['agent']['name']}: {found}{best}")
    return 0


def _find(ident: Optional[str]) -> Optional[dict[str, Any]]:
    """시험 하나 — 시험의 id 나 그 run 의 id. 안 적었으면 가장 최근 것이다."""
    from backend.evaluation import store

    if ident and (found := store.read(ident)) is not None and found["runs"]:
        return found
    return next((doc for doc in store.listing() if ident is None or ident in doc["runs"]), None)


def _cmd_show(args: Any) -> int:
    if not _here():
        return 2
    from backend import swarm, turn_trace
    from backend.evaluation import service

    record = _find(args.test)
    if record is None:
        _say(f"There is no test '{args.test}'" if args.test else "No test has run yet. Start one with `nabla evals run`")
        return 1
    doc = None
    if record["result"] is None:
        folder = turn_trace.run_folder(record["runs"][-1])
        docs = swarm.read_records(folder) if folder is not None else []
        doc = docs[-1] if docs else None
        _say("This test has not finished. This is how far it got")
    if args.json:
        return _print(service.view(record, doc))
    print(service.report(record, doc))
    _hint(record)
    return 0


def _hint(record: dict[str, Any]) -> None:
    from backend.evaluation import apply

    if (way := apply.offer(record)) is not None:
        _say(f"To {'change ' + record['agent']['name'] + ' to it' if way['how'] == apply.CHANGE else 'make a new agent with it'}: nabla evals use {record['id']}")


def _cmd_use(args: Any) -> int:
    """옮기는 것은 켜져 있는 Nabla 다 — 사람 확인의 문이 하나이고, 앱이 바뀐 에이전트를 바로 안다."""
    if not _here():
        return 2
    from backend import cli_api
    from backend.evaluation import apply, compare

    record = _find(args.test)
    if record is None:
        _say(f"There is no test '{args.test}'" if args.test else "No test has run yet. Start one with `nabla evals run`")
        return 1
    client = cli_api.Client()
    try:
        used = client.post(f"/api/eval-runs/{record['id']}/use", {"setup": args.setup})["used"]
    except cli_api.ServerUnavailable:
        _say("✗ Nabla is not running. Open it and run this again")
        return 1
    except cli_api.ApiError as exc:
        _say(f"✗ {exc.detail}")
        return 1
    finally:
        client.close()
    runs = compare.runs_on(next(row for row in record["setups"] if row["key"] == used["setup"]))
    print(f"Changed {used['name']}: {runs}" if used["how"] == apply.CHANGE else f"Made {used['name']}: {runs}")
    if used["left_out"]:
        _say(f"⚠ Not brought along: {', '.join(used['left_out'])}")
    return 0
