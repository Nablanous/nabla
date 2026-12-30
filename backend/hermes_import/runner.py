"""예약 Hermes용 어댑터. -z와 승인 우회 환경은 사용하지 않는다."""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from backend import folder_trust
from backend.automations import store
from backend.executor.adapters.base import Adapter, AdapterResult, tell_status
from backend.executor.adapters.cli_common import clean_env, run_cli, preamble_prompt
from backend.executor.adapters.external_cli import in_project
from backend.hermes_import.discovery import is_named_profile
from backend.hermes_import.probe import routine_toolsets, safe_text


class HermesRoutineAdapter(Adapter):
    isolates_home = False
    enforces_permission = 'prompt-only'

    def __init__(self, entry, binding, limits):
        super().__init__(entry)
        self.binding, self.limits = store.normalize_binding(binding), limits

    def chat_args(self, prompt):
        b, execution = self.binding['run'], self.binding['execution']
        args = [b['command'], 'chat', '-q', prompt, '--max-turns', str(self.limits['steps_per_run']), '--quiet',
                '--source', 'tool', '-t', ','.join(routine_toolsets(execution.get('toolsets')))]
        for key, flag in (('model', '-m'), ('provider', '--provider')):
            if execution.get(key):
                args.extend([flag, execution[key]])
        if execution.get('workdir'):
            args += ['--in', execution['workdir']]
        return args

    async def call(self, prompt, node_spec, workspace_dir, *, timeout=None, context_md=None,
                     system_prompt=None, on_progress=None, **kwargs):
        b = self.binding['run']
        if not is_named_profile(b):
            raise ValueError('A Hermes root cannot be a run profile; choose a named profile')
        env = clean_env()
        for key in tuple(env):
            if key in ('HERMES_YOLO_MODE', 'HERMES_ACCEPT_HOOKS', 'HERMES_CRON_SESSION') or key.startswith(('HERMES_SESSION_', 'HERMES_CRON_AUTO_DELIVER_', 'HERMES_KANBAN_')):
                env.pop(key, None)
        env['HERMES_HOME'] = b['home']
        env['HERMES_SIGTERM_GRACE'] = '1.5'
        args = self.chat_args(preamble_prompt(prompt, system_prompt, context_md))
        marker = uuid.uuid4().hex
        remote = b.get('host') == 'wsl'
        remote_source = None
        if remote:
            remote_source = Path(__file__).with_name('wsl_run.py').read_text(encoding='utf-8')
            args = ['wsl.exe', '-d', b['distro'], '--exec', 'python3', '-c', remote_source,
                    'run', marker, str(self.limits['runtime_seconds']), b['home'],
                    self.binding['execution'].get('workdir') or '', *args]
        else:
            # 루틴에는 물을 사람이 없다 - Chat 에서 믿는다고 답한 프로젝트가 아니면 그 플러그인 없이 띄운다(D890). WSL 은 `wsl_run.py` 가 제 안에서 뺀다
            folder = Path(self.binding['execution'].get('workdir') or workspace_dir)
            state = await asyncio.to_thread(folder_trust.state, folder, 'hermes')
            try:
                args, env = await asyncio.to_thread(in_project, state, 'hermes', args, env, folder)
            except folder_trust.FolderTrustError as exc:
                return AdapterResult(text='', duration=0.0, ok=False, error=exc.detail)
            tell_status(on_progress, node_spec, folder_trust.LEFT_OUT.get(state))
        try:
            result = await run_cli(args, cwd=workspace_dir, env=env,
                timeout=self.limits['runtime_seconds'] + (5 if remote else 0), process_group=True,
                termination_grace=1.5)
        finally:
            if remote:
                # wsl.exe만 죽이면 Linux 자식은 남는다. 해당 호출의 표지와 시작 시각을 대조해서만 회수한다.
                cleanup = asyncio.create_task(run_cli(
                    ['wsl.exe', '-d', b['distro'], '--exec', 'python3', '-c', remote_source, 'cleanup', marker],
                    cwd=workspace_dir, env=env, timeout=5, process_group=True))
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
        timed_out = result.timed_out or remote and result.returncode == 124
        # chat -q에는 usage-file 계약이 없다. 측정하지 않은 사용량을 0으로 적지 않는다.
        error = 'timeout' if timed_out else None
        # 비밀값의 머리가 꼬리 경계에서 잘리기 전에 전문을 가린다. raw만 앞쪽 상한을 둔다.
        stderr = safe_text(result.stderr, cap=None)
        detail = '' if timed_out and stderr == 'timeout' else stderr[-2000:].strip()
        if result.returncode and not timed_out:
            error = 'Hermes exited unsuccessfully' + (': ' + detail if detail else '')
        text = safe_text(result.stdout, 65536)
        # 실패 판정은 그대로 두고, 답이 없을 때만 stderr를 실행 기록에서 볼 수 있게 한다.
        if timed_out and not text.strip() and detail:
            text = 'Hermes timed out:\n' + detail
        return AdapterResult(text=text, duration=result.duration, raw=stderr[:65536],
            ok=not timed_out and result.returncode == 0, error=error)
