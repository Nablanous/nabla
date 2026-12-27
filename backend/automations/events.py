"""Team Routine 이벤트 트리거 검증 · 매칭 · 중복/쿨다운 판정(D704).

시간 일정(cron / once_at) 외에 CI 실패 · 이슈 라벨 · PR 리뷰 · 메모리 dream ·
제안 승인 이벤트를 받아 구독 중인 팀 루틴으로 전달한다.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend import atomic_io, filelock
from backend.automations import schedule, store

PUBLIC_EVENT_TYPES = (
    'ci_failed',
    'issue_labeled',
    'pr_review',
    'memory_dream',     # 보내는 곳이 없어 화면의 고르기에서 뺐다(D770) - 이미 저장한 Routine 을 읽으려고 이름만 남긴다
    'custom',
)
INTERNAL_EVENT_TYPES = (
    'proposal_approved',
)
EVENT_TYPES = (*PUBLIC_EVENT_TYPES, *INTERNAL_EVENT_TYPES)
MAX_LABELS = 20
MAX_SEEN_EVENTS = 100
COOLDOWN_DEFAULT = 300
COOLDOWN_MAX = 86400
_HEX_PROJECT = re.compile(r'^[0-9a-f]{16}$')
_DEDUPE_RE = re.compile(r'^[A-Za-z0-9._:/-]{1,128}$')
_HEAD_SHA = re.compile(r'^[0-9a-f]{40}$')


def _clean_text(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f'{name} must be text of 1 to {limit} characters')
    text = value.strip()
    if any((ord(ch) < 32 and ch not in ('\n', '\t')) or ord(ch) == 127 for ch in text):
        raise ValueError(f'{name} contains control characters')
    return text


def validate_config(value: Any) -> Optional[dict[str, Any]]:
    """Routine 정의의 `events` 칸 검증 · 정규화. None 이면 이벤트 구독 없음."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('events must be an object with types and optional labels and cooldown_seconds')
    unknown = sorted(set(value) - {'types', 'labels', 'cooldown_seconds'})
    if unknown:
        raise ValueError('Unknown events fields: ' + ', '.join(unknown))
    raw_types = value.get('types')
    if not isinstance(raw_types, list) or not raw_types:
        raise ValueError('events.types must be a non-empty list of supported event types')
    types: list[str] = []
    for item in raw_types:
        if not isinstance(item, str) or item not in EVENT_TYPES:
            raise ValueError('Unsupported event type: ' + str(item))
        if item not in types:
            types.append(item)
    out: dict[str, Any] = {'types': types}
    raw_labels = value.get('labels')
    if raw_labels is not None:
        if not isinstance(raw_labels, list) or len(raw_labels) > MAX_LABELS:
            raise ValueError(f'events.labels must be a list of at most {MAX_LABELS} labels')
        labels: list[str] = []
        for label in raw_labels:
            clean = _clean_text(label, 'events.labels item', 64)
            if clean not in labels:
                labels.append(clean)
        if labels:
            out['labels'] = labels
    cooldown = value.get('cooldown_seconds', COOLDOWN_DEFAULT)
    if cooldown is None:
        cooldown = COOLDOWN_DEFAULT
    if type(cooldown) is not int or not 0 <= cooldown <= COOLDOWN_MAX:
        raise ValueError(f'events.cooldown_seconds must be an integer from 0 to {COOLDOWN_MAX}')
    out['cooldown_seconds'] = cooldown
    return out


