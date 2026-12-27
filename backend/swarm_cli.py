"""`nabla swarm` — 스웜(D765)을 터미널에서 시작하고 · 보고 · 다룬다.

    nabla swarm run "큰 일" [--agents claude,codex] [--coordinator claude] [--items 파일] [--workspace DIR] …
    nabla swarm workers [--task "일"]    # 누가 낄 수 있고 계정에 얼마나 남았는가, 그 일이면 무엇으로 도는가
    nabla swarm status [run]            # 지도 — 계정마다의 폭과 조각마다의 상태
    nabla swarm show <조각> [--run]     # 조각 하나의 과제와 결과 전문
    nabla swarm add|scale|cancel|retry|pause|resume|finish     # 도는 스웜의 조작
    nabla swarm account <계정> <수|default>     # 계정 하나가 한꺼번에 돌리는 수의 천장(D850)

저장한 스웜 팀은 `nabla run <team>` 이 돌린다. `run` 은 Nabla 가 켜져 있으면 그 서버에 맡긴다 — 그래야 앱의 지도와 이 명령들이 같은 스웜을 조작한다. 꺼져 있거나 `--here` 면 이
터미널에서 직접 돌린다. 진행 줄 · 답 · 종료 코드는 `nabla run` 과 같다. 다른 명령의 종료 코드: 0 결과 · 1 거절 · 2 사용법 · 서버에 닿지 않음. 스웜을 돌리는 엔진이 없는 판(D807)에서는 그렇다고 말하고 거절한다.

머리에서는 표준 라이브러리만 읽는다 — `nabla` 가 파서를 지을 때 이 모듈을 부른다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union
from urllib.parse import quote

POLL = 0.7                              # 서버의 이벤트를 다시 묻는 간격(초)
CONTROLS = {"pause": "hand out no new pieces for now (running ones finish)", "resume": "hand out pieces again",
            "finish": "wrap up now: drop the open pieces and merge what is done"}


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def add_parsers(sub: Any, run_flags: Callable[[argparse.ArgumentParser], None]) -> None:
    top = sub.add_parser("swarm", help="split one big task across many agents at once")
    cmds = top.add_subparsers(dest="swarm_command", metavar="{run,workers,account,status,show,add,scale,cancel,retry,pause,resume,finish}", required=True)

    run = cmds.add_parser("run", help="start a swarm on a task")
    run.add_argument("query", metavar="task", help="the whole job — the orchestrator splits it into pieces")
    run.add_argument("--agents", metavar="A,B", help="agents to use (default: every agent that can work right now — see `nabla swarm workers`)")
    run.add_argument("--coordinator", metavar="AGENT", help="agent that splits the task and merges the results")
    run.add_argument("--done", metavar="POINT", action="append", help="what must be true at the end: another model checks it and missing parts are handed out again (repeat for more points)")
    run.add_argument("--with", dest="chosen", metavar="SETUP", type=_choice, action="append",
                     help="model or effort of one agent in this swarm, like claude,model=Haiku 5.5,effort=low; add only=pieces or only=lead for a part of its work (repeat for more agents)")
    run.add_argument("--experts", metavar="FILE", help="specialists for this run only: a JSON list of {name, does, instructions, skills, agent, model, effort}")
    run.add_argument("--tools", metavar="A,B", help="saved tools made of code that every agent of the swarm may call (see `nabla tools list`)")
    run.add_argument("--items", metavar="FILE", help="your own list of pieces: one per line, or a JSON list (- reads stdin). Nothing is planned then")
    run.add_argument("--collect", action="store_true", help="join the results as they are instead of asking the orchestrator for one answer")
    run.add_argument("--check", action="store_true", help="have another agent check every piece")
    run.add_argument("--max-workers", type=int, metavar="N", help="never run more than N agents at once (default: as many as this computer and your accounts have room for)")
    run.add_argument("--max-items", type=int, metavar="N", help="most pieces the task may be split into (default: it follows how many agents can work at once)")
    run.add_argument("--rounds", type=int, metavar="N", help="how often the orchestrator may hand out work: once at the start, then after reading the results (default 2, with --done 3)")
    run.add_argument("--attempts", type=int, metavar="N", help="tries for each piece (default 2)")
    run.add_argument("--depth", type=int, metavar="N", help="how many times the agents may split a piece again into smaller ones (default 3, 0 = never)")
    run.add_argument("--models", choices=("fit", "own"), help="fit: models and effort that suit the task (default) · own: each agent's own")
    run.add_argument("--here", action="store_true", help="run in this terminal even when Nabla is open")
    run_flags(run)
    run.set_defaults(fn=_cmd_run)

    who = cmds.add_parser("workers", help="agents that can join, and how much of each plan is left")
    who.add_argument("--task", metavar="TASK", help="also show who would split this task and which models would work on it")
    who.add_argument("--json", action="store_true", help="print JSON")
    who.set_defaults(fn=_cmd_workers)

    account = cmds.add_parser("account", help="change how many agents one account runs at once, in every swarm")
    account.add_argument("account", help="an agent that uses the account, or the name of the account (see `nabla swarm workers`)")
    account.add_argument("at_once", type=_count("default"), metavar="N", help="most agents at once, or `default`")
    account.set_defaults(fn=_cmd_account)

    status = cmds.add_parser("status", help="how far a swarm is")
    status.add_argument("run", nargs="?", metavar="run_id", help="run to look at (default: the latest swarm)")
    status.add_argument("--json", action="store_true", help="print JSON")
    status.set_defaults(fn=_cmd_status)

    show = cmds.add_parser("show", help="one piece: its task, its parts and its result")
    show.add_argument("piece", help="piece id (see `nabla swarm status`)")
    show.add_argument("--run", metavar="ID", help="run to look at (default: the latest swarm)")
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(fn=_cmd_show)

    def control(name: str, text: str) -> argparse.ArgumentParser:
        p = cmds.add_parser(name, help=text)
        p.add_argument("--run", metavar="ID", help="run to change (default: the one swarm that is working)")
        p.add_argument("--node", metavar="NODE", help="which swarm, when the run has several")
        p.set_defaults(fn=_cmd_control)
        return p

    control("add", "give a working swarm more pieces").add_argument("items", nargs="+", metavar="piece", help="what each new piece should do")
    control("scale", "limit how many agents work at once").add_argument("max_workers", type=_count("auto"), metavar="N",
                                                                        help="most agents at once, or `auto` for as many as there is room for")
    control("cancel", "drop one piece and its parts").add_argument("item", metavar="piece")
    control("retry", "try pieces that have no result again").add_argument("item", nargs="?", metavar="piece", help="default: all of them")
    for name, text in (("leave-out", "give one account no more pieces of this swarm (running ones finish)"), ("use", "give an account that you left out pieces again")):
        control(name, text).add_argument("account", help="an agent that uses the account, or the name of the account (see `nabla swarm status`)")
    for name, text in CONTROLS.items():
        control(name, text)


def _count(word: str) -> Callable[[str], Union[int, str]]:
    """수 하나, 또는 `word`."""
    def read(text: str) -> Union[int, str]:
        if text.strip().lower() == word:
            return word
        try:
            return int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"'{text}' is neither a number nor '{word}'") from None
    return read


def _choice(text: str) -> dict[str, str]:
    """`claude,model=Haiku 5.5,effort=low[,only=pieces]` → `RunRequest.swarm.chosen` 의 한 줄."""
    agent, *parts = (part.strip() for part in text.split(","))
    named = [(name.strip(), value.strip()) for name, _, value in (part.partition("=") for part in parts)]
    if not agent or "=" in agent or not named or any(name not in ("model", "effort", "only") or not value for name, value in named):
        raise argparse.ArgumentTypeError(f"'{text}' does not say which model or effort an agent uses. Write it like claude,model=Haiku 5.5,effort=low")
    return {"agent": agent, **dict(named)}


# ── 시작 ─────────────────────────────────────────────────────────────────
def read_items(source: str) -> list[Any]:
    """`--items` 의 파일 → 조각들. JSON 목록이면 그대로, 아니면 빈 줄을 뺀 줄마다 하나(글머리표는 뗀다)."""
    text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8-sig")
    if text.lstrip().startswith("["):
        got = json.loads(text)
        if not isinstance(got, list) or not all(isinstance(i, (str, dict)) for i in got):
            raise ValueError("the JSON must be a list of texts or objects")
        return got
    lines = [line.strip() for line in text.splitlines()]
    return [line[2:].strip() if line[:2] in ("- ", "* ") else line for line in lines if line and not line.startswith("#")]


def read_experts(source: str) -> list[dict[str, Any]]:
    """`--experts` 의 파일 → 이번 실행에만 서는 전문 일꾼들. 칸은 서버의 요청과 같은 모델이 잰다."""
    from pydantic import ValidationError

    from backend.swarm_api import SwarmExpert

    got = json.loads(Path(source).read_text(encoding="utf-8-sig"))
    if not isinstance(got, list):
        raise ValueError("the JSON must be a list of specialists")
    out = []
    for n, one in enumerate(got, 1):
        try:
            out.append(SwarmExpert.model_validate(one).model_dump(exclude_defaults=True))
        except ValidationError as exc:
            first = exc.errors()[0]
            raise ValueError(" · ".join([f"specialist {n}", *map(str, first["loc"]), first["msg"]])) from None
    return out


def spec_of(args: Any) -> dict[str, Any]:
    """플래그 → `RunRequest.swarm` 의 본문. 적지 않은 것은 싣지 않는다."""
    spec: dict[str, Any] = {"agents": [a.strip() for a in (args.agents or "").split(",") if a.strip()], "coordinator": args.coordinator,
                            "items": read_items(args.items) if args.items else None, "merge": "collect" if args.collect else None,
                            "check": "peer" if args.check else None, "max_workers": args.max_workers, "max_items": args.max_items,
                            "rounds": args.rounds, "attempts": args.attempts, "depth": args.depth, "models": args.models, "chosen": args.chosen,
                            "tools": [t.strip() for t in (args.tools or "").split(",") if t.strip()],
                            "done": [point.strip() for point in args.done or () if point.strip()], "experts": read_experts(args.experts) if args.experts else None}
    return {k: v for k, v in spec.items() if v is not None and v != []}


def _cmd_run(args: Any) -> int:
    try:
        spec = spec_of(args)
    except (OSError, ValueError) as exc:
        _say(f"✗ Cannot read the file: {exc}")
        return 2
    if args.items and not spec.get("items"):
        _say(f"✗ There are no pieces in {args.items}")
        return 2
    mock = bool(args.mock or os.environ.get("NABLA_MOCK"))
    if not (mock or args.here or args.auto_approve):
        from backend import cli_api

        client = cli_api.Client()
        try:
            if cli_api.reachable(client):
                return _run_there(client, args, spec)
        finally:
            client.close()
        _say("⚠ Nabla is not running, so this swarm runs in this terminal — it cannot be steered while it works")
    return _run_here(args, spec, mock)


def _joined(picked: dict[str, Any]) -> str:
    parts = [f"swarm of {', '.join(picked['agents'])}"]
    if picked.get("coordinator"):
        parts.append(f"{picked['coordinator']} splits and merges")
    only = [*(picked.get("specialists") or []), *(e["name"] for e in picked.get("experts") or [])]
    if only:
        parts.append(f"only for pieces that name them: {', '.join(only)}")
    return "❖ " + " · ".join(parts)


def _picks(picked: dict[str, Any]) -> list[str]:
    """자리마다 정해진 모델 · 강도 한 줄씩, 이 일에 쓸 전문 도구, 이 PC 에 없어 권하는 도구. 실력이 모자란 것은 그렇다고 적는다 — 쉬운 조각만 맡는다."""
    models, programs = picked.get("models"), picked.get("programs")
    tools = [f"  {e['name']} runs on {e['agent']}" + (f" with {e['model']}" + (f" · {e['effort']}" if e.get("effort") else "") if e.get("model") else "")
             for e in picked.get("experts") or []]
    tools += [f"  tools: {', '.join(named)}"] if (named := [*(picked.get("tools") or []), *(programs or [])]) else []
    tools += [f"  would help, but is not on this computer: {tool['name']} — {tool['get']}" for tool in picked.get("missing") or []]
    if not models:
        return tools

    def line(row: dict[str, Any], does: str) -> str:
        with_what = row["model"] + (f" · {row['effort']}" if row.get("effort") else "")
        return f"  {row['agent']} {does} with {with_what}" + ("" if row["good_enough"] else " — easier pieces only" if does == "works" else " — below what this needs")

    lead = models.get("coordinator")
    return [*([line(lead, "leads")] if lead else []), *(line(row, "works") for row in models["workers"]), *tools]


def _run_here(args: Any, spec: dict[str, Any], mock: bool) -> int:
    import asyncio

    from backend import cli, optional_modules, swarm

    if not optional_modules.present("backend.swarm_launch"):
        _say(f"✗ {swarm.ABSENT}")
        return 2
    from backend import swarm_launch

    settings = {k: v for k, v in spec.items() if k not in ("agents", "coordinator", "models", "chosen", "experts")}
    try:
        struct, picked = swarm_launch.build(spec.get("agents"), coordinator=spec.get("coordinator"), settings=settings, check=not mock,
                                            task=args.query, models=spec.get("models") or swarm_launch.FIT, chosen=spec.get("chosen"), experts=spec.get("experts"),
                                            permission=args.permission)
    except swarm_launch.Refused as exc:
        _say(f"✗ {exc}")
        return 2
    for warning in picked["warnings"]:
        _say(f"⚠ {warning}")
    for text in (_joined(picked), *_picks(picked)):
        _say(text)
    return asyncio.run(cli._execute(struct, args.query, args))


def _run_there(client: Any, args: Any, spec: dict[str, Any]) -> int:
    """Nabla 서버에 맡기고 이벤트를 따라가며 같은 줄을 찍는다. Ctrl+C 한 번은 중지, 두 번은 이 화면만 나간다(run 은 서버가 멈춘다)."""
    from backend import cli, cli_api

    body = {"query": args.query, "swarm": spec, "plan": bool(args.plan), "permission": args.permission, "network": args.network,
            "workspace": str(Path(args.workspace).expanduser().resolve()) if args.workspace else None}
    try:
        got = client.post("/api/runs", body)
    except cli_api.ApiError as exc:
        _say(f"✗ {exc.detail}")
        return 2
    except cli_api.ServerUnavailable as exc:
        _say(f"✗ {exc}")
        return 2
    run_id = str(got["run_id"])
    for warning in got.get("warnings") or []:
        _say(f"⚠ {warning}")
    for text in (f"{_joined(got['swarm'])} · run_id={run_id}", *_picks(got["swarm"])):
        _say(text)
    try:
        if not follow(client, run_id, cli):
            return 130
        run = client.get(f"/api/runs/{run_id}")
    except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
        _say(f"✗ Lost contact with Nabla ({exc}) — the swarm may still be working: nabla swarm status {run_id}")
        return 1
    return cli._report(run, args.json)


def follow(client: Any, run_id: str, cli: Any) -> bool:
    """끝날 때까지 이벤트를 찍는다. 두 번째 Ctrl+C 로 나갔으면 False 다. 잠깐 끊긴 서버는 다시 묻는다."""
    from backend import cli_api

    since, asked, missed = 0, False, 0
    while True:
        try:
            try:
                page = client.get(f"/api/runs/{run_id}/events?since={since}")
                missed = 0
            except (cli_api.ServerUnavailable, cli_api.ApiError):
                missed += 1
                if missed > 20:
                    raise
                time.sleep(POLL)
                continue
            for ev in page.get("events") or []:
                kind = str(ev.get("event") or "")
                if kind == "node_output":
                    cli._print_progress(str(ev.get("node") or ""), ev)
                else:
                    cli._print_event(kind, ev)
            since = page.get("next", since)
            if page.get("done") and not page.get("has_more"):
                return True
            if not page.get("has_more"):
                time.sleep(POLL)
        except KeyboardInterrupt:
            if asked:
                return False
            asked = True
            _say("⏹ Stop requested — halting the workers (press again = leave)")
            cli_api.stop_run(client, run_id)


# ── 보기 ─────────────────────────────────────────────────────────────────
def _cmd_workers(args: Any) -> int:
    from backend import optional_modules, swarm

    if not optional_modules.present("backend.swarm_launch"):
        _say(f"✗ {swarm.ABSENT}")
        return 1
    from backend import swarm_launch

    check = not os.environ.get("NABLA_MOCK")
    seen = swarm_launch.survey(check=check)
    got = swarm_launch.public(seen)
    try:
        picked = swarm_launch.build(check=check, task=args.task or "", seen=seen)[1]
        got["coordinator"] = picked["coordinator"]
        if args.task:
            got["suggested"] = picked
    except swarm_launch.Refused as exc:
        if args.task:
            _say(f"✗ {exc}")
            return 1
    if args.json:
        print(json.dumps(got, ensure_ascii=False, indent=2))
        return 0
    if not got["workers"]:
        _say("No agents yet — add one in Agents first")
        return 1
    for row in got["workers"]:
        left = "pay-per-use" if row["metered"] else "usage unknown" if row["remaining"] is None else f"{row['remaining']:.0f}% left"
        role = " · orchestrator" if row["id"] == got["coordinator"] else " · specialist" if row["specialist"] else ""
        why = f" — {row['why'] or row['held']}" if row["why"] or row["held"] else ""
        most = f" · up to {row['at_once']} at once" if row.get("at_once_chosen") else ""
        print(f"{'*' if row['default'] else ' '} {row['id']}  {row['model'] or 'model unknown'} · {row['account_label']} · {left}{most}{role}{why}")
    print("\n* joins on its own. Name any other with --agents.")
    if args.task:
        print("\n".join(["", _joined(got["suggested"]), *_picks(got["suggested"])]))
    return 0


def _latest() -> Optional[str]:
    """스웜이 있던 가장 최근 run 의 id."""
    from backend import storage

    found: list[tuple[float, str]] = []
    for folder in storage.runs_dir().glob("*/run_*/swarm"):
        try:
            found.append((folder.stat().st_mtime, folder.parent.name.removeprefix("run_")))
        except OSError:
            continue
    return max(found)[1] if found else None


def _records(run_id: Optional[str]) -> Optional[tuple[str, Path, list[dict[str, Any]]]]:
    from backend import swarm, swarm_view, turn_trace
    from backend.run_manager import _run_is_done

    run_id = run_id or _latest()
    folder = turn_trace.run_folder(run_id) if run_id else None
    docs = swarm.read_records(folder) if folder is not None else []
    if not docs:
        _say(f"There is no swarm in run {run_id}" if run_id else "No swarm has run yet — start one with `nabla swarm run`")
        return None
    if _run_is_done(str(run_id), folder, {}):
        docs = [swarm_view.settled(d) for d in docs]
    return str(run_id), folder, docs


def _cmd_status(args: Any) -> int:
    from backend import swarm_view

    got = _records(args.run)
    if got is None:
        return 1
    run_id, _, docs = got
    if args.json:
        print(json.dumps({"run_id": run_id, "swarms": [swarm_view.public(d) for d in docs]}, ensure_ascii=False, indent=2))
        return 0
    print(f"run {run_id}")
    for doc in docs:
        print("\n".join(swarm_view.lines(doc)))
    return 0


def _cmd_show(args: Any) -> int:
    from backend import swarm_view

    got = _records(args.run)
    if got is None:
        return 1
    run_id, folder, docs = got
    doc, piece = next(((d, p) for d in reversed(docs) for p in [swarm_view.piece(folder, d, args.piece)] if p is not None), (None, None))
    if piece is None:
        _say(f"There is no piece called '{args.piece}' in run {run_id}")
        return 1
    if args.json:
        print(json.dumps({"run_id": run_id, "node": doc["node"], "iteration": doc.get("iteration"), "piece": piece}, ensure_ascii=False, indent=2))
        return 0
    print(f"{piece['title']} · {piece['state']}" + (f" — {piece['reason']}" if piece.get("reason") else ""))
    if piece["part_of"]:
        print(f"Part of {piece['part_of']['id']}  {piece['part_of']['title']}")
    print(f"\nTask\n{piece['task']}")
    if piece["parts"]:
        joined = ", joined in this order" if piece["state"] == swarm_view.DONE and not piece["done_by"] else ""
        print("\n".join([f"\nSplit into {len(piece['parts'])} parts{joined}", *(f"{swarm_view.MARKS.get(p['state'], '?')} {p['id']}  {p['title']}" for p in piece["parts"])]))
    if piece["files"]:
        print("\nFiles\n" + "\n".join(piece["files"]))
    print(f"\nResult\n{piece['result'] or 'none yet'}" + ("\n… (cut)" if piece["truncated"] else ""))
    return 0


# ── 조작 ─────────────────────────────────────────────────────────────────
def _working(client: Any) -> str:
    """조작할 run — 안 적었으면 지금 도는 스웜이 있는 하나뿐인 run."""
    runs = [r["run_id"] for r in client.get("/api/runs/active").get("runs") or [] if r.get("swarms")]
    if len(runs) == 1:
        return str(runs[0])
    raise ValueError("No swarm is working in Nabla right now" if not runs else f"Several swarms are working — choose one with --run: {', '.join(runs)}")


def _lane_of(client: Any, run_id: str, name: str) -> str:
    """사람이 부르는 계정(또는 그 계정을 쓰는 에이전트)의 이름 → 그 스웜의 계정 차선."""
    docs, word = client.get(f"/api/runs/{quote(run_id, safe='')}/swarm").get("swarms") or [], name.strip().lower()
    lanes = {str(n).lower(): lane["id"] for doc in docs for lane in doc.get("lanes") or [] for n in (lane["id"], lane.get("label"))}
    agents = {str(n).lower(): seat["lane"] for doc in docs for seat in doc.get("seats") or [] for n in (seat.get("agent"), seat.get("agent_name"), seat["id"])}
    if word not in {**agents, **lanes}:
        raise ValueError(f"No agent of this swarm uses an account called '{name}' (see `nabla swarm status`)")
    return {**agents, **lanes}[word]


def _cmd_control(args: Any, client: Any = None) -> int:
    from backend import cli_api

    client = client or cli_api.Client()
    body = {"action": args.swarm_command.replace("-", "_"), **{k: getattr(args, k, None) for k in ("node", "items", "max_workers", "item")}}
    try:
        run_id = args.run or _working(client)
        if getattr(args, "account", None):
            body["account"] = _lane_of(client, str(run_id), args.account)
        got = client.post(f"/api/runs/{quote(str(run_id), safe='')}/swarm", {k: v for k, v in body.items() if v is not None})
    except cli_api.ServerUnavailable as exc:
        _say(f"✗ {exc}")
        return 2
    except (cli_api.ApiError, ValueError) as exc:
        _say(f"✗ {getattr(exc, 'detail', None) or exc}")
        return 1
    finally:
        client.close()
    done = got["counts"]
    said = {"add": "added", "cancel": "cancelled", "retry": "retried", "finish": "cancelled"}.get(args.swarm_command)
    ids = ", ".join(got.get(said) or []) if said else ""
    if getattr(args, "account", None):
        said, ids = {"leave-out": "left out", "use": "using"}[args.swarm_command], args.account
    state = "paused" if got["paused"] else f"up to {got['max_workers']} at once" if got["max_workers"] else "as many at once as there is room for"
    print(" · ".join([*([f"{said} {ids}"] if ids else []), state, f"{done['done']}/{done['total']} pieces done"]))
    return 0


def _cmd_account(args: Any, client: Any = None) -> int:
    """켜져 있는 Nabla 에만 부탁한다 — 도는 스웜에 바로 걸리고, 사람만 바꾸게 하는 문이 거기 있다."""
    from backend import cli_api

    client = client or cli_api.Client()
    try:
        rows = client.get("/api/swarm/workers")["workers"]
        name = args.account.strip().lower()
        row = next((r for key in ("account", "id", "account_label") for r in rows if str(r[key]).lower() == name), None)
        if row is None:
            raise ValueError(f"No agent uses an account called '{args.account}' (see `nabla swarm workers`)")
        got = client.put(f"/api/swarm/accounts/{quote(row['account'], safe='')}", {"at_once": None if args.at_once == "default" else args.at_once})
    except cli_api.ServerUnavailable as exc:
        _say(f"✗ {exc}")
        return 2
    except (cli_api.ApiError, ValueError) as exc:
        _say(f"✗ {getattr(exc, 'detail', None) or exc}")
        return 1
    finally:
        client.close()
    print(f"{got['label']} · up to {got['at_once']} at once" + ("" if got["chosen"] else " (default)"))
    return 0
