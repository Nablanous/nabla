"""에이전트나 팀의 Routine 이 Chat 대화로 도는 길(D823) — `chat` 칸의 검사, 회차 하나의 시작 · 살피기 · 멈춤.

일정 · 하루 몫 · 놓친 회차 · 기록 · 알림은 읽기 전용 보고서와 같은 코드(`scheduler`)가 하고 상태 파일도 그쪽이 쓴다. 대화의 기록은 `engine_threads`, 도는 모습의 판정은
위임한 일과 같은 `task_threads.seen` 이다: 회차의 차례와 그 뒤의 차례(사람이 끼어든 말, 엔진의 이어가기)가 모두 끝나야 회차가 끝난다. 팀의 Routine 은 Chat 에서 그 팀을
고른 대화와 같다: 과제를 리더가 받고, 리더가 멤버에게 일을 넘긴다(`chat_engine_leads`).

상태의 칸 둘: `active_chat` 은 도는 회차의 자리(`new_seat`)이고, `chat` 은 다음 회차가 이어 갈 대화(`{thread_id, fingerprint}`)다. 보낸 뒤 답을 잃었거나 그 사이
Nabla 가 꺼졌으면 회차의 번호(`request_key`)로 대화의 기록에서 다시 찾는다(`sent`)."""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from backend import agent_ids, chat_engine, chat_engine_leads, engine_threads, optional_modules, projects, roster, storage, task_conditions, task_threads
from backend.automations import schedule
from backend.chat_engine import EngineError

log = logging.getLogger(__name__)
_people_todos = optional_modules.lazy('backend.people_todos')

#: 화면과 Chat 의 권한 다섯 → 엔진의 (런타임 모드, 대화 모드)
PERMISSIONS = {'plan': ('approval-required', 'plan'), 'ask': ('approval-required', 'default'), 'edits': ('auto-accept-edits', 'default'),
               'auto': ('auto', 'default'), 'full': ('full-access', 'default')}
#: 에이전트가 바로 저장할 수 있는 권한과 사람의 승인을 청할 수 있는 권한(D894)
AGENT_PERMISSIONS = ('plan', 'ask', 'edits')
SETUP_PERMISSIONS = (*AGENT_PERMISSIONS, 'auto')
CONVERSATIONS = ('new', 'same', 'fresh')
FIELDS = ('permission', 'conversation', 'worktree', 'model', 'effort')
LIMITS = ('daily_runs', 'runtime_seconds')
#: 조금 뒤면 되는 까닭 - 그 회차는 몫도 때도 쓰지 않고 기다린다(`not_ready`)
NOT_YET = ('engine_off', 'agent_checking')
#: 정의는 맞고 지금만 안 되는 까닭 - 저장은 하고 그동안의 회차를 건너뛴다
_FOR_NOW = frozenset({'account_unverified', 'signed_out', 'disabled', 'not_installed', 'duplicate_account', 'account_unavailable',
                      'settings_unreadable', 'key_missing', 'cannot_start', 'engine_starting', 'engine_outdated'})
UNCONFIRMED_SECONDS = 120        # 답을 잃은 시작이 엔진에 서기를 기다리는 동안
STOP_GRACE_SECONDS = 120         # 시간이 다 되어 멈추라고 한 뒤 끝나기를 기다리는 동안
LOOK_MAX_SECONDS = 120           # 한 번 살필 때 더하는 시간의 상한 - 컴퓨터가 잠든 동안은 일한 것이 아니다
MOVE_SECONDS = 20                # 실패로 끝난 차례가 이어지기를 기다리는 동안 - 한도에 닿은 대화는 다음 구독으로 이어 간다(D849)
STOP_REASON = 'This routine reached its time limit.'


def chat_of(routine: Any) -> Optional[dict[str, Any]]:
    """Chat 에서 도는 Routine 의 `chat` 칸 - 보고서를 내는 Routine 이면 None."""
    value = routine.get('chat') if isinstance(routine, dict) else None
    return value if isinstance(value, dict) else None


