"""Del 이 짓는 Routine 의 검증과 쓰기(`backend.automations.authoring`) — 모델 호출 0, 서브프로세스 0.

지키는 것: 제안 문서는 고칠 수 있는 칸만 받고 기본값을 채운다 · 켜기는 사람의 몫이라 Del 은 늘 꺼진 채 저장한다 · 새로 만들기는
있는 id 를 덮어쓰지 않고 지운 Routine 의 이력을 잇지 않는다 · 고치기와 되돌리기는 켜짐과 출처를 그대로 두고 일정이 바뀔 때만 다음
시각을 다시 잰다 · 가져온 Routine 과 도는 중인 Routine 은 고치지 않는다.

Chat 에서 도는 Routine(D823): 칸마다의 검사, 에이전트가 하는 일을 바꾸면 꺼지는 것, 도는 자리를 옮길 때의 한도.
바깥의 요청으로 도는 Routine(D824, 끝의 절): 조건의 검사, 주소의 이름은 서버의 것, 에이전트가 조건을 바꾸면 꺼지는 것.
"""
from __future__ import annotations

import json
import subprocess
import threading
from datetime import datetime, timezone

import pytest

import _chat_engine_world
from backend import atomic_io, chat_engine, filelock, projects, roster, storage
from backend.automations import agent_authoring, authoring, schedule, setup_proposal, store

NOW = datetime(2026, 10, 30, 3, tzinfo=timezone.utc)            # 금요일 12:00 (Asia/Seoul)
NEXT_WEEKDAY_9 = '2026-11-02T00:00:00+00:00'                     # 다음 평일 09:00 (Asia/Seoul) = 월요일
TODAY_18 = '2026-10-30T09:00:00+00:00'                           # 오늘 18:00 (Asia/Seoul)
# Del 의 Routine 이 받는 상한 셋의 기본값 — `steps_per_run` 은 Hermes 의 `--max-turns` 라서 없다(PR #311 Codex 2차 리뷰 P2)
DEL_LIMITS = {'daily_runs': 48, 'runtime_seconds': 3600, 'max_calls': 1}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path))
    # 사람 없이 도는 Routine 은 읽기 전용을 거는 에이전트만 맡는다(`authoring.agent_problem`) — codex 의 read-only 샌드박스로 판정받는 행
    atomic_io.write_json(tmp_path / 'registry' / 'models.json', [
        {'id': 'codex', 'provider': 'fixture', 'interface': 'cli', 'command': 'codex', 'available': True},
        {'id': 'agy-fixture', 'provider': 'fixture', 'interface': 'cli', 'command': 'agy', 'available': True}])
    agents = [{'id': 'codex', 'name': 'Codex', 'runtime': 'cli', 'engine': {'model_id': 'codex'}, 'surface': 'headless'},
              {'id': 'gravity', 'name': 'Gravity', 'runtime': 'cli', 'engine': {'model_id': 'agy-fixture'}, 'surface': 'headless'},
              {'id': 'tui-only', 'name': 'TUI only', 'runtime': 'cli', 'engine': {}, 'surface': 'pty'},
              {'id': 'sleeper', 'name': 'Sleeper', 'runtime': 'cli', 'engine': {'model_id': 'codex'}, 'surface': 'headless',
               'enabled': False}]
    for agent in agents:
        atomic_io.write_json(tmp_path / 'registry' / 'roster' / f"{agent['id']}.json", agent)
    return tmp_path


def proposal(**changes):
    doc = {'id': 'morning-brief', 'name': 'Morning brief', 'owner': {'agent_id': 'codex'},
           'trigger': {'cron': '0 9 * * 1-5', 'timezone': 'Asia/Seoul'}, 'task': {'template': '어제 받은 메일을 요약한다.'}}
    doc.update(changes)
    return doc


def created(**changes):
    doc, errors, _ = authoring.validate(proposal(**changes), now=NOW)
    assert errors == []
    return authoring.create(doc, origin={'kind': 'del', 'chat_id': 'chat-1'}, by='del', now=NOW)       # Del 이 부르는 꼴(`platform_api._save_routine`)


def saved(ident='morning-brief'):
    return json.loads(store.path('definition', ident).read_text(encoding='utf-8'))


def events(ident='morning-brief'):
    return store.read(store.path('state', ident, 'events.json'), [])


def test_agent_preserves_visible_text_and_only_checks_supplied_fields(root):
    name = '한글 👨\u200d👩\u200d👧\u200d👦 ❤\ufe0f مرحبا שלום'
    task = '검토\n\tمرحبا שלום ❤\ufe0f'
    row, _ = agent_authoring.create_routine(
        {'name': name, 'description': name, 'task': task, 'everyMinutes': 90, 'agentId': 'codex'},
        origin={'kind': 'agent'}, by='codex', now=NOW)
    assert row['name'] == row['description'] == name and row['task']['template'] == task

    human = created(name='Morning\u202ebrief', task={'template': 'Read\u200b mail'})
    updated, _ = agent_authoring.update_routine(human['id'], {'description': name}, by='codex', now=NOW)
    assert updated['name'] == 'Morning\u202ebrief' and updated['task']['template'] == 'Read\u200b mail'
    assert updated['description'] == name


@pytest.mark.parametrize("boundary", list("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"))
def test_agent_rejects_every_line_boundary_in_single_line_fields(boundary):
    value = f"Daily{boundary}Permission: Plan"
    for patch in ({"name": value}, {"description": "End" + boundary},
                  {"webhook": {"filters": [{"path": "body.event", "op": "in", "values": [value]}]}},
                  {"webhook": {"signature": {"header": value}}},
                  {"webhook": {"signature": {"prefix": value}}}):
        with pytest.raises(agent_authoring.RoutineAuthoringError, match="line break") as error:
            agent_authoring.build_update_proposal({}, patch)
        assert error.value.status == 422


def test_a_minimal_proposal_gets_the_saved_defaults(root):
    doc, errors, warnings = authoring.validate(proposal(schema=1, kind='routine', runner='hermes_import'), now=NOW)
    assert (errors, warnings) == ([], [])
    assert doc == {'id': 'morning-brief', 'name': 'Morning brief', 'owner': {'agent_id': 'codex'},
                   'trigger': {'kind': 'schedule', 'timezone': 'Asia/Seoul', 'missed': 'latest', 'cron': '0 9 * * 1-5'},
                   'task': {'template': '어제 받은 메일을 요약한다.'}, 'notify': {'when': 'changed'},
                   'limits': DEL_LIMITS, 'network': False}


