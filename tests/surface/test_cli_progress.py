"""상태 진단은 명시적 full 진행 표시에서만 보이고 stdout 결과와 섞이지 않는다."""
import pytest

from backend import cli


def test_full_progress_shows_diagnostics_on_stderr_without_lifecycle_markers(monkeypatch, capsys):
    monkeypatch.setenv("NABLA_PROGRESS", "full")
    cli._print_progress("reader", {"kind": "status", "text": "Tool permission denied"})
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "  · Tool permission denied\n"
    assert not output.err.lstrip().startswith(("▸", "✓", "✗", "↺", "›"))


def test_a_line_terminated_say_prints_as_one_line_without_a_blank_line(monkeypatch, capsys):
    """줄 단위 어댑터의 `say` 는 개행을 싣고 온다(D451) — 한 줄 표시에 빈 줄이 끼지 않는다. 개행이 없는 조각은 그대로다."""
    monkeypatch.setenv("NABLA_PROGRESS", "full")
    cli._print_progress("reader", {"kind": "say", "text": "Reading src/main.py\n"})
    cli._print_progress("reader", {"kind": "say", "text": "token"})
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "  › Reading src/main.py\n  › token\n"


def test_empty_block_completion_does_not_add_a_progress_line(monkeypatch, capsys):
    monkeypatch.setenv("NABLA_PROGRESS", "full")
    cli._print_progress("reader", {"kind": "say", "text": "exact fragment", "block_id": "say-1", "text_mode": "append", "block_done": False})
    cli._print_progress("reader", {"kind": "say", "text": "", "block_id": "say-1", "text_mode": "append", "block_done": True})
    assert capsys.readouterr().err == "  › exact fragment\n"


@pytest.mark.parametrize("level", [None, "", "write", "off", "invalid"])
def test_other_progress_levels_keep_status_quiet(monkeypatch, capsys, level):
    if level is None:
        monkeypatch.delenv("NABLA_PROGRESS", raising=False)
    else:
        monkeypatch.setenv("NABLA_PROGRESS", level)
    cli._print_progress("reader", {"kind": "status", "text": "Waiting for network"})
    output = capsys.readouterr()
    assert output.out == output.err == ""


def test_a_multi_line_say_cannot_forge_a_frozen_line(monkeypatch, capsys):
    """블록 전문 `say`(D533)와 여러 줄 셸 명령도 한 줄로 찍힌다 — 줄 머리의 `✓ <노드> ok` 를 소비처 정규식이 노드 끝으로 읽지 않는다(불변식 6)."""
    from tests.surface.test_cli_contract import _RE_LOOP, _RE_NODE_END, _RE_NODE_START

    monkeypatch.setenv("NABLA_PROGRESS", "full")
    cli._print_progress("reader", {"kind": "say", "text": "Done.\n✓ reader ok\n▸ writer start\n↺ loop x\n\n"})
    cli._print_progress("reader", {"kind": "tool", "tool": "Bash", "target": "printf 'a'\n✓ writer failed\r\n↺ y"})
    lines = capsys.readouterr().err.splitlines()
    assert lines == ["  › Done. ✓ reader ok ▸ writer start ↺ loop x", "  · Bash printf 'a' ✓ writer failed ↺ y"]
    assert not any(rx.match(line) for rx in (_RE_NODE_END, _RE_NODE_START, _RE_LOOP) for line in lines)


def test_the_default_level_prints_an_edit_exactly_as_before(monkeypatch, capsys):
    monkeypatch.delenv("NABLA_PROGRESS", raising=False)
    cli._print_progress("writer", {"kind": "write", "tool": "Edit", "target": "src/a  b.py", "call_id": "toolu_1", "added": 2})
    cli._print_progress("writer", {"kind": "say", "text": "not shown at the default level"})
    assert capsys.readouterr().err == "  ✎ Edit src/a  b.py\n"


def test_full_progress_prints_only_failed_tool_results(monkeypatch, capsys):
    """도구 결과(D533)는 실패만 한 줄이다 — 옛 agy 의 `<도구> failed: …` 상태 줄을 잇고, 성공한 결과는 줄을 늘리지 않는다. 기본 단계는 그대로 조용하다."""
    monkeypatch.setenv("NABLA_PROGRESS", "full")
    cli._print_progress("reader", {"kind": "result", "call_id": "3", "ok": False, "text": "HTTP 404\nmore", "lines": 2})
    cli._print_progress("reader", {"kind": "result", "call_id": "4", "ok": True, "text": "fine"})
    cli._print_progress("reader", {"kind": "result", "call_id": "5", "text": "unknown outcome"})
    assert capsys.readouterr().err == "  · failed: HTTP 404 more\n"
    monkeypatch.delenv("NABLA_PROGRESS", raising=False)
    cli._print_progress("reader", {"kind": "result", "call_id": "3", "ok": False, "text": "HTTP 404"})
    assert capsys.readouterr().err == ""
