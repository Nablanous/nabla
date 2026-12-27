"""회차의 소식을 Inbox 에 적는다(D868) - 정의의 알림 경로 `nabla` 가 여기다.

알릴 결과인지는 `notify.when` 을 읽은 스케줄러가 정하고(`notify.sent`), 여기는 누가 무엇을 말했고 어디서 이어 볼 수 있는지를 적는다. 결과를 내지 못한 회차와 사람이 손대기 전에는
돌지 못하는 회차도 소식이다. 같은 탈은 한 번만 알린다: 알린 탈은 상태의 `trouble` 칸이 들고, 잘 끝난 회차와 다시 켜는 것이 지우며, 고친 Routine 의 탈은 새 탈이다. 화면의 말은 화면이
짓는다(`frontend/src/lib/routineRows.js` 의 `whyWords`) - 여기는 까닭의 이름만 싣는다.
"""
import hashlib
import json

from backend import reports, roster, storage
from backend.automations import authoring, team_routines

# 시작했지만 결과를 내지 못한 회차 - 알림 채널의 `routine_failed` 와 같다. 하드 스톱은 회차마다 사람이 볼 새 가지가 남으므로 늘 새 소식이다
FAILED = frozenset({'failed', 'aborted_budget', 'verification_failed', 'parse_error', 'launch_failed'})
BLOCKED = 'hard_stop_blocked'
# 사람이 손대기 전에는 다음 회차도 돌지 못하는 까닭. 저절로 풀리는 것(`busy`, `usage_limited`)과 할 일이 없던 것(`scout_unchanged`)은 소식이 아니다
NEEDS_PERSON = frozenset({'unsupported', 'binding_mismatch', 'agent_missing', 'agent_disabled', 'agent_unavailable', 'model_ended', 'read_only_unenforced',
                          'plan_interactive_only', 'write_isolation_unenforced', 'team_missing', 'team_unavailable', 'project_missing',
                          'autonomy_insufficient', 'circuit_breaker', 'backpressure_pr_cap', 'worktree_unavailable'})


def of(routine, before, after, notice, rid):
    """끝난 회차의 소식, 없으면 None. 상태를 쓰기 **전에** 부른다 - 알린 탈을 `after` 의 `trouble` 에 적어 둔다."""
    ended = after.get('completion') or {}
    result, reason = ended.get('result'), ended.get('reason')
    place = {key: ended[key] for key in ('thread_id', 'run_id') if ended.get(key)}
    if result == 'completed':
        after.pop('trouble', None)
        report = after.get('report')
        if notice != 'notify.sent' or not isinstance(report, dict):
            return None
        return _item(routine, rid, place, title=report.get('title'), body=report.get('body'), links=report.get('links'))
    if result == BLOCKED:
        return _item(routine, rid, place, result=result)
    if result == 'skipped':
        trouble = reason if reason in NEEDS_PERSON else None
    else:
        trouble = (reason or result) if result in FAILED else None
    if trouble is None:
        return None
    after['trouble'] = _mark(routine, trouble)
    if after['trouble'] == before.get('trouble'):
        return None
    return _item(routine, rid, place, result=result, reason=reason, detail=ended.get('detail'))


def _mark(routine, trouble):
    """알린 탈의 표 - 까닭과 그때의 정의다."""
    doc = json.dumps(authoring.editable(routine), ensure_ascii=False, sort_keys=True)
    return f'{trouble}:{hashlib.sha256(doc.encode()).hexdigest()[:16]}'


def _item(routine, rid, place, *, title=None, body='', links=None, **trouble):
    # `folder` 는 그 프로젝트의 폴더다 - 보고를 두고 묻는 대화(`Ask in Chat`)가 거기서 열린다
    folder = team_routines.clone_path_of(team_routines.check_project_gate(routine)[0])
    return {'key': rid, 'title': title or routine.get('name'), 'body': body or '', 'links': links or [],
            'source': {'kind': 'routine', 'routine_id': routine['id'], 'routine': routine.get('name') or routine['id'], **_owner(routine), **place,
                       **({'folder': str(folder)} if folder else {}), **{key: value for key, value in trouble.items() if value}}}


def _owner(routine):
    """맡은 쪽과 그 이름 - 이름은 그때의 것이라 에이전트를 지운 뒤에도 누구의 보고인지 읽힌다."""
    owner = routine.get('owner') or {}
    team, agent = owner.get('team_id'), owner.get('agent_id')
    try:
        doc = (storage.get_structure(team) or {}).get('meta') if team else roster.get_agent(agent)
    except (OSError, ValueError):                       # 이름 하나 때문에 회차의 끝을 잃지 않는다
        doc = None
    return {**({'team_id': team} if team else {'agent_id': agent}), 'sender': (doc or {}).get('name') or team or agent}


def write(item, since=None):
    """소식 하나를 Inbox 에 적는다. `since` 는 Chat 의 회차가 시작한 때다 - 그 뒤에 에이전트가 스스로 보고했으면(`nabla_inbox_submit`) 같은 말을 두 번 적지 않는다."""
    source = item['source']
    if since and 'result' not in source and reports.reported_in(source.get('thread_id'), since):
        return None
    return reports.submit_routine_report(item, now=reports.utc_now())
