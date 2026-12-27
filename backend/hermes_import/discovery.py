"""기본 홈과 켜진 WSL 배포판만 조사한다. 벤더 CLI를 호출하지 않는다."""
from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import sys
import subprocess
import time
from pathlib import Path, PurePosixPath

from backend import hostpath
from backend._winexec import UnsafeShimError
from backend.automations.inventory.runner import wsl_lines
from backend.executor.adapters.cli_common import clean_env, run_sync
from backend.hermes_import.probe import inventory, safe_text


@functools.lru_cache(maxsize=1)
def probe_source() -> str:
    return Path(__file__).with_name('probe.py').read_text(encoding='utf-8')


def is_named_profile(profile: dict) -> bool:
    """설치본이 HERMES_HOME으로 믿는 경로만 허용한다. 이름 default도 경로로 판정한다."""
    home = profile.get('home')
    if not isinstance(home, str) or not home:
        return False
    try:
        path = PurePosixPath(home) if profile.get('host') == 'wsl' else Path(home)
        if not path.is_absolute():
            return False
        if profile.get('host') != 'wsl':
            path = path.resolve()
        return path.is_absolute() and '..' not in path.parts and path.parent.name == 'profiles'
    except (OSError, ValueError):
        return False


def profile_id(profile: dict) -> str:
    """감지한 프로필의 id — host · distro · home 의 sha256 앞 24자. 가져오기의 에이전트 id(`service.agent_id`)와 로스터의 기반
    판정(`roster.agent_class` — 바인딩 · 장부의 실행 프로필에서 id 를 다시 짓는다)이 이 한 규칙을 쓴다."""
    ident = '\0'.join(str(profile.get(k) or '') for k in ('host', 'distro', 'home'))
    return hashlib.sha256(ident.encode()).hexdigest()[:24]


def roots() -> list[Path]:
    override = os.environ.get('NABLA_HERMES_ROOT')
    if override:
        return [Path(override)]
    paths = [Path.home() / '.hermes']
    if sys.platform == 'win32':
        paths.insert(0, Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'hermes')
    return paths


def probe_wsl(*, run=None, inventory_status=False) -> list[dict]:
    if sys.platform != 'win32' or os.environ.get('NABLA_HERMES_ROOT') or hostpath.no_wsl_distro():
        return []
    run = run or run_sync
    result = run(['wsl.exe', '--list', '--running', '--quiet'], timeout=5, env=clean_env())
    if result.returncode:
        return [{'error': 'Cannot list running WSL distributions', 'host': 'wsl'}]
    source = probe_source()
    rows = []
    for distro in wsl_lines(result.stdout)[:30]:
        if len(distro) > 128 or any(ord(c) < 32 for c in distro):
            continue
        try:
            args = ['wsl.exe', '-d', distro, '--exec', 'python3', '-c', source]
            if inventory_status:
                args.append('--inventory-status')
            output = run(args, timeout=15, env=clean_env())
            if output.returncode:
                missing_python = output.returncode == 127 or ('python3' in output.stderr and
                    any(part in output.stderr.lower() for part in ('failed 2', 'not found', 'no such file')))
                if missing_python:
                    continue
                raise ValueError
            data = json.loads(output.stdout)
            for profile in data['profiles']:
                rows.append({**profile, 'host': 'wsl', 'distro': distro, 'command': data.get('command')})
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, UnsafeShimError):
            rows.append({'host': 'wsl', 'distro': distro, 'error': 'Cannot inspect this running WSL distribution'})
    return rows


def detect(*, run=None, inventory_status=False, deadline=None) -> dict:
    profiles, errors, seen = [], [], set()
    command = shutil.which('hermes')
    for root in roots():
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError('Hermes inventory deadline reached')
        try:
            root = root.resolve()
            if str(root) in seen:
                continue
            seen.add(str(root))
            found = inventory(root, include_status=True, deadline=deadline) if inventory_status else inventory(root)
            profiles += [{**p, 'host': 'native', 'distro': None, 'command': command} for p in found]
        except (OSError, ValueError):
            errors.append('Cannot inspect a Hermes home')
    try:
        profiles += probe_wsl(run=run, inventory_status=inventory_status) if run is not None or inventory_status else probe_wsl()
    except (OSError, TimeoutError, subprocess.TimeoutExpired, UnsafeShimError):
        errors.append('WSL discovery is unavailable')
    available = []
    for profile in profiles:
        if profile.get('error') and not profile.get('home'):
            errors.append(safe_text(profile['error']))
            continue
        profile['id'] = profile_id(profile)
        if profile.get('error'):
            errors.append(safe_text(profile['error']))
        available.append(profile)
    return {'profiles': available, 'errors': errors}


def public_profile(profile: dict) -> dict:
    return {k: profile.get(k) for k in ('id', 'profile', 'host', 'distro', 'model', 'provider', 'memory', 'skills', 'timezone', 'gateway', 'error')} | {
        'can_run': is_named_profile(profile),
        'command_available': bool(profile.get('command')), 'job_count': len(profile.get('jobs') or [])}
