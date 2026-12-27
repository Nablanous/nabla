"""가짜 Hermes로만 Playwright를 실행한다. 무거운 시험 잠금은 호출자가 잡는다."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from _paths import REPO_ROOT

REPO = REPO_ROOT


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_ready(url, process):
    until = time.monotonic() + 30
    while time.monotonic() < until:
        if process.poll() is not None:
            raise RuntimeError('Fixture server exited before startup')
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(0.2)
    raise RuntimeError('Fixture server did not start')


def main():
    backend_port, frontend_port = free_port(), free_port()
    while frontend_port == backend_port:
        frontend_port = free_port()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    # 실제 상주·사용자 데이터와 분리한 임시 뿌리다.
    (REPO / '.venv').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hermes-e2e-', dir=REPO / '.venv') as folder:
        root = Path(folder)
        env = {**os.environ, 'NABLA_ROOT': str(root), 'NABLA_HERMES_E2E': '1',
               'NABLA_API_TOKEN': 'fixture-hermes-e2e-token', 'PYTHONUTF8': '1',
               'NABLA_ALLOWED_ORIGINS': f'http://127.0.0.1:{frontend_port}',
               'NABLA_API_PROXY': f'http://127.0.0.1:{backend_port}',
               'NABLA_BASE_URL': f'http://127.0.0.1:{frontend_port}'}
        with (root / 'backend.log').open('w', encoding='utf-8') as blog, (root / 'frontend.log').open('w', encoding='utf-8') as flog:
            backend = subprocess.Popen([sys.executable, str(REPO / 'tests/hermes_import_server.py'), str(backend_port)],
                cwd=REPO, env=env, stdout=blog, stderr=subprocess.STDOUT, creationflags=creationflags)
            frontend = None
            try:
                wait_ready(f'http://127.0.0.1:{backend_port}/health', backend)
                frontend = subprocess.Popen(['node', 'node_modules/vite/dist/vite/bin/vite.js', '--host', '127.0.0.1',
                    '--port', str(frontend_port), '--strictPort'], cwd=REPO / 'frontend', env=env,
                    stdout=flog, stderr=subprocess.STDOUT, creationflags=creationflags)
                wait_ready(env['NABLA_BASE_URL'], frontend)
                test = subprocess.run(['node', 'node_modules/@playwright/test/cli.js', 'test',
                    '--config=tests/hermes-import/config.js'], cwd=REPO / 'frontend', env=env, creationflags=creationflags,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
                print(test.stdout)
                return test.returncode
            except Exception:
                blog.flush()
                print((root / 'backend.log').read_text(encoding='utf-8'))
                raise
            finally:
                for process in (frontend, backend):
                    if process is not None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)


if __name__ == '__main__':
    raise SystemExit(main())
