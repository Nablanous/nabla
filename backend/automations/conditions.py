"""루틴 한 회차의 Decision 조건. 실행 잠금 아래에서만 판정과 첫 답을 적는다."""
from __future__ import annotations

import re
import uuid

from backend import decision_tools, repository_edit, skill_store, studio_tools
from backend.automations import schedule, store, webhook


def _tool(condition):
    try:
        tool = studio_tools.read(condition['tool'])
        if tool['operation'] == 'decision' and tool['version'] == condition['version']:
            return tool
    except (KeyError, skill_store.SkillError):
        pass
    raise ValueError('Choose a saved Decision tool at its current version')


def validate(condition, row):
    if row.get('events') or row.get('trigger', {}).get('kind') not in ('webhook', 'schedule'):
        raise ValueError('A condition needs a scheduled or webhook routine')
    if (not isinstance(condition, dict) or set(condition) - {'tool', 'version', 'path', 'text', 'equals'}
            or not isinstance(condition.get('tool'), str) or not isinstance(condition.get('version'), str)
            or ('path' in condition) == ('text' in condition)):
        raise ValueError('Give condition a tool, version and either path or text')
    if 'path' in condition:
        path = condition['path']
        if (not webhook.is_hook(row['trigger']) or not isinstance(path, str) or len(path) > webhook.TEXT_MAX
                or not re.fullmatch(r'body(?:\.[^{}.\x00-\x1f]+)*', path)):
            raise ValueError('Choose a webhook body field such as body.title')
    else:
        text = condition['text']
        if not isinstance(text, str) or len(text) > 65536 or decision_tools._unsafe(text):
            raise ValueError('Give the condition text without credentials')
    spec = _tool(condition)['decision']
    if spec['type'] == 'choice':
        if condition.get('equals') not in spec['options']:
            raise ValueError('Set equals to the option that starts the routine')
    elif spec['type'] != 'predicate' or 'equals' in condition:
        raise ValueError('Use a yes/no tool without equals or a choice tool with equals')
    return condition


def display(condition):
    # 이름과 회사는 서버가 고정한 판에서만 읽는다. 요청자가 보낸 표시 문구는 받지 않는다.
    try:
        card = _tool(condition)
    except ValueError:
        return None
    return {'name': card['name'], 'destination': card['destination']}


def evaluate(row, request, state, source, at):
    """보내기 전 회차를 차지한다. 전송 중 끊겼으면 재청구 없이 실패한다."""
    from backend.automations import authoring

    ident = row['id']
    last = state.get('decision') or {}
    same = last.get('source') == source
    mark = row['decision_consent']
    result = dict(last) if same else {'id': uuid.uuid4().hex, 'source': source, 'consent': mark, 'at': at.isoformat()}
    # 이전 회차의 전송 여부를 모르면 중복 표지를 보존한다.
    unsent = not same
    try:
        condition = row['condition']
        current = store.definition(ident)
        if (mark != result['consent'] or current.get('decision_consent') != mark
                or current.get('condition_epoch') != row.get('condition_epoch')
                or not current.get('enabled') or authoring.consent_mark(current) != mark):
            raise decision_tools.Failure('denied', 'The routine cannot use this tool.')
        _tool(condition)
        if same:
            if last['status'] == 'evaluating':
                raise decision_tools.Failure('decision_interrupted', 'Decision was interrupted.')
            return last
        text = condition.get('text') if 'text' in condition else webhook.body_value(request, condition['path'])
        if not isinstance(text, str):
            raise decision_tools.Failure('invalid_input', 'Expected text in the selected field.')
        store.write_state(ident, {**state, 'decision': {**result, 'status': 'evaluating'}})
        call = studio_tools.ToolCall(arguments={'input': text}, baseVersion=condition['version'])
        unsent = False
        answer = studio_tools.call(condition['tool'], call, allow_decision=True)['output']
        if answer['status'] == 'unsure':
            status = 'waiting'
        else:
            status = 'yes' if answer['value'] == condition.get('equals', True) else 'no'
        result.update(status=status, confidence=answer['confidence'])
    except decision_tools.Failure as exc:
        reason = exc.detail['code']
        result.update(status='failed', reason=reason)
        # 장부 오류는 정산 중에도 생긴다. 전송 전에만 생기는 거절만 다시 받을 수 있다.
        unsent = not same and reason in {
            'decision_limit_required', 'decision_daily_limit_reached', 'daily_cap_reached', 'cost_bound_unavailable',
            'key_required', 'invalid_input', 'denied',
        }
    except repository_edit.DocumentConflict:
        result.update(status='failed', reason='decision_unavailable')
        unsent = not same
    except (KeyError, ValueError, OSError, TimeoutError):
        result.update(status='failed', reason='decision_unavailable')
    if unsent:
        result['unsent'] = True
    store.write_state(ident, {**state, 'decision': result})
    store.event(ident, at.isoformat(), 'automation.decision', decision=result)
    return result