def runnable(chat: dict[str, Any]) -> bool:
    """이 판이 돌릴 줄 아는 칸인가 - 더 새로운 판이 쓴 정의일 수 있다."""
    return (not set(chat) - set(FIELDS) and chat.get('permission') in tuple(PERMISSIONS) and chat.get('conversation') in CONVERSATIONS
            and type(chat.get('worktree')) is bool)


# ── 정의 ─────────────────────────────────────────────────────────────────────
def talks_to(owner: Any) -> Optional[str]:
    """이 주인의 대화를 맡는 목록의 id - 에이전트면 그 자신이고, 팀이면 리더와 대화하는 줄이다."""
    owner = owner if isinstance(owner, dict) else {}
    team_id = owner.get('team_id')
    return chat_engine_leads.team_agent_id(team_id) if isinstance(team_id, str) and team_id else owner.get('agent_id')


def owner_problem(owner: dict[str, str]) -> tuple[Optional[str], Optional[str]]:
    """`agent_problem` 을 이 주인으로 - 주어는 에이전트나 팀이다."""
    if 'team_id' not in owner:
        return agent_problem(owner['agent_id'])
    if storage.get_structure(owner['team_id']) is None:
        return 'is not a saved team', None
    return _chat_problem(talks_to(owner))


def agent_problem(agent_id: Any) -> tuple[Optional[str], Optional[str]]:
    """(이 에이전트에 맡길 수 없는 까닭, 지금만 안 되는 까닭) - 영문이고 주어는 에이전트다. 둘 다 None 이면 된다."""
    if agent_ids.is_reserved(agent_id):
        return 'is the design assistant; a routine runs on a registered agent', None
    agent = roster.get_agent(agent_id) if isinstance(agent_id, str) else None
    if agent is None:
        return 'is not a registered agent', None
    return (None, None) if agent.get('enabled') is False else _chat_problem(agent_id)


def _chat_problem(agent_id: Any) -> tuple[Optional[str], Optional[str]]:
    _, refusal = engine_threads.target_for(agent_id)
    if refusal is None:
        return None, None
    if refusal['code'] in _FOR_NOW:
        return None, f"can't run in Chat right now, so the routine skips its runs until it can: {refusal['message']}"
    return f"can't run in Chat: {refusal['message']}", None


def _limits_unread() -> bool:
    """사람이 둔 상한의 파일을 읽지 못했는가. 그때 목록의 상한은 정의의 것뿐이라 실제보다 넓을 수 있다."""
    return chat_engine.settings_state()[1] is not None


def _owner_and_ceiling(agent_id: Optional[str]) -> tuple[Optional[chat_engine.EngineAgent], Optional[str]]:
    own = chat_engine.find(agent_id)
    own = own and (own.own or own)  # 다른 계정으로 돌아도 본래 담당의 모델과 상한을 쓴다(D849).
    if own is None:
        return None, None
    # 모르는 상한은 가장 좁은 상한으로 본다. 어느 담당에게나 되는 plan 과 ask 만 남는다.
    return own, chat_engine.RUNTIME_MODES[0] if _limits_unread() else own.summary['runtimeModeCeiling']


def permission_choices(owner: dict[str, str]) -> list[str]:
    """설정 요청에서 사람이 고를 수 있는 권한. Full 은 Routines 에서만 준다."""
    _, ceiling = _owner_and_ceiling(talks_to(owner))
    return [permission for permission in SETUP_PERMISSIONS if not _above(permission, ceiling)]


