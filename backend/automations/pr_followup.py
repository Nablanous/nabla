"""열린 팀 루틴 PR을 읽고 상태와 후속 이벤트를 계산한다 (D704)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from backend.automations.schedule import UTC, instant
from backend.executor.adapters.cli_common import clean_env, run_sync

POLL_SECONDS = 300
MAX_READS = 10

_PR_URL = re.compile(r'https://github\.com/[A-Za-z0-9-]+/(?!\.{1,2}/)[A-Za-z0-9_.-]+/pull/[1-9][0-9]*')
_BRANCH = re.compile(r'routine/[a-z0-9-]{1,64}')
_SHA = re.compile(r'[0-9a-f]{40}')
_CHECK_FAILURES = ('FAILURE', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE')
_CHECK_SUCCESSES = ('SUCCESS', 'NEUTRAL', 'SKIPPED')
_OLDEST = datetime.min.replace(tzinfo=UTC)


def _read_instant(value: Any) -> Optional[datetime]:
    if isinstance(value, str):
        try:
            return instant(value)
        except (ValueError, OverflowError):
            pass
    return None


def _check_time(check: dict[str, Any]) -> Optional[datetime]:
    return _read_instant(check.get('completedAt')) or _read_instant(check.get('startedAt'))


def summarize_checks(rollup: Any) -> tuple[str, list[str]]:
    if not isinstance(rollup, list):
        return 'none', []

    # 같은 이름이라도 워크플로가 다르거나 종류(CheckRun · StatusContext)가 다르면 다른 체크다 - 이름 하나로 접으면 한쪽의 실패가 다른 쪽의 성공에 덮인다.
    # 같은 체크의 재실행은 끝난(없으면 시작한) 시각이 늦은 것이 이긴다. GitHub 는 목록의 순서를 약속하지 않는다. 시각을 모르면 목록에서 뒤의 것이다
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for check in rollup:
        if not isinstance(check, dict):
            continue
        kind = check.get('__typename')
        if kind not in ('CheckRun', 'StatusContext'):
            continue
        name = check.get('name' if kind == 'CheckRun' else 'context')
        if not isinstance(name, str) or not name:
            continue
        workflow = check.get('workflowName') if isinstance(check.get('workflowName'), str) else ''
        key = (kind, workflow, name)
        held = latest.get(key)
        if held is not None:
            mine, theirs = _check_time(check), _check_time(held)
            if mine is not None and theirs is not None and mine < theirs:
                continue
        latest[key] = check

    failures: list[str] = []
    pending = passing = False
    for (_, _, name), check in latest.items():
        if check.get('__typename') == 'CheckRun':
            conclusion = check.get('conclusion')
            status = check.get('status')
            # 자체 실행기 대기열을 정리하려고 취소하는 경우가 있어 CANCELLED와 STALE은 무시한다.
            if conclusion in ('CANCELLED', 'STALE'):
                continue
            failed = conclusion in _CHECK_FAILURES
            pending |= isinstance(status, str) and bool(status) and status != 'COMPLETED'
            passing |= status == 'COMPLETED' and conclusion in _CHECK_SUCCESSES
        else:
            state = check.get('state')
            failed = state in ('FAILURE', 'ERROR')
            pending |= state in ('PENDING', 'EXPECTED')
            passing |= state == 'SUCCESS'
        if failed:
            failures.append(name[:120])

    if failures:
        return 'failing', list(dict.fromkeys(failures))[:10]
    if pending:
        return 'pending', []
    if passing:
        return 'passing', []
    return 'none', []


def _read_json(args: list[str], repo: Optional[Path]) -> Any:
    try:
        env = clean_env()
        env.update(GIT_TERMINAL_PROMPT='0')
        result = run_sync(
            ['gh', 'pr', *args], timeout=15, env=env,
            cwd=repo if repo is not None and repo.is_dir() else None,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def read_pr(pr_url: str, repo: Optional[Path]) -> Optional[dict[str, Any]]:
    if os.environ.get('NABLA_MOCK') or not isinstance(pr_url, str) or not _PR_URL.fullmatch(pr_url):
        return None
    doc = _read_json([
        'view', pr_url, '--json', 'number,state,isDraft,headRefOid,reviewDecision,statusCheckRollup',
    ], repo)
    if not isinstance(doc, dict):
        return None

    state = doc.get('state')
    number = doc.get('number')
    if state not in ('OPEN', 'MERGED', 'CLOSED') or type(number) is not int or not 0 < number < 2**31:
        return None
    head = doc.get('headRefOid')
    head = head.lower() if isinstance(head, str) and head.isascii() else ''
    review = doc.get('reviewDecision')
    checks, failing = summarize_checks(doc.get('statusCheckRollup'))
    return {
        'number': number,
        'state': state.lower(),
        'draft': doc.get('isDraft') is True,
        'head': head if _SHA.fullmatch(head) else None,
        'review': review.lower() if review in ('APPROVED', 'CHANGES_REQUESTED', 'REVIEW_REQUIRED') else 'none',
        'checks': checks,
        'failing': failing,
    }


def find_pr(branch: str, repo: Optional[Path]) -> Optional[str]:
    if os.environ.get('NABLA_MOCK') or not isinstance(branch, str) or not _BRANCH.fullmatch(branch):
        return None
    rows = _read_json(['list', '--head', branch, '--state', 'all', '--json', 'url,state', '--limit', '1'], repo)
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    url = rows[0].get('url')
    return url if isinstance(url, str) and _PR_URL.fullmatch(url) else None


def _open_items(state: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for item in state.get('open_prs') or []:
        if isinstance(item, dict) and item.get('status', 'open') == 'open':
            yield item


def due(state: dict[str, Any], now: datetime) -> bool:
    if next(_open_items(state), None) is None:
        return False
    last = _read_instant(state.get('pr_followup_at'))
    return last is None or (now - last).total_seconds() >= POLL_SECONDS


def targets(state: dict[str, Any]) -> list[dict[str, Any]]:
    # 읽기를 시도한 시각으로 줄을 세운다. 읽힌 시각으로 세우면 계속 읽기에 실패하는 항목들이 앞자리를 차지해 뒤의 PR 을 영영 못 읽는다
    def last_try(item: dict[str, Any]) -> datetime:
        return _read_instant(item.get('tried_at')) or _read_instant(item.get('checked_at')) or _OLDEST

    return deepcopy(sorted(_open_items(state), key=last_try)[:MAX_READS])


def reconcile(
    state: dict[str, Any], readings: dict[str, Optional[dict[str, Any]]], now: datetime,
    *, emit: frozenset[str] = frozenset(('ci_failed', 'pr_review')),
) -> tuple[bool, list[dict[str, Any]]]:
    """`emit` 은 지금 이벤트로 낼 종류다. 루틴이 꺼져 있거나 그 종류를 구독하지 않으면 뺀다 - 내지 않은 실패는 `notified` 에 적지 않아,
    나중에 켜거나 구독하면 같은 head 의 실패가 그때 나간다."""
    checked_at = now.astimezone(UTC).isoformat()
    state['pr_followup_at'] = checked_at
    changed = False
    events = []
    for item in _open_items(state):
        branch = item.get('branch')
        if not isinstance(branch, str) or branch not in readings:
            continue
        item['tried_at'] = checked_at
        reading = readings[branch]
        if reading is None:
            continue

        head = reading['head']
        fields = {
            'status': reading['state'],
            'checks': reading['checks'],
            'failing': list(reading['failing']),
            'review': reading['review'],
            'head': head,
            'head_moved': head != item.get('commit'),
            'checked_at': checked_at,
        }
        changed |= any(key not in item or item.get(key) != value for key, value in fields.items())
        item.update(fields)

        pr_url = item.get('pr_url')
        if fields['status'] != 'open' or fields['head_moved'] or not head or not pr_url:
            continue

        notified = list(item.get('notified') or [])
        candidates = (
            (fields['checks'] == 'failing', 'ci', 'ci_failed', f'CI failed on {pr_url}',
             ', '.join(fields['failing'])[:1000]),
            (fields['review'] == 'changes_requested', 'review', 'pr_review', f'Changes requested on {pr_url}',
             'A reviewer requested changes.'),
        )
        for triggered, kind, event_type, title, summary in candidates:
            key = f'{kind}:{head[:12]}'
            if triggered and event_type in emit and key not in notified:
                events.append({
                    'type': event_type,
                    'dedupe_key': f"pr-{reading['number']}-{head[:12]}-{kind}",
                    'title': title,
                    'summary': summary,
                    'ref': pr_url,
                    'branch': branch,
                    'head': head,
                })
                notified.append(key)
                item['notified'] = notified[-20:]
                changed = True
    return changed, events
