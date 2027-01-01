"""Routine 의 소식이 Inbox 에 오는 길(D868) - 무엇이 소식이고, 몇 번 오고, 어디로 이어지는가.

지키는 것: 알리기로 한 결과는 어느 길로 돈 회차든 한 건으로 오고 열어 볼 대화나 run 을 든다 · 알리지 않기로 한 것과 앞과 같은 것은 오지 않는다 · 새 소식이 없다고 한 회차는
말없이 지나가고 기록만 남는다 · 같은 탈은 한 번만 온다,
잘 끝났거나 고쳤거나 다시 켠 뒤의 탈은 새 소식이다 · 저절로 풀리는 까닭은 소식이 아니다 · 눌러서 돌린 사람에게 그 자리에서 말한 것을 또 적지 않는다 · 에이전트가 스스로 보고한 회차를
두 번 적지 않는다 · 5분마다 알리는 Routine 도 마지막 몇 건만 남긴다.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from backend import atomic_io, reports, roster
from backend.automations import answers, authoring, news, store, team_routines
from backend.automations.scheduler import REPORT_PROMPT, Scheduler, finish
from backend.chat_engine import EngineError
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from tests.engine.test_agent_routines import DUE, REPORT, agent_routine, app, events, hermes, settled  # noqa: F401 - 픽스처
from tests.engine.test_chat_routines import state, world  # noqa: F401 - 픽스처


def inbox():
    """온 차례대로의 소식."""
    return sorted(reports.iter_reports(), key=lambda doc: doc['received_at'])


def troubles():
    return [(doc['source'].get('result'), doc['source'].get('reason')) for doc in inbox()]


@pytest.fixture
def clocked(world, monkeypatch):  # noqa: F811
    """받은 시각도 시험의 시계를 따른다 - 소식의 차례와 「회차가 시작한 뒤」를 잰다."""
    monkeypatch.setattr(reports, 'utc_now', lambda: world.now)
    return world


async def test_the_answer_of_a_round_in_chat_is_a_report_with_its_chat(clocked):
    clocked.routine(when='changed')
    for answer in ('Removed the race in the login test.', 'Removed the race in the login test.', 'Nothing left to fix.'):
        await clocked.tick(15)
        thread = clocked.words()[-1][0]
        clocked.engine.finish(thread, answer)
        await clocked.tick(1)
        await clocked.tick(-1)
    first, last = inbox()                                                 # 가운데 회차의 답은 앞과 같았다
    assert (first['title'], first['body'], first['state'], first['notes']) == ('Removed the race in the login test.',) * 2 + ('unread', [])
    assert first['source'] == {'kind': 'routine', 'routine_id': 'tidy-up', 'routine': 'Tidy up', 'agent_id': 'claude',
                               'sender': roster.get_agent('claude')['name'], 'thread_id': clocked.words()[0][0]}
    assert last['body'] == 'Nothing left to fix.' and last['source']['thread_id'] == thread


async def test_a_round_without_news_passes_in_silence(clocked):
    clocked.routine(when='changed')
    for answer in ('Two tests fail.', 'Nothing new.', '**Nothing new.**', 'Two tests fail.', 'Nothing new.\n\nMay I skip the slow test?', 'Nothing new.'):
        await clocked.tick(15)
        clocked.engine.finish(clocked.words()[-1][0], answer)
        await clocked.tick(1)
        await clocked.tick(-1)
    # 조용한 회차는 마지막으로 알린 것을 잊게 하지 않는다 - 네 번째 답은 처음에 알린 것과 같다
    assert [doc['body'] for doc in inbox()] == ['Two tests fail.', 'Nothing new.\n\nMay I skip the slow test?']
    assert [row['event'] for row in events('tidy-up') if row['event'].startswith('notify.')] == [
        'notify.sent', 'notify.suppressed', 'notify.suppressed', 'notify.suppressed', 'notify.sent', 'notify.suppressed']
    assert (state()['last_result'], state()['successes'], state()['report']['body']) == ('completed', 6, 'Nothing new.')


async def test_who_asked_to_hear_of_every_run_hears_that_there_is_nothing(clocked):
    clocked.routine(when='every_run')
    for _ in range(2):
        await clocked.tick(15)
        clocked.engine.finish(clocked.words()[-1][0], 'Nothing new.')
        await clocked.tick(1)
        await clocked.tick(-1)
    assert [doc['title'] for doc in inbox()] == ['Nothing new.', 'Nothing new.']


@pytest.mark.parametrize('runner,owner,proposals,notice', [
    ('agent', {'agent_id': 'a'}, None, 'notify.suppressed'),
    ('team', {'team_id': 't'}, [], 'notify.suppressed'),
    ('team', {'team_id': 't'}, [{'title': 'Show the sizes', 'summary': 'One line each.'}], 'notify.sent'),      # 사람이 정할 것이 있다
])
def test_a_report_can_say_that_there_is_nothing_new(runner, owner, proposals, notice):
    routine = {'id': 'r', 'name': 'R', 'runner': runner, 'owner': owner, 'notify': {'when': 'changed'}, 'task': {'template': 'Look at the shop.'}}
    said = {'report': {'title': answers.NOTHING_NEW, 'body': '', 'links': []}, 'state': {'seen': 4}, **({} if proposals is None else {'proposals': proposals})}
    ended, told = finish(routine, {'sent_fingerprint': 'before'}, {'run_id': 'one', 'status': 'completed', 'final_output': json.dumps(said)}, DUE.isoformat())
    assert (ended['last_result'], ended['state'], told) == ('completed', {'seen': 4}, notice)
    assert (ended['sent_fingerprint'] == 'before') is (notice == 'notify.suppressed')
    assert answers.RULE in (REPORT_PROMPT if runner == 'agent' else team_routines.build_team_query(routine, {}))


async def test_the_news_carries_the_folder_of_the_project(clocked, tmp_path):
    """보고를 두고 묻는 대화가 마지막에 쓴 프로젝트가 아니라 그 Routine 의 프로젝트에서 열리게 한다."""
    shop = clocked.project(tmp_path)
    clocked.routine(project_id=shop['project_id'], when='every_run')
    await clocked.tick(15)
    clocked.engine.finish(clocked.words()[0][0], 'Done')
    await clocked.tick(1)
    assert [doc['source']['folder'] for doc in inbox()] == [shop['clones'][0]['path']]


async def test_a_routine_that_tells_nobody_leaves_the_inbox_alone(clocked):
    clocked.routine(when='never')
    await clocked.tick(15)
    clocked.engine.finish(clocked.words()[0][0], 'Done')
    await clocked.tick(1)
    assert state()['last_result'] == 'completed' and inbox() == []


async def test_a_read_only_report_comes_with_its_run(app, hermes):  # noqa: F811
    ident = agent_routine(notify={'when': 'every_run'})
    at = [DUE]
    scheduler = Scheduler(app.state.manager, now=lambda: at[0])
    await scheduler.tick()
    await settled(scheduler)
    [report] = inbox()
    assert (report['title'], report['body']) == (REPORT['report']['title'], REPORT['report']['body'])
    assert report['source'] == {'kind': 'routine', 'routine_id': ident, 'routine': 'Inbox digest', 'agent_id': 'worker', 'sender': 'Worker',
                                'run_id': store.state(ident)['last_run']}
    assert report['connection'] == 'routine-inbox-digest' and roster.get_agent(report['personal_agent']) is None

    await scheduler.fire(ident)                                           # 눌러서 돌린 것의 결과도 온다
    await settled(scheduler)
    assert len(inbox()) == 2


async def test_the_same_trouble_is_told_once_until_a_round_goes_well(clocked):
    clocked.routine()
    for status in ('failed', 'failed', 'completed', 'failed'):
        await clocked.tick(15)
        clocked.engine.finish(clocked.words()[-1][0], 'Broken.', status=status)
        await clocked.tick()
        await clocked.tick(1)
        await clocked.tick(-1)
    told = inbox()
    assert [doc['source'].get('result') for doc in told] == ['failed', None, 'failed']
    assert told[0]['body'] == '' and told[0]['title'] == 'Tidy up' and told[0]['source']['thread_id'] == clocked.words()[0][0]


async def test_a_routine_that_cannot_start_is_told_once_and_again_after_a_change(clocked, tmp_path):
    shop = clocked.project(tmp_path)
    ident = clocked.routine(project_id=shop['project_id'])
    (tmp_path / 'site').rename(tmp_path / 'moved')
    for _ in range(3):
        await clocked.tick(15)
    assert troubles() == [('skipped', 'project_missing')] and clocked.words() == []

    authoring.turn(ident, False, now=clocked.now)                         # 껐다 다시 켠 사람은 풀렸다고 여긴다
    authoring.turn(ident, True, now=clocked.now)
    await clocked.tick(15)
    assert len(inbox()) == 2
    row = {**store.definition(ident), 'task': {'template': 'Another task.'}}
    atomic_io.write_json(store.path('definition', ident), row)
    for _ in range(2):
        await clocked.tick(15)
    assert troubles() == [('skipped', 'project_missing')] * 3


async def test_the_person_who_pressed_run_now_is_told_there_and_not_in_the_inbox(clocked):
    ident = clocked.routine()
    roster.save_agent({**roster.get_agent('claude'), 'enabled': False})
    assert (await clocked.scheduler.fire(ident))['reason'] == 'agent_disabled' and inbox() == []
    await clocked.tick(15)
    assert troubles() == [('skipped', 'agent_disabled')]                  # 일정은 아무도 보지 않는 때에 돈다


async def test_a_start_that_fails_is_told_unless_a_person_pressed_it(clocked):
    ident = clocked.routine(model='claude-sonnet-5-5')
    clocked.engine.instances[0]['models'] = ['claude-opus-5']             # 그 사이 계정이 그 모델을 잃었다
    with pytest.raises(EngineError):
        await clocked.scheduler.fire(ident)
    assert inbox() == []
    await clocked.tick(15)
    [told] = inbox()
    assert (told['source']['result'], told['source']['reason']) == ('failed', 'model_not_allowed')
    assert 'claude-sonnet-5-5' in told['source']['detail'] and 'thread_id' not in told['source']


SIGNED_OUT = 'Not logged in. Please run /login'


@pytest.mark.parametrize('calls,why', [
    ([{'node': 'agent', 'status': 'timeout', 'error': 'timeout'}], 'runtime_exceeded'),
    ([{'node': 'agent', 'status': 'failed', 'error': "You've hit your weekly limit"}], 'usage_limit_reached'),
    ([{'node': 'agent', 'status': 'failed', 'error': 'API Error: 529 overloaded_error'}], 'provider_unreachable'),
    ([{'node': 'agent', 'status': 'failed', 'error': 'exit code 3'}], None),
    # 앞 노드의 탈이 아니라 마지막으로 그르친 호출이 까닭이다
    ([{'node': 'one', 'status': 'timeout', 'error': 'timeout'}, {'node': 'two', 'status': 'failed', 'error': SIGNED_OUT}, {'node': 'three', 'status': 'ok'}],
     'agent_signed_out'),
    ([], None),
])
def test_the_last_call_that_failed_says_why(calls, why):
    routine = {'id': 'r', 'name': 'R', 'runner': 'agent', 'owner': {'agent_id': 'a'}, 'notify': {'when': 'changed'}}
    ended, _ = finish(routine, {}, {'run_id': 'one', 'status': 'failed', 'node_executions': calls}, DUE.isoformat())
    assert ended['completion'].get('reason') == why


async def test_a_round_that_failed_says_why_in_the_inbox_and_in_its_history(app, hermes):  # noqa: F811
    class SignedOut(MockAdapter):
        async def call(self, *args, **kwargs):
            return AdapterResult(text='', duration=0.0, ok=False, error=SIGNED_OUT)

    app.state.adapter_factory = SignedOut
    SignedOut.spends_money = False
    ident = agent_routine()
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    await scheduler.tick()
    await settled(scheduler)
    [told] = inbox()
    assert (told['source']['result'], told['source']['reason'], told['source']['run_id']) == ('failed', 'agent_signed_out', store.state(ident)['last_run'])
    [ended] = [row for row in events(ident) if row['event'] == 'automation.completed']
    assert (ended['result'], ended['reason']) == ('failed', 'agent_signed_out')


@pytest.mark.parametrize('reason', ['busy', 'overlap', 'daily_cap', 'scout_unchanged', 'no_approved_proposals'])
def test_what_clears_by_itself_is_no_news(reason):
    after = {'completion': {'result': 'skipped', 'reason': reason}}
    assert news.of({'id': 'r', 'name': 'R', 'owner': {'agent_id': 'a'}}, {}, after, None, 'one') is None and 'trouble' not in after


def test_a_change_that_needs_a_person_is_news_every_time():
    routine = {'id': 'r', 'name': 'R', 'owner': {'agent_id': 'a'}}
    after = {'completion': {'result': 'hard_stop_blocked', 'run_id': 'run-1'}}
    for rid in ('one', 'two'):
        item = news.of(routine, after, after, None, rid)
        assert (item['key'], item['source']['result'], item['source']['run_id']) == (rid, 'hard_stop_blocked', 'run-1')


async def test_an_agent_that_reported_by_itself_is_not_quoted_again(clocked):
    clocked.routine(when='every_run')

    async def round_of(reports_itself):
        await clocked.tick(15)
        thread = clocked.words()[-1][0]
        if reports_itself:
            reports.submit_engine_report('conn-1', report_key=f'mine-{len(clocked.words())}', title='Release check', body='Two tests fail.', sender='claude',
                                         thread_id=thread, agent_id='claude', instance_id=None, now=clocked.now)
        clocked.engine.finish(thread, 'I reported it.')
        await clocked.tick(1)
        await clocked.tick(-1)
        return [doc['title'] for doc in inbox()]

    assert await round_of(True) == ['Release check']
    assert await round_of(False) == ['Release check', 'I reported it.']


async def test_a_round_that_nabla_lost_sight_of_is_told_when_it_is_found(app, hermes, monkeypatch):  # noqa: F811
    ident = agent_routine()

    async def nobody_watches(self, routine, rid, lease, ctx=None):
        lease.__exit__(None, None, None)

    monkeypatch.setattr(Scheduler, '_watch', nobody_watches)
    at = [DUE]
    scheduler = Scheduler(app.state.manager, now=lambda: at[0])
    await scheduler.tick()
    await settled(scheduler)
    assert inbox() == [] and store.state(ident)['active']
    app.state.manager.handles.clear()
    at[0] += timedelta(minutes=1)
    await scheduler.tick()
    assert [doc['title'] for doc in inbox()] == [REPORT['report']['title']] and store.state(ident)['active'] is None


def told(clocked, ident, number, **over):
    clocked.now += timedelta(minutes=5)
    return news.write({'key': f'round-{number}', 'title': f'Round {number}', 'body': f'Answer {number}', 'links': [],
                       'source': {'kind': 'routine', 'routine_id': ident, 'routine': ident, 'agent_id': 'claude', 'sender': 'Claude Code'}, **over})


def test_a_routine_that_never_stops_talking_keeps_its_last_news_and_no_more(clocked):
    kept = told(clocked, 'quiet_one', 1, title=' A long \n title ' + 'x' * 400, body='y' * 40_000, links=['https://example.com/a', 'not a link', 7])
    assert (len(kept['title']), len(kept['body'])) == (reports.REPORT_TITLE_CHARS, reports.REPORT_BODY_CHARS) and kept['title'].startswith('A long title x')
    assert kept['connection'] == 'routine-quiet-one' and [link['url'] for link in kept['links']] == ['https://example.com/a']
    rounds = [told(clocked, 'chatty', number) for number in range(150)]   # 하루의 보고 상한(100)보다 많아도 마지막 소식은 온다
    assert [doc['id'] for doc in inbox() if doc['source']['routine_id'] == 'chatty'] == [doc['id'] for doc in rounds[-reports.ROUTINE_KEPT:]]
    assert reports.get_report(kept['id']) == kept                         # 다른 Routine 의 것은 그대로다
    assert told(clocked, 'chatty', 149) == rounds[-1] and len(inbox()) == reports.ROUTINE_KEPT + 1       # 되살린 회차를 두 번 적지 않는다


async def test_an_inbox_that_cannot_be_written_does_not_undo_a_round(clocked, monkeypatch):
    clocked.routine()

    def full(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(reports, '_write_report', full)
    await clocked.tick(15)
    clocked.engine.finish(clocked.words()[0][0], 'Done')
    await clocked.tick(1)
    assert state()['last_result'] == 'completed' and inbox() == [] and [alert['body'] for alert in clocked.alerts] == ['Done']
