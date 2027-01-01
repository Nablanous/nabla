"""Nabla CLI — 서버 없이 GraphRunner 를 직접 구동해 팀(구조)을 돌린다(D16).

    nabla run <structure_id|파일.json> "작업 지시" [--workspace DIR] [--no-branch]
    nabla swarm run "큰 일" [--agents a,b] [--items 파일] …   # 저장한 팀 없이 많은 에이전트에게 나눠 맡긴다 · `workers|status|show|add|scale|cancel|retry|pause|resume|finish`(D765)
    nabla list                      # 구조 카탈로그
    nabla runs [--last N]           # 실행 기록
    nabla rate <run_id> <1-5> [코멘트]
    nabla resume <run_id>           # 중단·실패한 실행을 체크포인트에서 재개
    nabla mcp --connection <id>     # 대화 서비스에 위임 도구를 stdio MCP 로(서버의 Task API 를 부른다, hub02-task-core)
    nabla mcp http --connection <id>   # 같은 도구를 loopback(127.0.0.1 · ::1) Streamable HTTP 로 — 별도 프로세스, 연결 열쇠 필수(D471)
    nabla mcp serve-remote --public-host <이름> --connection <id>   # 구역이 있는 personal 연결의 도구를 공개 이름 하나(역방향 프록시 뒤)로 클라우드 에이전트에게 — 별도 프로세스, OAuth는 opt-in, 기본은 꺼짐(D496 · D553)
    nabla connections list|add|set|revoke|key   # 위임 연결 — 누가 무엇을 어느 폴더에서 맡길 수 있는가(`--kind personal` 은 보고하는 쪽). `set` 은 이미 있는 연결의 능력과 범위를 바꾸고(`--memory none|read|write` 들), `key` 는 연결 하나에 묶인 열쇠의 발급 · 회전 · 철회(D201)
    nabla personal list|add|setup|remove   # Personal agent — 자기 서비스에서 도는 에이전트가 Nabla 로 보내는 보고(hub08-personal-agents, 지우기는 D634)
    nabla projects list|add|show   # 호스트에 등록한 프로젝트 — 서버 없이 config/projects.json 을 읽고 쓴다
    nabla memory graph|link|unlink|capture|curator|captures # 기억 사이의 링크와 이웃(D716) · run 끝 자동 저장 켜고 끄기(D717) · 에피소드 정제와 그 대기열(D718) — 서버의 REST 를 로컬 토큰으로 부른다
    nabla                           # 터미널이면 채팅 TUI(backend/tui/app.py), 아니면 도움말 · `nabla chat`·`--plain`

진행 이벤트는 stderr 로 한 줄씩, 최종 답만 stdout(파이프 친화). --json 이면 run.json 전체.
Ctrl-C 1회 = 다음 모델 호출 전 중지(무제한 루프의 안전장치), 2회 = 즉시 종료.

⚠️ stderr 의 `▸ ✓ ✗ ↺` 줄은 레포 밖 소비자(rocket-designer 의 `nabla_bridge.py`)가 정규식으로
파싱하는 **동결 계약**이다(AGENTS.md 불변식 6). 문구를 바꾸면 그쪽을 같은 작업에서 고친다.

D108(2026-09-03): 대화형 채팅(인자 없는 `nabla`·`chat`)·`ask`·`projects`·`distill`·`models` 를
걷어냈다. 채팅은 웹 표면이 맡고, CLI 는 팀 실행과 기록만 한다. 지금의 `projects` 는 WS1 의 로컬 프로젝트 등록 명령이다.
2026-09-28: 인자 없는 `nabla` 가 터미널에서 **채팅 TUI** 를 연다 — 기본은 에이전트 하나와의 대화, `/workflows` 로
Build 의 팀을 고르면 프롬프트마다 그 팀이 돈다. **웹과 같은 서버 API** 를 부르는 표면일 뿐이고(D108 의 자체 채팅 엔진은
돌아오지 않는다), 위 하위 명령과 그 stderr·stdout 계약은 한 글자도 바뀌지 않는다.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from backend.env import load_env
from backend.optional_modules import lazy, present

db = lazy("backend.db")
storage = lazy("backend.storage")

# `nabla run` · `nabla resume` 의 종료 코드 중 검증 미통과(D411) — 0 · 1 · 2 · 130 은 그대로다(rocket-designer 가 0 이 아니면 실패로 읽는다).
EXIT_VERIFICATION_FAILED = 3

_last_run: dict[str, Any] = {}  # _execute 가 마지막 run 을 보관(테스트·프로그램 소비자용)


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


class _LegacyFlag(argparse.Action):
    """옛 이름의 플래그(`--squad` · `--squad-drafts`, D501) - 새 플래그와 같은 칸에 담고 `deprecated:` 한 줄을 stderr 에 낸다. `--help` 에는 보이지 않는다.
    """

    def __init__(self, option_strings, dest, *, replacement: str = "", multiple: bool = False, **kwargs):
        self.replacement, self.multiple = replacement, multiple
        super().__init__(option_strings, dest, nargs=None if multiple else 0, default=argparse.SUPPRESS, help=argparse.SUPPRESS, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        _eprint(f"deprecated: {option_string} is now {self.replacement}")
        if self.multiple:
            setattr(namespace, self.dest, [*(getattr(namespace, self.dest, None) or []), values])
        else:
            setattr(namespace, self.dest, True)


def _unresolved_lines(run: dict[str, Any]) -> list[str]:
    """검증 미통과로 끝난 루프의 경고 줄들(없으면 빈 리스트).

    루프·게이트·분기의 미해결은 이제 run 의 status 가 `verification_failed` 다(D410 — 예전에는 실행 자체가 완주한다는 까닭으로
    `completed` 였고, 이 경고가 없으면 N번 낙제한 산출물이 성공 출력과 구분되지 않았다). 이 줄들은 그 까닭을 한 건씩 말한다.
    감독자 루프의 미해결(`kind: dispatch`)은 status 가 `completed` 로 남아 종료 코드 1 이 이 줄에서 나온다.
    """
    out = []
    for u in ((run.get("outcome") or {}).get("unresolved") or []):
        items = u.get("failed_items")
        if isinstance(items, list) and items:
            tail = " · " + " / ".join(str(x) for x in items[:3])
        elif isinstance(items, str) and items.strip():
            tail = " · " + items
        elif str(u.get("gap") or "").strip():
            # 기법마다 진단 키가 다르다 — failed_items 만 읽으면 건틀릿 경고가 내용 없이
            # 줄만 뜬다(무엇이 모자랐는지가 안 보인다).
            tail = " · " + str(u["gap"])[:160]
        else:
            tail = ""
        kind = u.get("kind")
        if kind == "gate":
            # 사람이 거절한 인계가 재검증을 못 넘었다 — 게이트 타깃은 돌지 않았다(D116). 루프 문구의 "0/None rounds" 를 피한다.
            out.append(f"⚠ Handoff rejected — '{u.get('target')}' was not run: the reworked handoff from "
                       f"'{u.get('checker')}' did not pass re-verification{tail}")
            continue
        if kind == "branch":
            # 판정을 못 읽어서 닫힌 분기 — 조건이 거짓이었던 것과 다르다(D116).
            out.append(f"⚠ Branch not taken — '{u.get('checker')}' verdict could not be read{tail}")
            continue
        if kind == "dispatch":
            # 감독자 루프가 예산 소진·정체로 끝났다(D137) — 감독자는 아직 담당을 고르고 있었다.
            out.append(f"⚠ Dispatch not finished — '{u.get('checker')}' was still picking workers after "
                       f"{u.get('iterations')} round(s){tail}")
            continue
        cap = u.get("max_iterations")
        rounds = f"{u.get('iterations')}/{cap}" if cap is not None else f"{u.get('iterations')}"
        out.append(
            f"⚠ Verification not passed — '{u.get('checker')}' verdict unresolved after "
            f"{rounds} rework rounds"
            f" (last verdict={u.get('last_verdict') or '?'}){tail}"
        )
    return out


def _factory(mock: bool):
    if mock or os.environ.get("NABLA_MOCK"):
        from backend.executor.adapters.mock import MockAdapter

        def mock_factory(entry):
            return MockAdapter(entry)

        mock_factory.spends_money = False         # 비용 문이 읽는 선언 - 서버의 mock 공장(`main.py`)과 같다
        return mock_factory
    from backend.executor.adapters import build_adapter

    return build_adapter


def _args_permission(args: Any, struct: Optional[dict[str, Any]] = None) -> str:
    """argparse 네임스페이스 → 실행 권한(D80).

    `--permission` 이 정본이고, 없으면 옛 `--plan` 불린에서 유도한다. 둘 다 없으면 팀의 `policy.permission`(D401), 그것도 없으면 full. 규칙은 서버의
    요청 파생과 같은 함수 하나다(backend/permissions.py). argparse 의 choices 가 1차 검증이다.
    """
    from backend import permissions

    return permissions.from_request(getattr(args, "permission", None) or None, bool(getattr(args, "plan", False)),
                                    default=permissions.of_policy(struct))


# 비대화형 진행 표시 수준 — 환경변수 `NABLA_PROGRESS` 로만 바꾼다.
#   write(기본) = 파일을 바꾸는 도구만 · full = 생각·도구·상태까지 전부 · off = 아무것도 안 냄
_PROGRESS_KINDS = {"off": (), "write": ("write",), "full": ("write", "tool", "think", "say", "status", "result")}
_PROGRESS_MARK = {"write": "✎", "tool": "·", "think": "…", "say": "›", "status": "·", "result": "·"}


def _progress_level() -> str:
    v = (os.environ.get("NABLA_PROGRESS") or "").strip().lower()
    return v if v in _PROGRESS_KINDS else "write"


def _print_progress(nid: str, ev: dict[str, Any]) -> None:
    """비대화형 진행 표시 — 기본은 파일을 **바꾸는** 도구만 낸다.

    stderr 는 rocket-designer 등이 파싱하는 사실상 공개 API 라(docs/domains/12), 초당
    수십 줄이 오는 읽기·생각까지 흘리면 소비처가 익사한다. 편집만 남기면 "어디를 고치는
    중인지" 는 보이면서 줄 수는 실제 변경 수를 넘지 않는다.

    ⚠️ 기본값을 바꾸지 마라 — 그 계약이 여기 있다. 대신 `NABLA_PROGRESS=full` 로 사람이
    **명시할 때만** 생각·도구까지 흘린다.

    한 조각은 언제나 한 줄이다(D533) — 여러 줄 글(`say` 는 블록 전문이다)이나 여러 줄 셸 명령이 줄 머리에서
    `✓ <노드> ok` 처럼 읽히면 불변식 6 의 정규식이 가짜 노드 끝을 잡는다. 한 줄짜리 대상은 글자 하나 바뀌지 않는다.
    """
    kind = str(ev.get("kind") or "")
    if ev.get("block_done") is True and not ev.get("text"):
        return
    if kind not in _PROGRESS_KINDS[_progress_level()]:
        return
    if kind in ("write", "tool"):
        target = " ".join(str(ev.get("target")).splitlines())
        _eprint(f"  {_PROGRESS_MARK[kind]} {ev.get('tool')} {target}")
    elif kind == "result":
        # 도구 결과(D533)는 실패만 한 줄로 낸다 — agy 의 도구 실패가 옛 `status` 줄이던 때처럼 보인다. 성공한 결과까지 흘리면 줄 수가 도구 수의 두 배다
        if ev.get("ok") is False:
            _eprint(f"  {_PROGRESS_MARK[kind]} failed: {' '.join(str(ev.get('text') or 'tool error').split())}")
    else:
        _eprint(f"  {_PROGRESS_MARK[kind]} {' '.join(str(ev.get('text')).split())}")


_SWARM_LINES: dict[str, str] = {}        # 스웜 노드 → 마지막으로 찍은 줄


def _swarm_line(d: dict[str, Any]) -> str:
    """스웜의 진척 한 줄 — 국면과 조각의 수, 끝났으면 바꾼 것이 있는 브랜치. 지금 도는 수는 시작할 때마다 흔들리므로 싣지 않는다."""
    from backend.swarm_view import OVER

    counts = d.get("counts") if isinstance(d.get("counts"), dict) else {}
    parts = [f"{counts.get('done', 0)}/{counts['total']} pieces done"] if counts.get("total") else []
    parts += [f"{counts[k]} {k}" for k in ("failed", "blocked", "cancelled") if counts.get(k)]
    if d.get("branch") and d.get("phase") in OVER:
        parts.append(f"changes on the branch {d['branch']}")
    return " · ".join([f"swarm {'paused' if d.get('paused') else d.get('phase')}", *parts])


def _print_event(event_type: str, d: dict[str, Any]) -> None:
    if event_type == "node_start":
        _eprint(f"▸ {d.get('node')} start · {d.get('model')} (it{d.get('iteration')})")
    elif event_type == "node_end":
        mark = "✓" if d.get("status") == "ok" else "✗"
        err = (d.get("error") or "").strip().replace("\n", " ")
        tail = f" — {err[:200]}" if d.get("status") != "ok" and err else ""
        if not tail and d.get("decision") == "rejected":
            # 사람의 거절은 결정이라 status 는 ok 다(D121) — 예전 줄 `✗ <node> failed — rejected: …` 대신 `✓ <node> ok —
            # rejected: …`. 결정은 꼬리로만 싣는다: rocket-designer 정규식은 status 뒤 공백까지만 본다(불변식 6).
            tail = " — " + (d.get("output_preview") or "rejected").strip().replace("\n", " ")[:200]
        _eprint(f"{mark} {d.get('node')} {d.get('status')}{tail}")
    elif event_type == "loop":
        _eprint(f"↺ loop {d.get('edge')} #{d.get('iteration')} ({d.get('kind')})")
    elif event_type == "spawn":
        _eprint(f"⑃ {d.get('source')} → {d.get('template')} ×{d.get('instances')} spawned")
    elif event_type == "swarm":
        # 스웜(D765)의 진척 — 조각이 시작하고 끝날 때마다 오므로 끝난 수나 국면이 바뀔 때만 한 줄이다. 동결된 줄(▸ ✓ ✗ ↺)과 다른 새 글리프다
        line = _swarm_line(d)
        if _SWARM_LINES.get(str(d.get("node"))) != line:
            _SWARM_LINES[str(d.get("node"))] = line
            _eprint(f"❖ {d.get('node')} {line}")
    elif event_type == "node_chat":
        # 노드 대화(S11) — 러너 밖에서 나는 이벤트라 `nabla run` 중엔 안 보이지만, 기록 재생은 이 줄로 읽는다. 기존 글리프 줄 불변.
        _eprint(f"↳ {d.get('node')} chat · {d.get('mode')}")
        for w in d.get("warnings") or ():
            # D406 - 어댑터가 완전히 걸지 못한 읽기 전용 · 네트워크 요청은 그 후속 대화에서도 한 줄로 알린다(`⚠` 계열 - 동결된 `↳` 줄은 그대로)
            _eprint(f"⚠ {d.get('node')} chat — {w}")
    elif event_type == "branch":
        # D33 조건 분기 — 어느 가지를 탔고 어느 가지가 잘렸는지. 안 보이면 라우터가
        # 왜 그 길로 갔는지 사후에 알 수 없다.
        taken = ", ".join(d.get("taken") or []) or "none"
        pruned = ", ".join(d.get("pruned") or [])
        _eprint(f"⋔ {d.get('node')} branch → {taken}" + (f" (pruned: {pruned})" if pruned else ""))
    elif event_type == "model_fallback":
        # D38 실행 중 모델 전환 — 조용히 다른 모델로 넘어가면 결과 해석이 틀어진다.
        extra = " · session reset" if d.get("session_reset") else ""
        _eprint(f"⇄ {d.get('node')} model fallback {d.get('from')} → {d.get('to')}"
                f" ({d.get('reason')}){extra}")
    elif event_type == "loop_exhausted":
        # 재작업 상한을 다 쓰고도 검증 조건이 참 = 미해결 종료. run 은 끝에서 `verification_failed` 가 된다(D410) —
        # 그 전에, 어느 루프가 왜 끝났는지는 이 줄이 진행 중에 말한다.
        _eprint(f"⚠ {d.get('edge')} verification not passed — rework "
                f"{d.get('iterations')}/{d.get('max_iterations')} exhausted, condition unresolved")
    elif event_type == "loop_stalled":
        # 상한 소진이 아니라 **진전 없음**으로 끊긴 경우. 무제한 루프(max_iterations 없음)의
        # 유일한 자동 종료 사유라, 이 줄이 없으면 "왜 3회만 돌고 끝났나" 를 알 방법이 없다.
        _eprint(f"⚠ {d.get('edge')} no progress — iteration {d.get('iterations')} repeated "
                f"iteration {d.get('repeated_iteration')}, ending unresolved")
    elif event_type == "verification_baseline_changed":
        _eprint(f"⚠ Verification baseline changed ({d.get('changed_count', 0)} item(s)) — "
                f"approval required in Inbox ({d.get('approval_id')})")
    elif event_type == "verification_baseline_adopted":
        _eprint(f"✓ Verification baseline adopted (v{d.get('version')}) — re-verifying")
    elif event_type in ("session_downgrade", "loop_skipped", "budget_abort", "run_error"):
        _eprint(f"⚠ {event_type}: " + ", ".join(f"{k}={v}" for k, v in d.items()
                                                 if k != "ts"))
    elif event_type == "network_notice":
        # D403 — 노드의 네트워크 요청을 벤더가 완전히 걸지 못했다(프롬프트 꼬리뿐이거나 웹 도구만 건다). 걸었다고 믿게 두지 않으려고 한 줄로 알린다.
        # 새 글리프 줄이 아니라 `⚠` 계열이다 — 동결된 노드 진행 줄(▸ ✓ ✗ ↺)은 그대로다.
        _eprint(f"⚠ {d.get('node')} network {'allowed' if d.get('requested') else 'denied'} — {d.get('note')}")
    elif event_type == "permission_notice":
        # D406 — 조사 모드는 읽기 전용을 약속하는데 이 에이전트는 그것을 완전히 걸지 못한다(프롬프트 꼬리뿐이거나 일부만 건다). 같은 `⚠` 계열이다.
        _eprint(f"⚠ {d.get('node')} read-only — {d.get('note')}")
    elif event_type == "permission_required":
        _eprint(f"⚠ {d.get('node')} awaiting input — approve this action in the Nabla web app")
    elif event_type == "permission_resolved":
        pass  # 결정은 기존 node_end 줄이 설명한다. 동결된 진행 줄은 늘리거나 바꾸지 않는다.
    elif event_type == "approval_required":
        # human 노드(D108). CLI 기본 정책은 stop 이라 이 줄 뒤에 `— stopped` 요약이 온다.
        # 동결된 노드 진행 줄과 별개인 안내. 자동 승인은 정책 none 에서만 된다.
        _eprint(f"⚠ {d.get('node')} awaiting input — server approvals require the web app; "
                "rerun with --auto-approve only in approval policy None")
    elif event_type == "escalation_resolved":
        _eprint(f"⚠ {d.get('node')} escalation {d.get('action') or 'resolved'} ({d.get('edge')})")
    elif event_type == "artifact":
        _eprint(f"📎 {d.get('node')} artifact {d.get('kind')} {d.get('path')}")
    elif event_type in ("node_state", "handoff", "node_output"):
        # 상태 전이·핸드오프·출력 조각(D108)은 stderr 계약에 안 싣는다 — 소비자는 events.ndjson
        # 과 WS 다. node_output 은 progress_cb(_print_progress)가 옵트인으로 찍는다.
        return


def _load_structure(ref: str) -> Optional[dict[str, Any]]:
    """구조 id 또는 .json 경로 → 구조. 못 읽으면 None(사유는 stderr).

    깨진 JSON 을 그대로 터뜨리면 `nabla run` 은 traceback 이 된다."""
    p = Path(ref)
    if p.suffix == ".json" and p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            _eprint(f"✗ Cannot read structure file: {ref} ({e})")
            return None
    return storage.get_structure(ref)


def _local_decision_origin(runner, previous) -> bool:
    """새 전송은 CLI가 직접 시작한 실행과 그 CLI 재개에만 허용한다."""
    from backend import run_recovery, safepath
    from backend.executor.team_runner import _RESUME_LINEAGE_MAX

    if previous is None:
        return True
    root = runner._runs_root
    for _ in range(_RESUME_LINEAGE_MAX):
        if previous is None or previous.get("origin") or previous.get("source") == "automation":
            return False
        run_id = previous.get("run_id")
        if not storage.valid_run_id(run_id):
            return False
        try:
            # REST에서도 mode를 정할 수 있다. 같은 실행 폴더에 호스트가 남긴 시작 기록만 믿는다.
            folder, = root.glob(f"*/run_{run_id}")
            path = folder / run_recovery.LAUNCH_FILE
            if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
                   for p in (folder.parent, folder, folder / "run.json", path)):
                return False
            if not safepath.inside(root, path) or not path.is_file():
                return False
            launch = run_recovery._read_obj(path)
        except (OSError, ValueError, RecursionError):
            return False
        owner = launch.get("owner") if launch and launch.get("run_id") == run_id else None
        if not isinstance(owner, dict) or owner.get("kind") != "cli":
            return False
        parent = previous.get("resumed_from")
        if parent is None:
            return True
        previous = runner._ancestor_run(parent)
    return False


async def _execute(struct: dict[str, Any], query: str, args, resume_from=None) -> int:
    """검증 → 평탄화 → 프리플라이트 → 워크스페이스 → 실행 → 기록. 종료 코드를 돌려준다.

    0 = 완주하고 검증 미해결 없음 · 1 = 실패·중지(와 감독자 루프의 미해결) · 2 = 실행 전 차단(검증·모델·폴더) ·
    3 = 검증 미통과(`verification_failed` — 루프·게이트·분기가 미해결, D410 · D411).
    rocket-designer 가 이 코드와 stderr 줄을 그대로 판다 — 0 · 1 · 2 를 바꾸지 마라.
    """
    # 검증 → 평탄화(조직 블록 D26·agent_ref D95) → 평탄 결과 재검증 — 서버와 같은 함수(`run_prep`, 감사 리팩터링 2).
    # 재개는 run.json 의 이미 평탄한 스냅샷이라 검증만 하고 다시 평탄화하지 않는다(서버 재개와 같다 — `run_prep` 참고).
    import asyncio

    from backend import run_prep, approval_policy
    from backend.executor.team_runner import TeamRunner

    if getattr(args, "auto_approve", False) and approval_policy.load()["mode"] != "none":
        _eprint("Auto-approval is disabled by the approval policy. Approve this in the web app.")
        return 2

    memory_owner = None
    if resume_from is not None:
        # 기억 주인(D580) — 웹 시작(`RunManager._start`)과 같은 검사다. `carried` 는 꼴이 틀린 칸도 잇는데, 열쇠 문맥은 거짓으로 읽히는 주인
        # (`false` · `0` · `[]` · `{}`)을 빼고 보내므로 그대로 실으면 로컬 주인의 열쇠가 나간다. 실행 전에 막는다
        from backend import chat_permissions
        from backend.memory.models import MemoryInvalid, check_owner_id

        try:
            memory_owner = check_owner_id(chat_permissions.carried(resume_from).get("memory_owner"))
        except MemoryInvalid as e:
            _eprint(f"✗ The run's memory owner is invalid: {e}")
            return 2

    prep = run_prep.prepare_structure(struct, snapshot=resume_from is not None)
    for w in prep.warnings:
        _eprint(f"⚠ Validation warning: {w}")
    if prep.stage == run_prep.VALIDATE:
        for e in prep.errors:
            _eprint(f"✗ Validation error: {e}")
        return 2
    if prep.stage == run_prep.FLATTEN:
        _eprint(f"✗ {prep.errors[0]}")
        return 2
    if prep.stage == run_prep.REPOSITORY:
        for error in prep.errors:
            _eprint(f"✗ {error}")
        return 2
    for w in prep.flatten_warnings:
        _eprint(f"⚠ Flatten: {w}")
    if prep.stage == run_prep.REVALIDATE:
        # 예전 CLI 는 평탄 결과를 재검증하지 않아 평탄기가 만든 잘못된 구조를 실행 중에야 알았다(서버는 400 이었다)
        for e in prep.errors:
            _eprint(f"✗ Flattened structure invalid: {e}")
        return 2
    struct = prep.structure
    models = await asyncio.to_thread(storage.list_models)

    # 실행 전 모델 가용성 프리플라이트(감사 수정 D21) — 미가용 노드가 앞 노드 토큰을
    # 소모한 뒤 중간에 죽는 것을 차단. mock 은 건너뜀.
    if not args.mock and not os.environ.get("NABLA_MOCK"):
        from backend.availability import retirement_warnings_in, run_preflight

        bad, notes = await asyncio.to_thread(run_preflight, struct, models)
        if bad:
            for b in bad:
                _eprint(f"✗ Unavailable model: {b}")
            return 2
        for note in notes:
            _eprint(f"⚠ {note} — the swarm's other workers take its pieces")
        # 아직 살아있지만 곧 은퇴하는 모델 — 차단하지 않고 알린다
        for w in retirement_warnings_in(struct, models):
            _eprint(f"⚠ {w}")

    # 종량 비용 문(D320 HARD RULE · D842) — 서버의 시작과 같은 문이다. 작업 폴더 · 브랜치 · run 파일보다 먼저 물어 거절이면 승인 카드 말고는 아무것도 남지 않는다
    import uuid as _uuid

    from backend import spend_terminal

    run_id = _uuid.uuid4().hex[:12]
    factory = _factory(args.mock)
    door = spend_terminal.Door(structure=struct, query=query, mode="cli", run_id=run_id, resume_from=resume_from, models=models, adapter_factory=factory)
    try:
        await asyncio.to_thread(door.check)
    except spend_terminal.Refused as e:
        _eprint(f"✗ {e}")
        return 2

    # 공유 워크스페이스(D16) — 서버와 동일한 공용 헬퍼
    from backend.workspace import WorkspaceError, setup_run_workspace

    from backend.memory.keys import MemoryKeyClient

    ws_arg = getattr(args, "workspace", None)
    try:
        ws_path, ws_meta = await asyncio.to_thread(
            setup_run_workspace, struct, ws_arg, run_id,
            branch=not args.no_branch, resume=resume_from is not None,
        )
    except WorkspaceError as e:
        _eprint(f"✗ {e}")
        return 2
    if ws_meta and ws_meta.get("run_branch"):
        _eprint(f"⎇ Created branch {ws_meta['run_branch']} (safety net) — review, then merge or delete")

    if not args.mock:
        # 기억(D470) — 로컬 기억 파일의 첫 생성 · 마이그레이션은 첫 노드의 기억 단계(10초 상한)보다 앞서 끝낸다. 서버가 같은 뿌리에서 이미
        # 만들어 뒀으면 바로 돌아온다. 실패는 경고로 접히고 run 은 그대로 돈다
        from backend.executor.team_runner import prewarm_memory

        await prewarm_memory()

    mock_headless = bool(args.mock or os.environ.get("NABLA_MOCK"))
    runner = TeamRunner(
        struct, query,
        registry_dir=storage.registry_dir(), runs_root=storage.runs_dir(),
        adapter_factory=factory, models=models,
        mode="cli", run_id=run_id,
        event_cb=_print_event,
        progress_cb=_print_progress,
        workspace=ws_path,
        resume_from=resume_from,
        permission=_args_permission(args, struct),  # 실행 권한(D80) — 안 골랐으면 팀의 policy.permission(D401)
        network=getattr(args, "network", None),     # run 단 네트워크 선택(D402) — 안 골랐으면 None(노드 > 이것 > 팀의 policy.network)
        # human 노드(D108): 기본은 만나면 멈춘다(재개 가능). --auto-approve 면 즉시 승인.
        human_policy="auto_approve" if getattr(args, "auto_approve", False) else "stop",
        mock_headless=mock_headless,   # --mock 도 터미널을 안 띄운다(S10)
        # 기억 도구(D175) — 노드 세션의 기억 열쇠를 서버에 청한다. 서버가 없으면 그 노드는 도구 없이 꾸러미만 받는다
        memory_keys=None if args.mock else MemoryKeyClient(),
    )
    runner.local_cli_decisions = not mock_headless and _local_decision_origin(runner, resume_from)
    if resume_from:
        # Chat 이 고른 칸과 대화(D520 · PR #285 6차 리뷰) — CLI 로 재개한 run 의 기록도 그것을 남겨, 그 run 을 다시 재개할 때 같은 판정을 하고 승인 감사의
        # 대화 칸이 비지 않게 한다. 웹 재개 · 강제 종료 복구와 같은 함수다. Approve everything run 은 `_cmd_resume` 이 이미 거절했다
        from backend import chat_permissions

        kept = chat_permissions.carried(resume_from)
        runner.chat_permission = kept.get("chat_permission")
        runner.chat_session_id = kept.get("chat_session_id")
        runner.cli_command = kept.get("cli_command") is True       # `/` 명령 턴(D533) — 재개도 질문 글 그대로
        runner.replay_chars = kept.get("replay_chars")      # 앞 대화의 범위(D535) — argv 어댑터가 명령줄이 넘칠 때 그것만 줄인다
        runner.memory_owner = memory_owner                  # 기억 주인(D580) — 재개도 같은 사람의 개인 기억이다(위에서 잰 값)

    # Ctrl-C: 1회 = 다음 호출 전 중지, 2회 = 즉시 종료
    interrupted = {"n": 0}

    def _on_sigint():
        interrupted["n"] += 1
        if interrupted["n"] == 1:
            _eprint("⏹ Stop requested — halting after the in-flight model call (press again = force quit)")
            runner.request_stop()
        else:
            os._exit(130)

    # POSIX 는 add_signal_handler, Windows 는 signal.signal + call_soon_threadsafe(SIGBREAK 포함).
    # ⚠️ Windows 핸들러는 루프가 닫혀도 프로세스에 남으므로 finally 에서 반드시 되돌린다.
    from backend import _siginterrupt, run_recovery

    # 승인의 예약을 걸고 러너의 비용 문맥을 받는다 - 러너는 이것으로 폴백 · 풀 담당까지 보내는 호출마다 판정한다
    try:
        runner.spend = await asyncio.to_thread(door.open)
    except spend_terminal.Refused as e:
        _eprint(f"✗ {e}")
        return 2
    _uninstall = None
    try:
        # 시작 조건과 이 프로세스의 신원(2차 감사 V2-S-3) — rocket-designer 의 kill·Ctrl-C 두 번(os._exit)으로 run.json 없이
        # 끝나도 서버가 이 run 을 `stopped` 로 닫아 재개할 수 있게 한다. stdout·stderr 계약과 무관하다(파일 하나).
        run_recovery.write_launch(runner, kind="cli", workspace_meta=ws_meta)
        _uninstall = _siginterrupt.install(_on_sigint)
        run = await runner.run()
    finally:
        if _uninstall is not None:
            _uninstall()
        await asyncio.to_thread(door.close)

    if ws_path is not None:
        from backend.workspace import workspace_diff

        try:
            diff = await asyncio.to_thread(workspace_diff, ws_path)
        except Exception as exc:  # noqa: BLE001
            # 변경 요약을 뜨는 git 이 실패해도(30초 시간 초과 · OS 오류) run 은 끝났다 — stdout 의 run.json 과 종료 코드는 run 의 결과
            # 그대로 낸다(불변식 6). 이 호출이 예외 처리 밖에 있던 때는 방금 끝난 run 의 출력이 traceback · exit 1 로 바뀌었다.
            # 요약은 지어내지 않고 서버(`local_exec_host`)와 같은 `diff_error` 한 칸으로 접는다
            _eprint(f"⚠ Could not read the workspace changes after the run ({type(exc).__name__}: {exc})")
            diff = {"diff_error": f"{type(exc).__name__}: {exc}"[:300]}
        ws_info = {**(ws_meta or {}), **diff}
        try:
            run = storage.update_run(runner.run_id, {"workspace": ws_info})
        except Exception as exc:  # noqa: BLE001
            # 사후 기록이 실패해도 run 은 끝났다 — stdout 의 run.json 과 종료 코드는 그대로 낸다(감사 S-10).
            # 이게 없던 때는 Windows 에서 읽는 쪽이 run.json 을 연 순간 traceback·exit 1·stdout 비어 있음이었다.
            _eprint(f"⚠ Could not record the workspace diff in run.json ({type(exc).__name__}: {exc})")
            run = {**run, "workspace": ws_info}
        if ws_info.get("changed_files"):
            _eprint("📄 Changed files: " + ", ".join(ws_info["changed_files"][:10]))
    # 인덱스(D114) — CLI 는 서버와 별개 프로세스라 자기가 적는다. best-effort, 실패해도 종료 코드는 그대로.
    db.index_run(runner.run_id)

    _last_run["run"] = run
    return _report(run, args.json)


def _report(run: dict[str, Any], as_json: bool) -> int:
    """끝난 run 의 요약 줄(stderr)과 답(stdout) — 종료 코드를 돌려준다. `nabla run` · `resume` · `swarm run` 이 같은 것을 쓴다."""
    from backend.executor.team_runner import VERIFICATION_FAILED, failed_items_of, is_verification_failure

    for t in ((run.get("outcome") or {}).get("truncated") or [])[:3]:
        _eprint(f"… Injection truncated — {t.get('edge')} ({t.get('original_chars')} chars → "
                f"{t.get('cap')} chars). Review/assembly may have seen only the head "
                "(raise the edge's transfer.cap)")
    unresolved = _unresolved_lines(run)
    for ln in unresolved:
        _eprint(ln)
    t = run.get("totals") or {}
    status = run.get("status")
    # 검증 미통과(D410)는 요약 줄에 걸린 항목 수를 단다 — `run_id=` 는 맨 끝에 그대로 둔다(줄을 읽는 소비처가 꼬리를 본다)
    # 세는 기준은 최종 결과의 "Failed items" 와 같다 — 검증 항목만, 같은 항목은 한 번(판정자가 둘이면 같은 지적이 겹친다)
    failed = len(dict.fromkeys(i for u in ((run.get("outcome") or {}).get("unresolved") or [])
                               if isinstance(u, dict) and is_verification_failure(u) for i in failed_items_of(u)))
    detail = ((f" · {failed} failed item{'' if failed == 1 else 's'}" if failed else " · no failed items listed")
              if status == VERIFICATION_FAILED else "")
    _eprint(
        f"— {status} · {t.get('calls')} calls · {t.get('seconds')}s"
        + (f" · ${t.get('cost_usd')}" if t.get("cost_usd") else "")
        + detail
        + f" · run_id={run.get('run_id')}"
    )
    # flush 필수: stdout 이 tty 가 아니면(`nabla run … > out.txt`, 파이프) 답이 버퍼에 갇힌다 —
    # stderr 진행 로그가 답보다 먼저 나오고, 프로세스를 죽이면 방금 지불한 답을 통째로 잃는다.
    print(json.dumps(run, ensure_ascii=False, indent=2) if as_json else (run.get("final_output") or ""),
          flush=True)
    # 검증 미통과도 실패다 — 성공 종료 코드로 내보내면 CI·스크립트가 낙제를 통과로 집계한다. 실패·중지(1)와 갈라 읽을 수 있게 따로 3 이다(D411)
    if status == VERIFICATION_FAILED:
        return EXIT_VERIFICATION_FAILED
    return 0 if (status == "completed" and not unresolved) else 1


def _cmd_run(args) -> int:
    struct = _load_structure(args.structure)
    if struct is None:
        _eprint(f"✗ Structure '{args.structure}' not found — check with `nabla list`")
        return 2
    import asyncio

    return asyncio.run(_execute(struct, args.query, args))


def _rich_console():
    """TTY + rich 면 tui 모듈, 아니면 None(plain 폴백)."""
    if not sys.stdout.isatty():
        return None
    try:
        from backend import tui

        return tui
    except ImportError:
        return None


def _cmd_list(args) -> int:
    rows = storage.list_structures()
    tui = _rich_console()
    if tui is not None:
        tui.console().print(tui.structures_table(rows))
        return 0
    for s in rows:
        m = s["meta"]
        stats = m.get("stats") or {}
        tags = ",".join(m.get("task_tags") or [])
        print(f"{m['id']:24} {m.get('status', ''):9} {s.get('source', ''):7} "
              f"runs={stats.get('runs', 0):<4} {m.get('name', '')}  [{tags}]")
    return 0


def _cmd_runs(args) -> int:
    if getattr(args, "total", False):
        rows_all = storage.list_runs()
        calls = sum(r.get("calls") or 0 for r in rows_all)
        toks = sum(r.get("tokens") or 0 for r in rows_all)
        cost = sum(r.get("cost_usd") or 0 for r in rows_all)
        by_struct: dict[str, int] = {}
        for r in rows_all:
            sid = r.get("structure_id") or "?"
            by_struct[sid] = by_struct.get(sid, 0) + 1
        print(f"{len(rows_all)} runs total · {calls} calls · {toks:,}tok"
              + (f" · ${round(cost, 4)}" if cost else ""))
        for sid, n in sorted(by_struct.items(), key=lambda x: -x[1]):
            print(f"  {sid:24} {n} runs")
        return 0
    rows = storage.list_runs()[: max(0, args.last)]  # 음수면 파이썬 슬라이스가 '전체-N' 이 된다
    tui = _rich_console()
    if tui is not None:
        tui.console().print(tui.runs_table(rows))
        return 0
    for r in rows:
        cost = f" ${r.get('cost_usd')}" if r.get("cost_usd") else ""
        print(f"{r.get('run_id')} {str(r.get('timestamp', ''))[:16]} {r.get('mode', ''):6} "
              f"{r.get('structure_id', ''):20} {r.get('status', ''):19} "
              f"{r.get('calls') or 0:>3} calls {r.get('tokens') or 0:>8}tok{cost} ★{r.get('rating') or '-'}")
    return 0


def _cmd_rate(args) -> int:
    args.run_id = args.run_id.removeprefix("run_")  # 표기 복붙 허용
    try:
        storage.set_rating(args.run_id, args.rating, args.comment)
    except KeyError:
        _eprint(f"✗ run '{args.run_id}' not found")
        return 2
    print("saved")
    return 0


def _cmd_resume(args) -> int:
    args.run_id = args.run_id.removeprefix("run_")  # 표기 복붙 허용
    prev = storage.get_run(args.run_id)
    if prev is None:
        # 강제로 끝난 프로세스가 run.json 없이 남긴 run 이면 `stopped` 로 닫고 이어 간다(2차 감사 V2-S-3)
        from backend import run_recovery

        prev = run_recovery.recover_by_id(args.run_id)
    if prev is None:
        _eprint(f"✗ run '{args.run_id}' not found")
        return 2
    if prev.get("status") == "completed":
        _eprint("✗ Run already completed — nothing to resume")
        return 2
    struct = prev.get("structure")
    if not struct:
        _eprint("✗ Run has no structure")
        return 2
    if prev.get("approval_mode") == "all":
        # Chat 의 Approve everything(D520 · PR #285 5차 리뷰) — 그 run 의 행동은 모두 사람 승인을 기다려야 하는데, CLI 의 승인은 서버 대기열의 전역 정책을
        # 따라 이 run 만 좁힐 길이 없다(전역 정책이 Off 면 승인 없이 돈다). 웹 재개는 그 run 을 대기열에 묶어 잇는다(`runs_api.resume_run`)
        _eprint("✗ Run asks for approval before every action — resume it in the web app")
        return 2
    if prev.get("platform_agent"):
        # 설계 어시스턴트의 턴(D581) — 이을지는 이음매(D647)가 정한다. Del 은 꺼졌으면 잇지 않고, 월간 한도를 쓰는 턴(OpenRouter 로 도는 노드)은 몫을
        # 재고 정산하는 웹 재개로 보낸다 — CLI 는 러너를 직접 돌려 그 문이 없다(`runs_api.resume_run`). 폴백 후보는 웹 재개와 달리 다시 재지 않는다.
        # 어시스턴트가 없는 설치(`NO_ASSISTANT`)는 꼬리표가 있는 옛 run 을 잇지 않는다. 거절은 어느 쪽이든 `✗` 한 줄 · 종료 2 다(불변식 6)
        from backend import design_assistant

        try:
            decision = design_assistant.current().check_resume(prev, "cli")
        except design_assistant.AssistantRefused as exc:
            _eprint(f"✗ {exc.detail}")
            return 2
        if decision.structure is not None:
            struct = decision.structure
    from backend import chat_permissions

    if chat_permissions.recorded_mode(prev) is not None:
        # 입력창이 고른 칸으로 시작한 run 과 Routine 의 회차(표지가 없던 회차도) — 웹 재개와 같은 판정을 지금의 어댑터 · 카탈로그로 다시 한다(`chat_permissions.recheck`)
        try:
            chat_permissions.recheck(prev, struct, storage.list_models())
        except chat_permissions.Refused as exc:
            _eprint(f"✗ Run can't resume with its permission mode: {exc}")
            return 2
    ws_prev = prev.get("workspace")
    args.workspace = ws_prev.get("path") if isinstance(ws_prev, dict) else ws_prev
    args.no_branch = True  # 이미 run 브랜치 위 — 재개는 새 브랜치를 만들지 않음
    # 계획 모드 승계 — `_execute` 는 `args.plan` 만 보는데 resume 의 argparse 에는 그 인자가
    # 없다. 안 실으면 **계획만 세우라고 시킨 실행을 재개하는 순간 실행 모드로 바뀌어**
    # 파일을 실제로 고친다(docs/domains/12 ⑤ — 되돌릴 수 없는 쪽으로 틀리는 기본값이었다).
    # permission 이 정본, plan_mode 는 옛 run 폴백(AGENTS.md 불변식 5) — 서버 재개와 같은 함수 하나(backend/permissions.py)
    from backend import permissions

    args.permission = permissions.of_run(prev)
    args.network = permissions.run_network_of(prev)       # --network 로 시작한 run 의 선택도 잇는다(D402)
    _eprint(f"⏩ Resuming run_{args.run_id} — completed nodes skipped, loops continue")
    import asyncio

    return asyncio.run(_execute(struct, prev.get("query", ""), args, resume_from=prev))


# ── 위임 연결(hub02-task-core) — 서버 없이 데이터 뿌리의 `inbox/connections/` 를 읽고 쓴다 ──────────────
def _cmd_token(args) -> int:
    from urllib.parse import quote

    from backend import api_auth

    try:
        if args.path:
            if args.rotate:
                raise api_auth.TokenError("Use --rotate without --path")
            print(api_auth.token_path())
            return 0
        token = api_auth.ensure_token(rotate=args.rotate)
        if args.url:
            web = (args.web or os.environ.get("NABLA_WEB_URL") or "http://localhost:5173").rstrip("/")
            print(web + "/#nabla-token=" + quote(token, safe=""))
        else:
            print(token)
        return 0
    except (api_auth.TokenError, OSError) as exc:
        _eprint(str(exc))
        return 2


def _cmd_mcp_guide(args) -> int:
    from backend import guides

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    if getattr(args, "stub", False):
        print(guides.stub_text(), end="")
        return 0
    try:
        doc = guides.read_guide(name=getattr(args, "name", "orchestration"), reference=getattr(args, "reference", None))
    except ValueError as exc:
        _eprint(f"✗ {exc}")
        return 2
    if not doc.get("available"):
        target = getattr(args, "reference", None) or getattr(args, "name", "orchestration")
        _eprint(f"✗ guide not available: {target}")
        return 2
    if getattr(args, "json", False):
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    print(doc.get("content", ""), end="")
    return 0


def mcp_missing(command: str) -> bool:
    """MCP 처리 코드(`backend/mcp`)가 없는 설치(공개판, D663)면 그렇다고 알리고 참 - 하위 명령이 그 꾸러미를 import 하다 트레이스로 넘어지지 않게 먼저 묻는다(R4).
    `nabla chat` · `nabla network` 의 `chat_cli.bridge_missing` 과 같은 꼴의 한 줄이다."""
    from backend import optional_modules

    if optional_modules.present("backend.mcp"):
        return False
    _eprint(f"✗ `nabla {command}` is not available in this build of Nabla: it needs the MCP server code, which this build does not include")
    return True


def _cmd_mcp(args) -> int:
    if args.mcp_command == "guide":
        return _cmd_mcp_guide(args)             # 안내서는 MCP 처리 코드 없이 읽힌다 - 공개판에서도 그대로다
    if mcp_missing(f"mcp {args.mcp_command}" if args.mcp_command else "mcp"):
        return 2
    if args.mcp_command == "call":
        from backend.mcp.call_cli import command

        return command.run(args)
    if args.mcp_command == "http":
        from backend.mcp import http_transport   # 지연 import(G11) — 이 모듈 · uvicorn 은 이 명령을 실행할 때만 읽는다

        return http_transport.run(args)
    if args.mcp_command == "serve-remote":
        from backend.mcp import remote_gateway   # 지연 import(G11) — 이 모듈 · http_transport · uvicorn 은 이 명령을 실행할 때만 읽는다

        return remote_gateway.run(args)
    from backend.mcp import task_server   # 지연 import(G11) — 다른 하위 명령이 MCP · httpx · jsonschema 를 읽지 않게

    return task_server.run(args)


def _root_arg(raw: str) -> Any:
    """`--workspace-root` 한 칸 — `NAME=PATH` 면 `{name, path}`, 아니면 경로 글자 그대로(이름은 서버가 폴더 이름으로 짓는다).
    `=` 앞이 별칭 규칙에 맞을 때만 이름으로 읽는다 — 경로에 `=` 가 든 드문 경우를 이름으로 오해하지 않게."""
    import re

    name, sep, path = raw.partition("=")
    if sep and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name):
        return {"name": name, "path": path}
    return raw


def _start_words(doc: dict[str, Any]) -> str:
    """이 연결이 맡긴 일이 언제 시작하는가 - 서버가 재는 규칙(`pa_confirmation`) 그대로다. 비서로 적은 연결만 제 대화에서 묻거나 묻지 않고, 그 밖의 일은 Nabla 에서 승인을 기다린다(D551 · D763)."""
    from backend import pa_confirmation

    if not pa_confirmation.is_personal_assistant(doc):
        return "each task waits for your approval in Nabla; follow it in Tasks"
    if pa_confirmation.effective_permission_tier(doc, tool="delegate_task") == pa_confirmation.DONT_ASK:
        return "tasks start without asking you; follow them in Tasks"
    return "asks you in its own chat before a task starts; follow it in Tasks"


def _connection_line(doc: dict[str, Any], *, last_contact: Optional[str] = None, show_contact: bool = False) -> str:
    from backend import connection_reach

    allow = doc.get("allow") or {}
    rules = len(doc.get("auto_accept") or [])
    roots = ", ".join(f"{r.get('name')}={r.get('path')}" for r in allow.get("workspace_roots") or [] if isinstance(r, dict))
    parts = [f"{doc.get('kind')} · {doc.get('service')} · {doc.get('transport')}",
             *(["every agent, team and project", *([f"roots {roots}"] if roots else [])] if connection_reach.is_open(doc) else
               ["agents " + (", ".join(allow.get("agents") or []) or "none"), "teams " + (", ".join(allow.get("teams") or []) or "none"),
                "roots " + (roots or "scratch only")]),
             f"max {allow.get('max_permission')}",
             *([f"{rules} old auto-accept rule{'s' if rules != 1 else ''}, no longer used"] if rules else []),
             _start_words(doc)]
    if doc.get("kind") == "personal":
        # Personal 연결은 위임하지 않는다 — 허용 목록은 사람이 그 에이전트의 보고에서 위임할 때의 범위이고 자동 수락 규칙은 없다
        parts[-1] = "tasks start only when a person delegates from a report"
        if (doc.get("can") or {}).get("team_drafts"):
            # 팀 초안을 켠 personal 연결(D472)은 실행을 사람에게 청할 수 있다 - 그 요청도 사람이 좋다고 해야 시작한다(D763)
            parts[-1] += " or agrees to a team run it asks for"
        if (doc.get("can") or {}).get("report"):
            parts.insert(1, "reports to Nabla")
    state = f"  REVOKED {doc['revoked_at']}" if doc.get("revoked_at") else ""
    if (doc.get("can") or {}).get("library"):
        parts.insert(1, "reads the public library")
    if (doc.get("can") or {}).get("team_drafts"):
        parts.insert(1, "drafts teams")
    from backend import research_connection

    if research_connection.is_research(doc):
        # 연구 연결 - 허락 목록은 코드의 봉투라 다른 줄을 보이지 않는다(D420)
        parts = [f"{doc.get('kind')} · {doc.get('service')} · {doc.get('transport')}",
                 f"research connection: starts the {research_connection.TEAM_ID} team only, read-only, no workspace",
                 "reads only the scans it started"]
    if not doc.get("revoked_at"):
        from backend import connection_keys   # 지연 import(G11) — 열쇠 시각만 읽는다(해시도 열쇠도 읽지 않는다)

        key = connection_keys.status(doc.get("id"))
        if key is not None:
            parts.append("connection key issued" + (f" {key['issued_at']}" if key["issued_at"] else "")
                         + (f", rotated {key['rotated_at']}" if key["rotated_at"] else ""))
    if show_contact:
        parts.append(f"last contact {last_contact}" if last_contact else "no contact yet")
    return f"{doc.get('id')}{state}\n  " + "\n  ".join(parts)


def _cmd_connections_list(args) -> int:
    from backend import connection_contact, tasks

    rows = tasks.list_connections()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("No connections. Create one with `nabla connections add <id> --agent <agent-id>`.")
        return 0
    contacts = connection_contact.last_contacts([r["id"] for r in rows if isinstance(r.get("id"), str)])
    print("\n".join(_connection_line(r, last_contact=contacts.get(r.get("id")), show_contact=True) for r in rows))
    return 0


def _cmd_connections_add_research(args) -> int:
    """`nabla connections add <id> --research-scan` - 연구 연결(D420). 다른 범위 플래그와 함께 쓰지 못한다 - 범위가 코드의 봉투 하나라서 고를 것이
    없고, 섞어 적으면 사용자가 더 넓은 연결을 만든 줄 안다. 출력에 인증 값은 없다 - 열쇠는 이 명령이 만들지 않고 사람이 `connections key issue` 로 따로 발급한다(D201)."""
    from backend import research_connection, tasks

    combined = [flag for flag, on in (
        ("--agent", args.agent), ("--team", args.team), ("--workspace-root", args.workspace_root), ("--allow-all", getattr(args, "allow_all", False)),
        ("--report", args.report),
        ("--memory", args.memory), ("--library", args.library), ("--orchestrate", getattr(args, "orchestrate", False)),
        ("--team-drafts", getattr(args, "team_drafts", False)), ("--apps-request", getattr(args, "apps_request", False)),
        ("--routines", getattr(args, "routines", False)), ("--handoffs", getattr(args, "handoffs", False)),
        ("--agent-tools", getattr(args, "agent_tools", False)), ("--threads", getattr(args, "threads", False)),
        ("--tenant", getattr(args, "tenant", None)), ("--auto-accept-plan", args.auto_accept_plan), ("--max-permission", args.max_permission != "plan")) if on]
    if args.kind != "local":
        _eprint("✗ --research-scan needs --kind local")
        return 2
    if not research_connection.is_research_id(args.id):
        _eprint(f"✗ {research_connection.BAD_ID}")
        return 2
    if combined:
        _eprint(f"✗ --research-scan stands alone: it cannot be combined with {', '.join(combined)} "
                f"(it starts the {research_connection.TEAM_ID} team read-only and nothing else)")
        return 2
    body = {"kind": "local", "service": args.service, "transport": args.transport,
            "can": {research_connection.CAPABILITY: True, "delegate": False, "memory_read": False, "memory_write": False},
            "allow": research_connection.envelope_allow(), "auto_accept": []}
    try:
        doc = tasks.put_connection(args.id, body, create_only=True)
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    print("added connection " + _connection_line(doc))
    # 자격은 이 연결의 열쇠다(D201) - 이 명령은 열쇠를 만들지도 찍지도 않는다. 열쇠는 사람이 따로 발급하고(`connections key issue` 가 한 번 보인다) 파일로 둔다
    print(f"Next, issue its key: nabla connections key issue {doc['id']}   (shown once - save it to a file only you can read)")
    print(f"Then start a scan: nabla mcp call --connection {doc['id']} --key-file <key file> start_research_scan --json-file request.json")
    print("This command prints no key or token. Do not hand the API token to the Grok Bot: it opens every connection - see docs/guide/grok-bot.md")
    return 0


def _cmd_connections_add(args) -> int:
    from backend import tasks

    if getattr(args, "research_scan", False):
        return _cmd_connections_add_research(args)
    personal = args.kind == "personal"
    if args.report and not personal:
        _eprint("✗ --report needs --kind personal")
        return 2
    if getattr(args, "apps_request", False) and not personal:
        _eprint("✗ --apps-request needs --kind personal")
        return 2
    if getattr(args, "allow_all", False) and not personal:
        _eprint("✗ --allow-all needs --kind personal")
        return 2
    if (not personal and not args.agent and not args.team and args.memory not in ("read", "write") and not args.library
            and not any(getattr(args, name, False) for name in ("routines", "handoffs", "threads"))):
        # personal 연결은 보고만 해도 된다 — 허용 목록은 사람이 그 보고에서 위임할 때의 범위라 비어 있으면 위임만 못 한다
        _eprint("✗ give at least one --agent or --team (or --memory / --library for a connection that does not delegate)")
        return 2
    if args.auto_accept_plan and personal:
        _eprint("✗ --auto-accept-plan does not apply to a personal-agent connection (a person delegates from its reports)")
        return 2
    if args.auto_accept_plan and (not args.agent or not args.workspace_root):
        _eprint("✗ --auto-accept-plan needs at least one --agent and one --workspace-root")
        return 2
    try:
        # NAME=PATH 또는 PATH(이름은 폴더 이름으로) — 대화 서비스에는 이름만 나간다
        roots = tasks.normalize_roots([_root_arg(raw) for raw in args.workspace_root])
        rules = ([{"permission": "plan", "agents": list(args.agent), "workspace_roots": [r["name"] for r in roots]}]
                 if args.auto_accept_plan else [])
        body = {"kind": args.kind, "service": args.service, "transport": args.transport,
                "allow": {"agents": list(args.agent), "teams": list(args.team),
                          "workspace_roots": roots, "max_permission": args.max_permission},
                "auto_accept": rules}
        if getattr(args, "allow_all", False):
            body["allow"]["all"] = True
        if getattr(args, "tenant", None):
            # 소유 구역(D550) - 이 연결은 그 구역의 기억만 닿는다. 값의 꼴 · 종류는 서버의 검증(`tasks.normalize_connection`)이 잰다
            body["tenant"] = args.tenant
        if args.report:
            body["can"] = {"report": True}
        if args.memory:
            # 기억 도구(D175) — none 은 끄기, read 는 memory_search · memory_read, write(기본)는 둘에 memory_write · memory_forget 를 더한다. `connections set --memory` 와 같은 표다
            body["can"] = {**body.get("can", {}), **tasks.memory_capabilities(args.memory)}
            if args.memory != "none" and not personal and not args.agent and not args.team:
                body["can"]["delegate"] = False          # 기억만 쓰는 연결 — 맡길 에이전트가 없으니 위임 도구를 내지 않는다
        if args.library:
            body.setdefault("can", {})["library"] = True
            if not args.agent and not args.team:
                body["can"]["delegate"] = False
        if getattr(args, "orchestrate", False):
            body.setdefault("can", {})["orchestrate"] = True
            if not args.agent and not args.team:
                body["can"]["delegate"] = False
        if getattr(args, "team_drafts", False):
            # 초안 팀은 허락한 에이전트로만 짓는다 - 이 플래그만으로는 연결을 만들지 않는다(위의 --agent/--team/--memory/--library 규칙 그대로)
            body.setdefault("can", {})["team_drafts"] = True
        if getattr(args, "apps_request", False):
            # 앱 연결 요청(Apps — agent-apps-gallery PRD §5.1) - 대기 기록 하나를 쓸 뿐이고 승인 · 로그인은 사람의 브라우저 세션이다. personal 만(위에서 걸렀다)
            body.setdefault("can", {})["apps_request"] = True
        if getattr(args, "routines", False):
            body.setdefault("can", {})["routines"] = True
            if not personal and not args.agent and not args.team:
                body["can"]["delegate"] = False
        if getattr(args, "handoffs", False):
            body.setdefault("can", {})["handoffs"] = True
            if not personal and not args.agent and not args.team:
                body["can"]["delegate"] = False
        if getattr(args, "agent_tools", False):
            body.setdefault("can", {})["agents"] = True          # personal 만 켠다 - 아니면 서버 검증이 400 으로 말한다
        if getattr(args, "threads", False):
            body.setdefault("can", {})["threads"] = True
            if not personal and not args.agent and not args.team:
                body["can"]["delegate"] = False
        doc = tasks.put_connection(args.id, body, create_only=True)
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    print("added connection " + _connection_line(doc))
    if personal:
        print(f"Next: nabla personal add <agent-id> --name <name> --service <service> --connection {doc['id']}")
    else:
        print(f"Start the MCP bridge with: nabla mcp --connection {doc['id']}")
    return 0


def _cmd_connections_set(args) -> int:
    """`nabla connections set <id> [--memory none|read|write] [--chat-operate on|off] [--dev-loop on|off] [--agent ID]… [--workspace-root NAME=PATH]…` - 이미 있는 연결의
    기억 도구(`tasks.set_connection_memory`) · 봇 대화(D587) · dev loop(D629) · 허용 에이전트와 작업 폴더 뿌리 더하기(`tasks.set_connection_access`)만 바꾼다. 열쇠 · 팀 · 다른 능력은 건드리지 않는다.
    `add` · `revoke` · `key` 처럼 서버 없이 자기 `NABLA_ROOT` 의 파일을 쓴다 - 서버와 같은 뿌리여야 서버가 본다."""
    from backend import tasks

    chat = None if args.chat_operate is None else args.chat_operate == "on"
    pa_auto = None if getattr(args, "pa_auto_mode", None) is None else args.pa_auto_mode == "on"
    pa_flag = None if getattr(args, "personal_assistant", None) is None else args.personal_assistant == "on"
    perm_tier = getattr(args, "permission_tier", None)
    acct_label = getattr(args, "account_label", None)
    access = (chat is not None or args.agents or args.workspace_roots or getattr(args, "allow_all", False) or args.messages is not None or args.message_peers
              or args.remove_message_peers or args.dev_loop is not None or getattr(args, "routines", None) is not None
              or getattr(args, "handoffs", None) is not None or getattr(args, "agent_tools", None) is not None
              or getattr(args, "threads", None) is not None
              or getattr(args, "memory_contexts", None) or getattr(args, "remove_memory_contexts", None)
              or pa_auto is not None or pa_flag is not None or perm_tier is not None or acct_label is not None)
    if args.memory is None and not access:
        _eprint("✗ give --memory, --chat-operate, --agent, --workspace-root or --allow-all, or --messages, --message-peer or --remove-message-peer, or --dev-loop, or --routines, or --handoffs, or --agent-tools, or --threads, "
                "or --memory-context or --remove-memory-context, or --pa-auto-mode, --personal-assistant, --permission-tier or --account-label")
        raise SystemExit(2)                      # 사용법 오류 - 파서의 오류와 같은 꼴(종료 2, stdout 은 비어 있다)
    if args.memory is None:
        return _cmd_connections_access(args, chat)
    try:
        doc, changed = tasks.set_connection_memory(args.id, args.memory)
    except tasks.NotFound as exc:
        _eprint(f"✗ {exc}. See `nabla connections list` for the connections in this data folder")
        return 2
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    except (OSError, TimeoutError):
        # 저장소를 못 쓰거나 락을 못 잡았다 - 경로 · 시스템 문장은 싣지 않는다(`connections key` 와 같다)
        _eprint("✗ Could not update the connection - check the data folder and try again")
        return 2
    if changed:
        print(f"updated connection {doc['id']}: memory {args.memory}")
    else:
        print(f"connection {doc['id']} already has memory {args.memory}; nothing changed")
    if access:
        return _cmd_connections_access(args, chat)
    return 0


def _cmd_connections_access(args, chat) -> int:
    """`--chat-operate` · `--agent` · `--workspace-root` · `--messages` · `--dev-loop` 의 몫 - `tasks.set_connection_access`. 오류는 `--memory` 와 같은 꼴이다."""
    from backend import tasks

    try:
        doc, said = tasks.set_connection_access(args.id, chat_operate=chat, add_agents=args.agents or (),
                                                add_roots=[_root_arg(raw) for raw in args.workspace_roots or ()],
                                                messages=None if args.messages is None else args.messages == "on",
                                                add_peers=args.message_peers or (), remove_peers=args.remove_message_peers or (),
                                                dev_loop=None if args.dev_loop is None else args.dev_loop == "on",
                                                routines=None if getattr(args, "routines", None) is None else args.routines == "on",
                                                handoffs=None if getattr(args, "handoffs", None) is None else args.handoffs == "on",
                                                agent_tools=None if getattr(args, "agent_tools", None) is None else args.agent_tools == "on",
                                                threads=None if getattr(args, "threads", None) is None else args.threads == "on",
                                                everything=True if getattr(args, "allow_all", False) else None,
                                                add_contexts=getattr(args, "memory_contexts", None) or (),
                                                remove_contexts=getattr(args, "remove_memory_contexts", None) or (),
                                                pa_auto_mode=None if getattr(args, "pa_auto_mode", None) is None else args.pa_auto_mode == "on",
                                                personal_assistant=None if getattr(args, "personal_assistant", None) is None else args.personal_assistant == "on",
                                                permission_tier=getattr(args, "permission_tier", None),
                                                account_label=tasks._UNSET if getattr(args, "account_label", None) is None else args.account_label)
    except tasks.NotFound as exc:
        _eprint(f"✗ {exc}. See `nabla connections list` for the connections in this data folder")
        return 2
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    except (OSError, TimeoutError):
        _eprint("✗ Could not update the connection - check the data folder and try again")
        return 2
    print(f"updated connection {doc['id']}: {'; '.join(said)}" if said else f"connection {doc['id']} already has that access; nothing changed")
    return 0


def _cmd_connections_revoke(args) -> int:
    from backend import tasks

    try:
        doc = tasks.revoke_connection(args.id)
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    print(f"revoked connection {doc['id']} — further calls are refused; stop running tasks in Nabla if needed")
    return 0


def _cmd_connections_key(args) -> int:
    """연결 열쇠 발급 · 회전 · 철회(D201) — 서버 없이 자기 `NABLA_ROOT` 의 파일을 쓴다(`connections add` 와 같다). issue · rotate 의 stdout 은
    열쇠 한 줄뿐이고(`| Set-Content` 가 그것만 받는다) 안내는 stderr 다. 열쇠는 어떤 오류 문장에도 싣지 않는다."""
    from backend import connection_keys, tasks

    try:
        if args.key_cmd == "revoke":
            done = connection_keys.revoke(args.id)
            if done["revoked"]:
                print(f"revoked the key for connection {done['connection']} — calls with it are refused from the next request")
            else:
                print(f"connection {done['connection']} has no key")
            return 0
        made = connection_keys.issue(args.id) if args.key_cmd == "issue" else connection_keys.rotate(args.id)
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    except (OSError, TimeoutError):
        # 저장소를 못 쓰거나 락을 못 잡았다 — 경로 · 시스템 문장은 싣지 않는다(열쇠는 아직 어디에도 나가지 않았다)
        _eprint("✗ Could not update the connection key store — check the data folder and try again")
        return 2
    print(made["key"])
    if args.key_cmd == "issue":
        print(f"Issued a key for connection {made['connection']}. Nabla keeps only its hash, so this is the only time it is shown.",
              file=sys.stderr)
    else:
        print(f"Rotated the key for connection {made['connection']}; the previous key is refused from the next request. "
              "This is the only time the new key is shown.", file=sys.stderr)
    print("Save it to a file only you can read and pass that file with --key-file; never put the key on a command line.",
          file=sys.stderr)
    return 0


# ── Personal agent(hub08-personal-agents) — 서버 없이 데이터 뿌리의 `inbox/personal/` 을 읽고 쓴다 ───────────
def _personal_line(doc: dict[str, Any]) -> str:
    duties = doc.get("duties") or []
    noun = "duty" if len(duties) == 1 else "duties"
    runtime = f" · runtime {doc['runtime_agent']}" if doc.get("runtime_agent") else ""
    return f"{doc.get('id')}  {doc.get('name')}\n  {doc.get('service')} · connection {doc.get('connection')} · {len(duties)} {noun}{runtime}"


def _cmd_personal_list(args) -> int:
    from backend import reports

    rows = reports.list_agents()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("No personal agents. Create a personal-agent connection (`nabla connections add <id> --kind personal`), "
              "then `nabla personal add <id> --name <name> --connection <id>`.")
        return 0
    print("\n".join(_personal_line(r) for r in rows))
    return 0


def _read_duties(path: str) -> list[Any]:
    """`--duties` 파일 — 담당 업무의 JSON 목록(또는 `{"duties": [...]}`). Windows 의 BOM 이 붙은 UTF-8 도 읽는다. 내용은 되비추지 않는다."""
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except OSError:
        raise ValueError("the duties file could not be read") from None
    except ValueError:
        raise ValueError("the duties file is not valid JSON (a list of duties)") from None
    if isinstance(data, dict) and set(data) == {"duties"}:
        data = data["duties"]
    if not isinstance(data, list):
        raise ValueError("the duties file must hold a list of duties")
    return data


def _cmd_personal_add(args) -> int:
    from backend import reports, tasks

    try:
        duties = _read_duties(args.duties) if args.duties else []
    except ValueError as exc:
        _eprint(f"✗ {exc}")
        return 2
    try:
        doc = reports.put_agent(args.id, {"name": args.name, "service": args.service, "connection": args.connection,
                                          "duties": duties, "runtime_agent": args.runtime_agent}, now=reports.utc_now(), create_only=True)
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    print("added personal agent " + _personal_line(doc))
    print(f"Next: nabla personal setup {doc['id']}  (the text to paste into {doc.get('service')})")
    return 0


def _cmd_personal_remove(args) -> int:
    """`nabla personal remove <id>`(D634) - 등록을 지우고 그 연결을 철회한다. 받은 보고는 Inbox 에 남는다. 서버 없이 자기 `NABLA_ROOT` 의 파일을 쓴다(`add` 와 같다)."""
    from backend import reports, tasks

    try:
        done = reports.remove_agent(args.id)
    except tasks.NotFound as exc:
        _eprint(f"✗ {exc}. See `nabla personal list` for the personal agents in this data folder")
        return 2
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    except (OSError, TimeoutError):
        # 저장소를 못 쓰거나 락을 못 잡았다 - 경로 · 시스템 문장은 싣지 않는다(`connections set` 과 같다)
        _eprint("✗ Could not remove the personal agent - check the data folder and try again")
        return 2
    revoked = f" and revoked connection {done['connection']}" if done["connection_revoked"] else ""
    print(f"removed personal agent {done['personal_agent']}{revoked} — its reports stay in the Inbox")
    return 0


def _cmd_personal_setup(args) -> int:
    from backend import reports, tasks

    try:
        out = reports.setup_for(args.id, now=reports.utc_now())
    except tasks.TaskError as exc:
        _eprint(f"✗ {exc}")
        return 2
    try:  # 붙여 넣을 글이라 UTF-8 로 — 담당 업무에 한국어가 있어도 콘솔 코드페이지에 깨지지 않게
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    print(out["text"], end="")
    return 0


# 프로젝트(WS1) — 서브파서를 만드는 동안 저장소를 읽지 않는다.
def _project_line(doc: dict[str, Any]) -> str:
    hidden = " (hidden)" if doc.get("hidden") else ""
    paths = "\n  ".join(str(clone["path"]) for clone in doc.get("clones", []))
    return f"{doc['project_id']}  {doc['name']}{hidden}\n  {doc['project_key']}" + (f"\n  {paths}" if paths else "")


def _cmd_studio_skills(args) -> int:
    from pydantic import ValidationError
    from backend import skill_hub, skill_origin, studio_tools

    hub = studio_tools if getattr(args, "studio_tools", False) else skill_hub

    try:
        if args.skills_cmd == "list":
            result = hub.listing(args.query)
        elif args.skills_cmd == "get":
            result = hub.read(args.id)
        elif args.skills_cmd == "call":
            given = dict(pair.partition("=")[::2] for pair in args.arg)
            given |= {name: Path(path).read_text(encoding="utf-8") for name, _, path in (pair.partition("=") for pair in args.file)}
            answer = studio_tools.call(args.id, studio_tools.ToolCall(arguments=given), allow_decision=True)["output"]
            print(json.dumps(answer, ensure_ascii=False) if isinstance(answer, dict) else answer)
            return 0
        elif args.skills_cmd == "try":
            draft = studio_tools.ToolTry.model_validate_json(Path(args.file).read_text(encoding="utf-8"))
            if draft.operation != "decision":
                raise ValueError("Only decision drafts are supported")
            result = studio_tools.attempt(draft)
        else:
            data = json.loads(Path(args.file).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected a library item as JSON")
            saved = hub.save_payload(data, skill_origin.Author("user", "cli"))
            result = saved if hub is studio_tools else skill_hub.card(saved)
    except KeyError:
        _eprint("Library item not found")
        return 1
    except ValidationError:
        _eprint("Check the library fields and baseVersion for edits")
        return 2
    except (OSError, ValueError) as exc:
        _eprint(str(exc) if args.skills_cmd == "call" else f"Could not access library item: {exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_skills_proposals(args) -> int:
    from backend import skill_proposals

    try:
        if args.proposal_id:
            doc = skill_proposals.get_proposal(args.proposal_id)
            if doc is None:
                _eprint(f"✗ skill proposal not found: {args.proposal_id}")
                return 1
            if args.json:
                print(json.dumps(doc, ensure_ascii=False, indent=2))
            else:
                print(f"{doc['id']}  {doc['status']}  skill={doc['skill']['name']}  evals={doc['evals_defined']}  hash={doc['proposal_hash'][:12]}")
            return 0
        out = skill_proposals.list_proposals(status=args.status, limit=args.limit)
    except skill_proposals.SkillProposalError as exc:
        _eprint(f"✗ {exc}")
        return 2
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    rows = out["proposals"]
    if not rows:
        print("No skill proposals.")
        return 0
    for doc in rows:
        print(f"{doc['id']}  {doc['status']}  skill={doc['skill']['name']}  evals={doc['evals_defined']}  hash={doc['proposal_hash'][:12]}")
    return 0


def _cmd_skills_propose(args) -> int:
    from backend import skill_proposals

    path = Path(args.file)
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _eprint(f"✗ could not read proposal JSON {path}: {exc}")
        return 2
    try:
        doc = skill_proposals.create_proposal(body, source={"surface": "cli"})
    except skill_proposals.SkillProposalError as exc:
        _eprint(f"✗ {exc}")
        return 2
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(
            f"Proposed {doc['id']} (status={doc['status']}, skill={doc['skill']['name']}, "
            f"evals={doc['evals_defined']}, evals_executed={doc['evals_executed']}). "
            f"Review and approve in Nabla Studio › Skills (browser session; API: {doc['approval_route']})."
        )
    return 0


def _cmd_skills_eval_run(args) -> int:
    from backend import skill_eval_runner

    path = Path(args.file)
    try:
        raw = skill_eval_runner.parse_strict_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        _eprint(f"✗ could not read fixture JSON {path}: {exc}")
        return 2
    if isinstance(raw, list):
        body = {"eval_ids": list(args.eval_ids or []), "fixtures": raw}
    elif isinstance(raw, dict):
        body = dict(raw)
        if args.eval_ids:
            body["eval_ids"] = list(args.eval_ids)
    else:
        _eprint("✗ fixture JSON must be an object {eval_ids, fixtures} or a list of fixtures")
        return 2
    try:
        record = skill_eval_runner.run_fixture_eval(args.skill, body)
    except skill_eval_runner.SkillEvalRunError as exc:
        _eprint(f"✗ {exc}")
        return 2
    if args.json:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        print(
            f"{record['run_id']}  status={record['overall_status']}  mode={record['execution_mode']}  "
            f"real_model={record['real_model']}  executed={record['evals_executed']}/{record['evals_defined']}  "
            f"skipped_requires_model={record['evals_skipped_requires_model']}"
        )
    return skill_eval_runner.CLI_EXIT_CODES.get(record["overall_status"], 2)


def _cmd_skills_eval_runs(args) -> int:
    from backend import skill_eval_runner

    try:
        if args.run_id:
            doc = skill_eval_runner.get_run(args.skill, args.run_id)
            if doc is None:
                _eprint(f"✗ skill eval run not found: {args.run_id}")
                return 1
            if args.json:
                print(json.dumps(doc, ensure_ascii=False, indent=2))
            else:
                print(f"{doc['run_id']}  status={doc['overall_status']}  mode={doc['execution_mode']}")
            return 0
        out = skill_eval_runner.list_runs(args.skill, limit=args.limit)
    except skill_eval_runner.SkillEvalRunError as exc:
        _eprint(f"✗ {exc}")
        return 2
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    rows = out["runs"]
    if not rows:
        print("No skill eval runs.")
        return 0
    for row in rows:
        print(f"{row['run_id']}  status={row['overall_status']}  mode={row['execution_mode']}  executed={row['evals_executed']}/{row['evals_defined']}")
    return 0


def _cmd_projects_list(args) -> int:
    from backend import projects

    try:
        rows = projects.list_projects(include_hidden=args.all)
    except (ValueError, OSError) as exc:
        _eprint(f"✗ Could not list projects: {exc}")
        return 2
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif rows:
        print("\n".join(_project_line(row) for row in rows))
    else:
        print("No projects. Register one with `nabla projects add <path>`.")
    return 0


def _read_project_setup(path: str) -> list[Any]:
    """사람이 지정한 준비 명령 목록만 읽는다. 자격 파일과 그쪽을 가리키는 링크는 열지 않고, 내용은 오류에 싣지 않는다."""
    from backend import safepath

    # 경로 해석만으로도 SMB 인증이 나갈 수 있어 UNC·WSL은 resolve 전에 막는다.
    if safepath.network_path(str(path)):
        raise ValueError("the setup file must be a local JSON file")
    try:
        source = Path(path).expanduser()
    except (ValueError, OSError, RuntimeError):
        raise ValueError("the setup file could not be read") from None

    def check(candidate: Path) -> None:
        if safepath.network_path(str(candidate)):
            raise ValueError("the setup file must be a local JSON file")
        parts = [part.lower() for part in candidate.parts]
        sensitive = any(part.startswith((".env", ".claude", ".codex", ".ssh", ".aws", ".azure", ".gemini", ".grok"))
                        for part in parts)
        sensitive = sensitive or any(parts[i:i + 2] == [".config", "gcloud"] for i in range(len(parts) - 1))
        sensitive = sensitive or candidate.stem.lower().startswith(("auth", "credential", "token", "secret"))
        if sensitive or candidate.suffix.lower() != ".json":
            raise ValueError("the setup file must be a JSON file outside credential locations")

    check(source)
    try:
        resolved = source.resolve()
    except (ValueError, OSError, RuntimeError):
        raise ValueError("the setup file could not be read") from None
    check(resolved)
    try:
        with resolved.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except OSError:
        raise ValueError("the setup file could not be read") from None
    except (ValueError, UnicodeError):
        raise ValueError("the setup file is not valid UTF-8 JSON") from None
    if not isinstance(data, list):
        raise ValueError("the setup file must hold a list of setup steps")
    return data


def _cmd_projects_add(args) -> int:
    from backend import projects

    try:
        setup = _read_project_setup(args.setup_json) if args.setup_json else None
        doc = projects.add_project(args.path, name=args.name, default_branch=args.default_branch,
                                   worktree_root=args.worktree_root, setup=setup)
    except (ValueError, OSError) as exc:
        _eprint(f"✗ Could not add project: {exc}")
        return 2
    print(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else "Added project " + _project_line(doc))
    return 0


def _cmd_projects_show(args) -> int:
    from backend import projects

    try:
        doc = projects.get_project(args.project)
    except (ValueError, OSError) as exc:
        _eprint(f"✗ Could not show project: {exc}")
        return 2
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(_project_line(doc))
        print(f"  Default branch: {doc.get('default_branch') or 'automatic'}")
        print(f"  Worktree root: {doc.get('worktree_root') or 'next to each clone'}")
        print(f"  Setup steps: {len(doc.get('setup') or [])}")
    return 0


def _worktree_line(doc: dict[str, Any]) -> str:
    setup = (doc.get("setup") or {}).get("status", "unknown")
    branch = doc.get("branch") or "detached"
    return (f"{doc['worktree_id']}  {doc.get('state', 'unknown')}  {branch}  setup={setup}"
            f"\n  {doc['path']}")


def _removed_line(doc: dict[str, Any]) -> str:
    branch = doc.get("branch")
    if not branch:
        done = f"Removed {doc['worktree_id']} (detached)"
    elif doc.get("branch_deleted"):
        done = f"Removed {doc['worktree_id']} and its branch {branch}"
    else:
        done = f"Removed {doc['worktree_id']}; its branch {branch} was not deleted"
    return f"{done}\n  {doc['path']}"


def _cmd_worktrees(args) -> int:
    """프로젝트 작업 공간을 준비하고, 잃을 것이 없을 때 지운다(WP21). 팀 실행이나 세션 시작은 별도의 소비자가 맡는다."""
    from backend import worktrees

    def progress(event):
        if not args.json:
            _eprint(f"{event['stage']}: {event['status']}")

    try:
        if args.worktrees_cmd == "list":
            out = worktrees.list_worktrees(args.project)
        elif args.worktrees_cmd == "create":
            out = worktrees.create_worktree(args.project, branch=args.branch, base=args.base,
                                            detached=args.detached, clone=args.clone, progress=progress)
        elif args.worktrees_cmd == "remove":
            out = worktrees.remove_worktree(args.worktree_id)
        else:
            out = worktrees.retry_setup(args.worktree_id, progress=progress)
    except (ValueError, OSError) as exc:
        _eprint(f"✗ Could not {args.worktrees_cmd} worktrees: {exc}")
        if getattr(exc, "worktree_id", None):
            _eprint(f"Worktree retained: {exc.worktree_id}")
        return 2
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.worktrees_cmd == "remove":
        print(_removed_line(out))
    elif isinstance(out, list):
        print("\n".join(_worktree_line(row) for row in out) if out else "No project worktrees.")
    else:
        print(_worktree_line(out))
    for row in out if isinstance(out, list) else [out]:
        for warning in row.get("warnings", []):
            _eprint(f"Warning: {warning}")
    return 0


def _profile_summary(doc: dict[str, Any]) -> str:
    base = doc.get("base") or {}
    st = doc.get("status") or {}
    cap = doc.get("capacity") or {}
    caps = doc.get("capabilities") or {}
    persona = doc.get("persona") or {}
    models = doc.get("models") or []
    first_model = models[0] if models and isinstance(models[0], dict) else {}
    model_label = " · ".join(str(p) for p in (first_model.get("model"), first_model.get("submodel")) if p) or "none"
    avail_label = "available" if st.get("available") else "unavailable"
    parts = [
        f"{doc.get('agent_id')}  {doc.get('name')} ({avail_label}: {st.get('reason')})",
        f"  runtime {base.get('runtime')} · adapter {base.get('adapter')} · model {model_label}",
        f"  capacity {cap.get('state')} · pool {cap.get('pool_group')}",
        f"  mcp {caps.get('mcp_selected')} · permission {caps.get('permission')}",
    ]
    if persona.get("summary"):
        parts.append(f"  summary: {persona['summary']}")
    return "\n".join(parts)


def _cmd_agents_profile(args) -> int:
    if args.audience == "owner" and not _interactive():
        _eprint("✗ --audience owner requires an interactive terminal")
        return 2
    from backend import agent_profiles

    try:
        raw = agent_profiles.build(args.id)
    except KeyError:
        _eprint(f"✗ agent not found: {args.id}")
        return 2
    projected = agent_profiles.project(raw, args.audience)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    if args.json:
        print(json.dumps(projected, ensure_ascii=False, indent=2))
        return 0
    print(_profile_summary(projected))
    return 0


def _cmd_agents_export(args) -> int:
    if args.audience == "owner" and not _interactive():
        _eprint("✗ --audience owner requires an interactive terminal")
        return 2
    from backend import agent_profiles

    doc = agent_profiles.export_doc(args.audience)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0


def _cmd_agents_identity_list(args) -> int:
    from backend import nostr_identity_cli

    return nostr_identity_cli.cmd_list(args)


def _cmd_agents_identity_show(args) -> int:
    from backend import nostr_identity_cli

    return nostr_identity_cli.cmd_show(args)


def _resolve_team_id(ref: str) -> str:
    """팀 id 나 저장된 이름으로 팀 id 를 찾는다. 못 찾으면 KeyError, 이름이 겹치면 ValueError."""
    raw = ref.strip()
    if not raw:
        raise KeyError(ref)
    if storage.get_structure(raw) is not None:
        return raw
    entries = storage._load_all_structures()
    exact = [
        tid for tid, item in entries.items()
        if isinstance((item.get("struct") or {}).get("meta"), dict)
        and str(item["struct"]["meta"].get("name") or "").strip() == raw
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(f"more than one team is named '{raw}'; use the team id ({', '.join(sorted(exact))})")
    folded = raw.casefold()
    ci = [
        tid for tid, item in entries.items()
        if isinstance((item.get("struct") or {}).get("meta"), dict)
        and str(item["struct"]["meta"].get("name") or "").strip().casefold() == folded
    ]
    if len(ci) == 1:
        return ci[0]
    if len(ci) > 1:
        raise ValueError(f"more than one team matches '{raw}'; use the team id ({', '.join(sorted(ci))})")
    raise KeyError(ref)


def _format_team_review(doc: dict[str, Any]) -> str:
    period_id = (doc.get("period") or {}).get("id") or "7d"
    days = "last 30 days" if period_id == "30d" else "last 7 days"
    name = (doc.get("team") or {}).get("name") or (doc.get("team") or {}).get("id") or "Team"
    now = doc.get("now") or {}
    before = doc.get("before") if isinstance(doc.get("before"), dict) else None

    lines = [f"{name}, {days}"]
    body: list[str] = []

    prs = now.get("pull_requests")
    if prs is not None:
        b_prs = before.get("pull_requests") if before else None
        tail = f" ({b_prs} before)" if b_prs is not None else ""
        body.append(f"  {'Pull requests merged':<22}{prs}{tail}")

    hours = now.get("hours")
    if hours is not None and (now.get("turns") or 0) > 0:
        b_hours = before.get("hours") if before else None
        tail = f" ({b_hours:.1f} h before)" if b_hours is not None else ""
        body.append(f"  {'Time worked':<22}{hours:.1f} h{tail}")

    rounds = now.get("rounds")
    if isinstance(rounds, dict):
        started = rounds.get("started", 0)
        quiet = rounds.get("quiet")
        text = f"{started}, {quiet} found nothing" if quiet is not None else str(started)
        b_rounds = before.get("rounds") if before and isinstance(before.get("rounds"), dict) else None
        if b_rounds is not None and b_rounds.get("started") is not None:
            text += f" ({b_rounds['started']} before)"
        body.append(f"  {'Rounds':<22}{text}")

    active_people = [p for p in (now.get("people") or []) if isinstance(p, dict) and (p.get("turns") or 0) > 0][:5]
    if active_people:
        has_tokens = (now.get("tokens") or 0) > 0
        parts = [
            f"{p.get('name')} {int(round(float(p.get('share') or 0) * 100))}%"
            if has_tokens
            else f"{p.get('name')} {p.get('turns')} turns"
            for p in active_people
        ]
        body.append(f"  {'Work':<22}{', '.join(parts)}")

    changes = doc.get("changes") or []
    if changes:
        body.append("  Suggested changes")
        for change in changes:
            body.append(f"    {change.get('title')}: {change.get('fact')}")

    if not body:
        body.append("  No activity in this period.")
    lines.extend(body)
    return "\n".join(lines)


def _cmd_teams_review(args) -> int:
    from backend import team_review

    try:
        team_id = _resolve_team_id(args.team)
        doc = team_review.review(team_id, period=args.period)
    except KeyError:
        _eprint(f"✗ team not found: {args.team}")
        return 2
    except ValueError as exc:
        _eprint(f"✗ {exc}")
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    print(_format_team_review(doc))
    return 0


def _route_summary(doc: dict[str, Any]) -> str:
    action = doc.get("action") or "none"
    choice = doc.get("choice") or {}
    wfr = doc.get("wait_for_reset") or {}
    lines = [
        f"route {doc.get('route_id')} · task_kind={doc.get('task_kind')} · prefer={doc.get('preference')} · action={action}",
    ]
    if action == "wait_for_reset":
        lines.append(
            f"  wait_for_reset: {wfr.get('agent_id')} ({wfr.get('submodel')}) resets at {wfr.get('resets_at')} "
            f"({wfr.get('wait_seconds')}s)"
        )
    elif choice:
        lines.append(
            f"  choice: {choice.get('agent_id')} · model {choice.get('submodel') or choice.get('model')} "
            f"· effort {choice.get('effort')} · {choice.get('metric')}={choice.get('score')} ({choice.get('source')})"
        )
    else:
        lines.append("  choice: none")
    if doc.get("reason"):
        lines.append(f"  why: {doc['reason']}")
    if rule := doc.get("standard"):
        trust = ", ".join(f"{name} {(grade or {}).get('grade') or 'unknown'}" for name, grade in rule["trust"].items())
        lines.append(f"  standard: {rule['stakes']}, good enough within {rule['enough_within']:g} points · public tests to {rule['as_of']} · trust: {trust}")
        if ahead := rule.get("stronger_elsewhere"):
            lines.append(f"  not connected here: {ahead['name']} is {ahead['points']:g} points stronger")
    return "\n".join(lines)


def _cmd_route(args) -> int:
    if args.audience == "owner" and not _interactive():
        _eprint("✗ --audience owner requires an interactive terminal")
        return 2
    from backend import assignment

    task_kind = args.task_kind_opt or args.task_kind_pos or "general"
    try:
        doc = assignment.recommend_route(
            task_kind=task_kind,
            prefer=args.prefer,
            audience=args.audience,
            agent_id=args.agent_id,
            model=args.model,
            effort=args.effort,
            other_work_blocked=bool(args.other_work_blocked),
            fields=args.fields,
            stakes=args.stakes,
        )
    except ValueError as exc:
        _eprint(f"✗ {exc}")
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    print(_route_summary(doc))
    return 0


def _cmd_events(args) -> int:
    from backend.tracking_cli import run

    return run(args)


def _cmd_trace(args) -> int:
    # Chat 턴의 작업 기록(D588) — HTTP 라우트와 같은 함수 · 같은 JSON(`backend/trace_cli.py`)
    from backend.trace_cli import run

    return run(args)


def _add_token(sub: argparse._SubParsersAction) -> None:
    ptoken = sub.add_parser("token", help="show the local API access token")
    mode = ptoken.add_mutually_exclusive_group()
    mode.add_argument("--url", action="store_true", help="print a browser sign-in link")
    mode.add_argument("--path", action="store_true", help="print the token file path")
    ptoken.add_argument("--web", metavar="URL", help="web origin for --url (default NABLA_WEB_URL or localhost:5173)")
    ptoken.add_argument("--rotate", action="store_true", help="replace the file token and sign out all browser sessions")
    ptoken.set_defaults(fn=_cmd_token)


def _add_run(sub: argparse._SubParsersAction) -> None:
    pr = sub.add_parser("run", help="run a saved team on a task")
    pr.add_argument("structure", metavar="team", help="team id, or the path to a team JSON file")
    pr.add_argument("query", metavar="task", help="what the team should do")
    _run_flags(pr)
    pr.set_defaults(fn=_cmd_run)


def _run_flags(pr: argparse.ArgumentParser) -> None:
    """run 을 시작하는 명령(`run` · `swarm run`)이 같이 받는 플래그."""
    pr.add_argument("--workspace", metavar="PATH", help="git repository the team works in")
    pr.add_argument("--no-branch", action="store_true", help="work on the current branch instead of creating a run branch")
    pr.add_argument("--plan", action="store_true", help="plan only: no edits and no execution (same as --permission plan)")
    pr.add_argument("--permission", choices=("full", "edits", "plan", "research"),
                    help="full (default; or the team's policy.permission) · edits: file edits only, sandbox kept · "
                         "plan: read-only, plans only · research: read-only, investigates and delivers findings")
    pr.add_argument("--network", action=argparse.BooleanOptionalAction, default=None,
                    help="allow (--network) or deny (--no-network) web search and page reads for every node that does not set "
                         "its own `network`; without either, the team's policy.network applies, and a research run denies it")
    pr.add_argument("--json", action="store_true", help="print the full run record (JSON) to stdout")
    pr.add_argument("--mock", action="store_true", help="use mock agents (no tokens spent)")
    pr.add_argument("--auto-approve", action="store_true",
                    help="approve human gates automatically (only in approval policy None)")


def _add_swarm(sub: argparse._SubParsersAction) -> None:
    # 스웜(D765) - 큰 일 하나를 많은 에이전트에게 나눠 맡긴다. 무거운 모듈은 실행할 때만 읽는다
    from backend import swarm_cli

    swarm_cli.add_parsers(sub, _run_flags)


def _add_evals(sub: argparse._SubParsersAction) -> None:
    # 평가(D806) - 에이전트에게 문제를 주고 채점해 다른 설정과 견준다. 그 모듈도 머리에서 표준 라이브러리만 읽는다
    from backend import eval_cli

    eval_cli.add_parsers(sub)


def _add_list(sub: argparse._SubParsersAction) -> None:
    pl = sub.add_parser("list", help="saved teams")
    pl.set_defaults(fn=_cmd_list)


def _add_runs(sub: argparse._SubParsersAction) -> None:
    pn = sub.add_parser("runs", help="run history")
    pn.add_argument("--last", type=int, default=15, metavar="N", help="how many recent runs to show (default 15)")
    pn.add_argument("--total", action="store_true", help="total calls, tokens and cost across all runs")
    pn.set_defaults(fn=_cmd_runs)


def _add_tasks(sub: argparse._SubParsersAction) -> None:
    # Tasks 보드(D590 · D597) — 화면과 같은 REST 를 로컬 토큰으로 부른다. 파서는 `task_board_cli.add_parsers` 하나이고 `python -m backend.task_board_cli` 도
    # 같은 것을 쓴다. 그 모듈은 머리에서 표준 라이브러리만 읽어, 서브파서를 만들 때 HTTP(`cli_api`) · 보드 모듈을 읽지 않는다(G11 - 실행할 때 `main` 이 읽는다)
    from backend import task_board_cli

    task_board_cli.add_parsers(sub)


def _add_memory(sub: argparse._SubParsersAction) -> None:
    # 기억 그래프(D716) — 같은 REST 를 로컬 토큰으로 부른다. 그 모듈도 머리에서 표준 라이브러리만 읽는다(G11)
    from backend.memory import graph_cli as memory_graph_cli

    memory_graph_cli.add_parsers(sub)


def _add_handoffs(sub: argparse._SubParsersAction) -> None:
    # 구조화 인수인계 · 원클릭 재개 패키지 · 체크포인트 · 침묵 감지(Persistent Agent v2 Phase 4, G11)
    from backend import handoff_cli

    handoff_cli.add_parsers(sub)


def _add_trust(sub: argparse._SubParsersAction) -> None:
    # 같은 주인의 믿는 에이전트 정책(D741) — 자동 인계 · 짝 없는 메시지 켜고 끄기. 그 모듈도 머리에서 표준 라이브러리만 읽는다(G11)
    from backend import trust_cli

    trust_cli.add_parsers(sub)


def _add_events(sub: argparse._SubParsersAction) -> None:
    pevents = sub.add_parser("events", help="read the local agent events ledger without the server")
    pevents.add_argument("--agent", dest="agent_id", metavar="ID", help="filter by registered agent")
    pevents.add_argument("--task", metavar="ID", help="filter by explicit or implicit task id")
    pevents.add_argument("--session", metavar="KEY", help="filter by chat:, run: or term: session key")
    pevents.add_argument("--kind", metavar="K", help="event kind, legacy alias or kind group")
    pevents.add_argument("--since", metavar="DATE", help="UTC date or ISO timestamp (inclusive)")
    pevents.add_argument("--limit", type=int, default=100, metavar="N", help="initial rows, from 1 to 500 (default 100)")
    pevents.add_argument("--json", action="store_true", help="print events and a cursor; with --follow, print JSON lines")
    pevents.add_argument("--follow", action="store_true", help="keep reading appended events; Ctrl-C stops")
    pevents.set_defaults(fn=_cmd_events)


def _add_trace(sub: argparse._SubParsersAction) -> None:
    ptrace = sub.add_parser("trace", help="show a chat turn's steps with their times, or a chat's turns (no server needed)")
    ptrace.add_argument("run_id", nargs="?", metavar="RUN", help="run id of one turn (the answer's Open in Runs id)")
    ptrace.add_argument("--session", metavar="ID", help="list the turns of one chat instead")
    ptrace.add_argument("--node", metavar="ID", help="only this node of the run")
    ptrace.add_argument("--limit", type=int, default=20, metavar="N", help="turns to list with --session, from 1 to 100 (default 20)")
    ptrace.add_argument("--before", type=int, metavar="TURN", help="with --session, list the turns before this turn number")
    ptrace.add_argument("--json", action="store_true", help="print the same JSON as the HTTP API")
    ptrace.set_defaults(fn=_cmd_trace)


def _add_rate(sub: argparse._SubParsersAction) -> None:
    pt = sub.add_parser("rate", help="rate a run (1-5)")
    pt.add_argument("run_id")
    pt.add_argument("rating", type=int, choices=range(1, 6))
    pt.add_argument("comment", nargs="?", default=None, help="optional note")
    pt.set_defaults(fn=_cmd_rate)


def _add_resume(sub: argparse._SubParsersAction) -> None:
    ps = sub.add_parser("resume", help="resume a stopped or failed run from its checkpoint")
    ps.add_argument("run_id")
    ps.add_argument("--json", action="store_true", help="print the full run record (JSON) to stdout")
    ps.add_argument("--mock", action="store_true", help="use mock agents (no tokens spent)")
    ps.add_argument("--auto-approve", action="store_true",
                    help="approve human gates automatically (only in approval policy None)")
    ps.set_defaults(fn=_cmd_resume)


def _add_mcp(sub: argparse._SubParsersAction) -> None:
    # 위임(hub02-task-core) — 서브파서를 만들 때 MCP · httpx · Task 모듈을 읽지 않는다(G11). 실행할 때만 지연 import 한다.
    # 공통 인자는 `task_server.add_arguments` 와 같다(`--agent-session` 포함). call의 옵션은 앞뒤 어디에 놓아도 같은 값이다.
    # `--agent-session` 은 Nabla 가 띄운 에이전트의 stdio 기억 다리 전용이라 call 과 함께 쓰지 않는다.
    pm = sub.add_parser("mcp", help="serve Nabla's tools over stdio, loopback HTTP or the remote gateway for cloud agents, or call one tool once "
                                    "(the Nabla server must be running)")
    pm.add_argument("--connection", metavar="ID",
                    help="the Nabla connection this client acts as (required unless --agent-session; create it with "
                         "`nabla connections add`)")
    pm.add_argument("--agent-session", action="store_true",
                    help="serve only the memory tools to an agent Nabla started, with the memory key in NABLA_MEMORY_KEY")
    pm.add_argument("--server", default="http://127.0.0.1:8000", metavar="URL",
                    help="running Nabla API (HTTP loopback only, default %(default)s)")
    pm.add_argument("--token-file", metavar="PATH", help="read the API token from this file (NABLA_API_TOKEN wins)")
    pm.add_argument("--key-file", metavar="PATH",
                    help="read this connection's key from this file instead of the API token "
                         "(issue one with `nabla connections key issue`)")
    pm.set_defaults(fn=_cmd_mcp)
    msub = pm.add_subparsers(dest="mcp_command")
    mc = msub.add_parser("call", help="call one MCP tool once and print its JSON result",
                        formatter_class=argparse.RawDescriptionHelpFormatter,
                        epilog="""Call one tool through the running Nabla server under this connection's permissions.
