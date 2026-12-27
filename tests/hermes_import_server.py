"""Playwright 전용 서버. 실홈·자격·CLI 스캔·원본 cron은 모두 닫는다."""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn

from _paths import REPO_ROOT

if os.environ.get('NABLA_HERMES_E2E') != '1':
    raise SystemExit('This server is only for the Hermes fixture E2E')
sys.path.insert(0, str(REPO_ROOT))
from backend import env
env._loaded = True
from backend import atomic_io, availability, aa_bench, harness_catalog, model_discovery, storage, system_load
from hermes_stub import cron_job, make_stub

root = Path(os.environ['NABLA_ROOT'])
hermes_root = root / 'fixture-hermes'
home = hermes_root / 'profiles/personal'
os.environ['NABLA_HERMES_ROOT'] = str(hermes_root)
os.environ['PATH'] = str(root / 'fixture-bin') + os.pathsep + os.environ['PATH']
os.environ['NABLA_MOCK'] = '1'
os.environ['NABLA_NO_JOB'] = '1'
os.environ['NABLA_USAGE_POLL'] = '0'
os.environ['NABLA_CLI_HOME'] = str(root / 'fixture-cli-home')
os.environ['NABLA_DATABASE_URL'] = ''
# 이 시험 서버의 자기 주소 - 부모 셸의 값(상주일 수 있다)을 물려받지 않는다(`backend/self_address.py`)
os.environ['NABLA_API_BASE'] = f'http://127.0.0.1:{int(sys.argv[1])}'
os.environ.pop('NABLA_PATH_REFRESH', None)
os.environ.pop('NABLA_SEED_DIR', None)
make_stub(root / 'fixture-bin')
fixed = datetime(2026, 10, 13, tzinfo=timezone.utc)
atomic_io.write_text(home / 'config.yaml', 'timezone: UTC\nmodel:\n  default: fixture-model\n  provider: fixture\n')
atomic_io.write_json(home / 'cron/jobs.json', {'jobs': [
    cron_job('fixture-job', model=None, provider=None, model_snapshot='fixture-model', provider_snapshot='fixture'),
    cron_job('script-job', script='fixture.py'),
]})
atomic_io.write_text(hermes_root / 'profiles/worker/config.yaml',
    'memory_enabled: false\nauxiliary:\n  background_review:\n    enabled: false\n')
atomic_io.write_json(root / 'registry/models.json', [])
atomic_io.write_json(root / 'registry/settings.json', {})
harness_catalog.scan = lambda *args, **kwargs: []
model_discovery.apply_discovery = lambda models: models
availability._check_cli = lambda entry: (False, 'Disabled in fixture E2E')
# pytest와 마찬가지로 이 가짜 실행의 결과가 시험 PC의 순간 부하에 따라 달라지지 않게 한다.
system_load.Sampler.start = lambda self: None
from backend import usage
usage.snapshot = lambda *args, **kwargs: {'providers': {}, 'models': {}, 'fetched_at': None, 'stale': False}
async def no_refresh():
    await asyncio.Event().wait()
aa_bench.auto_refresh_loop = no_refresh
from backend.hermes_import import service
service.now = lambda: fixed
from backend.main import create_app
from backend.automations import store
app = create_app()
# 이 서버의 Hermes 는 실행 파일 대역이라 모델을 부르지 않는다. 비용 문(Nebula N1 design §6.8)은 환경 변수(`NABLA_MOCK`)만으로는 Routine 이 주입하는 실제 공장을 면제하지 않으므로, 이 서버는
# 시작 문의 이음매를 통과 문으로 바꿔 끼운다(시험의 봉인과 같은 뜻 - 실제 앱에서는 Hermes Routine 의 공장이 이 문을 지난다).
from backend import spend_gate
app.state.run_admission = lambda **kw: spend_gate.EXEMPT if kw.get('phase') == 'check' else None
app.state.routine_scheduler.now = lambda: fixed + timedelta(minutes=1)
async def no_tick():
    await asyncio.Event().wait()
app.state.routine_scheduler.loop = no_tick

@app.post('/api/__fixture/tick')
async def tick():
    await app.state.routine_scheduler.tick()
    return {'ok': True}

@app.post('/api/__fixture/timeout')
async def timeout():
    row = store.list_definitions()[0]
    row['task']['template'] = 'STUB_TIMEOUT'
    row['limits']['daily_runs'] = 2
    row['limits']['runtime_seconds'] = 1
    atomic_io.write_json(store.path('definition', row['id']), row)
    return {'ok': True}

uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[1]), log_level='warning', access_log=False)
