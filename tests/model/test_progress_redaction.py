"""Known synthetic invocation values must not leak across progress pieces."""
import json
from urllib.parse import quote

import pytest

from backend.executor.adapters.progress_redaction import ProgressRedactor


VALUE = "synthetic/private-\"value\\with spaces"


ESCAPED = json.dumps(VALUE, ensure_ascii=False)[1:-1]


@pytest.mark.parametrize("form", [VALUE, ESCAPED, json.dumps(ESCAPED, ensure_ascii=False)[1:-1],
                                  ESCAPED.replace("/", "\\/"), quote(VALUE, safe="")])
def test_every_split_withholds_the_sensitive_prefix_until_it_can_be_redacted(form):
    for split in range(1, len(form)):
        redactor = ProgressRedactor([VALUE])
        first = redactor.feed("Before: " + form[:split])
        assert first == "Before: "
        second = redactor.feed(form[split:] + " after.", complete=True)
        assert first + second == "Before: <secret> after."
        assert form not in first + second


def test_a_cumulative_snapshot_never_publishes_an_unfinished_sensitive_value():
    redactor = ProgressRedactor([VALUE])
    assert redactor.snapshot("Before: " + VALUE[:12]) == "Before: "
    assert redactor.snapshot("Before: " + VALUE + " after.") == "Before: <secret> after."
    assert redactor.snapshot("Before: " + VALUE[:12], complete=True) == "Before: <secret>"


def test_plain_text_and_literal_chunk_whitespace_are_preserved():
    redactor = ProgressRedactor([])
    assert redactor.feed("Read ") + redactor.feed("this\n\nthen continue", complete=True) == "Read this\n\nthen continue"
    assert redactor.snapshot("  literal\n\ncontent  ") == "  literal\n\ncontent  "


def test_a_prefix_that_turns_out_to_be_ordinary_text_is_released():
    redactor = ProgressRedactor([VALUE])
    assert redactor.feed("synthe") == ""
    assert redactor.feed("sis is ordinary.", complete=True) == "synthesis is ordinary."


def test_each_feed_has_its_own_pending_state_and_repr_has_no_values():
    first, second = ProgressRedactor([VALUE]), ProgressRedactor([VALUE])
    assert first.feed(VALUE[:7]) == ""
    assert second.feed("An independent block.", complete=True) == "An independent block."
    assert first.feed(VALUE[7:], complete=True) == "<secret>"
    assert VALUE not in repr(first)
