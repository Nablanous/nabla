"""Runtime 몰(R01·R05·R07·R08·R09·R12) Python 소스 쪽 기술 문구 제거·원문 보존 회귀 시험."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest

from backend import api_errors, agent_logout, chat_engine_supervisor, harness_probe, native_apps, worktree_setup
from backend.executor import failure as exec_failure
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.harness_inventory import context as inv_context
from backend.terminal import session as term_session


# ── 공통 경계 (R12) ──────────────────────────────────────────────────────────
def test_fixed_messages_are_selected_without_rendering_the_exception():
    class Unprintable(Exception):
        def __str__(self):
            raise AssertionError("The exception itself must stay private")

    choice = "This account is not connected."
    assert api_errors.known_detail(Unprintable(choice), choice, fallback="Try again.") == choice
    assert api_errors.known_detail(Unprintable("internal reason"), choice, fallback="Try again.") == "Try again."


def test_our_own_refusals_keep_their_words_and_recovery_fields():
    """우리가 지은 거절 문장은 짧든 길든, `token` 같은 낱말이 있든 그대로 낸다 - 기술 원문을 가리는 거름은 남의 예외에만 건다."""
    from backend import pa_wake, spend_gate
    from backend.memory import api as memory_api
    from backend.memory.models import MemoryConflict, MemoryLocked

    for detail in ("This OAuth token is no longer active", "Read it again, then send your change with the new version. " * 6):
        denied = spend_gate.SpendError(409, "reservation_differs", detail, reserved_usd_milli=42).body()
        assert denied == {"detail": detail, "code": "reservation_differs", "reserved_usd_milli": 42}
        wake = pa_wake.Refused(403, "forbidden", detail, reason="host_not_allowed").body()
        assert wake == {"detail": detail, "code": "forbidden", "reason": "host_not_allowed"}
        conflict = memory_api.conflict_response(MemoryConflict(detail, current_version=4))
        assert conflict.status_code == 409 and json.loads(conflict.body) == {"detail": detail, "current_version": 4}
        locked = memory_api.locked_response(MemoryLocked(detail))
        assert locked.status_code == 403 and json.loads(locked.body) == {"detail": detail, "code": "locked"}


def test_an_error_that_is_not_ours_keeps_its_reason_in_the_log(caplog):
    class Ours(Exception):
        detail = "This account is not connected."

    assert api_errors.own_detail(Ours("internal reason"), fallback="Try again.") == "This account is not connected."
    with caplog.at_level(logging.WARNING):
        assert api_errors.own_detail(OSError("private diagnostic, password=hunter2-secret"), fallback="Try again.", context="model test") == "Try again."
    assert "model test failed (OSError): private diagnostic" in caplog.text and "hunter2-secret" not in caplog.text


def test_safe_api_detail_keeps_domain_copy_and_sanitizes_technical_strings(caplog):
    log = logging.getLogger("test.api_errors")
    assert api_errors.safe_api_detail(
        ValueError("Project name is required"),
        fallback="Could not save the project.",
        logger=log,
        context="project_save",
    ) == "Project name is required"

    # 일반 HTTPS URL 과 일반 영어 슬래시 표현(문장 끝 마침표 포함)은 경로로 오인하지 않고 보존한다.
    for safe_copy in (
        "See https://docs.nabla.dev/setup for details.",
        "Read/write access is required.",
        "Read/write.",
        "Choose yes/no to continue.",
        "Choose yes/no.",
    ):
        assert api_errors.safe_api_detail(
            ValueError(safe_copy),
            fallback="Could not save the project.",
            logger=log,
            context="project_docs",
        ) == safe_copy

    # 단독 쿠키(구분 문자 포함) · sid · JSON set-cookie 배열 · Basic 인증 예외는 응답과 로그 양쪽에서 가린다.
    for raw, secret in (
        ("Cookie: nabla_session=opaque-cookie-123}after-brace-123", "after-brace-123"),
        ('Set-Cookie: "sid=quoted-cookie-456"}trailing-456', "trailing-456"),
        ("sid=opaque-sid-789", "opaque-sid-789"),
        ('{"sid": "before\'after-quote-101"}', "after-quote-101"),
        ('{"set-cookie": ["a=arr]after-bracket-202", "b=2"]}', "after-bracket-202"),
        ("Authorization: Basic syntheticBasicAuth303=", "syntheticBasicAuth303="),
        (
            "Upload failed: https://storage.example.com/file.bin?Expires=1700&signature=signed-secret-404",
            "signed-secret-404",
        ),
        ('{"cookie": "truncated-backslash-secret-505\\', "truncated-backslash-secret-505"),
        ('token="first second-secret-901', "second-secret-901"),
        ("api_key='alpha beta-secret-902", "beta-secret-902"),
        ('passwd="one two-secret-903\\', "two-secret-903"),
        ('--token "cli first second-secret-907', "second-secret-907"),
        ('token="sample head\\\nSYNTHETIC_TAIL_910', "SYNTHETIC_TAIL_910"),
        ('--api-key "cli head\\\nSYNTHETIC_TAIL_911', "SYNTHETIC_TAIL_911"),
        ('{"cookie": "json head\\\nSYNTHETIC_TAIL_912', "SYNTHETIC_TAIL_912"),
        ('{"token": {"value": "SYNTHETIC_PY_NESTED_913"}}', "SYNTHETIC_PY_NESTED_913"),
        (
            '{"payload": "{\\"token\\":{\\"value\\":\\"SYNTHETIC_PY_SERIALIZED_914\\"}}"}',
            "SYNTHETIC_PY_SERIALIZED_914",
        ),
        (
            r'{\"token\": \"SYNTHETIC_PY_BARE_SCALAR_917\"}',
            "SYNTHETIC_PY_BARE_SCALAR_917",
        ),
        (
            r'{\"token\": {\"value\": \"SYNTHETIC_PY_BARE_915\"}}',
            "SYNTHETIC_PY_BARE_915",
        ),
        (
            r'{\"token\": {\"value\": \"} SYNTHETIC_PY_BARE_BRACE_916\"}}',
            "SYNTHETIC_PY_BARE_BRACE_916",
        ),
        (
            'tok\x1b[31men="SYNTHETIC_PY_ANSI_918"',
            "SYNTHETIC_PY_ANSI_918",
        ),
        (
            'tok\x1b[38:2::255:0:0men="SYNTHETIC_PY_ANSI_COLON_919"',
            "SYNTHETIC_PY_ANSI_COLON_919",
        ),
        (
            'tok\x1b[38:2::255:0:' + "0" * 80 + 'men="SYNTHETIC_PY_LONG_CSI_925"',
            "SYNTHETIC_PY_LONG_CSI_925",
        ),
        (
            '{"cookies":"SYNTHETIC_PY_COOKIES_920"}',
            "SYNTHETIC_PY_COOKIES_920",
        ),
        (
            r'{\"token\": 432109876543210}',
            "432109876543210",
        ),
        (
            '{"token": 432109876543211}',
            "432109876543211",
        ),
        (
            '{"token":\n"SYNTHETIC_PY_SPLIT_LINE_922"}',
            "SYNTHETIC_PY_SPLIT_LINE_922",
        ),
        (
            r'{\"token\":' + "\n" + r'\"SYNTHETIC_PY_SPLIT_ESCAPED_923\"}',
            "SYNTHETIC_PY_SPLIT_ESCAPED_923",
        ),
        (
            "token=abc}SYNTHETIC_PY_BRACE_TAIL_924",
            "SYNTHETIC_PY_BRACE_TAIL_924",
        ),
        (
            'tok\u009b31men="SYNTHETIC_PY_C1_CSI_926"',
            "SYNTHETIC_PY_C1_CSI_926",
        ),
        (
            'tok\u009d0;title\u009cen="SYNTHETIC_PY_C1_OSC_927"',
            "SYNTHETIC_PY_C1_OSC_927",
        ),
        (
            r'{"tok\u0065n":"SYNTHETIC_PY_UNICODE_KEY_928"}',
            "SYNTHETIC_PY_UNICODE_KEY_928",
        ),
        (
            r'{\"tok\\u0065n\":\"SYNTHETIC_PY_ESCAPED_UNICODE_KEY_929\"}',
            "SYNTHETIC_PY_ESCAPED_UNICODE_KEY_929",
        ),
        (
            r'{"payload":"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_PY_UNICODE_PAYLOAD_930\u0022\u007d"}',
            "SYNTHETIC_PY_UNICODE_PAYLOAD_930",
        ),
        (
            r'{\"payload\":\"\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_PY_DOUBLE_ESCAPED_UNICODE_931\\u0022\\u007d\"}',
            "SYNTHETIC_PY_DOUBLE_ESCAPED_UNICODE_931",
        ),
        (
            r'{\"payload\":\"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_PY_SINGLE_ESCAPED_UNICODE_932\u0022\u007d\"}',
            "SYNTHETIC_PY_SINGLE_ESCAPED_UNICODE_932",
        ),
        (
            r'{"log":"{\"payload\":\"\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_PY_NESTED_UNICODE_933\\u0022\\u007d\"}"}',
            "SYNTHETIC_PY_NESTED_UNICODE_933",
        ),
        (
            r'{"log":"{\"token\":\"SYNTHETIC_PY_MIXED_FIRST_938\"}"}'
            + "\n"
            + r"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_PY_MIXED_SECOND_938\u0022\u007d",
            "SYNTHETIC_PY_MIXED_SECOND_938",
        ),
        (
            r"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_PY_MIXED_BEFORE_939\u0022\u007d"
            + "\n"
            + r'{"log":"{\"token\":\"SYNTHETIC_PY_MIXED_AFTER_939\"}"}',
            "SYNTHETIC_PY_MIXED_BEFORE_939",
        ),
        (
            r'\u007b\u0022token\u0022\u003a "SYNTHETIC_PY_OUTER_940 {\"x\": \"y\"}" \u007d',
            "SYNTHETIC_PY_OUTER_940",
        ),
        (
            r'\u007b\u0022token\u0022\u003a "{\"token\":\"SYNTHETIC_PY_INNER_941\",\"extra\":\"SYNTHETIC_PY_OUTER_941\"}" \u007d',
            "SYNTHETIC_PY_OUTER_941",
        ),
        (
            r'\u007b\u0022token\u0022\u003a \u007b"note":"SYNTHETIC_PY_BODY_942 \u0022 \u007d SYNTHETIC_PY_CONT_942" \u007d\u007d',
            "SYNTHETIC_PY_CONT_942",
        ),
        (
            r'{"token": \u007b"note":"head \u0022 \u007d"' + "\nSYNTHETIC_PY_MIXED_OBJ_943\n" + r"\u007d",
            "SYNTHETIC_PY_MIXED_OBJ_943",
        ),
        (
            r'{"token": \u0022SYNTHETIC_PY_SPACE_HEAD_944 SYNTHETIC_PY_SPACE_TAIL_944\u0022}',
            "SYNTHETIC_PY_SPACE_TAIL_944",
        ),
        (
            '{"token":"head\n\\u0022\nSYNTHETIC_PY_MULTILINE_LITERAL_945"}',
            "SYNTHETIC_PY_MULTILINE_LITERAL_945",
        ),
        (
            'token="head\n\\u0022\nSYNTHETIC_PY_KV_MULTILINE_946"',
            "SYNTHETIC_PY_KV_MULTILINE_946",
        ),
        (
            '{"token":[\\u0022head]\nSYNTHETIC_PY_ARR_STRUCT_QUOTE_947\n\\u0022]}',
            "SYNTHETIC_PY_ARR_STRUCT_QUOTE_947",
        ),
        (
            '\\u007b\\u0022token\\u0022\\u003a \\u007b"note":"head\n\\u0022 \\u007d"\nSYNTHETIC_PY_MULTILINE_IN_STRUCT_OBJ_948\n\\u007d\\u007d',
            "SYNTHETIC_PY_MULTILINE_IN_STRUCT_OBJ_948",
        ),
        (
            '\\u007b\\u0022token\\u0022\\u003a "head\n\\u0022\nSYNTHETIC_PY_UNCLOSED_MULTILINE_949',
            "SYNTHETIC_PY_UNCLOSED_MULTILINE_949",
        ),
        (
            'info: "broken\n\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_PY_AFTER_BROKEN_QUOTE_950\\u0022\\u007d\ninfo: "ok"',
            "SYNTHETIC_PY_AFTER_BROKEN_QUOTE_950",
        ),
        (
            '{"note":"line1\n\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_PY_MULTILINE_EMBEDDED_951\\u0022\\u007d\nline3"}',
            "SYNTHETIC_PY_MULTILINE_EMBEDDED_951",
        ),
        (
            '{"token"\\u003a[\\u005d\nSYNTHETIC_PY_ARR_ESCAPED_CLOSE_952\n]}',
            "SYNTHETIC_PY_ARR_ESCAPED_CLOSE_952",
        ),
        (
            '{"token"\\u003a{\\u007d\nSYNTHETIC_PY_OBJ_ESCAPED_CLOSE_953\n}}',
            "SYNTHETIC_PY_OBJ_ESCAPED_CLOSE_953",
        ),
        (
            '\\u007b\\u0022token\\u0022\\u003a[\\u005d\nSYNTHETIC_PY_MIXED_ARR_CLOSE_954\n]\\u007d',
            "SYNTHETIC_PY_MIXED_ARR_CLOSE_954",
        ),
        (
            '{"token"\\u003a \'head \\u0027 SYNTHETIC_PY_SINGLE_QUOTE_ESC_955\'}',
            "SYNTHETIC_PY_SINGLE_QUOTE_ESC_955",
        ),
        (
            '{"token"\\u003a[\\u0022head\\u005d\nSYNTHETIC_PY_ARR_STRUCT_STR_956\n\\u0022]}',
            "SYNTHETIC_PY_ARR_STRUCT_STR_956",
        ),
        (
            r"""note='{"token"\u003a"SYNTHETIC_PY_SINGLE_EMBEDDED_957"}'""",
            "SYNTHETIC_PY_SINGLE_EMBEDDED_957",
        ),
        (
            r"""note\u003d'{"token"\u003a"SYNTHETIC_PY_ESC_EQ_SINGLE_958"}'""",
            "SYNTHETIC_PY_ESC_EQ_SINGLE_958",
        ),
        (
            r"""note='{"token"\u003a"head \u0022 SYNTHETIC_PY_SINGLE_INNER_QUOTE_959"}'""",
            "SYNTHETIC_PY_SINGLE_INNER_QUOTE_959",
        ),
        (
            r"""{"token"\u{00000000000000003a}'head \u0027 SYNTHETIC_PY_LONG_ZERO_SINGLE_960'}""",
            "SYNTHETIC_PY_LONG_ZERO_SINGLE_960",
        ),
        (
            '{"token"\\u003a[\'head \\u0027 ]\'\nSYNTHETIC_PY_ARR_SINGLE_QUOTE_961\n]}',
            "SYNTHETIC_PY_ARR_SINGLE_QUOTE_961",
        ),
        (
            r"""{"token"\u003a 'SYNTHETIC_PY_OUTER_SINGLE_962 \u0027 {"secret"\u003a "SYNTHETIC_PY_INNER_SINGLE_962"} TAIL_962'}""",
            "TAIL_962",
        ),
        (
            r"""note=\u0027{\u0022token\u0022:'SYNTHETIC_PY_ESC_SINGLE_WRAP_963'}\u0027""",
            "SYNTHETIC_PY_ESC_SINGLE_WRAP_963",
        ),
        (
            r"""note=\u0027{"token"\u003a'head \u0027 SYNTHETIC_PY_ESC_SINGLE_INNER_964'}\u0027""",
            "SYNTHETIC_PY_ESC_SINGLE_INNER_964",
        ),
        (
            r"""note=\u0027{"token"\u003a[\u005d""" + "\nSYNTHETIC_PY_ESC_SINGLE_ARR_965\n" + r""" ]}\u0027""",
            "SYNTHETIC_PY_ESC_SINGLE_ARR_965",
        ),
        (
            r"""{"note": \u0027{\u0022token\u0022:'SYNTHETIC_PY_NESTED_ESC_SINGLE_966'}\u0027}""",
            "SYNTHETIC_PY_NESTED_ESC_SINGLE_966",
        ),
        (
            r"""note=\u0022{\u0027token\u0027:\u0027SYNTHETIC_PY_ESC_DOUBLE_WRAP_967\u0027}\u0022""",
            "SYNTHETIC_PY_ESC_DOUBLE_WRAP_967",
        ),
        (
            r"""note=\u0022{\u0027token\u0027\u003a'head \u0027 SYNTHETIC_PY_ESC_DOUBLE_INNER_968'}\u0022""",
            "SYNTHETIC_PY_ESC_DOUBLE_INNER_968",
        ),
        (
            r"""note='{"token"\u003a'SYNTHETIC_PY_UNESCAPED_SINGLE_969'}'""",
            "SYNTHETIC_PY_UNESCAPED_SINGLE_969",
        ),
        (
            r"""note='{"token"\u003a 'SYNTHETIC_PY_UNESCAPED_SINGLE_SP_970'}'""",
            "SYNTHETIC_PY_UNESCAPED_SINGLE_SP_970",
        ),
        (
            r"""{"note": '{"token"\u003a 'SYNTHETIC_PY_OBJ_SINGLE_SP_971'}'}""",
            "SYNTHETIC_PY_OBJ_SINGLE_SP_971",
        ),
        (
            r"""note="{"token"\u003a"head \u0022 SYNTHETIC_PY_UNESCAPED_DOUBLE_972"}" """,
            "SYNTHETIC_PY_UNESCAPED_DOUBLE_972",
        ),
        (
            r"""{"payload":"{\"token\":\"head \u0022 SYNTHETIC_PY_EMBEDDED_U0022_973\"}"}""",
            "SYNTHETIC_PY_EMBEDDED_U0022_973",
        ),
    ):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="test.api_errors"):
            sanitized = api_errors.safe_api_detail(
                ValueError(raw),
                fallback="Could not complete the project request.",
                logger=log,
                context="project_cookie",
            )
        assert sanitized == "Could not complete the project request."
        assert secret not in sanitized
        assert secret not in caplog.text
        assert "<redacted>" in caplog.text

    # 잘린 7비트·8비트 C1 제어 문자열(OSC/DCS 등)도 본문 없이 완전히 제거한다.
    for raw, secret in (
        ("\u009d0;SYNTHETIC_PY_TRUNC_C1_OSC_934", "SYNTHETIC_PY_TRUNC_C1_OSC_934"),
        ("\x1b]0;SYNTHETIC_PY_TRUNC_7BIT_OSC_935", "SYNTHETIC_PY_TRUNC_7BIT_OSC_935"),
        ("\x1bP0;SYNTHETIC_PY_TRUNC_DCS_936", "SYNTHETIC_PY_TRUNC_DCS_936"),
        ("\u009d0;SYNTHETIC_PY_OSC_THEN_CSI_937\x1b[31m", "SYNTHETIC_PY_OSC_THEN_CSI_937"),
    ):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="test.api_errors"):
            sanitized = api_errors.safe_api_detail(
                ValueError(raw),
                fallback="Could not complete the project request.",
                logger=log,
                context="project_ansi",
            )
        assert sanitized == "Could not complete the project request."
        assert secret not in sanitized
        assert secret not in caplog.text

    synthetic_ghp = "_".join(("ghp", "synthetic", "1234567890abcdef12345678901234"))
    with caplog.at_level(logging.WARNING, logger="test.api_errors"):
        detail = api_errors.safe_api_detail(
            RuntimeError(f"git exited with code 128: token={synthetic_ghp}"),
            fallback="Could not complete the project request.",
            logger=log,
            context="project_save",
        )
    assert detail == "Could not complete the project request."
    assert "exited with code" not in detail and "ghp_" not in detail
    assert "project_save" in caplog.text and "exited with code 128" in caplog.text
    assert synthetic_ghp not in caplog.text

    # 절대 POSIX 경로(단일 세그먼트 · 공백 · 이중 슬래시 · 루트 `/`)와 여러 줄 예외는 모두 차단하고 가린 로그만 남긴다(R12).
    for raw in (
        "/workspace/project/config\nsecond line",
        "failed reading /workspace/project/config",
        "/workspace",
        "cannot access /workspace",
        "/my workspace/project",
        "failed reading /my workspace/project",
        "//workspace/file",
        "failed reading //workspace/file",
        "/",
        "cannot write /",
        "path / is not writable",
        "worker PID 123 stopped with SIGTERM",
        "HTTP 503 Service Unavailable",
        "Worktree registry is unreadable; repair config/worktrees.json",
        r"Could not read config\worktrees.json",
        r"open config\credentials.txt",
        r"open config\worktrees",
        "open ./config/worktrees",
        "open ../secrets/keyfile",
        "Could not read apps/worktrees",
        "Cannot open customdir/worktrees",
        "Could not read `customdir/worktrees`",
        "See `customdir/worktrees` for details",
        "packages/server/dist failed",
        "Process exited with 9",
    ):
        with caplog.at_level(logging.WARNING, logger="test.api_errors"):
            sanitized = api_errors.safe_api_detail(
                ValueError(raw),
                fallback="Could not save the project.",
                logger=log,
                context="project_path",
            )
        assert sanitized == "Could not save the project."
        assert "/workspace" not in sanitized
        assert "/my workspace" not in sanitized
        assert "\n" not in sanitized


# ── R01: PTY exit_note & SessionError ────────────────────────────────────────
@pytest.mark.parametrize("code,expected_note", [
    (0, "Finished"),
    (1, "Ended with an error"),
    (137, "Ended with an error"),
    (None, "Ended"),
])
def test_r01_terminal_exit_note_is_human_and_preserves_exit_code_and_log(tmp_path, monkeypatch, caplog, code, expected_note):
    pty = SimpleNamespace(live=True, pid=None)
    pty.isalive = lambda: pty.live
    pty.terminate = lambda force=False: setattr(pty, "live", False)
    monkeypatch.setattr(term_session, "_spawn", lambda *a, **k: pty)
    monkeypatch.setattr(term_session.TerminalSession, "_pump", lambda self: None)

    term = term_session.TerminalSession(["fake-exe"], cwd=tmp_path, env={}).start()
    with caplog.at_level(logging.INFO, logger="nabla.terminal"):
        term._emit_exit(code)
    assert term.exit_note == expected_note
    assert "exited with code" not in (term.exit_note or "").lower()
    assert term.exitstatus == code
    assert term.info()["exit_code"] == code
    if code is not None and code != 0:
        assert f"exited with code {code}" in caplog.text
    else:
        assert f"exited (code={code})" in caplog.text
    term.close(wait=True)


def test_r01_terminal_session_start_errors_are_human_and_logged(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="nabla.terminal"):
        with pytest.raises(term_session.SessionError) as err:
            term_session.TerminalSession([], cwd=tmp_path, env={}).start()
    assert "argv" not in str(err.value).lower()
    assert "empty argv" in caplog.text


# ── R05: Chat engine supervisor ──────────────────────────────────────────────
def test_r05_not_ready_message_hides_exit_code_while_preserving_structured_field():
    sup = chat_engine_supervisor.Supervisor.__new__(chat_engine_supervisor.Supervisor)
    msg = sup._not_ready_message(7)
    assert msg == "Chat engine failed to start. Try again."
    assert "exit code" not in msg.lower()


def test_r05_launch_os_error_hides_exception_class_and_preserves_diagnostic(tmp_path, monkeypatch):
    import subprocess
    import threading

    sup = chat_engine_supervisor.Supervisor.__new__(chat_engine_supervisor.Supervisor)
    sup._lock = threading.RLock()
    sup._stop = threading.Event()
    sup._node = tmp_path / "node.exe"
    sup._log = SimpleNamespace(note=lambda msg: None)
    sup.root = tmp_path
    sup.cfg = SimpleNamespace(home=tmp_path, api_base="http://127.0.0.1:8000", ancestors=())
    sup.log_path = tmp_path / "engine.log"
    sup.t = SimpleNamespace(exit_wait=1.0)
    sup._pick_port = lambda remembered: 43773
    layer = SimpleNamespace(bin=tmp_path / "bin.mjs", version="0.1.0", supports_connect=False)
    monkeypatch.setattr(chat_engine_supervisor, "connect_direct_mode", lambda root: "off")
    monkeypatch.setattr(chat_engine_supervisor, "engine_env", lambda *a, **k: {})
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *a, **k: (_ for _ in ()).throw(PermissionError("access denied token=secret123")),
    )
    with pytest.raises(chat_engine_supervisor.EngineProblem) as err:
        sup._launch(layer, {}, None)
    assert err.value.message == "Chat engine failed to start. Try again."
    assert "PermissionError" not in err.value.message
    assert err.value.hint is None
    assert "PermissionError" in (err.value.diagnostic or "")
    assert "secret123" not in (err.value.diagnostic or "")


# ── R07: Executor CLI / PTY human_cli_error + legacy dialog compat ───────────
def test_r07_human_cli_error_roundtrips_failure_classification_and_preserves_raw(caplog):
    ad = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})
    synthetic_sk = "-".join(("sk", "synthetic", "abcdefghijklmnop123456"))
    with caplog.at_level(logging.WARNING, logger="nabla.executor.claude_cli"):
        res = ad._parse(ProcResult(1, "", f"HTTP 429 rate limit exceeded: {synthetic_sk}", 0.2), None)
    assert not res.ok
    assert res.error == "Claude usage limit reached. Try again later."
    assert res.failure_class == "usage_limit"
    assert exec_failure.classify_failure(res.error)[0] == "usage_limit"
    assert res.exit_code == 1
    assert "rate limit exceeded" in (res.raw_error or "")
    assert "exit_code=1" in caplog.text
    assert synthetic_sk not in caplog.text

    # 500자 경계 안에서 JSON 쿠키 값이 잘리는 긴 오류도 마스킹 뒤에 길이를 제한해야 한다.
    padded_cookie = "x" * 470 + '{"cookie": "long-cookie-secret-555' + "y" * 60 + '"}'
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="nabla.executor.claude_cli"):
        res_long = ad._parse(ProcResult(1, "", padded_cookie, 0.2), None)
    assert not res_long.ok
    assert "long-cookie-secret-555" not in caplog.text
    assert "<redacted>" in caplog.text


@pytest.mark.asyncio
async def test_r07_codex_cli_redacts_long_json_cookie_before_truncating(tmp_path, monkeypatch, caplog):
    from pathlib import Path

    from backend.executor.adapters import codex_cli

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    padded_cookie = "x" * 470 + '{"cookie": "codex-cookie-secret-666' + "y" * 60 + '"}'
    adapter = codex_cli.CodexCLIAdapter({"id": "codex-cli", "command": "codex"})

    async def _fake_run_cli(*a, **k):
        return ProcResult(1, "", padded_cookie, 0.2)

    monkeypatch.setattr(codex_cli, "run_cli", _fake_run_cli)
    ws = tmp_path / "ws"
    ws.mkdir()
    with caplog.at_level(logging.WARNING, logger="nabla.executor.codex_cli"):
        res = await adapter.call("hi", {"id": "n1", "harness_mode": "inherit"}, ws, timeout=5)
    assert not res.ok
    assert "codex-cookie-secret-666" not in caplog.text
    assert "<redacted>" in caplog.text

    # 여러 줄에 걸친 인용 비밀값의 둘째 줄에 "error"가 있어도 줄 추출 전에 전체 스트림을 마스킹해야 한다.
    multiline_secret = 'token="codex-multiline-a\\\nerror codex-multiline-b\n'
    caplog.clear()

    async def _fake_run_cli_multiline(*a, **k):
        return ProcResult(1, "", multiline_secret, 0.2)

    monkeypatch.setattr(codex_cli, "run_cli", _fake_run_cli_multiline)
    with caplog.at_level(logging.WARNING, logger="nabla.executor.codex_cli"):
        res_multi = await adapter.call("hi", {"id": "n1", "harness_mode": "inherit"}, ws, timeout=5)
    assert not res_multi.ok
    assert "codex-multiline-a" not in caplog.text
    assert "codex-multiline-b" not in caplog.text
    assert "codex-multiline-b" not in (res_multi.error or "")
    assert "codex-multiline-b" not in (res_multi.raw_error or "")
    assert "<redacted>" in caplog.text


def test_r07_is_dialog_error_accepts_both_new_and_legacy_strings():
    assert exec_failure.is_dialog_error(exec_failure.DIALOG_ERROR)
    assert exec_failure.is_dialog_error("pty: waiting on a dialog")
    assert exec_failure.classify_failure(exec_failure.DIALOG_ERROR) == ("permission", False)


def test_r07_is_feedback_error_accepts_both_new_and_legacy_strings():
    assert "pty:" not in exec_failure.FEEDBACK_ERROR.lower()
    assert exec_failure.is_feedback_error(exec_failure.FEEDBACK_ERROR)
    assert exec_failure.is_feedback_error("pty: feedback delivery unconfirmed; 1 message(s) remain queued")
    assert exec_failure.classify_failure(exec_failure.FEEDBACK_ERROR) == ("transport", False)
    assert exec_failure.classify_failure("pty: feedback delivery unconfirmed; no final Stop") == ("transport", False)


@pytest.mark.parametrize(
    "raw_error,expected_class,expected_retryable",
    [
        ("permission_denied", "permission", False),
        ("timeout", "transport", False),
        ("stopped by user", "transport", False),
    ],
)
def test_r07_adapter_result_preserves_retryable_from_raw_error(raw_error, expected_class, expected_retryable):
    from backend.executor.adapters.base import AdapterResult

    shown = exec_failure.human_cli_error("Claude", raw_error)
    res = AdapterResult(text="", duration=0.1, ok=False, error=shown, raw_error=raw_error)
    assert res.error == shown
    assert res.failure_class == expected_class
    assert res.retryable is expected_retryable


@pytest.mark.asyncio
async def test_r07_team_runner_classifies_timeout_from_raw_error(tmp_path):
    from backend.executor import team_runner
    from backend.executor.adapters.base import AdapterResult

    shown = exec_failure.human_cli_error("Claude", "timeout")
    timeout_result = AdapterResult(text="", duration=0.5, ok=False, error=shown, raw_error="timeout")
    assert team_runner._is_timeout_result(timeout_result) is True
    assert team_runner._state_for_status("timeout", timeout_result.error, raw_error=timeout_result.raw_error) == (
        "failed",
        {"reason": "timeout"},
    )

    runner = team_runner.TeamRunner.__new__(team_runner.TeamRunner)
    runner._on_fallback = set()
    runner._node_model = {}
    runner._fb_enabled = False
    runner.stop_requested = False
    runner._charge = lambda: None

    async def _fake_invoke(*a, **k):
        return timeout_result

    runner._invoke = _fake_invoke
    result, _parsed, status = await runner._call_with_policy(
        session=None,
        prompt="hello",
        node={"id": "worker"},
        ws=tmp_path,
        timeout=5.0,
        retries=0,
        contract="freeform",
    )
    assert result is timeout_result
    assert status == "timeout"


# ── R08: Worktree setup step failure ─────────────────────────────────────────
def test_r08_worktree_setup_step_failure_hides_exit_code_in_error_and_keeps_result_code(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(worktree_setup.storage, "root", lambda: tmp_path)
    monkeypatch.setattr(
        worktree_setup,
        "_run_command",
        lambda argv, **kw: SimpleNamespace(returncode=42, stdout="", stderr="boom\n"),
    )
    wt = tmp_path / "wt"
    wt.mkdir()
    with caplog.at_level(logging.WARNING, logger="nabla.worktree_setup"):
        with pytest.raises(worktree_setup.SetupError) as err:
            worktree_setup.run(
                {"setup": [{"argv": ["echo", "hi"], "timeout_s": 10}]},
                {"worktree_id": "wt_test", "path": str(wt)},
            )
    assert str(err.value) == "Setup step 1 failed. Try again."
    assert "exited with code" not in str(err.value).lower()
    assert err.value.result["exit_code"] == 42
    assert "exit_code=42" in caplog.text


def test_r08_worktree_setup_and_git_unavailable_log_redacted_cause(tmp_path, monkeypatch, caplog):
    from backend import worktrees

    monkeypatch.setattr(worktree_setup.storage, "root", lambda: tmp_path)
    monkeypatch.setattr(
        worktree_setup,
        "_run_command",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("missing tool token=secret-setup")),
    )
    wt = tmp_path / "wt2"
    wt.mkdir()
    with caplog.at_level(logging.WARNING, logger="nabla.worktree_setup"):
        with pytest.raises(worktree_setup.SetupError) as err:
            worktree_setup.run(
                {"setup": [{"argv": ["echo", "hi"], "timeout_s": 10}]},
                {"worktree_id": "wt_missing", "path": str(wt)},
            )
    assert str(err.value) == "Could not run setup. Try again."
    assert "FileNotFoundError" in caplog.text
    assert "secret-setup" not in caplog.text

    monkeypatch.setattr(
        worktrees,
        "run_sync",
        lambda *a, **k: (_ for _ in ()).throw(PermissionError("git denied https://u:pw@host/repo.git")),
    )
    with caplog.at_level(logging.WARNING, logger="nabla.worktrees"):
        with pytest.raises(worktrees.WorktreeError) as gerr:
            worktrees._git(tmp_path, "status")
    assert str(gerr.value) == "Could not complete the worktree Git operation"
    assert "PermissionError" in caplog.text
    assert "pw@host" not in caplog.text

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(exist_ok=True)
    (cfg_dir / "worktrees.json").write_text("{corrupt", encoding="utf-8")
    monkeypatch.setattr(worktrees.storage, "root", lambda: tmp_path)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="nabla.worktrees"):
        with pytest.raises(worktrees.WorktreeError) as rerr:
            worktrees._read("worktrees.json", "worktrees")
    assert str(rerr.value) == "Worktree registry is unreadable. Check workspace settings."
    assert "config/worktrees.json" not in str(rerr.value)
    assert "config/worktrees.json" in caplog.text


# ── R09: Harness inventory, probe, agent_logout, native_apps ─────────────────
def test_r09_inventory_error_keeps_returncode_and_diagnostic_while_showing_human_copy(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(
        inv_context,
        "run_command",
        lambda argv, **kw: SimpleNamespace(
            returncode=5,
            stdout="",
            stderr="Set-Cookie: a=1; b=inventory-cookie-secret-777\nError: token=secret-value-xyz",
        ),
    )
    ctx = inv_context.Ctx(
        agent_id="claude",
        family="claude",
        doc={},
        command="claude",
        env={},
        cwd=tmp_path,
        home=tmp_path,
        isolated=False,
    )
    with caplog.at_level(logging.WARNING, logger="nabla.harness_inventory"):
        with pytest.raises(inv_context.InventoryError) as err:
            ctx.run("mcp", "list")
    assert str(err.value) == "Could not check tools. Try again."
    assert err.value.returncode == 5
    assert "exited with code 5" in err.value.diagnostic
    assert "secret-value-xyz" not in err.value.diagnostic and "secret-value-xyz" not in caplog.text
    assert "inventory-cookie-secret-777" not in err.value.diagnostic
    assert "inventory-cookie-secret-777" not in caplog.text


def test_r09_agent_logout_hides_exception_name_and_logs_it(monkeypatch, caplog):
    from backend.executor.adapters import cli_common

    monkeypatch.setattr(agent_logout.agent_login, "logout_command_for", lambda doc: ("claude", ["claude", "logout"]))
    monkeypatch.setattr(agent_logout.harness_catalog, "installed_path", lambda exe: "claude.exe")
    monkeypatch.setattr(agent_logout, "_direct", lambda argv: argv)
    monkeypatch.setattr(agent_logout.agent_login, "local_path", lambda p: True)
    monkeypatch.setattr(agent_logout.agent_login, "profile_env", lambda doc, v: {})
    monkeypatch.setattr(agent_logout.agent_login, "auth_changed", lambda *a, **k: None)
    monkeypatch.setattr(
        cli_common,
        "run_sync",
        lambda *a, **k: (_ for _ in ()).throw(OSError("No such file or directory")),
    )
    with caplog.at_level(logging.WARNING, logger="nabla.agent_logout"):
        with pytest.raises(ValueError) as err:
            agent_logout.logout({"id": "claude"})
    assert str(err.value) == "Could not sign out. Try again."
    assert "OSError" not in str(err.value)
    assert "OSError" in caplog.text


def test_r09_probe_auth_hint_matches_hyphenated_sign_in():
    assert exec_failure.probe_auth_hint("sign-in required")
    attempts = [{"step": "headless", "ok": False, "why": "sign-in required", "rc": 1}]
    reason = harness_probe._diagnose_single(attempts)
    assert "logged in" in reason.lower() or "sign in" in reason.lower() or "login" in reason.lower()


@pytest.mark.asyncio
async def test_r09_probe_usage_limit_uses_fixed_public_message_without_signed_url(tmp_path, monkeypatch):
    signed_429 = (
        "HTTP 429 rate limit exceeded at https://storage.example.com/a?signature=probe-signed-secret-999 "
        "resets at 2033-11-11T15:37:00Z"
    )
    rn = harness_probe._Runner(command="claude", kind="claude", workspace=tmp_path)

    async def _fake_run_cli(*a, **k):
        return ProcResult(1, "", signed_429, 0.1)

    monkeypatch.setattr(harness_probe, "run_cli", _fake_run_cli)
    ok, _text, _res = await rn.run(["-p", "{prompt}"], prompt="hi", want="OK", label="headless")
    assert ok is False
    ul = rn.attempts[-1]["usage_limit"]
    assert ul["message"] == "Usage limit reached. Try again later."
    assert "probe-signed-secret-999" not in ul["message"]
    assert ul["resets_at"] is not None


def test_r09_native_apps_command_failed_never_logs_raw_cli_output(tmp_path, monkeypatch, caplog):
    secret_payload = "SENSITIVE_OUTPUT_DO_NOT_LOG"
    monkeypatch.setattr(native_apps, "_executable", lambda prog: prog)
    monkeypatch.setattr(
        native_apps.context,
        "run_command",
        lambda argv, **kw: SimpleNamespace(returncode=9, stdout="", stderr=secret_payload),
    )
    ctx = inv_context.Ctx(
        agent_id="claude",
        family="claude",
        doc={},
        command="claude",
        env={},
        cwd=tmp_path,
        home=tmp_path,
        isolated=False,
    )
    with caplog.at_level(logging.WARNING, logger="backend.native_apps"):
        with pytest.raises(native_apps.CommandFailed) as err:
            native_apps._run(ctx, native_apps.Run(("claude", "mcp", "add", "demo")))
    assert str(err.value) == "Setup failed. Try again."
    assert err.value.code == 9
    assert "exit_code=9" in caplog.text
    assert secret_payload not in caplog.text and secret_payload not in str(err.value)


def test_r07_storage_and_roster_sanitize_usage_limit_message_without_rewriting_run_file(tmp_path, monkeypatch):
    import json

    from backend import roster_api, storage

    runs_dir = tmp_path / "runs" / "2026-12-05"
    stored_dir = runs_dir / "run_stored_ul"
    legacy_dir = runs_dir / "run_legacy_ul"
    stored_dir.mkdir(parents=True)
    legacy_dir.mkdir(parents=True)

    stored_payload = {
        "run_id": "stored_ul",
        "timestamp": "2026-12-05T01:00:00Z",
        "status": "failed",
        "structure": {"meta": {"id": "single_claude", "name": "Claude"}},
        "usage_limit": {
            "status": "usage_limited",
            "provider": "claude",
            "kind": "http_429",
            "message": "HTTP 429 at https://storage.example.com/a?signature=stored-ul-secret-905",
        },
        "node_executions": [
            {
                "node_id": "n1",
                "status": "failed",
                "usage_limit": {
                    "status": "usage_limited",
                    "provider": "claude",
                    "kind": "http_429",
                    "message": "HTTP 429 at https://storage.example.com/a?signature=stored-ul-secret-905",
                },
            }
        ],
    }
    legacy_payload = {
        "run_id": "legacy_ul",
        "timestamp": "2026-12-05T02:00:00Z",
        "status": "failed",
        "structure": {"meta": {"id": "single_claude", "name": "Claude"}},
        "node_executions": [
            {
                "node_id": "n1",
                "status": "failed",
                "error": "HTTP 429 rate limit exceeded at https://storage.example.com/b?signature=legacy-ul-secret-906",
            }
        ],
    }
    stored_file = stored_dir / "run.json"
    legacy_file = legacy_dir / "run.json"
    stored_bytes = json.dumps(stored_payload, indent=2).encode("utf-8")
    legacy_bytes = json.dumps(legacy_payload, indent=2).encode("utf-8")
    stored_file.write_bytes(stored_bytes)
    legacy_file.write_bytes(legacy_bytes)

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage._db, "available", lambda: False)

    for run_id, secret in (("stored_ul", "stored-ul-secret-905"), ("legacy_ul", "legacy-ul-secret-906")):
        doc = storage.get_run(run_id)
        assert doc is not None
        assert doc["usage_limit"]["message"] == "Usage limit reached. Try again later."
        assert secret not in doc["usage_limit"]["message"]
        assert doc["node_executions"][0]["usage_limit"]["message"] == "Usage limit reached. Try again later."
        assert secret not in doc["node_executions"][0]["usage_limit"]["message"]

    summaries = {row["run_id"]: row for row in storage.list_runs()}
    assert summaries["stored_ul"]["usage_limit"]["message"] == "Usage limit reached. Try again later."
    assert summaries["legacy_ul"]["usage_limit"]["message"] == "Usage limit reached. Try again later."
    assert "stored-ul-secret-905" not in json.dumps(summaries["stored_ul"])
    assert "legacy-ul-secret-906" not in json.dumps(summaries["legacy_ul"])

    # 불변식 5: runs/ 아래 파일은 읽기 시 절대 재작성하지 않는다.
    assert stored_file.read_bytes() == stored_bytes
    assert legacy_file.read_bytes() == legacy_bytes

    agent_ul = roster_api._agent_usage_limit(
        {
            "id": "claude",
            "last_probe": {
                "ok": False,
                "usage_limit": {
                    "status": "usage_limited",
                    "provider": "claude",
                    "message": "HTTP 429 at https://storage.example.com/c?signature=roster-ul-secret-909",
                },
            },
        },
        cmd="claude",
        email=None,
    )
    assert agent_ul is not None
    assert agent_ul["message"] == "Usage limit reached. Try again later."
    assert "roster-ul-secret-909" not in agent_ul["message"]


@pytest.mark.asyncio
async def test_r09_acp_probe_sanitizes_why_reason_and_warnings(tmp_path, monkeypatch, caplog):
    from contextlib import contextmanager

    from backend.executor import adapters as exec_adapters
    from backend.executor.adapters import acp_cli
    from backend.executor.adapters.base import AdapterResult

    saved_docs: list[dict] = []

    @contextmanager
    def _ws(label="probe"):
        d = tmp_path / f"ws-{label}"
        d.mkdir(exist_ok=True)
        yield d

    monkeypatch.setattr(harness_probe.isolation, "scratch_workspace", _ws)
    monkeypatch.setattr(harness_probe.harness_catalog, "installed_path", lambda c: f"/bin/{c}")
    monkeypatch.setattr(harness_probe.roster, "save_agent", lambda doc: saved_docs.append(dict(doc)))

    async def _fake_version(*a, **k):
        return "1.0.0"

    monkeypatch.setattr(harness_probe, "cli_version", _fake_version)
    monkeypatch.setattr(acp_cli, "acp_env", lambda entry, isolated=True: {})

    cases = [
        (
            "HTTP 429 rate limit exceeded at https://storage.example.com/a?signature=acp-secret-904",
            "acp-secret-904",
            "usage limit reached",
            "Usage limit reached. Try again later.",
        ),
        (
            "JSON-RPC -32000: internal server fault at https://storage.example.com/b?signature=acp-secret-908",
            "acp-secret-908",
            "stopped with an error",
            "Agent probe failed. Try again.",
        ),
    ]
    for raw_err, secret, expected_why, expected_reason in cases:
        saved_docs.clear()
        caplog.clear()

        class _FakeAcpAdapter:
            async def call(self, *a, **k):
                return AdapterResult(text="", duration=0.1, ok=False, error=raw_err, raw_error=raw_err)

        monkeypatch.setattr(exec_adapters, "build_adapter", lambda entry: _FakeAcpAdapter())
        doc = {"id": "acp-demo", "runtime": "acp", "engine": {"command": "acp-demo"}, "capabilities": {}}
        entry = {"id": "acp-demo", "command": "acp-demo", "acp": {"args": ["--acp"]}}
        with caplog.at_level(logging.WARNING, logger="nabla.harness_probe"):
            out = await harness_probe._probe_acp(doc, entry)
        assert out["ok"] is False
        assert out["attempts"][0]["why"] == expected_why
        assert out["reason"] == expected_reason
        assert secret not in out["attempts"][0]["why"]
        assert secret not in out["reason"]
        assert secret not in caplog.text
        assert "<redacted>" in caplog.text
        assert saved_docs[-1]["last_probe"]["warnings"] == [expected_reason]
        if "usage_limit" in out:
            assert out["usage_limit"]["message"] == "Usage limit reached. Try again later."
            assert secret not in out["usage_limit"]["message"]

    # 사전 설치 확인 실패에서도 실행 파일 경로를 예외 문구에 노출하지 않고 서버 로그에만 남긴다.
    caplog.clear()
    monkeypatch.setattr(harness_probe.harness_catalog, "installed_path", lambda c: None)
    with caplog.at_level(logging.WARNING, logger="nabla.harness_probe"):
        with pytest.raises(harness_probe.ProbeError) as missing_err:
            await harness_probe._probe_acp(
                {"id": "acp-missing", "runtime": "acp", "engine": {"command": "C:/synthetic/missing-agent.exe"}},
                {"id": "acp-missing", "command": "C:/synthetic/missing-agent.exe", "acp": {"args": ["--acp"]}},
            )
    assert str(missing_err.value) == "Agent is unavailable. Install it and try again."
    assert "missing-agent.exe" not in str(missing_err.value)
    assert "missing-agent.exe" in caplog.text
