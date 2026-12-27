"""AU1 조회 투영. 스파이크의 WSL·시간·익명화 코드를 재사용하며 외부에는 쓰지 않는다."""
from __future__ import annotations

import copy
import json
import ntpath
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from backend import hostpath, redact, reports, roster, storage
from backend.automations import authoring, store
from backend.automations.inventory.classify import Rules
from backend.automations.inventory.model import stable_id
from backend.automations.inventory.redact import anon_tag, sanitize_field
from backend.automations.inventory.runner import STARTUP_QUERY, TASK_QUERY, run_readonly
from backend.automations.inventory.sources import wsl
from backend.automations.inventory.timeutil import CRON_EXPR_RE, normalize_iso
from backend.automations.schedule import every_text
from backend.hermes_import import discovery

detect_hermes = discovery.detect

# 스파이크 §9의 결정 대기 다섯 항목. 외부 파일 정리는 어떤 값에서도 수행하지 않는다.
INVENTORY_POLICY = {
    'hermes_read': 'jobs.json',
    'show_unknown_owners': True,
    'old_traces': 'display_only',
    'gateway': 'hidden_service',
    'names': 'declared_only',
}
SOURCE_SECONDS = 45
CACHE_SECONDS = 60
MAX_ROWS = 5000


def safe(value):
    return sanitize_field(redact.audit_text(str(value if value is not None else ''), data_root=storage.root()), limit=500)


def read_config():
    path = storage.root() / 'config/automation-owners.json'
    if not path.is_file():
        return {}
    if path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise ValueError('Invalid owner rules')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Invalid owner rules')
    for key in ('hermes_profiles', 'owners', 'inferred_owners'):
        if key in data and (not isinstance(data[key], dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in data[key].items())):
            raise ValueError('Invalid owner rules')
    if 'hermes_job_names' in data and (not isinstance(data['hermes_job_names'], list) or any(not isinstance(n, str) for n in data['hermes_job_names'])):
        raise ValueError('Invalid owner rules')
    return data


def model_declarations():
    """가용성·로그인 프로브를 부르지 않고 선언된 명령만 읽는다."""
    file = storage.registry_dir() / 'models.json'
    if not file.is_file():
        return []
    if file.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Model declarations are too large')
    data = store.read(file, [])
    if not isinstance(data, list):
        raise ValueError('Invalid model declarations')
    return [m for m in data if isinstance(m, dict) and isinstance(m.get('id'), str)]


def rules_for(config):
    return Rules(hermes_profiles=config.get('hermes_profiles', {}),
                 hermes_job_names=frozenset(config.get('hermes_job_names', [])))


def interval_schedule_label(schedule):
    if not isinstance(schedule, dict):
        return None
    kind = str(schedule.get('kind') or '').strip().lower()
    if kind not in ('interval', 'every'):
        return None
    for key, unit in (('minutes', 'minute'), ('interval_minutes', 'minute'), ('hours', 'hour'), ('interval_hours', 'hour'),
                      ('days', 'day'), ('seconds', 'second'), ('every_seconds', 'second')):
        val = schedule.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            if unit == 'second' and val % 3600 == 0:
                val, unit = val // 3600, 'hour'
            elif unit == 'second' and val % 60 == 0:
                val, unit = val // 60, 'minute'
            return f'Every {unit}' if val == 1 else f'Every {val} {unit}s'
    return None


def schedule_label(expr):
    if not isinstance(expr, str):
        return None
    if not CRON_EXPR_RE.fullmatch(expr.strip()):
        moment = normalize_iso(expr, timezone.utc)
        return 'At ' + moment if moment else 'Unknown schedule'
    parts = expr.split()
    if len(parts) == 5 and parts[2:] == ['*', '*', '*'] and parts[0].isdigit() and 0 <= int(parts[0]) < 60:
        if parts[1].isdigit() and 0 <= int(parts[1]) < 24:
            return f'Every day at {int(parts[1]):02}:{int(parts[0]):02}'
        if parts[1] == '*':
            return f'Every hour at minute {int(parts[0])}'
    return expr


def owner(ident=None, name=None, *, kind='agent', confidence='exact'):
    return {'id': ident, 'kind': kind if ident else 'unknown',
            'name': safe(name or ident) if ident else 'Unknown owner',
            'confidence': confidence if ident else 'unknown'}