def validate(owner: dict[str, str], value: Any, *, folder: Optional[Path]) -> tuple[Optional[dict[str, Any]], list[str], list[str]]:
    """받은 `chat` 칸 → (저장할 칸, 오류, 경고). 특화 에이전트와 팀은 제 상한 안에서 제 모델과 강도로만 돈다."""
    if not isinstance(value, dict):
        return None, ['chat must be an object'], []
    agent_id = talks_to(owner)
    who = f"Team '{owner['team_id']}'" if 'team_id' in owner else f"Agent '{agent_id}'"
    given = {key: item for key, item in value.items() if item is not None}
    errors, warnings = [], []
    unknown = sorted(set(given) - set(FIELDS))
    if unknown:
        errors.append('Unknown chat fields: ' + ', '.join(unknown))
    if given.get('permission', 'edits') not in tuple(PERMISSIONS):
        errors.append('permission must be plan, ask, edits, auto or full')
    if given.get('conversation', 'new') not in CONVERSATIONS:
        errors.append('conversation must be new, same or fresh')
    if type(given.get('worktree', False)) is not bool:
        errors.append('worktree must be true or false')
    for key in ('model', 'effort'):
        if key in given and not (isinstance(given[key], str) and 1 <= len(given[key].strip()) <= 200):
            errors.append(f'{key} must be a name')
    never, for_now = owner_problem(owner)
    if never:
        errors.append(f'{who} {never}')
    if errors:
        return None, errors, warnings
    if for_now:
        warnings.append(f'{who} {for_now}')

    own, ceiling = _owner_and_ceiling(agent_id)
    permission = given.get('permission') or ('ask' if _above('edits', ceiling) else 'edits')
    if _above(permission, ceiling):
        errors.append(f'Nabla could not read config/engine-agents.json, so it cannot check whether {who[0].lower()}{who[1:]} may run with '
                      f'{permission} access. Fix that file, then try again' if _limits_unread() else f'{who} may not run with {permission} access')
    elif permission != 'plan' and own is not None and (hands := chat_engine_leads.who_else_edits(own)) is not None:
        warnings.append(_only_reads(who, hands))
    out = {'permission': permission, 'conversation': given.get('conversation', 'new'), 'worktree': given.get('worktree', False)}
    picked = {key: given[key].strip() for key in ('model', 'effort') if key in given}
    if own is not None:
        if any(own.summary[key] != name for key, name in picked.items()):
            errors.append(f"{who} runs only on {'the model and effort of its lead' if 'team_id' in owner else 'its own model and effort'}. Leave both out")
    else:
        problem = task_conditions.pick_problem(agent_id, picked)
        if problem:
            errors.append(problem.replace(' from list_agents', ''))
        out.update(picked)
    if out['worktree']:
        takes = projects.takes_worktree(str(folder)) if folder is not None else False
        if folder is None:
            errors.append('A worktree needs a project')
        elif not takes:
            errors.append("Git could not read this project's folder. Try again" if takes is None
                          else "This project's folder is not a Git repository, so it has no worktrees")
    return (None if errors else out), errors, warnings


def _only_reads(who: str, hands: list[str]) -> str:
    """읽기만 하는 주인의 경고 - 묻고 일하는 권한이어도 스스로는 못 고친다. 팀이면 파일을 바꿀 수 있는 구성원(`hands`)을 말한다."""
    if not hands:
        return f'{who} only reads files, also when a run may ask first. If the task asks for changes, name another owner'
    return (f"The lead of {who[0].lower()}{who[1:]} only reads files, also when a run may ask first. Only {' and '.join(hands)} can change them. "
            'If the task asks for changes and that is not their part, name another owner')


def _above(permission: str, ceiling: Optional[str]) -> bool:
    return ceiling is not None and engine_threads.above(PERMISSIONS[permission], (ceiling, 'default'))


# ── 시작 ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Plan:
    """이번 회차를 보낼 자리. `fingerprint` 는 이어 가는 대화가 아직 이 Routine 의 것인지 견주는 값이다 - 계정과 Routine 이 고른 것만 담아(파일에는 해시만
    남는다), 에이전트의 기본 모델이 바뀌어도 대화를 잇는다."""
    target: engine_threads.Target
    workspace: dict[str, Any]
    model: Optional[str]
    effort: Optional[str]
    fingerprint: str


def not_ready(routine: dict[str, Any]) -> Optional[str]:
    """이번 회차를 미루는 까닭 - 엔진이 꺼져 있거나, 앱이 막 켜져 그 에이전트의 로그인을 아직 확인하는 중이다."""
    if not engine_threads.readiness()['ready']:
        return 'engine_off'
    _, refusal = engine_threads.target_for(talks_to(routine.get('owner')))
    return 'agent_checking' if refusal is not None and refusal['code'] == 'account_unverified' else None


