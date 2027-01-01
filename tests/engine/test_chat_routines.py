"""Chat 에서 도는 Routine 의 회차(D823) — 가짜 엔진 위에서 일정부터 알림까지.

지키는 것: 회차는 대화이고 보낸 뒤에는 `run.lock` 을 놓는다 · 이어 가는 Routine 은 제 대화로만 간다 · 준비되지 않은 회차는 몫도 때도 쓰지 않는다 · 답을 잃은 시작과
그 사이 꺼진 Nabla 는 같은 회차를 다시 찾는다 · 일한 시간만 제한에 든다 · 도는 동안 고친 Routine 은 그 회차를 바꾸지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from _chat_engine_world import custom
from _engine_fake import Refused, engine_world, nabla_door
from _paths import REPO_ROOT
from backend import atomic_io, chat_engine, chat_engine_leads, chat_engines, chat_next_plan, engine_threads, optional_modules, projects, reports, roster, storage
from backend.automations import authoring, chat_runs, schedule, scheduler as scheduler_module, store
from backend.automations.scheduler import Scheduler
from backend.chat_engine import EngineError
from backend.engine_watch import EngineWatch
from backend.hermes_import import service

TASK = 'Fix the flaky test and say what you changed.'
MINUTE = timedelta(minutes=1)


def early_zone(now):
    """지금이 새벽 3시대인 시간대. 하루 횟수는 Routine 의 시간대에서 자정마다 새로 센다 - UTC 로 두면 밤 11시(UTC)에 도는 시험은 도중에 자정을 넘는다."""
    ahead = (15 - now.hour) % 24 - 12
    return f'Etc/GMT{-ahead:+d}' if ahead else 'UTC'


class World:
    """가짜 엔진, 손으로 돌리는 시계, 받은 알림. 시계는 지금에서 시작한다 - 엔진의 기록은 진짜 시각으로 적힌다."""

    def __init__(self, root, engine):
        self.root, self.engine, self.alerts = root, engine, []
        self.start = self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.scheduler = self.new_scheduler()

    def new_scheduler(self, watch=None):
        state = SimpleNamespace(notifier=SimpleNamespace(routine_ended=self.alerts.append), engine_watch=watch)
        return Scheduler(SimpleNamespace(handles={}, app=SimpleNamespace(state=state)), now=lambda: self.now)

    def routine(self, ident='tidy-up', *, on=True, limits=None, project_id=None, agent='claude', team=None, when='changed', **chat):
        doc, errors, _ = authoring.validate({
            'id': ident, 'name': 'Tidy up', 'owner': {'team_id': team} if team else {'agent_id': agent}, 'trigger': {'every_minutes': 15, 'timezone': early_zone(self.start)},
            'task': {'template': TASK}, 'notify': {'when': when}, 'chat': chat, **({'limits': limits} if limits else {}),
            **({'project_id': project_id} if project_id else {})}, now=self.now)
        assert errors == []
        authoring.create(doc, origin={'kind': 'user'}, now=self.now)
        if on:
            authoring.turn(ident, True, now=self.now)
        return ident

    async def tick(self, minutes=0):
        self.now += minutes * MINUTE
        return await self.scheduler.tick()

    def words(self):
        return [(row['threadId'], row['freshSession']) for row in self.engine.routine_words]

    def project(self, tmp_path, name='site'):
        folder = tmp_path / name
        folder.mkdir()
        subprocess.run(['git', 'init', '-q', str(folder)], check=True)
        return projects.add_project(str(folder), name=name)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(*engine_world(tmp_path, monkeypatch, admit=nabla_door()))


def state(ident='tidy-up'):
    return store.state(ident)


def events(ident='tidy-up'):
    return [row for row in store.read(store.path('state', ident, 'events.json'), []) if row['event'] != 'automation.changed']


def reasons(ident='tidy-up'):
    return [row['reason'] for row in events(ident) if row['event'] == 'automation.skipped']


async def test_a_round_is_a_new_chat_and_its_last_answer_is_the_report(world):
    world.routine(permission='ask')
    await world.tick(15)
    [(first, _)] = world.words()
    running = state()
    assert running['active'] and running['active_chat']['thread_id'] == first and running['daily']['count'] == 1
    assert running['next_run'] == (world.start + 30 * MINUTE).isoformat()
    thread = world.engine.threads[first]
    assert (thread['title'], thread['runtimeMode'], thread['interactionMode']) == ('Tidy up', 'approval-required', 'default')
    assert world.engine.words(first) == [TASK]

    world.engine.finish(first, 'Removed the race in the login test.')
    await world.tick(1)
    done = state()
    assert done['active'] is None and 'active_chat' not in done and 'chat' not in done
    assert (done['last_result'], done['last_thread'], done['last_run'], done['successes']) == ('completed', first, None, 1)
    assert done['completion'] == {'at': world.now.isoformat(), 'result': 'completed', 'thread_id': first}
    assert done['report'] == {'title': 'Removed the race in the login test.', 'body': 'Removed the race in the login test.', 'links': []}
    assert [(row['event'], row.get('result')) for row in events()] == [
        ('automation.fired', None), ('automation.completed', 'completed'), ('notify.sent', None)]
    assert {row['round'] for row in events()} == {running['active']} and events()[0]['thread_id'] == first
    assert [(alert['result'], alert['notice'], alert['body'], alert['run_id']) for alert in world.alerts] == [
        ('completed', 'notify.sent', 'Removed the race in the login test.', None)]
    assert engine_threads.read_record(first) is None                      # 대화는 이제 사람의 것이다

    await world.tick(14)
    assert len(world.words()) == 2 and world.words()[1][0] != first and state()['daily']['count'] == 2


@pytest.mark.parametrize('conversation', ['same', 'fresh'])
async def test_a_routine_can_go_on_in_one_chat(world, conversation):
    ident = world.routine(conversation=conversation)
    fresh = conversation == 'fresh'
    await world.tick(15)
    [(kept, _)] = world.words()
    world.engine.finish(kept, 'One')
    await world.tick(15)
    assert world.words() == [(kept, False), (kept, fresh)] and state()['active_chat']['thread_id'] == kept
    world.engine.finish(kept, 'Two')

    world.engine.archive(kept)                                            # 사람이 치운 대화에는 더 말하지 않는다
    await world.tick(15)
    second = world.words()[2][0]
    assert second != kept and engine_threads.read_record(kept) is None
    world.engine.finish(second, 'Three')
    await world.tick(1)

    authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'chat': {**now['chat'], 'permission': 'plan'}}, None))
    await world.tick(14)
    third = world.words()[3][0]                                           # 허락이 달라진 대화를 이어 쓰지 않는다
    assert third != second and world.engine.threads[third]['interactionMode'] == 'plan'
    assert world.engine.threads[second]['settled'] is True
    assert state()['daily']['count'] == 4 and reasons() == []


@pytest.mark.parametrize('conversation', ['same', 'fresh'])
async def test_a_routine_settles_its_old_chat_only_after_the_new_one_starts(world, conversation):
    ident = world.routine(conversation=conversation, model='claude-sonnet-5-5')
    await world.tick(15)
    [(first, _)] = world.words()
    world.engine.finish(first, 'One')
    await world.tick(1)
    assert world.engine.threads[first]['settled'] is False

    # 새 대화가 거절되면 앞 대화는 치우지 않고 기록도 남긴다
    authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'chat': {**now['chat'], 'permission': 'plan'}}, None))
    world.engine.instances[0]['models'] = ['claude-opus-5-5']
    await world.tick(14)
    assert state()['completion']['reason'] == 'model_not_allowed'
    assert world.engine.threads[first]['settled'] is False
    assert [c for c in world.engine.calls if c[1].endswith('/settle')] == []
    assert engine_threads.read_record(first) is not None

    # 새 대화가 서면 앞 대화를 한 번 치우고 기록을 놓는다
    world.engine.instances[0]['models'] = ['claude-sonnet-5-5', 'claude-opus-5-5']
    await world.tick(15)
    second = world.words()[-1][0]
    assert second != first and world.engine.threads[first]['settled'] is True
    assert [c[1] for c in world.engine.calls if c[1].endswith('/settle')] == [f'/api/nabla/threads/{first}/settle']
    assert engine_threads.read_record(first) is None


async def test_a_routine_still_runs_when_settling_the_old_chat_fails(world, caplog):
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(first, _)] = world.words()
    world.engine.finish(first, 'One')
    await world.tick(1)

    authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'chat': {**now['chat'], 'permission': 'plan'}}, None))
    world.engine.settle_fail = Refused(404, 'thread_not_found', 'Gone')
    with caplog.at_level('WARNING', logger='backend.automations.chat_runs'):
        await world.tick(14)
    second = world.words()[-1][0]
    assert second != first and state()['active_chat']['thread_id'] == second
    assert world.engine.threads[first]['settled'] is False
    assert engine_threads.read_record(first) is None
    assert any(first in rec.getMessage() and 'thread_not_found' in rec.getMessage() for rec in caplog.records)

    # 엔진이 치우기 순간에 답하지 않아도 새 회차는 그대로 시작한다
    world.engine.finish(second, 'Two')
    await world.tick(1)
    authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'chat': {**now['chat'], 'permission': 'ask'}}, None))
    world.engine.settle_fail = None
    real_call = engine_threads._call

    def drop_settle(method, path, **kwargs):
        if path.endswith('/settle'):
            raise EngineError(503, 'engine_unreachable', engine_threads.ENGINE_DOWN)
        return real_call(method, path, **kwargs)

    with pytest.MonkeyPatch.context() as patch, caplog.at_level('WARNING', logger='backend.automations.chat_runs'):
        patch.setattr(engine_threads, '_call', drop_settle)
        await world.tick(14)
    third = world.words()[-1][0]
    assert third != second and state()['active_chat']['thread_id'] == third
    assert engine_threads.read_record(second) is None
    assert any(second in rec.getMessage() and 'engine_unreachable' in rec.getMessage() for rec in caplog.records)


async def test_conversation_new_never_settles_a_previous_chat(world):
    world.routine('always-new', conversation='new')
    await world.tick(15)
    [(first_new, _)] = world.words()
    world.engine.finish(first_new, 'One')
    await world.tick(1)
    await world.tick(14)
    assert len(world.words()) == 2 and world.engine.threads[first_new]['settled'] is False
    assert [c for c in world.engine.calls if c[1].endswith('/settle')] == []

    # same 에서 new 로 바꾼 뒤에도 앞 대화는 치우지 않는다
    ident = world.routine('switched-to-new', conversation='same')
    await world.tick(15)
    kept = world.words()[-1][0]
    world.engine.finish(kept, 'Kept')
    await world.tick(1)
    authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'chat': {**now['chat'], 'conversation': 'new', 'permission': 'plan'}}, None))
    await world.tick(14)
    assert world.engine.threads[kept]['settled'] is False
    assert [c for c in world.engine.calls if c[1].endswith('/settle')] == []
    assert engine_threads.read_record(kept) is None


async def test_between_rounds_the_chat_is_the_persons_and_a_round_waits_its_turn(world):
    world.routine(conversation='same', limits={'runtime_seconds': 120})
    await world.tick(15)
    [(kept, _)] = world.words()
    world.engine.finish(kept, 'One')
    await world.tick(1)
    assert engine_threads.read_record(kept)['closed_at']
    assert world.engine.inject(kept, 'Mine', created_by='user', source='web')['status'] == 'running'
    await world.tick(14)
    for _ in range(5):
        await world.tick(1)
    assert [run['status'] for run in world.engine.threads[kept]['runs']] == ['completed', 'running', 'queued']
    assert state()['active_chat']['worked'] == 0                          # 사람의 차례를 기다린 것은 일한 시간이 아니다
    world.engine.finish(kept, 'Yours')
    await world.tick(1)
    world.engine.finish(kept, 'Two')
    await world.tick(1)
    assert state()['last_result'] == 'completed' and state()['report']['body'] == 'Two'


async def test_waiting_for_the_person_takes_no_time_and_starts_no_second_round(world):
    world.routine(permission='ask', limits={'runtime_seconds': 600})
    await world.tick(15)
    [(thread, _)] = world.words()
    asked = world.engine.ask(thread)
    for _ in range(20):
        await world.tick(15)
    assert state()['active_chat']['worked'] == 0 and len(world.words()) == 1
    assert reasons() == ['overlap'] and state()['daily']['count'] == 1    # 같은 때는 한 번만 적는다

    engine_threads.answer(thread, asked, decision='accept')
    await world.tick(1)
    world.engine.finish(thread, 'Done')
    await world.tick(1)
    assert [row['result'] for row in events() if row['event'] == 'automation.completed'] == ['completed']
    assert [row['event'] for row in events()][-2:] == ['automation.missed', 'automation.fired']      # 밀린 때는 한 번만 돈다
    assert len(world.words()) == 2 and state()['active_chat']['thread_id'] != thread


async def test_a_round_that_works_past_its_limit_is_stopped(world):
    world.routine(limits={'runtime_seconds': 180}, conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    for _ in range(3):
        await world.tick(1)
        assert state()['active_chat']['thread_id'] == thread              # 도는 중에 다시 살피는 것은 제한을 앞당기지 않는다
    await world.tick(1)
    assert [run['status'] for run in world.engine.threads[thread]['runs']] == ['interrupted']
    await world.tick(1)
    assert state()['completion'] == {'at': world.now.isoformat(), 'result': 'failed', 'thread_id': thread, 'reason': 'runtime_exceeded'}
    assert [alert['result'] for alert in world.alerts] == ['failed'] and state()['chat']['thread_id'] == thread


async def test_a_round_at_a_plans_limit_goes_on_with_the_next_plan(world):
    """한도에 걸려 끝난 차례는 잠깐 뒤 다음 구독으로 이어진다(D849) - 그 사이 살펴도 회차를 실패로 닫지 않는다. 아무것도 잇지 않으면 실패다."""
    world.routine()
    await world.tick(15)
    [(thread, _)] = world.words()
    world.engine.finish(thread, 'Half way.', status='failed')
    await world.tick()
    assert state()['active_chat']['failed_at'] and world.alerts == []
    assert world.engine.inject(thread, 'Continue where you left off.', created_by='agent', source='server')['status'] == 'running'
    await world.tick(1)
    assert 'failed_at' not in state()['active_chat']
    world.engine.finish(thread, 'All of it.')
    await world.tick(1)
    assert (state()['last_result'], state()['report']['body']) == ('completed', 'All of it.')

    await world.tick(15)
    world.engine.finish(world.words()[-1][0], 'Broken.', status='failed', problem='Connection lost. Try again.')
    await world.tick()
    assert state()['last_result'] == 'completed'
    await world.tick(1)
    assert state()['last_result'] == 'failed'
    ended = [row for row in events() if row['event'] == 'automation.completed'][-1]
    assert state()['completion']['detail'] == ended['detail'] == 'Connection lost. Try again.'


async def test_a_message_the_queue_holds_keeps_no_round_open(world):
    """한도나 실패에서 멎은 대화는 줄 선 말을 붙잡는다. 그 말은 사람이 이어 가야 돈다 - 그것을 기다리느라 회차가 끝나지 않으면 다음 회차가 며칠이고 서지 못한다."""
    world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    waiting = world.engine.inject(thread, 'From another agent.', queued=True)
    await world.tick(1)
    world.engine.finish(thread, 'Half way.', status='failed', problem='Usage limit reached')
    await world.tick()
    await world.tick(1)
    assert (waiting['status'], waiting['held']) == ('queued', True)
    assert (state()['active'], state()['last_result'], state()['completion']['detail']) == (None, 'failed', 'Usage limit reached')
    await world.tick(13)
    assert world.words() == [(thread, False), (thread, False)] and reasons() == []
    world.engine.finish(thread, 'All of it.')
    await world.tick(1)
    assert (state()['last_result'], state()['report']['body']) == ('completed', 'All of it.')


async def test_a_round_whose_own_message_is_held_has_not_begun(world):
    world.routine(conversation='same')
    await world.tick(15)
    [(kept, _)] = world.words()
    world.engine.finish(kept, 'One')
    await world.tick(1)
    world.engine.inject(kept, 'Mine', created_by='user', source='web')
    await world.tick(14)
    own = world.engine.threads[kept]['runs'][-1]
    world.engine.finish(kept, 'Broken.', status='failed')
    await world.tick(15)
    assert (own['status'], own['held']) == ('queued', True)
    assert state()['active_chat']['run_id'] == own['runId'] and reasons() == ['overlap'] and len(world.words()) == 2


async def test_a_sleeping_computer_does_not_use_up_the_limit(world):
    world.routine(limits={'runtime_seconds': 600})
    await world.tick(15)
    await world.tick(1)
    await world.tick(8 * 60)
    assert 0 < state()['active_chat']['worked'] <= 60 + chat_runs.LOOK_MAX_SECONDS


async def test_a_person_who_goes_on_in_the_chat_is_not_cut_off(world):
    world.routine(limits={'runtime_seconds': 120})
    await world.tick(15)
    [(thread, _)] = world.words()
    world.engine.finish(thread, 'Fixed it.')
    world.engine.inject(thread, 'Now do the other one.', created_by='user', source='web')
    for _ in range(4):
        await world.tick(1)
    assert state()['last_result'] == 'completed' and state()['report']['body'] == 'Fixed it.'
    assert [run['status'] for run in world.engine.threads[thread]['runs']] == ['completed', 'running']


async def test_a_round_ends_with_the_last_answer_however_many_notices_were_taken_back(world):
    """맡긴 일의 승인에 사람이 먼저 답하면 이끄는 차례 뒤에 선 알림은 시작하지 않고 걷힌다. 그것은 멈춤이 아니다 - 이끈 차례의 답이 보고다."""
    world.routine()
    await world.tick(15)
    [(thread, _)] = world.words()
    for _ in range(30):                                                   # 묶음 상태가 주는 스물보다 많다
        assert world.engine.answered_first(thread)['status'] == 'cancelled'
    await world.tick(1)
    assert state()['active_chat']['run_id'] == world.engine.threads[thread]['runs'][0]['runId']
    world.engine.finish(thread, 'Five new models. The draft is ready.')
    await world.tick(1)
    assert (state()['last_result'], state()['report']['body']) == ('completed', 'Five new models. The draft is ready.')
    assert [alert['result'] for alert in world.alerts] == ['completed']


async def test_a_round_that_was_taken_back_before_it_began_is_stopped(world):
    world.routine(conversation='same')
    await world.tick(15)
    [(kept, _)] = world.words()
    world.engine.finish(kept, 'One')
    await world.tick(1)
    world.engine.inject(kept, 'Mine', created_by='user', source='web')
    await world.tick(14)
    own = world.engine.threads[kept]['runs'][-1]
    assert own['status'] == 'queued'
    own.update(status='cancelled', completedAt='2026-11-18T01:02:03Z')     # 사람이 줄에서 지웠다
    world.engine.finish(kept, 'Yours')
    await world.tick(1)
    assert state()['last_result'] == 'stopped'


async def test_what_an_agent_hands_on_counts_for_the_limit_and_stops_with_it(world):
    """첫 차례가 일을 맡기고 끝나도 회차는 끝나지 않았다 - 맡긴 일의 소식으로 이어지는 차례까지가 회차다. 첫 말이 보고가 되지 않는다."""
    world.routine(limits={'runtime_seconds': 180})
    await world.tick(15)
    [(thread, _)] = world.words()
    world.engine.finish(thread, 'I gave it to the scout.')
    world.engine.continuation(thread)
    for _ in range(4):
        await world.tick(1)
    assert [run['status'] for run in world.engine.threads[thread]['runs']] == ['completed', 'interrupted']
    await world.tick(1)
    assert (state()['last_result'], state()['completion']['reason']) == ('failed', 'runtime_exceeded')


async def test_a_round_waits_for_the_engine_and_uses_nothing(world):
    world.routine()
    world.engine.down = True
    before = state()
    assert 0 < await world.tick(15) <= scheduler_module.HOLD_RETRY_SECONDS + 1
    assert state() == before and events() == []                           # 앱이 켜지는 동안은 흔한 일이다
    for _ in range(3):
        assert await world.tick(1) == scheduler_module.TICK_SECONDS
    assert state()['blocked'] == 'engine_off' and reasons() == ['engine_off'] and 'daily' not in state()

    world.engine.down = False
    await world.tick(1)
    assert len(world.words()) == 1 and state()['daily']['count'] == 1 and 'blocked' not in state()
    assert await world.scheduler.fire('tidy-up') == {'status': 'skipped', 'reason': 'overlap'}


async def test_run_now_says_why_it_cannot_start_and_works_while_the_routine_is_off(world):
    world.routine(on=False)
    world.engine.down = True
    before = state()
    assert await world.scheduler.fire('tidy-up') == {'status': 'skipped', 'reason': 'engine_off'}
    assert state() == before and events() == []
    world.engine.down = False
    started = await world.scheduler.fire('tidy-up')
    assert started['status'] == 'running' and started['thread_id'] == world.words()[0][0]
    world.engine.finish(started['thread_id'], 'Done')
    assert (await world.scheduler.fire('tidy-up'))['status'] == 'running'       # 막 끝난 회차를 틱을 기다리지 않고 본다
    assert state()['successes'] == 1 and store.definition('tidy-up')['enabled'] is False


async def test_run_now_sends_nothing_when_it_is_no_longer_allowed(world):
    """본인의 다른 컴퓨터가 누른 실행(D886)은 말을 보내기 바로 앞에 한 번 더 묻는다 - 거두어졌으면 대화가 생기지 않고, 다음 실행을 막지도 않는다."""
    world.routine(on=False)

    def taken_back():
        raise PermissionError('taken back')
    with pytest.raises(PermissionError):
        await world.scheduler.fire('tidy-up', recheck=taken_back)
    assert world.words() == [] and state()['active'] is None and 'active_chat' not in state() and 'automation.fired' not in [row['event'] for row in events()]
    assert (await world.scheduler.fire('tidy-up', recheck=lambda: None))['thread_id'] == world.words()[0][0]


@pytest.mark.parametrize('conversation', ['new', 'same'])
@pytest.mark.parametrize('read', ['ok', 'failed', 'timeout'])
async def test_round_just_after_a_stand_in_ends(world, monkeypatch, conversation, read):
    monkeypatch.setattr(chat_next_plan, '_now', lambda: world.now)
    storage.save_app_settings({'chat_next_plan': True})
    doc = custom('reviewer')
    chat_engine.set_switches('reviewer', {'enabled': True})
    world.routine(agent='reviewer', conversation=conversation)
    until = world.start + 30 * MINUTE
    row = {'base_agent': 'codex', 'engine': {'model_id': 'codex'}, 'until': until.isoformat(),
           'instead': chat_next_plan._runs_on(doc, None)}
    chat_next_plan._change(lambda plans: plans['stand_ins'].update(reviewer=row))

    def load_agent():
        listing = chat_engine.listing(conn_id=chat_engine.CONNECTION_ID)
        agent = next(a for a in listing['agents'] if a['agentId'] == 'reviewer')
        world.engine.agent('reviewer', driver=agent['baseDriver'])
        for thread in world.engine.threads.values():
            thread.update(driver=agent['baseDriver'], model=agent['model'])

    route = world.engine._route

    def handle(request, path, body):
        if path != chat_engines.READ_LISTS_PATH:
            return route(request, path, body)
        if read == 'timeout':
            raise httpx.ReadTimeout('late', request=request)
        if read == 'failed':
            raise Refused(503, 'unavailable', 'Unavailable')
        load_agent()
        return world.engine._answer(200, {'ok': True})

    monkeypatch.setattr(world.engine, '_route', handle)
    load_agent()
    assert world.engine.agents['reviewer']['driver'] == 'codex'
    world.engine.calls.clear()
    await world.tick(15)
    [(first, _)] = world.words()
    assert not any(path == chat_engines.READ_LISTS_PATH for _, path, _ in world.engine.calls)
    world.engine.finish(first, 'One')
    world.engine.calls.clear()
    world.now = until + timedelta(seconds=0.05)
    chat_engine.listing(conn_id='other')
    chat_engine.listing()
    await world.tick()
    threads = engine_threads.THREADS_PATH
    send = threads if conversation == 'new' else f'{threads}/{first}/messages'
    assert [path for method, path, _ in world.engine.calls if method == 'POST' and path in (chat_engines.READ_LISTS_PATH, send)] == [
        chat_engines.READ_LISTS_PATH, send]
    if read == 'ok':
        assert len(world.words()) == 2
        assert world.engine.admissions[-1]['driver'] == 'claudeAgent'


async def test_a_round_waits_for_an_agent_the_engine_has_not_added_yet(world):
    custom('reviewer')
    chat_engine.set_switches('reviewer', {'enabled': True})
    world.engine.agent('reviewer', registered=False)
    world.routine(agent='reviewer', conversation='same')
    before = state()
    assert 0 < await world.tick(15) <= scheduler_module.HOLD_RETRY_SECONDS + 1
    assert state() == before and events() == [] and engine_threads.list_records('routine') == []
    for _ in range(3):
        await world.tick(1)
    assert state()['blocked'] == 'agent_checking' and reasons() == ['agent_checking']

    world.engine.agent('reviewer')
    await world.tick(1)
    assert len(world.words()) == 1 and state()['daily']['count'] == 1 and 'blocked' not in state()


def _lose_the_answer(world, monkeypatch, name):
    """엔진은 받았는데 그 답이 오지 않는다."""
    handle = getattr(world.engine, name)

    def lost(*args):
        handle(*args)
        monkeypatch.setattr(world.engine, name, handle)
        raise httpx.ReadTimeout('The answer was lost')

    monkeypatch.setattr(world.engine, name, lost)


async def test_a_start_whose_answer_was_lost_is_the_same_round(world, monkeypatch):
    world.routine(conversation='same')
    for name, texts in (('_create', ['One']), ('_message', ['One', 'Two'])):
        _lose_the_answer(world, monkeypatch, name)
        await world.tick(15)
        [thread] = world.engine.threads
        seat = state()['active_chat']
        assert (seat['thread_id'], seat['run_id']) == (thread, None)
        world.engine.finish(thread, texts[-1])
        await world.tick(1)
        assert state()['last_result'] == 'completed' and state()['report']['body'] == texts[-1]
        world.now -= MINUTE
    assert len(world.words()) == 2 and state()['daily']['count'] == 2


async def test_a_message_the_engine_never_got_ends_its_round(world):
    ident = world.routine(conversation='same')
    world.engine.slow = True                                              # 살아 있다고 답한 뒤 보내기가 닿지 않는다
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(engine_threads, 'readiness', lambda **kw: {'ready': True, 'problem': None})
        await world.tick(15)
    seat = state()['active_chat']
    assert seat['thread_id'] and seat['run_id'] is None and world.words() == []
    world.engine.slow = False
    await world.tick(1)
    assert state()['active_chat']['thread_id'] == seat['thread_id']       # 막 보낸 것은 아직 서는 중일 수 있다
    await world.tick(2)
    assert state()['completion']['reason'] == 'not_received' and 'chat' not in state()
    assert engine_threads.read_record(seat['thread_id']) is None
    await world.tick(12)
    assert len(world.words()) == 1 and events(ident)[-1]['event'] == 'automation.fired'


async def test_nabla_stopping_mid_start_loses_neither_the_chat_nor_the_one_before(world):
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(kept, _)] = world.words()
    world.engine.finish(kept, 'One')
    await world.tick(1)
    before = state()

    def stopped_with(rid, routine, *, sent):
        """`_fire_chat` 이 자리를 적은 뒤 거기까지만 하고 Nabla 가 꺼진 상태."""
        plan, reason, _ = chat_runs.prepare(routine, None)
        assert reason is None
        store.write_state(ident, {**state(), 'active': rid, 'active_chat': chat_runs.new_seat(routine, plan, world.now, 3600)})
        if sent:
            chat_runs.begin(routine, plan, rid, state()['chat'])
        world.scheduler = world.new_scheduler()

    stopped_with('round-lost', store.definition(ident), sent=False)
    await world.tick(1)
    assert state()['completion'] == {'at': world.now.isoformat(), 'result': 'stopped', 'reason': 'not_sent'}
    assert state()['chat'] == before['chat'] and world.engine.words(kept) == [TASK]

    stopped_with('round-sent', store.definition(ident), sent=True)
    await world.tick(1)
    assert state()['active'] == 'round-sent' and state()['active_chat']['thread_id'] == kept
    world.engine.finish(kept, 'Two')
    await world.tick(1)
    assert state()['report']['body'] == 'Two' and len(world.words()) == 2


async def test_a_start_the_engine_refuses_is_a_failure_with_its_reason(world):
    ident = world.routine(model='claude-sonnet-5-5')
    world.engine.instances[0]['models'] = ['claude-opus-5']               # 그 사이 계정이 그 모델을 잃었다
    await world.tick(15)
    failed = state()
    assert failed['active'] is None and 'active_chat' not in failed and failed['daily']['count'] == 1
    assert failed['completion']['result'] == 'failed' and failed['completion']['reason'] == 'model_not_allowed'
    assert 'claude-sonnet-5-5' in failed['completion']['detail']
    assert [(row['event'], row['result'], row['reason']) for row in events()] == [('automation.completed', 'launch_failed', 'model_not_allowed')]
    assert [alert['result'] for alert in world.alerts] == ['launch_failed'] and engine_threads.list_records('routine') == []
    with pytest.raises(EngineError):
        await world.scheduler.fire(ident)


async def test_a_deleted_chat_ends_its_round_and_the_next_one_opens_another(world):
    world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    world.engine.forget(thread)
    await world.tick(1)
    assert state()['completion'] == {'at': world.now.isoformat(), 'result': 'stopped', 'reason': 'chat_deleted'}
    assert 'chat' not in state() and state()['last_thread'] is None and engine_threads.read_record(thread) is None
    await world.tick(14)
    assert len(world.words()) == 2 and world.words()[1][0] != thread


async def test_editing_or_turning_off_a_routine_leaves_the_round_that_runs_alone(world):
    ident = world.routine(conversation='same', limits={'runtime_seconds': 3600})
    await world.tick(15)
    [(thread, _)] = world.words()
    authoring.update_with(ident, lambda now, _: ({
        **{key: value for key, value in authoring.editable(now).items() if key != 'chat'}, 'name': 'Report only',
        'limits': {'daily_runs': 48, 'runtime_seconds': 1, 'max_calls': 1}}, None))
    authoring.turn(ident, False)
    await world.tick(2)
    assert state()['active_chat']['limit'] == 3600 and world.engine.threads[thread]['runs'][0]['status'] == 'running'
    world.engine.finish(thread, 'Done')
    await world.tick(1)
    assert state()['last_result'] == 'completed' and state()['chat']['thread_id'] == thread
    assert state()['report'] == {'title': 'Done', 'body': 'Done', 'links': []}


async def test_deleting_a_routine_leaves_the_chat_it_works_in(world):
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    authoring.turn(ident, False)
    assert service.delete_routine(ident) == {'id': ident, 'deleted': True}
    assert world.engine.threads[thread]['runs'][0]['status'] == 'running' and engine_threads.read_record(thread) is None
    world.scheduler.home_loop = asyncio.get_running_loop()
    world.scheduler.heard({'caller': {'kind': 'routine', 'key': ident}})          # 지우기 직전에 온 감시자의 알림
    await world.tick(1)
    assert state() == {} and world.alerts == []


async def test_a_round_needs_its_agent_and_its_folder(world, tmp_path):
    project = world.project(tmp_path)
    ident = world.routine(project_id=project['project_id'], worktree=True)
    projects.update_project(project['project_id'], {'autonomy': {'paused': True}})
    await world.tick(15)
    projects.update_project(project['project_id'], {'autonomy': {'paused': False}})
    await world.tick(15)
    [(thread, _)] = world.words()
    made = next(body for method, path, body in world.engine.calls if (method, path) == ('POST', '/api/nabla/threads'))
    assert made['workspaceStrategy'] == 'worktree' and made['workspace']['path'] == (tmp_path / 'site').as_posix()
    world.engine.finish(thread, 'Done')
    await world.tick(1)

    (tmp_path / 'site').rename(tmp_path / 'moved')
    await world.tick(14)
    assert state()['completion']['reason'] == 'project_missing' and state()['completion']['detail']
    (tmp_path / 'moved').rename(tmp_path / 'site')
    roster.save_agent({**roster.get_agent('claude'), 'enabled': False})
    await world.tick(15)
    assert reasons(ident) == ['project_paused', 'project_missing', 'agent_disabled'] and state()['daily']['count'] == 1


async def test_a_slow_start_does_not_hold_back_another_routine(world):
    slow, quick = world.routine('slow-one'), world.routine('quick-one')
    waiting, release = threading.Event(), threading.Event()
    begin = chat_runs.begin

    def held(routine, *args):
        if routine['id'] == slow:
            waiting.set()
            assert release.wait(20)
        return begin(routine, *args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chat_runs, 'begin', held)
        ticking = asyncio.create_task(world.tick(15))
        try:
            assert await asyncio.to_thread(waiting.wait, 20)
            while not state(quick).get('active_chat', {}).get('thread_id'):
                await asyncio.sleep(0.01)
            with pytest.raises(ValueError):                               # 보내는 동안에는 그 Routine 을 고치지 못한다
                authoring.update_with(slow, lambda now, _: (authoring.editable(now), None))
        finally:
            release.set()
        await ticking
    assert state(slow)['active_chat']['thread_id'] and len(world.words()) == 2


async def test_the_engine_watcher_ends_a_round_without_waiting_for_the_tick(world):
    watch = EngineWatch()
    world.scheduler = world.new_scheduler(watch)
    world.routine()
    await world.tick(15)
    [(thread, _)] = world.words()
    await world.scheduler.start()
    try:
        await asyncio.to_thread(watch.poll_once)
        world.engine.finish(thread, 'Done')
        watch.nudge(thread)
        await asyncio.to_thread(watch.poll_once)
        while state().get('active_chat'):
            await asyncio.sleep(0.01)
    finally:
        await world.scheduler.close()
    assert state()['last_result'] == 'completed' and [alert['body'] for alert in world.alerts] == ['Done']
    watch._emit({'threadId': thread, 'caller': {'kind': 'routine', 'key': 'tidy-up'}})        # 닫힌 뒤에는 듣지 않는다
    assert not world.scheduler.pending


def crew(world, permission='edits'):
    """리더가 Claude Code 이고 Codex 가 멤버인 저장된 팀 - Chat 의 목록에서 그 팀의 id 를 돌려준다."""
    atomic_io.write_json(storage.structures_dir() / 'crew.json', {
        'meta': {'id': 'crew', 'name': 'Care team', 'description': 'Keeps the site healthy'}, 'policy': {'permission': permission},
        'graph': {'nodes': [{'id': 'lead', 'kind': 'agent', 'agent_ref': 'claude', 'role': {'title': 'Lead'}, 'role_prompt': 'Split the work.'},
                            {'id': 'fixer', 'kind': 'agent', 'agent_ref': 'codex', 'role': {'title': 'Fixer'}, 'role_prompt': 'Fix one thing.'}],
                  'edges': [{'from': 'lead', 'to': 'fixer'}]}})
    talks_to = chat_engine_leads.team_agent_id('crew')
    world.engine.agent(talks_to)
    return talks_to


async def test_a_team_gets_the_round_through_its_lead(world):
    """과제는 사람이 적은 말 그대로다 - 누가 멤버이고 무엇을 맡는지는 그 팀의 지침이 말한다."""
    talks_to = crew(world)
    world.routine(team='crew', permission='ask')
    await world.tick(15)
    [(thread, _)] = world.words()
    assert world.engine.threads[thread]['instanceId'] == f'nabla-{talks_to}' and world.engine.words(thread) == [TASK]
    world.engine.finish(thread, 'The fixer changed one file.')
    await world.tick(1)
    assert [(row['event'], row.get('runner')) for row in events()][0] == ('automation.fired', 'team')
    assert state()['last_result'] == 'completed' and [alert['body'] for alert in world.alerts] == ['The fixer changed one file.']


@pytest.mark.parametrize('submodel,name', [('o3-deep-research',) * 2, ('o4-mini-deep-research',) * 2, (None, 'o4-mini-deep-research')])
@pytest.mark.parametrize('node', ['fixer', 'lead'])
async def test_a_team_with_an_ended_model_is_told_with_the_date_and_uses_nothing(world, node, submodel, name):
    """리더가 살아 있어도 멤버의 모델이 끝났으면 보내지 않는다. 리더 노드가 끝난 모델로 덮어썼으면 리더 자신의 모델로 바꿔 돌지 않는다."""
    crew(world)
    world.routine(team='crew')
    models = storage.registry_dir() / 'models.json'
    shipped = json.loads((REPO_ROOT / 'registry' / 'models.json').read_text(encoding='utf-8'))
    atomic_io.write_json(models, [*json.loads(models.read_text(encoding='utf-8')), next(row for row in shipped if row['id'] == 'openai-deep-research')])
    path = storage.structures_dir() / 'crew.json'
    doc = json.loads(path.read_text(encoding='utf-8'))
    next(n for n in doc['graph']['nodes'] if n['id'] == node)['model'] = {'id': 'openai-deep-research', **({'submodel': submodel} if submodel else {})}
    atomic_io.write_json(path, doc)
    await world.tick(15)
    detail = state()['completion']['detail']
    assert reasons() == ['team_unavailable'] and world.words() == [] and 'daily' not in state()
    assert f"Node '{node}' → openai-deep-research: " in detail and f'{name}, 2026-07-23' in detail and detail.endswith('Choose another model')
    [told] = [r['source'] for r in reports.list_reports()['reports'] if (r.get('source') or {}).get('kind') == 'routine']
    assert told['detail'] == detail


async def test_a_round_needs_its_team_and_what_the_team_may_do(world):
    talks_to = crew(world)
    world.routine(team='crew', permission='edits')
    crew(world, 'plan')
    await world.tick(15)
    assert state()['completion']['detail'] == 'Care team may not run with edits access.'
    crew(world)
    chat_engine.write_setting(talks_to, enabled=False)
    await world.tick(15)
    (storage.structures_dir() / 'crew.json').unlink()
    await world.tick(15)
    assert reasons() == ['team_unavailable', 'team_unavailable', 'team_missing'] and world.words() == [] and 'daily' not in state()


@pytest.mark.parametrize('changes', [
    {'schema': 3}, {'chat': {'permission': 'root', 'conversation': 'new', 'worktree': False}}, {'chat': 'yes'},
    {'chat': {'permission': 'ask', 'conversation': 'new', 'worktree': False, 'sandbox': 'off'}}, {'runner': 'hermes_import'},
])
async def test_a_chat_block_this_version_does_not_know_is_not_run(world, changes):
    ident = world.routine()
    atomic_io.write_json(store.path('definition', ident), {**store.definition(ident), **changes})
    for _ in range(2):
        await world.tick(15)
    assert world.engine.threads == {} and reasons() == ['unsupported'] and 'daily' not in state()


# ── 쉬기(D907) ────────────────────────────────────────────────────────────────
def _use_world_clock(world, monkeypatch):
    import _engine_fake

    monkeypatch.setattr(authoring, 'clock', lambda: world.now)
    monkeypatch.setattr(_engine_fake, '_now', lambda: world.now.isoformat())


def _rest(ident, thread_id, until, reason='Waiting for quota reset'):
    return chat_engine.routine_update(
        {'id': chat_engine.CONNECTION_ID},
        ident,
        {'threadId': thread_id, 'agentId': 'basic:claudeAgent', 'rest': {'until': until, 'reason': reason}},
    )


async def test_rest_skips_scheduled_rounds_until_wake_time_and_resumes_interval(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=2)
    ans = _rest(ident, thread, wake.isoformat(), 'Quota resets in two hours')
    assert ans['warnings'] == []
    assert ans['routine']['rest'] == {'until': wake.isoformat(), 'reason': 'Quota resets in two hours'}
    assert state()['active_chat']['thread_id'] == thread and state()['next_run'] == wake.isoformat()
    assert any(row['event'] == 'automation.resting' and row['until'] == wake.isoformat()
               and row['reason'] == 'Quota resets in two hours' and row['by'] == 'basic:claudeAgent' for row in events())

    world.engine.finish(thread, 'Nothing to do.')
    await world.tick(1)
    assert state()['last_result'] == 'completed' and state()['daily']['count'] == 1 and state()['rest']['until'] == wake.isoformat()

    for mins in (14, 15, 30, 59):
        await world.tick(mins)
        assert len(world.words()) == 1 and state()['daily']['count'] == 1 and 'rest' in state()

    await world.tick(1)                                                   # 정확히 wake 시각이다
    assert len(world.words()) == 2 and state()['daily']['count'] == 2 and 'rest' not in state()
    assert state()['next_run'] == (wake + 15 * MINUTE).isoformat()
    world.engine.finish(thread, 'Back to work.')
    await world.tick(1)
    await world.tick(14)                                                  # 그 다음부터는 원래 15분 간격이다
    assert len(world.words()) == 3 and state()['daily']['count'] == 3


async def test_rest_wakes_at_next_regular_time_on_new_turn_and_follows_new_rest(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=2)
    _rest(ident, thread, wake.isoformat(), 'Waiting for answer')          # rest.at == start + 15m
    world.engine.finish(thread, 'Quiet.')
    await world.tick(1)                                                   # start + 16m

    # 시작하지 않고 걷힌 차례(startedAt is None)와 쉬기 전 차례(1회차 자신)는 깨우지 않는다
    assert world.engine.answered_first(thread)['startedAt'] is None
    await world.tick(14)                                                  # start + 30m (첫 원래 때)
    assert len(world.words()) == 1 and 'rest' in state()

    # 새 차례가 시작돼도 다음 원래 때(start + 45m) 앞에는 보지도 깨우지도 않는다
    await world.tick(2)                                                   # start + 32m
    peeks = 0
    real_peek = engine_threads.peek

    def counted_peek(tid, *args, **kwargs):
        nonlocal peeks
        peeks += 1
        return real_peek(tid, *args, **kwargs)

    monkeypatch.setattr(engine_threads, 'peek', counted_peek)
    turn = world.engine.inject(thread, 'Check this now.', created_by='user', source='web')
    assert turn['startedAt'] == world.now.isoformat()
    world.engine.finish(thread, 'Noted.')
    for mins in (5, 7):                                                   # start + 37m, start + 44m
        await world.tick(mins)
        assert len(world.words()) == 1 and 'rest' in state() and peeks == 0

    await world.tick(1)                                                   # start + 45m (다음 원래 때)
    assert peeks == 1 and len(world.words()) == 2 and 'rest' not in state()
    assert any(row['event'] == 'automation.rest_ended' and row['reason'] == 'turn' for row in events())

    # 새 차례 안에서 다시 쉬게 하면 그 새것을 따른다
    second_wake = world.now + timedelta(hours=3)
    _rest(ident, thread, second_wake.isoformat(), 'First pause')
    world.engine.finish(thread, 'Paused.')
    await world.tick(1)                                                   # start + 46m
    await world.tick(4)                                                   # start + 50m
    world.engine.inject(thread, 'Still hold off.', created_by='user', source='web')
    third_wake = world.now + timedelta(hours=4)
    _rest(ident, thread, third_wake.isoformat(), 'Extended pause')        # 새 차례 안에서 rest.at == start + 50m
    world.engine.finish(thread, 'Extended.')
    await world.tick(15)                                                  # start + 65m (새 rest.at 뒤 첫 원래 때)
    assert len(world.words()) == 2 and state()['rest']['until'] == third_wake.isoformat()
    world.now = third_wake
    await world.tick(0)
    assert len(world.words()) == 3 and 'rest' not in state()


async def test_rest_wakes_on_open_team_todo_change_in_same_organization(world, tmp_path, monkeypatch):
    if not optional_modules.present('backend.people_todos'):
        pytest.skip('people module is absent')
    _use_world_clock(world, monkeypatch)
    todos = optional_modules.lazy('backend.people_todos')
    tenancy_orgs = optional_modules.lazy('backend.tenancy_orgs')
    org_ctx = optional_modules.lazy('backend.people_org_context')

    crew(world)
    web = world.project(tmp_path, 'web')
    api = world.project(tmp_path, 'api')
    other_proj = world.project(tmp_path, 'other-org-repo')
    person = 'usr_' + 'a' * 32
    orgs = tenancy_orgs.for_root(world.root)
    org1 = orgs.create('Acme', created_by=person)
    orgs.assign_project(org1.id, web['project_key'])
    orgs.assign_project(org1.id, api['project_key'])
    org2 = orgs.create('Beta', created_by=person)
    orgs.assign_project(org2.id, other_proj['project_key'])
    org1_fresh = org_ctx.organization(world.root, org1.id)
    org2_fresh = org_ctx.organization(world.root, org2.id)
    web_ctx = org_ctx.project_context(world.root, web['project_id'])
    api_ctx = org_ctx.project_context(world.root, api['project_id'])
    other_ctx = org_ctx.project_context(world.root, other_proj['project_id'])

    ident = world.routine(team='crew', project_id=web['project_id'], conversation='new')
    # 쉬기 전 할 일은 깨우지 않는다
    before_todo, _ = todos.create_todo(world.root, org1_fresh, web_ctx, person_id=person, title='Old work',
                                       request_id='old', team='crew', now=world.now.timestamp())
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=3)
    _rest(ident, thread, wake.isoformat(), 'Queue is empty')
    world.engine.finish(thread, 'Empty.')
    await world.tick(1)                                                   # start + 16m

    # 다른 팀, 끝낸 줄, 다른 조직의 할 일은 깨우지 않는다
    later = world.now.timestamp()
    todos.create_todo(world.root, org1_fresh, web_ctx, person_id=person, title='Other team', request_id='other-team', team='other', now=later)
    done_row, _ = todos.create_todo(world.root, org1_fresh, web_ctx, person_id=person, title='Already done', request_id='done-one', team='crew', now=later)
    todos.finish_todo(world.root, org1_fresh, web_ctx, todo_id=done_row['id'], person_id=person, now=later + 1)
    todos.create_todo(world.root, org2_fresh, other_ctx, person_id=person, title='Other org', request_id='other-org', team='crew', now=later + 1)
    await world.tick(14)                                                  # start + 30m
    assert len(world.words()) == 1 and 'rest' in state()

    # 같은 조직의 다른 프로젝트(api)에 이 팀의 열린 할 일이 서면 다음 원래 때(start + 45m)에 깬다
    await world.tick(2)                                                   # start + 32m
    todos.create_todo(world.root, org1_fresh, api_ctx, person_id=person, title='Fix API timeout', request_id='new-api', team='crew', now=world.now.timestamp())
    await world.tick(12)                                                  # start + 44m - 앞에는 깨지 않는다
    assert len(world.words()) == 1 and 'rest' in state()
    await world.tick(1)                                                   # start + 45m
    assert len(world.words()) == 2 and 'rest' not in state()
    assert any(row['event'] == 'automation.rest_ended' and row['reason'] == 'todo' for row in events())

    # 쉬기 전부터 있던 열린 할 일을 쉬는 중에 고쳐도 다음 원래 때에 깬다
    second_thread = world.words()[-1][0]
    _rest(ident, second_thread, (world.now + timedelta(hours=3)).isoformat(), 'Waiting again')
    world.engine.finish(second_thread, 'Done.')
    await world.tick(1)                                                   # start + 46m
    todos.update_todo(world.root, org1_fresh, web_ctx, todo_id=before_todo['id'], base_revision=before_todo['revision'],
                      title='Old work updated', now=world.now.timestamp())
    await world.tick(14)                                                  # start + 60m
    assert len(world.words()) == 3 and 'rest' not in state()


async def test_rest_stays_asleep_on_errors_and_checks_once_on_restart(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    _rest(ident, thread, (world.now + timedelta(hours=3)).isoformat(), 'Quiet hours')
    world.engine.finish(thread, 'Quiet.')
    await world.tick(1)                                                   # start + 16m
    await world.tick(4)                                                   # start + 20m
    world.engine.inject(thread, 'Wake up', created_by='user', source='web')
    world.engine.finish(thread, 'Replied.')

    # 엔진이 꺼졌거나 peek 이 실패하면 쉬는 채로 둔다
    world.engine.down = True
    await world.tick(10)                                                  # start + 30m
    assert len(world.words()) == 1 and 'rest' in state()

    world.engine.down = False
    real_peek = engine_threads.peek
    monkeypatch.setattr(engine_threads, 'peek', lambda *a, **kw: (_ for _ in ()).throw(EngineError(502, 'engine_failed', 'boom')))
    await world.tick(15)                                                  # start + 45m
    assert len(world.words()) == 1 and 'rest' in state()

    # 다시 닿으면 다음 원래 때(start + 60m)에 보고 깬다
    monkeypatch.setattr(engine_threads, 'peek', real_peek)
    await world.tick(10)                                                  # start + 55m
    assert len(world.words()) == 1 and 'rest' in state()
    await world.tick(5)                                                   # start + 60m
    assert len(world.words()) == 2 and 'rest' not in state()

    # 앱을 다시 켜도(new_scheduler) 쉬는 채이고, 원래 때에 한 번 본다
    _rest(ident, thread, (world.now + timedelta(hours=3)).isoformat(), 'Resting across restart')
    world.engine.finish(thread, 'Quiet again.')
    await world.tick(1)                                                   # start + 61m
    await world.tick(4)                                                   # start + 65m
    checks = 0
    real_called = chat_runs.called

    def counted_called(routine, st):
        nonlocal checks
        checks += 1
        return real_called(routine, st)

    monkeypatch.setattr(chat_runs, 'called', counted_called)
    world.scheduler = world.new_scheduler()
    await world.tick(0)
    assert checks == 0 and 'rest' in state()
    await world.tick(10)                                                  # start + 75m
    assert checks == 1 and 'rest' in state() and len(world.words()) == 2
    await world.tick(1)                                                   # 다음 틱에는 다시 보지 않는다
    assert checks == 1 and 'rest' in state()

    # 꺼진 사이에 원래 때(start + 90m)가 지났으면 켠 때에 바로 보고 깬다
    world.engine.inject(thread, 'Before Nabla closed', created_by='user', source='web')
    world.engine.finish(thread, 'Noted.')
    world.scheduler = world.new_scheduler()
    await world.tick(20)                                                  # start + 96m
    assert checks == 2 and 'rest' not in state() and len(world.words()) == 3


async def test_a_look_never_ends_a_rest_that_changed_meanwhile(world, monkeypatch):
    """들여다보는 사이에 그 대화가 다시 쉬겠다고 하면 새 것을 따른다."""
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    _rest(ident, thread, (world.now + timedelta(hours=2)).isoformat(), 'Waiting')
    world.engine.finish(thread, 'Quiet.')
    await world.tick(1)                                                   # start + 16m
    later = (world.now + timedelta(hours=5)).isoformat()

    def answered_meanwhile(routine, st):
        _rest(ident, thread, later, 'Waiting longer')
        return 'turn'

    monkeypatch.setattr(chat_runs, 'called', answered_meanwhile)
    await world.tick(14)                                                  # start + 30m
    assert len(world.words()) == 1 and state()['rest']['until'] == state()['next_run'] == later
    assert not any(row['event'] == 'automation.rest_ended' for row in events())


async def test_a_rest_keeps_the_rhythm_of_an_interval(world, monkeypatch):
    """몇 분마다 도는 Routine 은 쉬겠다고 말한 때가 아니라 원래 돌던 때부터 센다."""
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    looks = []
    monkeypatch.setattr(chat_runs, 'called', lambda routine, st: looks.append((world.now - world.start) // MINUTE))
    await world.tick(7)                                                   # start + 22m - 회차가 도는 가운데 쉬겠다고 한다
    _rest(ident, thread, (world.start + timedelta(minutes=70)).isoformat(), 'Waiting')
    world.engine.finish(thread, 'Quiet.')
    for _ in range(8):                                                    # start + 62m 까지 5분마다 틱이 돈다
        await world.tick(5)
    assert looks == [32, 47, 62] and len(world.words()) == 1              # 30m · 45m · 60m 뒤의 첫 틱이다

    # 원래 때보다 이르면 쉬지 않는다. 이미 쉬고 있었으면 원래 때로 돌아간다
    early = _rest(ident, thread, (world.start + timedelta(minutes=74)).isoformat(), 'Almost there')
    assert early['warnings'] and 'rest' not in state() and state()['next_run'] == (world.start + timedelta(minutes=75)).isoformat()


async def test_run_now_edits_and_toggle_end_rest_while_turn_off_leaves_state_untouched(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    world.engine.finish(thread, 'One.')
    await world.tick(1)

    def put_to_rest():
        _rest(ident, thread, (world.now + timedelta(hours=3)).isoformat(), 'Hold off')
        assert 'rest' in state()

    # 1. Run now
    put_to_rest()
    regular = (world.start + 30 * MINUTE).isoformat()                     # 지금은 start + 16m 이다
    started = await world.scheduler.fire(ident)
    assert started['status'] == 'running' and 'rest' not in state() and state()['next_run'] == regular
    world.engine.finish(thread, 'Manual run.')
    await world.tick(1)

    # 2. 이름만 고친 것
    put_to_rest()
    chat_engine.routine_update({'id': chat_engine.CONNECTION_ID}, ident,
                               {'threadId': thread, 'agentId': 'basic:claudeAgent', 'name': 'Tidy up renamed'})
    assert 'rest' not in state() and state()['next_run'] == regular

    # 3. 일정을 고친 것
    put_to_rest()
    chat_engine.routine_update({'id': chat_engine.CONNECTION_ID}, ident,
                               {'threadId': thread, 'agentId': 'basic:claudeAgent', 'everyMinutes': 20})
    assert 'rest' not in state() and state()['next_run'] == (world.now + 20 * MINUTE).isoformat()

    # 4. 끄기만 한 것은 상태 파일을 건드리지 않는다
    put_to_rest()
    state_path = store.path('state', ident, 'state.json')
    raw_before = state_path.read_bytes()
    off = chat_engine.routine_update({'id': chat_engine.CONNECTION_ID}, ident,
                                     {'threadId': thread, 'agentId': 'basic:claudeAgent', 'turnOff': 'Pausing for maintenance'})
    assert state_path.read_bytes() == raw_before
    assert off['routine']['enabled'] is False and off['routine']['rest'] is None

    # 5. 껐다 다시 켜면 쉬는 것이 끝나고 next_run 이 원래 때다
    authoring.turn(ident, True, now=world.now)
    assert 'rest' not in state() and state()['next_run'] == (world.now + 20 * MINUTE).isoformat()


async def test_a_rest_ends_at_its_time_even_when_no_round_may_start(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same', limits={'daily_runs': 1})
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=2)
    _rest(ident, thread, wake.isoformat(), 'Waiting')
    world.engine.finish(thread, 'Quiet.')
    await world.tick(1)
    world.now = wake
    await world.tick(0)
    assert reasons() == ['daily_cap'] and 'rest' not in state() and state()['next_run'] == (wake + 15 * MINUTE).isoformat()


async def test_an_unreadable_state_does_not_stop_an_edit(world):
    ident = world.routine(conversation='same')
    store.path('state', ident, 'state.json').write_text('{broken', encoding='utf-8')
    saved, now_state, _ = authoring.update_with(ident, lambda now, _: ({**authoring.editable(now), 'name': 'Renamed'}, None))
    assert saved['name'] == 'Renamed' and now_state == {}


async def test_unready_round_restores_rest_and_next_run(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    custom('reviewer')
    chat_engine.set_switches('reviewer', {'enabled': True})
    world.engine.agent('reviewer')
    ident = world.routine(agent='reviewer', conversation='new')
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=2)
    _rest(ident, thread, wake.isoformat(), 'Waiting')
    world.engine.finish(thread, 'One.')
    await world.tick(1)
    before = state()

    # 엔진이 아직 에이전트를 등록하지 않아 begin 에서 NotReady 가 나면 untouched 로 rest 와 next_run 이 그대로 돌아온다
    world.engine.agent('reviewer', registered=False)
    assert await world.scheduler.fire(ident) == {'status': 'skipped', 'reason': 'agent_checking'}
    assert state() == before

    world.now = wake
    await world.tick(0)
    assert state() == before

    world.engine.down = True
    await world.tick(0)
    assert state() == before

    world.engine.down = False
    world.engine.agent('reviewer', registered=True)
    await world.tick(1)
    assert len(world.words()) == 2 and 'rest' not in state()


async def test_rest_rejections_and_warnings(world, monkeypatch):
    _use_world_clock(world, monkeypatch)
    ident = world.routine(conversation='same')
    await world.tick(15)
    [(thread, _)] = world.words()
    future = (world.now + timedelta(hours=2)).isoformat()
    conn = {'id': chat_engine.CONNECTION_ID}

    def refused(routine_id, body, status):
        with pytest.raises(EngineError) as exc:
            chat_engine.routine_update(conn, routine_id, body)
        assert exc.value.status == status
        return exc.value

    # 다른 대화에서 403, 없는 Routine 404
    refused(ident, {'threadId': 'other-thread-id', 'agentId': 'basic:claudeAgent', 'rest': {'until': future, 'reason': 'Wait'}}, 403)
    refused('no-such-routine', {'threadId': thread, 'agentId': 'basic:claudeAgent', 'rest': {'until': future, 'reason': 'Wait'}}, 404)

    # 다른 칸 · turnOn · turnOff 와 함께 422, 만들기도 422
    for extra in ({'name': 'Renamed'}, {'turnOn': True}, {'turnOff': 'Stopping'}):
        refused(ident, {'threadId': thread, 'agentId': 'basic:claudeAgent', 'rest': {'until': future, 'reason': 'Wait'}, **extra}, 422)
    with pytest.raises(EngineError) as exc:
        chat_engine.routine_create(conn, {'threadId': thread, 'agentId': 'basic:claudeAgent', 'name': 'New', 'task': TASK,
                                          'everyMinutes': 15, 'runsIn': 'chat', 'rest': {'until': future, 'reason': 'Wait'}})
    assert exc.value.status == 422

    # 시각 · 까닭 거절(422)
    for bad_until in ('2027-01-01T14:00:00', 'not-a-time', (world.now - MINUTE).isoformat()):
        err = refused(ident, {'threadId': thread, 'agentId': 'basic:claudeAgent', 'rest': {'until': bad_until, 'reason': 'Wait'}}, 422)
        assert '+09:00' in err.message
    for bad_reason in ('   ', '\u200b', 'line one\nline two', 'a' * 201):
        refused(ident, {'threadId': thread, 'agentId': 'basic:claudeAgent', 'rest': {'until': future, 'reason': bad_reason}}, 422)

    # 한 번짜리 · webhook · 보고서 Routine 은 422
    for bad_id, trigger, chat_part in (
        ('once-chat', {'once_at': (world.now + timedelta(hours=5)).isoformat(), 'timezone': 'UTC'}, {'chat': {}}),
        ('hook-chat', {'kind': 'webhook', 'timezone': 'UTC'}, {'chat': {}}),
        ('report-only', {'every_minutes': 15, 'timezone': 'UTC'}, {}),
    ):
        doc, errs, _ = authoring.validate({
            'id': bad_id, 'name': bad_id, 'owner': {'agent_id': 'claude'}, 'trigger': trigger,
            'task': {'template': TASK}, 'notify': {'when': 'changed'}, **chat_part,
        }, now=world.now)
        assert errs == []
        authoring.create(doc, origin={'kind': 'user'}, now=world.now)
        refused(bad_id, {'threadId': thread, 'agentId': 'basic:claudeAgent', 'rest': {'until': future, 'reason': 'Wait'}}, 422)

    # 주의 글: 24시간 초과 → 24시간으로 줄임
    capped = _rest(ident, thread, (world.now + timedelta(hours=30)).isoformat(), 'Long wait')
    want_cap = (world.now + timedelta(hours=24)).isoformat()
    assert capped['warnings'] and state()['next_run'] == want_cap and state()['rest']['until'] == want_cap

    # 주의 글: 다음 원래 때보다 이르면 앞의 rest 를 걷고 원래 때로 되돌림
    earlier = _rest(ident, thread, (world.now + 5 * MINUTE).isoformat(), 'Soon anyway')
    assert earlier['warnings'] and 'rest' not in state() and earlier['routine']['rest'] is None
    assert state()['next_run'] == schedule.next_at(store.definition(ident)['trigger'], world.now)

    # 주의 글: 꺼진 Routine 은 아무것도 바꾸지 않음
    world.engine.finish(thread, 'Done.')
    await world.tick(1)
    authoring.turn(ident, False, now=world.now)
    before_off = state()
    off_ans = _rest(ident, thread, (world.now + timedelta(hours=2)).isoformat(), 'Off already')
    assert off_ans['warnings'] and state() == before_off and off_ans['routine']['rest'] is None


async def test_rest_works_without_people_module(world, tmp_path, monkeypatch):
    _use_world_clock(world, monkeypatch)
    crew(world)
    project = world.project(tmp_path)
    ident = world.routine(team='crew', project_id=project['project_id'], conversation='new')
    await world.tick(15)
    [(thread, _)] = world.words()
    wake = world.now + timedelta(hours=2)
    _rest(ident, thread, wake.isoformat(), 'Nothing pending')
    world.engine.finish(thread, 'Quiet.')
    await world.tick(1)

    monkeypatch.setattr(optional_modules, 'present', lambda name: False)
    await world.tick(14)                                                  # start + 30m: 사람 모듈 없이도 오류 없이 쉰다
    assert len(world.words()) == 1 and 'rest' in state()
    world.now = wake
    await world.tick(0)
    assert len(world.words()) == 2 and 'rest' not in state()