def row(source, ref, *, name, kind='routine', schedule=None, enabled=None, status=None,
        next_run=None, last=None, details=None, system=False):
    result = {'status': safe((last or {}).get('status')) or 'unknown',
              'at': normalize_iso((last or {}).get('at'), timezone.utc)}
    for key in ('code', 'run_id', 'reason'):
        if (last or {}).get(key) is not None:
            result[key] = safe(last[key])
    return {'id': stable_id(source, str(ref)), 'name': safe(name), 'kind': kind,
            'owner': owner(), 'source': source, 'source_ref': safe(ref), 'schedule': safe(schedule) or None,
            'next_run': normalize_iso(next_run, timezone.utc), 'last_result': result,
            'enabled': enabled if isinstance(enabled, bool) else None, 'status': safe(status) or ('enabled' if enabled else 'paused' if enabled is False else 'unknown'),
            'system': system, 'read_only_reason': 'Nabla service' if system and source == 'nabla' else 'Read-only source',
            'details': details or {}}


class Inventory:
    """앱마다 한 캐시. 실행기·시계·탐지·파일 위치는 시험에서 주입한다."""

    def __init__(self, *, run=None, now=None, detect=None, startup=None):
        self.run = run or run_readonly
        self.now = now or (lambda: datetime.now().astimezone())
        self.detect = detect or detect_hermes
        self.startup = startup
        self.mock = bool(os.environ.get('NABLA_MOCK')) and run is None and detect is None
        self.lock = threading.Lock()
        self.cached = None
        self.cached_at = 0
        self.root = None
        self.source_deadline = None

    def check_deadline(self):
        if self.source_deadline is not None and time.monotonic() >= self.source_deadline:
            raise TimeoutError('Inventory source deadline reached')

    def command(self, *, scan_stopped=False):
        deadline = self.source_deadline or time.monotonic() + SOURCE_SECONDS

        def run(argv, timeout=15, env=None):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Inventory source deadline reached')
            from backend.automations.inventory.runner import is_readonly
            if not is_readonly(argv):
                raise PermissionError('Inventory command is not on the read-only allowlist')
            # 명시 scan 요청에서만 전체 목록을 사용한다. 일반 refresh에 이 선택을 기억하지 않는다.
            if scan_stopped and argv[1:] in (['-l', '--running', '-q'], ['--list', '--running', '--quiet']):
                argv = [argv[0], '--list', '--quiet']
            kwargs = {'timeout': min(timeout, remaining)}
            if self.run is run_readonly:
                kwargs['allow_stopped'] = scan_stopped
            return self.run(argv, **kwargs)
        run.checks_running = self.run is run_readonly and not scan_stopped  # type: ignore[attr-defined]
        return run

    def hermes(self, rules, scan):
        data = self.detect(run=self.command(scan_stopped=scan), inventory_status=True, deadline=self.source_deadline)
        rows, errors = [], []
        for profile in data.get('profiles', []):
            self.check_deadline()
            label = rules.hermes_profile_label(profile['profile'])
            ref = anon_tag('profile', str(profile.get('host')) + str(profile.get('distro')) + str(profile['home']))
            if profile.get('error'):
                errors.append({'source': 'hermes', 'message': ref + ': Cannot read this profile safely'})
                continue
            for job in profile.get('jobs', []):
                self.check_deadline()
                schedule = job.get('schedule') or {}
                expr = schedule if isinstance(schedule, str) else schedule.get('expr') or schedule.get('run_at')
                name = job.get('name') if job.get('name') in rules.hermes_job_names else 'job-' + job['id']
                label_schedule = schedule_label(expr) or interval_schedule_label(schedule)
                item = row('hermes', ref + ':' + job['id'], name=name, schedule=label_schedule,
                           enabled=job.get('enabled') and job.get('state') != 'completed', status=job.get('state') or None,
                           next_run=normalize_iso(job.get('next_run_at'), timezone.utc),
                           last={'status': safe(job.get('last_status')) or 'unknown',
                                 'at': normalize_iso(job.get('last_run_at'), timezone.utc)},
                           details={'profile': label, 'location': '<hermes>/' + label,
                                    'schedule_raw': safe(expr) if label_schedule != 'Unknown schedule' else None,
                                    'timezone': safe(job.get('timezone') or (schedule.get('timezone') if isinstance(schedule, dict) else None) or profile.get('timezone'))})
                item['_profile'] = profile
                item['_job_id'] = job['id']
                rows.append(item)
            if profile.get('gateway') != 'not detected':
                item = row('hermes_gateway', ref, name='Hermes gateway (' + label + ')', kind='service',
                           schedule='Always on', status=profile.get('gateway'),
                           system=INVENTORY_POLICY['gateway'] == 'hidden_service',
                           details={'profile': label, 'location': '<hermes>/' + label})
                item['_profile'] = profile
                rows.append(item)
        errors += [{'source': 'hermes', 'message': 'A Hermes discovery source is unavailable'} for _ in data.get('errors', [])]
        return rows, errors

    def windows(self):
        if sys.platform != 'win32':
            return [], []
        result = self.command()(['powershell', '-NoProfile', '-NonInteractive', '-Command', TASK_QUERY])
        if result.returncode:
            raise ValueError('Task Scheduler query failed')
        data = json.loads(result.stdout or '[]')
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            raise ValueError('Invalid Task Scheduler output')
        rows = []
        for task in data[:MAX_ROWS]:
            self.check_deadline()
            if not isinstance(task, dict) or str(task.get('path', '')).lower().startswith('\\microsoft\\'):
                continue
            name = str(task.get('name', ''))
            ref = str(task.get('path', '')) + name
            triggers = task.get('triggers') or []
            schedule = '; '.join('At sign-in' if t.get('type') == 'MSFT_TaskLogonTrigger' else
                                 safe(t.get('type', '').removeprefix('MSFT_Task').removesuffix('Trigger')) +
                                 (' ' + safe(t.get('start')) if t.get('start') else '') +
                                 (' / ' + safe(t.get('interval')) if t.get('interval') else '') for t in triggers)
            system = bool(re.search(r'(?i)(onedrive|update|updater|adobe|nvidia|edge|google)', name))
            system |= bool(re.search(r'(?i)^(Microsoft|Adobe|Google|NVIDIA|Intel|Realtek|Dell|Lenovo|HP Inc|AMD)\b', str(task.get('author') or '')))
            nabla_service = name in ('Nabla Backend', 'Nabla Frontend', 'Nabla Postgres')
            item = row('windows_task_scheduler', ref, name=ref, schedule=schedule or 'On trigger',
                       enabled=task.get('state') != 'Disabled', status=str(task.get('state') or 'unknown').lower(),
                       next_run=normalize_iso(task.get('next_run'), timezone.utc),
                       last={'status': 'never' if not task.get('last_run') else 'ok' if task.get('result') == 0 else 'error', 'code': task.get('result'),
                             'at': normalize_iso(task.get('last_run'), timezone.utc)},
                       system=system or nabla_service,
                       details={'actions': [{'execute': safe(a.get('execute')), 'arguments': safe(a.get('arguments'))} for a in task.get('actions') or []]})
            item['_executables'] = [a.get('execute') for a in task.get('actions') or []]
            if nabla_service:
                item['owner'] = owner('nabla', 'Nabla', kind='system')
                item['read_only_reason'] = 'Nabla service'
            rows.append(item)
        return rows, []

    def startup_items(self):
        if self.startup is None:
            if sys.platform != 'win32':
                return [], []
            base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData/Roaming') / 'Microsoft/Windows/Start Menu/Programs/Startup'
        else:
            base = Path(self.startup)
        rows = []
        links = {}
        if self.startup is None and any(base.glob('*.lnk')):
            result = self.command()(['powershell', '-NoProfile', '-NonInteractive', '-Command', STARTUP_QUERY])
            if result.returncode:
                raise ValueError('Startup shortcut query failed')
            data = json.loads(result.stdout or '[]')
            if isinstance(data, dict):
                data = [data]
            links = {r['name']: r.get('target') for r in data if isinstance(r, dict) and isinstance(r.get('name'), str)}
        # VBS의 Run 문자열에서 실행 파일만 뽑는다. 인자·다른 본문은 응답에 넣지 않는다.
        for path in sorted(base.glob('*'))[:MAX_ROWS]:
            self.check_deadline()
            if path.is_file() and not path.is_symlink():
                target = links.get(path.name)
                if path.suffix.lower() == '.vbs' and path.stat().st_size <= 128 * 1024:
                    text = path.read_text(encoding='utf-8-sig', errors='replace')
                    match = re.search(r'(?i)\.Run\s+"(?:""|\s)*(.+?\.(?:exe|cmd|bat|vbs))(?=[\s"]|$)', text)
                    target = match[1] if match else None
                item = row('startup', str(path), name=anon_tag('startup', path.name), schedule='At sign-in', enabled=True,
                           details={'location': '<startup>/' + anon_tag('startup', path.name), 'target': safe(target) or None,
                                    'note': 'Target unknown' if not target else None})
                item['_executables'] = [target] if target else []
                rows.append(item)
        return rows, []

    def wsl_items(self, rules, scan):
        if sys.platform != 'win32' or hostpath.no_wsl_distro():
            return [], []
        items, errors = wsl.collect(rules, self.now().tzinfo, run=self.command(scan_stopped=scan), now=self.now())
        rows = []
        for entry in items:
            value = entry.to_dict()
            item = row(value['source'], value['source_ref'], name=value['name'], kind=value['kind'],
                       schedule='Always on' if value['schedule'] == 'always-on' else value['schedule'],
                       enabled=value['enabled'], status=value['status'], next_run=value['next_run'], last=value['last_result'],
                       details=value['details'], system=bool(re.search(r'(?i)^(dbus|systemd|apt|snap|pulseaudio|pipewire|gpg)', value['name'])) or
                       value['source'].startswith('wsl_systemd') and entry._match_text.startswith(('/usr/lib/systemd/user/', '/lib/systemd/user/')))
            item['id'] = value['id']
            rows.append(item)
        return rows, errors

    def personal(self):
        rows = []
        last_times = reports.last_report_times()
        for agent in reports.list_agents():
            self.check_deadline()
            for duty in agent.get('duties') or []:
                last_at = last_times.get((agent['id'], duty['id']))
                due = reports.duty_due(duty, last=last_at, fallback=reports.parse_stamp(agent.get('created_at')) or self.now())
                item = row('personal', agent['id'] + ':' + duty['id'], name=duty.get('title') or duty['id'],
                           schedule='Reports ' + reports.cadence_phrase(duty.get('cadence'), duty.get('expected_at')),
                           next_run=due.isoformat() if due else None,
                           last={'status': 'received' if last_at else 'unknown', 'at': last_at.isoformat() if last_at else None},
                           details={'service': safe(agent.get('service')), 'expected_at': safe(duty.get('expected_at'))})
                item['owner'] = owner(agent.get('runtime_agent') or agent['id'], agent.get('name'))
                rows.append(item)
        return rows, []

    def nabla(self, rules):
        rows = []
        # store.list_definitions은 기존 스케줄러가 routine만 읽는 문이다. 그 계약을 바꾸지 않는다.
        for file in sorted((storage.registry_dir() / 'automations').glob('*.json'))[:MAX_ROWS]:
            self.check_deadline()
            try:
                definition = store.read(file)
                ident = definition.get('id')
                if definition.get('kind') not in ('routine', 'workflow') or not isinstance(ident, str) or not store.ID.fullmatch(ident):
                    continue
                bound, state = store.binding(ident), store.state(ident)
                completion = state.get('completion') or {}
                trigger = definition.get('trigger') or {}
                cron = trigger.get('cron') or trigger.get('expr')
                every = trigger.get('every_minutes')
                once_at = trigger.get('once_at') or trigger.get('at')
                item = row('nabla', ident, name=definition.get('name') or ident, kind=definition['kind'],
                           schedule=schedule_label(cron) or (every_text(every) if type(every) is int else None) or once_at or trigger.get('kind'),
                           enabled=definition.get('enabled'), next_run=state.get('next_run'),
                           last={'status': completion.get('result', 'unknown'), 'at': completion.get('at'), 'run_id': completion.get('run_id'),
                                 'reason': completion.get('reason')},
                           details={'timezone': safe(trigger.get('timezone')), 'schedule_raw': safe(cron or once_at),
                                    'runner': authoring.runner_of(definition),
                                    **({'mode': safe(definition.get('mode'))} if definition.get('mode') else {}),
                                    **({'project_id': safe(definition.get('project_id'))} if definition.get('project_id') else {}),
                                    'shadow': bool(bound.get('shadow')), 'paused_by_nabla': bool(bound.get('paused_by_nabla')),
                                    'source_profile': rules.hermes_profile_label((bound.get('source') or {}).get('profile') or ''),
                                    'run_profile': rules.hermes_profile_label((bound.get('run') or {}).get('profile') or '')})
                own = definition.get('owner') or {}
                team_id = own.get('team_id') or own.get('squad_id')        # `squad_id`: 옛 이름(D501) - 옛 정의 파일을 고쳐 쓰지 않고 읽는다
                item['owner'] = owner(own.get('agent_id') or team_id, kind='team' if team_id else 'agent')
                item['_binding'] = bound
                item['_automation_id'] = ident
                rows.append(item)
            except (OSError, ValueError, TypeError):
                continue
        return rows, []

    def build(self, *, scan_stopped=False, only_sources=None):
        config_error = False
        try:
            config = read_config()
        except (OSError, ValueError):
            config, config_error = {}, True
        rules = rules_for(config)
        rows, statuses = [], []
        all_sources = [('nabla', lambda: self.nabla(rules)), ('hermes', lambda: self.hermes(rules, scan_stopped)),
                       ('windows_task_scheduler', self.windows), ('startup', self.startup_items),
                       ('wsl', lambda: self.wsl_items(rules, scan_stopped)), ('personal', self.personal)]
        chosen = [pair for pair in all_sources if only_sources is None or pair[0] in only_sources]
        for source, collect in chosen:
            try:
                self.source_deadline = time.monotonic() + SOURCE_SECONDS
                found, errors = ([], []) if self.mock and source not in ('nabla', 'personal') else collect()
                rows += found
                statuses.append({'source': source, 'status': 'error' if errors else 'ok' if found else 'not_detected',
                                 'count': len(found), 'errors': errors})
            except Exception:  # noqa: BLE001 - 오류 본문·stderr는 사용자 글을 포함할 수 있다
                statuses.append({'source': source, 'status': 'error', 'count': 0,
                                 'errors': [{'source': source, 'message': 'Cannot inspect this source safely'}]})
            finally:
                self.source_deadline = None
        if config_error:
            statuses.append({'source': 'owner_rules', 'status': 'error', 'count': 0, 'errors': [{'message': 'Cannot read owner rules safely'}]})
        statuses += self.attribute(rows, config)
        for item in rows:
            for key in list(item):
                if key.startswith('_'):
                    del item[key]
            # 어댑터와 귀속 처리 모두 끝난 뒤 경로·비밀을 다시 가린다. 자유 글을 캐시에 남기지 않는다.
            def scrub(value):
                if isinstance(value, str):
                    return safe(value)
                if isinstance(value, dict):
                    return {k: scrub(v) for k, v in value.items()}
                if isinstance(value, list):
                    return [scrub(v) for v in value]
                return value
            item.update(scrub(item))
        return {'items': rows[:MAX_ROWS], 'sources': statuses, 'as_of': self.now().isoformat(),
                'scanned_stopped_distributions': scan_stopped}

    def attribute(self, rows, config):
        failures = []
        try:
            agents = roster.list_agents()
        except (OSError, ValueError):
            agents = []
            failures.append({'source': 'owner_attribution', 'status': 'error', 'count': 0, 'errors': [{'message': 'Cannot read registered agents safely'}]})
        by_id = {a['id']: a for a in agents}
        try:
            models = {m['id']: m for m in model_declarations()}
        except (OSError, ValueError):
            models = {}
            failures.append({'source': 'model_declarations', 'status': 'error', 'count': 0, 'errors': [{'message': 'Cannot read model declarations safely'}]})
        imports = [r for r in rows if r['source'] == 'nabla' and r.get('_binding')]
        for item in rows:
            manual = (config.get('owners') or {}).get(item['id'])
            if isinstance(manual, str) and manual in by_id:
                item['owner'] = owner(manual, by_id[manual].get('name'))
                continue
            if item['owner']['id']:
                ident = item['owner']['id']
                if ident in by_id:
                    item['owner']['name'] = safe(by_id[ident].get('name') or ident)
                continue
            profile = item.get('_profile')
            candidates = []
            if profile:
                declared = (config.get('hermes_profiles') or {}).get(profile['profile'])
                if declared in by_id:
                    candidates.append(by_id[declared])
                paired = []
                for imported in imports:
                    src = imported['_binding'].get('source') or {}
                    if all(src.get(k) == profile.get(k) for k in ('home', 'host', 'distro')) and src.get('job_id') == item.get('_job_id'):
                        paired.append(imported)
                if paired:
                    item['details']['paired_automations'] = [p['_automation_id'] for p in paired]
                    if len({p['owner']['id'] for p in paired}) == 1:
                        item['owner'] = paired[0]['owner'].copy()
                        item['details'].update({'paired_automation': paired[0]['_automation_id'], **paired[0]['details']})
                    else:
                        item['details']['note'] = 'Conflicting imported Routine owners'
                        continue
                for agent in agents:
                    engine = agent.get('engine') or {}
                    model = models.get(engine.get('model_id')) or {}
                    command = (engine.get('headless') or {}).get('args') or engine.get('args') or model.get('args') or []
                    if not isinstance(command, list):
                        continue
                    engine_home = (engine.get('env') or {}).get('HERMES_HOME')
                    matched = any(command[i] == '--profile' and command[i+1] == profile['profile'] for i in range(len(command)-1))
                    hermes_command = engine.get('command') or model.get('command') or ''
                    is_hermes = engine.get('model_id') == 'hermes' or ntpath.basename(hermes_command).lower() in ('hermes', 'hermes.exe')
                    if matched and is_hermes and engine.get('wsl_distro') == profile.get('distro'):
                        if not engine_home or str(engine_home) == profile.get('home'):
                            candidates.append(agent)
            for exe in item.get('_executables') or []:
                if not exe:
                    continue
                for agent in agents:
                    engine = agent.get('engine') or {}
                    commands = [engine.get('command'), (models.get(engine.get('model_id')) or {}).get('command')]
                    if any(isinstance(c, str) and ntpath.isabs(c) and ntpath.normcase(ntpath.normpath(c)) == ntpath.normcase(ntpath.normpath(exe)) for c in commands):
                        candidates.append(agent)
            unique = {a['id']: a for a in candidates}
            if not item['owner']['id'] and len(unique) == 1:
                match = next(iter(unique.values()))
                item['owner'] = owner(match['id'], match.get('name'))
                if item['source'] != 'hermes_gateway':
                    item['system'] = False
            elif not item['owner']['id']:
                inferred = (config.get('inferred_owners') or {}).get(item['id'])
                if inferred in by_id:
                    item['owner'] = owner(inferred, by_id[inferred].get('name'), confidence='inferred')
        return failures

    def snapshot(self, *, refresh=False, scan_stopped=False, kind=None, owner_id=None, source=None, status=None, show_system=False):
        with self.lock:
            root = str(storage.root())
            fresh = not refresh and not scan_stopped and self.cached is not None and root == self.root and time.monotonic() - self.cached_at <= CACHE_SECONDS
            if not fresh and source == 'hermes' and not scan_stopped:
                # Routines 탭이 Hermes cron 만 빠르게 읽을 때 Task Scheduler · WSL 을 기다리지 않는다(전체 캐시는 덮지 않는다)
                data = self.build(scan_stopped=False, only_sources=('nabla', 'hermes'))
            else:
                if not fresh:
                    self.cached = self.build(scan_stopped=scan_stopped)
                    self.cached_at, self.root = time.monotonic(), root
                data = copy.deepcopy(self.cached)
        data['items'] = [r for r in data['items'] if
                         (show_system or not r['system']) and (INVENTORY_POLICY['show_unknown_owners'] or r['owner']['id']) and
                         (not kind or r['kind'] == kind or kind == 'routine' and r['kind'] == 'service') and
                         (not owner_id or r['owner']['id'] == owner_id) and (not source or r['source'] == source) and
                         (not status or r['status'] == status)]
        return data
