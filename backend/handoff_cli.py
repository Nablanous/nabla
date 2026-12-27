"""`nabla handoffs` — 구조화 인수인계 · 원클릭 재개 패키지 · 단계별 체크포인트 · 침묵 감지 CLI(Persistent Agent v2 Phase 4).

REST(`/api/handoffs*` 및 `--connection` 지정 시 `/api/connections/{conn_id}/handoffs`) · MCP(`get_handoff_pack` · `submit_handoff` ·
`respond_handoff`)와 동등한 계약을 로컬 API 토큰으로 제공한다. 같은 주인의 신뢰 정책(D741)이 바로 적용한 인계는 `submit` 이 `Applied` 로 알린다. 모듈 최상위는 표준 라이브러리만 import 해 `nabla` 시작 비용을 지키며(G11),
실행 시에만 `backend.cli_api` 를 읽는다.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any, Optional
from urllib.parse import quote, urlencode


def _eprint(text: str) -> None:
    print(text, file=sys.stderr)


def _parse_agent_ref(raw: str, *, flag: str) -> dict[str, str]:
    kind, sep, ident = raw.partition(":")
    if not sep or kind not in ("personal_agent", "agent") or not ident.strip():
        raise ValueError(f"{flag} must be personal_agent:<id> or agent:<id>")
    return {"kind": kind, "id": ident.strip()}


_ACTOR_KINDS = ("human", "agent", "personal_agent", "connection", "system")


def _parse_actor(raw: str, *, flag: str) -> dict[str, str]:
    parts = raw.split(":", 2)
    if len(parts) < 2 or parts[0] not in _ACTOR_KINDS or not parts[1].strip():
        raise ValueError(f"{flag} must be <kind>:<id>[:<name>] where kind is one of {', '.join(_ACTOR_KINDS)}")
    out = {"kind": parts[0], "id": parts[1].strip()}
    if len(parts) == 3 and parts[2].strip():
        out["name"] = parts[2].strip()
    return out


def _parse_artifact(raw: str) -> dict[str, str]:
    text = raw.strip()
    if "=" in text and not text.startswith(("https://", "http://")):
        title, _, url = text.partition("=")
        title_clean, url_clean = title.strip(), url.strip()
        if url_clean.startswith(("https://", "http://")):
            return {"title": title_clean or url_clean, "url": url_clean}
    if text.startswith(("https://", "http://")):
        return {"title": text, "url": text}
    return {"title": text}


def _render_pack(doc: dict[str, Any]) -> str:
    lines: list[str] = []
    if isinstance(doc.get("task_pack"), dict):
        tp = doc["task_pack"]
        if tp.get("resume_summary"):
            lines.append(str(tp["resume_summary"]))
        else:
            task = tp.get("task") or {}
            lines.append(f"Task: {task.get('title') or task.get('root_task_id')}")
    elif isinstance(doc.get("handoff"), dict):
        h = doc["handoff"]
        lines.append(str(h.get("resume_summary") or h.get("goal") or h.get("handoff_id")))
    else:
        rows = [r for r in (doc.get("handoffs") or []) if isinstance(r, dict)]
        if not rows:
            return "No handoff packs found."
        for h in rows:
            target = h.get("to") or "tenant"
            lines.append(
                f"{h.get('handoff_id')}  [{h.get('handoff_type', 'share_context')} · {h.get('status', 'proposed')}]  "
                f"{h.get('from_connection')} -> {target}  {str(h.get('goal') or '')[:80]}"
            )
    return "\n".join(lines) if lines else "No handoff packs found."


def _render_checkpoints(doc: dict[str, Any]) -> str:
    rows = [c for c in (doc.get("checkpoints") or []) if isinstance(c, dict)]
    if not rows:
        return "No checkpoints recorded yet."
    lines: list[str] = []
    for c in rows:
        step = f" [{c['step']}]" if c.get("step") else ""
        model = f" ({c['model']})" if c.get("model") else ""
        lines.append(f"#{c.get('seq')}  {c.get('at')}{step}{model}")
        lines.append(f"  State: {c.get('current_state')}")
        if c.get("remaining"):
            lines.append("  Remaining: " + "; ".join(str(x) for x in c["remaining"][:5]))
        if c.get("blockers"):
            lines.append("  Blockers: " + "; ".join(str(x) for x in c["blockers"][:5]))
    return "\n".join(lines)


def _render_silence(doc: dict[str, Any]) -> str:
    alerts = [a for a in (doc.get("alerts") or []) if isinstance(a, dict)]
    head = f"Silence detection: {'enabled' if doc.get('enabled') else 'disabled'} (threshold: {doc.get('threshold_seconds')}s)"
    if not alerts:
        return head + "\nNo silent assistants detected."
    lines = [head]
    for a in alerts:
        who = (a.get("assistant") or {}).get("name") or (a.get("assistant") or {}).get("id") or "assistant"
        mins = max(1, int(a.get("silent_seconds") or 0) // 60)
        lines.append(f"  {a.get('ref')}  {a.get('title')}  ({who} · silent {mins}m)")
    return "\n".join(lines)


def _render_submitted(out: dict[str, Any]) -> str:
    """`submit` 의 사람용 한두 줄 - 정책이 바로 적용했으면 `Applied`, 아니면 `Proposed` 와 주인을 기다리는 까닭(D741 `auto_apply`)."""
    auto = out.get("auto_apply") if isinstance(out.get("auto_apply"), dict) else {}
    head = f"{out.get('handoff_id')} ({out.get('handoff_type')} · {out.get('status')})"
    if auto.get("applied"):
        return f"Applied {head}"
    if auto.get("note"):
        return f"Proposed {head}\n  {auto['note']}"
    return f"Proposed {head}"


def main(args: Any, client: Any = None) -> int:
    from backend import cli_api

    own = client is None
    client = client or cli_api.Client()
    as_json = bool(getattr(args, "json", False))
    try:
        cmd = getattr(args, "handoffs_cmd", None)
        if cmd == "pack":
            params: dict[str, Any] = {}
            if getattr(args, "handoff_id", None):
                params["handoff_id"] = args.handoff_id
            if getattr(args, "ref", None):
                params["ref"] = args.ref
            if getattr(args, "from_connection", None):
                params["from_connection"] = args.from_connection
            if getattr(args, "status", None):
                params["status"] = args.status
            if getattr(args, "type", None):
                params["handoff_type"] = args.type
            if getattr(args, "limit", None):
                params["limit"] = args.limit
            if getattr(args, "no_checkpoints", False):
                params["include_checkpoints"] = "false"
            if getattr(args, "no_memory", False):
                params["include_memory"] = "false"
            conn = getattr(args, "connection", None)
            base = f"/api/connections/{quote(str(conn), safe='')}/handoffs" if conn else "/api/handoffs/pack"
            path = base + (("?" + urlencode(params)) if params else "")
            out = client.get(path)
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else _render_pack(out))
            return 0

        if cmd == "list":
            params = {}
            if getattr(args, "status", None):
                params["status"] = args.status
            if getattr(args, "type", None):
                params["handoff_type"] = args.type
            if getattr(args, "ref", None):
                params["ref"] = args.ref
            if getattr(args, "from_connection", None):
                params["from_connection"] = args.from_connection
            if getattr(args, "limit", None):
                params["limit"] = args.limit
            path = "/api/handoffs" + (("?" + urlencode(params)) if params else "")
            out = client.get(path)
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else _render_pack(out))
            return 0

        if cmd == "submit":
            req_id = getattr(args, "request_id", None) or ("cli-" + uuid.uuid4().hex[:16])
            body: dict[str, Any] = {
                "request_id": req_id,
                "handoff_type": getattr(args, "type", None) or "share_context",
                "goal": args.goal,
                "completed": list(getattr(args, "completed", None) or []),
                "remaining": list(getattr(args, "remaining", None) or []),
            }
            if getattr(args, "title", None):
                body["title"] = args.title
            if getattr(args, "ref", None):
                body["ref"] = args.ref
            if getattr(args, "to", None):
                body["to"] = args.to
            if getattr(args, "constraint", None):
                body["constraints"] = list(args.constraint)
            if getattr(args, "open_question", None):
                body["open_questions"] = list(args.open_question)
            if getattr(args, "blocker", None):
                body["blockers"] = list(args.blocker)
            if getattr(args, "result_link", None):
                links = []
                for raw_link in args.result_link:
                    if "=" in raw_link and not raw_link.startswith("https://"):
                        ltitle, _, lurl = raw_link.partition("=")
                        links.append({"title": ltitle.strip(), "url": lurl.strip()})
                    else:
                        links.append({"title": raw_link.strip(), "url": raw_link.strip()})
                body["result_links"] = links
            if getattr(args, "target_manager", None):
                body["target_manager"] = _parse_agent_ref(args.target_manager, flag="--target-manager")
            if getattr(args, "target_executor", None):
                body["target_executor"] = {"kind": "agent", "id": args.target_executor.strip()}
            if getattr(args, "target_agent", None):
                body["target_agent"] = _parse_agent_ref(args.target_agent, flag="--target-agent")
            if getattr(args, "access", None):
                body["access"] = args.access
            if getattr(args, "base_manager_revision", None):
                body["base_manager_revision"] = args.base_manager_revision
            cp_fields: dict[str, Any] = {}
            if getattr(args, "checkpoint_step", None):
                cp_fields["step"] = args.checkpoint_step
            if getattr(args, "checkpoint_state", None):
                cp_fields["current_state"] = args.checkpoint_state
            if getattr(args, "checkpoint_artifact", None):
                cp_fields["artifacts"] = [_parse_artifact(a) for a in args.checkpoint_artifact]
            if getattr(args, "checkpoint_decision", None):
                cp_fields["decisions"] = list(args.checkpoint_decision)
            if getattr(args, "checkpoint_actor", None):
                cp_fields["actor"] = _parse_actor(args.checkpoint_actor, flag="--checkpoint-actor")
            if getattr(args, "checkpoint_model", None):
                cp_fields["model"] = args.checkpoint_model
            if getattr(args, "checkpoint_run_id", None):
                cp_fields["run_id"] = args.checkpoint_run_id
            if cp_fields:
                body["checkpoint"] = cp_fields
            if getattr(args, "supersede", False):
                body["supersede_existing"] = True
            conn = getattr(args, "connection", None)
            path = f"/api/connections/{quote(str(conn), safe='')}/handoffs" if conn else "/api/handoffs"
            out = client.post(path, body)
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                print(_render_submitted(out))
            return 0

        if cmd == "respond":
            # 연결 범위의 결정(D741) - 받는 쪽의 받아들이기 · 거절, 보낸 쪽의 거두기. 사람의 결정은 `decide` 다
            if getattr(args, "accept", False):
                decision = "accept"
            elif getattr(args, "decline", False):
                decision = "decline"
            else:
                decision = "cancel"
            body = {"decision": decision}
            if getattr(args, "note", None):
                body["note"] = args.note
            path = (f"/api/connections/{quote(str(args.connection), safe='')}/handoffs/"
                    f"{quote(str(args.handoff_id), safe='')}/respond")
            out = client.post(path, body)
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                h = out.get("handoff") or {}
                print(f"{h.get('handoff_id')}: {h.get('status')}")
            return 0

        if cmd == "decide":
            if getattr(args, "accept", False):
                decision = "accept"
            elif getattr(args, "decline", False):
                decision = "decline"
            else:
                decision = "cancel"
            body = {"decision": decision}
            if getattr(args, "note", None):
                body["note"] = args.note
            if getattr(args, "base_manager_revision", None):
                body["base_manager_revision"] = args.base_manager_revision
            out = client.post(f"/api/handoffs/{quote(str(args.handoff_id), safe='')}/decide", body)
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                h = out.get("handoff") or {}
                print(f"{h.get('handoff_id')}: {h.get('status')}")
            return 0

        if cmd == "checkpoint":
            cp_cmd = getattr(args, "checkpoint_cmd", None)
            if cp_cmd == "list":
                params = {"limit": args.limit} if getattr(args, "limit", None) else {}
                path = f"/api/handoffs/checkpoints/{quote(str(args.ref), safe='')}" + (("?" + urlencode(params)) if params else "")
                out = client.get(path)
                print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else _render_checkpoints(out))
                return 0
            if cp_cmd == "add":
                body = {
                    "current_state": args.state,
                    "completed": list(getattr(args, "completed", None) or []),
                    "remaining": list(getattr(args, "remaining", None) or []),
                    "decisions": list(getattr(args, "decision", None) or []),
                    "blockers": list(getattr(args, "blocker", None) or []),
                    "open_questions": list(getattr(args, "open_question", None) or []),
                }
                if getattr(args, "step", None):
                    body["step"] = args.step
                if getattr(args, "artifact", None):
                    body["artifacts"] = [_parse_artifact(a) for a in args.artifact]
                if getattr(args, "actor", None):
                    body["actor"] = _parse_actor(args.actor, flag="--actor")
                if getattr(args, "model", None):
                    body["model"] = args.model
                if getattr(args, "run_id", None):
                    body["run_id"] = args.run_id
                if getattr(args, "request_id", None):
                    body["request_id"] = args.request_id
                out = client.post(f"/api/handoffs/checkpoints/{quote(str(args.ref), safe='')}", body)
                if as_json:
                    print(json.dumps(out, ensure_ascii=False, indent=2))
                else:
                    cp = out.get("checkpoint") or {}
                    print(f"Checkpoint #{cp.get('seq')} recorded ({cp.get('checkpoint_id')})")
                return 0

        if cmd == "silence":
            if getattr(args, "dismiss", None):
                out = client.post(f"/api/handoffs/silence/{quote(str(args.dismiss), safe='')}/dismiss", {})
                print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else f"Dismissed silence alert for {out.get('root_task_id')}")
                return 0
            patch: dict[str, Any] = {}
            if getattr(args, "threshold", None) is not None:
                patch["threshold_seconds"] = args.threshold
            if getattr(args, "enable", False):
                patch["enabled"] = True
            elif getattr(args, "disable", False):
                patch["enabled"] = False
            if patch:
                out = client.put("/api/handoffs/silence/config", patch)
                print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else f"Silence threshold: {out.get('threshold_seconds')}s (enabled={out.get('enabled')})")
                return 0
            out = client.get("/api/handoffs/silence")
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else _render_silence(out))
            return 0

        _eprint("✗ Choose a subcommand: pack, list, submit, decide, respond, checkpoint or silence")
        return 2
    except ValueError as exc:
        _eprint(f"✗ {exc}")
        return 2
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
    extra = {"prog": prog} if prog else {}
    top = sub.add_parser(
        "handoffs",
        help="structured handoffs, one-click resume packs, checkpoints and silence detection (needs the server)",
        description="Structured handoffs (share_context, transfer_manager, hand_off_execution), one-click resume packs, "
                    "step checkpoints and silence detection. Needs the server.",
        **extra,
    )
    hsub = top.add_subparsers(dest="handoffs_cmd", required=True, metavar="{pack,list,submit,decide,respond,checkpoint,silence}")

    pack = hsub.add_parser("pack", help="read a one-click resume handoff pack (same contract as get_handoff_pack)")
    pack.add_argument("--ref", metavar="REF", help="task (task_...), chat, run or handoff ID")
    pack.add_argument("--handoff-id", metavar="ID", dest="handoff_id", help="specific handoff pack ID (hpk_...)")
    pack.add_argument("--from-connection", metavar="CONN", dest="from_connection", help="filter by sender connection ID")
    pack.add_argument("--status", choices=("proposed", "accepted", "declined", "cancelled", "superseded"))
    pack.add_argument("--type", choices=("share_context", "transfer_manager", "hand_off_execution"))
    pack.add_argument("--connection", metavar="ID", help="query through a specific connection scope")
    pack.add_argument("--no-checkpoints", action="store_true", dest="no_checkpoints", help="omit step checkpoints")
    pack.add_argument("--no-memory", action="store_true", dest="no_memory", help="omit shared context memories")
    pack.add_argument("--limit", type=int, default=10)
    pack.add_argument("--json", action="store_true")

    listing = hsub.add_parser("list", help="list structured handoff proposals")
    listing.add_argument("--status", choices=("proposed", "accepted", "declined", "cancelled", "superseded"))
    listing.add_argument("--type", choices=("share_context", "transfer_manager", "hand_off_execution"))
    listing.add_argument("--ref", metavar="REF")
    listing.add_argument("--from-connection", metavar="CONN", dest="from_connection", help="filter by sender connection ID")
    listing.add_argument("--limit", type=int, default=10)
    listing.add_argument("--json", action="store_true")

    submit = hsub.add_parser("submit", help="propose a structured handoff (same contract as submit_handoff)")
    submit.add_argument("--request-id", metavar="ID", dest="request_id", help="idempotency key")
    submit.add_argument("--type", choices=("share_context", "transfer_manager", "hand_off_execution"), default="share_context")
    submit.add_argument("--goal", required=True, metavar="TEXT", help="goal being handed off")
    submit.add_argument("--title", metavar="TEXT", help="optional short title")
    submit.add_argument("--ref", metavar="REF", help="linked task, chat, run or handoff ID")
    submit.add_argument("--to", metavar="CONN", help="optional target connection ID")
    submit.add_argument("--completed", action="append", metavar="ITEM", help="completed work item (repeatable)")
    submit.add_argument("--remaining", action="append", metavar="ITEM", help="remaining work item (repeatable)")
    submit.add_argument("--constraint", action="append", metavar="TEXT", help="constraint (repeatable)")
    submit.add_argument("--open-question", action="append", metavar="TEXT", dest="open_question", help="open question (repeatable)")
    submit.add_argument("--blocker", action="append", metavar="TEXT", help="blocker (repeatable)")
    submit.add_argument("--result-link", action="append", metavar="TITLE=URL|URL", dest="result_link", help="HTTPS result link (repeatable)")
    submit.add_argument("--target-manager", metavar="KIND:ID", dest="target_manager", help="for transfer_manager: personal_agent:<id> or agent:<id>")
    submit.add_argument("--target-executor", metavar="ID", dest="target_executor", help="for hand_off_execution: registered agent ID")
    submit.add_argument("--target-agent", metavar="KIND:ID", dest="target_agent", help="for share_context: personal_agent:<id> or agent:<id>")
    submit.add_argument("--access", choices=("read", "write"), help="for share_context: read or write")
    submit.add_argument("--base-manager-revision", metavar="REV", dest="base_manager_revision", help="CAS manager_revision for transfer_manager")
    submit.add_argument("--checkpoint-step", metavar="STEP", dest="checkpoint_step", help="optional step name for embedded checkpoint")
    submit.add_argument("--checkpoint-state", metavar="TEXT", dest="checkpoint_state", help="optional current state for embedded checkpoint")
    submit.add_argument("--checkpoint-artifact", action="append", metavar="TITLE[=URL]", dest="checkpoint_artifact", help="artifact for embedded checkpoint (repeatable)")
    submit.add_argument("--checkpoint-decision", action="append", metavar="TEXT", dest="checkpoint_decision", help="decision for embedded checkpoint (repeatable)")
    submit.add_argument("--checkpoint-actor", metavar="KIND:ID[:NAME]", dest="checkpoint_actor", help="actor for embedded checkpoint")
    submit.add_argument("--checkpoint-model", metavar="NAME", dest="checkpoint_model", help="model name for embedded checkpoint")
    submit.add_argument("--checkpoint-run-id", metavar="RUN", dest="checkpoint_run_id", help="run ID for embedded checkpoint")
    submit.add_argument("--supersede", action="store_true", help="supersede your own prior active proposal for the same target")
    submit.add_argument("--connection", metavar="ID", help="submit through a specific connection scope")
    submit.add_argument("--json", action="store_true")

    decide = hsub.add_parser("decide", help="accept, decline or cancel a proposed structured handoff")
    decide.add_argument("handoff_id", help="handoff pack ID (hpk_...)")
    dgrp = decide.add_mutually_exclusive_group(required=True)
    dgrp.add_argument("--accept", action="store_true")
    dgrp.add_argument("--decline", action="store_true")
    dgrp.add_argument("--cancel", action="store_true")
    decide.add_argument("--note", metavar="TEXT", help="optional decision note")
    decide.add_argument("--base-manager-revision", metavar="REV", dest="base_manager_revision", help="CAS manager_revision for transfer_manager")
    decide.add_argument("--json", action="store_true")

    respond = hsub.add_parser("respond", help="as a connection: take over or decline a handoff sent to it, or withdraw your own "
                                              "(same contract as respond_handoff)")
    respond.add_argument("handoff_id", help="handoff pack ID (hpk_...)")
    rgrp = respond.add_mutually_exclusive_group(required=True)
    rgrp.add_argument("--accept", action="store_true", help="take it over (recipient, when trusted handoffs are on)")
    rgrp.add_argument("--decline", action="store_true", help="decline it (recipient, when trusted handoffs are on)")
    rgrp.add_argument("--cancel", action="store_true", help="withdraw your own proposal (sender)")
    respond.add_argument("--connection", required=True, metavar="ID", help="the connection that answers")
    respond.add_argument("--note", metavar="TEXT", help="optional note")
    respond.add_argument("--json", action="store_true")

    cp = hsub.add_parser("checkpoint", help="record or inspect continuous step-by-step checkpoints")
    cpsub = cp.add_subparsers(dest="checkpoint_cmd", required=True, metavar="{list,add}")
    cp_list = cpsub.add_parser("list", help="list step checkpoints for a task or ref")
    cp_list.add_argument("ref", help="task (task_...), chat, run or handoff ID")
    cp_list.add_argument("--limit", type=int, default=20)
    cp_list.add_argument("--json", action="store_true")
    cp_add = cpsub.add_parser("add", help="record a step checkpoint")
    cp_add.add_argument("ref", help="task (task_...), chat, run or handoff ID")
    cp_add.add_argument("--state", required=True, metavar="TEXT", help="current state summary")
    cp_add.add_argument("--step", metavar="TEXT", help="step label")
    cp_add.add_argument("--completed", action="append", metavar="ITEM")
    cp_add.add_argument("--remaining", action="append", metavar="ITEM")
    cp_add.add_argument("--decision", action="append", metavar="TEXT")
    cp_add.add_argument("--blocker", action="append", metavar="TEXT")
    cp_add.add_argument("--open-question", action="append", metavar="TEXT", dest="open_question")
    cp_add.add_argument("--artifact", action="append", metavar="TITLE[=URL]")
    cp_add.add_argument("--actor", metavar="KIND:ID[:NAME]")
    cp_add.add_argument("--model", metavar="NAME")
    cp_add.add_argument("--run-id", metavar="RUN", dest="run_id")
    cp_add.add_argument("--request-id", metavar="ID", dest="request_id")
    cp_add.add_argument("--json", action="store_true")

    sil = hsub.add_parser("silence", help="inspect or configure silent assistant detection")
    sil.add_argument("--threshold", type=int, metavar="SEC", help="silence threshold in seconds (30..86400)")
    sgrp = sil.add_mutually_exclusive_group()
    sgrp.add_argument("--enable", action="store_true")
    sgrp.add_argument("--disable", action="store_true")
    sil.add_argument("--dismiss", metavar="REF", help="dismiss silence alert for a task ref")
    sil.add_argument("--json", action="store_true")

    top.set_defaults(fn=main)
    return top