def _current(row, state, ask_id, now):
    from backend.automations import authoring

    ask = state.get('decision') or {}
    if (not row.get('enabled') or not row.get('condition') or ask.get('status') != 'waiting'
            or ask.get('id') != ask_id or row.get('decision_consent') != ask['consent']
            or authoring.consent_mark(row) != ask['consent']):
        raise ValueError('This decision is no longer waiting')
    if webhook.is_hook(row['trigger']):
        delivery = next((item for item in webhook.requests(row['id']) if item['id'] == ask['source']), None)
        if (not delivery or delivery['outcome'] != 'waiting' or not delivery['kept']
                or now - schedule.instant(delivery['at']) > webhook.WAIT_LIMIT):
            raise ValueError('This request is no longer waiting')
    elif ask['source'] != state.get('next_run'):
        raise ValueError('This schedule changed')
    return _tool(row['condition'])


def inbox(wanted, now):
    """목록에는 글을 싣지 않는다. 고른 물음에만 보낸 칸을 다시 읽고, 원문이나 답을 따로 저장하지 않는다."""
    from backend.automations import authoring

    questions = []
    for row in store.list_definitions():
        if not row.get('condition') or not row.get('enabled'):
            continue
        ident = row['id']
        state = store.state(ident)
        ask = state.get('decision') or {}
        if ask.get('status') != 'waiting' or wanted not in ('pending', ask['id']):
            continue
        if wanted == 'pending':
            try:
                tool = _current(row, state, ask['id'], now)
            except ValueError:
                continue
            questions.append({'id': ask['id'], 'routine': ident, 'name': row['name'], 'owner': row['owner'],
                              'tool': tool['name'], 'equals': row['condition'].get('equals')})
            continue
        with store.definitions_lock(), authoring._idle(ident):
            row, state = store.definition(ident), store.state(ident)
            tool = _current(row, state, wanted, now)
            condition = row['condition']
            text = condition.get('text')
            if 'path' in condition:
                request = webhook.read_request(ident, state['decision']['source'])
                text = webhook.body_value(request, condition['path']) if request else None
            if not isinstance(text, str):
                raise ValueError('The request is no longer available')
            return {'input': text, 'question': tool['decision']['question']}
    if wanted != 'pending':
        raise ValueError('This decision is no longer waiting')
    return {'questions': questions}


def answer(ident, ask_id, run, now):
    from backend.automations import authoring

    with store.definitions_lock(), authoring._idle(ident):
        row = store.definition(ident)
        state = store.state(ident)
        _current(row, state, ask_id, now)
        ask = state.get('decision') or {}
        if webhook.is_hook(row['trigger']):
            if not webhook.waiting_request(ident, ask['source'], authoring.webhook_mark(row)):
                raise ValueError('This request is no longer waiting')
        result = {**ask, 'status': 'yes' if run else 'no', 'human': True}
        store.write_state(ident, {**state, 'decision': result})
        store.event(ident, now.isoformat(), 'automation.decision', decision=result)
        return result
