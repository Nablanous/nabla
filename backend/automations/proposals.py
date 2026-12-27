"""Team Routine 제안 큐와 사람 승인 상태 장부(D704).

Research 팀이 발굴한 기능·개선 제안과 Maintain 팀의 하드 스톱 에스컬레이션을
`automation-state/<routine_id>/proposals.json` 에 원자적으로 보관한다.
승인·거절은 사람의 브라우저 세션(`require_session`)만 호출하고, `build` 모드 팀
루틴은 승인된(`approved`) 제안만 꺼내 격리 worktree 에서 실행한다.
"""
from __future__ import annotations

import hashlib
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from backend import atomic_io, filelock, projects
from backend.automations import store

SCOPES = ('research', 'fix', 'small', 'medium', 'large')
STATUSES = ('pending', 'forwarding', 'approved', 'forwarded', 'rejected', 'running', 'completed', 'failed')
KINDS = ('proposal', 'hard_stop')
ACTIVE_DEDUPE_STATUSES = frozenset({'pending', 'forwarding', 'approved', 'forwarded', 'running', 'completed'})
ACTIVE_RETENTION_STATUSES = frozenset({'pending', 'forwarding', 'approved', 'forwarded', 'running'})
MAX_PROPOSALS = 200
TITLE_MAX = 160
SUMMARY_MAX = 4000
SPEC_MAX = 8000
NOTE_MAX = 1000
LINKS_MAX = 20
LINK_MAX = 2048
RECALL_MAX = 20
RECALL_TEXT_MAX = 300
# 다음 회차가 읽을 낱말 - 장부의 상태에는 전달과 선점처럼 팀이 알 까닭이 없는 안쪽 단계가 있다
_DECISION = {'pending': 'waiting', 'forwarding': 'approved', 'approved': 'approved', 'forwarded': 'approved', 'running': 'approved',
             'completed': 'done', 'failed': 'failed', 'rejected': 'declined'}
_UNSET = object()


def _now_iso(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def _clean_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    text = ''.join(ch for ch in value if ch in ('\n', '\t') or ord(ch) >= 32 and ord(ch) != 127).strip()
    return text[:limit]


def _clean_links(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = _clean_text(item, LINK_MAX)
        if text and text not in out:
            out.append(text)
        if len(out) >= LINKS_MAX:
            break
    return out


def spec_hash_of(row: dict[str, Any]) -> str:
    """제안의 승인 대상 명세(제목 · 명세 전문) 지문 — 화면과 서버가 같은 내용을 승인했는지 묶는다."""
    title = str(row.get('title') or '')
    spec = str(row.get('approved_spec') or row.get('spec') or row.get('summary') or title)
    return hashlib.sha256(f"{title}\n{spec}".encode('utf-8')).hexdigest()[:16]


def _content_hash(kind: str, title: str, spec: str, summary: str, branch: Optional[str]) -> str:
    basis = f"{kind}\n{title.lower()}\n{spec or summary}"
    if kind == 'hard_stop' and branch:
        basis += f"\n{branch}"
    return hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]


def _proposals_file(ident: str):
    return store.path('state', ident, 'proposals.json')


def _proposals_lock(ident: str):
    return filelock.exclusive(store.path('state', ident, 'proposals.lock'))


def _read_locked(ident: str) -> list[dict[str, Any]]:
    raw = store.read(_proposals_file(ident), [])
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict) and isinstance(row.get('id'), str)]


def _write_locked(ident: str, rows: list[dict[str, Any]]) -> None:
    """활성 제안(`pending`/`forwarding`/`approved`/`forwarded`/`running`)과 원본 동기화 대기 사본(`source_sync_pending`)은
    보관 한도에서 절대 떨어뜨리지 않고 완료·동기화된 종료 항목만 오래된 순으로 정리한다."""
    if len(rows) > MAX_PROPOSALS:
        active_indices = [
            i for i, row in enumerate(rows)
            if row.get('status') in ACTIVE_RETENTION_STATUSES or row.get('source_sync_pending') is True
        ]
        terminal_indices = [
            i for i, row in enumerate(rows)
            if row.get('status') not in ACTIVE_RETENTION_STATUSES and row.get('source_sync_pending') is not True
        ]
        keep_terminal = max(0, MAX_PROPOSALS - len(active_indices))
        kept = set(active_indices) | set(terminal_indices[-keep_terminal:] if keep_terminal > 0 else ())
        rows = [row for i, row in enumerate(rows) if i in kept]
    atomic_io.write_json(_proposals_file(ident), rows)