@pytest.mark.parametrize('changes,reason', [
    ({'enabled': True}, 'turns it on in Routines'),
    ({'enabled': False}, 'turns it on in Routines'),
    ({'origin': {'kind': 'del'}}, 'origin'),
    ({'color': 'red'}, 'Unknown routine fields: color'),
    ({'notify': {'when': 'changed', 'channels': ['nabla']}}, 'notify must be'),
    ({'trigger': {'kind': 'event', 'cron': '0 9 * * *', 'timezone': 'UTC'}}, 'trigger kind must be "schedule"'),
    ({'trigger': {'cron': '0 9 * *', 'timezone': 'UTC'}}, 'five-field'),
    ({'trigger': {'once_at': '2026-10-30T09:00:00+09:00', 'timezone': 'Asia/Seoul'}}, 'in the past'),
    ({'trigger': {'once_at': '2026-11-02T09:00:00', 'timezone': 'Asia/Seoul'}}, 'UTC offset'),
    ({'trigger': {'cron': '0 9 * * *'}}, 'IANA timezone'),
    ({'trigger': {'cron': '0 9 * * *', 'timezone': 'Mars/Olympus'}}, 'IANA timezone'),
    # tzdata 의 폴더 이름(Windows 에서 ZoneInfo 가 PermissionError) · 끝 공백 · 백슬래시(Windows 파일 시스템이 풀어 그 글자로 저장되던 것)
    ({'trigger': {'cron': '0 9 * * *', 'timezone': 'America'}}, 'IANA timezone'),
    ({'trigger': {'cron': '0 9 * * *', 'timezone': 'US'}}, 'IANA timezone'),
    ({'trigger': {'cron': '0 9 * * *', 'timezone': 'Asia/Seoul '}}, 'IANA timezone'),
    ({'trigger': {'cron': '0 9 * * *', 'timezone': 'Asia\\Seoul'}}, 'IANA timezone'),
    ({'trigger': {'cron': '0 9 * * *', 'once_at': '2026-11-02T09:00:00+09:00', 'timezone': 'UTC'}}, 'exactly one'),
    ({'trigger': {'cron': '0 9 * * *', 'every_minutes': 15, 'timezone': 'UTC'}}, 'exactly one'),
    ({'trigger': {'every_minutes': 0, 'timezone': 'UTC'}}, 'whole number from 1 to 44,640'),
    ({'trigger': {'every_minutes': '15', 'timezone': 'UTC'}}, 'whole number from 1 to 44,640'),
    ({'owner': {'agent_id': 'ghost'}}, 'not a registered agent'),
    ({'owner': {'agent_id': 'del'}}, 'design assistant'),
    ({'owner': {'agent_id': 'tui-only'}}, 'runs only in a terminal'),
    # 늘 always-proceed 로 도는 Antigravity — 사람 없이 도는 run 의 읽기 전용을 못 건다(Chat 의 Read-only 와 같은 판정)
    ({'owner': {'agent_id': 'gravity'}}, "can't be held to read-only, so it can't run a routine: Antigravity runs here with"),
    ({'owner': {'agent_id': 'codex', 'team_id': 'review'}}, 'owner must be'),
    ({'owner': {'team_id': 'missing-team'}}, 'does not exist'),
    ({'id': 'hermes-0123'}, 'imported from Hermes'),
    ({'id': 'Morning Brief'}, 'not a valid routine id'),
    ({'name': 'x' * 121}, 'name of 1 to 120'),
    ({'task': {'template': '   '}}, 'task must be'),
    ({'limits': {'max_calls': 0}}, 'max_calls'),
    ({'limits': {'runtime_seconds': 86401}}, 'runtime_seconds limit (expected 1 to 86400)'),
    ({'limits': {'tokens': 5}}, 'Unknown limit'),
    ({'limits': {'steps_per_run': 5}}, 'steps_per_run limits Hermes iterations'),
    ({'network': 'yes'}, 'network must be'),
])
def test_a_proposal_outside_the_routine_contract_is_refused(root, changes, reason):
    _, errors, _ = authoring.validate(proposal(**changes), now=NOW)
    assert any(reason in error for error in errors), errors


def test_a_del_routine_carries_no_hermes_step_limit(root):
    """`steps_per_run` 은 Hermes 의 반복 상한(`--max-turns`)이고 에이전트 실행에는 거는 장치가 없다 — Del 의 Routine 은 그 칸을 받지 않고 저장본에도 적지
    않는다. 받아 두고 무시하면 1 이나 500 이나 같은 run 이 된다(PR #311 Codex 2차 리뷰 P2). 그 칸이 든 옛 저장본을 고치는 초안도 그 칸 없이 연다."""
    saved_def = created()
    assert saved_def['limits'] == DEL_LIMITS
    old = {**saved_def, 'limits': {**saved_def['limits'], 'steps_per_run': 7}}
    reopened = authoring.editable(old)
    assert reopened['limits'] == DEL_LIMITS
    assert authoring.validate(reopened, now=NOW)[1] == []


def test_a_routine_from_when_its_time_was_short_gets_the_hour_and_a_chosen_limit_stays(root):
    """보고서는 5분, 팀은 15분이 기본이던 판에는 화면에 이 칸이 없었다 - 그 값은 아무도 고르지 않은 것이라 지금의 기본으로 읽는다. 지금 고른 5분은 5분이다."""
    chosen = created(limits={'runtime_seconds': 300})
    assert store.definition('morning-brief')['limits']['runtime_seconds'] == 300

    def old(seconds=300, **changes):
        row = {**{key: value for key, value in chosen.items() if key != 'limits_schema'}, 'limits': {**chosen['limits'], 'runtime_seconds': seconds}, **changes}
        atomic_io.write_json(store.path('definition', 'morning-brief'), row)
        read = store.definition('morning-brief')
        assert store.list_definitions() == [read]
        return read['limits']['runtime_seconds']

    team = {'runner': 'team', 'owner': {'team_id': 'review'}}
    assert (old(), old(900, **team), old(900, **{**team, 'runner': 'squad'})) == (3600, 3600, 3600)
    assert (old(120), old(900), old(300, **team)) == (120, 900, 300)                    # 그 판의 기본값이 아니다
    assert (old(runner='hermes_import'), old(chat={'permission': 'edits'})) == (300, 300)


def test_the_daily_limit_follows_the_schedule_until_someone_sets_it(root):
    """하루 48번으로 두면 5분마다 도는 Routine 이 새벽 네 시에 멎는다. 그 칸은 화면에 없으니 일정을 따라가고, 누가 정한 몫은 남는다."""
    created()

    def changed(**patch):
        definition, warnings = agent_authoring.update_routine('morning-brief', patch, by='codex', now=NOW)
        return definition['limits']['daily_runs'], warnings

    assert changed(every_minutes=5) == (288, [])
    assert saved()['trigger'] == {'kind': 'schedule', 'timezone': 'Asia/Seoul', 'missed': 'latest', 'every_minutes': 5}
    assert store.state('morning-brief')['next_run'] == '2026-10-30T03:05:00+00:00'
    assert changed(cron='0 9 * * *') == (48, [])
    assert changed(limits={'daily_runs': 10}) == (10, [])
    share, warnings = changed(everyMinutes=5)
    assert share == 10 and 'up to 288 runs a day' in warnings[0]


def test_a_turned_off_agent_is_a_warning_not_an_error(root):
    _, errors, warnings = authoring.validate(proposal(owner={'agent_id': 'sleeper'}), now=NOW)
    assert errors == [] and any('turned off' in w for w in warnings)


def test_empty_fields_and_schedule_spellings_read_as_one_routine(root):
    """모델은 안 쓰는 칸을 null 로 채우고 같은 일정을 다른 글자로 쓴다 — 저장되는 일정은 하나의 꼴이다."""
    doc, errors, _ = authoring.validate(proposal(trigger={'once_at': '2026-11-02T09:00+09:00', 'cron': None, 'timezone': 'Asia/Seoul',
                                                          'missed': None}, notify=None, limits=None, network=None), now=NOW)
    assert errors == []
    assert doc['trigger'] == {'kind': 'schedule', 'timezone': 'Asia/Seoul', 'missed': 'latest', 'once_at': '2026-11-02T09:00:00+09:00'}
    assert (doc['notify'], doc['limits'], doc['network']) == ({'when': 'changed'}, DEL_LIMITS, False)
    spaced, errors, _ = authoring.validate(proposal(trigger={'cron': ' 0  9 * *\t1-5 ', 'timezone': 'Asia/Seoul'}), now=NOW)
    assert errors == [] and spaced['trigger']['cron'] == '0 9 * * 1-5'


def test_proposals_cannot_supply_turn_off_attribution(root):
    doc, errors, _ = authoring.validate(proposal(turned_off={'by': 'other', 'reason': 'Forged'}), now=NOW)
    assert errors == [] and 'turned_off' not in doc


def test_create_saves_the_routine_turned_off_with_its_origin_and_first_run(root):
    definition = created(network=True, notify={'when': 'every_run'}, description=' Read mail.\n Summarize it. ')
    assert saved() == definition
    assert definition['runner'] == 'agent' and definition['enabled'] is False and definition['schema'] == 1
    assert definition['origin'] == {'kind': 'del', 'chat_id': 'chat-1'}
    assert authoring.editable(definition)['description'] == 'Read mail. Summarize it.'
    assert definition['notify'] == {'when': 'every_run', 'channels': ['nabla']} and definition['network'] is True
    assert [row['id'] for row in store.list_definitions()] == ['morning-brief']     # 스케줄러가 읽는 문으로도 보인다
    assert store.state('morning-brief') == {'state': {}, 'next_run': NEXT_WEEKDAY_9, 'successes': 0, 'completion': None}
    assert [(e['event'], e.get('created'), e.get('by')) for e in events()] == [('automation.changed', True, 'del')]


