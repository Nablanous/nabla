"""회차의 답에서 보고를 읽는 자리(`backend/automations/answers.py`) - 한 번 한 일의 답을 꼴 때문에 버리지 않는다."""
from __future__ import annotations

import json

import pytest

from _paths import REPO_ROOT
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


@pytest.mark.parametrize('answer,title', [
    ('**Two tests fail.** Both wait for a server.\n\nMore below.', 'Two tests fail. Both wait for a server.'),
    ('- `__init__.py` is missing, see [the PR](https://example.test/7)', '__init__.py is missing, see the PR'),
    ('---\n\n> Release **0.7.11** is out', 'Release 0.7.11 is out'),
    ('```text\n12 passed\n```', '12 passed'),
    ('#1839 was merged', '#1839 was merged'),
    ('-5% traffic, 2 ** 3 left', '-5% traffic, 2 ** 3 left'),
    ('시험 둘이 실패합니다. ' + '서버를 기다리다 멈췄습니다. ' * 9, '시험 둘이 실패합니다. ' + ('서버를 기다리다 멈췄습니다. ' * 6).strip()),
    ('One long line ' * 20, ('One long line ' * 9)[:119] + '…'),
    ('`' * 60_000, 'Nightly'),
], ids=['marks', 'list', 'quote', 'code', 'number', 'plain', 'sentences', 'long', 'only_marks'])
def test_the_title_is_the_first_line_as_a_person_reads_it(answer, title):
    report = answers.prose(answer, 'Nightly')
    assert report['title'] == title and len(title) <= 120
    assert report['body'] == (answer if len(answer) <= 16_000 else report['body'])


@pytest.mark.parametrize('answer,quiet', [
    ('Nothing new.', True), ('**Nothing new.**\n', True), ('`nothing new`', True),
    ('Nothing new. The build still fails.', False), ('Nothing new.\n\nMay I delete the branch?', False), ('There is nothing new.', False), ('', False),
])
def test_only_the_agreed_words_alone_mean_that_there_is_no_news(answer, quiet):
    """사람에게 할 말이 한 마디라도 더 있으면 소식이다 - 남의 글에서 소식이 없다는 뜻을 짐작하지 않는다(D900)."""
    assert answers.nothing_new(answers.prose(answer, 'Nightly')) is quiet


def test_a_report_in_the_agreed_form_says_it_in_its_title():
    def told(**report):
        return not answers.nothing_new(read({'report': {'links': [], **report}, 'state': {}})[0])

    assert not told(title='Nothing new.', body='') and not told(title='Nothing new', body='Nothing new.')
    assert told(title='Nothing new.', body='One test is slow.') and told(title='Two tests fail', body='')


def test_a_round_in_chat_hears_the_same_words():
    """Chat 의 회차에 보고의 꼴을 일러 주는 것은 엔진이고, 그 답을 읽는 것은 여기다."""
    engine = (REPO_ROOT / 'runtime/apps/server/src/nabla/NablaChatStart.ts').read_text(encoding='utf-8')
    assert f'export const NOTHING_NEW = "{answers.NOTHING_NEW}";' in engine