def _project_name(project_id: Optional[str]) -> Optional[str]:
    if not project_id:
        return None
    try:
        proj = projects.get_project(project_id)
        return str(proj.get('name') or project_id)
    except Exception:  # noqa: BLE001
        return None


def proposal_view(row: dict[str, Any]) -> dict[str, Any]:
    """API · UI 가 승인 대상을 분명히 보여 주도록 지문과 해석된 실행 대상(루틴 · 프로젝트)을 얹은 읽기 사본."""
    out = dict(row)
    out['spec_hash'] = row.get('spec_hash') or spec_hash_of(row)
    dest_id = row.get('target_routine_id') or row.get('routine_id')
    dest_def = None
    if isinstance(dest_id, str) and store.ID.fullmatch(dest_id):
        try:
            dest_def = store.definition(dest_id)
        except (OSError, ValueError):
            dest_def = None
    out['effective_target_routine_id'] = dest_id
    out['target_routine_name'] = (dest_def or {}).get('name') or dest_id
    out['target_routine_mode'] = (dest_def or {}).get('mode')
    target_pid = (dest_def or {}).get('project_id') if isinstance(dest_def, dict) else row.get('project_id')
    out['target_project_id'] = target_pid
    out['target_project_name'] = _project_name(target_pid)
    return out


def list_proposals(ident: str, *, status: Optional[str] = None, enrich: bool = False) -> list[dict[str, Any]]:
    """한 Routine 의 제안 목록을 최신순으로 돌려준다."""
    if status is not None and status not in STATUSES:
        raise ValueError('Invalid proposal status')
    rows = _read_locked(ident)
    if status is not None:
        rows = [row for row in rows if row.get('status') == status]
    ordered = list(reversed(rows))
    return [proposal_view(row) for row in ordered] if enrich else ordered


def builders() -> list[dict[str, Any]]:
    """승인한 제안을 받아 짓는 Routine(`build` 팀). 다른 Routine 은 승인된 제안을 꺼내지 않는다."""
    return [{'id': row['id'], 'name': str(row.get('name') or row['id']), 'project_id': row.get('project_id'),
             'project_name': _project_name(row.get('project_id'))}
            for row in store.list_definitions()
            if isinstance(row.get('id'), str) and row.get('runner') == 'team' and row.get('mode') == 'build']


def pending_count(ident: str) -> int:
    """대기 중인 제안 수 — 목록과 프로젝트 카드의 배지에 쓴다."""
    try:
        rows = _read_locked(ident)
    except (OSError, ValueError):
        return 0
    return sum(1 for row in rows if row.get('status') in ('pending', 'forwarding'))


def recall(ident: str) -> list[dict[str, str]]:
    """앞선 회차가 낸 제안과 사람의 결정, 새것부터 `RECALL_MAX` 개. 이것을 모르는 팀은 같은 제안을 말만 바꿔 다시 냈다(내용 지문이 달라 둘 다 선다)."""
    try:
        rows = [row for row in list_proposals(ident) if row.get('kind') == 'proposal']
    except (OSError, ValueError):
        return []
    out: list[dict[str, str]] = []
    for row in rows[:RECALL_MAX]:
        said = {'title': str(row.get('title') or ''), 'decision': _DECISION.get(str(row.get('status')), 'waiting')}
        for key, text in (('summary', row.get('summary')), ('note', row.get('decision_note'))):
            if text := _clean_text(text, RECALL_TEXT_MAX):
                said[key] = text
        out.append(said)
    return out


def list_all_proposals(*, project_id: Optional[str] = None, status: Optional[str] = None) -> list[dict[str, Any]]:
    """전체 Routine 의 제안을 모아 최신순으로 돌려준다."""
    if status is not None and status not in STATUSES:
        raise ValueError('Invalid proposal status')
    out: list[dict[str, Any]] = []
    for row in store.list_definitions():
        ident = row.get('id')
        if not isinstance(ident, str):
            continue
        if project_id is not None and row.get('project_id') != project_id:
            continue
        try:
            items = _read_locked(ident)
        except (OSError, ValueError):
            continue
        for item in items:
            if status is not None and item.get('status') != status:
                continue
            if project_id is not None and item.get('project_id') not in (project_id, None):
                continue
            out.append(item)
    out.sort(key=lambda item: str(item.get('created_at') or ''), reverse=True)
    return out


