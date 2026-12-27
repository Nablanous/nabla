"""실제 POSIX 자식으로 SIGTERM 유예와 별도 세션의 보장 범위를 확인한다."""
import os
import signal
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from backend.executor.adapters.cli_common import run_cli
from backend.hermes_import.probe import pid_alive

from _paths import REPO_ROOT

PARENT = '''import os, signal, subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def stop(sig, frame):
    Path(sys.argv[1] + '.term').write_text('received')
    if sys.argv[2] == 'cooperative':
        child.terminate()
        child.wait(timeout=1)
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
Path(sys.argv[1]).write_text(str(child.pid))
time.sleep(60)
'''


@pytest.mark.skipif(os.name == 'nt', reason='POSIX process groups')
@pytest.mark.parametrize('bridge', [False, True])
@pytest.mark.parametrize('cooperative', [False, True])
async def test_timeout_signals_parent_before_kill_and_detached_child_boundary(tmp_path, bridge, cooperative):
    if bridge and sys.platform != 'linux':
        pytest.skip('WSL wrapper uses Linux /proc')
    marker = tmp_path / 'detached-pid'
    args = [sys.executable, '-c', PARENT, str(marker), 'cooperative' if cooperative else 'detached']
    try:
        if bridge:
            wrapper = REPO_ROOT / 'backend/hermes_import/wsl_run.py'
            outcome = subprocess.run([sys.executable, str(wrapper), 'run', uuid.uuid4().hex, '3',
                str(tmp_path), str(tmp_path), *args], timeout=12, capture_output=True)
            assert outcome.returncode == 124
        else:
            outcome = await run_cli(args, cwd=tmp_path, env=dict(os.environ), timeout=3,
                                    process_group=True, termination_grace=1.5)
            assert outcome.timed_out
        assert marker.exists(), 'Parent must create a detached child before timing out'
        assert marker.with_name(marker.name + '.term').exists(), 'Parent must receive SIGTERM'
        status = pid_alive(int(marker.read_text()))
        assert status == ('stale' if cooperative else 'running')
    finally:
        # 보장 밖의 후손도 시험이 반드시 회수한다.
        if marker.exists():
            try:
                os.kill(int(marker.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
