"""독립 실행 가능한 프로필 탐침. WSL에서도 같은 허용 목록만 직렬화한다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

SAFE_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')
SECRET = re.compile(
    r'(?i)(?:\b(?:sk|xox[baprs])-[_A-Za-z0-9-]{8,}|\bgh[pousr]_[A-Za-z0-9_]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bAIza[A-Za-z0-9_-]{20,}|'
    r'\b(?:api[_ -]?key|access[_ -]?token|bearer|password|secret|chat[_ -]?id)["\']?\s*[:=]\s*["\']?[^\s,;]+|'
    r'\bbearer\s+[A-Za-z0-9_.-]{8,}|\b\d{6,}:[A-Za-z0-9_-]{20,}|https?://[^\s/]+:[^\s/@]+@)')

# Hermes v0.20.2의 개별 도구 묶음만 허용한다. 집합·개인 MCP·위임은 암묵적으로 확장하지 않는다.
ROUTINE_TOOLSETS = ('web', 'vision', 'image_gen', 'terminal', 'file', 'skills',
                    'browser', 'tts', 'todo', 'session_search', 'code_execution')
CONTEXT_WARNING = ('Shadow runs repeat the task with this profile\'s credentials and allowed tools. '
                   'chat -q can still update profile memory and start background reviews; '
                   'use a dedicated worker profile for unattended jobs.')
DRIFT_WARNING = 'Unpinned provider/model drift guards cannot be preserved; pin both axes in Hermes first'


def routine_toolsets(selected=None):
    if selected and any(t not in ROUTINE_TOOLSETS for t in selected):
        raise ValueError('The requested toolsets cannot be preserved by the Routine allowlist')
    return list(selected or ROUTINE_TOOLSETS)


def hermes_command(home=None, *, wsl=False):
    home = Path(home) if home is not None else Path.home()
    candidates = [home / '.local/bin/hermes', home / '.hermes/hermes-agent/venv/bin/hermes',
                  Path('/usr/local/bin/hermes')] if wsl else []
    found = shutil.which('hermes')
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        resolved = candidate.resolve()
        if wsl and (str(candidate).startswith('/mnt/') or str(resolved).startswith('/mnt/') or
                    candidate.suffix.lower() in ('.exe', '.cmd', '.bat') or
                    resolved.suffix.lower() in ('.exe', '.cmd', '.bat')):
            continue
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def safe_text(value, cap=16000):
    text = str(value or '')
    return SECRET.sub('[redacted]', text)[:cap]


def name(value):
    text = str(value or '')
    return text if len(text) <= 120 and re.fullmatch(r'[A-Za-z0-9_./:+-]*', text) and not SECRET.search(text) else ''


def read_json(path):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return {}
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Source file is too large')
    for attempt in range(2):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except json.JSONDecodeError:
            if attempt:
                raise
            time.sleep(0.02)


def config_summary(home):
    # YAML 전부를 객체화하지 않는다. 필요한 이름과 boolean만 읽고 값 확장도 하지 않는다.
    out = {'model': '', 'provider': '', 'memory': {}, 'timezone': name(os.environ.get('HERMES_TIMEZONE')), 'cron_settings': []}
    path = home / 'config.yaml'
    if path.is_symlink() or not path.is_file():
        return out
    if path.stat().st_size > 1024 * 1024:
        raise ValueError('Config file is too large')
    section = ''
    parents = []
    block_indent = None
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        indent = len(line) - len(line.lstrip(' '))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        if not line.startswith((' ', '\t')):
            section = line.partition(':')[0].strip()
        key, sep, raw = line.strip().partition(':')
        literal = raw.strip().split(' #')[0].strip()
        value = literal.strip('\"\'')
        if sep and literal.startswith(('|', '>')):
            block_indent = indent
        while parents and parents[-1][0] >= indent:
            parents.pop()
        config_key = '.'.join([p[1] for p in parents] + [key])
        if sep and not value and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            parents.append((indent, key))
        if sep and ((section == 'model' and key == 'default') or (section == 'model' and key == 'model')):
            out['model'] = name(value)
        elif sep and key == 'model' and value and not line.startswith((' ', '\t')):
            out['model'] = name(value)
        elif sep and section == 'model' and key == 'provider':
            out['provider'] = name(value)
        elif sep and config_key in ('memory_enabled', 'user_profile_enabled', 'memory.memory_enabled',
                                   'memory.user_profile_enabled', 'auxiliary.background_review.enabled') and literal.lower() in ('true', 'false'):
            out['memory'][config_key] = literal.lower() == 'true'
        elif sep and section == 'timezone' and key == 'timezone' and not out['timezone']:
            out['timezone'] = name(value)
        elif sep and ((section == 'cron' and key in ('model', 'model_provider') and value not in ('', 'null', 'None', '~')) or
                      (section == 'platform_toolsets' and key == 'cron' and value not in ('null', 'None', '~'))):
            # 값은 옮기지 않고 chat에서 사라질 명시 설정의 이름만 남긴다.
            out['cron_settings'].append(key)
    return out


def pid_alive(pid):
    if os.name == 'nt':
        # Windows의 os.kill(pid, 0)은 POSIX 생존 조회가 아니다. 조회 권한의 핸들만 연다.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return 'unknown' if ctypes.get_last_error() == 5 else 'stale'
        try:
            return 'running' if kernel.WaitForSingleObject(handle, 0) == 258 else 'stale'
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return 'running'
    except ProcessLookupError:
        return 'stale'
    except OSError:
        return 'unknown'


def inventory(root, *, include_status=False, deadline=None):
    root = Path(root).resolve()
    homes = [('default', root)]
    pdir = root / 'profiles'
    if pdir.is_dir() and not pdir.is_symlink():
        homes += [(p.name, p) for p in sorted(pdir.iterdir()) if p.is_dir() and not p.is_symlink() and SAFE_ID.fullmatch(p.name)]
    profiles = []
    for profile, home in homes:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError('Hermes inventory deadline reached')
        if not any((home / part).is_file() for part in ('config.yaml', 'cron/jobs.json', 'gateway_state.json')):
            continue
        try:
            summary = config_summary(home)
            raw = read_json(home / 'cron' / 'jobs.json')
            if not isinstance(raw, (list, dict)) or isinstance(raw, dict) and raw and not isinstance(raw.get('jobs'), list):
                raise ValueError('Unrecognized cron file format')
            jobs = raw if isinstance(raw, list) else raw.get('jobs', []) if isinstance(raw, dict) else []
            if not isinstance(jobs, list):
                raise ValueError('Unrecognized cron jobs format')
            clean_jobs = []
            for i, job in enumerate(jobs[:2000]):
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError('Hermes inventory deadline reached')
                if not isinstance(job, dict):
                    clean_jobs.append({'id': f'invalid-{i}', 'name': f'invalid-{i}', 'schedule': {},
                                       'problems': ['Malformed cron job']})
                    continue
                jid = str(job.get('id') or '')
                problems = []
                cron_settings = summary['cron_settings']
                if ('cron' in cron_settings or 'model' in cron_settings and not job.get('model') or
                        'model_provider' in cron_settings and not job.get('provider')):
                    problems.append('Explicit cron platform settings cannot be preserved by chat -q')
                if not SAFE_ID.fullmatch(jid) or SECRET.search(jid):
                    jid = f'invalid-{i}'
                    problems.append('Invalid cron job ID')
                task = str(job.get('prompt') or '')
                if SECRET.search(task):
                    problems.append('The task contains credential or chat ID patterns; remove them in Hermes first')
                    task = ''
                if len(task) > 16000:
                    problems.append('The task exceeds 16000 characters')
                    task = ''
                # cron 전용 실행 의미를 지원된 chat 플래그처럼 가정하지 않는다.
                for key in ('script', 'pre_run_script', 'no_agent', 'context_from', 'monitor_script', 'monitor_url',
                            'notepad', 'attach_to_session', 'base_url', 'skills', 'skill'):
                    if job.get(key):
                        problems.append(f'{key} cannot be preserved by chat -q')
                known = {'id', 'name', 'prompt', 'schedule', 'schedule_display', 'repeat', 'enabled', 'state', 'deliver',
                         'origin', 'model', 'provider', 'enabled_toolsets', 'workdir', 'timezone', 'created_at',
                         'next_run_at', 'last_run_at', 'last_status', 'last_error', 'last_delivery_error', 'failure_streak',
                         'paused_at', 'paused_reason', 'model_snapshot', 'provider_snapshot', 'monitor_state',
                         'script', 'pre_run_script', 'no_agent', 'context_from', 'monitor_script', 'monitor_url',
                         'notepad', 'attach_to_session', 'base_url', 'skills', 'skill', 'run_claim', 'fire_claim'}
                if any(v not in (None, False, '', [], {}) for k, v in job.items() if k not in known):
                    problems.append('Unrecognized cron execution settings')
                repeat = job.get('repeat') or {}
                if not isinstance(repeat, dict):
                    problems.append('Invalid repeat settings')
                    repeat = {}
                source_schedule = job.get('schedule')
                recurring = isinstance(source_schedule, str) or isinstance(source_schedule, dict) and source_schedule.get('kind') == 'cron'
                if repeat.get('times') and (recurring or repeat.get('times') != 1):
                    problems.append('Finite recurring repeats cannot be preserved')
                try:
                    completed = bool(repeat.get('times')) and int(repeat.get('completed') or 0) >= int(repeat['times'])
                except (ValueError, TypeError):
                    completed = False
                    problems.append('Invalid repeat counters')
                if job.get('state') == 'completed' or completed:
                    problems.append('The original job is already completed')
                if not task.strip():
                    problems.append('The job has no prompt')
                toolsets = job.get('enabled_toolsets') or []
                if not isinstance(toolsets, list) or any(not name(t) or ',' in str(t) for t in toolsets):
                    problems.append('Invalid toolset names')
                    toolsets = []
                elif any(t not in ROUTINE_TOOLSETS for t in toolsets):
                    problems.append('The requested toolsets cannot be preserved by the Routine allowlist')
                model, provider = name(job.get('model')), name(job.get('provider'))
                if any(job.get(axis + '_snapshot') and not job.get(axis) for axis in ('model', 'provider')):
                    problems.append(DRIFT_WARNING)
                snapshots = {axis + '_snapshot': name(job.get(axis + '_snapshot')) for axis in ('model', 'provider')}
                if any(job.get(axis + '_snapshot') and not job.get(axis) and not snapshots[axis + '_snapshot']
                       for axis in ('model', 'provider')):
                    problems.append('Invalid source model or provider snapshot')
                if job.get('model') and not model or job.get('provider') and not provider:
                    problems.append('Invalid model or provider name')
                workdir = str(job.get('workdir') or '')
                if workdir and (not Path(workdir).is_absolute() or SECRET.search(workdir)):
                    problems.append('Invalid job working directory')
                    workdir = ''
                schedule = job.get('schedule')
                if not isinstance(schedule, (str, dict)) or SECRET.search(json.dumps(schedule)):
                    schedule = {}
                    problems.append('Invalid schedule')
                elif isinstance(schedule, dict) and set(schedule) - {
                    'kind', 'expr', 'run_at', 'timezone', 'display',
                    'minutes', 'hours', 'days', 'seconds', 'interval_minutes', 'interval_hours', 'every_seconds',
                }:
                    problems.append('Unrecognized schedule settings')
                raw_delivery = job.get('deliver') or 'local'
                delivery = str(raw_delivery.get('platform', 'external') if isinstance(raw_delivery, dict) else raw_delivery).split(':', 1)[0]
                if delivery not in ('local', 'origin', 'telegram', 'discord', 'slack', 'email', 'whatsapp', 'signal',
                                    'matrix', 'mattermost', 'homeassistant', 'dingtalk', 'feishu', 'wecom',
                                    'wecom_callback', 'weixin', 'sms', 'webhook', 'bluebubbles', 'qqbot', 'yuanbao'):
                    delivery = 'external'
                clean_jobs.append({'id': jid, 'name': safe_text(job.get('name'), 120) or f'job-{jid}', 'task': task,
                                   'schedule': schedule, 'timezone': name(job.get('timezone')),
                                   'enabled': job.get('enabled', True) is True and job.get('state') != 'paused',
                                   'delivery': delivery, 'model': model, 'provider': provider, 'toolsets': toolsets,
                                   'workdir': workdir, 'problems': problems, **snapshots})
                if include_status:
                    clean_jobs[-1].update({k: safe_text(job.get(k), 120) for k in
                                          ('next_run_at', 'last_run_at', 'last_status', 'state', 'schedule_display')})
            gateway = read_json(home / 'gateway_state.json')
            pid = gateway.get('pid') if isinstance(gateway, dict) else None
            status = 'unknown'
            if isinstance(pid, int) and pid > 0:
                status = pid_alive(pid)
            elif not gateway:
                status = 'not detected'
            skills = []
            directory = home / 'skills'
            if directory.is_dir() and not directory.is_symlink():
                skills = [p.name for p in sorted(directory.iterdir()) if name(p.name) and not p.is_symlink()][:500]
            profiles.append({'profile': profile, 'home': str(home), **summary, 'gateway': status,
                             'skills': skills, 'jobs': clean_jobs, 'error': None})
        except (OSError, ValueError, TypeError, OverflowError):
            profiles.append({'profile': profile, 'home': str(home), 'jobs': [], 'error': 'Cannot read this profile safely'})
    return profiles


if __name__ == '__main__':
    import sys
    print(json.dumps({'command': hermes_command(wsl=True), 'profiles': inventory(Path.home() / '.hermes', include_status='--inventory-status' in sys.argv)}, ensure_ascii=True))
