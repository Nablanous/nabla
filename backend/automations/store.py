"""Routine의 정의·바인딩·실행 장부. 정본 경로는 Builder Studio §11.5다."""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path

from backend import atomic_io, filelock, safepath, storage, team_compat

ID = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
# 가져온 Hermes Routine 의 기본이다. Nabla 에서 지은 것은 한 회차에 `RUNTIME_SECONDS` 까지 쓴다(`authoring.validate`)
DEFAULT_LIMITS = {'daily_runs': 48, 'runtime_seconds': 300, 'max_calls': 1, 'steps_per_run': 20}
RUNTIME_SECONDS = 3600
# 보고서는 5분, 팀은 15분이 기본이던 때의 정의에는 이 표가 없다. 그때는 화면에 이 칸이 없어, 그 값은 누가 고른 것이 아니라 기본값이다
LIMITS_SCHEMA = 2
_SHORT = {'agent': 300, 'team': 900}


def path(area: str, ident: str, filename: str | None = None) -> Path:
    if not ID.fullmatch(ident):
        raise ValueError('Invalid automation ID')
    base = {'definition': storage.registry_dir() / 'automations',
            'binding': storage.root() / 'config/automation-bindings',
            'state': storage.root() / 'automation-state'}[area]
    result = safepath.child(base, ident, '' if filename else '.json')
    if result is None:
        raise ValueError('Invalid automation path')
    if filename:
        result = safepath.child(result, filename)
        if result is None:
            raise ValueError('Invalid automation file path')
    return result


def read(file: Path, default=None):
    try:
        return json.loads(atomic_io.read_text(file))
    except FileNotFoundError:
        return {} if default is None else default


def _upgraded(row):
    """옛 판이 쓴 정의를 지금의 뜻으로 읽는다 - 파일은 다음에 고칠 때 바뀐다."""
    row = team_compat.upgrade_routine(row)
    if not isinstance(row, dict) or row.get('limits_schema') == LIMITS_SCHEMA or 'chat' in row or not isinstance(row.get('limits'), dict):
        return row
    if row['limits'].get('runtime_seconds') != _SHORT.get(row.get('runner'), object()):
        return row
    return {**row, 'limits': {**row['limits'], 'runtime_seconds': RUNTIME_SECONDS}}


def definition(ident):
    return _upgraded(read(path('definition', ident)))


def binding(ident):
    return normalize_binding(read(path('binding', ident)))


def normalize_binding(value):
    """옛 한 프로필 바인딩은 파일을 다시 쓰지 않고 두 참조로 해석한다."""
    if not value:
        return value
    fields = ('profile', 'home', 'host', 'distro', 'command')
    return {**value,
            'source': value.get('source', {k: value.get(k) for k in (*fields, 'job_id', 'fingerprint')}),
            'run': value.get('run', {k: value.get(k) for k in fields})}


def state(ident):
    return read(path('state', ident, 'state.json'))


def write_state(ident, data):
    atomic_io.write_json(path('state', ident, 'state.json'), data)


def definitions_lock(*, timeout=None):
    """정의 파일을 쓰는 모든 길(가져오기 · 켜기/끄기 · 삭제 · Del 의 작성)이 쥐는 한 잠금. 파일 이름은 가져오기만 있던 때의 것이다."""
    return filelock.exclusive(storage.root() / 'config/hermes-import.lock', timeout=timeout)


_EVENT_LIMIT = 1000
_events_held = threading.local()


@contextmanager
def events_lock(ident):
    """복합 트랜잭션이 이력을 원본 그대로 되돌릴 수 있도록 같은 스레드의 중첩 쓰기를 허용한다."""
    lock = path('state', ident, 'events.lock').resolve()
    held = getattr(_events_held, 'paths', None)
    if held is None:
        held = _events_held.paths = set()
    if lock in held:
        yield
        return
    with filelock.exclusive(lock):
        held.add(lock)
        try:
            yield
        finally:
            held.remove(lock)


def list_definitions():
    directory = storage.registry_dir() / 'automations'
    rows = []
    for p in sorted(directory.glob('*.json')):
        try:
            row = _upgraded(read(p))
            if isinstance(row, dict) and row.get('kind') == 'routine' and isinstance(row.get('id'), str) and ID.fullmatch(row['id']):
                rows.append(row)
        except (ValueError, OSError):
            continue
    return rows


