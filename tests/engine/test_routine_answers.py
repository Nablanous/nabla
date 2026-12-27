"""회차의 답에서 보고를 읽는 자리(`backend/automations/answers.py`) - 한 번 한 일의 답을 꼴 때문에 버리지 않는다."""
from __future__ import annotations

import json

import pytest

from backend.automations import answers
from backend.automations.scheduler import REPORT_SCHEMA
from backend.automations.team_routines import TEAM_REPORT_SCHEMA

KEPT = {'seen': 1}
GOOD = {'title': 'Two tests fail', 'body': 'Both wait for a server.', 'links': ['https://example.test/run']}


def read(value, schema=REPORT_SCHEMA):
    return answers.read(value if isinstance(value, str) else json.dumps(value), KEPT, schema)


def test_an_answer_in_the_agreed_form_is_taken_as_it_is():
    assert read({'report': GOOD, 'state': {'seen': 2}}) == (GOOD, {'seen': 2}, [])
    assert read('Here it is:\n```json\n' + json.dumps({'report': GOOD, 'state': {}}) + '\n```') == (GOOD, {}, [])


@pytest.mark.parametrize('answer', [{'report': {**GOOD, 'extra': 1}, 'state': None}, {'report': GOOD}, {'report': GOOD, 'state': {'large': 'a' * 17_000}}, {'report': GOOD, 'state': [], 'note': 'x'}])
def test_a_missing_or_oversized_state_keeps_the_one_before(answer):
    assert read(answer) == (GOOD, KEPT, [])


def test_what_is_too_long_is_cut_and_not_lost():
    report, _, _ = read({'report': {'title': 'T' * 121, 'body': 'b' * 16_001, 'links': [*(f'https://example.test/{n}' for n in range(25)), 7, 'x' * 3000]}})
    assert (len(report['title']), report['title'][-1], len(report['body']), len(report['links'])) == (120, '…', 16_000, 20)
    assert read({'report': {'title': 'T' * 120, 'body': 'B', 'links': 'none'}})[0] == {'title': 'T' * 120, 'body': 'B', 'links': []}


@pytest.mark.parametrize('answer', ['', 'Plain words.', {'report': {}}, {'report': 'short'}, {'verdict': 'pass'}, {'report': {'title': 'T', 'body': None}}])
def test_an_answer_without_a_report_is_none(answer):
    assert read(answer) is None


def test_only_a_team_proposes_and_a_broken_proposal_takes_no_other_with_it():
    fine = {'title': 'Ask for the address', 'summary': 'Add a field to the checkout.', 'scope': 'small', 'links': ['public/index.html:16']}
    answer = {'report': GOOD, 'state': {}, 'proposals': [fine, {'title': 'No summary'}, {'title': 'Empty', 'summary': ' '}, {'summary': 'No title'}, 'words', *([fine] * 12)]}
    assert read(answer) == (GOOD, {}, [])
    assert read(answer, TEAM_REPORT_SCHEMA) == (GOOD, {}, [fine] * 10)
    assert read({'report': GOOD, 'state': {}, 'proposals': None}, TEAM_REPORT_SCHEMA) == (GOOD, {}, [])


def test_a_proposal_in_the_words_of_the_team_is_kept_with_all_it_says():
    """실제 팀은 `scope` 에 크기가 아니라 무엇을 바꾸고 무엇을 두는지를 적었다. 그 한 칸 때문에 보고가 통째로 JSON 글이 되고 제안은 사라졌다."""
    def proposed(**row):
        (one,) = read({'report': GOOD, 'state': {}, 'proposals': [{'title': 'Ask for the address', **row}]}, TEAM_REPORT_SCHEMA)[2]
        return one

    told = proposed(summary='Add one box.', scope='Changes `index.html`. Prices stay as they are.', spec='1. Add the box.', priority='high', links='none')
    assert told == {'title': 'Ask for the address', 'summary': 'Add one box.', 'links': [], 'spec': 'Changes `index.html`. Prices stay as they are.\n\n1. Add the box.'}
    assert proposed(summary='Add one box.', scope='Only the form')['spec'] == 'Only the form\n\nAdd one box.'
    assert proposed(spec='1. Add the box.')['summary'] == '1. Add the box.'
    long = proposed(summary='s' * 5000, spec='p' * 9000, scope=['files'])
    assert (len(long['summary']), len(long['spec']), 'scope' in long) == (4000, 8000, False)


def test_plain_words_become_a_report_with_their_first_line_as_the_title():
    assert answers.prose('\n## Two tests fail\n\nSee https://example.test/run and https://example.test/run.', 'Nightly') == {
        'title': 'Two tests fail', 'body': '\n## Two tests fail\n\nSee https://example.test/run and https://example.test/run.',
        'links': ['https://example.test/run']}
    assert answers.prose('###', 'Nightly')['title'] == 'Nightly'
