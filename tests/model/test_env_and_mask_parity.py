"""`.env` 파서 3곳(`env.load_env` · `api_keys._parse`/`_read` · `credentials._parse`/`_read`)과
비밀 마스킹 2곳(`api_keys._mask` · `credentials.mask`)의 동작 고정 시험.

통합 전후로 모든 호출자가 따옴표 · `export` 접두 · 주석 · CRLF · BOM · 중복 키 · 오류 복구 · 마스킹 경계값에서
글자 하나까지 같은 결과를 내는지 표 구동(table-driven)으로 잠근다. 실제 비밀값은 절대 읽거나 쓰지 않고 합성 픽스처만 쓴다.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend import api_keys, credentials
from backend import env as nabla_env


PARSE_CASES = [
    pytest.param(
        "BASIC_KEY=synthetic-basic-value\n",
        {"BASIC_KEY": "synthetic-basic-value"},
        id="basic-key-value",
    ),
    pytest.param(
        "  SPACED_KEY \t = \t synthetic-spaced-value  \n",
        {"SPACED_KEY": "synthetic-spaced-value"},
        id="surrounding-whitespace",
    ),
    pytest.param(
        'DOUBLE_QUOTED="synthetic-double-quoted"\n'
        "SINGLE_QUOTED='synthetic-single-quoted'\n"
        "DOUBLE_THEN_SINGLE=\"'synthetic-both-stripped'\"\n"
        "SINGLE_THEN_DOUBLE='\"synthetic-inner-double-kept\"'\n"
        'QUOTED_INNER_SPACE="  kept-inner-spaces  "\n',
        {
            "DOUBLE_QUOTED": "synthetic-double-quoted",
            "SINGLE_QUOTED": "synthetic-single-quoted",
            "DOUBLE_THEN_SINGLE": "synthetic-both-stripped",
            "SINGLE_THEN_DOUBLE": '"synthetic-inner-double-kept"',
            "QUOTED_INNER_SPACE": "  kept-inner-spaces  ",
        },
        id="quotes-and-strip-order",
    ),
    pytest.param(
        "export EXPORT_PREFIXED=synthetic-export\n"
        "PLAIN_AFTER_EXPORT=synthetic-plain\n",
        {
            "export EXPORT_PREFIXED": "synthetic-export",
            "PLAIN_AFTER_EXPORT": "synthetic-plain",
        },
        id="export-prefix-is-literal-part-of-key",
    ),
    pytest.param(
        "# full-line comment\n"
        "   # indented comment = ignored\n"
        "\n"
        "   \t  \n"
        "NO_EQUALS_SIGN\n"
        "=EMPTY_KEY_IGNORED\n"
        "   =WHITESPACE_EMPTY_KEY_IGNORED\n"
        "INLINE_HASH=synthetic-value # inline comment is kept\n"
        "EQUALS_IN_VAL=https://example.test/callback?a=1&b=2==\n"
        "EMPTY_VAL=\n"
        'EMPTY_QUOTED=""\n',
        {
            "INLINE_HASH": "synthetic-value # inline comment is kept",
            "EQUALS_IN_VAL": "https://example.test/callback?a=1&b=2==",
            "EMPTY_VAL": "",
            "EMPTY_QUOTED": "",
        },
        id="comments-blank-malformed-and-equals",
    ),
    pytest.param(
        "CRLF_ONE=synthetic-one\r\n"
        "CR_ONLY=synthetic-two\r"
        "LF_ONLY=synthetic-three\n"
        "UNICODE_SEP=synthetic-four\u2028NEXT_KEY=synthetic-five\r\n",
        {
            "CRLF_ONE": "synthetic-one",
            "CR_ONLY": "synthetic-two",
            "LF_ONLY": "synthetic-three",
            "UNICODE_SEP": "synthetic-four",
            "NEXT_KEY": "synthetic-five",
        },
        id="crlf-cr-lf-and-splitlines-separators",
    ),
    pytest.param(
        "\ufeffBOM_FIRST_KEY=synthetic-bom\n"
        "AFTER_BOM_KEY=synthetic-after-bom\n",
        {
            "\ufeffBOM_FIRST_KEY": "synthetic-bom",
            "AFTER_BOM_KEY": "synthetic-after-bom",
        },
        id="utf8-bom-preserved-on-first-key",
    ),
]


@pytest.mark.parametrize("raw_text,expected", PARSE_CASES)
def test_dotenv_parsers_and_readers_match_across_all_three_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_text: str, expected: dict[str, str]
):
    # 1) 문자열 파서(`api_keys._parse` · `credentials._parse`)
    assert api_keys._parse(raw_text) == expected
    assert credentials._parse(raw_text) == expected

    # 2) 파일 리더(`api_keys._read` · `credentials._read`) — 개행 번역을 막아 CRLF/CR 바이트를 그대로 둔다.
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_bytes(raw_text.encode("utf-8"))
    monkeypatch.setattr(api_keys, "env_path", lambda: dotenv_file)
    assert api_keys._read() == expected
    assert credentials._read(dotenv_file) == expected

    # 3) `env.load_env` — 같은 파일에서 같은 키·값을 `os.environ` 에 올리고 `mark_nabla` 로 표시한다.
    monkeypatch.setattr(nabla_env, "_loaded", False)
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    for k in expected:
        monkeypatch.setenv(k, "placeholder")
        monkeypatch.delenv(k, raising=False)
    nabla_env.load_env(tmp_path)
    for k, v in expected.items():
        assert os.environ.get(k) == v
        assert nabla_env.is_nabla_env(k)


def test_duplicate_keys_preserve_each_callers_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """중복 키가 있을 때 `_parse`/`_read` 는 마지막 줄이 이기고, `load_env` 는 첫 줄(또는 기존 `os.environ`)이 이긴다."""
    raw = (
        "SYNTHETIC_DUP_KEY=first-value\n"
        "SYNTHETIC_DUP_KEY=second-value\n"
        "SYNTHETIC_SHELL_KEY=from-dotenv\n"
    )
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(api_keys, "env_path", lambda: dotenv_file)

    assert api_keys._parse(raw)["SYNTHETIC_DUP_KEY"] == "second-value"
    assert credentials._parse(raw)["SYNTHETIC_DUP_KEY"] == "second-value"
    assert api_keys._read()["SYNTHETIC_DUP_KEY"] == "second-value"
    assert credentials._read(dotenv_file)["SYNTHETIC_DUP_KEY"] == "second-value"

    monkeypatch.setattr(nabla_env, "_loaded", False)
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    monkeypatch.setenv("SYNTHETIC_DUP_KEY", "placeholder")
    monkeypatch.delenv("SYNTHETIC_DUP_KEY", raising=False)
    monkeypatch.setenv("SYNTHETIC_SHELL_KEY", "from-shell")
    nabla_env.load_env(tmp_path)
    assert os.environ["SYNTHETIC_DUP_KEY"] == "first-value"
    assert os.environ["SYNTHETIC_SHELL_KEY"] == "from-shell"
    assert nabla_env.is_nabla_env("SYNTHETIC_DUP_KEY")
    assert not nabla_env.is_nabla_env("SYNTHETIC_SHELL_KEY")


@pytest.mark.parametrize("bad_mode", ["missing", "directory", "invalid_utf8"])
def test_unreadable_or_missing_dotenv_is_a_safe_noop_everywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_mode: str
):
    target = tmp_path / ".env"
    if bad_mode == "directory":
        target.mkdir()
    elif bad_mode == "invalid_utf8":
        target.write_bytes(b"\xff\xfeSYNTHETIC_BAD=1\n")

    monkeypatch.setattr(api_keys, "env_path", lambda: target)
    assert api_keys._read() == {}
    assert credentials._read(target) == {}

    monkeypatch.setattr(nabla_env, "_loaded", False)
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    nabla_env.load_env(tmp_path)
    assert "SYNTHETIC_BAD" not in os.environ
    assert nabla_env._NABLA_NAMES == set()


MASK_CASES = [
    pytest.param("", "••••••••", id="empty"),
    pytest.param("   \t\n  ", "••••••••", id="whitespace-only"),
    pytest.param("a", "••••••••", id="len-1"),
    pytest.param("abcd", "••••••••", id="len-4"),
    pytest.param("12345678", "••••••••", id="len-8-boundary"),
    pytest.param("  12345678  ", "••••••••", id="len-8-with-outer-spaces"),
    pytest.param("123456789", "••••••••6789", id="len-9-boundary"),
    pytest.param("  123456789  ", "••••••••6789", id="len-9-with-outer-spaces"),
    pytest.param("sk-synthetic-secret-xyz9876", "••••••••9876", id="typical-key"),
    pytest.param("  sk-synthetic-secret-xyz9876\n", "••••••••9876", id="typical-key-with-trailing-newline"),
]


@pytest.mark.parametrize("raw_value,expected_masked", MASK_CASES)
def test_secret_mask_helpers_match_on_all_boundary_lengths(raw_value: str, expected_masked: str):
    assert api_keys._mask(raw_value) == expected_masked
    assert credentials.mask(raw_value) == expected_masked


@pytest.mark.parametrize(
    "raw_value,expected_masked",
    [
        ("short123", "••••••••"),
        ("123456789", "••••••••6789"),
        ("  sk-synthetic-long-key-4321  ", "••••••••4321"),
    ],
)
def test_list_keys_and_credentials_status_produce_identical_masks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_value: str, expected_masked: str
):
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(f"XAI_API_KEY={raw_value}\n", encoding="utf-8")
    monkeypatch.setattr(api_keys, "env_path", lambda: dotenv_file)
    monkeypatch.setattr(api_keys, "slots", lambda: [{"env": "XAI_API_KEY", "label": "xAI", "purpose": None, "docs_url": None, "models": ["m"]}])
    monkeypatch.setattr(credentials, "store_path", lambda store: dotenv_file)
    monkeypatch.delenv("XAI_API_KEY", raising=False)

    key_row = api_keys.list_keys()[0]
    cred_row = credentials.status(credentials.STORE_NABLA, "XAI_API_KEY")
    assert key_row["masked"] == expected_masked
    assert cred_row["masked"] == expected_masked


def test_consolidated_helpers_share_single_implementation():
    assert api_keys._parse is nabla_env.parse_dotenv
    assert credentials._parse is nabla_env.parse_dotenv
    assert credentials._read is nabla_env.read_dotenv
    assert api_keys._mask is nabla_env.mask_secret
    assert credentials.mask is nabla_env.mask_secret