Common options may appear before or after `call`. --json-file must contain a
UTF-8 JSON object (BOM accepted); omit it to send {}.

Exit codes:
  0  One tool-result JSON object on stdout.
  1  A tool-error JSON object on stdout (including transport failures).
  2  A file or configuration error on stderr.

There are no automatic retries. For a report with status submission_unknown,
retry the same file with the same report_key; do not invent a new key.
With --key-file, only that connection's key is sent (the API token is not read)
and Nabla accepts it for that connection alone. Without it, tokens are read from
NABLA_API_TOKEN, --token-file, or NABLA_ROOT/config/api-token, in that order, and
work for any connection ID. Never put a token or key value on the command line.""")
    mc.add_argument("tool", metavar="TOOL", help="the MCP tool name, for example submit_report or get_duties")
    mc.add_argument("--connection", default=argparse.SUPPRESS, metavar="ID",
                    help="the Nabla connection this call acts as (required)")
    mc.add_argument("--server", default=argparse.SUPPRESS, metavar="URL",
                    help="running Nabla API (HTTP loopback only, default http://127.0.0.1:8000)")
    mc.add_argument("--token-file", default=argparse.SUPPRESS, metavar="PATH",
                    help="read the API token from this file (NABLA_API_TOKEN wins)")
    mc.add_argument("--key-file", default=argparse.SUPPRESS, metavar="PATH",
                    help="read this connection's key from this file instead of the API token "
                         "(issue one with `nabla connections key issue`)")
    mc.add_argument("--json-file", metavar="PATH", help="UTF-8 JSON object with tool arguments (default: {})")
    mg = msub.add_parser("guide", help="print the nabla_orchestration discovery stub or guide text")
    mg.add_argument("--stub", action="store_true",
                    help="print the short discovery text to paste into an external agent's skill folder (nabla-orchestration/SKILL.md) or instructions")
    mg.add_argument("--name", default="orchestration", metavar="NAME",
                    help="guide name (default: orchestration)")
    mg.add_argument("--reference", metavar="REF",
                    help="optional reference chapter (routing, modes, delegation, review, recovery)")
    mg.add_argument("--json", action="store_true", help="print the guide payload (JSON) to stdout")
    # loopback Streamable HTTP(D471) — 인자는 `http_transport.add_arguments` 와 같다(기본값을 이 파일에 적는 까닭: 파서를 지을 때 그 모듈을 읽지 않는다 — G11).
    # 열쇠는 요청마다 머리로 오므로 `--key-file` · `--token-file` · `--agent-session` 은 이 하위 명령과 함께 쓰지 않는다(아래 검증).
    mh = msub.add_parser("http", help="serve the same tools over loopback Streamable HTTP for an MCP client on this computer",
                         formatter_class=argparse.RawDescriptionHelpFormatter,
                         epilog="""Serve one connection's tools at http://127.0.0.1:<port>/mcp for an MCP client on
