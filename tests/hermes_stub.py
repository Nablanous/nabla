"""실 모델·계정에 접근하지 않는 실제 실행 파일 픽스처."""
import io
import os
import sys
import zipfile
from pathlib import Path


def cron_job(ident, *, expr='* * * * *', **changes):
    """create_job가 저장하는 모양을 인공 값으로 재현한다. 개인 원본은 읽지 않는다."""
    job = {'id': ident, 'name': ident, 'prompt': 'Fixture task',
           'schedule': {'kind': 'cron', 'expr': expr, 'display': expr}, 'schedule_display': expr,
           'repeat': {'times': None, 'completed': 2}, 'enabled': True, 'state': 'scheduled',
           'origin': {'platform': 'telegram', 'chat_id': 'CHATUSERIDMUSTNOTLEAK'}, 'deliver': 'local',
           'model': 'fixture-model', 'provider': 'fixture', 'model_snapshot': None, 'provider_snapshot': None,
           'enabled_toolsets': None, 'workdir': None, 'skills': [], 'skill': None, 'base_url': None,
           'script': None, 'no_agent': False, 'monitor_script': None, 'monitor_url': None, 'monitor_state': None,
           'context_from': [], 'paused_at': None, 'paused_reason': None, 'created_at': '2026-10-12T00:00:00+00:00',
           'next_run_at': '2026-10-13T00:01:00+00:00', 'last_run_at': None, 'last_status': None,
           'last_error': None, 'last_delivery_error': None, 'failure_streak': 0,
           'fire_claim': {'token': 'fixture-claim', 'claimed_at': '2026-10-12T00:00:00+00:00'}}
    job.update(changes)
    return job

SOURCE = '''import json, os, sys, time, subprocess
from pathlib import Path
def main():
    args = sys.argv[1:]
    log = os.environ.get('HERMES_STUB_LOG')
    if log:
        with open(log, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'args': args, 'home': os.environ.get('HERMES_HOME'),
              'yolo': bool(os.environ.get('HERMES_YOLO_MODE')), 'hooks': bool(os.environ.get('HERMES_ACCEPT_HOOKS')),
              'routing': any(key.startswith(('HERMES_SESSION_', 'HERMES_CRON_AUTO_DELIVER_', 'HERMES_KANBAN_')) for key in os.environ)}) + '\\n')
    assert args[0:2] == ['chat', '-q']
    assert '-z' not in args and '--max-turns' in args
    prompt = args[2]
    if 'STUB_TIMEOUT' in prompt:
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        marker = os.environ.get('HERMES_STUB_CHILD')
        if marker: Path(marker).write_text(str(child.pid))
        time.sleep(60)
    if 'STUB_FAIL' in prompt: raise SystemExit(2)
    if 'STUB_BAD_JSON' in prompt: print('Not a report'); return
    print(json.dumps({'report': {'title': 'Fixture report', 'body': 'No changes', 'links': []}, 'state': {'seen': True}}))
if __name__ == '__main__': main()
'''


def make_stub(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        from pip._vendor.distlib.scripts import ScriptMaker
        executable = directory / 'hermes.exe'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('__main__.py', SOURCE)
        launcher = ScriptMaker(None, str(directory))._get_launcher('t')
        executable.write_bytes(launcher + ('#!' + sys.executable + '\n').encode() + archive.getvalue())
    else:
        executable = directory / 'hermes'
        executable.write_text('#!' + sys.executable + '\n' + SOURCE, encoding='utf-8', newline='\n')
        executable.chmod(0o755)
    return str(executable)
