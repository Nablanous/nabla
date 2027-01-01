"""회차의 답에서 보고를 읽는다 - 한 에이전트의 Routine 도 팀의 것도 여기를 지난다.

계약은 `report` 와 `state` 를 가진 JSON 하나다(`scheduler.REPORT_SCHEMA`, 팀은 `proposals` 까지). 한 번 한 일의 답을 꼴 때문에 버리지 않는다: 길이가 넘으면 자르고, 빠진
칸은 채우고, JSON 이 아니면 글 전체가 보고다. 제안의 칸 하나가 정한 꼴이 아니라고 그 제안이나 보고를 잃지 않는다.
"""
import json
import re

from backend.automations import proposals
from backend.executor.output_parser import extract_last_json

REPORT = {'type': 'object', 'required': ['title', 'body', 'links'], 'additionalProperties': False,
          'properties': {'title': {'type': 'string', 'maxLength': 120}, 'body': {'type': 'string', 'maxLength': 16000},
                         'links': {'type': 'array', 'maxItems': 20, 'items': {'type': 'string', 'maxLength': 2048}}}}
#: 새로 알릴 것이 없는 회차의 답(D900). Chat 의 회차에는 엔진이 이 말을 일러 준다(`runtime/apps/server/src/nabla/NablaChatStart.ts` 의 같은 이름)
NOTHING_NEW = 'Nothing new.'
#: 보고서를 내는 회차와 팀의 회차가 듣는 같은 약속
RULE = ('report 의 title 은 사용자에게 무엇이 달라졌는지 말하는 한 문장이다. 새로 알릴 것도 물을 것도 없으면 title 을 '
        f'`{NOTHING_NEW}` 로, body 를 빈 글로 둔다. ')
STATE_BYTES = 16 * 1024
PROPOSALS = 10                          # 한 회차가 내는 제안의 상한(`team_routines.TEAM_REPORT_SCHEMA`)
URL = re.compile(r'https?://[^\s<>"\')\]}]+')
_LEAD = re.compile(r'\s*(?:#{1,6}(?:\s+|$)|>\s*|[-*+]\s+|(?:```|~~~).*)*')        # 제목, 인용, 목록의 표와 코드 울타리
_LINK = re.compile(r'!?\[([^\]]*)\]\([^)\s]*\)')
_MARKED = re.compile(r'(\*\*|`+)(?=\S)(.+?)(?<=\S)\1')
_SENTENCE = re.compile(r'[.!?。](?=\s)')
LINE_READ = 2000                        # 제목을 찾느라 읽는 한 줄의 앞부분
_FIELDS = REPORT['properties']


def read(raw, kept, schema):
    """답에 든 `(보고, 상태, 제안)`. JSON 이 아니거나 그 안에 보고가 없으면 None. `kept` 는 앞 회차의 상태다 - 답이 상태를 빠뜨렸거나 너무 크게 적었으면 그대로 남는다."""
    value = extract_last_json(raw, prefer_keys=list(schema['properties']))
    report = value.get('report') if isinstance(value, dict) else None
    if not isinstance(report, dict) or not all(isinstance(report.get(key), str) for key in ('title', 'body')):
        return None
    state = value.get('state')
    if not isinstance(state, dict) or len(json.dumps(state, ensure_ascii=False).encode()) > STATE_BYTES:
        state = kept
    offers = [_proposal(row) for row in _rows(value.get('proposals')) if _proposes(row)] if 'proposals' in schema['properties'] else []
    return _report(report['title'], report['body'], report.get('links')), state, offers[:PROPOSALS]


def prose(raw, name):
    """글로 온 답을 그대로 보고로 - 제목은 글이 있는 첫 줄이고, 글에 적힌 주소가 링크다."""
    first = next((text for line in raw.splitlines() if re.search(r'\w', text := _plain(line[:LINE_READ]))), name)
    return _report(_headline(first), raw, list(dict.fromkeys(link.rstrip('.,;:!?') for link in URL.findall(raw))))


def nothing_new(report):
    """보낸 쪽이 새 소식이 없다고 한 보고인가. 정한 한마디뿐일 때만 그렇다 - 한 마디라도 더 적었으면 사람에게 할 말이 있는 것이다."""
    quiet = _words(NOTHING_NEW)
    return _words(report['title']) == quiet and _words(report['body']) in ([], quiet)


def _words(text):
    return re.findall(r'\w+', text.casefold())


def _plain(line):
    """한 줄에서 Markdown 의 표를 걷은 글. 목록의 줄과 알림은 그것을 그리지 않는다."""
    return _MARKED.sub(r'\2', _LINK.sub(r'\1', _LEAD.sub('', line, count=1))).strip()


def _headline(line):
    """제목 칸보다 긴 첫 줄은 들어가는 문장까지만 쓴다."""
    most = _FIELDS['title']['maxLength']
    ends = [found.end() for found in _SENTENCE.finditer(line) if found.end() <= most] if len(line) > most else []
    return line[:ends[-1]] if ends else line


def _report(title, body, links):
    return {'title': _cut(title, _FIELDS['title']['maxLength']), 'body': _cut(body, _FIELDS['body']['maxLength']), 'links': _links(links)}


def _proposes(row):
    return isinstance(row, dict) and isinstance(row.get('title'), str) and any(isinstance(row.get(key), str) and row[key].strip() for key in ('summary', 'spec'))


def _proposal(row):
    """제안 하나. `scope` 에 크기 대신 무엇을 바꾸고 무엇을 두는지 적은 답이 흔하다 - 그 글은 명세의 머리로 옮긴다. 승인하는 사람과 만드는 팀이 읽을 것이다."""
    words = {key: row[key] for key in ('title', 'summary', 'spec', 'target_routine_id') if isinstance(row.get(key), str)}
    scope = row.get('scope')
    if scope in proposals.SCOPES:
        words['scope'] = scope
    elif isinstance(scope, str) and scope.strip():
        words['spec'] = '\n\n'.join(part.strip() for part in (scope, words.get('spec') or words['summary']))
    words.setdefault('summary', words.get('spec'))
    for key, most in (('title', proposals.TITLE_MAX), ('summary', proposals.SUMMARY_MAX), ('spec', proposals.SPEC_MAX)):
        if key in words:
            words[key] = _cut(words[key], most)
    return {**words, 'links': _links(row.get('links'))}


def _rows(items):
    return items if isinstance(items, list) else []


def _links(items):
    return [link for link in _rows(items) if isinstance(link, str) and len(link) <= _FIELDS['links']['items']['maxLength']][:_FIELDS['links']['maxItems']]


def _cut(text, most):
    return text if len(text) <= most else text[:most - 1].rstrip() + '…'
