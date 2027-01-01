"""강제로 끝난 프로세스가 남긴 run 을 재개할 수 있게 닫는다(2차 감사 V2-S-3·V2-E-18).

## 무엇이 문제였나

run.json 은 러너가 run 이 끝날 때 한 번 쓴다. 정상 종료(Ctrl-C·SIGTERM·lifespan)는 러너가 `stopped` 로 남기지만,
프로세스가 **TerminateProcess**(작업 관리자·`Stop-Process -Force`·`restart-services.ps1`·rocket-designer 의 kill)로
끝나면 아무 코드도 돌지 않는다. 그러면 run 폴더에 `live.json`·`events.ndjson` 만 남고 —
- `/api/runs/active` 가 그것을 15분 동안 `source=cli` 로 도는 run 처럼 보였고(`_disk_live_runs` 의 하트비트 규칙),
- 목록에는 없고, `POST /runs/{id}/resume` 은 run.json 이 없어 404 였다. run 이 통째로 사라졌다.

## 어떻게

1. run 을 시작할 때 서버(`RunManager.start`)와 CLI(`cli._execute`)가 `launch.json` 을 run 폴더에 쓴다 — 재개에 필요한 것
   (구조·질문·모드·권한·작업 공간·출처)과 **소유 프로세스의 신원**(pid·기동 시각, `backend/procinfo.py`).
   러너의 `live.json` 도 같은 신원을 싣는다.
2. 소유자가 죽은 것이 **확인되면**(pid 가 없거나, 있어도 기동 시각이 다르면) `run.json` 을 `stopped` 로 처음 쓴다 —
   서버 기동 때 전수(`recover_orphans`), `/api/runs/active` 가 죽은 하트비트를 볼 때, 재개 요청이 run.json 을 못 찾을
   때(`recover_by_id`). 살아 있거나 가릴 수 없으면(옛 기록·신원을 못 재는 플랫폼) 건드리지 않는다.

## 불변식 5 와의 관계

"runs/ 아래 파일을 재작성·마이그레이션·정렬하지 말 것" 은 **이미 있는 기록**을 고쳐 쓰지 말라는 규칙이다. 여기서 쓰는
run.json 은 러너가 쓰지 못한 종결 기록을 **처음** 쓰는 것이다 — 이미 run.json 이 있으면 절대 쓰지 않고(`_write_new`),
`events.ndjson`·`live.json`·`nodes/`·`artifacts/` 는 읽기만 한다. 필드는 러너의 run.json 과 같은 이름이고 모르는 값은
비워 둔다(리더는 전부 `.get` 폴백). 새 필드는 `recovered` 하나다(옛 run 에는 없다 — 없으면 정상 종결).

## 복원하지 않는 것

완료된 노드의 출력은 복원하지 않는다(`node_executions` 가 비어 있다). 이벤트 로그에는 출력 전문이 없고, 노드 폴더와
이벤트를 짝지어 재구성하면 재개가 실패한 노드를 건너뛰는 쪽으로 틀릴 수 있다(재개 규칙은 "정합성 > 호출 절약").
그래서 재개는 **팀을 처음부터 다시 돈다**. 앞 실행의 흔적(이벤트·노드 폴더·산출물)은 그 run 폴더에 그대로 남는다.
단, 에스컬레이션을 켠 조건 루프는 러너가 확정한 별도 체크포인트가 있으면 그 시점의 판정과 사람의 결정을 복원한다.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, hostpath, procinfo, safepath, storage

_log = logging.getLogger("nabla.run_recovery")

LAUNCH_FILE = "launch.json"
ESCALATION_CHECKPOINT_FILE = "escalation-checkpoint.json"
# 러너가 끝낼 때 비종결 노드에 붙이는 사유 — 바깥에서 끊긴 run 과 같은 말(E-10)
INTERRUPTED = "interrupted"
_OPEN_STATES = ("queued", "running", "waiting")
RECOVERED_NOTE = ("The process running this run ended without writing run.json (it was killed or crashed). "
                  "Completed node outputs are not restored — resuming re-runs the team from the start.")


#: 복구 스위치 - 문자열이 있으면 복구는 새 `run.json` 을 쓰지 않는다(기동 복구 · 조회 중 복구 · 재개 전 복구 모두 `recover` 를 지난다). 기본 없음 = 지금과 같다.
#: 서버를 띄우는 쪽이 건다 - 복구는 `launch.json` 의 질의 · 구조를 새 `run.json` 으로 옮기는 run 원문 쓰기라서, 저장 정책이 생기기 전까지 그것을 쓰지 않는 빌드가 이 스위치로 닫는다.
CLOSED_REASON: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_launch(runner: Any, *, kind: str, workspace_meta: Optional[dict[str, Any]] = None,
                 source: Optional[str] = None, platform_agent: Optional[str] = None,
                 origin: Optional[dict[str, Any]] = None,
                 pin_baseline: bool = True) -> None:
    """run 을 시작할 때 한 번 — 러너가 죽어도 재개할 수 있게 시작 조건과 소유자 신원을 run 폴더에 남긴다.

    실패는 경고만 남긴다(기록이 실행을 막으면 안 된다). `kind` 는 `server`·`cli` — 표시용이다. `origin` 은 위임 Task 가 시작한
    run 의 출처다(`RunManager.start`) — 복구 기록도 run.json 과 같은 `origin` 을 갖게 싣는다(없으면 키가 없다).
    """
    try:
        run_dir = Path(runner.run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        workspace = runner.workspace
        doc = {
            "run_id": runner.run_id,
            "written_at": _now_iso(),
            "owner": procinfo.self_identity(kind),
            "structure": runner.structure,
            "query": runner.query,
            "mode": runner.mode,
            "permission": runner.permission,
            "network": getattr(runner, "run_network", None),      # run 단 네트워크 선택(D402) — 이 칸을 모르는 러너(시험의 대역 · 옛 호출)는 선택하지 않은 것이다
            "attachments": [str(p) for p in (runner.attachments or [])],
            "workspace": workspace_meta if workspace_meta is not None else (str(workspace) if workspace else None),
            "source": source,
            "platform_agent": platform_agent,
            "resumed_from": runner.resumed_from,
        }
        if isinstance(getattr(runner, "resume_request_id", None), str) and runner.resume_request_id:
            doc["resume_request_id"] = runner.resume_request_id
        if origin:
            doc["origin"] = origin
        # Chat 의 칸(D520 · PR #285 6차 리뷰) — Approve everything · 입력창이 고른 칸 · 대화 id. 복구 기록이 잇지 않으면 강제 종료된 run 을 재개할 때 재검사와
        # 승인 좁힘이 사라진다. 그 칸을 모르는 러너(시험의 대역 · 옛 호출)는 남기지 않는다
        for key, value in (("approval_mode", "all" if getattr(runner, "approval_mode", None) == "all" else None),
                           ("chat_permission", getattr(runner, "chat_permission", None)),
                           ("chat_session_id", getattr(runner, "chat_session_id", None)),
                           ("memory_owner", getattr(runner, "memory_owner", None))):     # 기억 주인(D580)
            if isinstance(value, str) and value:
                doc[key] = value
        if getattr(runner, "cli_command", False) is True:
            doc["cli_command"] = True     # `/` 명령 턴(D533) — 복구된 run 의 재개도 프롬프트를 질문 글 그대로 짓는다
        # Chat 이 다시 실은 앞 대화의 글자 수(D535) — 복구한 run 을 재개해도 argv 어댑터가 같은 범위만 줄인다
        replay = getattr(runner, "replay_chars", None)
        if isinstance(replay, int) and not isinstance(replay, bool) and replay > 0:
            doc["replay_chars"] = replay
        if isinstance(getattr(runner, "_worktrees", None), dict) and runner._worktrees:
            doc["worktrees"] = {
                str(k): str(v) for k, v in runner._worktrees.items()
                if isinstance(k, str) and isinstance(v, str) and v
            }
        tracker = None
        if pin_baseline:
            ensure_vb = getattr(runner, "ensure_verification_baseline", None)
            if callable(ensure_vb):
                tracker = ensure_vb()
        elif getattr(runner, "_baseline_initialized", False):
            tracker = getattr(runner, "_baseline", None)
        if tracker is not None:
            doc["verification_baseline"] = tracker.to_run_summary()
            from backend import verification_baseline as _vb

            if not (run_dir / _vb.SIDECAR_FILE).is_file():
                try:
                    tracker.save_sidecar(run_dir)
                except OSError:
                    pass
        elif getattr(runner, "_baseline_error", None) is not None:
            err = runner._baseline_error
            doc["verification_baseline"] = {
                "schema": 1,
                "protected": True,
                "status": getattr(err, "reason", "baseline_error"),
                "error": str(err),
                "baseline_intact": False,
                "verified_baseline_hash": None,
            }
        atomic_io.write_json(run_dir / LAUNCH_FILE, doc)
    except Exception as exc:  # noqa: BLE001
        _log.warning("could not write %s for run %s — it cannot be recovered if its process is killed (%s: %s)",
                     LAUNCH_FILE, getattr(runner, "run_id", "?"), type(exc).__name__, exc)


def update_launch_baseline(run_dir: Path, summary: dict[str, Any]) -> None:
    """비동기 기준선 고정/채택이 끝난 뒤 `launch.json` 에 기준선 요약을 원자적으로 반영한다."""
    try:
        path = Path(run_dir) / LAUNCH_FILE
        doc = _read_obj(path)
        if doc is None:
            return
        doc["verification_baseline"] = summary
        atomic_io.write_json(path, doc)
    except Exception as exc:  # noqa: BLE001
        _log.warning("could not update %s baseline summary in %s (%s: %s)",
                     LAUNCH_FILE, run_dir, type(exc).__name__, exc)


def _read_obj(path: Path) -> Optional[dict[str, Any]]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def owner_alive(run_dir: Path) -> Optional[bool]:
    """이 run 을 돌리던 프로세스가 살아 있는가 — launch.json 의 신원, 없으면 live.json 의 신원. 모르면 None."""
    for name, pid_key, started_key in ((LAUNCH_FILE, None, None), ("live.json", "pid", "pid_started_at")):
        doc = _read_obj(Path(run_dir) / name)
        if doc is None:
            continue
        if pid_key is None:
            owner = doc.get("owner") if isinstance(doc.get("owner"), dict) else {}
            state = procinfo.alive(owner.get("pid"), owner.get("started_at"), owner.get("platform"))
        else:
            state = procinfo.alive(doc.get(pid_key), doc.get(started_key), doc.get("pid_platform"))
        if state is not None:
            return state
    return None


def _fold_events(path: Path) -> tuple[dict[str, dict[str, Any]], Optional[str]]:
    """events.ndjson → (마지막 노드 상태, 마지막 이벤트 시각). 깨진 줄은 건너뛴다."""
    states: dict[str, dict[str, Any]] = {}
    last_ts: Optional[str] = None
    try:
        fh = path.open("rb")
    except OSError:
        return states, last_ts
    with fh:
        for raw in fh:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            ts = ev.get("ts") if isinstance(ev.get("ts"), str) else None
            last_ts = ts or last_ts
            kind = ev.get("event")
            if kind == "run_start" and isinstance(ev.get("node_states"), dict):
                for nid, st in ev["node_states"].items():
                    if isinstance(st, dict):
                        states[str(nid)] = dict(st)
            elif kind == "node_state" and ev.get("node"):
                st = states.setdefault(str(ev["node"]), {})
                state = ev.get("state")
                st.update(state=state, reason=ev.get("reason"))
                for k in ("iteration", "agent_id"):
                    if k in ev:
                        st[k] = ev[k]
                if state == "running" and ts:
                    st["started_at"] = ts
                elif state in ("done", "failed", "stopped", "skipped") and ts:
                    st["ended_at"] = ts
    return states, last_ts


def _seconds_between(start: Any, end_iso: Optional[str]) -> float:
    try:
        begin = float(start)
        end = datetime.fromisoformat(str(end_iso).replace("Z", "+00:00")).timestamp()
        return round(max(0.0, end - begin), 3)
    except (TypeError, ValueError):
        return 0.0


def _write_new(path: Path, doc: dict[str, Any]) -> bool:
    """`path` 가 **없을 때만** 원자적으로 쓴다. 이미 있으면(러너가 먼저 썼거나 다른 복구가 끝냈다) 아무것도 안 한다."""
    if path.exists():
        return False
    atomic_io.write_json(path, doc)
    return True


def _safe_worktree_segment(nid: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in nid)[:48] or "node"


def _recover_worktrees(run_dir: Path, launch: dict[str, Any], live: dict[str, Any]) -> dict[str, str]:
    """비정상 종료 시 launch.json · live.json · `<run_dir>/worktrees/` 에 남은 노드별 worktree 경로를 복구한다."""
    from backend.executor.team_runner import TeamRunner
    from backend.workspace import WORKTREE_HASH_STEM_LENGTH, _legacy_worktree_name, _worktree_safe_name

    recovered: dict[str, str] = {}
    for src in (launch.get("worktrees"), live.get("worktrees")):
        if isinstance(src, dict):
            for nid, wt_path in src.items():
                if isinstance(nid, str) and isinstance(wt_path, str) and wt_path:
                    recovered[nid] = wt_path
    wt_root = Path(run_dir) / "worktrees"
    if wt_root.is_dir() and not wt_root.is_symlink():
        wt_static_to_nid: dict[str, str] = {}
        fallback_static_to_nid: dict[str, str] = {}
        wt_template_ids: set[str] = set()
        fallback_template_ids: set[str] = set()
        wt_node_ids: set[str] = set()
        graph = launch.get("structure", {}).get("graph") if isinstance(launch.get("structure"), dict) else None
        nodes = graph.get("nodes") if isinstance(graph, dict) else None
        edges = graph.get("edges") if isinstance(graph, dict) else None
        node_id_list: list[str] = []
        template_spawns: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        spawn_target_counts: dict[str, int] = {}
        if isinstance(edges, list):
            for idx, edge in enumerate(edges):
                if isinstance(edge, dict) and "spawn" in edge and isinstance(edge.get("to"), str) and edge["to"]:
                    tgt = edge["to"]
                    spawn_target_counts[tgt] = spawn_target_counts.get(tgt, 0) + 1
                    template_spawns.setdefault(tgt, []).append((idx, edge))
        spawn_targets = set(spawn_target_counts)
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, dict) and isinstance(node.get("id"), str) and node["id"]:
                    nid = node["id"]
                    node_id_list.append(nid)
                    is_tmpl = bool(node.get("is_template")) or nid in spawn_targets
                    uses_wt = isinstance(node.get("workspace"), dict) and node["workspace"].get("mode") == "worktree"
                    if uses_wt:
                        wt_node_ids.add(nid)
                    if is_tmpl:
                        (wt_template_ids if uses_wt else fallback_template_ids).add(nid)
                    else:
                        target_static = wt_static_to_nid if uses_wt else fallback_static_to_nid
                        target_static.setdefault(_worktree_safe_name(nid), nid)
                        target_static.setdefault(_safe_worktree_segment(nid), nid)
        # 실제 `workspace._worktree_safe_name` 이 만드는 `.sha1[:8]` 접미사 스폰 디렉터리를
        # 정적 그래프의 스폰 태그(`TeamRunner._build_spawn_tags`)와 해시 대조로 정확히 역복원한다.
        spawn_tags = TeamRunner._build_spawn_tags(template_spawns, node_ids=node_id_list)
        try:
            entries = sorted(wt_root.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        # 번호를 보존하는 이름은 직접 대조한다. 구형 이름의 역탐색 예산은 실행 전체에서 공유한다.
        hashed_names = {
            p.name for p in entries
            if re.fullmatch(r"[^.]+(?:\.[0-9]+)?\.[0-9a-f]{8}", p.name) and p.is_dir() and not p.is_symlink()
        }
        wt_spawn_hash_to_nid: dict[str, str] = {}
        fallback_spawn_hash_to_nid: dict[str, str] = {}
        legacy_search: deque[tuple[str, int, int, set[str], dict[str, str]]] = deque()
        for tid, spawns in template_spawns.items():
            target_map = wt_spawn_hash_to_nid if tid in wt_template_ids else fallback_spawn_hash_to_nid
            for edge_idx, edge in spawns:
                tag = spawn_tags.get(edge_idx) if len(spawns) > 1 else None
                prefix = f"{tid}#{tag}#" if tag else f"{tid}#"
                stem = _worktree_safe_name(prefix).rsplit(".", 1)[0]
                truncated = set()
                for name in hashed_names:
                    head, _, index = name.rsplit(".", 1)[0].partition(".")
                    if not head.startswith(stem):
                        continue
                    digits = index or head[len(stem):]
                    if digits.isdigit() and _worktree_safe_name(prefix + digits) == name:
                        target_map.setdefault(name, prefix + digits)
                    elif not index and len(head) == WORKTREE_HASH_STEM_LENGTH and (not digits or digits.isdigit()):
                        truncated.add(name)
                if not truncated:
                    continue
                spawn_cfg = edge.get("spawn") if isinstance(edge.get("spawn"), dict) else {}
                cap = spawn_cfg.get("max_instances")
                legacy_search.append((prefix, 0, max(64, cap if type(cap) is int else 3), truncated, target_map))

        # 같은 접두사를 가진 다른 템플릿의 첫 인스턴스가 큰 max_instances 뒤로 밀리지 않게 한다.
        for _ in range(8192):
            if not legacy_search:
                break
            prefix, idx, upper, truncated, target_map = legacy_search.popleft()
            truncated.difference_update(wt_spawn_hash_to_nid, fallback_spawn_hash_to_nid)
            if not truncated:
                continue
            cand = prefix + str(idx)
            safe = _legacy_worktree_name(_worktree_safe_name(cand))
            if safe in truncated:
                target_map.setdefault(safe, cand)
                truncated.remove(safe)
            if truncated and idx + 1 < upper:
                legacy_search.append((prefix, idx + 1, upper, truncated, target_map))

        # heartbeat(`live.json`) 는 실제 상태를 `nodes` 키에 기록한다(`node_states` 는 호환 폴백).
        live_wt_to_nid: dict[str, str] = {}
        live_fallback_to_nid: dict[str, str] = {}
        for state_key in ("nodes", "node_states"):
            live_states = live.get(state_key)
            if isinstance(live_states, dict):
                for live_nid in live_states:
                    if not isinstance(live_nid, str) or not live_nid:
                        continue
                    base = live_nid.split("#", 1)[0]
                    target_live = live_wt_to_nid if base in wt_node_ids else live_fallback_to_nid
                    safe = _worktree_safe_name(live_nid)
                    target_live.setdefault(safe, live_nid)
                    target_live.setdefault(_legacy_worktree_name(safe), live_nid)
                    target_live.setdefault(_safe_worktree_segment(live_nid), live_nid)
        wt_template_prefixes = sorted(
            ((_safe_worktree_segment(tid), tid) for tid in wt_template_ids),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )
        fallback_template_prefixes = sorted(
            ((_safe_worktree_segment(tid), tid) for tid in fallback_template_ids),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )

        def _match_template(name: str, prefixes: list[tuple[str, str]]) -> Optional[str]:
            for prefix, tid in prefixes:
                if name.startswith(prefix + "_"):
                    rest = name[len(prefix) + 1:]
                    if rest.isdigit():
                        return f"{tid}#{rest}"
                    # #937 다중 스폰 엣지 공유 템플릿(`<tmpl>_<tag>_<idx>` -> `<tmpl>#<tag>#<idx>`) 복원
                    if spawn_target_counts.get(tid, 0) > 1 and "_" in rest:
                        tag_part, idx_part = rest.rsplit("_", 1)
                        if tag_part and idx_part.isdigit():
                            return f"{tid}#{tag_part}#{idx_part}"
            return None

        known_paths = {str(Path(p)) for p in recovered.values()}
        for sub in entries:
            if not sub.is_dir() or sub.is_symlink():
                continue
            if str(sub) in known_paths:
                continue
            # 실제 worktree 모드 노드·해시 접미사 스폰 인스턴스를 비-worktree 일반 노드보다 우선 매핑한다
            nid = (
                live_wt_to_nid.get(sub.name)
                or wt_static_to_nid.get(sub.name)
                or wt_spawn_hash_to_nid.get(sub.name)
                or _match_template(sub.name, wt_template_prefixes)
                or live_fallback_to_nid.get(sub.name)
                or fallback_static_to_nid.get(sub.name)
                or fallback_spawn_hash_to_nid.get(sub.name)
                or _match_template(sub.name, fallback_template_prefixes)
                or sub.name
            )
            recovered.setdefault(nid, str(sub))
    return recovered


def recover(run_dir: Path) -> Optional[dict[str, Any]]:
    """소유자가 죽은 게 확인된 미종결 run 에 `stopped` run.json 을 처음 쓴다. 쓴 기록, 아니면 None.

    쓰지 않는 경우: run.json 이 이미 있다 · launch.json 이 없다(옛 run — 시작 조건을 모른다) · 소유자가 살아 있거나
    가릴 수 없다.
    """
    if CLOSED_REASON:
        return None
    run_dir = Path(run_dir)
    if (run_dir / "run.json").exists():
        return None
    launch = _read_obj(run_dir / LAUNCH_FILE)
    if launch is None or not isinstance(launch.get("structure"), dict):
        return None
    if owner_alive(run_dir) is not False:
        return None
    run_id = str(launch.get("run_id") or run_dir.name.removeprefix("run_"))
    live = _read_obj(run_dir / "live.json") or {}
    states, last_ts = _fold_events(run_dir / "events.ndjson")
    for st in states.values():
        if st.get("state") in _OPEN_STATES:
            st["state"], st["reason"] = "stopped", INTERRUPTED
            if last_ts:
                st.setdefault("ended_at", last_ts)
    calls = live.get("calls") if isinstance(live.get("calls"), int) else 0
    permission = launch.get("permission")
    owner = launch.get("owner") if isinstance(launch.get("owner"), dict) else {}
    record: dict[str, Any] = {
        "run_id": run_id,
        "timestamp": datetime.now().isoformat(),
        "mode": launch.get("mode"),
        "plan_mode": permission == "plan",
        "permission": permission,
        "network": launch.get("network") if isinstance(launch.get("network"), bool) else None,
        "query": launch.get("query") if isinstance(launch.get("query"), str) else "",
        "attachments": [Path(str(p)).name for p in (launch.get("attachments") or []) if isinstance(p, str)],
        "structure": launch.get("structure"),
        "model_resolution": {},
        "model_fallbacks": [],
        "node_executions": [],
        "call_executions": [],
        "loop_counts": {},
        "final_output": "",
        "final_output_node": None,
        "skipped_nodes": [],
        "deadlocked_nodes": [],
        "totals": {
            "calls": calls,
            "seconds": _seconds_between(live.get("started_at"), last_ts),
            # 이 호출들의 토큰은 기록된 적이 없다 — 합계가 불완전하다는 것을 러너와 같은 표지로 남긴다
            "tokens_unknown_calls": calls,
            "tokens_complete": calls == 0,
        },
        "status": "stopped",
        "workspace": launch.get("workspace"),
        "resumed_from": launch.get("resumed_from"),
        "outcome": {"loop_iterations": 0, "stopped_by_user": False, "interrupted": True,
                    "verifier_verdict": None, "unresolved": [], "truncated": [], "deadlocked": False},
        "rating": None,
        "rating_comment": None,
        "schema": 2,
        "node_states": states,
        "artifacts": [],
        "worktrees": _recover_worktrees(run_dir, launch, live),
        "worktree_errors": {},
        "run_dir": str(run_dir),
        "events_file": str(run_dir / "events.ndjson"),
        # 추가 필드(2차 감사 V2-S-3) — 옛 run 에는 없다. 있으면 이 기록은 러너가 아니라 복구가 썼다.
        "recovered": {"at": _now_iso(), "reason": "owner_process_gone", "owner": owner,
                      "last_event_at": last_ts, "note": RECOVERED_NOTE},
    }
    for key in ("source", "platform_agent", "origin", "resume_request_id", "verification_baseline"):   # origin — 위임 Task 의 출처(옛 launch.json 에는 없다)
        if launch.get(key):
            record[key] = launch[key]
    from backend import verification_baseline as _vb

    # TeamRunner 와 같은 runs_root 의 부모로 서명 범위를 정한다. launch 안의 경로는 신뢰하지 않는다.
    data_root = run_dir.parent.parent.resolve().parent
    sidecar_path = run_dir / _vb.SIDECAR_FILE
    if sidecar_path.exists() or sidecar_path.is_symlink():
        try:
            sc = _vb.load_sidecar_strict(run_dir, data_root=data_root)
            if sc is not None:
                launch_vb = launch.get("verification_baseline")
                if isinstance(launch_vb, dict):
                    if launch_vb.get("root_run_id") and launch_vb["root_run_id"] != sc["root_run_id"]:
                        raise _vb.BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar root_run_id does not match launch.json",
                        )
                    if (isinstance(launch_vb.get("pinned_hash"), str)
                            and launch_vb["pinned_hash"] != sc["pinned_hash"]):
                        raise _vb.BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar pinned_hash does not match launch.json",
                        )
                    if (type(launch_vb.get("active_version")) is int
                            and sc["active_version"] < launch_vb["active_version"]):
                        raise _vb.BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar active_version is older than launch.json",
                        )
                record["verification_baseline"] = {k: v for k, v in sc.items() if k != "active_items"}
                record["verification_baseline"]["protected"] = True
        except _vb.BaselineIntegrityError as exc:
            base_vb = dict(launch.get("verification_baseline")) if isinstance(launch.get("verification_baseline"), dict) else {}
            record["verification_baseline"] = {
                **base_vb,
                "schema": _vb.SCHEMA,
                "protected": True,
                "status": exc.reason,
                "error": str(exc),
                "baseline_intact": False,
                "verified_baseline_hash": None,
            }
    elif isinstance(record.get("verification_baseline"), dict):
        # 재개 직후(`write_launch(..., pin_baseline=False)` 직후) sidecar 쓰기 전에 크래시가 난 경우
        # 부모 계보(`resumed_from`)에서 유효한 기준선 sidecar 를 복원해 `sidecar_missing` 오판을 막는다.
        restored_sc: Optional[dict[str, Any]] = None
        restore_error: Optional[_vb.BaselineIntegrityError] = None
        parent_id = launch.get("resumed_from")
        if isinstance(parent_id, str) and parent_id:
            try:
                parent_run = storage.get_run(parent_id)
                if isinstance(parent_run, dict):
                    parent_tracker = _vb.BaselineTracker.restore_from_lineage(
                        parent_run,
                        ancestor_loader=storage.get_run,
                        data_root=data_root,
                    )
                    if parent_tracker is not None:
                        cand_sc = parent_tracker.to_sidecar()
                        launch_vb = record["verification_baseline"]
                        pinned_ok = (
                            not isinstance(launch_vb.get("pinned_hash"), str)
                            or launch_vb["pinned_hash"] == cand_sc["pinned_hash"]
                        )
                        version_ok = not (
                            type(launch_vb.get("active_version")) is int
                            and cand_sc["active_version"] < launch_vb["active_version"]
                        )
                        root_ok = launch_vb.get("root_run_id", cand_sc["root_run_id"]) == cand_sc["root_run_id"]
                        if root_ok and pinned_ok and version_ok:
                            parent_tracker.save_sidecar(run_dir)
                            restored_sc = cand_sc
            except _vb.BaselineIntegrityError as exc:
                restore_error = exc
            except (_vb.BaselineCollectionError, OSError):
                restored_sc = None
        if restored_sc is not None:
            record["verification_baseline"] = {k: v for k, v in restored_sc.items() if k != "active_items"}
            record["verification_baseline"]["protected"] = True
        else:
            record["verification_baseline"] = {
                **record["verification_baseline"],
                "schema": _vb.SCHEMA,
                "protected": True,
                "status": restore_error.reason if restore_error else "sidecar_missing",
                "error": str(restore_error) if restore_error else "Verification baseline sidecar is missing",
                "baseline_intact": False,
                "verified_baseline_hash": None,
            }
    from backend import chat_permissions

    # Chat 의 칸 — 재개가 그 run 을 같은 판정으로 다시 재고 승인 대기열에 다시 묶는다(PR #285 6차 리뷰, 옛 launch.json 에는 없다)
    record.update(chat_permissions.carried(launch))
    from backend.executor import decision_steps

    routes = _read_obj(run_dir / decision_steps.CHECKPOINT)
    if routes:
        record["decision_steps"] = routes
    checkpoint = _read_obj(run_dir / ESCALATION_CHECKPOINT_FILE)
    if (checkpoint is not None
            and all(isinstance(checkpoint.get(k), dict) for k in ("states", "loop_counts", "escalation_failures"))
            and all(type(v) is int and v >= 0 for v in checkpoint["loop_counts"].values())
            and isinstance(checkpoint.get("node_executions"), list)):
        record["escalation_checkpoint"] = checkpoint
        record["loop_counts"] = checkpoint["loop_counts"]
        if checkpoint["escalation_failures"]:
            record["escalation_failures"] = checkpoint["escalation_failures"]
        record["skipped_nodes"] = checkpoint.get("skipped_nodes", [])
        record["outcome"].update(
            loop_iterations=sum(checkpoint["loop_counts"].values()),
            stopped_by_user=checkpoint.get("stopped_by_user") is True,
            unresolved=checkpoint.get("unresolved", []),
        )
        record["recovered"]["note"] = ("The process ended without writing run.json. "
                                       "Resuming uses the last committed escalation checkpoint.")
    if not _write_new(run_dir / "run.json", record):
        return None
    _cleanup_scratch(run_id)
    try:
        from backend import db

        db.index_run(run_id)                  # best-effort(D114) — 실패해도 파일이 정본이고 sync 가 메꾼다
    except Exception:  # noqa: BLE001
        pass
    _log.warning("recovered run %s: its process (pid %s) ended without writing run.json — marked stopped; %s",
                 run_id, owner.get("pid"), "resuming uses the escalation checkpoint" if "escalation_checkpoint" in record
                 else "resuming re-runs it from the start")
    return record


def _cleanup_scratch(run_id: str) -> None:
    """러너가 끝날 때 지우던 노드 스크래치(`<scratch_root>/<run_id>`, D20)를 대신 치운다. 옛 판이 공유 뿌리(`nabla-exec`)에 둔
    스크래치도 이 계정이 만든 것이면 치운다(D147 — 그 뿌리는 다른 계정도 쓰므로 링크는 따라가지 않고 남의 것은 두지 않는다)."""
    try:
        target = safepath.child(Path(hostpath.scratch_root()), run_id)
        if target is not None and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        for legacy in hostpath.legacy_scratch_roots():
            old = safepath.child(legacy, run_id)
            if old is not None:
                hostpath.remove_owned_tree(old)
    except OSError:
        pass


def recover_orphans(runs_root: Optional[Path] = None) -> list[str]:
    """runs 전체에서 소유자가 죽은 미종결 run 을 닫는다 — 서버 기동 때 한 번. 복구한 run id 목록."""
    root = Path(runs_root) if runs_root is not None else storage.runs_dir()
    out: list[str] = []
    try:
        launches = sorted(root.glob(f"*/run_*/{LAUNCH_FILE}"))
    except OSError:
        return out
    for launch in launches:
        try:
            rec = recover(launch.parent)
        except Exception as exc:  # noqa: BLE001 — 한 run 의 복구 실패가 기동을 막으면 안 된다
            _log.warning("could not recover %s (%s: %s)", launch.parent.name, type(exc).__name__, exc)
            continue
        if rec is not None:
            out.append(rec["run_id"])
    return out


def recover_by_id(run_id: str) -> Optional[dict[str, Any]]:
    """그 run 하나 — 재개 요청이 run.json 을 못 찾았을 때. 없거나 복구할 수 없으면 None."""
    if not storage.valid_run_id(run_id):
        return None
    try:
        hits = sorted(storage.runs_dir().glob(f"*/run_{run_id}"))
    except OSError:
        return None
    for d in reversed(hits):
        rec = recover(d)
        if rec is not None:
            return rec
    return None