def test_create_never_overwrites_and_does_not_inherit_an_old_history(root):
    atomic_io.write_json(store.path('state', 'morning-brief', 'events.json'),
                         [{'at': '2026-10-01T00:00:00+00:00', 'event': 'automation.fired', 'run_id': 'old-run'}])
    created()
    assert [e['event'] for e in events()] == ['automation.changed']
    archive = store.deleted_events_path('morning-brief')
    assert archive is not None and json.loads(archive.read_text(encoding='utf-8'))[0]['run_id'] == 'old-run'
    before = saved()
    doc, _, _ = authoring.validate(proposal(name='Another brief'), now=NOW)
    with pytest.raises(ValueError, match='already exists'):
        authoring.create(doc, origin={'kind': 'del', 'chat_id': 'chat-2'}, now=NOW)
    assert saved() == before


def test_update_keeps_on_off_and_origin_and_moves_the_next_run_only_for_a_new_schedule(root):
    created()
    turned_on = {**saved(), 'enabled': True}                          # 사람이 Routines 에서 켰다
    atomic_io.write_json(store.path('definition', 'morning-brief'), turned_on)
    pending = '2026-10-30T00:00:00+00:00'                             # PC 가 꺼져 있어 아직 돌지 못한 오늘 09:00
    store.write_state('morning-brief', {**store.state('morning-brief'), 'next_run': pending, 'successes': 3, 'state': {'seen': 1}})

    doc, _, _ = authoring.validate(proposal(task={'template': '받은 메일과 일정을 요약한다.'}), now=NOW)
    first = authoring.update(doc, now=NOW)
    assert saved() == first and first['enabled'] is True and first['origin'] == {'kind': 'del', 'chat_id': 'chat-1'}
    assert first['task'] == {'template': '받은 메일과 일정을 요약한다.'}
    assert store.state('morning-brief')['next_run'] == pending        # 일정이 그대로면 놓친 실행도 그대로 남는다

    doc, _, _ = authoring.validate(proposal(trigger={'cron': '0 18 * * *', 'timezone': 'Asia/Seoul'}), now=NOW)
    authoring.update(doc, now=NOW)
    state = store.state('morning-brief')
    assert state['next_run'] == TODAY_18 and state['successes'] == 3 and state['state'] == {'seen': 1}
    assert [e.get('updated') for e in events()][-2:] == [True, True]


def test_a_save_that_fails_leaves_the_schedule_the_next_run_and_the_history_as_they_were(root, monkeypatch):
    """정의 파일 쓰기가 커밋이다 — 그 쓰기가 실패하면 다음 시각과 이력도 고치기 전 그대로다. 예전에는 새 일정의 다음 시각과 `automation.changed` 를
    먼저 써서, 옛 일정의 Routine 이 새 일정의 시각에 돌고 History 는 없던 변경을 말했다(PR #311 Codex 1차 리뷰 P2). Undo(`restore`)도 같은 길이다."""
    created()
    doc, _, _ = authoring.validate(proposal(trigger={'cron': '0 18 * * *', 'timezone': 'Asia/Seoul'}), now=NOW)
    previous = saved()
    authoring.update(doc, now=NOW)
    real = atomic_io.write_json

    def refuse(path, obj, **options):
        if path == store.path('definition', 'morning-brief'):
            raise OSError('disk full')
        return real(path, obj, **options)

    monkeypatch.setattr(atomic_io, 'write_json', refuse)
    for attempt in (lambda: authoring.update(authoring.validate(proposal(trigger={'cron': '30 7 * * *', 'timezone': 'Asia/Seoul'}),
                                                                now=NOW)[0], now=NOW),
                    lambda: authoring.restore(previous, now=NOW)):
        before = (saved(), store.state('morning-brief'), events())
        with pytest.raises(OSError, match='disk full'):
            attempt()
        assert (saved(), store.state('morning-brief'), events()) == before
    assert store.state('morning-brief')['next_run'] == TODAY_18


def test_a_history_line_that_cannot_be_written_does_not_undo_a_saved_change(root, monkeypatch, caplog):
    """이력은 커밋 뒤에 적는다 — 그 쓰기가 실패해도 저장은 섰고 저장을 실패로 돌리지 않는다(돌리면 Undo 가 쓸 사본의 기록이 빠진다)."""
    created()

    def locked(*_, **__):
        raise OSError('events locked')

    monkeypatch.setattr(store, 'event', locked)
    doc, _, _ = authoring.validate(proposal(trigger={'cron': '0 18 * * *', 'timezone': 'Asia/Seoul'}), now=NOW)
    assert authoring.update(doc, now=NOW)['trigger']['cron'] == '0 18 * * *'
    assert saved()['trigger']['cron'] == '0 18 * * *' and store.state('morning-brief')['next_run'] == TODAY_18
    assert 'its history could not be updated' in caplog.text


def test_update_refuses_imported_and_running_routines(root):
    atomic_io.write_json(store.path('definition', 'legacy-brief'), {
        'schema': 1, 'id': 'legacy-brief', 'kind': 'routine', 'name': 'Imported', 'owner': {'agent_id': 'codex'},
        'trigger': {'kind': 'schedule', 'timezone': 'UTC', 'missed': 'latest', 'cron': '0 6 * * *'},
        'task': {'template': 't'}, 'notify': {'when': 'changed', 'channels': ['nabla']}, 'limits': store.DEFAULT_LIMITS,
        'enabled': False})
    before = saved('legacy-brief')
    doc, _, _ = authoring.validate(proposal(id='legacy-brief'), now=NOW)
    with pytest.raises(ValueError, match='imported from Hermes'):
        authoring.update(doc, now=NOW)
    assert saved('legacy-brief') == before

    created()
    before = saved()
    doc, _, _ = authoring.validate(proposal(name='Renamed'), now=NOW)
    with filelock.exclusive(store.path('state', 'morning-brief', 'run.lock')):          # 실행의 감시자가 쥐고 있다
        with pytest.raises(ValueError, match='Wait for the routine run'):
            authoring.update(doc, now=NOW)
    assert saved() == before


def test_restore_puts_the_copy_back_but_keeps_the_current_on_off(root):
    created()
    previous = saved()
    doc, _, _ = authoring.validate(proposal(trigger={'cron': '0 18 * * *', 'timezone': 'Asia/Seoul'}), now=NOW)
    authoring.update(doc, now=NOW)
    atomic_io.write_json(store.path('definition', 'morning-brief'), {**saved(), 'enabled': True})
    assert store.state('morning-brief')['next_run'] == TODAY_18

    restored = authoring.restore(previous, now=NOW)
    assert saved() == restored == {**previous, 'enabled': True}
    assert store.state('morning-brief')['next_run'] == NEXT_WEEKDAY_9
    assert events()[-1]['restored'] is True


def test_the_editable_part_of_a_saved_routine_is_a_valid_proposal_that_ignores_on_off(root):
    """고치기 초안은 저장본에서 시작한다 — 그 문서가 그대로 다시 검증을 지나고, 사람이 켜고 끈 것은 그 문서를 바꾸지 않는다."""
    definition = created(limits={'max_calls': 3})
    doc = authoring.editable(definition)
    assert authoring.validate(doc, now=NOW) == (doc, [], [])
    assert authoring.editable({**definition, 'enabled': True}) == doc


def test_the_outline_shows_the_schedule_and_the_next_run(root):
    doc, _, _ = authoring.validate(proposal(), now=NOW)
    assert authoring.outline(doc, now=NOW) == {
        'id': 'morning-brief', 'name': 'Morning brief', 'agent_id': 'codex',
        'schedule': {'cron': '0 9 * * 1-5', 'timezone': 'Asia/Seoul'}, 'next_run': NEXT_WEEKDAY_9, 'notify': 'changed',
        'network': False, 'limits': DEL_LIMITS, 'task_chars': len('어제 받은 메일을 요약한다.')}


