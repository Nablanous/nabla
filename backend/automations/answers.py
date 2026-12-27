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
STATE_BYTES = 16 * 1024
PROPOSALS = 10                          # 한 회차가 내는 제안의 상한(`team_routines.TEAM_REPORT_SCHEMA`)
URL = re.compile(r'https?://[^\s<>"\')\]}]+')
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
    """글로 온 답을 그대로 보고로 - 제목은 첫 줄이고, 글에 적힌 주소가 링크다."""
    first = next((line.lstrip('#').strip() for line in raw.splitlines() if line.strip()), '')
    return _report(first or name, raw, list(dict.fromkeys(link.rstrip('.,;:!?') for link in URL.findall(raw))))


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
