"""노드의 화면 이름 - `frontend/src/lib/nodeTitles.js` 를 node 로 불러 잰다(UI3).

팀 설정의 최종 노드 고르기와 병렬 그룹 토글은 날 id 대신 역할 제목을 보인다. 역할 프리셋은 같은 제목(`Reviewer`)을 여러 노드에 붙이므로 겹침이 흔하다 -
겹친 이름은 어느 노드인지 가를 수 없어서 두 번째부터 번호를 붙이고, 그 번호가 다른 노드의 진짜 이름과 부딪히지 않아야 한다. 제목이 없으면 id 를 사람 말로
(`debater_a` -> `Debater A`)이고, 자동으로 지어진 듯한 id 는 로스터의 에이전트 이름으로 간다(`roleTitle` 의 규칙 그대로).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "nodeTitles.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const roster = [{ id: 'claude', name: 'Claude Code' }, { id: 'codex', name: 'Codex' }]
const asObj = (map) => Object.fromEntries(map)
const out = {}
out.plain = asObj(m.nodeTitles([
  { id: 'writer', role: { title: 'Writer' }, agent_ref: 'claude' },
  { id: 'debater_a', agent_ref: 'claude' },
  { id: 'n_7f3a', agent_ref: 'codex' },
], roster))
out.repeats = asObj(m.nodeTitles([
  { id: 'a', role: { title: 'Reviewer' } }, { id: 'b', role: { title: 'Reviewer' } }, { id: 'c', role: { title: 'Reviewer' } },
]))
out.collides = asObj(m.nodeTitles([
  { id: 'a', role: { title: 'Reviewer' } }, { id: 'b', role: { title: 'Reviewer' } }, { id: 'c', role: { title: 'Reviewer 2' } },
]))
out.named = asObj(m.nodeTitles([
  { id: 'qwen3_0_6b', agent_ref: 'qwen3_0_6b' }, { id: 'qwen3_0_6b2', agent_ref: 'qwen3_0_6b' }, { id: 'drafts', agent_ref: 'qwen3_0_6b' }, { id: 'qwen3_0_6b_check', agent_ref: 'qwen3_0_6b' },
], [{ id: 'qwen3_0_6b', name: 'Qwen3 0.6B' }]))
out.order = [...m.nodeTitles([{ id: 'z', role: { title: 'Z' } }, { id: 'a', role: { title: 'A' } }], []).keys()]
out.odd = [asObj(m.nodeTitles(undefined)), asObj(m.nodeTitles(null)), asObj(m.nodeTitles([null, { id: 3 }, {}, { id: 'ok' }])), asObj(m.nodeTitles([{ id: 'ok' }], 'not a list'))]
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("node-titles") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_a_node_is_named_by_its_role_title_or_its_id_in_plain_words(result):
    assert result["plain"] == {"writer": "Writer", "debater_a": "Debater A", "n_7f3a": "Codex"}


def test_an_id_made_from_the_agents_name_reads_as_that_name(result):
    """id 는 이름의 점과 대소문자를 잃는다 - 내 모델의 에이전트(`Qwen3 0.6B`)가 `Qwen3 0 6b` 로 보였다. 사람이 지은 id 는 그대로 따른다."""
    assert result["named"] == {"qwen3_0_6b": "Qwen3 0.6B", "qwen3_0_6b2": "Qwen3 0.6B 2", "drafts": "Drafts", "qwen3_0_6b_check": "Qwen3 0 6b Check"}


def test_repeated_titles_get_numbers_from_the_second_node(result):
    assert result["repeats"] == {"a": "Reviewer", "b": "Reviewer 2", "c": "Reviewer 3"}


def test_a_number_never_takes_the_real_name_of_another_node(result):
    assert result["collides"] == {"a": "Reviewer", "b": "Reviewer 3", "c": "Reviewer 2"}


def test_the_order_is_the_node_order(result):
    assert result["order"] == ["z", "a"]


def test_odd_input_gives_what_it_can_without_throwing(result):
    assert result["odd"] == [{}, {}, {"ok": "Ok"}, {"ok": "Ok"}]