def _run_interleaved_updates(monkeypatch, ident, first_patch, second_patch, *, now=NOW):
    """두 스레드가 같은 Routine 을 동시에 부분 수정하는 경합을 재현한다.

    잠금 밖에서 읽고 병합하면 두 번째 스레드가 먼저 커밋한 뒤 첫 번째 스레드가 낡은 스냅샷으로 덮어쓰고,
    잠금 안에서 직렬화하면 두 번째 스레드가 첫 번째 커밋 뒤의 최신 정의를 읽어 두 변경을 모두 보존한다.
    """
    real_build = agent_authoring.build_update_proposal
    first_entered = threading.Event()
    second_finished = threading.Event()
    calls = {'count': 0}
    calls_lock = threading.Lock()

    def interleaved_build(current, patch):
        with calls_lock:
            calls['count'] += 1
            idx = calls['count']
        out = real_build(current, patch)
        if idx == 1:
            first_entered.set()
            second_finished.wait(timeout=0.25)
        return out

    monkeypatch.setattr(agent_authoring, 'build_update_proposal', interleaved_build)

    results: dict[str, tuple[dict, list[str]]] = {}
    errors: dict[str, BaseException] = {}

    def run_first():
        try:
            results['first'] = agent_authoring.update_routine(ident, first_patch, by='agent-a', now=now)
        except BaseException as exc:  # noqa: BLE001
            errors['first'] = exc

    def run_second():
        assert first_entered.wait(timeout=2.0), 'first update did not enter build_update_proposal'
        try:
            results['second'] = agent_authoring.update_routine(ident, second_patch, by='agent-b', now=now)
        except BaseException as exc:  # noqa: BLE001
            errors['second'] = exc
        finally:
            second_finished.set()

    t1 = threading.Thread(target=run_first)
    t2 = threading.Thread(target=run_second)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive()
    assert not errors, errors
    return results['first'], results['second']


@pytest.mark.parametrize('first_patch,second_patch', [
    ({'description': 'Include priority flags'}, {'cron': '0 18 * * *'}),
    ({'cron': '0 18 * * *'}, {'description': 'Include priority flags'}),
])
def test_concurrent_partial_updates_preserve_disjoint_fields_and_next_run(root, monkeypatch, first_patch, second_patch):
    created()
    _run_interleaved_updates(monkeypatch, 'morning-brief', first_patch, second_patch, now=NOW)
    final = saved('morning-brief')
    assert final['description'] == 'Include priority flags'
    assert final['trigger']['cron'] == '0 18 * * *'
    assert store.state('morning-brief')['next_run'] == TODAY_18
    assert store.state('morning-brief')['next_run'] == schedule.next_at(final['trigger'], NOW)


def test_concurrent_partial_updates_preserve_trigger_subfields_and_limits(root, monkeypatch):
    created(id='subfields-routine')
    _run_interleaved_updates(
        monkeypatch,
        'subfields-routine',
        {'cron': '30 7 * * *', 'limits': {'daily_runs': 12}},
        {'timezone': 'UTC', 'limits': {'max_calls': 4}},
        now=NOW,
    )
    final = saved('subfields-routine')
    assert final['trigger']['cron'] == '30 7 * * *'
    assert final['trigger']['timezone'] == 'UTC'
    assert final['limits']['daily_runs'] == 12
    assert final['limits']['max_calls'] == 4
    assert store.state('subfields-routine')['next_run'] == schedule.next_at(final['trigger'], NOW)


def test_concurrent_schedule_updates_keep_next_run_matching_saved_trigger(root, monkeypatch):
    created(id='schedule-race')
    once_iso = '2026-11-05T10:00:00+00:00'
    _run_interleaved_updates(
        monkeypatch,
        'schedule-race',
        {'cron': '0 18 * * *'},
        {'onceAt': once_iso},
        now=NOW,
    )
    final = saved('schedule-race')
    assert store.state('schedule-race')['next_run'] == schedule.next_at(final['trigger'], NOW)


def test_update_routine_missing_and_running_preserve_error_codes_and_clean_state(root):
    with pytest.raises(agent_authoring.RoutineAuthoringError) as missing:
        agent_authoring.update_routine('does-not-exist', {'description': 'x'}, by='agent-a', now=NOW)
    assert missing.value.status == 404 and missing.value.code == 'not_found'
    assert not store.path('state', 'does-not-exist', 'run.lock').exists()

    created(id='busy-routine')
    with filelock.exclusive(store.path('state', 'busy-routine', 'run.lock')):
        with pytest.raises(agent_authoring.RoutineAuthoringError) as busy:
            agent_authoring.update_routine('busy-routine', {'description': 'x'}, by='agent-a', now=NOW)
    assert busy.value.status == 409 and busy.value.code == 'conflict'

    with pytest.raises(agent_authoring.RoutineAuthoringError) as bad_trigger:
        agent_authoring.update_routine('busy-routine', {'triggerKind': 'on_event', 'cron': '0 9 * * *'}, by='agent-a', now=NOW)
    assert bad_trigger.value.status == 400 and bad_trigger.value.code == 'invalid_request'


def test_authoring_update_rejects_stale_expected_document_with_conflict(root):
    initial = created(id='optimistic-routine')
    base_expected = authoring.editable(initial)

    # 사람이 enabled 만 켠 것은 수정 가능 문서의 변경으로 치지 않는다
    atomic_io.write_json(store.path('definition', 'optimistic-routine'), {**initial, 'enabled': True})
    doc1, errs, _ = authoring.validate(proposal(id='optimistic-routine', description='First edit'), now=NOW)
    assert errs == []
    after_first = authoring.update(doc1, by='del', now=NOW, expected=base_expected)
    assert after_first['enabled'] is True and after_first['description'] == 'First edit'

    # 이미 다른 편집이 커밋된 뒤 옛 expected 로 덮어쓰려 하면 충돌(RoutineConflictError)로 거절한다
    doc2, errs, _ = authoring.validate(
        proposal(id='optimistic-routine', trigger={'cron': '0 18 * * *', 'timezone': 'Asia/Seoul'}),
        now=NOW,
    )
    assert errs == []
    before_state = store.state('optimistic-routine')
    with pytest.raises(authoring.RoutineConflictError, match='changed since you loaded it'):
        authoring.update(doc2, by='del', now=NOW, expected=base_expected)
    assert saved('optimistic-routine') == after_first
    assert store.state('optimistic-routine') == before_state


# ── Chat 에서 도는 Routine(D823) ─────────────────────────────────────────────
CHAT = {'permission': 'edits', 'conversation': 'new', 'worktree': False}


@pytest.fixture
def chat_root(tmp_path, monkeypatch):
    root = _chat_engine_world.world(tmp_path, monkeypatch)
    for name, ceiling in (('reviewer', 'edits'), ('reader', 'research')):
        _chat_engine_world.custom(name)
        chat_engine.write_setting(name, enabled=True, ceiling=ceiling)
    return root