this computer. It listens on 127.0.0.1 or ::1 only and refuses any other
address, a Host or Origin that is not loopback, and requests that pass through
a proxy or tunnel. Every request needs this connection's key as
"Authorization: Bearer <key>" (or the X-Nabla-Connection-Key header); the API
token is never accepted. Nabla must be running: it decides what the key may do.""")
    mh.add_argument("--connection", default=argparse.SUPPRESS, metavar="ID",
                    help="the Nabla connection this endpoint acts for (required; create it with `nabla connections add`)")
    mh.add_argument("--host", default="127.0.0.1", metavar="ADDR",
                    help="127.0.0.1 (default) or ::1; nothing else is accepted")
    mh.add_argument("--port", type=int, default=8790, metavar="N",
                    help="port to listen on, 1024-65535 (default %(default)s)")
    mh.add_argument("--server", default=argparse.SUPPRESS, metavar="URL",
                    help="running Nabla API (HTTP loopback only, default http://127.0.0.1:8000)")
    # 원격 게이트웨이(D496) — 인자는 `remote_gateway.add_arguments` 와 같다(기본값을 이 파일에 적는 까닭은 위와 같다 — G11). 연결은 여럿을 받는 별개의 칸(`remote_connections`)이라
    # 위 `mcp --connection` 과 섞이지 않는다 - 그 자리에 준 연결은 아래 검증이 거절한다. 열쇠는 요청마다 머리로 오므로 `--key-file` · `--token-file` · `--agent-session` 도 함께 쓰지 않는다.
    mr = msub.add_parser("serve-remote", help="serve personal connections' tools to cloud agents at one public HTTPS name (off until you run it)",
                         formatter_class=argparse.RawDescriptionHelpFormatter,
                         epilog="""Serve personal connections' tools at http://127.0.0.1:<port>/mcp for cloud