def prepare(routine: dict[str, Any], folder: Optional[Path]) -> tuple[Optional[Plan], Optional[str], Optional[str]]:
    """(보낼 자리, 건너뛰는 까닭, 사람이 읽을 한 문장) - 저장한 뒤 에이전트나 팀, 폴더가 바뀌었을 수 있어 회차마다 다시 잰다."""
    chat, owner = routine['chat'], routine['owner']
    agent_id, team = talks_to(owner), 'team_id' in owner
    if team:
        if storage.get_structure(owner['team_id']) is None:
            return None, 'team_missing', None
    else:
        agent = roster.get_agent(agent_id)
        if agent is None:
            return None, 'agent_missing', None
        if agent.get('enabled') is False:
            return None, 'agent_disabled', None
    unavailable = 'team_unavailable' if team else 'agent_unavailable'
    target, refusal = engine_threads.target_for(agent_id)
    if target is None:
        return None, unavailable, refusal['message']
    if _above(chat['permission'], target.ceiling):
        return None, unavailable, f"{target.name} may not run with {chat['permission']} access."
    try:
        workspace = engine_threads.check_workspace(
            {'path': str(folder), 'strategy': 'worktree' if chat['worktree'] else 'root'} if folder is not None else {'scratch': True})
    except EngineError as exc:
        return None, 'project_missing', exc.message
    model, effort = target.pick(chat.get('model'), chat.get('effort'))
    asked = [agent_id, target.body, workspace['path'], {key: value for key, value in chat.items() if key != 'conversation'}]
    fingerprint = hashlib.sha256(json.dumps(asked, sort_keys=True).encode('utf-8')).hexdigest()[:32]
    return Plan(target=target, workspace=workspace, model=model, effort=effort, fingerprint=fingerprint), None, None