def project(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    subprocess.run(['git', 'init', '-q', str(folder)], check=True)
    return projects.add_project(str(folder), name=name)['project_id']


def in_chat(chat=None, **changes):
    return created(**{'owner': {'agent_id': 'claude'}, 'chat': chat or {}, **changes})


def test_a_chat_routine_is_saved_whole_in_a_format_older_apps_do_not_run(chat_root, tmp_path):
    routine = in_chat()
    assert (routine['schema'], routine['runner'], routine['enabled'], routine['network']) == (2, 'agent', False, False)
    assert routine['chat'] == CHAT and routine['limits'] == {'daily_runs': 48, 'runtime_seconds': 3600}
    assert authoring.validate(authoring.editable(routine), now=NOW) == (authoring.editable(routine), [], [])
    assert authoring.edit_problem('morning-brief') is None
    assert authoring.edit_problem('morning-brief', author='Del') == 'runs in Chat — change it in Routines'      # Del 은 보고서만 짓는다

    # 특화 에이전트는 제 상한 안의 권한에서 시작하고, 프로젝트가 있으면 worktree 를 쓴다
    site = project(tmp_path, 'site')
    assert in_chat({'worktree': True, 'conversation': 'same'}, id='second', owner={'agent_id': 'reader'}, project_id=site)['chat'] == {
        'permission': 'ask', 'conversation': 'same', 'worktree': True}
    assert in_chat({'model': 'claude-sonnet-5-5', 'permission': 'full'}, id='third')['chat'] == {
        **CHAT, 'permission': 'full', 'model': 'claude-sonnet-5-5'}


@pytest.mark.parametrize('chat,changes,reason', [
    ('yes', {}, 'chat must be an object'),
    ({'sandbox': 'off'}, {}, 'Unknown chat fields: sandbox'),
    ({'permission': 'root'}, {}, 'permission must be plan, ask, edits, auto or full'),
    ({'conversation': 'old'}, {}, 'conversation must be new, same or fresh'),
    ({'worktree': 'yes'}, {}, 'worktree must be true or false'),
    ({'worktree': True}, {}, 'A worktree needs a project'),
    ({'worktree': True}, {'project_id': 'plain'}, 'not a Git repository'),
    ({}, {'project_id': 'nowhere'}, 'is not registered'),
    ({'model': 'gpt-9'}, {}, "model must be one of this agent's models: "),
    ({'effort': 'heroic'}, {}, 'effort'),
    ({'model': ' '}, {}, 'model must be a name'),
    ({}, {'owner': {'agent_id': 'nobody'}}, "Agent 'nobody' is not a registered agent"),
    ({}, {'owner': {'agent_id': 'del'}}, 'design assistant'),
    ({}, {'owner': {'team_id': 'nobody'}}, "Team 'nobody' is not a saved team"),
    ({'permission': 'edits'}, {'owner': {'agent_id': 'reader'}}, "Agent 'reader' may not run with edits access"),
    ({'model': 'claude-opus-5'}, {'owner': {'agent_id': 'reviewer'}}, 'runs only on its own model and effort'),
    ({}, {'limits': {'max_calls': 3}}, 'max_calls does not apply'),
])
def test_a_chat_block_outside_the_contract_is_refused(chat_root, tmp_path, chat, changes, reason):
    if changes.get('project_id') == 'plain':
        changes = {'project_id': project(tmp_path, 'plain')}
        (tmp_path / 'plain' / '.git').rename(tmp_path / 'plain' / 'gone')         # 등록한 뒤에 저장소가 아니게 됐다
    _, errors, _ = authoring.validate(proposal(**{'owner': {'agent_id': 'claude'}, 'chat': chat, **changes}), now=NOW)
    assert any(reason in error for error in errors), errors
    assert not any('list_agents' in error for error in errors)                  # 도구의 이름은 화면의 문장에 나오지 않는다


def crew(permission='edits', lead='claude'):
    """리더가 Claude Code 인 저장된 팀 하나 - 상한은 팀의 것이다."""
    atomic_io.write_json(storage.structures_dir() / 'crew.json', {
        'meta': {'id': 'crew', 'name': 'Care team', 'status': 'testing'}, 'policy': {'permission': permission},
        'graph': {'nodes': [{'id': ident, 'kind': 'agent', 'agent_ref': agent, 'role_prompt': 'Work.', 'transport': 'headless'}
                            for ident, agent in (('lead', lead), ('fixer', 'claude-work'))],
                  'edges': [{'from': 'lead', 'to': 'fixer', 'transfer': {'mode': 'relay'}}], 'final_output': 'fixer'}})
    return {'team_id': 'crew'}


def test_review_highlights_team_permissions_and_call_limits(chat_root, tmp_path):
    team = created(owner=crew(), project_id=project(tmp_path, 'repo'))
    assert team['limits'] == {'daily_runs': 24, 'max_calls': 12, 'runtime_seconds': 3600}
    maintain = {**team, 'mode': 'maintain'}
    build = {**team, 'mode': 'build'}
    for before, after in ((team, maintain), (team, build), (maintain, build)):
        assert setup_proposal._raises(before, after) == ['permission']
        assert setup_proposal._raises(after, before) == []
    assert setup_proposal._raises(team, {**team, 'limits': {**team['limits'], 'max_calls': 13}}) == ['max_calls']
    assert setup_proposal._raises(None, team) == ['project']
    assert setup_proposal._raises(None, build) == ['permission', 'project']


@pytest.mark.parametrize('mode', ['maintain', 'build'])
def test_review_highlights_leaving_a_team_worktree_for_chat(chat_root, tmp_path, mode):
    owner = crew()
    path = storage.structures_dir() / 'crew.json'
    structure = store.read(path)
    for node in structure['graph']['nodes']:
        node['harness_mode'] = 'isolated'
    atomic_io.write_json(path, structure)
    team = created(owner=owner, mode=mode, project_id=project(tmp_path, 'repo'))
    for isolated in (True, False):
        doc, errors, _ = authoring.validate(agent_authoring.build_update_proposal(
            team, {'agentId': 'claude', 'runsIn': 'chat', 'worktree': isolated}), now=NOW)
        assert errors == []
        assert ('worktree' in setup_proposal._raises(team, doc)) is not isolated


def test_review_highlights_project_folder_and_changed_project_or_owner(chat_root, tmp_path):
    repo = project(tmp_path, 'repo')
    routine = in_chat({'worktree': True}, project_id=repo)
    folder = {**routine, 'chat': {**routine['chat'], 'worktree': False}}
    elsewhere = {**folder, 'project_id': project(tmp_path, 'other'), 'owner': {'agent_id': 'codex'}}
    empty = {key: value for key, value in folder.items() if key != 'project_id'}
    assert setup_proposal._raises(routine, folder) == ['worktree']
    assert setup_proposal._raises(folder, routine) == []
    assert setup_proposal._raises(routine, empty) == []
    report = created(id='report', owner=routine['owner'], project_id=repo)
    assert setup_proposal._raises(routine, report) == ['worktree']
    assert setup_proposal._raises(empty, folder) == ['project']
    assert set(setup_proposal._raises(folder, elsewhere)) == {'project', 'owner'}
    assert setup_proposal._raises(folder, {**folder, 'owner': crew()}) == ['owner']


def test_a_team_in_chat_is_saved_like_an_agent(chat_root):
    crew()
    routine, warnings = agent_authoring.create_routine({
        'id': 'morning-brief', 'name': 'Morning brief', 'task': 'Fix one small thing.', 'cron': '0 9 * * *', 'teamId': 'crew', 'runsIn': 'chat'},
        origin={'kind': 'agent'}, by='codex', now=NOW)
    assert (routine['schema'], routine['runner'], routine['owner'], routine['chat'], warnings) == (2, 'team', {'team_id': 'crew'}, CHAT, [])
    assert not {'mode', 'events', 'guards'} & set(routine) and routine['limits'] == {'daily_runs': 24, 'runtime_seconds': 3600}
    assert authoring.validate(authoring.editable(routine), now=NOW) == (authoring.editable(routine), [], [])
    shown = agent_authoring.format_detail(routine, redact=lambda text, _: text or '', camel=False)
    assert (shown['runs_in'], shown['owner'], shown['mode']) == ('chat', 'team:crew', None)
    [row] = chat_engine.routines_list({})['routines']
    assert (row['runsIn'], row['teamId'], row['mode']) == ('chat', 'crew', None)


@pytest.mark.parametrize('chat,changes,reason', [
    ({}, {'mode': 'maintain'}, 'Only team routines outside Chat support maintain or build modes'),
    ({}, {'events': {'include': ['ci_failed']}}, 'Only team routines outside Chat support event triggers'),
    ({}, {'guards': {'allowed_paths': ['docs/**']}}, 'Only team routines outside Chat support 24/7 guardrails'),
    ({}, {'trigger': {'kind': 'on_event', 'timezone': 'UTC'}}, 'the trigger kind must be "schedule"'),
    ({'model': 'claude-sonnet-5-5'}, {}, "Team 'crew' runs only on the model and effort of its lead"),
    ({'permission': 'full'}, {}, "Team 'crew' may not run with full access"),
])
def test_what_only_the_team_runner_does_is_refused_in_chat(chat_root, chat, changes, reason):
    _, errors, _ = authoring.validate(proposal(owner=crew(), chat=chat, **changes), now=NOW)
    assert any(reason in error for error in errors), errors


def test_an_agent_moves_a_team_routine_into_chat(chat_root, tmp_path):
    """팀 실행기의 칸(고치는 방식, 이벤트, 가드레일)은 함께 떠나고, 켠 사람이 다시 켠다."""
    created(owner=crew(), project_id=project(tmp_path, 'site'), guards={'allowed_paths': ['docs/**']})
    assert store.definition('morning-brief')['mode'] == 'research'
    authoring.turn('morning-brief', True, now=NOW)
    moved, warnings = agent_authoring.update_routine('morning-brief', {'runs_in': 'chat', 'permission': 'ask'}, by='codex', now=NOW)
    assert (moved['owner'], moved['chat'], moved['enabled'], warnings) == ({'team_id': 'crew'}, {**CHAT, 'permission': 'ask'}, False, [agent_authoring.TURNED_OFF])
    assert not {'mode', 'events', 'guards'} & set(moved)


@pytest.mark.parametrize('owner,who', [
    (lambda: crew('research'), "Team 'crew' only reads files, also when a run may ask first"),
    (lambda: {'agent_id': 'reader'}, "Agent 'reader' only reads files, also when a run may ask first"),
    (lambda: crew(lead='reader'), "The lead of team 'crew' only reads files, also when a run may ask first. Only Claude Code · Work can change them"),
])
def test_an_owner_that_only_reads_is_a_warning(chat_root, owner, who):
    """「찾아서 고쳐 줘」를 읽기만 하는 팀에 맡긴 회차는 16분을 다 돌고 나서야 고칠 수 없다고 했다. 저장하는 에이전트가 먼저 알고 사람에게 말한다(2026-12-26)."""
    said = lambda permission: authoring.validate(proposal(owner=owner(), chat={'permission': permission}), now=NOW)[1:]
    errors, [warning] = said('ask')
    assert errors == [] and warning.startswith(who) and warning.endswith('name another owner')
    assert said('plan') == ([], [])


def test_an_agent_that_cannot_run_in_chat_right_now_is_a_warning(chat_root):
    chat_engine.write_setting('reviewer', enabled=False, ceiling='edits')
    _, errors, warnings = authoring.validate(proposal(owner={'agent_id': 'reviewer'}, chat={}, network=True), now=NOW)
    assert errors == [] and any('skips its runs until it can' in warning for warning in warnings)
    assert any('network applies only to a routine that saves a report' in warning for warning in warnings)


@pytest.mark.parametrize('patch', [
    {'task': 'Delete the old branches.'}, {'agent_id': 'claude-work'}, {'project_id': 'site'}, {'permission': 'ask'}, {'conversation': 'same'},
    {'project_id': 'site', 'worktree': True}, {'model': 'claude-sonnet-5-5'}, {'runs_in': 'report'},
])
def test_an_agent_that_changes_what_a_chat_routine_does_turns_it_off(chat_root, tmp_path, patch):
    """켠 사람이 허락한 것은 그때의 과제, 에이전트, 폴더, 권한이다."""
    site = project(tmp_path, 'site')
    in_chat()
    authoring.turn('morning-brief', True, now=NOW)
    for harmless in ({'name': 'Early brief'}, {'description': 'Short'}, {'cron': '0 7 * * *'}, {'notify': 'every_run'},
                     {'limits': {'daily_runs': 3}}, {'permission': 'edits', 'task': '어제 받은 메일을 요약한다.'}):
        definition, warnings = agent_authoring.update_routine('morning-brief', harmless, by='codex', now=NOW)
        assert definition['enabled'] is True and warnings == [], harmless

    patch = {**patch, **({'project_id': site} if 'project_id' in patch else {})}
    definition, warnings = agent_authoring.update_routine('morning-brief', patch, by='codex', now=NOW)
    assert definition['enabled'] is False and warnings == [agent_authoring.TURNED_OFF]
    assert [row for row in events() if 'enabled' in row][-1]['enabled'] is False and events()[-1]['by'] == 'codex'
    assert definition['turned_off'] == {'by': 'codex', 'at': NOW.isoformat(), 'reason': None}
    assert 'reason' not in events()[-1]
    again, warnings = agent_authoring.update_routine('morning-brief', {'name': 'Brief'}, by='codex', now=NOW)
    assert again['turned_off'] == definition['turned_off']
    assert again['enabled'] is False and warnings == []                          # 이미 꺼진 것을 또 말하지 않는다


def test_turning_on_takes_only_what_the_person_was_looking_at(chat_root):
    """사람이 읽는 사이에 에이전트가 하는 일을 바꾸면, 누른 켜기가 본 적 없는 일의 허락이 된다."""
    in_chat()
    looked_at = lambda: authoring.consent_mark(store.definition('morning-brief'))
    seen = looked_at()
    for harmless in ({'name': 'Early brief'}, {'cron': '0 7 * * *'}, {'notify': 'every_run'}, {'limits': {'daily_runs': 3}}):
        agent_authoring.update_routine('morning-brief', harmless, by='codex', now=NOW)
        assert looked_at() == seen, harmless                                      # 켠 것을 풀지 않는 고침이면 다시 읽으라고 하지 않는다
    for change in ({'task': 'Delete the old branches.'}, {'permission': 'ask'}, {'agent_id': 'claude-work'}, {'trigger_kind': 'webhook'}):
        seen = looked_at()
        agent_authoring.update_routine('morning-brief', change, by='codex', now=NOW)
        with pytest.raises(ValueError, match='just changed, so read it again first'):
            authoring.turn('morning-brief', True, now=NOW, seen=seen)
        assert store.definition('morning-brief')['enabled'] is False, change
    assert authoring.turn('morning-brief', True, now=NOW, seen=looked_at())['enabled'] is True
    assert authoring.turn('morning-brief', False, now=NOW, seen=seen)['enabled'] is False    # 끄기는 언제나 된다


@pytest.mark.parametrize('place', ['chat', 'report'])
def test_an_agent_that_raises_the_time_limit_turns_it_off_and_lowering_keeps_it_on(chat_root, place):
    """켠 사람이 본 것은 한 시간짜리다. 사람 없이 도는 시간이 길어지면 다시 묻는다. 웹 없는 보고서도 같다."""
    in_chat() if place == 'chat' else created()
    authoring.turn('morning-brief', True, now=NOW)
    for kept in ({'limits': {'runtimeSeconds': 3600}}, {'limits': {'runtimeSeconds': 1800}}, {'limits': {'daily_runs': 3}}, {'name': 'Early brief'}):
        definition, warnings = agent_authoring.update_routine('morning-brief', kept, by='codex', now=NOW)
        assert definition['enabled'] is True and warnings == [], kept
    assert definition['limits']['runtime_seconds'] == 1800                        # 줄인 것은 남고, 다시 늘리면 줄인 것과 견준다
    definition, warnings = agent_authoring.update_routine('morning-brief', {'limits': {'runtimeSeconds': 1801}}, by='codex', now=NOW)
    assert definition['enabled'] is False and warnings == [agent_authoring.TURNED_OFF]
    assert [row for row in events() if 'enabled' in row][-1]['enabled'] is False and events()[-1]['by'] == 'codex'


def test_a_person_who_raises_the_time_limit_keeps_the_routine_on(chat_root):
    in_chat()
    authoring.turn('morning-brief', True, now=NOW)
    mine, _, _ = authoring.update_with('morning-brief', lambda now, _: ({**authoring.editable(now), 'limits': {'runtime_seconds': 86400}}, None), now=NOW)
    assert (mine['enabled'], mine['limits']['runtime_seconds']) == (True, 86400)


@pytest.mark.parametrize('seconds', [86400, 60])
def test_turning_on_takes_the_time_limit_the_person_was_looking_at(chat_root, seconds):
    in_chat()
    seen = authoring.consent_mark(store.definition('morning-brief'))
    agent_authoring.update_routine('morning-brief', {'limits': {'runtimeSeconds': seconds}}, by='codex', now=NOW)
    with pytest.raises(ValueError, match='just changed, so read it again first'):
        authoring.turn('morning-brief', True, now=NOW, seen=seen)
    assert store.definition('morning-brief')['enabled'] is False
    assert authoring.turn('morning-brief', True, now=NOW, seen=authoring.consent_mark(store.definition('morning-brief')))['enabled'] is True


def test_a_routine_whose_limits_cannot_be_read_still_has_a_mark(chat_root):
    """손으로 망가뜨린 정의 하나 때문에 목록이 통째로 서지 않으면 안 된다."""
    in_chat()
    row = store.definition('morning-brief')
    marks = {authoring.consent_mark({**row, 'limits': limits}) for limits in ({'runtime_seconds': 'long'}, {'nope': 1}, 'x')}
    assert len(marks) == 1 and authoring.consent_mark(row) not in marks
    assert authoring.outgrows_consent({**row, 'limits': 'x'}, row)


def test_a_person_changes_a_chat_routine_and_an_agent_changes_a_report_without_turning_them_off(chat_root):
    in_chat()
    authoring.turn('morning-brief', True, now=NOW)
    mine, _, _ = authoring.update_with('morning-brief', lambda now, _: ({**authoring.editable(now), 'task': {'template': 'Mine'}}, None), now=NOW)
    assert mine['enabled'] is True
    created(id='report')
    authoring.turn('report', True, now=NOW)
    definition, warnings = agent_authoring.update_routine('report', {'task': 'Summarize the news.'}, by='codex', now=NOW)
    assert definition['enabled'] is True and warnings == []
    moved, warnings = agent_authoring.update_routine('report', {'runs_in': 'chat'}, by='codex', now=NOW)
    assert moved['enabled'] is False and moved['chat'] == CHAT and warnings == [agent_authoring.TURNED_OFF]


@pytest.mark.parametrize('patch', [{'task': 'Read the notes folder.'}, {'agent_id': 'claude'}, {'project_id': 'site'}, {'network': False}, {'runs_in': 'chat'}])
def test_an_agent_that_changes_what_a_report_with_the_web_does_turns_it_off(chat_root, tmp_path, patch):
    """웹이 열린 보고서는 읽은 것을 밖으로 내보낼 수 있다. 사람이 켠 것은 그때의 과제와 에이전트다."""
    site = project(tmp_path, 'site')
    created(network=True)
    authoring.turn('morning-brief', True, now=NOW)
    for harmless in ({'name': 'Early brief'}, {'description': 'Short'}, {'cron': '0 7 * * *'}, {'notify': 'every_run'},
                     {'limits': {'daily_runs': 3}}, {'network': True, 'task': '어제 받은 메일을 요약한다.', 'agent_id': 'codex'}):
        definition, warnings = agent_authoring.update_routine('morning-brief', harmless, by='codex', now=NOW)
        assert definition['enabled'] is True and warnings == [], harmless

    patch = {**patch, **({'project_id': site} if 'project_id' in patch else {})}
    definition, warnings = agent_authoring.update_routine('morning-brief', patch, by='codex', now=NOW)
    assert definition['enabled'] is False and agent_authoring.TURNED_OFF in warnings
    assert [row for row in events() if 'enabled' in row][-1]['enabled'] is False and events()[-1]['by'] == 'codex'


def test_an_agent_that_opens_the_web_for_a_report_turns_it_off(chat_root):
    created()
    authoring.turn('morning-brief', True, now=NOW)
    definition, warnings = agent_authoring.update_routine('morning-brief', {'network': True}, by='codex', now=NOW)
    assert (definition['enabled'], definition['network'], warnings) == (False, True, [agent_authoring.TURNED_OFF])
    # 사람이 제 화면에서 고치는 것은 그대로 켜 둔다
    authoring.turn('morning-brief', True, now=NOW)
    mine, _, _ = authoring.update_with('morning-brief', lambda now, _: ({**authoring.editable(now), 'task': {'template': 'Mine'}}, None), now=NOW)
    assert (mine['enabled'], mine['network']) == (True, True)


def test_only_a_person_gives_a_routine_more_than_edits(chat_root):
    for permission in ('auto', 'full'):
        with pytest.raises(agent_authoring.RoutineAuthoringError, match='The user gives auto or full access') as refused:
            agent_authoring.create_routine({'name': 'All', 'task': 'Do it', 'cron': '0 9 * * *', 'runs_in': 'chat', 'permission': permission},
                                           origin={'kind': 'agent'}, by='codex', now=NOW)
        assert refused.value.status == 422
    in_chat({'permission': 'full'})
    authoring.turn('morning-brief', True, now=NOW)
    # 사람이 준 것은 에이전트가 다른 칸을 고쳐도 남고, 하는 일이 바뀌면 다시 사람의 켬을 기다린다
    kept, warnings = agent_authoring.update_routine('morning-brief', {'permission': 'full', 'task': 'New work'}, by='codex', now=NOW)
    assert kept['chat']['permission'] == 'full' and kept['enabled'] is False and warnings == [agent_authoring.TURNED_OFF]
    lower, _ = agent_authoring.update_routine('morning-brief', {'permission': 'ask'}, by='codex', now=NOW)
    assert lower['chat']['permission'] == 'ask'
    with pytest.raises(agent_authoring.RoutineAuthoringError):
        agent_authoring.update_routine('morning-brief', {'permission': 'full'}, by='codex', now=NOW)


def test_chat_settings_need_the_place_and_an_empty_one_goes_back_to_the_default(chat_root):
    with pytest.raises(agent_authoring.RoutineAuthoringError, match='Send runs_in: chat with them'):
        agent_authoring.create_routine({'name': 'Tidy', 'task': 'Do it', 'cron': '0 9 * * *', 'permission': 'ask'},
                                       origin={'kind': 'agent'}, by='codex', now=NOW)
    in_chat({'model': 'claude-sonnet-5-5', 'permission': 'plan'})
    cleared, _ = agent_authoring.update_routine('morning-brief', {'model': '', 'permission': None}, by='codex', now=NOW)
    assert cleared['chat'] == CHAT
    agent_authoring.update_routine('morning-brief', {'model': 'claude-sonnet-5-5', 'conversation': 'same'}, by='codex', now=NOW)
    moved, _ = agent_authoring.update_routine('morning-brief', {'agent_id': 'reviewer'}, by='codex', now=NOW)
    assert moved['chat'] == {**CHAT, 'conversation': 'same'}                     # 앞 에이전트의 모델은 따라가지 않는다


def test_moving_a_routine_between_a_report_and_a_chat_refits_only_the_limits_nobody_set(chat_root):
    created()

    def limits(**patch):
        return agent_authoring.update_routine('morning-brief', patch, by='codex', now=NOW)[0]['limits']

    assert limits(runs_in='chat', agent_id='claude') == {'daily_runs': 48, 'runtime_seconds': 3600}
    assert limits(runs_in='report') == DEL_LIMITS
    assert limits(limits={'runtime_seconds': 900, 'daily_runs': 5}) == {**DEL_LIMITS, 'runtime_seconds': 900, 'daily_runs': 5}
    assert limits(runs_in='chat') == {'daily_runs': 5, 'runtime_seconds': 900}
    assert limits(runs_in='report', limits={'max_calls': 4}) == {'daily_runs': 5, 'runtime_seconds': 900, 'max_calls': 4}


def test_a_routine_picks_an_agent_that_can_run_where_it_runs(chat_root):
    assert agent_authoring.resolve_default_owner('reviewer', chat=True) == {'agent_id': 'reviewer'}
    chat_engine.write_setting('reviewer', enabled=False, ceiling='edits')
    roster.save_agent({**roster.get_agent('claude'), 'enabled': False})
    ranked = agent_authoring.eligible_agents(chat=True)
    assert ranked[0] == 'codex' and {'claude', 'reviewer'} <= set(ranked[ranked.index('reader'):])     # 지금 못 도는 편은 뒤다


# ── 바깥의 요청으로 도는 Routine(D824) ────────────────────────────────────────
HOOK = {'kind': 'webhook', 'timezone': 'Asia/Seoul'}
OPENED = {'path': 'body.action', 'op': 'equals', 'value': 'opened'}


@pytest.mark.parametrize('trigger,reason', [
    ({'cron': '0 9 * * *'}, 'cannot include cron'),
    ({'missed': 'skip'}, 'cannot include missed'),
    ({'hook': 'mine'}, 'cannot include hook'),
    ({'timezone': 'Mars/Olympus'}, 'IANA timezone'),
    ({'filters': 'body.action'}, 'filters must be a list of at most 16'),
    ({'filters': [OPENED] * 17}, 'filters must be a list of at most 16'),
    ({'filters': [OPENED, {'path': 'cookies.a', 'op': 'exists'}]}, 'Filter 2 needs a path under body, headers or query'),
    ({'filters': [{**OPENED, 'op': 'like'}]}, 'Filter 1 op must be one of equals, not_equals, in, starts_with, exists'),
    ({'filters': [{'path': 'body.action', 'op': 'equals'}]}, 'Filter 1 value must be text'),
    ({'filters': [{**OPENED, 'op': 'in'}]}, 'Filter 1 values must be a list'),
    ({'filters': [{**OPENED, 'not': True}]}, 'Filter 1 must have a path, an op and a value'),
    ({'dedupe_key': 'always the same'}, 'dedupe_key needs a value of the request'),
    ({'combine': {'key': '{{body.id}}', 'seconds': 5}}, 'combine.seconds must be a whole number from 10 to 3,600'),
    ({'combine': {'seconds': 60}}, 'combine.key must be text'),
    ({'signature': {'header': 'not a header'}}, 'signature.header must be the name of a request header'),
    ({'signature': {'header': 'x-signature', 'encoding': 'md5'}}, 'signature.encoding must be hex or base64'),
    ({'signature': {'header': 'x-signature', 'secret': 'hush'}}, 'signature must have a header, an encoding and a prefix'),
])
def test_a_webhook_outside_the_contract_is_refused(root, trigger, reason):
    _, errors, _ = authoring.validate(proposal(trigger={**HOOK, **trigger}), now=NOW)
    assert any(reason in error for error in errors), errors


def test_the_address_of_a_webhook_belongs_to_the_server(root):
    whole = {**HOOK, 'signature': {'header': 'x-hub-signature-256', 'encoding': 'hex', 'prefix': 'sha256='}, 'filters': [OPENED],
             'dedupe_key': '{{headers.x-github-delivery}}', 'combine': {'key': '{{body.number}}', 'seconds': 120}}
    routine = created(trigger={**whole, 'signature': {'header': ' X-Hub-Signature-256 ', 'prefix': 'sha256='}, 'combine': {'key': '{{body.number}}'}})
    hook = routine['trigger']['hook']
    assert (routine['schema'], routine['trigger']) == (2, {**whole, 'hook': hook}) and store.state('morning-brief')['next_run'] is None
    editable = authoring.editable(routine)
    assert editable['trigger'] == whole and authoring.validate(editable, now=NOW) == (editable, [], [])
    assert created(id='second', trigger=HOOK)['trigger']['hook'] != hook

    before, after = authoring.renew_address('morning-brief', now=NOW)
    assert before['hook'] == hook != after['hook'] and saved()['trigger'] == after == {**whole, 'hook': after['hook']}
    assert events()[-1]['address'] is True
    created(id='daily')
    with pytest.raises(ValueError, match='does not run on a webhook'):
        authoring.renew_address('daily', now=NOW)

    # Del 은 일정으로 도는 보고서만 짓는다
    assert authoring.edit_problem('morning-brief') is None
    assert authoring.edit_problem('morning-brief', author='Del') == 'runs on a webhook — change it in Routines'
    assert any('trigger kind must be "schedule"' in error for error in authoring.validate(proposal(trigger=HOOK), author='Del', now=NOW)[1])


@pytest.mark.parametrize('patch,terms', [
    ({'webhook': {'filters': [OPENED]}}, {'filters': [OPENED], 'dedupe_key': '{{headers.x-id}}'}),
    ({'webhook': {'dedupeKey': None}}, {}),
    ({'every_minutes': 30}, None),
])
def test_an_agent_that_changes_which_requests_run_a_routine_turns_it_off(root, patch, terms):
    """켠 사람이 허락한 것은 그 주소로 그런 요청이 올 때 도는 것이다. 읽기 전용 보고서도 같다."""
    routine, _ = agent_authoring.create_routine(
        {'id': 'triage', 'name': 'Triage', 'task': 'Triage {{body.title}}', 'webhook': {'dedupe_key': '{{headers.x-id}}'}, 'timezone': 'UTC'},
        origin={'kind': 'agent'}, by='codex', now=NOW)
    assert (routine['enabled'], routine['trigger']['kind'], routine['trigger']['dedupe_key']) == (False, 'webhook', '{{headers.x-id}}')
    authoring.turn('triage', True, now=NOW)
    for harmless in ({'name': 'Triage bugs'}, {'task': 'Triage it'}, {'timezone': 'Asia/Seoul'}, {'limits': {'daily_runs': 3}}, {'trigger_kind': 'webhook'},
                     {'webhook': {'dedupe_key': '{{headers.x-id}}'}}):
        definition, warnings = agent_authoring.update_routine('triage', harmless, by='codex', now=NOW)
        assert definition['enabled'] is True and warnings == [], harmless
    changed, warnings = agent_authoring.update_routine('triage', patch, by='codex', now=NOW)
    assert changed['enabled'] is False and agent_authoring.TURNED_OFF in warnings
    if terms is None:
        assert changed['trigger'] == {'kind': 'schedule', 'timezone': 'Asia/Seoul', 'missed': 'latest', 'every_minutes': 30}
        authoring.turn('triage', True, now=NOW)
        back, warnings = agent_authoring.update_routine('triage', {'trigger_kind': 'webhook'}, by='codex', now=NOW)
        assert back['trigger'] == {**HOOK, 'hook': back['trigger']['hook']} and back['enabled'] is False and warnings == [agent_authoring.TURNED_OFF]
    else:
        assert changed['trigger'] == {**HOOK, **terms, 'hook': routine['trigger']['hook']}


def test_an_agent_sees_the_terms_but_no_credential_and_leaves_the_signature_to_the_person(root):
    token = {'path': 'headers.x-gitlab-token', 'op': 'equals', 'value': 'hush'}
    routine = created(trigger={**HOOK, 'filters': [OPENED, token], 'signature': {'header': 'x-signature'}})
    shown = agent_authoring.format_detail(routine, redact=lambda text, limit: str(text or '')[:limit])
    assert shown['schedule'] == 'webhook' and shown['trigger']['webhook'] == {
        'filters': [OPENED, {**token, 'value': '[removed]'}], 'dedupeKey': None, 'combine': None, 'signed': True}
    assert 'hush' not in json.dumps(shown) and routine['trigger']['hook'] not in json.dumps(shown)
    for patch in ({'webhook': {'signature': None}}, {'webhook': 'all'}):
        with pytest.raises(agent_authoring.RoutineAuthoringError, match='The user sets the signature in Nabla Routines'):
            agent_authoring.update_routine('morning-brief', patch, by='codex', now=NOW)
    with pytest.raises(agent_authoring.RoutineAuthoringError, match='A webhook trigger cannot include cron'):
        agent_authoring.update_routine('morning-brief', {'trigger_kind': 'webhook', 'cron': '0 9 * * *'}, by='codex', now=NOW)
