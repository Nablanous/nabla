"""추론 모델이 답을 reasoning_content 에만 넣는 경우 — 어댑터가 그걸 본문으로 받아야 한다."""
from backend.executor.adapters.openai_compat import _content_of


def test_falls_back_to_reasoning_content_when_content_empty():
    # 실측 형태(2026-08-03 deepseek-v4-flash)
    msg = {"role": "assistant", "content": "", "reasoning_content": '{\n  "ops": []\n}'}
    assert _content_of(msg) == '{\n  "ops": []\n}'


def test_content_wins_when_present():
    """추론 본문은 답이 아니라 사고 과정 — 본문이 있으면 절대 섞지 않는다."""
    msg = {"content": '{"ops":[]}', "reasoning_content": "음... 아마도 이걸 지워야 하나"}
    assert _content_of(msg) == '{"ops":[]}'


def test_both_empty_is_still_empty():
    assert _content_of({"content": "", "reasoning_content": ""}) == ""
    assert _content_of({}) == ""
