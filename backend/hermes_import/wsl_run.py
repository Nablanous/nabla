"""WSL 자식의 벽시계와 프로세스 그룹을 Linux 쪽에서 회수한다. 셸을 거치지 않는다."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def stop_group(pid):
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    # CLI의 SIGTERM 핸들러가 별도 세션 도구를 회수하도록 기다린 뒤 그룹을 강제 종료한다.
    time.sleep(1.5)
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def cleanup(marker):
    path = Path(tempfile.gettempdir()) / ('nabla-hermes-' + marker + '.json')
    if path.is_file() and not path.is_symlink():
        data = json.loads(path.read_text())
        pid = data['pid']
        try:
            current = Path('/proc/' + str(pid) + '/stat').read_text().rsplit(')', 1)[1].split()[19]
            if current == data['start']:
                stop_group(pid)
        except (OSError, ProcessLookupError):
            pass
        path.unlink(missing_ok=True)


if __name__ == '__main__':
    action, marker = sys.argv[1:3]
    if len(marker) != 32 or any(c not in '0123456789abcdef' for c in marker):
        raise SystemExit(1)
    if action == 'cleanup':
        cleanup(marker)
        raise SystemExit(0)
    seconds, home, workdir, *argv = sys.argv[3:]
    env = dict(os.environ)
    for key in tuple(env):
        if key in ('HERMES_YOLO_MODE', 'HERMES_ACCEPT_HOOKS', 'HERMES_CRON_SESSION') or key.startswith(('HERMES_SESSION_', 'HERMES_CRON_AUTO_DELIVER_', 'HERMES_KANBAN_')):
            env.pop(key, None)
    env['HERMES_HOME'] = home
    env['HERMES_SIGTERM_GRACE'] = '1.5'
    child = subprocess.Popen(argv, env=env, cwd=workdir or tempfile.gettempdir(), start_new_session=True)
    path = Path(tempfile.gettempdir()) / ('nabla-hermes-' + marker + '.json')
    try:
        # 아직 wait하지 않은 자식은 zombie여도 PID가 재사용되지 않는다.
        path.write_text(json.dumps({'pid': child.pid, 'start': Path('/proc/' + str(child.pid) + '/stat').read_text().rsplit(')', 1)[1].split()[19]}))
        child.wait(timeout=float(seconds))
        code = child.returncode
    except subprocess.TimeoutExpired:
        code = 124
    finally:
        # 직접 만든 그룹은 부모가 먼저 끝나도 남은 후손까지 회수한다.
        try:
            stop_group(child.pid)
        except ProcessLookupError:
            pass
        path.unlink(missing_ok=True)
        child.wait(timeout=5)
    raise SystemExit(code)
