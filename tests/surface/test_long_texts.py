"""긴 글 하나가 앱을 멈추지 않는다.

백엔드는 한 프로세스라, 글 하나를 읽는 데 오래 걸리면 그동안 화면의 다른 요청이 모두 기다린다. 정규식이 자리마다 뒤쪽을 끝까지 다시 읽으면 글 길이의
제곱으로 느려지고, 같은 글을 나누는 방법이 여럿이면 구분 글자 하나마다 몇 배씩 느려진다. 아래 글은 모두 그런 자리에서 10초를 넘기던 것이다.
"""
import time

import pytest

from backend import account_dependencies, agent_profiles, agent_specs, api_errors, assignment, chat_engine, pc_home, private_text
from backend.memory import capture, curator, models

K = 1024


def _parse(text):
    with pytest.raises(curator.Unparsable):
        curator.parse(text)


@pytest.mark.parametrize("read, text", [
    # 닫는 대괄호가 없는 기억의 머리말 - 쉼표 하나마다 네 배 가까이 느려졌다
    pytest.param(models.echo_normalize, "[Confirmed: " + ", ".join(["done"] * 17) + " today", id="memory-open-bracket"),
    pytest.param(lambda text: models.Echo(text).near(models.echo_normalize(text + "s")), "a" * 100 * K + " server", id="memory-one-long-word"),
    pytest.param(capture.result_text, "# a" + " " * 100 * K + "b", id="memory-heading"),
    pytest.param(_parse, "```json\n" + "\n" * 200 * K + "x", id="memory-curator-answer"),
    # 진행 표시처럼 마침표가 이어진 오류 출력
    pytest.param(api_errors.redact_multiline_text, "." * 50 * K + " 100%", id="error-dots"),
    pytest.param(chat_engine.redact_secrets, "token" * 20 * K + " =", id="chat-key-names"),
    pytest.param(pc_home.looks_sensitive, "http://!:!" * 20 * K, id="handover-links"),
    # `@` 가 없는 긴 낱말에서 메일 주소 찾기
    pytest.param(private_text.email_spans, "a" * 200 * K, id="mail-screens"),
    pytest.param(agent_profiles._EMAIL_RE.search, "a" * 200 * K, id="mail-agent-cards"),
    pytest.param(agent_specs._EMAIL_RE.search, "a" * 200 * K, id="mail-agent-files"),
    pytest.param(account_dependencies._EMAIL_RE.search, "a" * 200 * K, id="mail-accounts"),
    pytest.param(assignment._EMAIL_RE.search, "a" * 200 * K, id="mail-assignments"),
])
def test_a_long_text_is_read_in_a_moment(read, text):
    begun = time.process_time()
    read(text)
    assert time.process_time() - begun < 5


def test_long_model_names_and_korean_words_keep_their_meaning():
    from backend import model_catalog, model_tasks, single
    from backend.memory import korean

    spaces = " " * (100 * K)
    assert model_tasks._trailing_group("Model" + spaces + "(High)") == ("Model", "High")
    assert model_tasks._trailing_group("(" * (100 * K)) is None
    assert model_tasks._trailing_group("A (B) (C (D) ") == ("A (B)", "C (D")
    assert single.split_effort_suffix("A" + spaces + "(Medium)") == ("A", "medium")
    assert single.split_effort_suffix("A" + spaces) == ("A" + spaces, None)
    assert model_catalog.runs_grok({"interface": "cli", "command": "a" * (100 * K) + "\\Grok.EXE"})
    assert korean._WORD.fullmatch("10시") and not korean._WORD.fullmatch("시10")
    assert not korean._WORD.fullmatch("0" * (100 * K))