class NotReady(Exception):
    """아무것도 보내지 않았고 조금 뒤면 된다 - `reason` 은 `not_ready` 의 낱말이다."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def begin(routine: dict[str, Any], plan: Plan, rid: str, kept: Any) -> dict[str, Any]:
    """회차의 말을 보낸다 → `{thread_id, message_id, run_id}`. 보낸 뒤 답을 잃었으면 기록에서 찾은 자리를 돌려준다 - 엔진이 받았는지는 다음에 살필 때 안다(`look`).
    엔진의 거절은 `EngineError`, 보내지 못했을 뿐이면 `NotReady` 다."""
    try:
        return _send(routine, plan, rid, kept)
    except EngineError as exc:
        if exc.code == 'agent_unavailable' and exc.hint == 'not_registered':
            raise NotReady('agent_checking') from None                   # 막 켜진 엔진이 그 에이전트를 아직 더하지 않았다
        if engine_threads.definitive(exc):
            raise
        place = sent(routine['id'], rid)
        if place is None:
            raise NotReady('engine_off') from None
        return place


def _send(routine: dict[str, Any], plan: Plan, rid: str, kept: Any) -> dict[str, Any]:
    """`kept` 는 앞 회차의 대화(`state['chat']`)다: 이어 가는 Routine 이고 아직 맞으면 거기에 보내고, 지워졌거나 보관됐으면 새 대화를 연다. 첫 말은 적힌 과제 그대로다."""
    ident, chat, text = routine['id'], routine['chat'], routine['task']['template']
    thread_id = kept.get('thread_id') if isinstance(kept, dict) else None
    retire = None
    if thread_id and chat['conversation'] != 'new':
        if kept.get('fingerprint') == plan.fingerprint:
            try:
                made = engine_threads.send(thread_id, text=text, sender='person', request_key=rid, fresh=chat['conversation'] == 'fresh')
                return {'thread_id': thread_id, 'message_id': made['messageId'], 'run_id': made['runId']}
            except EngineError as exc:
                if exc.code not in ('thread_not_found', 'thread_archived'):
                    if engine_threads.definitive(exc):
                        engine_threads.close(thread_id, reason='round_refused')
                    raise
            # 지워졌거나 보관된 대화는 이미 끝났다 - 새 회차의 `sent` 와 섞이지 않게 바로 잊는다
            engine_threads.forget(thread_id)
            thread_id = None
        else:
            retire = thread_id
    mode, interaction = PERMISSIONS[chat['permission']]
    try:
        made = engine_threads.start(caller_kind='routine', caller_key=ident, sender='person', target=plan.target, workspace=plan.workspace,
                                    runtime_mode=mode, interaction_mode=interaction, title=routine['name'], model=plan.model,
                                    effort=plan.effort, text=text, request_key=rid)
    except EngineError as exc:
        place = sent(ident, rid) if engine_threads.definitive(exc) else None
        if place is not None:
            engine_threads.forget(place['thread_id'])                    # 엔진이 열지 않은 대화다
        raise
    if retire:
        try:
            engine_threads.settle(retire, request_key=f'settle:{rid}')
        except EngineError as exc:
            log.warning('Could not settle previous routine chat %s (%s)', retire, exc.code)
    if thread_id:
        engine_threads.forget(thread_id)
    return {'thread_id': made['threadId'], 'message_id': made['messageId'], 'run_id': made['runId']}


def sent(ident: str, rid: str) -> Optional[dict[str, Any]]:
    """그 회차가 보낸 말의 자리 - 보낸 적이 없으면 None."""
    found = engine_threads.routine_step(ident, rid)
    return None if found is None else {'thread_id': found[0]['thread_id'], 'message_id': found[1]['message_id'], 'run_id': found[1].get('run_id')}


# ── 도는 회차 ────────────────────────────────────────────────────────────────
def new_seat(routine: dict[str, Any], plan: Plan, at: datetime, limit: int) -> dict[str, Any]:
    """보내기 전에 적는 회차의 자리. 이어 갈 대화인지와 시간 제한은 이때 정한다 - 도는 동안 Routine 을 고쳐도 이 회차의 끝맺음은 달라지지 않는다."""
    return {'thread_id': None, 'message_id': None, 'run_id': None, 'keep': routine['chat']['conversation'] != 'new',
            'fingerprint': plan.fingerprint, 'limit': limit, 'started_at': at.isoformat(), 'worked': 0.0, 'looked_at': at.isoformat(),
            'working': False}


def look(ident: str, rid: str, seat: dict[str, Any], now: datetime, *, watch: Any = None) -> Optional[dict[str, Any]]:
    """도는 회차의 지금 → `{seat, result?, reason?, detail?, text?}`. `result` 가 있으면 끝났다(`completed` · `failed` · `stopped`). 엔진이 답하지 않으면 None 이고 회차는 그대로다.
    일한 시간이 제한을 넘으면 멈춘다 - 사람의 답이나 앞 차례를 기다리는 동안은 세지 않는다."""
    if not seat.get('thread_id'):
        place = sent(ident, rid)
        if place is None:
            return {'seat': seat, 'result': 'stopped', 'reason': 'not_sent'}       # 보내기 전에 Nabla 가 꺼졌다
        seat = {**seat, **place}
    seen = task_threads.seen({'engine': seat, 'started_at': seat['started_at'], 'stop_requested_at': seat.get('stop_requested_at')}, watch=watch)
    if seen is None:
        return None
    seat = {**seat, 'run_id': seat.get('run_id') or seen['run_id']}
    over = seat.get('stop_requested_at')
    if seen['error'] == task_threads.GONE:
        if seat['run_id']:
            return {'seat': seat, 'result': 'stopped', 'reason': 'chat_deleted'}
        if _since(seat['started_at'], now) < UNCONFIRMED_SECONDS:
            return None
    if seen['error'] in (task_threads.GONE, task_threads.NOT_RECEIVED):
        return {'seat': seat, 'result': 'failed', 'reason': 'not_received'}
    if seen['status'] not in ('running', 'waiting'):
        if over:
            return {'seat': seat, 'result': 'failed', 'reason': 'runtime_exceeded'}
        if seen['status'] == 'failed' and _since(seat.setdefault('failed_at', now.isoformat()), now) < MOVE_SECONDS:
            return {'seat': seat}
        return {'seat': seat, 'result': seen['status'], 'text': seen['final_text'], 'detail': None if seen['error'] == task_threads.FAILED else seen['error']}

    seat.pop('failed_at', None)
    if seat['working']:
        seat['worked'] += min(max(0.0, _since(seat['looked_at'], now)), LOOK_MAX_SECONDS)
    seat.update(looked_at=now.isoformat(), working=bool(seat['run_id']) and seen['status'] == 'running' and seen['word'] not in ('queued', None))
    if over:
        return {'seat': seat, 'result': 'failed', 'reason': 'runtime_exceeded'} if _since(over, now) >= STOP_GRACE_SECONDS else {'seat': seat}
    if seat['worked'] < seat['limit']:
        return {'seat': seat}
    try:
        own = _own_end(seat)
        if own is not None:
            return {'seat': seat, **own}                                 # 회차의 일은 끝났고 사람이 이어 쓰는 대화다 - 멈추지 않는다
        engine_threads.interrupt(seat['thread_id'], stop=True, reason=STOP_REASON, request_key=f'limit:{rid}')
    except EngineError:
        return {'seat': seat}                                           # 다음에 살필 때 다시 멈춘다
    return {'seat': {**seat, 'stop_requested_at': now.isoformat()}}


def _since(stamp: str, now: datetime) -> float:
    return (now - schedule.instant(stamp)).total_seconds()


def _own_end(seat: dict[str, Any]) -> Optional[dict[str, Any]]:
    """사람이 이어 쓰는 대화에서 회차가 낸 끝 - 도는 것이 회차의 일이면 None. 엔진이 이어 간 차례(맡긴 일의 소식, 다음 구독)는 회차의 일이고, 사람이 연 차례부터가
    사람의 대화다. 회차의 차례가 엔진이 준 묶음 밖이면 한참 전에 끝난 것이다."""
    turns = task_threads.turns(seat['thread_id'], seat['run_id'])
    mine = next((at for at in range(len(turns), 0, -1)
                 if turns[at - 1].get('createdBy') == 'user' and turns[at - 1]['runId'] != seat['run_id']), None)
    if mine is None:
        return None
    last = task_threads.closing(turns[mine:])
    if last is None:
        return {'result': 'completed', 'text': ''}
    word = engine_threads.task_word(last.get('status'))
    return {'result': word['status'], 'text': last.get('finalText') or '', 'detail': task_threads.problem_of(last)} if word and word['status'] != 'running' else None


def release(seat: Any, *, keep: bool = False) -> None:
    """끝난 회차의 대화 기록을 놓는다. 대화는 Chat 에 사람의 것으로 남는다. 다음 회차가 이어 갈 것(`keep`)은 닫아만 둔다."""
    thread_id = seat.get('thread_id') if isinstance(seat, dict) else None
    if not engine_threads.is_nabla_thread_id(thread_id):
        return
    if keep:
        engine_threads.close(thread_id, reason='round_ended')
    else:
        engine_threads.forget(thread_id)


def _turn_since(thread_id: str, since: datetime) -> bool:
    """그 대화에서 `since` 뒤에 시작한 차례가 있는가 - 사람의 말, 다른 에이전트의 메시지, 맡긴 일의 결과가 모두 차례를 연다. 시작하지 않고 걷힌 차례는 `startedAt` 이 없다."""
    try:
        runs = engine_threads.peek(thread_id)['runs']
    except EngineError:
        return False
    return any(run.get('startedAt') and schedule.instant(run['startedAt']) > since for run in runs)


def _todo_since(routine: dict[str, Any], since: datetime) -> bool:
    """그 팀의 열린 조직 할 일이 `since` 뒤에 서거나 바뀌었는가."""
    team, project = routine['owner'].get('team_id'), routine.get('project_id')
    if not (team and project and optional_modules.present('backend.people_todos')):
        return False
    try:
        return _people_todos.given_since(storage.root(), project, team, since)
    except _people_todos.OrgRefusal:
        return False


def called(routine: dict[str, Any], state: dict[str, Any]) -> Optional[str]:
    """쉬기 시작한 뒤에 이 Routine 을 부른 것 → `'turn'` · `'todo'` · None(D907). 엔진이나 할 일이 닿지 않으면 없는 것으로 본다 - 쉬는 채로 두고 다음 때에 다시 본다."""
    since, kept = schedule.instant(state['rest']['at']), state.get('chat')
    if kept and routine['chat']['conversation'] != 'new' and _turn_since(kept['thread_id'], since):
        return 'turn'
    return 'todo' if _todo_since(routine, since) else None