def limits(value: dict | None = None) -> dict:
    value = value or {}
    if set(value) - set(DEFAULT_LIMITS):
        raise ValueError('Unknown limit')
    out = {**DEFAULT_LIMITS, **value}
    ranges = {'daily_runs': (1, 1440), 'runtime_seconds': (1, 86400), 'max_calls': (1, 100), 'steps_per_run': (1, 500)}
    for key, (lo, hi) in ranges.items():
        if type(out[key]) is not int or not lo <= out[key] <= hi:
            raise ValueError(f'Invalid {key} limit (expected {lo} to {hi})')
    return out


def event(ident: str, at: str, kind: str, **data):
    file = path('state', ident, 'events.json')
    with events_lock(ident):
        events = read(file, [])
        events.append({'at': at, 'event': kind, **data})
        atomic_io.write_json(file, events[-_EVENT_LIMIT:])


def request_recorded(ident, request_id):
    """정의 잠금 안에서 지금과 앞선 모든 생애의 승인 이력을 찾는다."""
    file = path('state', ident, 'events.json')
    if any(row.get('request_id') == request_id for row in read(file, [])):
        return True
    for archive in file.parent.glob('events.deleted-*.json'):
        if any(row.get('request_id') == request_id for row in read(path('state', ident, archive.name), [])):
            return True
    return False


def preserve_setup_request(ident, request_id, at):
    """정의를 지우기 전에, 삭제 한 줄을 더해도 남을 자리에 적용의 증거를 둔다."""
    with events_lock(ident):
        events = read(path('state', ident, 'events.json'), [])
        if not any(row.get('request_id') == request_id for row in events[1 - _EVENT_LIMIT:]):
            event(ident, at, 'automation.changed', request_id=request_id, approved_by='human')


def deleted_events_path(ident):
    archives = list(path('state', ident, 'events.json').parent.glob('events.deleted-*.json'))
    return max(archives, key=lambda p: (p.stat().st_mtime_ns, p.name)) if archives else None


def archive_deleted_events(ident, at, stamp, *, new_lifetime=False):
    """정의 삭제 뒤 이력을 보존한다. 재시도에서 삭제 이벤트를 겹치지 않고 재가져오기는 빈 이력으로 시작한다."""
    file = path('state', ident, 'events.json')
    with events_lock(ident):
        if not new_lifetime and not file.exists() and deleted_events_path(ident):
            return False
        events = read(file, [])
        if not events or not events[-1].get('deleted'):
            events.append({'at': at, 'event': 'automation.changed', 'deleted': True})
        atomic_io.write_json(file, events[-_EVENT_LIMIT:])
        atomic_io.rename(file, path('state', ident, 'events.deleted-' + stamp + '.json'))
        return True


def view(ident, *, row=None, status_state=None):
    from backend.automations import proposals
    from backend.usage_limit import USAGE_LIMITED_STATUS, classify_usage_limit, recorded_time

    if row is None:
        row = definition(ident)
    if not row:
        raise ValueError('Routine not found')
    status = dict((state(ident) if status_state is None else status_state) or {})
    ask = status.get('decision') or {}
    if ask.get('status') == 'waiting':
        from backend.automations import webhook

        if (not row.get('enabled') or row.get('decision_consent') != ask.get('consent')
                or (webhook.is_hook(row['trigger']) and not any(
                    item['id'] == ask['source'] and item['outcome'] == 'waiting' for item in webhook.requests(ident)))):
            status.pop('decision', None)
    if status.get('last_result') not in ('completed', 'ok') and status.get('last_status') != 'ok':
        completion = status.get('completion') if isinstance(status.get('completion'), dict) else {}
        ul = classify_usage_limit(status, provider='hermes',
                                  now=recorded_time(completion.get('at')) or recorded_time(status.get('last_run_at')))
        if ul is not None:
            status['status_detail'] = USAGE_LIMITED_STATUS
            status['usage_limit'] = ul
    bound = binding(ident)
    source, run = bound.get('source') or {}, bound.get('run') or {}
    out = {**row, 'status': status,
           'source': {k: source.get(k) for k in ('profile', 'host', 'distro', 'job_id')} |
                     {k: bound.get(k) for k in ('shadow', 'paused_by_nabla')},
           'run': {k: run.get(k) for k in ('profile', 'host', 'distro')},
           'can_pause_original': bool(status.get('successes', 0))}
    if row.get('runner') == 'team':
        out['pending_proposals'] = proposals.pending_count(ident)
    return out