def validate_event(body: Any, *, allow_internal: bool = False) -> dict[str, Any]:
    """외부/내부 이벤트 입력을 검증 · 정규화한다.

    공개 API(`allow_internal=False`)는 `proposal_approved` 같은 내부 승인 신호와 `proposal_id` 를 거절한다.
    """
    if not isinstance(body, dict):
        raise ValueError('Event payload must be a JSON object')
    allowed_types = EVENT_TYPES if allow_internal else PUBLIC_EVENT_TYPES
    allowed_fields = {'type', 'project_id', 'routine_id', 'labels', 'dedupe_key', 'title', 'summary', 'ref'}
    if allow_internal:
        # `head` 는 PR 추적이 이벤트를 낸 때의 PR 끝 커밋이다 - 받는 쪽이 그 뒤에 올라간 새 커밋을 옛 실패로 다시 고치지 않게 견준다
        allowed_fields.update(('proposal_id', 'head'))
    unknown = sorted(set(body) - allowed_fields)
    if unknown:
        raise ValueError('Unknown event fields: ' + ', '.join(unknown))
    etype = body.get('type')
    if not isinstance(etype, str) or etype not in allowed_types:
        raise ValueError('type must be one of: ' + ', '.join(allowed_types))
    out: dict[str, Any] = {'type': etype}
    if body.get('project_id') is not None:
        pid = body['project_id']
        if not isinstance(pid, str) or not _HEX_PROJECT.fullmatch(pid):
            raise ValueError('project_id must be a 16-character hex project ID')
        out['project_id'] = pid
    if body.get('routine_id') is not None:
        rid = body['routine_id']
        if not isinstance(rid, str) or not store.ID.fullmatch(rid):
            raise ValueError('routine_id must be a valid routine ID')
        out['routine_id'] = rid
    if body.get('labels') is not None:
        raw_labels = body['labels']
        if not isinstance(raw_labels, list) or len(raw_labels) > MAX_LABELS:
            raise ValueError(f'labels must be a list of at most {MAX_LABELS} items')
        out['labels'] = [_clean_text(label, 'label', 64) for label in raw_labels]
    if body.get('dedupe_key') is not None:
        dk = body['dedupe_key']
        if not isinstance(dk, str) or not _DEDUPE_RE.fullmatch(dk):
            raise ValueError('dedupe_key must be 1 to 128 safe characters')
        out['dedupe_key'] = dk
    text_fields = (('title', 200), ('summary', 4000), ('ref', 240))
    if allow_internal:
        text_fields = (*text_fields, ('proposal_id', 64))
    for field, limit in text_fields:
        if body.get(field) is not None:
            out[field] = _clean_text(body[field], field, limit)
    if body.get('head') is not None:
        if not isinstance(body['head'], str) or not _HEAD_SHA.fullmatch(body['head']):
            raise ValueError('head must be a full commit SHA')
        out['head'] = body['head']
    return out


def matches_routine(definition: dict[str, Any], event: dict[str, Any]) -> bool:
    """이 이벤트가 이 Team Routine 을 깨워야 하는가."""
    if not isinstance(definition, dict) or definition.get('runner') != 'team' or definition.get('enabled') is not True:
        return False
    target_routine = event.get('routine_id')
    if target_routine is not None and definition.get('id') != target_routine:
        return False
    etype = event.get('type')
    routine_project = definition.get('project_id')
    event_project = event.get('project_id')
    if routine_project and target_routine is None:
        if event_project != routine_project:
            return False
    elif routine_project and event_project and event_project != routine_project:
        return False
    elif not routine_project and event_project and target_routine is None:
        return False

    cfg = definition.get('events') if isinstance(definition.get('events'), dict) else None
    if etype == 'proposal_approved' and definition.get('mode') == 'build':
        return True
    if not cfg or etype not in (cfg.get('types') or ()):
        return False
    wanted_labels = cfg.get('labels') or []
    if wanted_labels and etype == 'issue_labeled':
        given = {str(label).lower() for label in (event.get('labels') or [])}
        if not ({str(label).lower() for label in wanted_labels} & given):
            return False
    return True


def check_event_gate(definition: dict[str, Any], state: dict[str, Any], event: dict[str, Any], now: datetime) -> Optional[str]:
    """중복 키 또는 쿨다운 때문에 건너뛰어야 하면 그 사유를 돌려준다."""
    dk = event.get('dedupe_key')
    seen = state.get('seen_events') if isinstance(state.get('seen_events'), list) else []
    if dk and dk in seen:
        return 'event_duplicate'
    if event.get('type') == 'proposal_approved':
        return None
    cfg = definition.get('events') if isinstance(definition.get('events'), dict) else {}
    cooldown = cfg.get('cooldown_seconds', COOLDOWN_DEFAULT)
    last_at = state.get('last_event_at')
    if isinstance(cooldown, int) and cooldown > 0 and isinstance(last_at, str):
        try:
            elapsed = (now.astimezone(timezone.utc) - schedule.instant(last_at)).total_seconds()
            if elapsed < cooldown:
                return 'event_cooldown'
        except ValueError:
            pass
    return None


def remember_event(state: dict[str, Any], event: dict[str, Any], now: datetime) -> None:
    """처리한 이벤트의 시각과 중복 키를 상태에 남긴다(상한 안)."""
    state['last_event_at'] = now.astimezone(timezone.utc).isoformat()
    dk = event.get('dedupe_key')
    if dk:
        seen = [key for key in (state.get('seen_events') or []) if isinstance(key, str) and key != dk]
        seen.append(dk)
        state['seen_events'] = seen[-MAX_SEEN_EVENTS:]


