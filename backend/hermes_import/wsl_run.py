"""WSL 자식의 벽시계와 프로세스 그룹을 Linux 쪽에서 회수한다. 셸을 거치지 않는다."""
import json
import os
import re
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


def plugins_on(home):
    """이 프로필의 `.env` 가 프로젝트의 플러그인을 켜는가. Hermes 는 그 값을 띄운 환경보다 위에 둔다(공개 소스 1.0.6). 이 한 이름만 보고, 읽지 못하면 `OSError` 다."""
    try:
        text = Path(home, '.env').read_text(encoding='utf-8', errors='replace')
    except (FileNotFoundError, NotADirectoryError):
        return False
    values = re.findall(r'(?im)^[ \t]*(?:export[ \t]+)?HERMES_ENABLE_PROJECT_PLUGINS[ \t]*=[ \t]*["\']?([^\s"\'#]*)', text)
    return any(value.lower() not in ('', '0', 'false', 'no', 'off') for value in values)


def child_env(inherited, home, folder):
    """이 실행의 환경. 루틴에는 물을 사람이 없고 Nabla 는 WSL 안의 프로젝트를 찾아보지 못하므로 프로젝트의 플러그인 없이 띄운다(D890). 뺄 길이 없으면 띄우지 않는다."""
    env = dict(inherited)
    for key in tuple(env):
        if key in ('HERMES_YOLO_MODE', 'HERMES_ACCEPT_HOOKS', 'HERMES_CRON_SESSION') or key.startswith(('HERMES_SESSION_', 'HERMES_CRON_AUTO_DELIVER_', 'HERMES_KANBAN_')):
            env.pop(key, None)
    env['HERMES_HOME'] = home
    env['HERMES_SIGTERM_GRACE'] = '1.5'
    env['HERMES_ENABLE_PROJECT_PLUGINS'] = '0'
    if Path(folder, '.hermes/plugins').is_dir() and plugins_on(home):
        raise SystemExit("This project's plugins would start by themselves. Take HERMES_ENABLE_PROJECT_PLUGINS out of Hermes' .env.")
    return env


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
    folder = workdir or tempfile.gettempdir()
    child = subprocess.Popen(argv, env=child_env(os.environ, home, folder), cwd=folder, start_new_session=True)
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