agents that reach this computer at one public HTTPS name, such as mcp.nablanous.com,
through your HTTPS reverse proxy on this computer. Nothing is reachable from the
internet until that proxy forwards the name to this port. It listens on
127.0.0.1 only, serves /mcp plus explicitly enabled OAuth endpoints, and refuses any Host that is not the
--public-host name. Only personal connections with a tenant answer, and MCP requests need
a connection key or enabled OAuth access token as "Authorization: Bearer <key>"; the API token is never
accepted. Each --connection takes :read-only (the default), :read-write or
:tool,tool; delegation, terminal and destructive tools are never served. Failed
requests and each connection's requests are rate limited (429 with Retry-After).
Nabla must be running: it decides what a key may do.""")
    mr.add_argument("--public-host", required=True, metavar="NAME",
                    help="the public DNS name your HTTPS reverse proxy forwards to this gateway, for example mcp.nablanous.com; "
                         "requests with any other Host are refused and only connections with a tenant answer")
    mr.add_argument("--connection", action="append", required=True, dest="remote_connections", metavar="ID[:TOOLS]",
                    help="a personal connection with a tenant to serve (repeatable, at most 8); add :read-only (default), :read-write "
                         "or :tool,tool to choose its tools")
    mr.add_argument("--port", type=int, default=8443, metavar="N",
                    help="port on 127.0.0.1 that your HTTPS reverse proxy forwards to, 1024-65535 (default %(default)s)")
    mr.add_argument("--allow-origin", action="append", default=[], dest="allow_origins", metavar="ORIGIN",
                    help="an https origin whose browser requests are accepted (repeatable; default none)")
    mr.add_argument("--server", default=argparse.SUPPRESS, metavar="URL",
                    help="running Nabla API (HTTP loopback only, default http://127.0.0.1:8000)")
    mr.add_argument("--oauth-issuer", metavar="URL", help="enable OAuth; must be https://<public-host> exactly, for example https://mcp.nablanous.com")
    mr.add_argument("--oauth-user", action="append", default=[], dest="oauth_users", metavar="EMAIL=ID",
                    help="a person allowed to sign in with Google, and their own connection (repeatable; the connection must also be listed with --connection)")
    mr.add_argument("--tenant", action="append", default=[], dest="tenant_grants", metavar="TENANT=ID[,ID...]",
                    help="explicitly pin one or more listed --connection IDs to a shared tenant zone (repeatable; each connection at most once)")


def _add_connections(sub: argparse._SubParsersAction) -> None:
    pk = sub.add_parser("connections", help="who may delegate tasks to Nabla over MCP: list · add · set · revoke · key")
    ksub = pk.add_subparsers(dest="connections_cmd", required=True, metavar="{list,add,set,revoke,key}")
    kl = ksub.add_parser("list", help="show connections")
    kl.add_argument("--json", action="store_true", help="print the connection records (JSON) to stdout")
    kl.set_defaults(fn=_cmd_connections_list)
    ka = ksub.add_parser("add", help="create a connection. Its tasks wait for your approval in Nabla")
    ka.add_argument("id", help="1-64 lowercase letters, digits or hyphens")
    ka.add_argument("--kind", choices=("local", "service", "personal"), default="local",
                    help="local (default) · service · personal")
    ka.add_argument("--service", default="other", help="chat service name: chatgpt, claude, gemini or other (default)")
    # `tunnel` · `relay` 는 `tasks.TRANSPORTS` 와 같은 구현 없는 자리 표시 값이다(표시용 이름표일 뿐 값으로 갈라지는 코드가 없다) - 원격 길은 D553 게이트웨이가 맡는다
    ka.add_argument("--transport", choices=("stdio", "tunnel", "relay"), default="stdio", help="stdio (default)")
    ka.add_argument("--agent", action="append", default=[], metavar="ID", help="an agent this connection may use (repeatable)")
    ka.add_argument("--team", action="append", default=[], metavar="ID", help="a team this connection may use (repeatable)")
    ka.add_argument("--squad", dest="team", action=_LegacyFlag, replacement="--team", multiple=True, metavar="ID")       # 옛 이름(D501)
    ka.add_argument("--workspace-root", action="append", default=[], metavar="NAME=DIR",
                    help="tasks may work in git repositories inside this folder (repeatable). The chat service sees only "
                         "NAME (default: the folder name); without a root, only a scratch folder")
    ka.add_argument("--allow-all", action="store_true", dest="allow_all",
                    help="let your personal agent use every enabled agent, saved team and registered project on this computer, "
                         "also those you add later (only with --kind personal, without a tenant)")
    ka.add_argument("--max-permission", choices=("plan", "edits"), default="plan",
                    help="plan (default, read-only) · edits (may change files). full is never available")
    ka.add_argument("--auto-accept-plan", action="store_true",
                    help="save an old plan auto-accept rule, kept for compatibility. It does not skip your approval")
    ka.add_argument("--report", action="store_true",
                    help="turn on the report tools (only with --kind personal, where this is the default): the personal "
                         "agent behind this connection reports to Nabla. The --agent/--team/--workspace-root/--max-permission "
                         "scope then applies when a person delegates from its reports")
    ka.add_argument("--memory", choices=("none", "read", "write"),
                    help="set the memory tools (default write): none (off), read (memory_search, memory_read) or write (also memory_write, "
                         "memory_forget). The client sees its owner's personal memory and the memory of tasks it started")
    ka.add_argument("--tenant", metavar="NAME",
                    help="the person or team this connection belongs to (only with --kind personal; set here and it cannot change later). Its memory tools "
                         "then reach only that tenant's personal memory, and the public remote gateway (serve-remote) requires it")
    ka.add_argument("--library", action="store_true", help="allow read-only access to public skills and evals")
    ka.add_argument("--orchestrate", action="store_true",
                    help="turn on the orchestration tools (local only): get_agent_profile, recommend_route, get_system_load, get_guide")
    ka.add_argument("--team-drafts", action="store_true",
                    help="turn on the team draft tools (local or personal): list_teams, get_team, validate_team, save_team. "
                         "A personal connection also gets request_team_run, which asks you in the assistant's own chat "
                         "before a run starts")
    ka.add_argument("--squad-drafts", dest="team_drafts", action=_LegacyFlag, replacement="--team-drafts")                 # 옛 이름(D501)
    ka.add_argument("--apps-request", action="store_true",
                    help="turn on request_app_connect (only with --kind personal): the personal agent may ask a person to "
                         "connect an app to an agent in the teams it can see. Nothing connects until a person approves the "
                         "request in Nabla and signs in, and it cannot ask for itself")
    ka.add_argument("--routines", action="store_true",
                    help="turn on routine authoring tools (local or personal): list_routines, get_routine, create_routine, "
                         "update_routine. New routines are saved paused and appear in Nabla's Routines tab")
    ka.add_argument("--handoffs", action="store_true",
                    help="turn on structured handoff pack tools (local or personal): get_handoff_pack, submit_handoff, "
                         "respond_handoff. Packs are scoped to the connection's tenant and pull-only (never auto-executed)")
    ka.add_argument("--agent-tools", action="store_true", dest="agent_tools",
                    help="turn on agent tools (personal with a tenant): agents_list, agent_create, agent_invoke, pc_pair. "
                         "Lists and registers agents under the same person, hands them work, and pairs your computer (nothing runs on its own)")
    ka.add_argument("--threads", action="store_true",
                    help="turn on coding thread tools (local or personal): thread_agents, thread_list, thread_get, thread_start, thread_send, "
                         "thread_archive, thread_stop. The connection reads the Chat threads in its folders, and asks you in its own chat "
                         "before it opens or messages one. A personal agent can also manage a project when you tell it to: "
                         "project_manage, project_status, project_report, project_todos, project_todo_add")
    ka.add_argument("--research-scan", action="store_true",
                    help="a research connection (local only, stands alone, the ID must start with research-scan-): starts the "
                         "research-scan team read-only and reads its own scans through start_research_scan, get_research_scan "
                         "and list_research_scans. Its credential is the connection's own key (nabla connections key issue ID)")
    ka.set_defaults(fn=_cmd_connections_add)
    # 선택지를 `tasks.MEMORY_MODES` 에서 읽지 않고 적는다 - 서브파서를 만들 때 Task 모듈을 읽지 않는다(G11, 같은 값인지는 시험이 잰다)
    ks = ksub.add_parser("set", help="change the memory tools, chats, allowed agents or folders of an existing connection; nothing else about it changes",
                         description="Change the memory tools, chats, allowed agents or folders of an existing connection. Nothing else about it "
                                     "changes: its key, teams and other tools stay as they are.",
                         epilog="Like the other `nabla connections` commands, this writes to the data folder of its own NABLA_ROOT, "
                                "so use the same NABLA_ROOT as the running server.")
    ks.add_argument("id", help="the ID of an existing connection (see `nabla connections list`)")
    ks.add_argument("--memory", choices=("none", "read", "write"),
                    help="none turns the memory tools off · read turns on memory_search and memory_read · write also turns on "
                         "memory_write and memory_forget")
    ks.add_argument("--chat-operate", choices=("on", "off"),
                    help="on lets the connection start chats with its allowed agents and send them instructions: an assistant asks "
                         "you in its own chat first, any other app waits for your approval in Nabla · off stops new instructions "
                         "(local and personal connections)")
    ks.add_argument("--agent", action="append", dest="agents", metavar="ID",
                    help="add an agent the connection may use (repeatable; agents are only added here, never removed)")
    ks.add_argument("--workspace-root", action="append", dest="workspace_roots", metavar="NAME=PATH",
                    help="add a folder the connection may work in, as NAME=PATH or a path (repeatable; folders are only added here, "
                         "never removed)")
    ks.add_argument("--allow-all", action="store_true", dest="allow_all",
                    help="let your personal agent use every enabled agent, saved team and registered project on this computer, "
                         "also those you add later (personal connections without a tenant, and pc-home)")
    ks.add_argument("--messages", choices=("on", "off"),
                    help="on lets the connection use Nabla network: message the chats it runs and its message peers, and read its "
                         "inbox · off stops it (local and personal connections)")
    ks.add_argument("--message-peer", action="append", dest="message_peers", metavar="ID",
                    help="pair this connection with another so they can message each other and each other's chats (repeatable)")
    ks.add_argument("--remove-message-peer", action="append", dest="remove_message_peers", metavar="ID",
                    help="remove a message peer (repeatable)")
    ks.add_argument("--memory-context", action="append", dest="memory_contexts", metavar="KEY",
                    help="let the connection's MCP client read and write the memory of a team or project, as team:<team id> or "
                         "project:<project id> from nabla projects (repeatable; connections without a tenant)")
    ks.add_argument("--remove-memory-context", action="append", dest="remove_memory_contexts", metavar="KEY",
                    help="remove a team or project memory key from the connection (repeatable)")
    ks.add_argument("--dev-loop", choices=("on", "off"),
                    help="on lets the connection list Nabla's projects, add a folder or clone as a project and create worktrees in a "
                         "project over MCP (project_list, project_get, project_add, worktree_create) · off stops it (local and "
                         "personal connections)")
    ks.add_argument("--routines", choices=("on", "off"),
                    help="on lets the connection list, inspect, create and update Nabla routines over MCP "
                         "(list_routines, get_routine, create_routine, update_routine) · off stops it (local and personal connections)")
    ks.add_argument("--handoffs", choices=("on", "off"),
                    help="on lets the connection read, submit and answer structured handoff packs within its tenant over MCP "
                         "(get_handoff_pack, submit_handoff, respond_handoff) · off stops it (local and personal connections)")
    ks.add_argument("--agent-tools", choices=("on", "off"), dest="agent_tools",
                    help="on lets the connection list, register, hand work to and pair agents of the same person over MCP "
                         "(agents_list, agent_create, agent_invoke, pc_pair) · off stops it (personal connections)")
    ks.add_argument("--threads", choices=("on", "off"),
                    help="on lets the connection read the coding threads of its folders in Chat, open new ones and message them over MCP "
                         "· off stops it (local and personal connections)")
    ks.add_argument("--pa-auto-mode", choices=("on", "off"), dest="pa_auto_mode",
                    help="older form of --permission-tier: on is full_access, off is supervised_strict")
    ks.add_argument("--personal-assistant", choices=("on", "off"), dest="personal_assistant",
                    help="on classifies this connection as a personal assistant subject to pre-run confirmation and execution "
                         "disclosure · off exempts it")
    ks.add_argument("--permission-tier", choices=("supervised_strict", "supervised_session", "auto", "full_access"),
                    dest="permission_tier",
                    help="supervised_strict: the assistant asks its person in its own chat before it starts work (default) · "
                         "full_access: it does not ask. supervised_session and auto are older words for asking first")
    ks.add_argument("--account-label", dest="account_label", default=None,
                    help="optional label distinguishing multiple accounts of the same bot in Agent Hub (pass empty string to clear)")
    ks.set_defaults(fn=_cmd_connections_set)
    kr = ksub.add_parser("revoke", help="refuse every further call from a connection (running tasks keep running)")
    kr.add_argument("id")
    kr.set_defaults(fn=_cmd_connections_revoke)
    # 연결 열쇠(D201) — 서브파서를 만들 때 열쇠 · Task 모듈을 읽지 않는다(G11). 서버 없이 자기 NABLA_ROOT 의 파일을 쓴다
    kk = ksub.add_parser("key", help="issue, rotate or revoke a connection's own key (its value is shown once)")
    kksub = kk.add_subparsers(dest="key_cmd", required=True, metavar="{issue,rotate,revoke}")
    kki = kksub.add_parser("issue", help="create a key for a connection and print it once")
    kki.add_argument("id", help="the connection ID")
    kki.set_defaults(fn=_cmd_connections_key)
    kkr = kksub.add_parser("rotate", help="replace a connection's key and print the new one once; the old key stops working")
    kkr.add_argument("id", help="the connection ID")
    kkr.set_defaults(fn=_cmd_connections_key)
    kkv = kksub.add_parser("revoke", help="delete a connection's key; calls with it are refused from the next request")
    kkv.add_argument("id", help="the connection ID")
    kkv.set_defaults(fn=_cmd_connections_key)


def _add_personal(sub: argparse._SubParsersAction) -> None:
    # Personal agent(hub08) — 서브파서를 만들 때 Task · 보고 모듈을 읽지 않는다(G11). 서비스 목록은 아무것도 읽지 않는 `assistants` 의 것이다.
    from backend import assistants

    pp = sub.add_parser("personal", help="personal agents that report to Nabla: list · add · setup · remove")
    psub = pp.add_subparsers(dest="personal_cmd", required=True, metavar="{list,add,setup,remove}")
    pl2 = psub.add_parser("list", help="show personal agents")
    pl2.add_argument("--json", action="store_true", help="print the personal agent records (JSON) to stdout")
    pl2.set_defaults(fn=_cmd_personal_list)
    pa = psub.add_parser("add", help="register a personal agent on a personal-agent connection")
    pa.add_argument("id", help="1-64 lowercase letters, digits or hyphens")
    pa.add_argument("--name", required=True, help="a name to show in Nabla (up to 80 characters)")
    pa.add_argument("--service", choices=assistants.SERVICES, default="other",
                    help="where the agent runs (default other)")
    pa.add_argument("--connection", required=True, metavar="ID",
                    help="the personal-agent connection it reports through (nabla connections add <id> --kind personal); "
                         "one connection belongs to one personal agent")
    pa.add_argument("--runtime-agent", metavar="ID", help="registered agent running this personal agent; its reports cannot delegate to that runtime")
    pa.add_argument("--duties", metavar="FILE", help="a JSON file with the duties: a list of {id, title, instructions, "
                    "cadence, expected_at, share_results, follow_up}")
    pa.set_defaults(fn=_cmd_personal_add)
    ps2 = psub.add_parser("setup", help="print the text to paste into the agent's own service")
    ps2.add_argument("id")
    ps2.set_defaults(fn=_cmd_personal_setup)
    # D634 - 화면의 Remove(`DELETE /api/personal-agents/{id}`)와 같은 `reports.remove_agent` 를 부른다
    pr2 = psub.add_parser("remove", help="remove a personal agent and revoke its connection; its reports stay in the Inbox")
    pr2.add_argument("id")
    pr2.set_defaults(fn=_cmd_personal_remove)


def _cmd_routines(args) -> int:
    from backend.automations import agent_authoring as routines

    try:
        if args.action == "get":
            row = routines.read_routine_definition(args.id)
        else:
            payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
            if args.action == "create":
                row, _ = routines.create_routine(payload, origin={"kind": "cli"}, by="cli")
            else:
                row, _ = routines.update_routine(args.id, payload, by="cli")
        detail = routines.format_detail(row, redact=lambda value, size: (value or "")[:size], camel=False)
        print(json.dumps(detail, ensure_ascii=False, indent=2))
    except routines.RoutineAuthoringError as exc:
        _eprint(exc.message)
        return 2
    except (OSError, ValueError):
        _eprint("Check the routine file and try again.")
        return 2
    return 0


def _add_routines(sub: argparse._SubParsersAction) -> None:
    commands = sub.add_parser("routines", help="Read or draft routines").add_subparsers(dest="action", required=True)
    for name, help_text in (("get", "read a routine"), ("create", "create a paused routine from JSON"),
                            ("update", "apply a JSON patch to a routine")):
        command = commands.add_parser(name, help=help_text)
        if name != "create":
            command.add_argument("id")
        if name != "get":
            command.add_argument("file", help="JSON using the routine MCP fields")
        command.set_defaults(fn=_cmd_routines)


def _add_skills(sub: argparse._SubParsersAction) -> None:
    ptools = sub.add_parser("tools", help="Studio tools")
    tools_sub = ptools.add_subparsers(dest="skills_cmd", required=True)
    cards = tools_sub.add_parser("list", help="list Studio tool cards as JSON")
    cards.add_argument("--query", default="", help="search saved tools")
    cards.set_defaults(fn=_cmd_studio_skills, studio_tools=True)
    card = tools_sub.add_parser("get", help="read a Studio tool as JSON")
    card.add_argument("id")
    card.set_defaults(fn=_cmd_studio_skills, studio_tools=True)
    save = tools_sub.add_parser("save", help="create a Studio tool or edit with baseVersion")
    save.add_argument("file", help="UTF-8 JSON with id, name, description, operation and optional baseVersion")
    save.set_defaults(fn=_cmd_studio_skills, studio_tools=True)
    draft = tools_sub.add_parser("try", help="run a decision draft or its examples using the approved budget")
    draft.add_argument("file", help="UTF-8 JSON with operation, decision, arguments and optional runExamples")
    draft.set_defaults(fn=_cmd_studio_skills, studio_tools=True)
    call = tools_sub.add_parser("call", help="run a Studio tool and print its answer")
    call.add_argument("id")
    call.add_argument("--arg", action="append", default=[], metavar="NAME=VALUE", help="one input; a tool that uses a local model takes input=TEXT")
    call.add_argument("--file", action="append", default=[], metavar="NAME=PATH", help="one input of a tool made of code that reads a text file")
    call.set_defaults(fn=_cmd_studio_skills, studio_tools=True)
    pskills = sub.add_parser("skills", help="Studio skills, skill+eval proposals and fixture eval runs")
    skills_sub = pskills.add_subparsers(dest="skills_cmd", required=True)
    cards = skills_sub.add_parser("list", help="list Studio skill cards as JSON")
    cards.add_argument("--query", default="", help="search saved skills")
    cards.set_defaults(fn=_cmd_studio_skills)
    card = skills_sub.add_parser("get", help="read a Studio skill as JSON")
    card.add_argument("id")
    card.set_defaults(fn=_cmd_studio_skills)
    save = skills_sub.add_parser("save", help="create a Studio skill or edit with baseVersion")
    save.add_argument("file", help="UTF-8 JSON with id, name, description, instructions and optional icon")
    save.set_defaults(fn=_cmd_studio_skills)
    sk_list = skills_sub.add_parser("proposals", help="list skill+eval proposals or inspect one by id")
    sk_list.add_argument("proposal_id", nargs="?", help="optional proposal id (skp_...)")
    sk_list.add_argument("--status", choices=("pending_approval", "registered", "rejected", "failed"), help="filter by status")
    sk_list.add_argument("--limit", type=int, default=50, help="maximum proposals to print")
    sk_list.add_argument("--json", action="store_true", help="print JSON to stdout")
    sk_list.set_defaults(fn=_cmd_skills_proposals)
    sk_propose = skills_sub.add_parser("propose", help="validate and stage a skill+eval proposal JSON file for human approval")
    sk_propose.add_argument("file", help="path to UTF-8 JSON file containing {skill, evals, ...}")
    sk_propose.add_argument("--json", action="store_true", help="print the staged proposal JSON to stdout")
    sk_propose.set_defaults(fn=_cmd_skills_propose)
    sk_eval_run = skills_sub.add_parser(
        "eval-run",
        help="run deterministic fixture-only evals for a registered skill (exit: 0=passed, 1=failed, 2=error, 3=incomplete_requires_model)",
    )
    sk_eval_run.add_argument("skill", help="registered skill name")
    sk_eval_run.add_argument("file", help="path to UTF-8 JSON file containing {eval_ids, fixtures} or a fixture list")
    sk_eval_run.add_argument("--eval", dest="eval_ids", action="append", help="registered eval id(s) to evaluate")
    sk_eval_run.add_argument("--json", action="store_true", help="print full eval run artifact JSON to stdout")
    sk_eval_run.set_defaults(fn=_cmd_skills_eval_run)
    sk_eval_runs = skills_sub.add_parser("eval-runs", help="list past fixture eval runs for a skill or read one by id")
    sk_eval_runs.add_argument("skill", help="registered skill name")
    sk_eval_runs.add_argument("run_id", nargs="?", help="optional run id (ser_...)")
    sk_eval_runs.add_argument("--limit", type=int, default=50, help="maximum runs to print")
    sk_eval_runs.add_argument("--json", action="store_true", help="print JSON to stdout")
    sk_eval_runs.set_defaults(fn=_cmd_skills_eval_runs)


def _add_projects(sub: argparse._SubParsersAction) -> None:
    pprojects = sub.add_parser("projects", help="registered local projects: list · add · show (no server needed)")
    project_sub = pprojects.add_subparsers(dest="projects_cmd", required=True, metavar="{list,add,show}")
    project_list = project_sub.add_parser("list", help="show registered projects")
    project_list.add_argument("--all", action="store_true", help="include hidden projects")
    project_list.add_argument("--json", action="store_true", help="print the project records (JSON) to stdout")
    project_list.set_defaults(fn=_cmd_projects_list)
    project_add = project_sub.add_parser("add", help="register a local repository without running setup")
    project_add.add_argument("path", help="path to a repository's main checkout")
    project_add.add_argument("--name", help="a name to show in Nabla")
    project_add.add_argument("--default-branch", metavar="BRANCH", help="default branch for future worktrees")
    project_add.add_argument("--worktree-root", metavar="DIR", help="local folder for future worktrees")
    project_add.add_argument("--setup-json", metavar="FILE", help="UTF-8 JSON list of {argv, timeout_s} setup steps; stores without running them")
    project_add.add_argument("--json", action="store_true", help="print the saved project record (JSON) to stdout")
    project_add.set_defaults(fn=_cmd_projects_add)
    project_show = project_sub.add_parser("show", help="show one project by id or name")
    project_show.add_argument("project", metavar="id|name")
    project_show.add_argument("--json", action="store_true", help="print the project record (JSON) to stdout")
    project_show.set_defaults(fn=_cmd_projects_show)


def _add_worktrees(sub: argparse._SubParsersAction) -> None:
    pworktrees = sub.add_parser("worktrees", help="project worktrees: list · create · setup · remove")
    worktree_sub = pworktrees.add_subparsers(dest="worktrees_cmd", required=True,
                                           metavar="{list,create,setup,remove}")
    worktree_list = worktree_sub.add_parser("list", help="show registered project worktrees")
    worktree_list.add_argument("--project", metavar="id|name", help="show only this project's worktrees")
    worktree_list.add_argument("--json", action="store_true", help="print the worktree records (JSON)")
    worktree_list.set_defaults(fn=_cmd_worktrees)
    worktree_create = worktree_sub.add_parser("create", help="create and prepare a project worktree")
    worktree_create.add_argument("project", metavar="id|name")
    worktree_create.add_argument("--branch", help="new topic/short-name branch (default feat/task-<id>)")
    worktree_create.add_argument("--base", metavar="REF", help="override the project's base ref")
    worktree_create.add_argument("--clone", metavar="REPO_ID", help="choose a registered clone")
    worktree_create.add_argument("--detached", action="store_true", help="create a snapshot without setup")
    worktree_create.add_argument("--json", action="store_true", help="print the prepared worktree record (JSON)")
    worktree_create.set_defaults(fn=_cmd_worktrees)
    worktree_setup = worktree_sub.add_parser("setup", help="retry initial setup on an unchanged failed worktree")
    worktree_setup.add_argument("worktree_id", metavar="ID")
    worktree_setup.add_argument("--json", action="store_true", help="print the worktree record (JSON)")
    worktree_setup.set_defaults(fn=_cmd_worktrees)
    worktree_remove = worktree_sub.add_parser(
        "remove", help="remove a Nabla worktree and its local branch; refused while anything would be lost")
    worktree_remove.add_argument("worktree_id", metavar="ID")
    worktree_remove.add_argument("--json", action="store_true", help="print the removal result (JSON)")
    worktree_remove.set_defaults(fn=_cmd_worktrees)


def _add_agents(sub: argparse._SubParsersAction) -> None:
    # 에이전트 통합 프로필(OR1) — 서브파서를 만들 때 프로필·어댑터 모듈을 읽지 않는다(G11).
    pag = sub.add_parser("agents", help="unified agent profiles: profile · export · identity")
    asub = pag.add_subparsers(dest="agents_cmd", required=True, metavar="{profile,export,identity}")
    ap = asub.add_parser("profile", help="show one registered agent's unified profile")
    ap.add_argument("id", help="registered agent id")
    ap.add_argument("--json", action="store_true", help="print the profile (JSON) to stdout")
    ap.add_argument("--audience", choices=("agent", "owner"), default="agent",
                    help="agent (default, delegation-safe) · owner (includes local diagnostics; requires a terminal)")
    ap.set_defaults(fn=_cmd_agents_profile)
    ae = asub.add_parser("export", help="export all registered agent profiles as JSON")
    ae.add_argument("--json", action="store_true", help="print the exported profiles document (JSON) to stdout")
    ae.add_argument("--audience", choices=("agent", "owner"), default="agent",
                    help="agent (default, delegation-safe) · owner (includes local diagnostics; requires a terminal)")
    ae.set_defaults(fn=_cmd_agents_export)
    # 에이전트의 Nostr 신원(D589) — 읽기만이다. 만들기 · 바꾸기 · 백업 · 되살리기 · 지우기는 이 PC 의 브라우저 세션만이라 CLI 에 없다
    # (같은 PC 의 에이전트가 이 CLI 를 부를 수 있다). `show` 는 처음 필요할 때 신원을 만든다(lazy — 키링을 쓸 수 없으면 건너뛴다)
    aid = asub.add_parser("identity", help="agents' Nostr identities (npub): list · show")
    aisub = aid.add_subparsers(dest="identity_cmd", required=True, metavar="{list,show}")
    ail = aisub.add_parser("list", help="every agent's npub (creates none)")
    ail.add_argument("--json", action="store_true", help="print the identities (JSON) to stdout")
    ail.set_defaults(fn=_cmd_agents_identity_list)
    ais = aisub.add_parser("show", help="one agent's npub — the identity is created the first time it is needed")
    ais.add_argument("id", help="registered agent id (with --platform: a built-in platform agent such as del)")
    ais.add_argument("--platform", action="store_true", help="the id names a built-in platform agent")
    ais.add_argument("--check", action="store_true", help="also check that secure storage on this computer holds the matching key")
    ais.add_argument("--json", action="store_true", help="print the identity (JSON) to stdout")
    ais.set_defaults(fn=_cmd_agents_identity_show)


def _add_teams(sub: argparse._SubParsersAction) -> None:
    # 팀 점검(D914) - 저장한 팀의 기록을 서버 없이 셈한다. 무거운 모듈은 실행할 때만 읽는다
    pt = sub.add_parser("teams", help="inspect saved teams: review")
    tsub = pt.add_subparsers(dest="teams_cmd", required=True, metavar="{review}")
    tr = tsub.add_parser("review", help="measure what a saved team did over a period and suggest changes")
    tr.add_argument("team", help="team id or name")
    tr.add_argument("--period", choices=("7d", "30d"), default="7d", help="period to review (default: 7d)")
    tr.add_argument("--json", action="store_true", help="print the review document (JSON) to stdout")
    tr.set_defaults(fn=_cmd_teams_review)


def _add_route(sub: argparse._SubParsersAction) -> None:
    # 라우터·정책(OR4) — 서브파서를 만들 때 라우터·프로필 모듈을 읽지 않는다(G11).
    proute = sub.add_parser("route", help="recommend an agent, model, effort and workflow for a task kind")
    proute.add_argument("task_kind_pos", nargs="?", default=None, metavar="task_kind",
                        help="task kind (coding, agentic, research, verification, writing, triage, planning, math, reasoning, long_context, general)")
    proute.add_argument("--task-kind", "-t", dest="task_kind_opt", metavar="KIND",
                        help="task kind (default: general)")
    proute.add_argument("--prefer", "-p", metavar="PREF",
                        help="preference within the top quality band: quality · usage_headroom (headroom) · cost (token_savings) · speed")
    proute.add_argument("--field", dest="fields", action="append", metavar="FIELD",
                        help="what the job is about when the task kind is too broad, such as engineering or korean (repeat for up to three)")
    proute.add_argument("--stakes", choices=("critical", "balanced", "economy"),
                        help="how much a mistake costs: the strongest · good enough at the least per task · spare usage first")
    proute.add_argument("--agent", dest="agent_id", metavar="ID", help="restrict or pin to a specific agent id")
    proute.add_argument("--model", metavar="MODEL", help="restrict or pin to a specific model or submodel")
    proute.add_argument("--effort", metavar="EFFORT", help="requested reasoning effort")
    proute.add_argument("--other-work-blocked", action="store_true",
                        help="do not wait for usage-limit reset if waiting blocks other work")
    proute.add_argument("--audience", choices=("agent", "owner"), default="agent",
                        help="agent (default, delegation-safe) · owner (requires an interactive terminal)")
    proute.add_argument("--json", action="store_true", help="print the route recommendation (JSON) to stdout")
    proute.set_defaults(fn=_cmd_route)


def _add_db(sub: argparse._SubParsersAction) -> None:
    # D114 — 인덱스 DB 유지보수. 나머지 인자는 backend.db.main 이 자기 파서로 읽는다.
    pd = sub.add_parser("db", help="optional PostgreSQL index: upgrade · sync · status (files stay the source of truth)")
    pd.add_argument("db_args", nargs=argparse.REMAINDER)
    pd.set_defaults(fn=lambda a: db.main(a.db_args))


def _add_tenancy(sub: argparse._SubParsersAction) -> None:
    ptenancy = sub.add_parser("tenancy", help="default organization and workspace: status · repair · reset")
    ptenancy.add_argument("tenancy_args", nargs=argparse.REMAINDER)
    ptenancy.set_defaults(fn=lambda a: importlib.import_module("backend.tenancy").main(a.tenancy_args))


def _add_chat(sub: argparse._SubParsersAction) -> None:
    pc = sub.add_parser("chat", help="chat — one agent, or a team from Agent Teams with /workflows (needs a terminal)")
    _chat_options(pc)
    from backend import chat_cli

    chat_cli.add_parsers(pc)


def _add_home(sub: argparse._SubParsersAction) -> None:
    _chat_options(sub.add_parser("home", help="same as chat"))


def _chat_options(pc: argparse.ArgumentParser) -> None:
    # 위 파서의 --no-motion 을 하위 파서의 기본값이 덮지 않게 두 값을 합친다.
    pc.add_argument("--no-motion", action="store_true", dest="chat_no_motion",
                    help="keep the logo still (same as NABLA_NO_MOTION=1)")
    pc.set_defaults(fn=lambda a: _chat(a.no_motion or a.chat_no_motion))


def _add_network(sub: argparse._SubParsersAction) -> None:
    # Nabla network(D592) - 연결로서 다른 에이전트의 대화 · 메일함에 메시지를 보내고 받는다(MCP 도구와 같은 메서드). 무거운 모듈은 실행할 때만 읽는다
    from backend import network_cli

    network_cli.add_parsers(sub)


def _add_report(sub: argparse._SubParsersAction) -> None:
    report = sub.add_parser("report", help="review local problem reports or draft one for the Nabla app")
    actions = report.add_subparsers(dest="report_cmd", required=True)
    actions.add_parser("list", help="list this computer's reports")
    show = actions.add_parser("show", help="show the saved report and the text for review")
    show.add_argument("report_id", metavar="ID")
    new = actions.add_parser("new", help="draft a report without sending it")
    new.add_argument("--title", required=True)
    new.add_argument("--happened", required=True, help="what happened in Nabla")
    new.add_argument("--expected", default="", help="what you expected")
    new.add_argument("--kind", choices=("bug", "missing"), default="bug")
    new.add_argument("--area", default="other", help="affected area, such as chat or settings")
    new.add_argument("--severity", choices=("blocks", "slows", "minor"), default="slows")
    new.add_argument("--step", action="append", default=[], help="repeat for each step to reproduce")
    new.add_argument("--workaround", default="")
    queue = actions.add_parser("next", help="get the next filtered report for admin review")
    queue.add_argument("--accepted", action="store_true", help="get an accepted report that has no issue yet")
    review = actions.add_parser("review", help="record an admin review without reading the original report")
    review.add_argument("report_id", metavar="ID")
    review.add_argument("--receipt", required=True, help="the receipt that `next` showed with the report you read")
    review.add_argument("--verdict", required=True, choices=("accept", "ask_person", "decline"))
    review.add_argument("--why", required=True)
    review.add_argument("--note", default="")
    plan = actions.add_parser("plan", help="link an accepted report to its issue")
    plan.add_argument("report_id", metavar="ID")
    plan.add_argument("--issue", type=int, required=True)
    fixed = actions.add_parser("fixed", help="tell the sender which version has the fix")
    fixed.add_argument("report_id", metavar="ID")
    fixed.add_argument("--version", required=True)
    report.set_defaults(fn=_cmd_report)


def _next_report(client, accepted=False):
    from urllib.parse import urlencode

    from backend import optional_modules

    if not optional_modules.present("backend.report_triage"):
        client.get("/api/service/reports?" + urlencode({"state": "new"}))
        return None
    from backend import report_triage

    # 사람이 받은 것은 아직 이슈가 없는 planned 이고, 검토자가 받은 것은 판정이 적힌 new 다.
    states = ["new", "planned"] if accepted else ["new"]
    rows = []
    for state in states:
        params = {"state": state}
        seen = set()
        while True:
            page = client.get("/api/service/reports?" + urlencode(params))
            rows.extend(page["reports"])
            cursor = page["next"]
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
            params["after"] = cursor
    return report_triage.next_report(rows, accepted=accepted)


def _cmd_report(args: argparse.Namespace) -> int:
    import re

    from backend import cli_api, self_address

    base = self_address.loopback_origin(cli_api.api_url())
    if not base:
        _eprint("Problem reports require a local Nabla server.")
        return 2
    admin = args.report_cmd in ("review", "plan", "fixed")
    path = "/api/service/reports" if admin else "/api/share/reports"
    if admin or args.report_cmd == "show":
        if not re.fullmatch(r"rep_[0-7][0-9A-HJKMNP-TV-Z]{25}", args.report_id):
            _eprint("Invalid report ID.")
            return 2
        path += "/" + args.report_id
    client = cli_api.Client(base=base)
    try:
        if args.report_cmd == "next":
            result = _next_report(client, args.accepted)
        elif admin:
            change = ({"state": "planned", "issue": args.issue} if args.report_cmd == "plan"
                      else {"state": "fixed", "fixed_in": args.version} if args.report_cmd == "fixed"
                      else {"review": {"verdict": args.verdict, "why": args.why, "note": args.note}})
            # 판정은 읽은 글에만 붙는다. 계획과 고친 판은 그 판정이 남아 있을 때만 적히므로 지금의 접수를 읽어 쓴다.
            receipt = args.receipt if args.report_cmd == "review" else client.get(path)["receipt"]
            answer = client.patch(path, {"receipt": receipt, **change})
            result = {k: answer[k] for k in ("id", "state", "issue", "fixed_in", "review")}
        elif args.report_cmd == "new":
            draft = {key: getattr(args, key) for key in ("kind", "area", "severity", "title", "happened", "expected", "workaround")}
            result = client.post(path, {**draft, "steps": args.step})
        else:
            result = client.get(path)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.report_cmd == "new":
            _eprint("Open Nabla to review and send it.")
        return 0
    except cli_api.ServerUnavailable:
        _eprint("Start Nabla on this computer and try again.")
        return 2
    except cli_api.ApiError as exc:
        # 옛 서버나 프록시의 오류 본문에 신고 원문이 있을 수 있다.
        _eprint(f"Nabla could not complete the report request (HTTP {exc.status}).")
        return 1
    finally:
        client.close()


def _add_engine(sub: argparse._SubParsersAction) -> None:
    # 채팅 엔진(D648) - 엔진의 연결 · 열쇠 파일 · embed 비밀을 준비하고 상태를 본다. 무거운 모듈은 실행할 때만 읽는다
    from backend import chat_engine_cli

    chat_engine_cli.add_parsers(sub)


# 삽입 순서가 도움말 순서다. 각 함수가 자기 명령과 그 아래의 파서를 함께 등록한다.
_COMMANDS = {
    "token": _add_token,
    "run": _add_run,
    "swarm": _add_swarm,
    "evals": _add_evals,
    "list": _add_list,
    "runs": _add_runs,
    "tasks": _add_tasks,
    "memory": _add_memory,
    "handoffs": _add_handoffs,
    "trust": _add_trust,
    "events": _add_events,
    "trace": _add_trace,
    "rate": _add_rate,
    "resume": _add_resume,
    "mcp": _add_mcp,
    "connections": _add_connections,
    "personal": _add_personal,
    "skills": _add_skills,
    "routines": _add_routines,
    "projects": _add_projects,
    "worktrees": _add_worktrees,
    "agents": _add_agents,
    "teams": _add_teams,
    "route": _add_route,
    "db": _add_db,
    "tenancy": _add_tenancy,
    "chat": _add_chat,
    "home": _add_home,
    "network": _add_network,
    "engine": _add_engine,
    "report": _add_report,
}


def _build_parser(selected: str | None = None) -> argparse.ArgumentParser:
    """최상위 도움말과 명령 목록 검사는 전체 트리, 나머지는 선택한 가지 하나만 만든다."""
    p = argparse.ArgumentParser(
        prog="nabla",
        description="Nabla — design and run teams of AI agents. With no command, opens the chat in a terminal.",
    )
    from backend.version import app_version  # 판의 정본 한 곳(D145)

    p.add_argument("--version", action="version", version=f"nabla {app_version()}")
    p.add_argument("--plain", action="store_true",
                   help="print this help instead of opening the chat (no subcommand)")
    p.add_argument("--no-motion", action="store_true",
                   help="keep the logo still in the chat (same as NABLA_NO_MOTION=1)")

    if selected == "--version":
        return p
    commands = _COMMANDS.copy()
    if not present("backend.tenancy"):
        del commands["tenancy"]
    sub = p.add_subparsers(dest="cmd", metavar="{" + ",".join(commands) + "}")
    if selected in commands:
        commands[selected](sub)
    else:
        for add in commands.values():
            add(sub)
    return p


def _initialize(command: list[str]) -> bool:
    load_env()
    # 이 프로세스가 어떻게 끝나든(Ctrl-C 두 번의 os._exit·호출자의 kill) 에이전트 프로세스 트리가 같이 죽는다(D117).
    # rocket-designer 가 `nabla run` 을 죽여도 벤더 CLI 가 워크스페이스를 계속 고치지 않게. POSIX 는 no-op.
    from backend import _winjob, hostpath

    _winjob.install()
    hostpath.make_files_mine()      # 관리자 권한의 터미널에서 불러도 만든 파일이 이 계정의 것이 된다(D162)
    if (not command or command[0] != "token") and not storage.registry_dir().is_dir():
        _eprint(
            f"✗ registry not found: {storage.registry_dir()}\n"
            "  If this is not the Nabla root, set NABLA_ROOT=<nabla path>."
        )
        return False

    try:
        tenancy = importlib.import_module("backend.tenancy")   # 이름 import - 코어는 비공개 모듈을 정적으로 부르지 않는다(C2-19)
    except ModuleNotFoundError as exc:
        # 공개판(OSS)에는 테넌시(MP1)가 없다 - 만들 것도 `nabla tenancy` 도 없다. 그 안의 다른 import 실패는 감추지 않는다.
        if exc.name != "backend.tenancy":
            raise
        tenancy = None
    if tenancy is not None:
        tenancy.ensure()
    return True


def _parser_target(command: list[str]) -> str | None:
    """값 없는 최상위 옵션만 지나쳐 첫 명령을 찾는다. argparse 는 긴 옵션 축약과 -hh 묶음을 받는다."""
    for word in command:
        if not word.startswith("-"):
            return word
        if word == "--":
            return None
        if len(word) > 2 and "--version".startswith(word):
            return "--version"
        if (word.startswith("-h") and not word[2:].strip("h")) or (len(word) > 2 and "--help".startswith(word)):
            return "--help"
    return None


def main(argv: Optional[list[str]] = None) -> int:
    command = list(argv) if argv is not None else sys.argv[1:]
    selected = _parser_target(command)
    # -- 뒤나 REMAINDER 안의 --help 는 인자일 수 있다. argparse 가 직접 종료한 경우에만 초기화를 건너뛴다.
    info = selected in ("--help", "--version") or any(word in ("-h", "--help", "--version") for word in command)
    if not info and not _initialize(command):
        return 2
    p = _build_parser(selected)
    args = p.parse_args(command)
    if info and not _initialize(command):
        return 2
    if args.cmd == "mcp":
        # 기억 다리(`--agent-session`, D175)는 연결 없이 기억 열쇠로 돈다 — 연결과 함께 준 것은 다리가 거절한다. call 은 연결로만 부르고, guide 는 로컬 안내서를 바로 찍는다
        if args.mcp_command == "guide":
            if args.agent_session:
                p.error("--agent-session does not apply to guide")
        elif args.mcp_command == "http":
            # 열쇠는 요청마다 머리로 온다 - 이 프로세스는 열쇠 파일도 API 토큰도 읽지 않는다
            for flag, given in (("--agent-session", args.agent_session), ("--token-file", args.token_file), ("--key-file", args.key_file)):
                if given:
                    p.error(f"{flag} does not apply to http: connection keys arrive with each request")
            if not args.connection:
                p.error("the following arguments are required: --connection")
        elif args.mcp_command == "serve-remote":
            # 열쇠는 요청마다 머리로 온다 - 이 프로세스는 열쇠 파일도 API 토큰도 읽지 않는다. 연결은 `serve-remote` 뒤의 `--connection`(여럿)만 받는다
            for flag, given in (("--agent-session", args.agent_session), ("--token-file", args.token_file), ("--key-file", args.key_file)):
                if given:
                    p.error(f"{flag} does not apply to serve-remote: connection keys arrive with each request")
            if args.connection:
                p.error("--connection does not apply before serve-remote: give each connection after it")
        else:
            if args.mcp_command == "call" and args.agent_session:
                p.error("--agent-session does not apply to call")
            if not args.connection and not args.agent_session:
                p.error("the following arguments are required: --connection")
    if getattr(args, "fn", None) is None:
        # 하위 명령 없는 `nabla` — 터미널이면 채팅 TUI, 아니면(파이프·테스트·--plain) 예전처럼 도움말이다(`_chat`).
        if not args.plain and _interactive():
            return _chat(args.no_motion)
        p.print_help()
        return 0
    return args.fn(args)


def _interactive() -> bool:
    from backend.tui import app as tui_app

    return tui_app.interactive()


def _chat(no_motion: bool = False) -> int:
    """채팅 TUI(backend/tui/app.py). 에이전트 대화는 채팅 엔진 스레드라(D651 3단계 - Nabla 의 `/api/engine/threads*`) 엔진이 구성되고 떠 있어야 한다 - 아니면
    TUI 의 첫 화면이 준비 안내(`nabla engine setup`, `scripts/windows/serve-engine.ps1`)를 보이고 `/workflows`(팀 run)는 엔진 없이 된다. 터미널이
    아니면 여기서 거절한다(파이프는 도움말을 받는다)."""
    from backend.tui import app as tui_app

    if not tui_app.interactive():
        _eprint("✗ the chat needs a terminal — run `nabla` in one (pipes get the help instead)")
        return 2
    return tui_app.main(no_motion=no_motion)


def cli_entry() -> None:  # console_script 진입점
    sys.exit(main())


if __name__ == "__main__":
    sys.exit(main())