# ── 다시 보낼 이벤트 보관함 ──────────────────────────────────────────────────
# 서버가 스스로 낸 이벤트(제안 승인 · PR 추적)는 받는 루틴이 마침 실행 중이거나 잠깐 막혀 있어도 사라지면 안 된다 - 보낸 쪽이 다시 보내지 않는다.
# 그런 건너뜀은 여기에 보관했다가 분 틱이 다시 보낸다. 파일은 `state.json` 과 따로다: 보관은 그 루틴의 `run.lock` 을 남이 쥔 동안 일어난다.
INBOX_MAX = 20
INBOX_TTL_SECONDS = 24 * 3600
INBOX_RETRY_BASE_SECONDS = 60
INBOX_RETRY_MAX_SECONDS = 30 * 60
#: 잠깐 뒤에는 풀릴 수 있는 건너뜀. 이 밖의 까닭(중복 · 대상 아님 · 승인된 제안 없음 · 격리를 못 거는 팀 …)은 다시 보내도 같다
TRANSIENT_SKIPS = frozenset({
    'overlap', 'busy', 'project_busy', 'event_cooldown', 'backoff_active', 'circuit_breaker', 'usage_limited', 'quota_reserved',
    'backpressure_pr_cap', 'worktree_unavailable', 'project_paused', 'daily_cap', 'autonomy_insufficient',
})


def event_key(event: dict[str, Any]) -> str:
    """보관함에서 같은 이벤트를 알아보는 열쇠 - 중복 키, 없으면 제안 id, 그것도 없으면 내용의 지문."""
    if isinstance(event.get('dedupe_key'), str) and event['dedupe_key']:
        return 'key:' + event['dedupe_key']
    if isinstance(event.get('proposal_id'), str) and event['proposal_id']:
        return 'proposal:' + event['proposal_id']
    text = json.dumps(event, ensure_ascii=False, sort_keys=True)
    return 'hash:' + hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]


def _inbox_rows(ident: str) -> list[dict[str, Any]]:
    try:
        rows = store.read(store.path('state', ident, 'inbox.json'), [])
    except (OSError, ValueError):
        return []
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get('event'), dict) and isinstance(row.get('key'), str)] \
        if isinstance(rows, list) else []


def _inbox_lock(ident: str):
    return filelock.exclusive(store.path('state', ident, 'inbox.lock'))


def _fresh(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    kept = []
    for row in rows:
        try:
            if (now - schedule.instant(str(row.get('queued_at')))).total_seconds() < INBOX_TTL_SECONDS:
                kept.append(row)
        except ValueError:
            continue
    return kept


def enqueue(ident: str, event: dict[str, Any], now: datetime) -> bool:
    """건너뛴 이벤트를 다시 보낼 수 있게 보관한다. 이미 있는 이벤트는 그대로 두고 False 다."""
    current = now.astimezone(timezone.utc)
    key = event_key(event)
    with _inbox_lock(ident):
        rows = _fresh(_inbox_rows(ident), current)
        if any(row['key'] == key for row in rows):
            return False
        rows.append({
            'key': key, 'event': event, 'queued_at': current.isoformat(), 'attempts': 0,
            'next_try_at': (current + timedelta(seconds=INBOX_RETRY_BASE_SECONDS)).isoformat(),
        })
        atomic_io.write_json(store.path('state', ident, 'inbox.json'), rows[-INBOX_MAX:])
    return True


def pending(ident: str, now: datetime) -> list[dict[str, Any]]:
    """지금 다시 보낼 차례인 보관 이벤트 - 오래된 것부터. 기한(24시간)이 지난 것은 지우고 뺀다."""
    file = store.path('state', ident, 'inbox.json')
    if not file.is_file():
        return []
    current = now.astimezone(timezone.utc)
    with _inbox_lock(ident):
        rows = _inbox_rows(ident)
        kept = _fresh(rows, current)
        if len(kept) != len(rows):
            atomic_io.write_json(file, kept)
    due = []
    for row in kept:
        try:
            if schedule.instant(str(row.get('next_try_at'))) <= current:
                due.append(row)
        except ValueError:
            due.append(row)
    return due


def retry_after(attempts: int) -> timedelta:
    """잠깐의 까닭으로 건너뛴 것을 다시 볼 때까지 - 1분에서 30분까지 두 배씩이다."""
    return timedelta(seconds=min(INBOX_RETRY_MAX_SECONDS, INBOX_RETRY_BASE_SECONDS * (2 ** min(attempts, 10))))


def settle(ident: str, key: str, *, retry: bool, now: datetime) -> None:
    """다시 보낸 결과를 적는다 - `retry` 면 다음 시각을 뒤로 미루고(1분에서 30분까지 두 배씩), 아니면 그 이벤트를 지운다."""
    current = now.astimezone(timezone.utc)
    with _inbox_lock(ident):
        rows = _inbox_rows(ident)
        out = []
        for row in rows:
            if row['key'] != key:
                out.append(row)
            elif retry:
                attempts = int(row.get('attempts') or 0) + 1
                out.append({**row, 'attempts': attempts, 'next_try_at': (current + retry_after(attempts)).isoformat()})
        atomic_io.write_json(store.path('state', ident, 'inbox.json'), out)
