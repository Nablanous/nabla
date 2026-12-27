"""한 머리 문법(`backend/frontmatter.py`, K1a 설계 §2.2 · §2.6) — 읽기는 예외 없이 문제 코드로, 쓰기는 정규형으로."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from backend import frontmatter

from _paths import REPO_ROOT

ROOT = REPO_ROOT


def test_reads_one_line_scalars_and_keeps_the_body_byte_for_byte():
    body = "# Skill: 수치 검산\n\n## 수행할 업무\n\n  들여쓴 줄 · 끝 공백   \n\n---\n가짜: 머리\n---\n"
    doc = frontmatter.read("---\nname: numerical_check\ndescription: Check the numbers\ntools: 없음\n---\n" + body)
    assert doc.has_head
    assert doc.head == {"name": "numerical_check", "description": "Check the numbers", "tools": "없음"}
    assert list(doc.head) == ["name", "description", "tools"]
    assert doc.body == body
    assert doc.problems == ()


def test_quotes_are_unwrapped_and_yaml_ambiguous_plain_values_are_noted():
    doc = frontmatter.read("---\n"
                           "a: 'it''s fine'\n"
                           "b: \"plain inside\"\n"
                           "c: [not, a, list]\n"
                           "d: x: y\n"
                           "e: value # comment\n"
                           "f: \"has \\n escape\"\n"
                           "---\nbody")
    assert doc.head["a"] == "it's fine"
    assert doc.head["b"] == "plain inside"
    assert doc.head["c"] == "[not, a, list]"           # 글자 그대로 받되
    assert doc.head["d"] == "x: y"
    assert doc.head["e"] == "value # comment"
    assert "f" not in doc.head                         # 역슬래시는 칸이 되지 않는다
    assert "unsafe_plain" in doc.problems              # YAML(Obsidian)이 다르게 읽는 꼴은 적는다
    assert "unsupported_escape" in doc.problems
    assert doc.problems.count("unsafe_plain") == 1     # 한 번씩


def test_nested_lines_lists_and_bad_keys_are_problems_not_head_fields():
    doc = frontmatter.read("---\n"
                           "name: ok\n"
                           "tags:\n"
                           "  - one\n"
                           "- two\n"
                           "Description: capital key\n"
                           "allowed-tools: hyphen key\n"
                           "no colon here\n"
                           "url:http://x\n"
                           "# a comment line\n"
                           "\n"
                           "---\nbody")
    assert doc.head == {"name": "ok", "tags": ""}
    assert set(doc.problems) == {"nested_value", "bad_key", "bad_line"}


def test_duplicate_keys_are_noted_and_the_last_value_wins():
    doc = frontmatter.read("---\nname: first\nname: second\n---\n")
    assert doc.head == {"name": "second"}
    assert doc.problems == ("duplicate_key",)


def test_bom_and_crlf_are_normalized_and_noted():
    doc = frontmatter.read("\ufeff---\r\nname: x\r\n---\r\n# Skill: X\r\nline\rmore\r\n")
    assert doc.has_head and doc.head == {"name": "x"}
    assert doc.body == "# Skill: X\nline\nmore\n"
    assert doc.problems == ("bom", "crlf")


def test_an_unclosed_head_means_no_head():
    text = "---\nname: x\n" + "".join(f"k{i}: v\n" for i in range(frontmatter.MAX_HEAD_LINES)) + "---\nbody\n"
    doc = frontmatter.read(text)                       # 64줄 안에 닫히지 않는다
    assert not doc.has_head and doc.head == {} and doc.body == text
    never = frontmatter.read("---\nname: x\nbody without a closing line\n")
    assert not never.has_head and never.body.startswith("---\nname: x")
    assert frontmatter.read(" ---\nname: x\n---\n").has_head is False      # 첫 줄이 정확히 `---` 일 때만
    assert frontmatter.read("").has_head is False
    assert frontmatter.read(None).body == ""           # type: ignore[arg-type] — 예외 없음


def test_a_body_that_imitates_a_head_stays_body():
    doc = frontmatter.read("# Skill: X\n\n---\nname: sneaky\n---\n")
    assert not doc.has_head and doc.head == {}
    both = frontmatter.read("---\nname: real\n---\n---\nname: sneaky\n---\n")
    assert both.head == {"name": "real"}               # 머리는 첫 블록 하나뿐
    assert both.body == "---\nname: sneaky\n---\n"


def test_render_then_read_round_trips():
    head = {"tools": "없음", "name": "x", "description": "It's a 'quoted' value: with a colon",
            "when_to_use": "true", "extra": "#hash first", "n": "1.5", "d": "2026-10-10", "u": "yes", "blank": ""}
    text = frontmatter.render(head, "# Skill: X\n\nbody\n\n\n", order=("name", "description", "when_to_use", "tools"))
    lines = text.split("\n")
    assert lines[:5] == ["---", "name: x", "description: 'It''s a ''quoted'' value: with a colon'",
                         "when_to_use: 'true'", "tools: 없음"]
    assert lines[5:10] == ["extra: '#hash first'", "n: '1.5'", "d: '2026-10-10'", "u: 'yes'", "blank: ''"]
    assert text.endswith("body\n") and not text.endswith("\n\n")     # 끝 줄바꿈 하나
    doc = frontmatter.read(text)
    assert doc.head == head and doc.problems == ()
    assert frontmatter.render(doc.head, doc.body, order=("name", "description", "when_to_use", "tools")) == text
    assert frontmatter.render({"name": "x"}, "") == "---\nname: x\n---\n"


@pytest.mark.parametrize("value", ["two\nlines", "carriage\rreturn", "tab\there", "nul\x00", "del\x7f"])
def test_render_refuses_newlines_and_control_characters_in_values(value):
    with pytest.raises(ValueError):
        frontmatter.render({"name": value}, "body")


def test_render_refuses_bad_keys_and_values_past_the_grammar_limit():
    with pytest.raises(ValueError):
        frontmatter.render({"Bad-Key": "x"}, "")
    with pytest.raises(ValueError):
        frontmatter.render({"name": "x" * (frontmatter.MAX_VALUE_CHARS + 1)}, "")
    with pytest.raises(ValueError):
        frontmatter.render({"name": 3}, "")           # type: ignore[dict-item]


@pytest.mark.parametrize("value", ["true", "False", "YES", "no", "On", "off", "y", "N", "null", "~", "12", "-3.5",
                                   "1e3", ".inf", "0x1F", "2026-10-10", "[a]", "{a}", "&a", "*a", "!a", "|", ">",
                                   "%a", "@a", "`a`", "- a", "? a", "a: b", "a #b", "'q'", "\"q\"", " lead", "trail "])
def test_render_quotes_values_yaml_would_read_as_another_type(value):
    line = frontmatter.render({"v": value}, "").split("\n")[1]
    assert line.startswith("v: '")
    assert frontmatter.read(frontmatter.render({"v": value}, "")).head == {"v": value}


@pytest.mark.parametrize("value", ["plain words", "없음", "web search, code run", "https://example.com/x", "v1.2 build"])
def test_render_leaves_plain_strings_unquoted(value):
    assert frontmatter.render({"v": value}, "").split("\n")[1] == f"v: {value}"


def test_the_reader_imports_only_the_standard_library():
    tree = ast.parse((ROOT / "backend" / "frontmatter.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import"
            imported.add((node.module or "").split(".")[0])
    imported.discard("__future__")
    assert imported and imported <= set(sys.stdlib_module_names), imported - set(sys.stdlib_module_names)