def _validated_model_target(target: Any, *, source_ident: str, source_project_id: Optional[str]) -> Optional[str]:
    """모델이 출력한 `target_routine_id` 는 같은 프로젝트의 `build` 팀 루틴일 때만 보존한다."""
    if not isinstance(target, str) or not store.ID.fullmatch(target):
        return None
    if target == source_ident:
        return target
    try:
        dest_def = store.definition(target)
    except (OSError, ValueError):
        return None
    if not isinstance(dest_def, dict) or dest_def.get('runner') != 'team' or dest_def.get('mode') != 'build':
        return None
    if not source_project_id or dest_def.get('project_id') != source_project_id:
        return None
    return target


def record_proposals(
    ident: str,
    items: list[dict[str, Any]],
    *,
    run_id: Optional[str],
    project_id: Optional[str] = None,
    kind: str = 'proposal',
    branch: Optional[str] = None,
    worktree_id: Optional[str] = None,
    hard_stop_reasons: Optional[list[dict[str, Any]]] = None,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """실행 결과에서 나온 제안 후보를 중복 제거 후 저장한다. 새로 추가된 항목만 돌려준다."""
    if kind not in KINDS:
        raise ValueError('Invalid proposal kind')
    if not isinstance(items, list) or not items:
        return []
    stamp = _now_iso(now)
    created: list[dict[str, Any]] = []
    with _proposals_lock(ident):
        rows = _read_locked(ident)
        existing_hashes = {
            row.get('content_hash')
            for row in rows
            if row.get('status') in ACTIVE_DEDUPE_STATUSES and isinstance(row.get('content_hash'), str)
        }
        for raw in items[:20]:
            if not isinstance(raw, dict):
                continue
            title = _clean_text(raw.get('title'), TITLE_MAX)
            summary = _clean_text(raw.get('summary'), SUMMARY_MAX)
            spec = _clean_text(raw.get('spec'), SPEC_MAX) or summary
            if not title:
                continue
            scope = raw.get('scope') if raw.get('scope') in SCOPES else ('fix' if kind == 'hard_stop' else 'small')
            digest = _content_hash(kind, title, spec, summary, branch)
            if digest in existing_hashes:
                continue
            existing_hashes.add(digest)
            target_id = _validated_model_target(
                raw.get('target_routine_id'), source_ident=ident, source_project_id=project_id,
            ) if kind == 'proposal' else None
            entry: dict[str, Any] = {
                'id': 'prop_' + uuid.uuid4().hex[:16],
                'routine_id': ident,
                'project_id': project_id,
                'title': title,
                'summary': summary,
                'scope': scope,
                'spec': spec,
                'spec_hash': hashlib.sha256(f"{title}\n{spec or title}".encode('utf-8')).hexdigest()[:16],
                'links': _clean_links(raw.get('links')),
                'source_run_id': run_id,
                'content_hash': digest,
                'kind': kind,
                'hard_stop_reasons': list(hard_stop_reasons) if hard_stop_reasons else [],
                'branch': branch,
                'worktree_id': worktree_id,
                'status': 'pending',
                'target_routine_id': target_id,
                'decision_note': None,
                'decided_at': None,
                'execution_run_id': None,
                'pr_url': None,
                'created_at': stamp,
                'updated_at': stamp,
            }
            rows.append(entry)
            created.append(entry)
        if created:
            _write_locked(ident, rows)
    return created


def _validate_target_for_approval(
    ident: str,
    row: dict[str, Any],
    source_def: Optional[dict[str, Any]],
    *,
    explicit_target: Optional[str],
) -> tuple[str, Optional[dict[str, Any]]]:
    """승인 시 실행 대상 루틴을 검증하고 `(effective_dest_id, dest_def)` 를 돌려준다.

    - 다른 루틴으로 전달할 때는 대상이 반드시 `build` 팀 루틴이어야 한다.
    - 서로 다른 프로젝트로의 전달은 사람이 요청 본문에 `target_routine_id` 를 명시한 경우에만 허용한다.
    """
    source_project_id = row.get('project_id') or (source_def or {}).get('project_id')
    if explicit_target is not None:
        if not isinstance(explicit_target, str) or not store.ID.fullmatch(explicit_target):
            raise ValueError('Invalid target routine ID')
        target_def = store.definition(explicit_target)
        if not target_def or target_def.get('runner') != 'team':
            raise ValueError('Target routine must be an existing team routine')
        if explicit_target != ident and target_def.get('mode') != 'build':
            raise ValueError('Target routine for forwarding must be a build team routine')
        return explicit_target, target_def

    suggested = row.get('target_routine_id')
    if not suggested or suggested == ident:
        return ident, source_def

    dest_def = store.definition(suggested)
    if not dest_def or dest_def.get('runner') != 'team' or dest_def.get('mode') != 'build':
        raise ValueError('Suggested target routine is not an active build team routine; choose a target explicitly')
    if not source_project_id or dest_def.get('project_id') != source_project_id:
        raise ValueError('Cross-project target routine requires explicit confirmation on approval')
    return suggested, dest_def


class HardStopApprovalError(ValueError):
    """하드 스톱은 자동 실행을 승인하는 제안이 아니다."""


def _remove_hard_stop_worktree(row: dict[str, Any]) -> None:
    from backend import worktrees

    if worktree_id := row.get('worktree_id'):
        try:
            worktrees.discard_routine_worktree(
                str(worktree_id), project_id=row.get('project_id'),
                branch=row.get('branch'), run_id=row.get('source_run_id'),
            )
        except worktrees.WorktreeError as exc:
            if exc.status_code != 404:
                raise ValueError("Could not remove the worktree safely. Inspect it manually and retry dismissal.") from None


def decide(
    ident: str,
    proposal_id: str,
    *,
    decision: str,
    note: Optional[str] = None,
    target_routine_id: Optional[str] = None,
    expected_spec_hash: Optional[str] = None,
    expected_target_routine_id: Optional[str] = None,
    expected_target_project_id: Any = _UNSET,
    now: Optional[datetime] = None,
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """대기 중인 제안 하나를 승인하거나 거절한다.

    - 승인(`approve`) 시에는 검토한 명세 지문(`expected_spec_hash`) · 대상 루틴(`expected_target_routine_id`) ·
      대상 프로젝트(`expected_target_project_id`)를 필수로 대조해 실행 시점까지 그 대상과 프로젝트에 묶는다.
    - 다른 루틴으로 전달할 때는 두 큐 잠금을 정해진 순서로 잡고:
      1) 원본에 `status='forwarding'` 과 고정된 `(target_routine_id, forwarded_proposal_id)` 를 먼저 영속화해 다른 대상으로의 이중 전달을 원천 차단하고,
      2) 대상 큐에 사본을 저장한 뒤,
      3) 원본을 `status='forwarded'` 로 확정한다(선점은 원본이 `forwarded` 로 확정된 사본만 허용한다).
    """
    if decision not in ('approve', 'reject'):
        raise ValueError('decision must be "approve" or "reject"')
    if not isinstance(proposal_id, str) or not proposal_id.startswith('prop_'):
        raise ValueError('Invalid proposal ID')
    clean_note = _clean_text(note, NOTE_MAX) if note is not None else None

    if target_routine_id is not None:
        if not isinstance(target_routine_id, str) or not store.ID.fullmatch(target_routine_id):
            raise ValueError('Invalid target routine ID')
        probe_target = target_routine_id
    else:
        probe_rows = _read_locked(ident)
        probe_row = next((r for r in probe_rows if r.get('id') == proposal_id), None)
        probe_target = probe_row.get('target_routine_id') if isinstance(probe_row, dict) else None

    lock_ids = sorted({ident, *([probe_target] if isinstance(probe_target, str) and store.ID.fullmatch(probe_target) else [])})
    stamp = _now_iso(now)

    with ExitStack() as stack:
        for lid in lock_ids:
            stack.enter_context(_proposals_lock(lid))

        source_def = store.definition(ident)
        rows = _read_locked(ident)
        row = next((r for r in rows if r.get('id') == proposal_id), None)
        if row is None:
            raise ValueError('Proposal not found')

        status = row.get('status')
        hard_stop = row.get('kind') == 'hard_stop'
        if decision == 'reject':
            if status != 'pending' and not (hard_stop and status == 'approved'):
                raise ValueError('This proposal has already been decided')
            if hard_stop:
                _remove_hard_stop_worktree(row)
        else:
            if hard_stop:
                raise HardStopApprovalError('Inspect the worktree manually or reject this escalation to remove it.')
            if status not in ('pending', 'forwarding'):
                raise ValueError('This proposal has already been decided')

        actual_hash = row.get('spec_hash') or spec_hash_of(row)
        if decision == 'approve':
            if not isinstance(expected_spec_hash, str) or not expected_spec_hash.strip():
                raise ValueError('Approval requires expected_spec_hash matching the reviewed specification')
            if not isinstance(expected_target_routine_id, str) or not store.ID.fullmatch(expected_target_routine_id):
                raise ValueError('Approval requires expected_target_routine_id matching the reviewed target routine')
            dest, dest_def = _validate_target_for_approval(
                ident, row, source_def, explicit_target=target_routine_id,
            )
            if status == 'forwarding':
                # 이미 다른 대상으로 1단계 전달이 영속화됐으면 다른 대상(B)으로 갈아탈 수 없다.
                pinned_dest = row.get('target_routine_id')
                if pinned_dest != dest:
                    raise ValueError(f"This proposal is already forwarding to '{pinned_dest}'; retry with the same target")
            if expected_spec_hash != actual_hash:
                raise ValueError('Proposal specification changed; reload and review before approving')
            if expected_target_routine_id != dest:
                raise ValueError('Approval target routine does not match what was reviewed')
            actual_project_id = dest_def.get('project_id') if isinstance(dest_def, dict) else None
            if expected_target_project_id is _UNSET:
                raise ValueError('Approval requires expected_target_project_id matching the target routine project')
            if expected_target_project_id != actual_project_id:
                raise ValueError('Approval target project does not match the target routine project')
            if dest not in lock_ids:
                raise ValueError('Target routine changed during approval; retry')
        else:
            dest, dest_def, actual_project_id = row.get('target_routine_id') or ident, None, None

        forwarded: Optional[dict[str, Any]] = None
        approved_spec = row.get('approved_spec') or row.get('spec') or row.get('summary') or row['title']
        is_forward = bool(
            decision == 'approve'
            and dest != ident
            and row.get('kind') == 'proposal'
            and dest_def
            and dest_def.get('runner') == 'team'
        )

        if is_forward:
            # 1단계: 원본에 전달 대상과 사본 ID를 먼저 영속화한다(`forwarding`) — 이 시점 이후 다른 대상 B로의 승인 불가능.
            fwd_id = row.get('forwarded_proposal_id') or ('prop_' + uuid.uuid4().hex[:16])
            row['status'] = 'forwarding'
            row['target_routine_id'] = dest
            row['forwarded_proposal_id'] = fwd_id
            row['approved_spec'] = approved_spec
            row['approved_project_id'] = actual_project_id
            row['spec_hash'] = actual_hash
            row['decision_note'] = clean_note or None
            row['updated_at'] = stamp
            _write_locked(ident, rows)

            # 2단계: 대상 큐에 사본을 저장한다(원본이 아직 `forwarding` 이므로 3단계 전에는 선점되지 않는다).
            dest_rows = _read_locked(dest)
            existing_fwd = next(
                (r for r in dest_rows if r.get('id') == fwd_id or (
                    r.get('source_proposal_id') == proposal_id and r.get('source_routine_id') == ident
                )),
                None,
            )
            if existing_fwd is not None:
                if existing_fwd.get('status') != 'approved':
                    raise ValueError('Existing forwarded proposal is no longer awaiting confirmation')
                fwd_id = existing_fwd['id']
                row['forwarded_proposal_id'] = fwd_id
                # 2단계 직후 재승인된 경우, 사본은 아직 미확정(선점 불가) 상태이므로
                # 사람이 새로 확인한 프로젝트 · 명세 · 메모 · 승인 시각에 사본을 맞춘 뒤 3단계 확정을 진행한다.
                existing_fwd['project_id'] = actual_project_id
                existing_fwd['approved_project_id'] = actual_project_id
                existing_fwd['spec'] = approved_spec
                existing_fwd['approved_spec'] = approved_spec
                existing_fwd['spec_hash'] = actual_hash
                existing_fwd['decision_note'] = clean_note or None
                existing_fwd['decided_at'] = stamp
                existing_fwd['updated_at'] = stamp
                _write_locked(dest, dest_rows)
                forwarded = dict(existing_fwd)
            else:
                forwarded = {
                    'id': fwd_id,
                    'routine_id': dest,
                    'project_id': actual_project_id,
                    'approved_project_id': actual_project_id,
                    'title': row['title'],
                    'summary': row.get('summary') or '',
                    'scope': row.get('scope') or 'small',
                    'spec': approved_spec,
                    'approved_spec': approved_spec,
                    'spec_hash': actual_hash,
                    'links': list(row.get('links') or []),
                    'source_run_id': row.get('source_run_id'),
                    'source_routine_id': ident,
                    'source_proposal_id': proposal_id,
                    'content_hash': row.get('content_hash'),
                    'kind': 'proposal',
                    'hard_stop_reasons': [],
                    'branch': None,
                    'worktree_id': None,
                    'status': 'approved',
                    'target_routine_id': dest,
                    'decision_note': clean_note or None,
                    'decided_at': stamp,
                    'execution_run_id': None,
                    'pr_url': None,
                    'created_at': stamp,
                    'updated_at': stamp,
                }
                dest_rows.append(forwarded)
                _write_locked(dest, dest_rows)

            # 3단계: 원본을 `forwarded` 로 확정한다 — 이 시점부터 대상 큐의 유일한 사본이 선점 가능해진다.
            row['status'] = 'forwarded'
            row['decided_at'] = stamp
            row['updated_at'] = stamp
            decided = dict(row)
            _write_locked(ident, rows)
        else:
            row['status'] = 'approved' if decision == 'approve' else 'rejected'
            row['decision_note'] = clean_note or None
            row['decided_at'] = stamp
            row['updated_at'] = stamp
            row['spec_hash'] = actual_hash
            if decision == 'approve':
                row['approved_spec'] = approved_spec
                row['approved_project_id'] = actual_project_id
                if target_routine_id:
                    row['target_routine_id'] = target_routine_id
            decided = dict(row)
            _write_locked(ident, rows)

    return decided, forwarded


def _source_forward_committed(ident: str, row: dict[str, Any]) -> bool:
    """전달된 사본은 원본 루틴이 `forwarded` 로 확정하고 같은 `(ident, row['id'])` 를 가리킬 때만 선점한다."""
    src_routine = row.get('source_routine_id')
    src_prop = row.get('source_proposal_id')
    if not src_routine or not src_prop or src_routine == ident:
        return True
    try:
        src_rows = _read_locked(str(src_routine))
    except (OSError, ValueError):
        return False
    src = next((r for r in src_rows if r.get('id') == src_prop), None)
    if not isinstance(src, dict):
        return False
    return (
        src.get('status') == 'forwarded'
        and src.get('target_routine_id') == ident
        and src.get('forwarded_proposal_id') == row.get('id')
        and src.get('approved_project_id') == row.get('approved_project_id')
    )


def _claimable(
    ident: str,
    row: dict[str, Any],
    *,
    proposal_id: Optional[str] = None,
    expected_project_id: Any = _UNSET,
) -> bool:
    if row.get('status') != 'approved' or row.get('kind') != 'proposal':
        return False
    if row.get('target_routine_id') not in (None, ident):
        return False
    if proposal_id is not None and row.get('id') != proposal_id:
        return False
    if expected_project_id is not _UNSET:
        bound_project = row['approved_project_id'] if 'approved_project_id' in row else row.get('project_id')
        if bound_project != expected_project_id:
            return False
    if not _source_forward_committed(ident, row):
        return False
    return True


def has_approved_proposal(
    ident: str,
    *,
    proposal_id: Optional[str] = None,
    expected_project_id: Any = _UNSET,
) -> bool:
    """실행 대기 중인 승인 제안이 하나라도 있는가."""
    try:
        rows = _read_locked(ident)
    except (OSError, ValueError):
        return False
    return any(
        _claimable(ident, row, proposal_id=proposal_id, expected_project_id=expected_project_id)
        for row in rows
    )


def claim_next_approved(
    ident: str,
    *,
    run_id: str,
    proposal_id: Optional[str] = None,
    expected_project_id: Any = _UNSET,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """가장 오래된 승인 제안(또는 지정된 `proposal_id`)을 원자적으로 선점한다(`approved` -> `running`)."""
    stamp = _now_iso(now)
    with _proposals_lock(ident):
        rows = _read_locked(ident)
        for row in rows:
            if _claimable(ident, row, proposal_id=proposal_id, expected_project_id=expected_project_id):
                row['status'] = 'running'
                row['execution_run_id'] = run_id
                row['updated_at'] = stamp
                claimed = dict(row)
                _write_locked(ident, rows)
                return claimed
    return None


def release_claim(
    ident: str,
    proposal_id: str,
    *,
    run_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> bool:
    """실행 시작에 실패해 선점을 되돌린다(`running` -> `approved`). `run_id` 가 주어지면 일치할 때만 되돌린다."""
    stamp = _now_iso(now)
    with _proposals_lock(ident):
        rows = _read_locked(ident)
        for row in rows:
            if row.get('id') != proposal_id or row.get('status') != 'running':
                continue
            if run_id is not None and row.get('execution_run_id') != run_id:
                return False
            row['status'] = 'approved'
            row['execution_run_id'] = None
            row['updated_at'] = stamp
            _write_locked(ident, rows)
            return True
    return False


def _sync_source_terminal(
    src_routine: str,
    src_prop: str,
    *,
    status: str,
    run_id: Optional[str],
    pr_url: Optional[str],
    branch: Optional[str],
    stamp: str,
) -> bool:
    """종료된 대상 사본의 최종 상태를 아직 `forwarded`/`forwarding` 인 원본 행에 멱등 반영한다."""
    try:
        with _proposals_lock(src_routine):
            srows = _read_locked(src_routine)
            changed = False
            for srow in srows:
                if srow.get('id') != src_prop:
                    continue
                if srow.get('status') == status and (not run_id or srow.get('execution_run_id') == run_id):
                    break
                if srow.get('status') not in ('forwarded', 'forwarding', 'approved', 'running'):
                    break
                srow['status'] = status
                if run_id:
                    srow['execution_run_id'] = run_id
                if pr_url:
                    srow['pr_url'] = pr_url
                if branch:
                    srow['branch'] = branch
                srow['updated_at'] = stamp
                changed = True
                break
            if changed:
                _write_locked(src_routine, srows)
            return True
    except (OSError, ValueError):
        return False


def _clear_source_sync_pending(ident: str, proposal_ids: set[str], *, stamp: str) -> None:
    """원본 동기화가 확정된 대상 사본의 `source_sync_pending` 표지를 제거해 정상 보관 정리에 넘긴다."""
    if not proposal_ids:
        return
    try:
        with _proposals_lock(ident):
            rows = _read_locked(ident)
            changed = False
            for row in rows:
                if row.get('id') in proposal_ids and row.pop('source_sync_pending', None) is not None:
                    row['updated_at'] = stamp
                    changed = True
            if changed:
                _write_locked(ident, rows)
    except (OSError, ValueError):
        pass


def recover_orphaned_running(
    ident: str,
    active_run_ids: set[str],
    *,
    run_exists_fn: Optional[Callable[[str], bool]] = None,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """실행 중인 핸들이 없는 고아 `running` 제안을 복구하고, 종료된 전달 사본과 원본 `forwarded` 상태를 재동기화한다.

    호출자는 반드시 해당 루틴의 `run.lock` 을 쥔 상태에서 부른다.
    - run 기록이 한 번도 시작되지 않았다면(`run_exists_fn` 거짓) `approved` 로 안전하게 되돌린다.
    - run 이 이미 시작됐으나 검증 없이 끊겼다면 `failed` 로 마감한다.
    - 대상 사본이 이미 `completed`/`failed`/`rejected` 로 종료됐는데 원본 저장 실패로 `forwarded` 에 남아 있으면
      양방향(대상 큐 스캔 · 원본 큐 스캔)으로 종료 상태를 재동기화하고, 동기화가 끝난 뒤 대상 사본의
      `source_sync_pending` 을 내려 보관 한도 정리를 허용한다.
    """
    stamp = _now_iso(now)
    recovered: list[dict[str, Any]] = []
    source_updates: list[tuple[str, str, str, str, Optional[str], Optional[str], Optional[str]]] = []
    dest_cache: dict[str, Optional[dict[str, dict[str, Any]]]] = {}
    src_cache: dict[str, Optional[dict[str, dict[str, Any]]]] = {}

    with _proposals_lock(ident):
        rows = _read_locked(ident)
        changed = False
        for row in rows:
            status = row.get('status')
            if status == 'running':
                exec_rid = row.get('execution_run_id')
                if isinstance(exec_rid, str) and exec_rid in active_run_ids:
                    continue
                started = bool(exec_rid and run_exists_fn is not None and run_exists_fn(str(exec_rid)))
                if started:
                    row['status'] = 'failed'
                    if row.get('source_routine_id') and row.get('source_proposal_id') and row.get('source_routine_id') != ident:
                        row['source_sync_pending'] = True
                        source_updates.append((
                            str(row['id']), str(row['source_routine_id']), str(row['source_proposal_id']),
                            'failed', str(exec_rid), row.get('pr_url'), row.get('branch'),
                        ))
                else:
                    row['status'] = 'approved'
                    row['execution_run_id'] = None
                row['updated_at'] = stamp
                recovered.append(dict(row))
                changed = True
            elif status in ('completed', 'failed', 'rejected'):
                # 대상 큐 쪽에서 종료된 사본의 원본이 아직 forwarded/forwarding 에 남아 있으면 재동기화 대상으로 수집한다.
                src_routine = row.get('source_routine_id')
                src_prop = row.get('source_proposal_id')
                if isinstance(src_routine, str) and isinstance(src_prop, str) and src_routine != ident:
                    if src_routine not in src_cache:
                        try:
                            src_cache[src_routine] = {r['id']: r for r in _read_locked(src_routine)}
                        except (OSError, ValueError):
                            src_cache[src_routine] = None
                    src_map = src_cache[src_routine]
                    if src_map is None:
                        # 일시적인 원본 읽기 실패 — source_sync_pending 표지를 절대 해제하지 않고 다음 tick 에서 재시도한다.
                        continue
                    srow = src_map.get(src_prop)
                    if isinstance(srow, dict) and srow.get('status') in ('forwarded', 'forwarding'):
                        source_updates.append((
                            str(row['id']), src_routine, src_prop, str(status),
                            row.get('execution_run_id'), row.get('pr_url'), row.get('branch'),
                        ))
                    elif row.get('source_sync_pending') is True:
                        row.pop('source_sync_pending', None)
                        changed = True
            elif status == 'forwarded':
                # 원본 큐 쪽에서도 연결된 대상 사본이 이미 종료됐으면 즉시 원본을 종료 상태로 끌어온다.
                dest_routine = row.get('target_routine_id')
                fwd_id = row.get('forwarded_proposal_id')
                if isinstance(dest_routine, str) and isinstance(fwd_id, str) and dest_routine != ident:
                    if dest_routine not in dest_cache:
                        try:
                            dest_cache[dest_routine] = {r['id']: r for r in _read_locked(dest_routine)}
                        except (OSError, ValueError):
                            dest_cache[dest_routine] = {}
                    drow = dest_cache[dest_routine].get(fwd_id)
                    if isinstance(drow, dict) and drow.get('status') in ('completed', 'failed', 'rejected'):
                        row['status'] = drow['status']
                        if drow.get('execution_run_id'):
                            row['execution_run_id'] = drow['execution_run_id']
                        if drow.get('pr_url'):
                            row['pr_url'] = drow['pr_url']
                        if drow.get('branch'):
                            row['branch'] = drow['branch']
                        row['updated_at'] = stamp
                        recovered.append(dict(row))
                        changed = True
        if changed:
            _write_locked(ident, rows)

    synced_dest_ids: set[str] = set()
    for dest_id, src_routine, src_prop, new_status, exec_rid, pr_url, branch in source_updates:
        if _sync_source_terminal(
            src_routine, src_prop, status=new_status, run_id=exec_rid, pr_url=pr_url, branch=branch, stamp=stamp,
        ):
            synced_dest_ids.add(dest_id)
    _clear_source_sync_pending(ident, synced_dest_ids, stamp=stamp)
    return recovered


def complete_proposal(
    ident: str,
    proposal_id: str,
    *,
    succeeded: bool,
    run_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    pr_url: Optional[str] = None,
    branch: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """정확한 `execution_run_id` 를 가진 `running` 제안만 최종 상태(`completed`/`failed`)로 확정하고 출처 제안을 함께 갱신한다."""
    stamp = _now_iso(now)
    updated: Optional[dict[str, Any]] = None
    source_routine: Optional[str] = None
    source_proposal: Optional[str] = None
    guard_run = expected_run_id if expected_run_id is not None else run_id
    if not isinstance(guard_run, str) or not guard_run:
        return None
    with _proposals_lock(ident):
        rows = _read_locked(ident)
        for row in rows:
            if row.get('id') != proposal_id:
                continue
            if row.get('status') != 'running':
                return None
            if row.get('execution_run_id') != guard_run:
                return None
            row['status'] = 'completed' if succeeded else 'failed'
            row['execution_run_id'] = run_id or guard_run
            if pr_url:
                row['pr_url'] = pr_url
            if branch:
                row['branch'] = branch
            row['updated_at'] = stamp
            source_routine = row.get('source_routine_id')
            source_proposal = row.get('source_proposal_id')
            if source_routine and source_proposal and source_routine != ident:
                # 원본 동기화가 확정되기 전에 대상 큐 보관 한도가 방금 종료된 사본을 지우지 않도록 표지한다.
                row['source_sync_pending'] = True
            updated = dict(row)
            break
        if updated is not None:
            _write_locked(ident, rows)

    if source_routine and source_proposal and source_routine != ident and updated is not None:
        if _sync_source_terminal(
            source_routine, source_proposal, status=updated['status'],
            run_id=updated.get('execution_run_id'), pr_url=pr_url, branch=branch, stamp=stamp,
        ):
            _clear_source_sync_pending(ident, {proposal_id}, stamp=stamp)
            updated.pop('source_sync_pending', None)
    return updated
